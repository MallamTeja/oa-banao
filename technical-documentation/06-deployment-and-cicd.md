# 06. Deployment and CI/CD

## Run locally

Python 3.12 (pinned in `.python-version`; the model was trained on 3.12).

```bash
python -m venv .venv && . .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m uvicorn app.main:app --port 8000        # http://localhost:8000, /docs, /health
pytest -q                                         # tests
python -m kestrel.train                           # retrain; needs the client pack in data/
```

The committed `models/model.joblib` serves without `data/`. Retraining needs `data/`.

## Dependency files

| File | Used by | Content |
|---|---|---|
| `requirements.txt` | CI, local | Pinned runtime + test deps (adds `httpx`, `pytest`) |
| `pyproject.toml` | Vercel | Same runtime pins; Vercel installs from it when present. Also ruff and pytest config |

Keep the runtime pins in both files identical.

## Vercel deploy

| Item | Setting |
|---|---|
| Project | Connected to `MallamTeja/oa-banao`; every push to `main` auto-deploys production |
| Runtime | Vercel Python runtime, Python 3.12 via `.python-version` |
| Entrypoint | `index.py` re-exports `app.main:app` (one app object) |
| Dependencies | `pyproject.toml` |
| Excluded | `.vercelignore`: `data/`, `.venv/`, `docs/prep/`, `.playwright-mcp/`, `.remember/`, caches |
| URL | https://oa-banao.vercel.app |

Client data never ships (ops-policy §10). At serve time customer facts come from the request; the ops screen sends `shield_member`, `state` and `signup_date`.

Rollback: redeploy the previous production deployment in the Vercel dashboard, or push a revert commit.

## CI (`.github/workflows/ci.yml`)

Runs on every PR and on push to `main`. Read-only token (`contents: read`). Superseded runs are cancelled. Actions are pinned to commit SHAs.

| Job | Depends on | Steps | Proves |
|---|---|---|---|
| `test` | - | `pip install -r requirements.txt ruff`, `ruff check .`, `pytest -q` | Lint clean; API contract and regression tests pass without `data/` |
| `smoke` | `test` | Boot `uvicorn app.main:app`, poll `/health` up to 30 s, assert `"model_loaded":true`, POST the example order, assert `score`, `reasons`, `action` | The README start command actually serves |
| `predictions` | - | Header is `order_id,score`; 2,097 lines; no duplicate ids; every score in [0, 1] | The graded file keeps its shape |

## CodeQL (`.github/workflows/codeql.yml`)

Matrix `python` and `actions`, `security-extended` queries, on PR, push to `main` and weekly (Monday 03:00 UTC). Permissions: `security-events: write`, `contents: read`, `actions: read`.

Finding to date: one `py/log-injection` alert in `app/main.py` (raw `order_id` in the 500 log line). Fixed by stripping CR/LF and capping it to 64 characters before logging.

## Dependabot (`.github/dependabot.yml`)

Weekly for `pip` and `github-actions`. Non-ignored pip bumps (fastapi, uvicorn, pytest, httpx) are grouped into one PR.

**Blocked from automated bumps:** `scikit-learn`, `numpy`, `scipy`, `joblib`, `pandas`. `model.joblib` is a pickle; the fitted estimator, its arrays and the bundled product DataFrame only load reliably with the library versions that wrote them. A bump of any of these is a deliberate change: update the pins in both dependency files, run `python -m kestrel.train`, confirm metrics are unchanged, commit the new model. See [07-operations-runbook.md](07-operations-runbook.md).

## Security posture

| Control | Status |
|---|---|
| Dependabot alerts and security updates | Enabled |
| Secret scanning + push protection | Enabled |
| Private vulnerability reporting | Enabled (`SECURITY.md`) |
| CodeQL | Python + Actions, security-extended |
| Input validation | JSON object only, range checks, 422 with plain messages |
| Error hygiene | 500s return a generic message; traceback logged server-side only |
| Pickle | Loaded only from this repo's training output, never from user input |
| Untrusted text | `delivery_note` bucketed, never interpreted |
| Client data | Git-ignored and excluded from deploys |
| Rate limiting / size | 60 req/min per IP on `/predict` (per-instance), 16 KB body cap. **Auth not implemented**; required before exposure beyond the pilot team |
