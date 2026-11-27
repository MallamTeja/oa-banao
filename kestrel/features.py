"""Cleaning + feature building shared by training, batch scoring and the API.

One module for all three paths so the model never sees a feature computed two
different ways (train/serve skew is the main failure mode in this data pack).
"""

# Path math works the same on Windows and Linux, so the README runs anywhere.
from pathlib import Path

# numpy for vectorised arithmetic on whole columns.
import numpy as np

# pandas is the tabular workhorse; the pack is CSV.
import pandas as pd

# Repo root, resolved from this file so scripts work from any working directory.
ROOT = Path(__file__).resolve().parent.parent
# The client data lives here and is git-ignored (ops-policy §10: no public upload).
DATA = ROOT / "data"

# Columns written AFTER a return is raised (pickup booking, service events).
# They score ~99% in train and are empty/different at dispatch, so they are banned.
LEAKY_COLUMNS = ["pickup_scheduled_at", "last_service_event_type"]

# Numeric inputs the model uses; listed once so train and serve cannot drift.
NUMERIC = [
    "discount_pct",  # deeper discount = more impulse buys = more returns in train
    "qty",  # multi-unit orders behave differently from singles
    "order_value_clean",  # value after fixing the Oct-2025 paise bug
    "promised_delivery_days",  # long promises correlate with returns (4.5% at 1d vs 20% at 9d+)
    "customer_prior_orders",  # repeat behaviour
    "customer_prior_returns",  # strongest single signal: 9% at 0 returns, 61% at 3+
    "prior_return_rate",  # normalises returns by history length
    "list_price_inr",  # expensive items get returned more
    "warranty_months",  # 24-month lines (fans, mixers) return less
    "product_age_days",  # brand-new launches may have teething issues
    "customer_tenure_days",  # brand-new signups behave differently
    "order_hour",  # late-night impulse orders
]

# Categorical inputs, one-hot encoded by the model pipeline.
CATEGORICAL = [
    "sales_channel",  # marketplace returns more than partner outlets
    "payment_mode",  # COD returns 2x prepaid
    "family",  # robot vacuums / purifiers return most
    "state",  # small regional differences
    "is_gift",  # gifts return more (16.5% vs 11%)
    "shield_member",  # free returns => 2x return rate
    "is_walkin",  # pincode 000000 = no address captured
    "note_kind",  # delivery-note template, numbers stripped
]


def load_reference() -> tuple[pd.DataFrame, pd.DataFrame]:
    """Load the customer and product lookup tables once."""
    # Customers give Shield status, state and tenure.
    customers = pd.read_csv(DATA / "customers.csv", dtype={"customer_id": str})
    # Products give family, list price, warranty and launch date.
    products = pd.read_csv(DATA / "products.csv", dtype={"sku": str})
    # Return both so callers can cache them.
    return customers, products


def dedupe_orders(df: pd.DataFrame) -> pd.DataFrame:
    """Drop partner-feed re-imports so one order counts once.

    651 train orders appear twice (crm + partner_feed) with identical labels;
    keeping both inflates validation because the twin lands in both folds.
    """
    # Sort so the CRM copy (system of record since Oct 2025) comes first.
    ordered = df.assign(_crm_first=(df["source"] != "crm").astype(int)).sort_values("_crm_first", kind="stable")
    # Keep the first copy per order_id and drop the helper column.
    return ordered.drop_duplicates("order_id", keep="first").drop(columns="_crm_first").sort_index()


def build_features(orders: pd.DataFrame, customers: pd.DataFrame, products: pd.DataFrame) -> pd.DataFrame:
    """Turn raw order rows into model-ready columns (no label, no leaky fields)."""
    # Work on a copy so callers' frames are never mutated.
    df = orders.copy()
    # API records may omit fields; create them as empty so every step below is safe.
    for col in [
        "order_placed_at",
        "customer_id",
        "sku",
        "sales_channel",
        "payment_mode",
        "discount_pct",
        "qty",
        "order_value_inr",
        "promised_delivery_days",
        "delivery_pincode",
        "is_gift",
        "customer_prior_orders",
        "customer_prior_returns",
        "delivery_note",
    ]:
        # Only add what is missing; never overwrite real values.
        if col not in df.columns:
            # NaN flows into the imputer / "unknown" level.
            df[col] = np.nan
    # Drop leaky columns if present; at dispatch they do not exist yet.
    df = df.drop(columns=[c for c in LEAKY_COLUMNS if c in df.columns])
    # Keys must be strings to join cleanly with the lookup tables.
    df["customer_id"] = df["customer_id"].astype(str)
    # Same for SKU.
    df["sku"] = df["sku"].astype(str)
    # Join product facts; left join so an unknown SKU still scores (with NaNs).
    df = df.merge(products, on="sku", how="left")
    # Join customer facts; left join for the same reason.
    df = df.merge(customers, on="customer_id", how="left")
    # Parse order time once; bad strings become NaT rather than crashing the API.
    placed = pd.to_datetime(df["order_placed_at"], errors="coerce")
    # Numeric coercion guards against strings arriving from the JSON endpoint.
    for col in ["discount_pct", "qty", "order_value_inr", "promised_delivery_days", "customer_prior_orders", "customer_prior_returns", "list_price_inr", "warranty_months"]:
        # Unknown text becomes NaN; the imputer handles it.
        df[col] = pd.to_numeric(df.get(col), errors="coerce")
    # Expected value from catalogue price, qty and discount, used to detect unit bugs.
    expected = df["list_price_inr"] * df["qty"] * (1 - df["discount_pct"] / 100)
    # Oct-2025 orders came through the new gateway at 100x (paise, not rupees).
    paise_bug = (df["order_value_inr"] / expected) > 20
    # Fix by dividing those rows by 100; the ratio is exactly 100 in the data.
    df["order_value_clean"] = np.where(paise_bug, df["order_value_inr"] / 100, df["order_value_inr"])
    # Keep the flag so the API can surface it as a data-quality warning.
    df["value_unit_fixed"] = paise_bug
    # Smoothed return rate: base-rate prior (0.11) over orders+1 stops 1-of-1 reading as 100%.
    df["prior_return_rate"] = (df["customer_prior_returns"] + 0.11) / (df["customer_prior_orders"] + 1)
    # Days since product launch; new SKUs can carry early defects.
    df["product_age_days"] = (placed - pd.to_datetime(df["launch_date"], errors="coerce")).dt.days
    # Days since customer signup.
    df["customer_tenure_days"] = (placed - pd.to_datetime(df["signup_date"], errors="coerce")).dt.days
    # Hour of day for impulse-buy signal.
    df["order_hour"] = placed.dt.hour
    # Pincode 000000 is the system default for walk-ins, not a location.
    # Pincode as a number; text or blanks become NaN.
    pin = pd.to_numeric(df["delivery_pincode"], errors="coerce")
    # Only the 000000 sentinel means walk-in; a pincode the caller left out is unknown, not a walk-in.
    df["is_walkin"] = np.select([pin.eq(0), pin.isna()], ["Y", "unknown"], "N")
    # Notes are free text; strip numbers so "Gate code 4725" and "Gate code 6434" share a bucket.
    note = df.get("delivery_note", pd.Series("", index=df.index)).fillna("").astype(str)
    # Collapse every landmark variant into one bucket, and cap length to drop pasted junk.
    df["note_kind"] = note.str.replace(r"\d+", "#", regex=True).str.replace(r"^Landmark:.*", "Landmark", regex=True).str.slice(0, 40)
    # Missing categoricals get an explicit level so the encoder never sees NaN.
    for col in CATEGORICAL:
        # "unknown" is a valid, learnable level.
        df[col] = df.get(col, pd.Series(np.nan, index=df.index)).fillna("unknown").astype(str)
    # merge() resets the index; restore the caller's index so rows stay aligned with labels.
    df.index = orders.index
    # Return only the agreed columns plus a few for explanations, in a fixed order.
    return df[NUMERIC + CATEGORICAL + ["value_unit_fixed", "order_value_inr"]]
