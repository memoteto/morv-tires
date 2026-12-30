-- 0087: a posted sale line whose recorded quantity was too small is corrected by a separate document that links
-- the sale line to the posted stock-count shortage that already removed the extra units from stock.
-- A shortage line is linked whole, never in parts, and only while no live correction uses it.
-- The sale, its payments and its stock issue are never touched; only the cost the shortage booked on 5270 is
-- moved to the cost-of-sales account by a new entry. Corrections and their reversals are immutable.
CREATE TABLE sale_quantity_corrections (
  id                 INTEGER PRIMARY KEY,
  number             TEXT NOT NULL UNIQUE,
  request_key        TEXT NOT NULL UNIQUE CHECK (length(request_key) >= 8),
  payload_hash       TEXT NOT NULL,
  kind               TEXT NOT NULL CHECK (kind IN ('correction', 'reversal')),
  sale_id            INTEGER NOT NULL REFERENCES sales(id),
  sale_line_id       INTEGER NOT NULL REFERENCES sale_lines(id),
  item_id            INTEGER NOT NULL REFERENCES items(id),
  adjustment_id      INTEGER NOT NULL REFERENCES stock_adjustments(id),
  adjustment_line_id INTEGER NOT NULL REFERENCES stock_adjustment_lines(id),
  qty                INTEGER NOT NULL CHECK (qty > 0),
  amount             INTEGER NOT NULL CHECK (amount > 0),
  cogs_account       TEXT NOT NULL CHECK (cogs_account GLOB '5[0-9][0-9][0-9]'),
  reason             TEXT NOT NULL CHECK (length(trim(reason)) >= 3),
  reference          TEXT,
  confirmed_same_sale INTEGER NOT NULL CHECK (confirmed_same_sale = 1),
  confirmed_wrong_link INTEGER NOT NULL DEFAULT 0 CHECK (confirmed_wrong_link IN (0, 1)),
  correction_date    TEXT NOT NULL CHECK (correction_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),  -- the day it was done
  posting_date       TEXT NOT NULL CHECK (posting_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),  -- the day of its ledger entry
  reverses_id        INTEGER UNIQUE REFERENCES sale_quantity_corrections(id),
  journal_entry_id   INTEGER NOT NULL UNIQUE REFERENCES journal_entries(id),
  user_id            INTEGER NOT NULL REFERENCES users(id),
  at                 TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S', 'now', 'localtime')),
  CHECK ((kind = 'reversal') = (reverses_id IS NOT NULL)),
  CHECK (kind = 'correction' OR confirmed_wrong_link = 1)
);
CREATE INDEX sale_quantity_corrections_line ON sale_quantity_corrections(sale_line_id);
CREATE INDEX sale_quantity_corrections_adjustment ON sale_quantity_corrections(adjustment_line_id);

CREATE TRIGGER sale_quantity_corrections_fixed BEFORE UPDATE ON sale_quantity_corrections
BEGIN SELECT RAISE(ABORT, 'تصحيح كمية البيع مرحّل: لا يُعدَّل'); END;
CREATE TRIGGER sale_quantity_corrections_no_delete BEFORE DELETE ON sale_quantity_corrections
BEGIN SELECT RAISE(ABORT, 'تصحيح كمية البيع مرحّل: الحذف ممنوع'); END;

CREATE VIEW active_sale_quantity_corrections AS
SELECT c.* FROM sale_quantity_corrections c
WHERE c.kind = 'correction' AND NOT EXISTS (SELECT 1 FROM sale_quantity_corrections r WHERE r.reverses_id = c.id);

CREATE VIEW sale_line_quantities AS
SELECT l.id AS sale_line_id, l.qty AS recorded_qty,
       coalesce((SELECT sum(c.qty) FROM active_sale_quantity_corrections c WHERE c.sale_line_id = l.id), 0) AS added_qty,
       l.qty + coalesce((SELECT sum(c.qty) FROM active_sale_quantity_corrections c WHERE c.sale_line_id = l.id), 0)
         AS effective_qty
FROM sale_lines l;

CREATE TRIGGER sale_quantity_corrections_link BEFORE INSERT ON sale_quantity_corrections
WHEN NEW.kind = 'correction'
BEGIN
  SELECT RAISE(ABORT, 'سطر البيع لا يطابق الفاتورة أو الصنف')
  WHERE NOT EXISTS (SELECT 1 FROM sale_lines l WHERE l.id = NEW.sale_line_id AND l.sale_id = NEW.sale_id
                    AND l.item_id = NEW.item_id);
  SELECT RAISE(ABORT, 'سطر التسوية ليس عجزًا مرحّلًا لنفس الصنف')
  WHERE NOT EXISTS (SELECT 1 FROM stock_adjustment_lines a JOIN stock_adjustments h ON h.id = a.adjustment_id
                    WHERE a.id = NEW.adjustment_line_id AND a.adjustment_id = NEW.adjustment_id
                      AND a.item_id = NEW.item_id AND a.direction = 'loss' AND h.kind = 'adjustment');
  SELECT RAISE(ABORT, 'تسوية الجرد معكوسة')
  WHERE EXISTS (SELECT 1 FROM stock_adjustments r WHERE r.reverses_id = NEW.adjustment_id);
  SELECT RAISE(ABORT, 'سطر البيع عليه مرتجع؛ لا يُصحَّح بعده')
  WHERE EXISTS (SELECT 1 FROM sale_return_lines x WHERE x.sale_line_id = NEW.sale_line_id);
  SELECT RAISE(ABORT, 'تاريخ الترحيل سابق لتاريخ الفاتورة أو التسوية')
  WHERE NEW.posting_date < (SELECT sale_date FROM sales WHERE id = NEW.sale_id)
     OR NEW.posting_date < (SELECT h.adjust_date FROM stock_adjustments h WHERE h.id = NEW.adjustment_id);
  SELECT RAISE(ABORT, 'تاريخ الترحيل يسبق آخر عكس مرتبط بالسطر أو التسوية نفسها')
  WHERE NEW.posting_date < coalesce((SELECT max(r.posting_date) FROM sale_quantity_corrections r
                                     WHERE r.kind = 'reversal' AND (r.sale_line_id = NEW.sale_line_id
                                        OR r.adjustment_line_id = NEW.adjustment_line_id)), '');
  SELECT RAISE(ABORT, 'تاريخ الترحيل لا يطابق تاريخ القيد')
  WHERE NEW.posting_date <> (SELECT entry_date FROM journal_entries WHERE id = NEW.journal_entry_id);
  SELECT RAISE(ABORT, 'تسوية الجرد سابقة لتاريخ البيع')
  WHERE (SELECT h.adjust_date FROM stock_adjustments h WHERE h.id = NEW.adjustment_id)
        < (SELECT sale_date FROM sales WHERE id = NEW.sale_id);
  SELECT RAISE(ABORT, 'يُربط سطر التسوية بكامل كميته فقط')
  WHERE NEW.qty <> (SELECT qty FROM stock_adjustment_lines WHERE id = NEW.adjustment_line_id);
  SELECT RAISE(ABORT, 'سطر التسوية مرتبط بتصحيح فعّال')
  WHERE EXISTS (SELECT 1 FROM active_sale_quantity_corrections c WHERE c.adjustment_line_id = NEW.adjustment_line_id);
END;

CREATE TRIGGER sale_quantity_corrections_reversal BEFORE INSERT ON sale_quantity_corrections
WHEN NEW.kind = 'reversal'
BEGIN
  SELECT RAISE(ABORT, 'العكس يطابق التصحيح الأصلي فقط')
  WHERE NOT EXISTS (SELECT 1 FROM sale_quantity_corrections c
                    WHERE c.id = NEW.reverses_id AND c.kind = 'correction' AND c.sale_id = NEW.sale_id
                      AND c.sale_line_id = NEW.sale_line_id AND c.item_id = NEW.item_id
                      AND c.adjustment_id = NEW.adjustment_id AND c.adjustment_line_id = NEW.adjustment_line_id
                      AND c.qty = NEW.qty AND c.amount = NEW.amount AND c.cogs_account = NEW.cogs_account);
  SELECT RAISE(ABORT, 'تاريخ ترحيل العكس سابق لتاريخ ترحيل التصحيح أو لا يطابق القيد')
  WHERE NEW.posting_date < (SELECT c.posting_date FROM sale_quantity_corrections c WHERE c.id = NEW.reverses_id)
     OR NEW.posting_date <> (SELECT entry_date FROM journal_entries WHERE id = NEW.journal_entry_id);
  SELECT RAISE(ABORT, 'سطر البيع عليه مرتجع؛ لا يُعكس التصحيح')
  WHERE EXISTS (SELECT 1 FROM sale_return_lines x WHERE x.sale_line_id = NEW.sale_line_id);
END;

-- A count adjustment that a live correction relies on cannot be reversed, and a line with a live correction
-- cannot be returned: both guards live here so no other code path can bypass them.
CREATE TRIGGER stock_adjustments_correction_in_use BEFORE INSERT ON stock_adjustments
WHEN NEW.kind = 'reversal'
 AND EXISTS (SELECT 1 FROM active_sale_quantity_corrections c WHERE c.adjustment_id = NEW.reverses_id)
BEGIN SELECT RAISE(ABORT, 'التسوية مرتبطة بتصحيح كمية بيع فعّال؛ اعكس التصحيح أولًا'); END;
CREATE TRIGGER sale_return_lines_corrected_quantity BEFORE INSERT ON sale_return_lines
WHEN EXISTS (SELECT 1 FROM active_sale_quantity_corrections c WHERE c.sale_line_id = NEW.sale_line_id)
BEGIN SELECT RAISE(ABORT, 'كمية سطر البيع مصحَّحة؛ المرتجع منه موقوف حتى اعتماد معالجته'); END;
