"""Score one order and explain it in words an ops employee can act on."""

# Cache the loaded model so each request does not re-read disk.
from functools import lru_cache

# joblib loads the bundle written by kestrel.train.
import joblib

# numpy for the contribution arithmetic.
import numpy as np

# pandas because the feature code works on DataFrames.
import pandas as pd

# Same feature code as training: no train/serve skew.
from kestrel.features import DATA, LEAKY_COLUMNS, ROOT, build_features

# Where kestrel.train writes the model.
MODEL_PATH = ROOT / "models" / "model.joblib"
# "High" band cut-off: on validation the top-scored decile averaged 0.42 and ~41% of those came back.
HIGH_BAND = 0.30


def model_ready() -> bool:
    """Tell the API whether it can serve, so it fails politely instead of crashing."""
    # The file existing is the only precondition.
    return MODEL_PATH.exists()


@lru_cache(maxsize=1)
def _load(mtime: float) -> dict:
    """Load model + explanation data; keyed on file mtime so a retrain is picked up without restart."""
    # joblib unpickles, which can run code; safe here because the file is only ever our own
    # kestrel.train output from this repo, never a user upload.
    return joblib.load(MODEL_PATH)


def _bundle() -> dict:
    """Current model bundle, reloaded only when the file on disk changes."""
    # mtime as cache key: cheap stat per request, reload after `python -m kestrel.train`.
    return _load(MODEL_PATH.stat().st_mtime)


# Sane ranges for numeric inputs; outside these the linear model extrapolates into false certainty.
LIMITS = {"qty": (1, 50), "discount_pct": (0, 90), "order_value_inr": (0, 10_000_000), "promised_delivery_days": (0, 60), "customer_prior_orders": (0, 1000), "customer_prior_returns": (0, 1000)}


def _validate(record: dict) -> None:
    """Raise ValueError (HTTP 422) for values no real order can have."""
    # Check each bounded numeric field that is present.
    for field, (lo, hi) in LIMITS.items():
        # Absent or blank fields are allowed; the imputer handles them.
        if record.get(field) in (None, ""):
            # Nothing to check.
            continue
        # Text like "abc" must become a clear message, not a sklearn error.
        try:
            # float() also accepts numeric strings from form posts.
            value = float(record[field])
        # Not a number at all.
        except (TypeError, ValueError):
            # Name the field so ops can fix it.
            raise ValueError(f"'{field}' must be a number.") from None
        # NaN/inf and out-of-range both fail this check.
        if not (lo <= value <= hi):
            # Tell the user the allowed range.
            raise ValueError(f"'{field}' must be between {lo} and {hi}.")
    # Returns cannot exceed orders; such a record would score ~100% for no real reason.
    if (
        record.get("customer_prior_returns") not in (None, "")
        and record.get("customer_prior_orders") not in (None, "")
        and float(record["customer_prior_returns"]) > float(record["customer_prior_orders"])
    ):
        # Explain the inconsistency.
        raise ValueError("'customer_prior_returns' cannot be more than 'customer_prior_orders'.")


@lru_cache(maxsize=1)
def _customers() -> pd.DataFrame:
    """Customer lookup if the client data pack is present locally.

    Customer data is never committed (ops-policy §10), so on a clean machine the
    caller may pass shield_member / state / signup_date in the record instead.
    """
    # Path of the optional local lookup.
    path = DATA / "customers.csv"
    # Use it when present.
    if path.exists():
        # Keep ids as strings to match the order record.
        return pd.read_csv(path, dtype={"customer_id": str})
    # Empty frame with the right columns keeps the join working.
    return pd.DataFrame(columns=["customer_id", "city", "state", "signup_date", "shield_member"])


# Plain-English templates per original feature; {r} is the raw record row.
REASONS = {
    "customer_prior_returns": lambda r: f"Customer returned {int(r.customer_prior_returns)} of {int(r.customer_prior_orders)} earlier orders",
    "payment_mode": lambda r: (
        "Cash on delivery (COD orders come back about twice as often as prepaid)"
        if r.payment_mode == "cod"
        else f"Paid upfront ({r.payment_mode.replace('_', ' ')})"
        if r.payment_mode != "unknown"
        else "Payment mode unknown"
    ),
    "family": lambda r: f"Product line: {r.family}",
    "shield_member": lambda r: {"Y": "Kestrel Shield member (free returns, so returns are more common)", "N": "Not a Shield member"}.get(r.shield_member, "Shield status unknown"),
    "is_gift": lambda r: {"Y": "Gift order", "N": "Not a gift"}.get(r.is_gift, "Gift flag missing"),
    "discount_pct": lambda r: f"{r.discount_pct:g}% discount",
    "promised_delivery_days": lambda r: f"Promised delivery in {r.promised_delivery_days:g} days",
    "sales_channel": lambda r: f"Ordered via {r.sales_channel.replace('_', ' ')}",
    "list_price_inr": lambda r: f"Expensive item (list price Rs {r.list_price_inr:,.0f})",
    "order_value_clean": lambda r: f"High order value (Rs {r.order_value_clean:,.0f})",
    "customer_prior_orders": lambda r: f"{int(r.customer_prior_orders)} earlier orders",
    "warranty_months": lambda r: f"{r.warranty_months:g}-month warranty line",
    "customer_tenure_days": lambda r: "New customer account",
    "product_age_days": lambda r: "Recently launched model",
    "order_hour": lambda r: f"Placed at {int(r.order_hour)}:00",
    "is_walkin": lambda r: "Walk-in order with no delivery address captured",
    "state": lambda r: f"Delivery state {r.state}",
    "qty": lambda r: f"{int(r.qty)} units in one order",
    "note_kind": lambda r: "Delivery note pattern",
}
# The smoothed rate duplicates prior returns; fold it in so one fact is not listed twice.
ALIASES = {"prior_return_rate": "customer_prior_returns"}


def _contributions(encoded_row: np.ndarray) -> dict:
    """Per-feature push on the log-odds relative to an average order."""
    # Explanation data stored at training time.
    ex = _bundle()["explain"]
    # coef x (this order - average order) is the exact additive effect in a linear model.
    raw = ex["coef"] * (encoded_row - ex["mean"])
    # Sum encoded columns back to the original feature they came from.
    totals: dict = {}
    # Walk each encoded column name like "cat__payment_mode_cod".
    for name, value in zip(ex["names"], raw, strict=True):
        # Strip the transformer prefix.
        base = name.split("__", 1)[1]
        # Categorical names carry "_level"; map back to the known feature.
        feature = next((f for f in REASONS if base == f or base.startswith(f + "_")), base)
        # Fold aliases into their parent fact.
        feature = ALIASES.get(feature, feature)
        # Accumulate.
        totals[feature] = totals.get(feature, 0.0) + float(value)
    # Feature -> contribution.
    return totals


def predict_one(record: dict) -> dict:
    """Score a single order record (one JSON object) for the API."""
    # Reject anything that is not a JSON object with a clear message.
    if not isinstance(record, dict):
        # The API maps ValueError to HTTP 422.
        raise ValueError("Send one order as a JSON object.")
    # Without a SKU there is no product, so the score would be meaningless.
    if not record.get("sku"):
        # Tell the user exactly what is missing.
        raise ValueError("Field 'sku' is required (e.g. KH-AF-01).")
    # Bundle holds model, catalog, threshold and costs.
    bundle = _bundle()
    # Collect data-quality notes for the screen.
    warnings = []
    # Post-return fields are ignored; say so rather than silently dropping them.
    if any(record.get(c) not in (None, "", "NONE") for c in LEAKY_COLUMNS):
        # Explain why in ops language.
        warnings.append("Pickup/service fields ignored: they are only filled after a return starts, so they cannot be used at dispatch.")
    # Reject impossible values before they become confident nonsense scores.
    _validate(record)
    # Customer fields go through the customer table only; leaving them on the order would collide in the merge.
    customer_keys = ["city", "state", "signup_date", "shield_member"]
    # One join key for both sides; a missing id must not become "nan" on one side and "None" on the other.
    cid = str(record.get("customer_id") or "")
    # One-row frame for the shared feature code, minus customer fields.
    order = pd.DataFrame([{**{k: v for k, v in record.items() if k not in customer_keys}, "customer_id": cid}])
    # Customer facts: local lookup first, then whatever the caller passed.
    customers = _customers()
    # Pull the matching customer row if the data pack is present.
    match = customers[customers.customer_id == cid].head(1)
    # Start from the lookup row (system of record) or an empty one.
    facts = match.iloc[0].to_dict() if len(match) else {"customer_id": cid, **dict.fromkeys(customer_keys)}
    # Fill any gap from the record so a clean machine without data/ still scores accurately.
    for k in customer_keys:
        # Only fill missing facts; the CRM lookup wins when both exist.
        if pd.isna(facts.get(k)) and record.get(k) not in (None, ""):
            # Caller-supplied value.
            facts[k] = record.get(k)
    # One-row customer table for the join.
    cust = pd.DataFrame([facts])
    # Shield status is the customer fact that moves the score most; warn if it is still unknown.
    if pd.isna(facts.get("shield_member")):
        # The model still scores, using "unknown" for the missing facts.
        warnings.append("Customer not found and no shield_member/state/signup_date sent: those are treated as unknown, which makes the score less reliable.")
    # Unknown SKU means no product facts.
    if str(record.get("sku")) not in set(bundle["products"].sku):
        # Still score, but warn.
        warnings.append(f"SKU {record.get('sku')} is not in the product catalog.")
    # Shared feature code; the bundle carries the product catalog so no client data is needed.
    X = build_features(order, cust, bundle["products"])
    # Surface the Oct-2025 paise fix when it applies.
    if bool(X["value_unit_fixed"].iloc[0]):
        # Tell ops the value looked 100x too high and was corrected.
        warnings.append("Order value looked 100x too high (payment-gateway paise bug) and was divided by 100.")
    # Probability of return.
    score = float(bundle["model"].predict_proba(X)[:, 1][0])
    # Encoded row for explanations.
    encoded = bundle["model"].named_steps["prep"].transform(X)
    # Densify the single sparse row.
    encoded = np.asarray(encoded.todense() if hasattr(encoded, "todense") else encoded).ravel()
    # Per-feature push for this order.
    contrib = _contributions(encoded)
    # Row with raw values for the templates.
    row = X.iloc[0]
    # Below the call threshold ops needs why it is safe, so show fewer raising factors there.
    keep = 3 if score >= bundle["call_threshold"] else 1
    # Top risk-raising factors, strongest first, ignoring weak ones.
    raising = [f for f, v in sorted(contrib.items(), key=lambda kv: -kv[1]) if v > 0.15][:keep]
    # Turn each into a sentence; fall back to the feature name if a template fails on missing data.
    reasons = []
    # Build the sentences.
    for f in raising:
        # Templates may fail on NaN (e.g. unknown SKU); never break the response for wording.
        try:
            # Sentence from template.
            reasons.append("Raises risk: " + (REASONS[f](row) if f in REASONS else f.replace("_", " ")))
        # Missing values make some templates fail.
        except (TypeError, ValueError, AttributeError):
            # Generic wording still tells ops which factor mattered.
            reasons.append(f.replace("_", " ").capitalize() + " raises the risk")
    # Strongest risk-lowering factor gives the employee balance.
    lowering = min(contrib.items(), key=lambda kv: kv[1])
    # Mention it only if it really matters.
    if lowering[1] < -0.2 and lowering[0] in REASONS:
        # Same template guard.
        try:
            # Prefixed so it reads as a mitigating factor.
            reasons.append("Lowers risk: " + REASONS[lowering[0]](row))
        # Missing values again.
        except (TypeError, ValueError, AttributeError):
            # Skip rather than show a broken sentence.
            pass
    # Nothing notable either way.
    if not reasons:
        # Say so explicitly instead of an empty list.
        reasons.append("Nothing unusual about this order")
    # Policy costs saved at train time.
    costs = bundle["costs"]
    # Break-even threshold from policy costs.
    threshold = bundle["call_threshold"]
    # Expected rupee value of calling this order.
    saving = score * costs["call_effect"] * costs["return"] - costs["call"]
    # Is this order worth a call?
    call = score >= threshold
    # Shield members are high-value: never hold, call only (Meenal's concern + policy §6).
    shield = str(row.shield_member) == "Y"
    # Action wording for the warehouse.
    if not call:
        # Below break-even: a call costs more than it saves on average.
        action = "Dispatch normally"
    # Top band.
    elif score >= HIGH_BAND:
        # Priority call, still no hold.
        action = "Priority confirmation call before dispatch (do not hold)"
    # Middle band.
    else:
        # Standard call.
        action = "Confirmation call before dispatch (do not hold)"
    # Remind staff about Shield handling when relevant.
    if call and shield:
        # Explicit so staff never hold a Shield order.
        action += ". Shield member: be courteous, never delay dispatch"
    # Response shape agreed with the API.
    return {
        "order_id": record.get("order_id"),  # echo for traceability
        "score": round(score, 4),  # probability of return
        "risk_band": "high" if score >= HIGH_BAND else "medium" if call else "low",  # colour chip
        "action": action,  # what to do
        "expected_saving_inr": round(max(saving, 0.0), 2) if call else 0.0,  # value of the recommended action
        "reasons": reasons,  # why
        "warnings": warnings,  # data-quality notes
    }
