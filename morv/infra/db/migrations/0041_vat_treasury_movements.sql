-- Extend immutable treasury documents for VAT netting and actual payment; retain every legacy column and row.
CREATE TABLE treasury_movements_v41 (
  id               INTEGER PRIMARY KEY,
  number           TEXT NOT NULL UNIQUE,
  request_key      TEXT NOT NULL UNIQUE CHECK (length(request_key) >= 8),
  payload_hash     TEXT NOT NULL,
  kind             TEXT NOT NULL CHECK (kind IN
                     ('transfer', 'expense', 'partner_withdrawal', 'partner_deposit', 'partner_capital',
                      'supplier_payment', 'vat_settlement', 'vat_payment', 'reversal')),
  movement_date    TEXT NOT NULL CHECK (movement_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
  amount           INTEGER NOT NULL CHECK (amount > 0),
  debit_account    TEXT NOT NULL REFERENCES accounts(code),
  credit_account   TEXT NOT NULL REFERENCES accounts(code),
  partner_id       INTEGER REFERENCES partners(id),
  supplier_id      INTEGER REFERENCES suppliers(id),
  reference        TEXT,
  memo             TEXT NOT NULL CHECK (length(trim(memo)) > 0),
  reverses_id      INTEGER UNIQUE REFERENCES treasury_movements(id),
  journal_entry_id INTEGER NOT NULL UNIQUE REFERENCES journal_entries(id),
  user_id          INTEGER REFERENCES users(id),
  at               TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S', 'now', 'localtime')),
  vat_period_end TEXT CHECK (vat_period_end IS NULL OR (vat_period_end GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]' AND vat_period_end <= movement_date)),
  CHECK (debit_account <> credit_account),
  CHECK ((kind = 'reversal') = (reverses_id IS NOT NULL)),
  CHECK (kind <> 'supplier_payment' OR supplier_id IS NOT NULL),
  CHECK (kind NOT IN ('partner_withdrawal', 'partner_deposit', 'partner_capital') OR partner_id IS NOT NULL),
  CHECK (kind = 'reversal' OR (kind IN ('vat_settlement','vat_payment')) = (vat_period_end IS NOT NULL)),
  CHECK (kind NOT IN ('vat_settlement','vat_payment') OR (partner_id IS NULL AND supplier_id IS NULL)),
  CHECK (kind <> 'vat_settlement' OR (debit_account='2350' AND credit_account='1520')),
  CHECK (kind <> 'vat_payment' OR (debit_account='2350' AND credit_account IN ('1110','1130','1210','1220','1230')
    AND length(trim(coalesce(reference,''))) > 0))
);
INSERT INTO treasury_movements_v41
  (id,number,request_key,payload_hash,kind,movement_date,amount,debit_account,credit_account,partner_id,supplier_id,
   reference,memo,reverses_id,journal_entry_id,user_id,at)
  SELECT id,number,request_key,payload_hash,kind,movement_date,amount,debit_account,credit_account,partner_id,supplier_id,
         reference,memo,reverses_id,journal_entry_id,user_id,at FROM treasury_movements;
DROP TABLE treasury_movements;
ALTER TABLE treasury_movements_v41 RENAME TO treasury_movements;

CREATE INDEX treasury_movements_supplier ON treasury_movements(supplier_id) WHERE supplier_id IS NOT NULL;
CREATE INDEX treasury_movements_partner ON treasury_movements(partner_id) WHERE partner_id IS NOT NULL;

CREATE TRIGGER treasury_movements_no_update BEFORE UPDATE ON treasury_movements
BEGIN SELECT RAISE(ABORT, 'حركة خزينة مرحّلة: لا تعديل؛ التصحيح بحركة عكسية'); END;
CREATE TRIGGER treasury_movements_no_delete BEFORE DELETE ON treasury_movements
BEGIN SELECT RAISE(ABORT, 'حركة خزينة مرحّلة: لا حذف؛ التصحيح بحركة عكسية'); END;
CREATE INDEX treasury_movements_vat_period ON treasury_movements(vat_period_end) WHERE vat_period_end IS NOT NULL;
CREATE TRIGGER treasury_vat_settlement_once BEFORE INSERT ON treasury_movements
WHEN NEW.kind='vat_settlement' AND EXISTS (
  SELECT 1 FROM treasury_movements m WHERE m.kind='vat_settlement' AND m.vat_period_end>=NEW.vat_period_end
  AND NOT EXISTS (SELECT 1 FROM treasury_movements r WHERE r.reverses_id=m.id))
BEGIN SELECT RAISE(ABORT, 'توجد تسوية قائمة لهذه الفترة أو لفترة لاحقة'); END;
CREATE TRIGGER treasury_vat_receipt_once BEFORE INSERT ON treasury_movements
WHEN NEW.kind='vat_payment' AND EXISTS (
  SELECT 1 FROM treasury_movements m WHERE m.kind='vat_payment' AND m.reference=NEW.reference COLLATE NOCASE
  AND NOT EXISTS (SELECT 1 FROM treasury_movements r WHERE r.reverses_id=m.id))
BEGIN SELECT RAISE(ABORT, 'مرجع سداد الضريبة مستخدم في حركة قائمة'); END;
CREATE TRIGGER treasury_vat_reversal_period BEFORE INSERT ON treasury_movements
WHEN NEW.kind='reversal' AND NEW.vat_period_end IS NOT
  (SELECT vat_period_end FROM treasury_movements WHERE id=NEW.reverses_id)
BEGIN SELECT RAISE(ABORT, 'فترة عكس الحركة الضريبية لا تطابق الأصل'); END;
