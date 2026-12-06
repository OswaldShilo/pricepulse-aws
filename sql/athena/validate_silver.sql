-- Silver validation queries for Athena (database: pricepulse_silver).
-- Assumes the Silver Parquet folders s3://<bucket>/silver/<table>/ are registered as tables of the same name
-- (Glue crawler or DDL). Compare the counts with the latest _reports/silver_*.json.

-- 1. Row counts per table (expected on the full synthetic set: 598,719 in total, 0 rejects)
SELECT 'suppliers' AS table_name, COUNT(*) AS row_count FROM pricepulse_silver.suppliers
UNION ALL SELECT 'stores', COUNT(*) FROM pricepulse_silver.stores
UNION ALL SELECT 'customers', COUNT(*) FROM pricepulse_silver.customers
UNION ALL SELECT 'products', COUNT(*) FROM pricepulse_silver.products
UNION ALL SELECT 'promotions', COUNT(*) FROM pricepulse_silver.promotions
UNION ALL SELECT 'orders', COUNT(*) FROM pricepulse_silver.orders
UNION ALL SELECT 'order_lines', COUNT(*) FROM pricepulse_silver.order_lines
UNION ALL SELECT 'payments', COUNT(*) FROM pricepulse_silver.payments
UNION ALL SELECT 'returns', COUNT(*) FROM pricepulse_silver.returns
UNION ALL SELECT 'inventory_snapshots', COUNT(*) FROM pricepulse_silver.inventory_snapshots
UNION ALL SELECT 'price_changes', COUNT(*) FROM pricepulse_silver.price_changes
ORDER BY table_name;

-- 2. Primary keys are unique (expect no rows)
SELECT order_id, COUNT(*) AS n
FROM pricepulse_silver.orders
GROUP BY order_id
HAVING COUNT(*) > 1;

-- 3. Revenue by store: COMPLETED orders only, line revenue vs order totals
SELECT o.store_id,
       COUNT(DISTINCT o.order_id) AS bills,
       SUM(l.line_amount)         AS line_revenue
FROM pricepulse_silver.orders o
JOIN pricepulse_silver.order_lines l ON l.order_id = o.order_id
WHERE o.order_status = 'COMPLETED'
GROUP BY o.store_id
ORDER BY line_revenue DESC;

-- 4. Top 10 products by units sold (COMPLETED orders)
SELECT p.product_id, p.product_name, p.category,
       SUM(l.quantity)    AS units,
       SUM(l.line_amount) AS revenue
FROM pricepulse_silver.order_lines l
JOIN pricepulse_silver.orders o   ON o.order_id = l.order_id AND o.order_status = 'COMPLETED'
JOIN pricepulse_silver.products p ON p.product_id = l.product_id
GROUP BY p.product_id, p.product_name, p.category
ORDER BY units DESC
LIMIT 10;

-- 5. Daily bills for the last 14 IST business days in the data
SELECT order_date_ist,
       COUNT(*)          AS bills,
       SUM(total_amount) AS order_total
FROM pricepulse_silver.orders
WHERE order_status = 'COMPLETED'
  AND order_date_ist > (SELECT MAX(order_date_ist) FROM pricepulse_silver.orders) - INTERVAL '14' DAY
GROUP BY order_date_ist
ORDER BY order_date_ist;
