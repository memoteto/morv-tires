-- 0082: reversal documents for an instalment collection and for an old-goods sale; originals stay untouched.
-- A reversal is its own append-only row with its own entry; readers add it as a signed event on its own date.
CREATE TABLE installment_payment_reversals (
  id               INTEGER PRIMARY KEY,
  number           TEXT NOT NULL UNIQUE,
  request_key      TEXT NOT NULL UNIQUE CHECK (length(request_key) >= 8),
  payload_hash     TEXT NOT NULL,
  payment_id       INTEGER NOT NULL UNIQUE REFERENCES installment_payments(id),
  reversal_date    TEXT NOT NULL CHECK (reversal_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
  reason           TEXT NOT NULL CHECK (length(trim(reason)) >= 3),
  journal_entry_id INTEGER NOT NULL UNIQUE REFERENCES journal_entries(id),
  user_id          INTEGER REFERENCES users(id),
  at               TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S', 'now', 'localtime'))
);
CREATE TRIGGER installment_payment_reversals_after_payment BEFORE INSERT ON installment_payment_reversals
WHEN NEW.reversal_date < (SELECT payment_date FROM installment_payments WHERE id = NEW.payment_id)
BEGIN SELECT RAISE(ABORT, 'تاريخ عكس التحصيل يسبق تاريخ التحصيل'); END;
CREATE TRIGGER installment_payment_reversals_no_update BEFORE UPDATE ON installment_payment_reversals BEGIN SELECT RAISE(ABORT, 'عكس تحصيل مرحّل: لا تعديل'); END;
CREATE TRIGGER installment_payment_reversals_no_delete BEFORE DELETE ON installment_payment_reversals BEGIN SELECT RAISE(ABORT, 'عكس تحصيل مرحّل: لا حذف'); END;

CREATE TABLE old_goods_sale_reversals (
  id               INTEGER PRIMARY KEY,
  number           TEXT NOT NULL UNIQUE,
  request_key      TEXT NOT NULL UNIQUE CHECK (length(request_key) >= 8),
  payload_hash     TEXT NOT NULL,
  sale_id          INTEGER NOT NULL UNIQUE REFERENCES old_goods_sales(id),
  reversal_date    TEXT NOT NULL CHECK (reversal_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
  reason           TEXT NOT NULL CHECK (length(trim(reason)) >= 3),
  journal_entry_id INTEGER NOT NULL UNIQUE REFERENCES journal_entries(id),
  user_id          INTEGER REFERENCES users(id),
  at               TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S', 'now', 'localtime'))
);
CREATE TRIGGER old_goods_sale_reversals_after_sale BEFORE INSERT ON old_goods_sale_reversals
WHEN NEW.reversal_date < (SELECT sale_date FROM old_goods_sales WHERE id = NEW.sale_id)
BEGIN SELECT RAISE(ABORT, 'تاريخ عكس بيع القديم يسبق تاريخ البيع'); END;
CREATE TRIGGER old_goods_sale_reversals_no_update BEFORE UPDATE ON old_goods_sale_reversals BEGIN SELECT RAISE(ABORT, 'عكس بيع قديم مرحّل: لا تعديل'); END;
CREATE TRIGGER old_goods_sale_reversals_no_delete BEFORE DELETE ON old_goods_sale_reversals BEGIN SELECT RAISE(ABORT, 'عكس بيع قديم مرحّل: لا حذف'); END;

-- Instalment collections as signed events: a payment counts from its date, its reversal takes it back from its own.
CREATE VIEW installment_line_events AS
SELECT l.row_id AS row_id, l.payment_id AS payment_id, p.contract_id AS contract_id, p.payment_date AS event_date,
       p.method AS method, l.amount AS amount
FROM installment_payment_lines l JOIN installment_payments p ON p.id = l.payment_id
UNION ALL
SELECT l.row_id, l.payment_id, p.contract_id, v.reversal_date, p.method, -l.amount
FROM installment_payment_reversals v JOIN installment_payments p ON p.id = v.payment_id
JOIN installment_payment_lines l ON l.payment_id = p.id;

CREATE VIEW installment_payment_events AS
SELECT p.id AS payment_id, p.contract_id AS contract_id, p.payment_date AS event_date, p.method AS method,
       p.amount AS amount
FROM installment_payments p
UNION ALL
SELECT p.id, p.contract_id, v.reversal_date, p.method, -p.amount
FROM installment_payment_reversals v JOIN installment_payments p ON p.id = v.payment_id;

-- Old-goods sale lines whose sale has not been reversed: only these take stock out of the old-goods shelf.
CREATE VIEW live_old_goods_sale_lines AS
SELECT l.* FROM old_goods_sale_lines l
WHERE NOT EXISTS (SELECT 1 FROM old_goods_sale_reversals v WHERE v.sale_id = l.sale_id);

-- A returned-in-kind old item must not have been resold; a reversed resale puts it back on the shelf.
DROP TRIGGER sale_return_trade_ins_not_sold;
CREATE TRIGGER sale_return_trade_ins_not_sold BEFORE INSERT ON sale_return_trade_ins
WHEN NEW.handling = 'item' AND EXISTS(SELECT 1 FROM live_old_goods_sale_lines l JOIN sale_trade_ins t ON t.id = l.trade_in_id
                                      WHERE t.sale_id = NEW.sale_id)
BEGIN SELECT RAISE(ABORT, 'القديم بِيع ولا يُرد بعينه'); END;
