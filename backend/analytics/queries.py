"""Athena queries behind the PricePulse console (Gold only: database pricepulse_gold).

QUERIES maps a name to {"sql", "params"}. Every user value is bound with an Athena positional parameter (`?`);
"params" lists, in order, which request value fills each `?` (a name may repeat). Nothing from a request is ever
formatted into the SQL text.

Bound values, after validation in handler.py:
    store_id                 'ST0007' or 'all' (quoted string literal)
    date, compare_date,
    from_date, to_date       the IST business date as a dim_date key, yyyymmdd (integer literal)

Revenue is line revenue (sum of line_amount, before GST), as in the demo adapter. These replace
sql/athena/dashboard_queries.sql for the API; the shaping into the web contract happens in handler.py.
"""

from __future__ import annotations

# One store, or every store with 'all'. Needs ["store_id", "store_id"] in params.
_STORE = "(? = 'all' OR s.store_id = ?)"
_S = ["store_id", "store_id"]

QUERIES: dict[str, dict] = {
    # GET /stores: active stores for the switcher
    "stores": {
        "sql": """
SELECT s.store_id, s.store_name, s.city, s.country, s.store_type, s.timezone
FROM pricepulse_gold.dim_stores s
WHERE s.is_active
ORDER BY s.store_id""",
        "params": [],
    },
    # The latest sales day in Gold and the last hour with a sale on it (decides the "today" of every page)
    "data_as_of": {
        "sql": """
SELECT o.date_sk, MAX(o.order_hour_ist) AS last_hour
FROM pricepulse_gold.fact_orders_daily o
WHERE o.is_sale
  AND o.date_sk = (SELECT MAX(x.date_sk) FROM pricepulse_gold.fact_orders_daily x WHERE x.is_sale)
GROUP BY o.date_sk""",
        "params": [],
    },
    # Revenue, bills and units per day: overview KPIs, sales report totals and buckets
    "sales_daily": {
        "sql": f"""
SELECT a.date_sk,
       SUM(a.line_revenue) AS revenue,
       SUM(a.bill_count)   AS bills,
       SUM(a.units_sold)   AS units
FROM pricepulse_gold.agg_daily_sales a
JOIN pricepulse_gold.dim_stores s ON s.store_sk = a.store_sk
WHERE {_STORE}
  AND a.date_sk BETWEEN ? AND ?
GROUP BY a.date_sk
ORDER BY a.date_sk""",
        "params": [*_S, "from_date", "to_date"],
    },
    # Revenue per IST hour for the day and its comparison day (the handler makes it cumulative)
    "sales_hourly": {
        "sql": f"""
SELECT f.date_sk, f.order_hour_ist AS hour, SUM(f.line_amount) AS revenue
FROM pricepulse_gold.fact_sales f
JOIN pricepulse_gold.dim_stores s ON s.store_sk = f.store_sk
WHERE {_STORE}
  AND f.date_sk IN (?, ?)
GROUP BY f.date_sk, f.order_hour_ist
ORDER BY f.date_sk, hour""",
        "params": [*_S, "date", "compare_date"],
    },
    # Units and revenue per product in a date range: top products, products sold, categories
    "sales_products": {
        "sql": f"""
SELECT p.product_id, p.product_name, p.sku, p.category,
       SUM(f.quantity) AS units, SUM(f.line_amount) AS revenue
FROM pricepulse_gold.fact_sales f
JOIN pricepulse_gold.dim_stores s   ON s.store_sk = f.store_sk
JOIN pricepulse_gold.dim_products p ON p.product_sk = f.product_sk
WHERE {_STORE}
  AND f.date_sk BETWEEN ? AND ?
GROUP BY p.product_id, p.product_name, p.sku, p.category
ORDER BY revenue DESC, p.product_id""",
        "params": [*_S, "from_date", "to_date"],
    },
    # The last 4 sales of the day, with their line revenue and units
    "recent_bills": {
        "sql": f"""
WITH recent AS (
  SELECT o.order_id, o.date_sk, o.order_timestamp, o.payment_method
  FROM pricepulse_gold.fact_orders_daily o
  JOIN pricepulse_gold.dim_stores s ON s.store_sk = o.store_sk
  WHERE {_STORE}
    AND o.date_sk = ?
    AND o.is_sale
  ORDER BY o.order_timestamp DESC
  LIMIT 4
)
SELECT r.order_id,
       format_datetime(r.order_timestamp AT TIME ZONE 'Asia/Kolkata', 'yyyy-MM-dd''T''HH:mm') AS local_time,
       r.payment_method,
       SUM(f.quantity)    AS units,
       SUM(f.line_amount) AS revenue
FROM recent r
JOIN pricepulse_gold.fact_sales f ON f.order_id = r.order_id AND f.date_sk = r.date_sk
GROUP BY r.order_id, r.order_timestamp, r.payment_method
ORDER BY r.order_timestamp DESC""",
        "params": [*_S, "date"],
    },
    # Sale orders up to the day (the next invoice number shown on the overview)
    "bill_count": {
        "sql": f"""
SELECT SUM(a.bill_count) AS bills
FROM pricepulse_gold.agg_daily_sales a
JOIN pricepulse_gold.dim_stores s ON s.store_sk = a.store_sk
WHERE {_STORE}
  AND a.date_sk <= ?""",
        "params": [*_S, "date"],
    },
    # Stock: latest snapshot per store + product up to the day (semi-additive, never summed across days),
    # shelf price = the latest store price change up to the day, else list price. Active products only.
    "inventory": {
        "sql": f"""
WITH latest AS (
  SELECT f.store_sk, s.store_id, f.product_sk, f.on_hand_qty, f.reorder_point,
         ROW_NUMBER() OVER (PARTITION BY f.store_sk, f.product_sk ORDER BY f.date_sk DESC) AS rn
  FROM pricepulse_gold.fact_inventory_daily f
  JOIN pricepulse_gold.dim_stores s ON s.store_sk = f.store_sk
  WHERE {_STORE}
    AND f.date_sk <= ?
),
price AS (
  SELECT c.store_sk, c.product_sk, c.new_price,
         ROW_NUMBER() OVER (PARTITION BY c.store_sk, c.product_sk ORDER BY c.effective_timestamp DESC) AS rn
  FROM pricepulse_gold.fact_price_changes c
  JOIN pricepulse_gold.dim_stores s ON s.store_sk = c.store_sk
  WHERE {_STORE}
    AND c.date_sk <= ?
)
SELECT l.store_id, p.product_id, p.sku, p.product_name, p.category, sup.supplier_name, p.unit,
       COALESCE(pr.new_price, p.list_price) AS price,
       p.unit_cost, p.tax_rate, l.on_hand_qty, l.reorder_point
FROM latest l
JOIN pricepulse_gold.dim_products p        ON p.product_sk = l.product_sk
LEFT JOIN pricepulse_gold.dim_suppliers sup ON sup.supplier_sk = p.supplier_sk
LEFT JOIN price pr                          ON pr.store_sk = l.store_sk AND pr.product_sk = l.product_sk AND pr.rn = 1
WHERE l.rn = 1
  AND p.is_active
ORDER BY l.store_id, p.product_name""",
        "params": [*_S, "date", *_S, "date"],
    },
}
