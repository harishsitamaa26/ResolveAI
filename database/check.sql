SELECT order_id, customer_id, product_name, amount_cents, order_status
FROM orders
ORDER BY order_id
LIMIT 10;