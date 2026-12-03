# Gold layer (planned)

Gold is built from Silver in a later task. These are the rules it has to follow.

## Model: galaxy schema

Six dimensions and seven facts that share them, plus one aggregate.

| Dimensions | Facts |
| --- | --- |
| `dim_date` | `fact_sales`: one row per order line |
| `dim_customers` | `fact_orders_daily`: one row per order |
| `dim_products` | `fact_payments` |
| `dim_stores` | `fact_returns` |
| `dim_suppliers` | `fact_inventory_daily` |
| `dim_promotions` | `fact_price_changes` |
| | `fact_competitor_pricing` (once `competitor_prices` lands in Silver) |

Aggregate: `agg_daily_sales`.

## Keys

- Surrogate keys must come out the same on every rerun. Derive them deterministically, for example from a hash of
  the natural key or from a persisted key mapping. Never use `row_number()` over unordered data.
- Guest orders (`customer_id` is NULL) get `customer_sk = -1`.
- Orders with no promotion get `promotion_sk = 0`.
- `date_sk` comes from the IST business date (the Silver `<event>_date_ist` columns), not the UTC date.

## Business rules

- A sale is an order with `order_status = 'COMPLETED'`. `fact_sales` only counts sales. `fact_orders_daily`
  keeps every status and flags it (for example `is_sale`).
- Add `billed_total_incl_shipping = total_amount + shipping_amount`. In the source, `total_amount` is
  `subtotal + tax_amount` and leaves shipping out.
- Returns are order-level. `fact_returns` has no `product_sk` and no `returned_quantity`.
- Inventory is semi-additive. `fact_inventory_daily` keeps the latest snapshot per store + product per day.
  Never sum stock across time.
- `agg_daily_sales`: aggregate sales lines (units, line revenue) and orders (bill count, order totals) separately,
  each by date + store, then join the two results. Joining lines to orders before aggregating double-counts the
  order totals.

## Inputs from Silver worth knowing

The Silver report (`datas/_reports/silver_*.json`) lists the WARN checks. They are known quirks of the synthetic
source, and Gold has to decide how to treat each one:

- Order status and payment status disagree (for example `COMPLETED` with `FAILED`).
- Returns exist on orders that aren't `REFUNDED`.
- Some promotion orders fall outside the promotion's date window.
- Some snapshots have `reserved_qty > on_hand_qty`.
- There are sales of inactive products and orders at inactive stores.
