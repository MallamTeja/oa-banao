# 08. Testing

## Strategy

| Layer | What | Where |
|---|---|---|
| Contract | API routes, status codes, response shape | `tests/test_api.py` |
| Regression | One test per bug found in review | `tests/test_predict.py` |
| Boot | Real server start and one scored order | CI `smoke` job |
| Artifact | Shape of the graded `predictions.csv` | CI `predictions` job |
| Independent | Clean-room install, UI, parity, reproducibility, leakage | [verification.md](verification.md) |

Tests run without `data/`, which proves the committed model serves alone. `tests/test_predict.py` skips (rather than fails) if `models/model.joblib` is absent.

## Inventory

`tests/test_api.py` (FastAPI `TestClient`, in-process):

| Test | Guards |
|---|---|
| `test_health_ok` | `/health` returns 200, `status:"ok"`, and a real boolean `model_loaded` |
| `test_index_serves_html` | `/` serves `text/html` containing the "Check risk" button |
| `test_predict_rejects_non_object` | A JSON array returns 422, not a crash |
| `test_predict_example` | The example order returns 200 with `score` in [0, 1], `action`, list `reasons` |

`tests/test_predict.py` (calls `predict_one` directly):

| Test | Bug pinned |
|---|---|
| `test_customer_fields_in_record_do_not_crash` | B2: `shield_member`/`state`/`signup_date` in the record caused a merge collision and a 500 |
| `test_shield_flag_used_without_customer_id` | Join-key bug: missing id became `nan` vs `None`, silently dropping the caller's Shield flag |
| `test_impossible_inputs_rejected` (6 cases) | B4: negative qty, discount 150, returns > orders, infinity, non-numeric qty, missing SKU must raise `ValueError` (HTTP 422) |
| `test_leaky_fields_ignored_and_flagged` | Pickup/service fields do not change the score and produce an "ignored" warning |
| `test_call_threshold_matches_policy_costs` | A risky order scores above 0.1118 and is routed to a call with "do not hold" |

Total: 20 test cases (10 in `test_api.py`, including body-size 413 for normal and chunked uploads, rate-limit 429 + `Retry-After`, per-IP isolation and `/health` never limited; 10 in `test_predict.py` with parametrisation).

The 503 path is covered directly by `test_predict_without_model_is_polite_503`, which forces a missing model with monkeypatch; both 503 assertions import `NOT_TRAINED` from `app/main.py`, so message and test cannot drift.

## CI gates

See [06-deployment-and-cicd.md](06-deployment-and-cicd.md#ci-githubworkflowsciyml): `test` (ruff + pytest), `smoke` (boot, `/health`, one prediction), `predictions` (header, 2,097 lines, unique ids, scores in [0, 1]).

## Clean-room verification

An independent pass ([verification.md](verification.md)) copied the repo without `.venv`, `data/`, caches and `.git`, installed from `requirements.txt` on Python 3.12, ran the tests, booted the server, probed garbage inputs, deleted the model to check the 503 path, and drove the UI at 375 px. It found two high-severity bugs (B1 serve skew, B2 crash on customer fields), both fixed and pinned by tests.

## API vs batch parity

All 2,096 test orders were scored through `predict_one` with no `customers.csv` and customer fields in the record, then compared with `predictions.csv`: **0 mismatches**. This checks the serve path end to end against the batch path.

## Reproducibility

`python -m kestrel.train` run twice produced identical SHA-256 hashes for `predictions.csv`, `reports/metrics.json` and `models/model.joblib`, matching the committed copies. Validation AUC was 0.7856 every run.

## Run locally

```bash
pip install -r requirements.txt ruff
ruff check .
pytest -q
python -m uvicorn app.main:app --port 8000   # then: curl localhost:8000/health
```
