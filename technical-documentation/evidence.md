# Evidence: does it work, and how often doesn't it

Every number here comes from `reports/metrics.json`, written by `python -m kestrel.train`, or from arithmetic shown inline.

## 1. How it was tested

- **Data:** `train.csv` had 11,155 rows. After removing 651 partner-feed duplicates, 10,504 orders remained. Return rate is 11.4%.
- **Split by time, not at random.** The model was fitted on Apr 2025–Mar 2026 (8,378 orders) and judged on Apr–Jun 2026 (2,126 orders, 245 returns, 11.5%). The hidden test is Jul–Sep 2026, so this split asks the same question: does the past predict the next quarter? The validation months were not used for any fitting or tuning. The regularisation strength (C=0.3) was set by hand, not tuned; validation AUC is flat from C=0.1 to 3 (0.785-0.786), and gradient boosting scored 0.762 on the same split (`model_comparison_val_auc` in metrics.json).
- **Features available at dispatch only.** `pickup_scheduled_at` and `last_service_event_type` are excluded (section 3).
- **Uncertainty:** 1,000 bootstrap resamples of the validation orders give the 95% interval on ROC-AUC.
- **Final model:** after validation, refit on all 10,504 orders to score `test_unlabelled.csv` (2,096 orders).

## 2. Headline metrics vs baselines

| | ROC-AUC | PR-AUC | Accuracy at 0.5 | Usable at dispatch? |
|---|---|---|---|---|
| Random scores | 0.500 | 0.115 | n/a | yes |
| "Nobody returns" | 0.500 | 0.115 | **88.5%** | yes |
| **This model** | **0.786** (95% CI 0.753–0.815) | **0.412** | 89.4% | yes |
| Pickup flag alone (leaky) | 0.974 | n/a | n/a | **no** |
| Model + both leaky fields | 0.999 | n/a | 99.1% | **no** |

Brier score is 0.085. The last row was measured once as a demonstration (same pipeline plus the two leaky fields, same split). It is not in `metrics.json`.

**Why not accuracy:** with 11.5% returns, doing nothing scores 88.5%. Our 89.4% looks almost the same, yet the model ranks returns far better (PR-AUC 3.6x random). The client acts on a ranked list at a cost threshold, so ROC-AUC measures the ranking and the rupee simulation measures the money.

## 3. The leakage trap

In train, 1,130 of the 1,200 orders with a pickup booked were returned. Of the 9,304 without one, 101 were returned. The pickup is booked *after* the customer raises a return. In the test file (the dispatch snapshot), `pickup_scheduled_at` is empty on all 2,096 rows. `last_service_event_type` holds only `NONE` (1,553) or `INSTALL_BOOKED` (543), a status that never occurs in train. A model using these fields would score about 99% on history and collapse on the test. Both fields are dropped at training time. The API ignores them and says so.

## 4. Calibration: does a 20% score mean 20% come back?

Validation orders sorted into 10 equal groups by score:

| Decile | Orders | Mean score | Actual return rate |
|---|---|---|---|
| 1 (lowest) | 213 | 1.4% | 0.9% |
| 2 | 213 | 2.4% | 3.3% |
| 3 | 212 | 3.6% | 3.3% |
| 4 | 213 | 4.7% | 4.7% |
| 5 | 212 | 6.0% | 6.6% |
| 6 | 213 | 7.7% | 8.9% |
| 7 | 212 | 10.1% | 11.8% |
| 8 | 213 | 13.4% | 12.2% |
| 9 | 212 | 20.0% | 22.6% |
| 10 (highest) | 213 | 42.3% | 40.8% |

Scores track reality within 3 points in every decile (the largest gap is decile 9: 20.0% vs 22.6%). This matters because the call rule compares the score with a rupee break-even. A miscalibrated score would call the wrong orders.

## 5. At the call threshold (p ≥ 11.2%)

Threshold = Rs 45 call / (0.35 prevention × Rs 1,150 return) = 0.1118. It is derived from ops-policy §4 and §7, not tuned on validation.

| | Actually returned | Not returned | Total |
|---|---|---|---|
| **Called** | 164 (caught) | 495 (false alarm) | 659 |
| **Not called** | 81 (missed) | 1,386 | 1,467 |
| **Total** | 245 | 1,881 | 2,126 |

- Precision 164 / 659 = 24.9%, about 2.5 in 10 flagged orders return (base rate 11.5%).
- Recall 164 / 245 = 66.9%. **It misses 1 return in 3.**
- False alarms 495 / 1,881 = 26.3% of good orders get a call. A call is cheap and polite. A hold is not, which is why the action is a call.

## 6. Rupees: policy comparison on validation (3 months, 2,126 orders)

Assumptions: return Rs 1,150 (§4), call Rs 45 (§4), call prevents 35% of returns (§7 pilot), hold over 24h is cancelled 12% of the time (§7).

| Policy | Calculation | 3 months | Per month (÷3) |
|---|---|---|---|
| Do nothing | 245 × 1,150 return cost | −Rs 2,81,750 | −Rs 93,917 |
| **Call model-flagged** | 0.35 × 164 × 1,150 − 659 × 45 = 66,010 − 29,655 | **+Rs 36,355** | **+Rs 12,118** |
| Call everyone | 0.35 × 245 × 1,150 − 2,126 × 45 = 98,613 − 95,670 | +Rs 2,942 | +Rs 981 |
| Hold model-flagged: upside | 0.12 × 164 × 1,150 returns avoided | +Rs 22,632 | +Rs 7,544 |
| Hold model-flagged: downside | 12% of good held orders' value cancelled | −Rs 6,58,632 revenue | −Rs 2,19,544 revenue |

- Annualised at 700 orders/month: 36,355 / 2,126 = Rs 17.10 per order × 700 × 12 = **about Rs 1.44 lakh/year**.
- The hold would delay 275 Shield members in 3 months (42% of held orders).
- The hold downside is revenue, not margin. Margin is not in the pack. Even at a 10% margin the lost profit (about Rs 65,900) is about 3x the return cost avoided (Rs 22,632).

## 7. Where it is weak (segment ROC-AUC on validation)

| Segment | Orders | Actual rate | Mean score | ROC-AUC |
|---|---|---|---|---|
| Air Fryer | 300 | 10.7% | 13.1% | 0.861 |
| Induction Cooktop | 284 | 10.6% | 8.0% | 0.817 |
| Ceiling Fan | 320 | 7.2% | 6.4% | 0.811 |
| Room Heater | 316 | 13.3% | 11.3% | 0.769 |
| Mixer Grinder | 301 | 7.6% | 6.9% | 0.762 |
| Water Purifier | 269 | 12.6% | 13.4% | 0.734 |
| **Robot Vacuum** | 336 | 18.2% | 18.6% | **0.709** |
| COD | 655 | 19.8% | 18.3% | 0.751 |
| EMI | 268 | 11.2% | 8.8% | 0.773 |
| Prepaid card | 442 | 8.1% | 8.5% | 0.765 |
| Prepaid UPI | 761 | 6.4% | 7.4% | 0.752 |
| Shield member | 478 | 20.5% | 17.8% | 0.765 |
| Not Shield | 1,648 | 8.9% | 9.2% | 0.765 |
| App | 706 | 12.0% | 10.5% | 0.762 |
| Marketplace | 569 | 12.8% | 13.5% | 0.793 |
| Partner outlet | 269 | 9.7% | 9.0% | 0.789 |
| Web | 582 | 10.5% | 10.6% | 0.805 |

Every payment-mode and Shield segment ranks below the overall 0.786. Part of the overall ranking comes from *separating* those segments (COD vs prepaid, Shield vs not). Within one segment the model has less to work with. Robot vacuums and water purifiers return most and are ranked least well. Their returns are likely driven by things the data lacks (installation experience, home fit). Shield members are slightly under-predicted (17.8% vs 20.5%).

## 8. Who it misses

81 of 245 returns (33%) scored below the call threshold. Of those:
- **96%** had **no prior returns**.
- **32%** were **first-time customers**.

The strongest signal is the customer's return history (about 9% return rate at 0 prior returns, about 61% at 3+, in train). A clean-history customer who returns gives the model nothing to see. No amount of tuning fixes this with these columns. It needs new signals, such as product-page behaviour, delivery or installation feedback, or the content of the confirmation call itself.

## 9. Expected score on the hidden test

**ROC-AUC about 0.78, plausible range 0.75–0.81.** Validation gave 0.786 with a bootstrap interval of 0.753–0.815. I shade it slightly down for drift:
- `INSTALL_BOOKED` appears in 543 test rows and never in train. It is dropped here, but it signals a process change.
- Jul–Sep seasonality differs from Apr–Jun: room heaters are off-season, and validation does not cover monsoon months.
- The paise bug does not appear in test. That is harmless, since the fix only applies when the ratio is 100x.

On the upside, the final model is fitted on 12 more weeks of data (Apr–Jun 2026) than the validated one.

The model expects 241.8 returns in the 2,096 test orders (11.5%). It would call 679 of them (32.4%).

## 10. What's wrong with it

- **35% call effect is assumed.** It is from a small spring pilot, and I assume it applies uniformly across risk levels. If calls prevent only 15%, the threshold rises to 26% and the saving shrinks. The two-week randomised call test in the memo measures it.
- **Hold loss uses revenue, not margin**, and assumes the 12% who cancel are random among held orders.
- **The final model (refit on all history) was not itself re-validated.** Only the fit-on-earlier-months model was.
- **Reasons are approximate.** Each reason is a feature's linear contribution versus an average order, worded by template. "Delivery note pattern" is the one vague reason. The note text is used only as a stripped template bucket, not read for meaning.
- **Customer lookup at serve time** needs `data/customers.csv` locally. Without it, Shield status is unknown unless passed in the record, and the response warns.
- **No auth, rate limiting, logging of predictions, or drift monitoring** on the API.
- **The timestamp UTC issue** (ops-policy §9, legacy Zoho events) affects only the dropped columns, so it was not corrected.

## 11. What would change my mind / next experiments

1. **Randomised call test** (memo step 1). If the measured prevention is under about 20%, narrow the list to the top band (score ≥ 30%). If it is over 35%, widen it.
2. **A dispatch-time snapshot table.** Once the service system stops overwriting status, `INSTALL_BOOKED` and similar events become legitimate features.
3. **Product-specific models for robot vacuum and purifier** if the call test shows those returns are preventable. Today they have the weakest ranking.
4. **Re-check monthly** on newly labelled orders. If monthly ROC-AUC drops below 0.72, retrain.
