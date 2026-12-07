-- Seal posted financial documents without changing their immutable business rows.
CREATE VIEW financial_document_totals AS
-- audit-query-begin
SELECT 'sale' AS kind, p.id AS document_id, count(c.id) AS line_count,
       (SELECT count(*) FROM sale_payments WHERE sale_id=p.id) AS payment_count,
       CASE WHEN count(c.id)>0 AND min(c.line_no)=1 AND max(c.line_no)=count(c.id)
         AND sum(c.net_total)=p.total
         AND sum(c.tax_amount)=p.tax_total
         AND sum(c.qty*c.unit_price)=p.subtotal
         AND sum(c.line_discount)=p.line_discount
         AND sum(c.invoice_share)=p.invoice_discount
         AND (SELECT count(*) FROM sale_payments WHERE sale_id=p.id)>0
         AND (SELECT sum(amount) FROM sale_payments WHERE sale_id=p.id)=p.total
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
GROUP BY p.id
-- audit-query-end
;

-- Refuse inconsistent historical headers instead of silently blessing or rewriting them.
CREATE TEMP TABLE document_history_guard (
  valid INTEGER CONSTRAINT financial_history_consistent CHECK(valid=1)
);
INSERT INTO document_history_guard SELECT valid FROM financial_document_totals WHERE valid=0 LIMIT 1;
DROP TABLE document_history_guard;

-- The deferred self-FK makes an unsealed manifest impossible to commit with FK enforcement on.
CREATE TABLE financial_document_shapes (
  kind TEXT NOT NULL CHECK(kind IN ('sale','purchase','sale_return','purchase_return')),
  document_id INTEGER NOT NULL CHECK(document_id>0),
  line_count INTEGER NOT NULL CHECK(line_count>0),
  payment_count INTEGER NOT NULL CHECK(
    (kind='sale' AND payment_count>0) OR (kind<>'sale' AND payment_count=0)),
  sealed INTEGER NOT NULL DEFAULT 0 CHECK(sealed IN (0,1)),
  required_sealed INTEGER NOT NULL DEFAULT 1 CHECK(required_sealed=1),
  PRIMARY KEY(kind,document_id),
  UNIQUE(kind,document_id,sealed),
  FOREIGN KEY(kind,document_id,required_sealed)
    REFERENCES financial_document_shapes(kind,document_id,sealed) DEFERRABLE INITIALLY DEFERRED
) WITHOUT ROWID;
INSERT INTO financial_document_shapes(kind,document_id,line_count,payment_count,sealed)
SELECT kind,document_id,line_count,payment_count,1 FROM financial_document_totals;

CREATE TRIGGER financial_document_shape_new BEFORE INSERT ON financial_document_shapes
WHEN NEW.sealed<>0 OR EXISTS(
  SELECT 1 FROM financial_document_shapes WHERE kind=NEW.kind AND document_id=NEW.document_id)
BEGIN SELECT RAISE(ABORT,'مستند مالي مغلق: لا إعادة فتح'); END;

CREATE TRIGGER financial_document_shape_seal BEFORE UPDATE ON financial_document_shapes
WHEN NOT (OLD.sealed=0 AND NEW.sealed=1 AND OLD.kind=NEW.kind AND OLD.document_id=NEW.document_id
          AND OLD.line_count=NEW.line_count AND OLD.payment_count=NEW.payment_count
          AND OLD.required_sealed=NEW.required_sealed
          AND EXISTS(SELECT 1 FROM financial_document_totals
                     WHERE kind=OLD.kind AND document_id=OLD.document_id AND valid=1
                       AND line_count=OLD.line_count AND payment_count=OLD.payment_count))
BEGIN SELECT RAISE(ABORT,'مستند مالي ناقص أو مغلق: لا تعديل'); END;

CREATE TRIGGER financial_document_shape_no_delete BEFORE DELETE ON financial_document_shapes
BEGIN SELECT RAISE(ABORT,'مستند مالي مغلق: لا حذف'); END;

CREATE TRIGGER sales_require_shape BEFORE INSERT ON sales
WHEN NOT EXISTS(SELECT 1 FROM financial_document_shapes
                WHERE kind='sale' AND document_id=NEW.id AND sealed=0)
  OR EXISTS(SELECT 1 FROM sales WHERE id=NEW.id)
BEGIN SELECT RAISE(ABORT,'مستند مالي بلا سجل إنشاء مفتوح'); END;

CREATE TRIGGER sale_lines_require_open_shape BEFORE INSERT ON sale_lines
WHEN NOT EXISTS(SELECT 1 FROM financial_document_shapes
                WHERE kind='sale' AND document_id=NEW.sale_id AND sealed=0
                  AND NEW.line_no<=line_count)
  OR EXISTS(SELECT 1 FROM sale_lines WHERE id=NEW.id)
BEGIN SELECT RAISE(ABORT,'مستند مالي مغلق: لا إضافة سطور'); END;

CREATE TRIGGER sale_payments_require_open_shape BEFORE INSERT ON sale_payments
WHEN NOT EXISTS(SELECT 1 FROM financial_document_shapes
                WHERE kind='sale' AND document_id=NEW.sale_id AND sealed=0
                  AND payment_count>(SELECT count(*) FROM sale_payments WHERE sale_id=NEW.sale_id))
  OR EXISTS(SELECT 1 FROM sale_payments WHERE id=NEW.id)
BEGIN SELECT RAISE(ABORT,'مستند مالي مغلق: لا إضافة دفعات'); END;

CREATE TRIGGER purchase_invoices_require_shape BEFORE INSERT ON purchase_invoices
WHEN NOT EXISTS(SELECT 1 FROM financial_document_shapes
                WHERE kind='purchase' AND document_id=NEW.id AND sealed=0)
  OR EXISTS(SELECT 1 FROM purchase_invoices WHERE id=NEW.id)
BEGIN SELECT RAISE(ABORT,'مستند مالي بلا سجل إنشاء مفتوح'); END;

CREATE TRIGGER purchase_lines_require_open_shape BEFORE INSERT ON purchase_lines
WHEN NOT EXISTS(SELECT 1 FROM financial_document_shapes
                WHERE kind='purchase' AND document_id=NEW.invoice_id AND sealed=0
                  AND NEW.line_no<=line_count)
  OR EXISTS(SELECT 1 FROM purchase_lines WHERE id=NEW.id)
BEGIN SELECT RAISE(ABORT,'مستند مالي مغلق: لا إضافة سطور'); END;

CREATE TRIGGER sale_returns_require_shape BEFORE INSERT ON sale_returns
WHEN NOT EXISTS(SELECT 1 FROM financial_document_shapes
                WHERE kind='sale_return' AND document_id=NEW.id AND sealed=0)
  OR EXISTS(SELECT 1 FROM sale_returns WHERE id=NEW.id)
BEGIN SELECT RAISE(ABORT,'مستند مالي بلا سجل إنشاء مفتوح'); END;

CREATE TRIGGER sale_return_lines_require_open_shape BEFORE INSERT ON sale_return_lines
WHEN NOT EXISTS(SELECT 1 FROM financial_document_shapes
                WHERE kind='sale_return' AND document_id=NEW.return_id AND sealed=0
                  AND NEW.line_no<=line_count)
  OR EXISTS(SELECT 1 FROM sale_return_lines WHERE id=NEW.id)
BEGIN SELECT RAISE(ABORT,'مستند مالي مغلق: لا إضافة سطور'); END;

CREATE TRIGGER purchase_returns_require_shape BEFORE INSERT ON purchase_returns
WHEN NOT EXISTS(SELECT 1 FROM financial_document_shapes
                WHERE kind='purchase_return' AND document_id=NEW.id AND sealed=0)
  OR EXISTS(SELECT 1 FROM purchase_returns WHERE id=NEW.id)
BEGIN SELECT RAISE(ABORT,'مستند مالي بلا سجل إنشاء مفتوح'); END;

CREATE TRIGGER purchase_return_lines_require_open_shape BEFORE INSERT ON purchase_return_lines
WHEN NOT EXISTS(SELECT 1 FROM financial_document_shapes
                WHERE kind='purchase_return' AND document_id=NEW.return_id AND sealed=0
                  AND NEW.line_no<=line_count)
  OR EXISTS(SELECT 1 FROM purchase_return_lines WHERE id=NEW.id)
BEGIN SELECT RAISE(ABORT,'مستند مالي مغلق: لا إضافة سطور'); END;
