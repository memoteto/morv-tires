-- 0088: a posted treasury expense recorded under a wrong expense account is moved to the right one by a separate
-- document linked to the original movement. One entry (Dr new account / Cr old account) and nothing else:
-- no payment, no cash or bank line, no change to the original movement. Documents and reversals are immutable.
CREATE TABLE expense_reclassifications (
  id               INTEGER PRIMARY KEY,
  number           TEXT NOT NULL UNIQUE,
  request_key      TEXT NOT NULL UNIQUE CHECK (length(request_key) >= 8),
  payload_hash     TEXT NOT NULL,
  kind             TEXT NOT NULL CHECK (kind IN ('reclassification', 'reversal')),
  movement_id      INTEGER NOT NULL REFERENCES treasury_movements(id),
  from_account     TEXT NOT NULL REFERENCES accounts(code) CHECK (from_account IN ('5210','5220','5230','5240','5250','5260','5290')),
  to_account       TEXT NOT NULL REFERENCES accounts(code) CHECK (to_account IN ('5210','5220','5230','5240','5250','5260','5290')),
  amount           INTEGER NOT NULL CHECK (amount > 0),
  reason           TEXT NOT NULL CHECK (length(trim(reason)) >= 3),
  confirmed        INTEGER NOT NULL CHECK (confirmed = 1),
  correction_date  TEXT NOT NULL CHECK (correction_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
  posting_date     TEXT NOT NULL CHECK (posting_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
  reverses_id      INTEGER UNIQUE REFERENCES expense_reclassifications(id),
  journal_entry_id INTEGER NOT NULL UNIQUE REFERENCES journal_entries(id),
  user_id          INTEGER NOT NULL REFERENCES users(id),
  at               TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S', 'now', 'localtime')),
  CHECK (from_account <> to_account),
  CHECK ((kind = 'reversal') = (reverses_id IS NOT NULL))
);
CREATE INDEX expense_reclassifications_movement ON expense_reclassifications(movement_id);

CREATE TRIGGER expense_reclassifications_fixed BEFORE UPDATE ON expense_reclassifications
BEGIN SELECT RAISE(ABORT, 'إعادة تصنيف المصروف مرحّلة: لا تُعدَّل'); END;
CREATE TRIGGER expense_reclassifications_no_delete BEFORE DELETE ON expense_reclassifications
BEGIN SELECT RAISE(ABORT, 'إعادة تصنيف المصروف مرحّلة: الحذف ممنوع'); END;

CREATE VIEW active_expense_reclassifications AS
SELECT r.* FROM expense_reclassifications r
WHERE r.kind = 'reclassification'
  AND NOT EXISTS (SELECT 1 FROM expense_reclassifications x WHERE x.reverses_id = r.id);

-- The expense account a movement stands under now: the original one unless a live reclassification moved it.
CREATE VIEW expense_movement_accounts AS
SELECT m.id AS movement_id, m.debit_account AS original_account,
       coalesce((SELECT a.to_account FROM active_expense_reclassifications a WHERE a.movement_id = m.id),
                m.debit_account) AS current_account
FROM treasury_movements m WHERE m.kind = 'expense';

CREATE TRIGGER expense_reclassifications_link BEFORE INSERT ON expense_reclassifications
WHEN NEW.kind = 'reclassification'
BEGIN
  SELECT RAISE(ABORT, 'المستند الأصلي ليس مصروفًا مرحّلًا بهذا الحساب والمبلغ')
  WHERE NOT EXISTS (SELECT 1 FROM treasury_movements m
                    WHERE m.id = NEW.movement_id AND m.kind = 'expense' AND m.debit_account = NEW.from_account
                      AND m.amount = NEW.amount);
  SELECT RAISE(ABORT, 'المصروف معكوس؛ لا يُعاد تصنيفه')
  WHERE EXISTS (SELECT 1 FROM treasury_movements r WHERE r.reverses_id = NEW.movement_id);
  SELECT RAISE(ABORT, 'المصروف معاد تصنيفه وتصنيفه فعّال؛ اعكسه أولًا')
  WHERE EXISTS (SELECT 1 FROM active_expense_reclassifications a WHERE a.movement_id = NEW.movement_id);
  SELECT RAISE(ABORT, 'تاريخ الترحيل سابق لتاريخ المصروف')
  WHERE NEW.posting_date < (SELECT movement_date FROM treasury_movements WHERE id = NEW.movement_id);
  SELECT RAISE(ABORT, 'تاريخ الترحيل يسبق آخر عكس لإعادة تصنيف المصروف نفسه')
  WHERE NEW.posting_date < coalesce((SELECT max(r.posting_date) FROM expense_reclassifications r
                                     WHERE r.kind = 'reversal' AND r.movement_id = NEW.movement_id), '');
  SELECT RAISE(ABORT, 'تاريخ الترحيل لا يطابق تاريخ القيد')
  WHERE NEW.posting_date <> (SELECT entry_date FROM journal_entries WHERE id = NEW.journal_entry_id);
END;

CREATE TRIGGER expense_reclassifications_reversal BEFORE INSERT ON expense_reclassifications
WHEN NEW.kind = 'reversal'
BEGIN
  SELECT RAISE(ABORT, 'العكس يطابق إعادة التصنيف الأصلية فقط')
  WHERE NOT EXISTS (SELECT 1 FROM expense_reclassifications c
                    WHERE c.id = NEW.reverses_id AND c.kind = 'reclassification' AND c.movement_id = NEW.movement_id
                      AND c.from_account = NEW.from_account AND c.to_account = NEW.to_account
                      AND c.amount = NEW.amount);
  SELECT RAISE(ABORT, 'تاريخ ترحيل العكس سابق لتاريخ ترحيل إعادة التصنيف')
  WHERE NEW.posting_date < (SELECT c.posting_date FROM expense_reclassifications c WHERE c.id = NEW.reverses_id);
  SELECT RAISE(ABORT, 'تاريخ الترحيل لا يطابق تاريخ القيد')
  WHERE NEW.posting_date <> (SELECT entry_date FROM journal_entries WHERE id = NEW.journal_entry_id);
END;

-- A movement whose expense was moved cannot be reversed until the reclassification is reversed first:
-- the mirror entry would credit the account the cost no longer stands under.
CREATE TRIGGER treasury_movements_reclassified_in_use BEFORE INSERT ON treasury_movements
WHEN NEW.kind = 'reversal'
 AND EXISTS (SELECT 1 FROM active_expense_reclassifications a WHERE a.movement_id = NEW.reverses_id)
BEGIN SELECT RAISE(ABORT, 'المصروف معاد تصنيفه؛ اعكس إعادة التصنيف أولًا'); END;
