# 05. API reference

Base URL (live): `https://oa-banao.vercel.app`. Local: `http://localhost:8000`. Interactive OpenAPI UI at `/docs`. Implementation: `app/main.py`, scoring in `kestrel/predict.py:predict_one`.

Per-IP rate limit on `POST /predict`: 60 requests per 60 s (429 + `Retry-After`); request bodies capped at 16 KB (413). The limiter is in-memory per Vercel instance; for a global limit use Vercel Firewall rules or a shared store. No authentication yet: put it behind an authenticated gateway before wider exposure. See `SECURITY.md`.

## Endpoints

| Method | Path | Purpose | Response |
|---|---|---|---|
| GET | `/` | Ops screen (`app/static/index.html`) | 200 `text/html` |
| GET | `/health` | Liveness plus model status | 200 `{"status":"ok","model_loaded":true}` |
| POST | `/predict` | Score one order | 200 JSON, or 413 / 422 / 429 / 503 / 500 |
| GET | `/docs` | OpenAPI UI (FastAPI default) | 200 |

`/health` always returns 200 when the process is up; `model_loaded:false` means the model file is missing or unreadable.

## `POST /predict` request

Body: one JSON object. Arrays, strings and invalid JSON return 422. Only `sku` is required; every other field may be omitted and is then imputed or set to `unknown`.

| Field | Type | Required | Limits / notes |
|---|---|---|---|
| `sku` | string | **yes** | e.g. `KH-AF-01`; unknown SKUs still score, with a warning |
| `order_id` | string | no | Echoed back |
| `order_placed_at` | string `YYYY-MM-DD HH:MM` (IST) | no | Drives hour, tenure and product age |
| `customer_id` | string | no | Looked up in `data/customers.csv` if present |
| `sales_channel` | string | no | `app`, `web`, `marketplace`, `partner_outlet` |
| `payment_mode` | string | no | `prepaid_upi`, `prepaid_card`, `cod`, `emi` |
| `discount_pct` | number | no | 0 to 90 |
| `qty` | number | no | 1 to 50 |
| `order_value_inr` | number | no | 0 to 10,000,000; 100x values are auto-corrected with a warning |
| `promised_delivery_days` | number | no | 0 to 60 |
| `delivery_pincode` | string/number | no | `000000` means walk-in; missing means unknown |
| `is_gift` | `Y`/`N` | no | |
| `customer_prior_orders` | number | no | 0 to 1000 |
| `customer_prior_returns` | number | no | 0 to 1000, and not more than `customer_prior_orders` |
| `shield_member` | `Y`/`N` | no | Used when the customer file is absent; the CRM file wins when both exist |
| `state` | string | no | Same rule |
| `signup_date` | string `YYYY-MM-DD` | no | Same rule |
| `delivery_note` | string | no | Bucketed to a template; never interpreted |
| `pickup_scheduled_at`, `last_service_event_type` | any | no | Ignored (post-outcome fields), with a warning |

Limits come from `predict.py:LIMITS`; NaN and infinity fail the range check.

## Response (200)

| Field | Type | Meaning |
|---|---|---|
| `order_id` | string or null | Echo |
| `score` | float, 4 dp | Probability of return |
| `risk_band` | `low` / `medium` / `high` | Below 0.1118 / 0.1118 to 0.30 / 0.30 and above |
| `action` | string | Dispatch normally, or (priority) confirmation call; Shield note appended when relevant |
| `expected_saving_inr` | float | `score x 0.35 x 1150 - 45` when a call is recommended, else 0 |
| `reasons` | string[] | Up to 3 "Raises risk:" items (1 when below threshold) and at most one "Lowers risk:" item; "Nothing unusual about this order" if none qualifies |
| `warnings` | string[] | Data-quality notes: leaky fields ignored, customer facts unknown, unknown SKU, paise fix applied |

**Reasons semantics:** each reason is a feature's linear contribution to the log-odds relative to the average training order. Raising factors need a contribution above 0.15; the lowering factor needs one below -0.2. They explain the score; they are not causal claims.

## Errors

| Status | When | `detail` |
|---|---|---|
| 413 | Body over 16 KB (checked on `Content-Length` and on actual bytes, so chunked uploads are caught) | `Order too large. Send one order (max 16 KB).` |
| 422 | Body not a JSON object; missing `sku`; non-numeric or out-of-range number; returns > orders | Plain message naming the field, e.g. `Field 'sku' is required (e.g. KH-AF-01).` |
| 429 | More than 60 `/predict` calls in 60 s from one client IP (`x-forwarded-for`, set by Vercel) | `Too many requests. Wait a minute and try again.` plus a `Retry-After` header |
| 503 | `models/model.joblib` missing, or the scoring module cannot import | `Model file models/model.joblib is missing. Restore it from git, or put the data pack in data/ and run: python -m kestrel.train` |
| 500 | Any other failure | Generic message; traceback logged server-side with a sanitised `order_id` |

## Examples

```bash
curl -s https://oa-banao.vercel.app/health
```

```bash
curl -s -X POST https://oa-banao.vercel.app/predict \
  -H 'content-type: application/json' \
  -d '{"order_id":"KO2610504","order_placed_at":"2026-07-01 00:51","customer_id":"KC105196","sku":"KH-IC-03","sales_channel":"web","payment_mode":"prepaid_upi","discount_pct":13,"qty":1,"order_value_inr":3521.76,"promised_delivery_days":7,"delivery_pincode":"440378","is_gift":"N","customer_prior_orders":2,"customer_prior_returns":1,"shield_member":"N","state":"TS","signup_date":"2026-01-09"}'
```

Validation error:

```bash
curl -s -X POST https://oa-banao.vercel.app/predict \
  -H 'content-type: application/json' -d '{"sku":"KH-AF-01","qty":-5}'
# 422 {"detail":"'qty' must be between 1 and 50."}
```
