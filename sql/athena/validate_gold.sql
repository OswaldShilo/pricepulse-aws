-- Gold validation queries for Athena (database: pricepulse_gold).
-- Assumes s3://<bucket>/gold/<table>/ is registered as a table of the same name. Compare with _reports/gold_*.json.

-- 1. Row counts per table (dims include their special rows: -1 Unknown / Guest, -2, 0 No promotion)
SELECT 'dim_date' AS table_name, COUNT(*) AS row_count FROM pricepulse_gold.dim_date
UNION ALL SELECT 'dim_suppliers', COUNT(*) FROM pricepulse_gold.dim_suppliers
UNION ALL SELECT 'dim_products', COUNT(*) FROM pricepulse_gold.dim_products
UNION ALL SELECT 'dim_stores', COUNT(*) FROM pricepulse_gold.dim_stores
UNION ALL SELECT 'dim_customers', COUNT(*) FROM pricepulse_gold.dim_customers
UNION ALL SELECT 'dim_promotions', COUNT(*) FROM pricepulse_gold.dim_promotions
UNION ALL SELECT 'fact_sales', COUNT(*) FROM pricepulse_gold.fact_sales
UNION ALL SELECT 'fact_orders_daily', COUNT(*) FROM pricepulse_gold.fact_orders_daily
UNION ALL SELECT 'fact_payments', COUNT(*) FROM pricepulse_gold.fact_payments
UNION ALL SELECT 'fact_returns', COUNT(*) FROM pricepulse_gold.fact_returns
UNION ALL SELECT 'fact_inventory_daily', COUNT(*) FROM pricepulse_gold.fact_inventory_daily
UNION ALL SELECT 'fact_price_changes', COUNT(*) FROM pricepulse_gold.fact_price_changes
UNION ALL SELECT 'agg_daily_sales', COUNT(*) FROM pricepulse_gold.agg_daily_sales
ORDER BY table_name;

-- 2. agg_daily_sales reconciles with the facts (both differences should be 0.00 and 0)
SELECT
  (SELECT SUM(line_revenue) FROM pricepulse_gold.agg_daily_sales)
    - (SELECT SUM(line_amount) FROM pricepulse_gold.fact_sales)                      AS revenue_diff,
  (SELECT SUM(bill_count) FROM pricepulse_gold.agg_daily_sales)
    - (SELECT COUNT(*) FROM pricepulse_gold.fact_orders_daily WHERE is_sale)          AS bill_count_diff;

-- 3. Revenue by store
SELECT s.store_id, s.store_name, s.is_active,
       SUM(a.bill_count)   AS bills,
       SUM(a.line_revenue) AS line_revenue,
       SUM(a.billed_total_incl_shipping) AS billed_incl_shipping
FROM pricepulse_gold.agg_daily_sales a
JOIN pricepulse_gold.dim_stores s ON s.store_sk = a.store_sk
GROUP BY s.store_id, s.store_name, s.is_active
ORDER BY line_revenue DESC;

-- 4. Top 10 products by units sold
SELECT p.product_id, p.product_name, p.category, p.is_active,
       SUM(f.quantity)    AS units,
       SUM(f.line_amount) AS revenue
FROM pricepulse_gold.fact_sales f
JOIN pricepulse_gold.dim_products p ON p.product_sk = f.product_sk
GROUP BY p.product_id, p.product_name, p.category, p.is_active
ORDER BY units DESC
LIMIT 10;

-- 5. Daily bills over the last 14 business days, with weekday
SELECT d."date", d.weekday_name,
       SUM(a.bill_count)   AS bills,
       SUM(a.total_amount) AS order_total
FROM pricepulse_gold.agg_daily_sales a
JOIN pricepulse_gold.dim_date d ON d.date_sk = a.date_sk
WHERE d."date" > (SELECT MAX(business_date) FROM pricepulse_gold.agg_daily_sales) - INTERVAL '14' DAY
GROUP BY d."date", d.weekday_name
ORDER BY d."date";

-- 6. Quirk flags carried from Silver (counts should match the Silver WARN checks)
SELECT
  COUNT_IF(has_payment_mismatch)   AS orders_payment_mismatch,
  COUNT_IF(is_promo_out_of_window) AS orders_promo_out_of_window
FROM pricepulse_gold.fact_orders_daily;
