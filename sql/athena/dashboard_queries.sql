-- Queries behind the store console (web/), for the live API Lambda. Gold only (database: pricepulse_gold).
--
-- Parameters (bind them in the Lambda; never concatenate user input):
--   :store_id        e.g. 'ST0007'            (dim_stores.store_id)
--   :business_date   DATE, the IST business day shown as "today"
--   :compare_date    DATE, usually :business_date - 7 days
--   :from_date       DATE, first day of a period (inclusive)
--   :to_date         DATE, last day of a period (inclusive)
-- Athena prepared statements take positional `?` parameters: replace each :name with ? in order and pass
-- ExecutionParameters, e.g. ["'ST0007'", "DATE '2026-11-02'"].
--
-- Revenue on the console is line revenue (sum of line_amount, excl. tax), matching the demo adapter.

-- 1. Overview KPIs: revenue, bills and units for a day and its comparison day  (GET /stores/{id}/overview)
SELECT a.business_date,
       a.line_revenue AS revenue,
       a.bill_count   AS bills,
       a.units_sold   AS units,
       a.avg_bill_value
FROM pricepulse_gold.agg_daily_sales a
JOIN pricepulse_gold.dim_stores s ON s.store_sk = a.store_sk
WHERE s.store_id = :store_id
  AND a.business_date IN (:business_date, :compare_date);

-- 2. Hourly sales, cumulative through the day, for the day and its comparison day
SELECT d."date" AS business_date,
       f.order_hour_ist AS hour,
       SUM(f.line_amount) AS revenue,
       SUM(SUM(f.line_amount)) OVER (PARTITION BY d."date" ORDER BY f.order_hour_ist) AS revenue_to_hour
FROM pricepulse_gold.fact_sales f
JOIN pricepulse_gold.dim_stores s ON s.store_sk = f.store_sk
JOIN pricepulse_gold.dim_date d   ON d.date_sk = f.date_sk
WHERE s.store_id = :store_id
  AND d."date" IN (:business_date, :compare_date)
GROUP BY d."date", f.order_hour_ist
ORDER BY business_date, hour;

-- 3. Category split for the day
SELECT p.category, SUM(f.line_amount) AS revenue, SUM(f.quantity) AS units
FROM pricepulse_gold.fact_sales f
JOIN pricepulse_gold.dim_stores s   ON s.store_sk = f.store_sk
JOIN pricepulse_gold.dim_date d     ON d.date_sk = f.date_sk
JOIN pricepulse_gold.dim_products p ON p.product_sk = f.product_sk
WHERE s.store_id = :store_id
  AND d."date" = :business_date
GROUP BY p.category
ORDER BY revenue DESC;

-- 4. Most sold products for the day (top 6 by units)
SELECT p.product_id, p.product_name, p.sku, p.category,
       SUM(f.quantity) AS units, SUM(f.line_amount) AS revenue
FROM pricepulse_gold.fact_sales f
JOIN pricepulse_gold.dim_stores s   ON s.store_sk = f.store_sk
JOIN pricepulse_gold.dim_date d     ON d.date_sk = f.date_sk
JOIN pricepulse_gold.dim_products p ON p.product_sk = f.product_sk
WHERE s.store_id = :store_id
  AND d."date" = :business_date
GROUP BY p.product_id, p.product_name, p.sku, p.category
ORDER BY units DESC, revenue DESC
LIMIT 6;

-- 5. Recent bills (last 4 sales of the day)
SELECT o.order_id AS invoice_no, o.order_timestamp, o.line_count, o.units, o.payment_method,
       o.total_amount, o.billed_total_incl_shipping
FROM pricepulse_gold.fact_orders_daily o
JOIN pricepulse_gold.dim_stores s ON s.store_sk = o.store_sk
JOIN pricepulse_gold.dim_date d   ON d.date_sk = o.date_sk
WHERE s.store_id = :store_id
  AND d."date" = :business_date
  AND o.is_sale
ORDER BY o.order_timestamp DESC
LIMIT 4;

-- 6. Stock alerts and the inventory page: latest snapshot per product up to the day  (GET /stores/{id}/inventory)
--    Inventory is semi-additive: take the latest day per product, never sum across days.
WITH latest AS (
  SELECT f.*, d."date" AS snapshot_date,
         ROW_NUMBER() OVER (PARTITION BY f.product_sk ORDER BY f.date_sk DESC) AS rn
  FROM pricepulse_gold.fact_inventory_daily f
  JOIN pricepulse_gold.dim_stores s ON s.store_sk = f.store_sk
  JOIN pricepulse_gold.dim_date d   ON d.date_sk = f.date_sk
  WHERE s.store_id = :store_id
    AND d."date" <= :business_date
)
SELECT p.product_id, p.product_name, p.sku, p.category, p.list_price, p.unit_cost, p.is_active,
       l.snapshot_date, l.on_hand_qty, l.reserved_qty, l.available_qty, l.reorder_point,
       CASE WHEN l.is_out_of_stock THEN 'out'
            WHEN l.is_below_reorder_point THEN 'low'
            ELSE 'ok' END AS status
FROM latest l
JOIN pricepulse_gold.dim_products p ON p.product_sk = l.product_sk
WHERE l.rn = 1
ORDER BY CASE WHEN l.is_out_of_stock THEN 0 WHEN l.is_below_reorder_point THEN 1 ELSE 2 END,
         l.available_qty, p.product_name;
-- For the overview "Low stock alerts" card, add: AND (l.is_out_of_stock OR l.is_below_reorder_point) ... LIMIT 5

-- 7. Sales report totals for a period  (GET /stores/{id}/sales?period=...)
--    Run once for the period and once for the previous period (same length, immediately before).
SELECT SUM(a.line_revenue) AS revenue, SUM(a.bill_count) AS bills, SUM(a.units_sold) AS units
FROM pricepulse_gold.agg_daily_sales a
JOIN pricepulse_gold.dim_stores s ON s.store_sk = a.store_sk
WHERE s.store_id = :store_id
  AND a.business_date BETWEEN :from_date AND :to_date;

-- 8. Sales report buckets: by day (week, month), by week (quarter), by month (year).
--    Swap the bucket expression for the period: d."date" | d.week_start | d.year_month.
--    Days without sales are absent; the API fills them with 0 from dim_date.
SELECT d.year_month AS bucket,            -- year: d.year_month   quarter: d.week_start   week/month: d."date"
       SUM(a.line_revenue) AS revenue,
       SUM(a.bill_count)   AS bills
FROM pricepulse_gold.agg_daily_sales a
JOIN pricepulse_gold.dim_stores s ON s.store_sk = a.store_sk
JOIN pricepulse_gold.dim_date d   ON d.date_sk = a.date_sk
WHERE s.store_id = :store_id
  AND d."date" BETWEEN :from_date AND :to_date
GROUP BY 1
ORDER BY 1;

-- 9. Products sold in the period (sales report table)
SELECT p.product_id, p.product_name, p.sku, p.category,
       SUM(f.quantity) AS units, SUM(f.line_amount) AS revenue
FROM pricepulse_gold.fact_sales f
JOIN pricepulse_gold.dim_stores s   ON s.store_sk = f.store_sk
JOIN pricepulse_gold.dim_date d     ON d.date_sk = f.date_sk
JOIN pricepulse_gold.dim_products p ON p.product_sk = f.product_sk
WHERE s.store_id = :store_id
  AND d."date" BETWEEN :from_date AND :to_date
GROUP BY p.product_id, p.product_name, p.sku, p.category
ORDER BY revenue DESC;

-- 10. Revenue by category in the period
SELECT p.category, SUM(f.line_amount) AS revenue
FROM pricepulse_gold.fact_sales f
JOIN pricepulse_gold.dim_stores s   ON s.store_sk = f.store_sk
JOIN pricepulse_gold.dim_date d     ON d.date_sk = f.date_sk
JOIN pricepulse_gold.dim_products p ON p.product_sk = f.product_sk
WHERE s.store_id = :store_id
  AND d."date" BETWEEN :from_date AND :to_date
GROUP BY p.category
ORDER BY revenue DESC;
