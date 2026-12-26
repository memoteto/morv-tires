-- 0084: a lot's DOT may be corrected, never anything else on the lot; the audit row must be written just before.
DROP TRIGGER stock_lots_fixed;
CREATE TRIGGER stock_lots_fixed BEFORE UPDATE OF ref_no, item_id, purchase_line_id, adjustment_line_id, opening_line_id,
  received_date, qty_received, purchase_unit_cost ON stock_lots
BEGIN SELECT RAISE(ABORT, 'دفعة مرحّلة: بياناتها ثابتة'); END;
CREATE TRIGGER stock_lots_dot_correction BEFORE UPDATE OF dot, mfg_key ON stock_lots
WHEN OLD.dot IS NULL OR NEW.dot IS NULL OR OLD.dot IS NEW.dot
  OR NEW.mfg_key IS NOT CAST(substr(NEW.dot, 3, 2) AS INTEGER) * 100 + CAST(substr(NEW.dot, 1, 2) AS INTEGER)
  OR NOT EXISTS (SELECT 1 FROM audit_log WHERE id = (SELECT max(id) FROM audit_log) AND action = 'lot.dot_correct'
                 AND entity = 'stock_lot' AND entity_id = CAST(OLD.id AS TEXT))
BEGIN SELECT RAISE(ABORT, 'دفعة مرحّلة: رمز DOT لا يتغير إلا بتصحيح مدقَّق'); END;
