# Gold layer

Built from Silver by `python -m pipeline.gold.run --all` (`make gold`). Output is Parquet at `gold/<table>/`,
written in overwrite mode and unpartitioned (the data is small), so reruns are safe. Each run writes
`_reports/gold_<timestamp>.json`.

| File | Role |
| --- | --- |
| `dims.py` | Dimensions, surrogate keys, special rows |
| `facts.py` | Facts, quirk flags, the FK and grain map that drives the checks |
| `aggregates.py` | `agg_daily_sales` |
| `checks.py` | HARD / WARN checks |
| `run.py` | CLI: `--all` / `--table`, `--env local\|glue`, `--lake-root`; exit 0 / 1 (HARD failure) / 2 (setup) |

## Model: galaxy schema

| Dimensions | Facts |
| --- | --- |
| `dim_date`: one row per IST day, min to max Silver business date | `fact_sales`: one row per line of a COMPLETED order |
| `dim_customers` | `fact_orders_daily`: one row per order, every status, `is_sale` flag |
| `dim_products` (has `supplier_sk`, snowflaked to `dim_suppliers`) | `fact_payments` |
| `dim_stores` | `fact_returns`: order-level (no `product_sk`, no quantity) |
| `dim_suppliers` | `fact_inventory_daily`: latest snapshot per store + product + IST day |
| `dim_promotions` | `fact_price_changes` |

Aggregate: `agg_daily_sales`, one row per IST day + store, COMPLETED orders only.

TODO: `fact_competitor_pricing`, once `competitor_prices` lands in Silver.

## Keys

- Surrogate keys are `xxhash64(natural key)` (BIGINT). The same id always gets the same key, on every run, with no
  key table. There is no `row_number()` or `monotonically_increasing_id()`.
- `date_sk` is `yyyymmdd` (INT) of the IST business date (Silver `<event>_date_ist`), not the UTC date.
- Facts never hold a NULL foreign key. Special rows take the cases that would be NULL:

  | Row | Meaning |
  | --- | --- |
  | `customer_sk = -1` Guest | orders with no customer |
  | `customer_sk = -2` Unknown | a customer_id that isn't in Silver |
  | `promotion_sk = 0` No promotion | orders with no promotion |
  | `-1` Unknown in every other dim (and `dim_promotions`) | an id that isn't in the dimension |
  | `date_sk = -1` Unknown | a NULL event date |

- Slowly changing dimensions: type 1 (current values only). Type 2 would go in `dims.py`. Add `valid_from`,
  `valid_to` and `is_current`, key each version on (natural key, `valid_from`), and have the fact builders look up
  the version that was current on the event date.

## Business rules

- A sale is `order_status = 'COMPLETED'`. The order status is the truth, even when the payment status disagrees.
- `billed_total_incl_shipping = total_amount + shipping_amount` (the source `total_amount` leaves shipping out).
- Inventory is semi-additive. Never sum stock across days. `available_qty = greatest(on_hand - reserved, 0)`.
- `agg_daily_sales` aggregates lines (units, line revenue) and orders (bill count, order totals) separately by
  date + store, then joins them. Joining lines to orders first would count a 3-line order three times.

## Silver WARN quirks: kept and flagged

| Quirk | Gold |
| --- | --- |
| Order and payment status disagree | Row kept; `has_payment_mismatch`; `is_sale` follows `order_status` |
| Returns on orders that aren't REFUNDED | Kept in `fact_returns`; `is_order_refunded` |
| Promotion used outside its window | `promotion_sk` kept; `is_promo_out_of_window` |
| `reserved_qty > on_hand_qty` | Kept; `is_over_reserved`, `available_qty` floored at 0 |
| Sales of inactive products, orders at inactive stores | Kept; `is_active` is on `dim_products` / `dim_stores` |

The report prints the flag counts.

## Checks

| Severity | Check |
| --- | --- |
| HARD | Surrogate key not NULL and unique, natural key unique (every dim) |
| HARD | Every fact FK not NULL and present in its dim (driven by `FOREIGN_KEYS` in `facts.py`) |
| HARD | Each fact is unique at its grain (`fact_inventory_daily`: store + product + day) |
| HARD | `fact_sales` line revenue and row count = Silver lines of COMPLETED orders |
| HARD | `fact_orders_daily` rows = Silver orders |
| HARD | `agg_daily_sales`: bill count = COMPLETED orders; line revenue = `fact_sales`; order total = `fact_orders_daily` (0.01 tolerance) |
| WARN | A table with 0 rows |
