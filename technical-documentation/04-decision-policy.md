# 04. Decision policy

The model outputs a probability. The policy turns it into an action using costs from ops-policy §4 and §7. Constants live in `kestrel/train.py` and are saved into the model bundle, so the API and the batch use the same numbers.

| Constant | Value | Source |
|---|---|---|
| `RETURN_COST` | Rs 1,150 per return (on top of the refund) | ops-policy §4 (Finance figure, not the Rs 600 in the email) |
| `CALL_COST` | Rs 45 per completed call | ops-policy §4 |
| `CALL_EFFECT` | 0.35 of would-be returns prevented by a call | ops-policy §7 pilot |
| `HOLD_CANCEL` | 0.12 of orders held over 24h are cancelled | ops-policy §7 |

## Break-even threshold

Calling an order with return probability `p` saves `p x CALL_EFFECT x RETURN_COST` on average and costs `CALL_COST`. Call when the saving exceeds the cost:

```
p x 0.35 x 1150 > 45
p > 45 / (0.35 x 1150) = 45 / 402.5 = 0.1118
```

`CALL_THRESHOLD` is derived, not tuned on validation, so it cannot overfit. Per-order expected saving is returned by the API as `expected_saving_inr = score x 0.35 x 1150 - 45` when a call is recommended.

## Risk bands and actions (`kestrel/predict.py:predict_one`)

| Band | Score | Action |
|---|---|---|
| low | < 0.1118 | Dispatch normally |
| medium | 0.1118 to < 0.30 | Confirmation call before dispatch (do not hold) |
| high | >= 0.30 (`HIGH_BAND`) | Priority confirmation call before dispatch (do not hold) |

`HIGH_BAND = 0.30` marks the top band; the validation top decile averaged a 0.423 score with 40.8% returned.

**Shield rule:** if `shield_member = Y` and a call is recommended, the action adds "Shield member: be courteous, never delay dispatch". No action ever holds an order.

## Policy comparison on validation (2,126 orders, 245 returns, 3 months)

| Policy | Orders acted on | Result |
|---|---|---|
| Do nothing | 0 | Return cost Rs 2,81,750 |
| **Call model-flagged (p >= 0.1118)** | 659 called, 164 returns caught, 57.4 prevented | **Net saving Rs 36,355** |
| Call everyone | 2,126 | Net saving Rs 2,942 |
| Hold model-flagged | 659 held, 275 of them Shield | Return cost avoided Rs 22,632; good-order revenue lost Rs 6,58,632 |

Call-model arithmetic: 0.35 x 164 x 1,150 - 659 x 45 = 66,010 - 29,655 = 36,355. Annualised at 700 orders/month: about Rs 1.44 lakh/year. The hold loss is revenue, not margin (margin is not in the pack); even at a 10% margin the lost profit is about 3x the return cost avoided. Hence: call, never hold.

On the test file the model would call 679 of 2,096 orders and expects 241.8 returns.

## Sensitivity to the call effect

The threshold depends on the unmeasured call effect `e`:

```
threshold(e) = 45 / (e x 1150)
```

| Call effect `e` | Threshold |
|---|---|
| 0.35 (assumed) | 0.1118 |
| 0.15 | 0.261 |

If calls prevent only 15%, fewer orders clear break-even and the saving shrinks. To change the assumption, see [07-operations-runbook.md](07-operations-runbook.md#updating-call_effect).

## A/B test to measure the call effect

The 35% comes from a small pilot, so measure it. Call a random half of flagged orders, leave the other half alone, compare return rates.

- About 220 orders are flagged per month (659 / 3 months on validation, scaled to 700 orders/month).
- About 330 orders per arm are needed for a reliable answer, so about 660 flagged orders, roughly 3 months.
- Check after two weeks only that calls run smoothly, not whether they work.
- If the measured effect is below about 20%, narrow calls to the high band; above 35%, widen.
