-- RFQ purchase conversion: source links for posted purchase lines and a due date fixed at insert time.
ALTER TABLE purchase_invoices ADD COLUMN payment_days_snapshot INTEGER
  CHECK (payment_days_snapshot IS NULL OR payment_days_snapshot >= 0);
ALTER TABLE purchase_invoices ADD COLUMN due_date TEXT
  CHECK (due_date IS NULL OR due_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]');

-- Both or neither, and the date is always the received date plus the stored days.
CREATE TRIGGER purchase_invoices_due_consistent BEFORE INSERT ON purchase_invoices
WHEN (NEW.payment_days_snapshot IS NULL) <> (NEW.due_date IS NULL)
  OR (NEW.due_date IS NOT NULL
      AND NEW.due_date IS NOT date(NEW.received_date, '+' || NEW.payment_days_snapshot || ' days'))
BEGIN SELECT RAISE(ABORT, 'أجل الفاتورة غير متسق مع تاريخ الاستلام'); END;

CREATE TABLE purchase_rfq_links (
 purchase_line_id INTEGER PRIMARY KEY REFERENCES purchase_lines(id),
 award_line_id INTEGER NOT NULL REFERENCES rfq_award_lines(id),
 context_hash TEXT NOT NULL,
 user_id INTEGER NOT NULL REFERENCES users(id),
 created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);
CREATE INDEX purchase_rfq_links_award ON purchase_rfq_links(award_line_id);
CREATE TRIGGER purchase_rfq_links_no_update BEFORE UPDATE ON purchase_rfq_links
BEGIN SELECT RAISE(ABORT,'ربط المصدر لا يعدل ولا يحذف'); END;
CREATE TRIGGER purchase_rfq_links_no_delete BEFORE DELETE ON purchase_rfq_links
BEGIN SELECT RAISE(ABORT,'ربط المصدر لا يعدل ولا يحذف'); END;

-- Supplier and item must match the approved source; received plus cancelled never exceeds the approved quantity.
CREATE TRIGGER purchase_rfq_links_valid BEFORE INSERT ON purchase_rfq_links
WHEN NOT EXISTS(
  SELECT 1 FROM purchase_lines p JOIN purchase_invoices i ON i.id=p.invoice_id
  JOIN rfq_award_lines a ON a.id=NEW.award_line_id
  JOIN supplier_quote_lines ql ON ql.id=a.quote_line_id
  JOIN supplier_quote_revisions q ON q.id=ql.quote_revision_id
  WHERE p.id=NEW.purchase_line_id AND i.supplier_id=q.supplier_id AND p.item_id=ql.offered_item_id)
 OR coalesce((SELECT sum(p.qty) FROM purchase_rfq_links l JOIN purchase_lines p ON p.id=l.purchase_line_id
              WHERE l.award_line_id=NEW.award_line_id),0)
    + (SELECT qty FROM purchase_lines WHERE id=NEW.purchase_line_id)
    + coalesce((SELECT sum(qty) FROM rfq_award_cancellations WHERE award_line_id=NEW.award_line_id),0)
    > (SELECT qty FROM rfq_award_lines WHERE id=NEW.award_line_id)
BEGIN SELECT RAISE(ABORT,'ربط الاستلام يخالف المصدر أو يتجاوز المتبقي'); END;

-- What was already received cannot be cancelled.
CREATE TRIGGER rfq_award_cancellations_not_received BEFORE INSERT ON rfq_award_cancellations
WHEN coalesce((SELECT sum(p.qty) FROM purchase_rfq_links l JOIN purchase_lines p ON p.id=l.purchase_line_id
               WHERE l.award_line_id=NEW.award_line_id),0)
   + coalesce((SELECT sum(qty) FROM rfq_award_cancellations WHERE award_line_id=NEW.award_line_id),0)
   + NEW.qty > (SELECT qty FROM rfq_award_lines WHERE id=NEW.award_line_id)
BEGIN SELECT RAISE(ABORT,'لا يلغى ما استُلم فعليًا'); END;

-- An award is effective only while some approved quantity is neither received nor cancelled.
DROP TRIGGER rfq_awards_one_effective;
DROP TRIGGER rfq_revisions_blocked_by_award;
DROP VIEW rfq_award_balances;
CREATE VIEW rfq_award_balances AS
SELECT a.id AS award_id, a.request_id, a.rfq_revision_id, a.award_no,
 (SELECT coalesce(sum(l.qty),0) FROM rfq_award_lines l WHERE l.award_id=a.id) AS qty,
 (SELECT coalesce(sum(c.qty),0) FROM rfq_award_cancellations c JOIN rfq_award_lines l ON l.id=c.award_line_id
   WHERE l.award_id=a.id) AS cancelled,
 (SELECT coalesce(sum(p.qty),0) FROM purchase_rfq_links k JOIN purchase_lines p ON p.id=k.purchase_line_id
   JOIN rfq_award_lines l ON l.id=k.award_line_id WHERE l.award_id=a.id) AS received
FROM rfq_awards a WHERE a.sealed=1;
CREATE TRIGGER rfq_awards_one_effective BEFORE INSERT ON rfq_awards
WHEN EXISTS(SELECT 1 FROM rfq_award_balances WHERE request_id=NEW.request_id AND qty>cancelled+received)
BEGIN SELECT RAISE(ABORT,'يوجد اعتماد ساري لهذا الطلب؛ ألغه أولًا'); END;
CREATE TRIGGER rfq_revisions_blocked_by_award BEFORE INSERT ON rfq_revisions
WHEN NEW.revision_no>1 AND EXISTS(SELECT 1 FROM rfq_award_balances WHERE request_id=NEW.request_id AND qty>cancelled+received)
BEGIN SELECT RAISE(ABORT,'يوجد اعتماد ساري؛ ألغه قبل تعديل الطلب أو إلغائه'); END;
