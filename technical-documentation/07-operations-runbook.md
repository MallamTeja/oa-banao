# 07. Operations runbook

## Retrain

Needs the client pack in `data/` (`train.csv`, `test_unlabelled.csv`, `customers.csv`, `products.csv`).

1. Place new labelled orders in `data/train.csv` (same columns). Keep `returned` only for orders whose return window has closed.
2. Run `python -m kestrel.train`. It prints validation AUC, CI, PR-AUC, net saving and the predictions row count.
3. Review `git diff reports/metrics.json`. Compare `roc_auc`, `brier`, `calibration_by_decile`, `policies_on_validation.call_model.orders_called` and `net_saving_inr` with the previous run.
4. Run `pytest -q` and boot the server once (`python -m uvicorn app.main:app`).
5. Commit `models/model.joblib`, `reports/metrics.json`, `predictions.csv` together. A push to `main` deploys.

Move `VALIDATION_START` in `kestrel/train.py` forward so validation stays the most recent three months.

The running API reloads the model when the file's mtime changes (`predict.py:_bundle`), so a local server needs no restart.

## Updating `CALL_EFFECT`

When the A/B test ([04-decision-policy.md](04-decision-policy.md)) measures the real call effect:

1. Set `CALL_EFFECT` in `kestrel/train.py`. `CALL_THRESHOLD = CALL_COST / (CALL_EFFECT x RETURN_COST)` follows automatically.
2. Update the threshold literal `0.1118` in `tests/test_predict.py::test_call_threshold_matches_policy_costs`.
3. Retrain (steps above). The new threshold and costs are saved into the bundle, so the API picks them up.
4. Update the threshold quoted in the README, MEMO and these docs.

Example: at `CALL_EFFECT = 0.15` the threshold becomes 0.261.

## What to monitor

Nothing below is automated yet; the service does not log predictions. Add prediction logging first.

| Signal | How | Alert when |
|---|---|---|
| Score distribution | Daily mean score and share above 0.1118 | Flag rate moves well away from about 31% (659 / 2,126 on validation) |
| Calibration | Monthly, on newly labelled orders, mean score vs actual by decile | Any decile off by more than about 5 points |
| Ranking | Monthly ROC-AUC on labelled orders | Below 0.72: retrain |
| Input drift | Category mix (payment mode, family, channel, Shield share), unknown SKU rate, null rates | New levels or large shifts |
| Process change | Share of `last_service_event_type = INSTALL_BOOKED` (543 test rows, never in train) | Growing share: dispatch process changed |
| Data quality | Count of paise-fix warnings | Any: the gateway bug is back |
| Call outcomes | Calls made, completed, returns among called vs uncalled | Needed to validate `CALL_EFFECT` |
| Service | `/health` `model_loaded`, 5xx rate, latency | `model_loaded:false` or any 500 |

## Failure modes

| Symptom | Cause | Fix |
|---|---|---|
| `/predict` 503, `/health` `model_loaded:false` | `models/model.joblib` missing | Restore from git (`git checkout origin/main -- models/model.joblib`) or retrain with `data/` |
| Unpickling error or warnings after a dependency bump | sklearn/numpy/scipy/joblib/pandas version differs from training | Revert the pin, or retrain under the new pins and commit the model |
| Many responses warn "Customer not found..." | No `data/customers.csv` and caller omits customer fields | Send `shield_member`, `state`, `signup_date` (the ops screen does) |
| `python -m kestrel.train` raises `FileNotFoundError` | Client pack not in `data/` | Place the pack locally; it is never in git |
| 500 "Could not score this order" | Unexpected bug | Read the server log (`kestrel.api` logger) for the traceback |
| 422 on a real order | Value outside `predict.py:LIMITS` | Check the source system; widen a limit only with evidence |
| Flag rate jumps after deploy | Feature or pin change | Compare `metrics.json` diff; roll back the deploy |

## Pickle safety

`joblib.load` can execute code. The model is only ever loaded from this repo's own training output. Never replace `models/model.joblib` with a file from email, a ticket or an upload. Review model changes like code: they arrive only through a commit that also changes `reports/metrics.json`.

## Handover checklist

- [ ] Repository access and Vercel project ownership transferred.
- [ ] Client data pack stored outside git by the owning team (ops-policy §10).
- [ ] Authenticated gateway in front of the API, and a global rate limit (Vercel Firewall or shared store) to replace the per-instance limiter.
- [ ] Prediction logging enabled (order id, score, action, model version).
- [ ] Monthly retrain owner and calendar set; `VALIDATION_START` rule understood.
- [ ] A/B call test running; result feeds `CALL_EFFECT`.
- [ ] Payment-gateway paise bug fixed at source.
- [ ] Dispatch-day snapshot of order status kept, so service events become usable features.
- [ ] Security alerts (Dependabot, CodeQL, secret scanning) routed to a named owner.
