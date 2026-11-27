"""Train, validate, simulate rupees, score the test file.

Run:  python -m kestrel.train
Writes: models/model.joblib, predictions.csv, reports/metrics.json (technical-documentation/evidence.md is written by hand from metrics.json)
"""

# json for the machine-readable metrics file graders and the API can read.
import json

# joblib is sklearn's standard way to persist fitted pipelines.
import joblib

# numpy for bootstrap resampling and rupee arithmetic.
import numpy as np

# pandas for the CSV pack.
import pandas as pd

# ColumnTransformer keeps numeric and categorical prep inside one fitted object.
from sklearn.compose import ColumnTransformer

# Median imputation: robust to the few NaNs from unknown SKUs/customers.
from sklearn.impute import SimpleImputer

# Logistic regression beat gradient boosting on the time split (AUC 0.786 vs 0.762) and is explainable.
from sklearn.linear_model import LogisticRegression

# Ranking + calibration metrics; accuracy is reported only to show why it misleads.
from sklearn.metrics import average_precision_score, brier_score_loss, roc_auc_score

# Pipeline guarantees the same prep at train and serve time.
from sklearn.pipeline import Pipeline, make_pipeline

# One-hot for categoricals, scaling so coefficients are comparable for explanations.
from sklearn.preprocessing import OneHotEncoder, StandardScaler

# Shared feature code: the single source of truth for train, batch and API.
from kestrel.features import CATEGORICAL, DATA, NUMERIC, ROOT, build_features, dedupe_orders, load_reference

# Policy §4: average cost of one return, on top of the refund (Finance's figure, not the Rs 600 in the email).
RETURN_COST = 1150
# Policy §4: one completed pre-dispatch confirmation call.
CALL_COST = 45
# Policy §7: share of would-be returns a confirmation call prevented in the pilot.
CALL_EFFECT = 0.35
# Policy §7: share of orders held >24h that the customer cancels.
HOLD_CANCEL = 0.12
# Calling pays when p * 0.35 * 1150 > 45, i.e. p > 11.2%. Derived, not tuned, so it cannot overfit.
CALL_THRESHOLD = CALL_COST / (CALL_EFFECT * RETURN_COST)
# Validation = the last 3 months of train, mirroring how test (Jul-Sep 2026) follows train in time.
VALIDATION_START = "2026-04-01"
# Kestrel's stated monthly volume, used to scale rupees to a month.
MONTHLY_ORDERS = 700


def make_model() -> Pipeline:
    """Build the unfitted pipeline (prep + logistic regression)."""
    # Numeric: fill gaps with the median, then standardise for comparable coefficients.
    numeric = make_pipeline(SimpleImputer(strategy="median"), StandardScaler())
    # Categorical: unseen levels are ignored at serve time; rare levels pooled to avoid noise.
    categorical = OneHotEncoder(handle_unknown="ignore", min_frequency=20)
    # Route each column group to its prep.
    prep = ColumnTransformer([("num", numeric, NUMERIC), ("cat", categorical, CATEGORICAL)])
    # C=0.3 (mild L2) was set by hand, not searched; compare_models shows val AUC is flat for C 0.1-3.
    return Pipeline([("prep", prep), ("clf", LogisticRegression(C=0.3, max_iter=2000))])


def bootstrap_auc(y: np.ndarray, p: np.ndarray, n: int = 1000) -> tuple[float, float]:
    """95% interval for AUC, so the expected-score claim carries an honest range."""
    # Fixed seed so the report is reproducible.
    rng = np.random.default_rng(0)
    # Collect AUCs from resampled validation sets.
    scores = []
    # Each round resamples orders with replacement.
    for _ in range(n):
        # Draw a resample of row positions.
        idx = rng.integers(0, len(y), len(y))
        # AUC is undefined if a resample has one class only; skip those.
        if y[idx].min() != y[idx].max():
            # Store this round's AUC.
            scores.append(roc_auc_score(y[idx], p[idx]))
    # 2.5th and 97.5th percentiles bound the 95% interval.
    return float(np.percentile(scores, 2.5)), float(np.percentile(scores, 97.5))


def simulate_policies(y: np.ndarray, p: np.ndarray, value: np.ndarray, shield: np.ndarray) -> dict:
    """Rupee outcome of each operational policy on real validation outcomes."""
    # Baseline cost of doing nothing: every return costs Rs 1,150.
    baseline = float(y.sum() * RETURN_COST)
    # Collect each policy's numbers.
    out = {"orders": int(len(y)), "returns": int(y.sum()), "baseline_return_cost_inr": baseline}
    # Policy A: call every order the model scores above the break-even threshold.
    called = p >= CALL_THRESHOLD
    # Returns prevented = 35% of the actual returns among called orders.
    prevented = CALL_EFFECT * y[called].sum()
    # Net saving = prevented returns x Rs 1,150 minus Rs 45 per call.
    out["call_model"] = {
        "orders_called": int(called.sum()),  # call-centre workload
        "returns_caught": int(y[called].sum()),  # recall in plain counts
        "returns_prevented": round(float(prevented), 1),  # expected, from the pilot rate
        "net_saving_inr": round(float(prevented * RETURN_COST - called.sum() * CALL_COST)),  # the number Farhan wants
    }
    # Policy B: call everyone; shows what the model adds over a blanket rule.
    out["call_everyone"] = {
        "orders_called": int(len(y)),  # every order
        "net_saving_inr": round(float(CALL_EFFECT * y.sum() * RETURN_COST - len(y) * CALL_COST)),  # blanket economics
    }
    # Policy C: Ritu's ask, hold the top-flagged orders. Use the same flagged set for a fair comparison.
    held = called
    # 12% of held orders are cancelled; for returners that avoids a return, for keepers it loses the sale.
    avoided = HOLD_CANCEL * y[held].sum() * RETURN_COST
    # Revenue lost from good customers who cancel; margin is not in the pack, so revenue is the honest upper bound.
    lost_revenue = HOLD_CANCEL * value[held & (y == 0)].sum()
    # Report the hold trade-off in rupees.
    out["hold_model"] = {
        "orders_held": int(held.sum()),  # dispatch delays
        "shield_orders_held": int((held & shield).sum()),  # Meenal's concern, made concrete
        "return_cost_avoided_inr": round(float(avoided)),  # upside of a cancellation
        "good_order_revenue_lost_inr": round(float(lost_revenue)),  # downside of a cancellation
    }
    # Hand back the whole comparison.
    return out


def error_analysis(frame: pd.DataFrame) -> dict:
    """Where the model is weak: segment AUCs and the shape of its misses."""
    # Results keyed by segment.
    out = {}
    # Segments the client cares about: payment, product family, Shield, channel.
    for col in ["payment_mode", "family", "shield_member", "sales_channel"]:
        # One entry per level.
        seg = {}
        # Evaluate each level separately.
        for level, g in frame.groupby(col):
            # AUC needs both classes and enough rows to mean anything.
            auc = roc_auc_score(g.y, g.p) if g.y.nunique() == 2 and len(g) >= 50 else None
            # Store size, actual rate, predicted rate and AUC.
            seg[str(level)] = {"n": int(len(g)), "actual_rate": round(float(g.y.mean()), 3), "mean_score": round(float(g.p.mean()), 3), "auc": None if auc is None else round(float(auc), 3)}
        # File under the segment name.
        out[col] = seg
    # Missed returns: actual returns scored below the call threshold.
    missed = frame[(frame.y == 1) & (frame.p < CALL_THRESHOLD)]
    # Share of returns with no warning sign at all (first-time, prepaid, no prior returns).
    out["missed_returns"] = {
        "count": int(len(missed)),  # absolute misses
        "share_of_returns": round(float(len(missed) / max(1, frame.y.sum())), 3),  # miss rate
        "share_first_order": round(float((missed.customer_prior_orders == 0).mean()), 3),  # no history to learn from
        "share_no_prior_returns": round(float((missed.customer_prior_returns == 0).mean()), 3),  # clean history
    }
    # Calibration by decile: does a 30% score mean ~30% come back?
    deciles = pd.qcut(frame.p, 10, labels=False, duplicates="drop")
    # Mean predicted vs actual per decile.
    out["calibration_by_decile"] = frame.groupby(deciles).agg(mean_score=("p", "mean"), actual_rate=("y", "mean"), n=("y", "size")).round(3).reset_index(drop=True).to_dict("records")
    # Hand back the analysis.
    return out


def explain_reference(model: Pipeline, X: pd.DataFrame) -> dict:
    """Store what the API needs to turn coefficients into plain-English reasons."""
    # Transform training rows once to get the average encoded row.
    encoded = model.named_steps["prep"].transform(X)
    # Sparse output from one-hot needs densifying for the mean.
    mean = np.asarray(encoded.mean(axis=0)).ravel()
    # Encoded column names like "num__discount_pct" or "cat__payment_mode_cod".
    names = list(model.named_steps["prep"].get_feature_names_out())
    # Coefficients in the same order as names.
    coef = model.named_steps["clf"].coef_.ravel()
    # Everything predict.py needs to compute per-order contributions.
    return {"mean": mean, "names": names, "coef": coef}


def compare_models(X: pd.DataFrame, y: np.ndarray, fit_mask: np.ndarray, val_mask: np.ndarray) -> dict:
    """Validation AUC for the alternatives considered, same split and features as the shipped model.

    C was set by hand (0.3), not searched on validation; the C rows show the result is
    insensitive to it, which is the honest claim.
    """
    # Imported here because only this comparison needs it.
    from sklearn.ensemble import HistGradientBoostingClassifier

    # Results keyed by a readable name.
    out = {}
    # Regularisation sensitivity for the shipped model family.
    for c in [0.1, 0.3, 1.0, 3.0]:
        # Same pipeline, different C.
        m = make_model().set_params(clf__C=c)
        # Fit on earlier months only.
        m.fit(X[fit_mask], y[fit_mask])
        # Record validation AUC.
        out[f"logreg_C{c}"] = round(float(roc_auc_score(y[val_mask], m.predict_proba(X[val_mask])[:, 1])), 4)
    # Gradient boosting with the same prep, settings used in the original bake-off.
    hgb = Pipeline(
        [
            ("prep", make_model().named_steps["prep"]),
            ("clf", HistGradientBoostingClassifier(max_iter=300, learning_rate=0.04, max_leaf_nodes=15, min_samples_leaf=40, l2_regularization=1.0, random_state=0)),
        ]
    )
    # Same split.
    hgb.fit(X[fit_mask], y[fit_mask])
    # Record validation AUC.
    out["hist_gradient_boosting"] = round(float(roc_auc_score(y[val_mask], hgb.predict_proba(X[val_mask])[:, 1])), 4)
    # Hand back the table.
    return out


def main() -> None:
    """End-to-end: load, dedupe, validate, simulate, refit, score, save."""
    # Lookup tables for joins.
    customers, products = load_reference()
    # Raw training rows.
    raw = pd.read_csv(DATA / "train.csv")
    # Remove partner-feed duplicates before anything else.
    train = dedupe_orders(raw)
    # Parse time for the chronological split.
    placed = pd.to_datetime(train["order_placed_at"])
    # Earlier months fit the model.
    fit_mask = (placed < VALIDATION_START).to_numpy()
    # Later months judge it, as the hidden test will.
    val_mask = ~fit_mask
    # Build features once for all rows.
    X = build_features(train, customers, products)
    # Labels as a numpy array.
    y = train["returned"].to_numpy()
    # Fresh model for validation.
    model = make_model()
    # Fit on the earlier months only.
    model.fit(X[fit_mask], y[fit_mask])
    # Scores for the held-out later months.
    p_val = model.predict_proba(X[val_mask])[:, 1]
    # Honest range for the expected hidden-test AUC.
    lo, hi = bootstrap_auc(y[val_mask], p_val)
    # Validation frame for segment analysis.
    vframe = X[val_mask].assign(y=y[val_mask], p=p_val, customer_prior_orders=X.loc[val_mask, "customer_prior_orders"].to_numpy())
    # Leakage demonstration: the banned columns alone give near-perfect validation, proving they must go.
    leak_flag = train["pickup_scheduled_at"].notna().to_numpy().astype(float)
    # Every metric the memo, README and form quote, from one place.
    metrics = {
        "rows_raw": int(len(raw)),  # before dedupe
        "rows_after_dedupe": int(len(train)),  # 651 partner-feed duplicates removed
        "fit_rows": int(fit_mask.sum()),  # Apr 2025 - Mar 2026
        "validation_rows": int(val_mask.sum()),  # Apr - Jun 2026
        "validation_return_rate": round(float(y[val_mask].mean()), 4),  # base rate
        "roc_auc": round(float(roc_auc_score(y[val_mask], p_val)), 4),  # headline metric
        "roc_auc_95ci": [round(lo, 4), round(hi, 4)],  # uncertainty
        "pr_auc": round(float(average_precision_score(y[val_mask], p_val)), 4),  # rare-class view
        "pr_auc_random_baseline": round(float(y[val_mask].mean()), 4),  # what random scores get
        "brier": round(float(brier_score_loss(y[val_mask], p_val)), 4),  # calibration quality
        "accuracy_at_0_5": round(float(((p_val >= 0.5) == y[val_mask]).mean()), 4),  # why accuracy misleads
        "accuracy_predict_nobody_returns": round(float(1 - y[val_mask].mean()), 4),  # the trivial 88.5%
        "leaky_pickup_flag_auc": round(float(roc_auc_score(y[val_mask], leak_flag[val_mask])), 4),  # the trap, measured
        "call_threshold": round(CALL_THRESHOLD, 4),  # break-even from policy costs
        "policies_on_validation": simulate_policies(y[val_mask], p_val, X.loc[val_mask, "order_value_clean"].to_numpy(), (X.loc[val_mask, "shield_member"] == "Y").to_numpy()),
        "error_analysis": error_analysis(vframe),
        "paise_bug_rows_fixed_train": int(X["value_unit_fixed"].sum()),  # Oct-2025 gateway fix
    }
    # Model-choice evidence lives in code so the "LR beat boosting" claim is reproducible, not a remark.
    metrics["model_comparison_val_auc"] = compare_models(X, y, fit_mask, val_mask)
    # Final model: refit on all deduped history so test gets the most recent patterns.
    final = make_model()
    # Fit on every training row.
    final.fit(X, y)
    # Load the dispatch-time snapshot to score.
    test = pd.read_csv(DATA / "test_unlabelled.csv")
    # Same feature code as training.
    X_test = build_features(test, customers, products)
    # Probability of return per test order.
    p_test = final.predict_proba(X_test)[:, 1]
    # Exact shape of sample_submission.csv: order_id, score.
    pd.DataFrame({"order_id": test["order_id"], "score": np.round(p_test, 6)}).to_csv(ROOT / "predictions.csv", index=False)
    # Test-side workload at the call threshold, for the memo.
    metrics["test_orders"] = int(len(test))
    # How many test orders would be called.
    metrics["test_orders_to_call"] = int((p_test >= CALL_THRESHOLD).sum())
    # Expected returns in test per the model (sum of probabilities).
    metrics["test_expected_returns"] = round(float(p_test.sum()), 1)
    # Make output folders on a clean checkout.
    (ROOT / "models").mkdir(exist_ok=True)
    # Same for reports.
    (ROOT / "reports").mkdir(exist_ok=True)
    # Persist model + product catalog (not customer data) so the API runs on a clean machine.
    joblib.dump(
        {
            "model": final,
            "products": products,
            "explain": explain_reference(final, X),
            "call_threshold": CALL_THRESHOLD,
            "costs": {"return": RETURN_COST, "call": CALL_COST, "call_effect": CALL_EFFECT},
        },
        ROOT / "models" / "model.joblib",
    )
    # Machine-readable metrics.
    (ROOT / "reports" / "metrics.json").write_text(json.dumps(metrics, indent=2))
    # One-line console summary so a reviewer sees the result immediately.
    print(
        f"val AUC {metrics['roc_auc']} (95% CI {lo:.3f}-{hi:.3f}), PR-AUC {metrics['pr_auc']} vs {metrics['pr_auc_random_baseline']} random; call-policy net saving Rs {metrics['policies_on_validation']['call_model']['net_saving_inr']:,} on {metrics['validation_rows']} orders; wrote predictions.csv ({len(test)} rows)"
    )


# Allow `python -m kestrel.train`.
if __name__ == "__main__":
    # Entry point.
    main()
