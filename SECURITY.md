# Security Policy

## Supported versions

Only the `main` branch is supported. Fixes land on `main` and are redeployed.

## Reporting a vulnerability

Please do not open a public issue. Use GitHub's private reporting instead: **Security → Report a vulnerability** on this repository. Include the affected file or endpoint, steps to reproduce, and the impact. Expect an acknowledgement within 48 hours.

## Scope and known design decisions

| Area | Status |
|---|---|
| `POST /predict` input | Validated: JSON object only, numeric range checks, 422 on bad input; 500s return a generic message and log the traceback server-side. |
| `models/model.joblib` | A pickle. It is only ever loaded from this repo's own training output, never from user input. Do not replace it with a file from an untrusted source. |
| Client data | Not in the repository by design (Kestrel ops-policy §10). `data/` is git-ignored and excluded from deployments (`.vercelignore`). |
| Free text in data | `delivery_note` is treated as untrusted. The training data contains text aimed at automated tools; it is bucketed to templates and never interpreted. |
| Rate limiting / size | Per-IP rate limit on `POST /predict`: 60 requests per 60 s (429 + `Retry-After`); request bodies capped at 16 KB (413). The limiter is in-memory per Vercel instance; for a global limit use Vercel Firewall rules or a shared store. No authentication yet: put it behind an authenticated gateway before wider exposure. |
| Supply chain | Dependabot (pip + Actions), CodeQL (Python + Actions), pinned `requirements.txt`, read-only CI token. |
