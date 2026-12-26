-- 0084: a tyre lot's DOT may be corrected, never anything else on the lot, and every correction keeps its history.
-- The guard accepts a change only when the newest correction row names this lot and these exact old and new codes,
-- so a correction cannot be replayed or reused for another code.
CREATE TABLE stock_lot_dot_corrections (
  id      INTEGER PRIMARY KEY,
  lot_id  INTEGER NOT NULL REFERENCES stock_lots(id),
  old_dot TEXT NOT NULL CHECK (old_dot GLOB '[0-9][0-9][0-9][0-9]'),
  new_dot TEXT NOT NULL CHECK (new_dot GLOB '[0-9][0-9][0-9][0-9]' AND new_dot <> old_dot),
  reason  TEXT NOT NULL CHECK (length(trim(reason)) BETWEEN 3 AND 300),
  user_id INTEGER NOT NULL REFERENCES users(id),
  at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S', 'now', 'localtime'))
);
CREATE INDEX stock_lot_dot_corrections_lot ON stock_lot_dot_corrections(lot_id, id);
CREATE TRIGGER stock_lot_dot_corrections_fixed BEFORE UPDATE ON stock_lot_dot_corrections
BEGIN SELECT RAISE(ABORT, 'تصحيح DOT مسجَّل: لا يُعدَّل'); END;
CREATE TRIGGER stock_lot_dot_corrections_no_delete BEFORE DELETE ON stock_lot_dot_corrections
BEGIN SELECT RAISE(ABORT, 'تصحيح DOT مسجَّل: الحذف ممنوع'); END;

DROP TRIGGER stock_lots_fixed;
CREATE TRIGGER stock_lots_fixed BEFORE UPDATE OF ref_no, item_id, purchase_line_id, adjustment_line_id, opening_line_id,
  received_date, qty_received, purchase_unit_cost ON stock_lots
BEGIN SELECT RAISE(ABORT, 'دفعة مرحّلة: بياناتها ثابتة'); END;
CREATE TRIGGER stock_lots_dot_correction BEFORE UPDATE OF dot, mfg_key ON stock_lots
WHEN OLD.dot IS NULL OR NEW.dot IS NULL OR OLD.dot IS NEW.dot
  OR (SELECT kind FROM items WHERE id = OLD.item_id) <> 'tire'
  OR NEW.mfg_key IS NOT CAST(substr(NEW.dot, 3, 2) AS INTEGER) * 100 + CAST(substr(NEW.dot, 1, 2) AS INTEGER)
  OR NOT EXISTS (SELECT 1 FROM stock_lot_dot_corrections
                 WHERE id = (SELECT max(id) FROM stock_lot_dot_corrections)
                   AND lot_id = OLD.id AND old_dot = OLD.dot AND new_dot = NEW.dot)
BEGIN SELECT RAISE(ABORT, 'دفعة مرحّلة: رمز DOT لا يتغير إلا بتصحيح مسجَّل لإطار'); END;
