-- Lookup indexes for per-customer sales and per-item stock movements (measured; other candidates did not help).
CREATE INDEX sales_customer ON sales(customer_id);
CREATE INDEX stock_movements_item ON stock_movements(item_id);
