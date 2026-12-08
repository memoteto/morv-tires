-- Named personal funding obligations, independent of partners and employee advances.
INSERT INTO accounts (code, name, parent_code, kind, normal_side, postable)
VALUES ('2360', 'مستحقات المسؤولين', '23', 'liability', 'credit', 1);

CREATE TABLE personal_creditors (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL COLLATE NOCASE UNIQUE CHECK (length(trim(name)) BETWEEN 1 AND 150),
  user_id INTEGER NOT NULL REFERENCES users(id),
  at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S', 'now', 'localtime'))
);
CREATE TRIGGER personal_creditors_no_update BEFORE UPDATE ON personal_creditors
BEGIN SELECT RAISE(ABORT, 'هوية المسؤول محفوظة ولا تعدل'); END;
CREATE TRIGGER personal_creditors_no_delete BEFORE DELETE ON personal_creditors
BEGIN SELECT RAISE(ABORT, 'لا تحذف هوية المسؤول'); END;

CREATE TABLE personal_funding_documents (
  id INTEGER PRIMARY KEY,
  number TEXT NOT NULL UNIQUE,
  request_key TEXT NOT NULL UNIQUE CHECK (length(request_key) >= 8),
  payload_hash TEXT NOT NULL,
  creditor_id INTEGER NOT NULL REFERENCES personal_creditors(id),
  kind TEXT NOT NULL CHECK (kind IN ('funding','repayment','reversal')),
  movement_date TEXT NOT NULL CHECK (movement_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
  amount INTEGER NOT NULL CHECK (typeof(amount)='integer' AND amount > 0 AND amount <= 1000000000000),
  effect INTEGER NOT NULL CHECK (typeof(effect)='integer' AND effect IN (amount,-amount)),
  money_account TEXT NOT NULL REFERENCES accounts(code)
    CHECK (money_account IN ('1110','1130','1210','1220','1230')),
  memo TEXT NOT NULL CHECK (length(trim(memo)) > 0),
  reverses_id INTEGER UNIQUE REFERENCES personal_funding_documents(id),
  journal_entry_id INTEGER NOT NULL UNIQUE REFERENCES journal_entries(id),
  user_id INTEGER NOT NULL REFERENCES users(id),
  at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S', 'now', 'localtime')),
  CHECK ((kind='reversal') = (reverses_id IS NOT NULL)),
  CHECK (kind <> 'funding' OR effect=amount),
  CHECK (kind <> 'repayment' OR effect=-amount)
);
CREATE INDEX personal_funding_creditor_date ON personal_funding_documents(creditor_id,movement_date,id);
CREATE TRIGGER personal_funding_no_update BEFORE UPDATE ON personal_funding_documents
BEGIN SELECT RAISE(ABORT, 'مستند مستحقات مرحل؛ التصحيح بالعكس'); END;
CREATE TRIGGER personal_funding_no_delete BEFORE DELETE ON personal_funding_documents
BEGIN SELECT RAISE(ABORT, 'لا تحذف مستند مستحقات مرحل'); END;
CREATE TRIGGER personal_funding_reversal_guard BEFORE INSERT ON personal_funding_documents
WHEN NEW.kind='reversal' AND NOT EXISTS (
 SELECT 1 FROM personal_funding_documents o WHERE o.id=NEW.reverses_id AND o.kind<>'reversal'
 AND o.creditor_id=NEW.creditor_id AND o.amount=NEW.amount AND o.effect=-NEW.effect
 AND o.money_account=NEW.money_account AND o.movement_date<=NEW.movement_date)
BEGIN SELECT RAISE(ABORT, 'مستند العكس لا يطابق الأصل'); END;
CREATE TRIGGER personal_funding_journal_guard BEFORE INSERT ON personal_funding_documents
WHEN NOT EXISTS (
 SELECT 1 FROM journal_entries e WHERE e.id=NEW.journal_entry_id AND e.status='posted'
 AND e.source_type='personal_funding' AND e.source_id=NEW.id AND e.entry_date=NEW.movement_date
 AND e.line_count=2 AND e.total=NEW.amount
 AND EXISTS (SELECT 1 FROM journal_lines l WHERE l.entry_id=e.id AND l.account_code='2360'
   AND l.debit=max(-NEW.effect,0) AND l.credit=max(NEW.effect,0))
 AND EXISTS (SELECT 1 FROM journal_lines l WHERE l.entry_id=e.id AND l.account_code=NEW.money_account
   AND l.debit=max(NEW.effect,0) AND l.credit=max(-NEW.effect,0)))
BEGIN SELECT RAISE(ABORT, 'قيد مستحقات المسؤول لا يطابق المستند'); END;

CREATE TABLE personal_funding_links (
  movement_id INTEGER PRIMARY KEY REFERENCES treasury_movements(id),
  funding_id INTEGER NOT NULL UNIQUE REFERENCES personal_funding_documents(id)
);
CREATE TRIGGER personal_funding_links_guard BEFORE INSERT ON personal_funding_links
WHEN NOT EXISTS (
 SELECT 1 FROM treasury_movements m JOIN personal_funding_documents f ON f.id=NEW.funding_id
 WHERE m.id=NEW.movement_id AND f.kind='funding' AND m.kind IN ('transfer','expense','partner_withdrawal','supplier_payment')
 AND m.credit_account=f.money_account AND m.movement_date=f.movement_date)
BEGIN SELECT RAISE(ABORT, 'ربط التمويل بحركة الصرف غير مطابق'); END;
CREATE TRIGGER personal_funding_links_no_update BEFORE UPDATE ON personal_funding_links
BEGIN SELECT RAISE(ABORT, 'رابط التمويل ثابت'); END;
CREATE TRIGGER personal_funding_links_no_delete BEFORE DELETE ON personal_funding_links
BEGIN SELECT RAISE(ABORT, 'رابط التمويل ثابت'); END;
