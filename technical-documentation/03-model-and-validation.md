# 03. Model and validation

## Training process (`python -m kestrel.train`, `kestrel/train.py:main`)

| Step | What happens | Code |
|---|---|---|
| 1. Load | Read `customers.csv`, `products.csv`, `train.csv` (11,155 rows) | `features.load_reference`, `pd.read_csv` |
| 2. Dedupe | Drop 651 partner-feed twins, keep CRM copy (10,504 rows). Runs before the split so a twin cannot land in both folds | `features.dedupe_orders` |
| 3. Features | Clean and build 22 columns (20 model inputs plus `value_unit_fixed`, `order_value_inr` for warnings) | `features.build_features` |
| 4. Time split | Fit: orders before `VALIDATION_START = 2026-04-01` (8,378). Validate: Apr-Jun 2026 (2,126) | `fit_mask`, `val_mask` |
| 5. Fit | Fit the pipeline on the fit rows only | `make_model().fit` |
| 6. Validate | ROC-AUC, PR-AUC, Brier, accuracy, leaky-flag AUC on validation | `sklearn.metrics` |
| 7. Bootstrap | 1,000 resamples of validation rows, seed 0, 95% interval on ROC-AUC | `bootstrap_auc` |
| 8. Policy simulation | Rupee outcome of call-model, call-everyone, hold-model on real validation outcomes | `simulate_policies` |
| 9. Error analysis | Segment AUCs, missed-return profile, calibration by decile | `error_analysis` |
| 10. Model comparison | Same split: logistic regression at C 0.1/0.3/1/3, HistGradientBoosting | `compare_models` |
| 11. Refit | Fresh pipeline fitted on all 10,504 rows | `make_model().fit(X, y)` |
| 12. Score test | Score `test_unlabelled.csv` (2,096) with the same `build_features` | `final.predict_proba` |
| 13. Save | `predictions.csv`, `reports/metrics.json`, `models/model.joblib` (model, product catalogue, explanation data, threshold, costs) | `joblib.dump`, `explain_reference` |

## Why a chronological split

The hidden test is Jul-Sep 2026, after all training data. A random split would let the model see future months and overstate performance. Validating on the last three months of train asks the same question the test asks: does the past predict the next quarter. Validation rows are never used for fitting or tuning.

## Pipeline (`train.py:make_model`)

| Stage | Setting | Why |
|---|---|---|
| Numeric | `SimpleImputer(median)` then `StandardScaler` | Robust to NaNs from unknown keys; scaled coefficients are comparable for explanations |
| Categorical | `OneHotEncoder(handle_unknown="ignore", min_frequency=20)` | Unseen levels at serve time do not crash; rare levels pooled |
| Classifier | `LogisticRegression(C=0.3, max_iter=2000)` | Mild L2, set by hand, not searched |

58 encoded features plus an intercept give 59 parameters. The bundle is 14 KB. Logistic regression also makes per-order explanations exact: each feature's contribution is `coef x (encoded value - training mean)` (`predict.py:_contributions`).

## Model comparison (`model_comparison_val_auc`)

| Model | Validation ROC-AUC |
|---|---|
| LogReg C=0.1 | 0.7862 |
| **LogReg C=0.3 (shipped)** | **0.7856** |
| LogReg C=1.0 | 0.7853 |
| LogReg C=3.0 | 0.7852 |
| HistGradientBoosting | 0.7616 |

AUC is flat across C, so the choice of C does not matter. That is the honest claim; C was not tuned. Boosting is worse on this split and harder to explain.

## Evaluation

Validation: 2,126 orders, 245 returns, return rate 0.1152.

| Metric | Measures | Why chosen | Value | Baseline |
|---|---|---|---|---|
| ROC-AUC | Ranking: chance a random return outscores a random keeper | Ops acts on a ranked list | **0.7856** (95% CI 0.7534-0.8150) | 0.500 random |
| PR-AUC | Precision across recall on the rare class | Sensitive to the 11.5% minority | **0.4117** | 0.1152 random (3.6x) |
| Brier score | Mean squared error of probabilities | The call rule compares the score to a rupee break-even, so scores must be calibrated | **0.085** | n/a |
| Accuracy at 0.5 | Share correct at a 0.5 cut | Reported only to show why it misleads | 0.8942 | 0.8848 for "nobody returns" |
| Leaky pickup flag AUC | AUC of `pickup_scheduled_at` present | Proves the banned field is a post-outcome leak | 0.9737 | not usable at dispatch |
| Net saving (call policy) | Rupees on validation outcomes | The business metric | Rs 36,355 / 3 months | Rs 2,942 call-everyone |

### Calibration by decile

Mean score vs actual rate stays within 3 points in every decile; the top decile is 0.423 predicted vs 0.408 actual, the largest gap is decile 9 (0.200 vs 0.226). Full table: [evidence.md §4](evidence.md).

### Error analysis summary

- Weakest families: Robot Vacuum AUC 0.709, Water Purifier 0.734. Best: Air Fryer 0.861.
- Every payment-mode and Shield segment ranks below the overall 0.786; part of the overall ranking comes from separating those segments.
- Shield members are slightly under-predicted (mean score 0.178 vs actual 0.205).
- Missed returns: 81 of 245 (33.1%) score below the threshold. 96.3% of them had no prior returns, 32.1% were first orders. The data has no signal for a clean-history customer who returns.

## Reproducibility

Retraining is deterministic: no random split, fixed bootstrap seed, `random_state=0` for boosting. Two retrains produced byte-identical SHA-256 for `predictions.csv`, `metrics.json` and `model.joblib`, matching the committed copies ([verification.md](verification.md), check 4).

## Known limits

- **The final refit is not separately validated.** Only the fit-on-earlier-months model was. The refit sees 12 more weeks of data with the same recipe.
- Expected hidden-test ROC-AUC is about 0.78 (plausible range 0.75-0.81), shaded down for drift (`INSTALL_BOOKED` appearing, seasonality).
- Reasons are linear contributions worded by template; they are approximate, not causal.
- The 35% call effect is assumed from a small pilot (see [04-decision-policy.md](04-decision-policy.md)).
