# Technical documentation: Kestrel returns-risk service

This folder documents the returns-risk model and its HTTP service. Kestrel Home uses it to decide, at dispatch time, which orders get a confirmation call. The audience is the engineer who will run, retrain or extend it.

- Live demo: https://oa-banao.vercel.app (`/docs` for the OpenAPI UI, `/health` for status)
- Repository: https://github.com/MallamTeja/oa-banao
- Business summary for the client: [`../MEMO.md`](../MEMO.md). Quick start: [`../README.md`](../README.md).

Every number in these pages comes from `reports/metrics.json` (written by `python -m kestrel.train`) or from arithmetic shown inline.

## Reading order

| # | Document | One line |
|---|---|---|
| 1 | [01-architecture.md](01-architecture.md) | Components, request and training flows, and why one shared `build_features` prevents train/serve skew. |
| 2 | [02-data-and-features.md](02-data-and-features.md) | Input files, joins, data-quality defects found and fixed, and the 20 model features with rationale. |
| 3 | [03-model-and-validation.md](03-model-and-validation.md) | The training process step by step, the time-based split, the pipeline, and every evaluation metric with its baseline. |
| 4 | [04-decision-policy.md](04-decision-policy.md) | The rupee break-even (0.1118), risk bands, call vs hold vs call-everyone, the Shield rule, and A/B test sizing. |
| 5 | [05-api-reference.md](05-api-reference.md) | Endpoints, request and response schemas, validation limits, error codes, and curl examples. |
| 6 | [06-deployment-and-cicd.md](06-deployment-and-cicd.md) | Local run, Vercel deploy, CI jobs, CodeQL, Dependabot pin policy, and the security posture. |
| 7 | [07-operations-runbook.md](07-operations-runbook.md) | Retraining, what to monitor, failure modes and fixes, and the handover checklist. |
| 8 | [08-testing.md](08-testing.md) | Test strategy and inventory, CI gates, clean-room verification, parity and reproducibility checks. |

## Supporting evidence (already in this folder)

| Document | Content |
|---|---|
| [evidence.md](evidence.md) | Metrics vs baselines, calibration, confusion matrix at the threshold, rupee tables, segment weaknesses. |
| [verification.md](verification.md) | Independent adversarial review: clean-room install, UI, reproducibility, leakage checks, bugs found and fixed. |
