# Kestrel Home: returns risk at dispatch

[![CI](https://github.com/MallamTeja/oa-banao/actions/workflows/ci.yml/badge.svg)](https://github.com/MallamTeja/oa-banao/actions/workflows/ci.yml)
[![CodeQL](https://github.com/MallamTeja/oa-banao/actions/workflows/codeql.yml/badge.svg)](https://github.com/MallamTeja/oa-banao/actions/workflows/codeql.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Python 3.12](https://img.shields.io/badge/python-3.12-blue.svg)

**Live demo: <https://oa-banao.vercel.app>** (ops screen) · API docs: <https://oa-banao.vercel.app/docs> · Health: <https://oa-banao.vercel.app/health>

Scores each order before dispatch for how likely it is to come back. It tells the warehouse what to do (dispatch normally or make a confirmation call) and why, in plain words. Local scikit-learn model: no paid API key and Rs 0 per prediction.

| Result (chronological holdout, Apr–Jun 2026, 2,126 orders) | Value |
|---|---|
| ROC-AUC | **0.786** (95% CI 0.753–0.815) vs 0.5 random |
| PR-AUC | **0.412** vs 0.115 random |
| Call-not-hold policy, net | **+Rs 36,355 / quarter** (≈ Rs 1.44 lakh / year at 700 orders/month) |
| Cost per prediction | Rs 0 (no paid API calls) |

- Client memo (the decision, the number, the rupees): [MEMO.md](MEMO.md)
- Evidence it works and how often it doesn't: [technical-documentation/evidence.md](technical-documentation/evidence.md)
- Submission file: [predictions.csv](predictions.csv) (`order_id,score`, higher = more likely returned, 2,096 rows)

## Quick start (clean machine, no API key)

Needs Python 3.12+ (the pinned numpy 2.5.5 requires it). The trained model is committed in `models/model.joblib`, so the service runs **without** the data pack.

```bash
python -m venv .venv
# Windows (PowerShell):   .venv\Scripts\Activate.ps1
# macOS / Linux:          source .venv/bin/activate
pip install -r requirements.txt
python -m uvicorn app.main:app --port 8000
```

Open <http://localhost:8000>. Fill in one order and press **Check risk**. API docs are at `/docs`.

## The endpoint

`POST /predict` takes one order as a JSON object. `GET /health` returns `{"status": "ok", "model_loaded": true}`.

```bash
curl -s -X POST http://localhost:8000/predict -H "Content-Type: application/json" -d '{
  "order_id": "KO2610504", "order_placed_at": "2026-07-01 00:51", "customer_id": "KC105196",
  "sku": "KH-IC-03", "sales_channel": "web", "payment_mode": "prepaid_upi", "discount_pct": 13,
  "qty": 1, "order_value_inr": 3521.76, "promised_delivery_days": 7, "delivery_pincode": "440378",
  "is_gift": "N", "customer_prior_orders": 2, "customer_prior_returns": 1,
  "delivery_note": "Office address, weekdays only"}'
```

Real response (first row of `data/test_unlabelled.csv`, data pack present):

```json
{
  "order_id": "KO2610504",
  "score": 0.0944,
  "risk_band": "low",
  "action": "Dispatch normally",
  "expected_saving_inr": 0.0,
  "reasons": [
    "Raises risk: Customer returned 1 of 2 earlier orders",
    "Lowers risk: Paid upfront (prepaid upi)"
  ],
  "warnings": []
}
```

The same order changed to COD, a robot vacuum, a gift, and 2 returns in 3 earlier orders scores `0.8177`. The action becomes `"Priority confirmation call before dispatch (do not hold)"` with reasons for prior returns, COD and gift.

Notes:
- Only `sku` is required. Missing fields are imputed and listed as unknown.
- Customer facts (Shield, state, signup date) come from `data/customers.csv` if present. Otherwise pass `shield_member`, `state` and `signup_date` in the record. If you don't, the response warns that Shield status was treated as unknown.
- `pickup_scheduled_at` and `last_service_event_type` are ignored, with a warning (see leakage below).
- Bad input returns 422 with a readable message. A missing model returns 503.

## Retrain and test

Retraining needs the client data pack. It is not in this repo (see "Data handling"). Copy the pack's CSVs into `data/`, then:

```bash
python -m kestrel.train     # rewrites models/model.joblib, predictions.csv, reports/metrics.json
python -m pytest -q         # 4 API tests: health, page, bad input, one prediction
```

`kestrel.train` prints a one-line summary. Every number in the memo and evidence traces to `reports/metrics.json`.

## Repo map

| Path | What |
|---|---|
| `kestrel/features.py` | Cleaning + features. One module shared by training, batch scoring and the API, so there is no train/serve skew |
| `kestrel/train.py` | Dedupe, time split, fit, bootstrap, rupee policy simulation, error analysis, final refit, writes all outputs |
| `kestrel/predict.py` | Scores one record; turns coefficients into reasons; picks the action |
| `app/main.py`, `app/static/index.html` | FastAPI service and the single ops screen |
| `models/model.joblib` | Fitted pipeline + product catalog + explanation data. No customer rows |
| `reports/metrics.json` | Every metric, machine-readable |
| `tests/test_api.py`, `tests/test_predict.py` | Endpoint contract + regression tests for bugs found in an adversarial review (20 tests) |
| `technical-documentation/` | Architecture, data, model, decision policy, API, deployment/CI and runbook docs, plus evidence and the clean-room review log |
| `index.py`, `.vercelignore`, `.python-version` | Vercel entrypoint; client data excluded from deploys |
| `.github/workflows/ci.yml` | Lint (ruff) → tests → boot the server and score an order → validate `predictions.csv` shape |
| `.github/workflows/codeql.yml`, `.github/dependabot.yml` | CodeQL (Python + Actions); Dependabot for pip and Actions. sklearn/numpy/scipy/joblib/pandas bumps are blocked because they would break the pickled model |

## CI/CD

- **CI** on every PR and push to `main`: `ruff check` → `pytest` (runs without `data/`, proving the committed model serves on its own) → smoke test that boots `uvicorn` and scores the README example → `predictions.csv` shape check (header, 2,096 unique ids, scores in [0, 1]).
- **Security:** CodeQL `security-extended` weekly and on every change; Dependabot weekly; secret scanning and push protection enabled; read-only CI token; actions pinned by SHA.
- **Deploy:** Vercel (Python on Fluid compute). `index.py` re-exports the FastAPI app. `data/` is in `.vercelignore`, so client data never leaves the machine. Customer facts come from the request (the screen sends Shield status, state and signup date).

## Key decisions

- **Dropped `pickup_scheduled_at` and `last_service_event_type`.** Both are written after a return is raised. The pickup flag alone scores validation ROC-AUC 0.974, and a model using both reaches about 99% accuracy. At dispatch these fields are empty or `NONE`/`INSTALL_BOOKED`, and `INSTALL_BOOKED` never appears in train. This is how a "95% model" would have been faked.
- **Removed 651 duplicate orders** (partner-feed re-imports, kept the CRM copy). Twins would land on both sides of the split and inflate the score. 11,155 rows became 10,504.
- **Fixed 700 Oct-2025 order values stored in paise** (100x). A row is fixed when value exceeds 20x the catalog price × qty × discount. The API flags the fix when it applies.
- **Pincode `000000` became a walk-in flag**, not a location.
- **Chronological validation.** Fit Apr 2025–Mar 2026 (8,378 orders), validate Apr–Jun 2026 (2,126). This mirrors the hidden test (Jul–Sep 2026). A random split would leak the future.
- **ROC-AUC + rupees, not accuracy.** The deliverable is a ranking score. Accuracy is 88.5% for "predict nobody returns", against our 89.4%.
- **Logistic regression over gradient boosting.** It scored better on the time split (0.786 vs 0.762), and its coefficients become the reasons shown to ops.
- **Call, not hold.** The call threshold is break-even from policy costs: call when p > 45 / (0.35 × 1,150) = 11.2%. It is derived, not tuned. Holding the same orders loses far more revenue to cancellations than it saves.
- **Shield members: never hold.** The screen adds "Shield member: be courteous, never delay dispatch" to every flagged Shield order.
- **Data handling.** `data/` is git-ignored because ops-policy §10 forbids uploading customer data to public repos. The repo is public, so it holds code, the model (coefficients + product catalog) and `predictions.csv` only.

## Results (validation, Apr–Jun 2026, 2,126 orders, 245 returns)

| Metric | Model | Baseline |
|---|---|---|
| ROC-AUC | **0.786** (95% CI 0.753–0.815) | 0.5 random |
| PR-AUC | 0.412 | 0.115 random |
| Brier score | 0.085 | n/a |
| Accuracy at 0.5 | 89.4% | 88.5% "nobody returns" |
| Returns caught at call threshold | 164 of 245 (67%) with 659 calls | n/a |
| Net saving, call policy | +Rs 36,355 over 3 months | +Rs 2,942 calling everyone |

Expected hidden-test ROC-AUC is about 0.78 (plausible 0.75–0.81). Reasoning is in [technical-documentation/evidence.md](technical-documentation/evidence.md).

## Limitations

Covered in [technical-documentation/evidence.md](technical-documentation/evidence.md#10-whats-wrong-with-it). The main ones:
- The 35% call effect comes from a small pilot, not from us.
- Hold losses use revenue, not margin.
- The final model is refit on all history and was not re-validated.
- No auth or drift monitoring on the API. Rate limiting (60/min per IP) and a 16 KB body cap are in place, but the limiter is per instance, not global.
