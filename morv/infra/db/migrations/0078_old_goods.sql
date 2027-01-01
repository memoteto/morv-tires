-- 0078: old goods received from a customer as part payment of a sale invoice, kept in their own stock (1420).
-- Append-only: stock status is derived from the rows below, never updated.
CREATE TABLE sale_trade_ins (
  id          INTEGER PRIMARY KEY,
  sale_id     INTEGER NOT NULL REFERENCES sales(id),
  line_no     INTEGER NOT NULL CHECK (line_no > 0),
  category    TEXT NOT NULL CHECK (category IN ('battery', 'tire')),
  description TEXT NOT NULL CHECK (length(trim(description)) > 0),
  qty         INTEGER NOT NULL CHECK (qty > 0),
  value       INTEGER NOT NULL CHECK (value > 0),
  UNIQUE (sale_id, line_no)
);
CREATE TRIGGER sale_trade_ins_require_open_shape BEFORE INSERT ON sale_trade_ins
WHEN NOT EXISTS(SELECT 1 FROM financial_document_shapes WHERE kind='sale' AND document_id=NEW.sale_id AND sealed=0)
BEGIN SELECT RAISE(ABORT, 'مستند مالي مغلق: لا إضافة قديم'); END;
CREATE TRIGGER sale_trade_ins_no_update BEFORE UPDATE ON sale_trade_ins BEGIN SELECT RAISE(ABORT, 'قديم مستلم: لا تعديل'); END;
CREATE TRIGGER sale_trade_ins_no_delete BEFORE DELETE ON sale_trade_ins BEGIN SELECT RAISE(ABORT, 'قديم مستلم: لا حذف'); END;

CREATE TABLE old_goods_sales (
  id               INTEGER PRIMARY KEY,
  number           TEXT NOT NULL UNIQUE,
  request_key      TEXT NOT NULL UNIQUE CHECK (length(request_key) >= 8),
  payload_hash     TEXT NOT NULL,
  sale_date        TEXT NOT NULL CHECK (sale_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
  method           TEXT NOT NULL CHECK (method IN ('cash', 'card', 'transfer', 'wallet')),
  reference        TEXT,
  net_total        INTEGER NOT NULL CHECK (net_total > 0),
  tax_total        INTEGER NOT NULL CHECK (tax_total >= 0),
  total            INTEGER NOT NULL CHECK (total > 0),
  cost_total       INTEGER NOT NULL CHECK (cost_total >= 0),
  notes            TEXT,
  journal_entry_id INTEGER NOT NULL UNIQUE REFERENCES journal_entries(id),
  user_id          INTEGER REFERENCES users(id),
  at               TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S', 'now', 'localtime')),
  CHECK (net_total + tax_total = total)
);
CREATE TABLE old_goods_sale_lines (
  id          INTEGER PRIMARY KEY,
  sale_id     INTEGER NOT NULL REFERENCES old_goods_sales(id),
  trade_in_id INTEGER NOT NULL REFERENCES sale_trade_ins(id),
  qty         INTEGER NOT NULL CHECK (qty > 0),
  price       INTEGER NOT NULL CHECK (price > 0),
  cost        INTEGER NOT NULL CHECK (cost >= 0),
  UNIQUE (sale_id, trade_in_id)
);
CREATE TRIGGER old_goods_sale_lines_not_returned BEFORE INSERT ON old_goods_sale_lines
WHEN EXISTS(SELECT 1 FROM sale_trade_ins t JOIN sale_return_trade_ins r ON r.sale_id = t.sale_id
            WHERE t.id = NEW.trade_in_id AND r.handling = 'item')
BEGIN SELECT RAISE(ABORT, 'القديم رُدّ إلى العميل ولا يُباع'); END;
CREATE TRIGGER old_goods_sales_no_update BEFORE UPDATE ON old_goods_sales BEGIN SELECT RAISE(ABORT, 'بيع قديم مرحّل: لا تعديل'); END;
CREATE TRIGGER old_goods_sales_no_delete BEFORE DELETE ON old_goods_sales BEGIN SELECT RAISE(ABORT, 'بيع قديم مرحّل: لا حذف'); END;
CREATE TRIGGER old_goods_sale_lines_no_update BEFORE UPDATE ON old_goods_sale_lines BEGIN SELECT RAISE(ABORT, 'بيع قديم مرحّل: لا تعديل'); END;
CREATE TRIGGER old_goods_sale_lines_no_delete BEFORE DELETE ON old_goods_sale_lines BEGIN SELECT RAISE(ABORT, 'بيع قديم مرحّل: لا حذف'); END;

-- How each return settled its share of the old goods: the item itself goes back (whole-invoice return only),
-- or its value is refunded; never both.
CREATE TABLE sale_return_trade_ins (
  id        INTEGER PRIMARY KEY,
  return_id INTEGER NOT NULL UNIQUE REFERENCES sale_returns(id),
  sale_id   INTEGER NOT NULL REFERENCES sales(id),
  handling  TEXT NOT NULL CHECK (handling IN ('item', 'value')),
  value     INTEGER NOT NULL CHECK (value >= 0)
);
CREATE TRIGGER sale_return_trade_ins_not_sold BEFORE INSERT ON sale_return_trade_ins
WHEN NEW.handling = 'item' AND EXISTS(SELECT 1 FROM old_goods_sale_lines l JOIN sale_trade_ins t ON t.id = l.trade_in_id
                                      WHERE t.sale_id = NEW.sale_id)
BEGIN SELECT RAISE(ABORT, 'القديم بِيع ولا يُرد بعينه'); END;
CREATE TRIGGER sale_return_trade_ins_no_update BEFORE UPDATE ON sale_return_trade_ins BEGIN SELECT RAISE(ABORT, 'تسوية قديم مرحّلة: لا تعديل'); END;
CREATE TRIGGER sale_return_trade_ins_no_delete BEFORE DELETE ON sale_return_trade_ins BEGIN SELECT RAISE(ABORT, 'تسوية قديم مرحّلة: لا حذف'); END;

-- Old goods settle part of the invoice, so payments plus old-goods value must equal the invoice total.
DROP VIEW financial_document_totals;
CREATE VIEW financial_document_totals AS
SELECT 'sale' AS kind, p.id AS document_id, count(c.id) AS line_count,
       (SELECT count(*) FROM sale_payments WHERE sale_id=p.id) AS payment_count,
       CASE WHEN count(c.id)>0 AND min(c.line_no)=1 AND max(c.line_no)=count(c.id)
         AND sum(c.net_total)=p.total
         AND sum(c.tax_amount)=p.tax_total
         AND sum(c.qty*c.unit_price)=p.subtotal
         AND sum(c.line_discount)=p.line_discount
         AND sum(c.invoice_share)=p.invoice_discount
         AND (SELECT count(*) FROM sale_payments WHERE sale_id=p.id)>0
         AND (SELECT sum(amount) FROM sale_payments WHERE sale_id=p.id)
             + coalesce((SELECT sum(value) FROM sale_trade_ins WHERE sale_id=p.id), 0)=p.total
       THEN 1 ELSE 0 END AS valid
FROM sales p LEFT JOIN sale_lines c ON c.sale_id=p.id
GROUP BY p.id
UNION ALL
SELECT 'purchase' AS kind, p.id AS document_id, count(c.id) AS line_count,
       0 AS payment_count,
       CASE WHEN count(c.id)>0 AND min(c.line_no)=1 AND max(c.line_no)=count(c.id)
         AND sum(c.net_total)+CASE WHEN p.prices_tax_inclusive=1 THEN 0 ELSE sum(c.tax_amount) END=p.total
         AND sum(c.tax_amount)=p.tax_total
         AND sum(c.freight_share)=p.freight_amount
         AND sum(c.invoice_share)=p.invoice_discount
       THEN 1 ELSE 0 END AS valid
FROM purchase_invoices p LEFT JOIN purchase_lines c ON c.invoice_id=p.id
GROUP BY p.id
UNION ALL
SELECT 'sale_return' AS kind, p.id AS document_id, count(c.id) AS line_count,
       0 AS payment_count,
       CASE WHEN count(c.id)>0 AND min(c.line_no)=1 AND max(c.line_no)=count(c.id)
         AND sum(c.value)=p.total
         AND sum(c.cost)=p.cost_total
         AND sum(c.tax_amount)=p.tax_total
       THEN 1 ELSE 0 END AS valid
FROM sale_returns p LEFT JOIN sale_return_lines c ON c.return_id=p.id
GROUP BY p.id
UNION ALL
SELECT 'purchase_return' AS kind, p.id AS document_id, count(c.id) AS line_count,
       0 AS payment_count,
       CASE WHEN count(c.id)>0 AND min(c.line_no)=1 AND max(c.line_no)=count(c.id)
         AND sum(c.value)=p.total
         AND sum(c.tax_amount)=p.tax_total
         AND sum(c.deductible_tax_amount)=p.deductible_tax_total
       THEN 1 ELSE 0 END AS valid
FROM purchase_returns p LEFT JOIN purchase_return_lines c ON c.return_id=p.id
GROUP BY p.id;

-- Existing users keep the same reach as their role template (new users take it from the template).
INSERT OR IGNORE INTO user_permissions (user_id, perm, allowed)
  SELECT id, 'sales.trade_in', 1 FROM users WHERE role IN ('manager', 'cashier');
