# 01. Architecture

## Components

| Component | File | Responsibility |
|---|---|---|
| Feature code | `kestrel/features.py` | `dedupe_orders`, `build_features`, `load_reference`. Single source of truth for cleaning and features. |
| Training | `kestrel/train.py` | `main()` trains, validates, simulates policies, refits, scores the test file, writes artifacts. |
| Scoring | `kestrel/predict.py` | `predict_one(record)`: validation, customer-fact resolution, scoring, reasons, action. |
| HTTP service | `app/main.py` | FastAPI app: `GET /`, `GET /health`, `POST /predict`. Maps errors to 422/503/500. |
| Ops screen | `app/static/index.html` | Single self-contained form page that posts to `/predict`. |
| Vercel entrypoint | `index.py` | Re-exports `app.main:app` for the Vercel Python runtime. |
| Model artifact | `models/model.joblib` (14 KB) | Bundle: fitted pipeline, product catalogue, explanation data, call threshold, policy costs. |
| Batch output | `predictions.csv`, `reports/metrics.json` | Graded test scores and every reported metric. |

## Request flow

```mermaid
sequenceDiagram
    participant U as Ops screen / client
    participant A as app/main.py
    participant P as kestrel/predict.py
    participant F as kestrel/features.py
    participant M as models/model.joblib
    U->>A: POST /predict (JSON object)
    A->>A: _load_model(); 503 if model missing
    A->>P: predict_one(record)
    P->>P: reject non-object / missing sku; _validate(LIMITS)
    P->>P: resolve customer facts: data/customers.csv if present, else record
    P->>M: _bundle() (cached, keyed on file mtime)
    P->>F: build_features(order, customer, products)
    P->>P: predict_proba, linear contributions, reasons, action
    P-->>A: score, risk_band, action, reasons, warnings
    A-->>U: 200 JSON (422 on ValueError, 500 generic + server log)
```

## Training flow

```mermaid
flowchart LR
    D[data/train.csv<br/>customers.csv<br/>products.csv] --> DD[dedupe_orders]
    DD --> BF[build_features]
    BF --> S{time split<br/>2026-04-01}
    S -- fit --> FIT[make_model().fit]
    S -- validate --> VAL[AUC, PR-AUC, Brier,<br/>bootstrap CI, policy sim,<br/>error analysis, compare_models]
    BF --> REFIT[refit on all rows]
    REFIT --> T[score test_unlabelled.csv]
    T --> O1[predictions.csv]
    VAL --> O2[reports/metrics.json]
    REFIT --> O3[models/model.joblib]
```

## Why one shared `build_features`

Train/serve skew is the main failure mode in this data pack. The paise fix, the walk-in sentinel, the note bucketing and the leaky-column drop must happen identically at train time, in batch scoring and in the API. All three paths call `kestrel/features.py:build_features`, and the column lists `NUMERIC` and `CATEGORICAL` are defined once there. The fitted sklearn `Pipeline` (imputer, scaler, one-hot encoder, classifier) is pickled as one object, so preprocessing statistics cannot drift either.

The one serve-time difference is customer facts. Client data is not deployed (ops-policy §10), so `predict_one` reads `data/customers.csv` when present and otherwise uses `shield_member`, `state` and `signup_date` from the request. The ops screen sends those three fields. Verification scored all 2,096 test orders this way with no customer file and found 0 mismatches against `predictions.csv` ([verification.md](verification.md), fixes table).

## Repository layout

```
.
├── app/
│   ├── main.py              FastAPI service
│   └── static/index.html    ops screen
├── kestrel/
│   ├── features.py          cleaning + features (shared)
│   ├── train.py             training, validation, artifacts
│   └── predict.py           single-order scoring + explanations
├── models/model.joblib      committed model bundle
├── reports/metrics.json     all metrics
├── predictions.csv          test-set scores (2,096 rows)
├── tests/                   test_api.py, test_predict.py
├── technical-documentation/ this folder
├── .github/                 ci.yml, codeql.yml, dependabot.yml
├── data/                    client pack, git-ignored and not deployed
├── index.py                 Vercel entrypoint
├── pyproject.toml           runtime deps (Vercel) + ruff/pytest config
├── requirements.txt         pinned runtime + test deps (CI, local)
├── .python-version          3.12
├── .vercelignore            excludes data/ and local folders
├── MEMO.md, README.md, SECURITY.md, LICENSE
```
