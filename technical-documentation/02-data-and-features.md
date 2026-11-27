# 02. Data and features

## Files (`data/`, git-ignored, never deployed)

| File | Grain | Use |
|---|---|---|
| `train.csv` | One row per order (with partner-feed duplicates), 11,155 rows, label `returned` | Training and validation |
| `test_unlabelled.csv` | One row per order, 2,096 rows, the dispatch-time snapshot (Jul-Sep 2026) | Scored into `predictions.csv` |
| `customers.csv` | One row per `customer_id`: city, state, signup_date, shield_member | Left join on `customer_id` |
| `products.csv` | One row per `sku`: family, model_name, list_price_inr, warranty_months, launch_date | Left join on `sku`; also bundled into `model.joblib` |
| `ops-policy.pdf`, `email-thread.txt` | Context | Costs (§4), call/hold effects (§7), data policy (§10) |

Joins are left joins in `build_features`, so an unknown SKU or customer still scores, with NaN or `unknown`. Verification found 0 unknown SKUs or customers in train or test.

## Column types

| Kind | Columns |
|---|---|
| IDs (not features) | `order_id`, `customer_id`, `sku` |
| Timestamps (IST) | `order_placed_at`, `signup_date`, `launch_date` |
| Numeric | `discount_pct`, `qty`, `order_value_inr`, `promised_delivery_days`, `customer_prior_orders`, `customer_prior_returns`, `list_price_inr`, `warranty_months` |
| Categorical | `sales_channel`, `payment_mode`, `family`, `state`, `is_gift`, `shield_member` |
| Free text | `delivery_note` |
| Post-outcome (banned) | `pickup_scheduled_at`, `last_service_event_type` |
| Lineage | `source` (crm / partner_feed) |

## Data-quality issues found and how they are handled

| Issue | Evidence | Handling (file:function) |
|---|---|---|
| Leakage: `pickup_scheduled_at`, `last_service_event_type` are written after a return starts | The pickup flag alone scores validation AUC 0.9737; empty on all 2,096 test rows; `INSTALL_BOOKED` (543 test rows) never occurs in train | Dropped via `LEAKY_COLUMNS` in `features.py:build_features`; API ignores them and warns |
| Duplicates: 651 orders appear twice (crm + partner_feed), identical labels | 11,155 raw rows, 10,504 after dedupe | `features.py:dedupe_orders` keeps the CRM copy, before the time split |
| Paise bug: Oct-2025 order values stored 100x | Exactly 700 train rows, ratio 100.00; 0 in test | `build_features` divides by 100 when value / (list price x qty x (1 - discount)) > 20; flag `value_unit_fixed` becomes an API warning |
| Pincode `000000` = walk-in, not a place | 889 train rows | Becomes `is_walkin = Y`; a missing pincode becomes `unknown`, not walk-in |
| Timestamps: ops-policy §9 notes legacy events in UTC | Affects only the service/pickup fields | Those fields are dropped, so no correction is needed |
| Planted text in `delivery_note`: 4 train rows carry instructions addressed to automated tools | KO2600573, KO2603841, KO2604420, KO2610201; none in test | Treated as untrusted data and never interpreted. `note_kind` strips digits and truncates to 40 chars; these rows become rare levels pooled by `min_frequency=20` |
| `customer_prior_orders` / `_returns` are not consistent running counters | See verification.md F1 | Kept (strongest signal, no label leakage found); documented as noisy CRM fields |

## Model features (20 inputs, 58 encoded columns)

Defined once in `features.py` (`NUMERIC`, `CATEGORICAL`).

| Feature | Type | Rationale |
|---|---|---|
| `discount_pct` | numeric | Deeper discount, more impulse buys |
| `qty` | numeric | Multi-unit orders behave differently |
| `order_value_clean` | numeric | Order value after the paise fix |
| `promised_delivery_days` | numeric | Return rate rises with promise length (4.5% at 1 day vs 20% at 9+ days in train) |
| `customer_prior_orders` | numeric | Repeat behaviour |
| `customer_prior_returns` | numeric | Strongest single signal: 9% at 0 prior returns, 61% at 3+ |
| `prior_return_rate` | numeric | (returns + 0.11) / (orders + 1); the 0.11 base-rate prior stops 1-of-1 reading as 100% |
| `list_price_inr` | numeric | Expensive items return more |
| `warranty_months` | numeric | 24-month lines return less |
| `product_age_days` | numeric | Order date minus launch date; new launches may have early defects |
| `customer_tenure_days` | numeric | Order date minus signup date |
| `order_hour` | numeric | Late-night impulse orders |
| `sales_channel` | categorical | Marketplace returns more than partner outlets |
| `payment_mode` | categorical | COD returns about 2x prepaid |
| `family` | categorical | Robot vacuums and purifiers return most |
| `state` | categorical | Small regional differences |
| `is_gift` | categorical | Gifts return more (16.5% vs 11%) |
| `shield_member` | categorical | Free returns, about 2x the return rate |
| `is_walkin` | categorical | From the `000000` sentinel |
| `note_kind` | categorical | Delivery-note template with digits replaced by `#`; all `Landmark:` variants collapse to one level |

Missing categoricals become the explicit level `unknown`. Missing numerics are median-imputed inside the pipeline.
