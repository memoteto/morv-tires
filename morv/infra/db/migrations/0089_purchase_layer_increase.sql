-- Allow a purchase-quantity-correction increase: qty_remaining may exceed qty_received only through the
-- audited quantity_corrections path (preview_purchase/post_purchase_correction), never by a direct write; the
-- immutable received facts (qty_received, cost_total) are untouched by that path, same as decrease already is.

-- quantity_corrections_purchase_layer (0087) is a trigger on another table that references cost_layers by
-- name; drop it first so the cost_layers rebuild below never needs SQLite to rewrite or validate that
-- reference mid-rebuild (renaming cost_layers itself, even briefly, makes SQLite rewrite every other object's
-- stored body that names it, which this project's SQLite/Python build does not reliably undo on a later
-- rename back). Recreated after both cost_layers and stock_lots have their final names.
DROP TRIGGER quantity_corrections_purchase_layer;

CREATE TABLE cost_layers_new (
  id                 INTEGER PRIMARY KEY,
  item_id            INTEGER NOT NULL REFERENCES items(id),
  purchase_line_id   INTEGER UNIQUE REFERENCES purchase_lines(id),
  adjustment_line_id INTEGER UNIQUE REFERENCES stock_adjustment_lines(id),
  opening_line_id    INTEGER UNIQUE REFERENCES opening_balance_lines(id),
  received_date      TEXT NOT NULL,
  qty_received       INTEGER NOT NULL CHECK (qty_received > 0),
  cost_total         INTEGER NOT NULL CHECK (cost_total > 0),
  qty_remaining      INTEGER NOT NULL CHECK (qty_remaining >= 0),
  cost_remaining     INTEGER NOT NULL CHECK (cost_remaining >= 0 AND cost_remaining <= cost_total),
  writedown_remaining INTEGER NOT NULL DEFAULT 0 CHECK (writedown_remaining >= 0 AND writedown_remaining <= cost_remaining),
  CHECK ((qty_remaining = 0) = (cost_remaining = 0)),
  CHECK ((purchase_line_id IS NOT NULL) + (adjustment_line_id IS NOT NULL) + (opening_line_id IS NOT NULL) = 1)
);
INSERT INTO cost_layers_new (id, item_id, purchase_line_id, adjustment_line_id, opening_line_id, received_date,
                             qty_received, cost_total, qty_remaining, cost_remaining, writedown_remaining)
  SELECT id, item_id, purchase_line_id, adjustment_line_id, opening_line_id, received_date, qty_received, cost_total,
         qty_remaining, cost_remaining, writedown_remaining FROM cost_layers;
DROP TABLE cost_layers;
ALTER TABLE cost_layers_new RENAME TO cost_layers;
CREATE INDEX cost_layers_open ON cost_layers(item_id, id) WHERE qty_remaining > 0;
CREATE INDEX cost_layers_item ON cost_layers(item_id);
CREATE TRIGGER cost_layers_fixed BEFORE UPDATE OF item_id, purchase_line_id, adjustment_line_id, opening_line_id,
  received_date, qty_received, cost_total ON cost_layers BEGIN SELECT RAISE(ABORT, 'طبقة تكلفة: بياناتها ثابتة'); END;
CREATE TRIGGER cost_layers_no_delete BEFORE DELETE ON cost_layers BEGIN SELECT RAISE(ABORT, 'طبقة تكلفة: الحذف ممنوع'); END;
CREATE TRIGGER cost_layers_item_matches_line BEFORE INSERT ON cost_layers
WHEN NEW.purchase_line_id IS NOT NULL
 AND NEW.item_id IS NOT (SELECT item_id FROM purchase_lines WHERE id = NEW.purchase_line_id)
BEGIN SELECT RAISE(ABORT, 'هوية الصنف في الطبقة لا تطابق سطر الشراء'); END;
CREATE TRIGGER cost_layers_item_matches_adjustment BEFORE INSERT ON cost_layers
WHEN NEW.adjustment_line_id IS NOT NULL
 AND NEW.item_id IS NOT (SELECT item_id FROM stock_adjustment_lines WHERE id = NEW.adjustment_line_id)
BEGIN SELECT RAISE(ABORT, 'هوية الصنف في الطبقة لا تطابق سطر التسوية'); END;
CREATE TRIGGER cost_layers_item_matches_opening BEFORE INSERT ON cost_layers
WHEN NEW.opening_line_id IS NOT NULL
 AND NEW.item_id IS NOT (SELECT item_id FROM opening_balance_lines WHERE id = NEW.opening_line_id)
BEGIN SELECT RAISE(ABORT, 'هوية الصنف في الطبقة لا تطابق سطر الرصيد الافتتاحي'); END;

-- Same relaxation on the lot's physical qty_on_hand, which an increase correction also moves; qty_received
-- stays the immutable received fact (stock_lots_fixed still guards it), only its ceiling on qty_on_hand lifts.
CREATE TABLE stock_lots_new (
  id                 INTEGER PRIMARY KEY,
  ref_no             TEXT NOT NULL UNIQUE,
  item_id            INTEGER NOT NULL REFERENCES items(id),
  purchase_line_id   INTEGER UNIQUE REFERENCES purchase_lines(id),
  adjustment_line_id INTEGER UNIQUE REFERENCES stock_adjustment_lines(id),
  opening_line_id    INTEGER UNIQUE REFERENCES opening_balance_lines(id),
  dot                TEXT CHECK (dot IS NULL OR dot GLOB '[0-9][0-9][0-9][0-9]'),
  mfg_key            INTEGER,
  received_date      TEXT NOT NULL,
  qty_received       INTEGER NOT NULL CHECK (qty_received > 0),
  qty_on_hand        INTEGER NOT NULL CHECK (qty_on_hand >= 0),
  purchase_unit_cost INTEGER NOT NULL CHECK (purchase_unit_cost > 0),
  CHECK ((dot IS NULL) = (mfg_key IS NULL)),
  CHECK ((purchase_line_id IS NOT NULL) + (adjustment_line_id IS NOT NULL) + (opening_line_id IS NOT NULL) = 1)
);
INSERT INTO stock_lots_new (id, ref_no, item_id, purchase_line_id, adjustment_line_id, opening_line_id, dot,
                            mfg_key, received_date, qty_received, qty_on_hand, purchase_unit_cost)
  SELECT id, ref_no, item_id, purchase_line_id, adjustment_line_id, opening_line_id, dot, mfg_key, received_date,
         qty_received, qty_on_hand, purchase_unit_cost FROM stock_lots;
DROP TABLE stock_lots;
ALTER TABLE stock_lots_new RENAME TO stock_lots;
CREATE INDEX stock_lots_item ON stock_lots(item_id, mfg_key, id);
CREATE TRIGGER stock_lots_no_delete BEFORE DELETE ON stock_lots BEGIN SELECT RAISE(ABORT, 'دفعة مرحّلة: الحذف ممنوع'); END;
CREATE TRIGGER stock_lots_item_matches_line BEFORE INSERT ON stock_lots
WHEN NEW.purchase_line_id IS NOT NULL
 AND NEW.item_id IS NOT (SELECT item_id FROM purchase_lines WHERE id = NEW.purchase_line_id)
BEGIN SELECT RAISE(ABORT, 'هوية الصنف في الدفعة لا تطابق سطر الشراء'); END;
CREATE TRIGGER stock_lots_item_matches_adjustment BEFORE INSERT ON stock_lots
WHEN NEW.adjustment_line_id IS NOT NULL
 AND NEW.item_id IS NOT (SELECT item_id FROM stock_adjustment_lines WHERE id = NEW.adjustment_line_id)
BEGIN SELECT RAISE(ABORT, 'هوية الصنف في الدفعة لا تطابق سطر التسوية'); END;
CREATE TRIGGER stock_lots_item_matches_opening BEFORE INSERT ON stock_lots
WHEN NEW.opening_line_id IS NOT NULL
 AND NEW.item_id IS NOT (SELECT item_id FROM opening_balance_lines WHERE id = NEW.opening_line_id)
BEGIN SELECT RAISE(ABORT, 'هوية الصنف في الدفعة لا تطابق سطر الرصيد الافتتاحي'); END;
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

-- The immutable receipt ceiling is adjusted only by an active, documented purchase correction.
CREATE TRIGGER cost_layers_qty_insert_bounded BEFORE INSERT ON cost_layers
WHEN NEW.qty_remaining > NEW.qty_received
BEGIN SELECT RAISE(ABORT, 'رصيد طبقة التكلفة يتجاوز الكمية المستلمة'); END;
CREATE TRIGGER cost_layers_qty_remaining_bounded BEFORE UPDATE OF qty_remaining ON cost_layers
WHEN NEW.qty_remaining > NEW.qty_received + coalesce(
    (SELECT sum(CASE direction WHEN 'increase' THEN qty ELSE -qty END) FROM active_quantity_corrections
     WHERE doc_type='purchase' AND cost_layer_id=NEW.id), 0)
BEGIN SELECT RAISE(ABORT, 'رصيد طبقة التكلفة يتجاوز ما تبرره التصحيحات الموثقة'); END;

CREATE TRIGGER stock_lots_qty_insert_bounded BEFORE INSERT ON stock_lots
WHEN NEW.qty_on_hand > NEW.qty_received
BEGIN SELECT RAISE(ABORT, 'رصيد الدفعة يتجاوز الكمية المستلمة'); END;
CREATE TRIGGER stock_lots_qty_on_hand_bounded BEFORE UPDATE OF qty_on_hand ON stock_lots
WHEN NEW.qty_on_hand > NEW.qty_received + coalesce(
    (SELECT sum(CASE direction WHEN 'increase' THEN qty ELSE -qty END) FROM active_quantity_corrections
     WHERE doc_type='purchase' AND purchase_line_id=NEW.purchase_line_id), 0)
BEGIN SELECT RAISE(ABORT, 'رصيد الدفعة يتجاوز ما تبرره التصحيحات الموثقة'); END;

CREATE TRIGGER quantity_corrections_purchase_layer BEFORE INSERT ON quantity_corrections
WHEN NEW.path = 'purchase_layer'
BEGIN
  SELECT RAISE(ABORT, 'صنف الشراء لا يطابق الفاتورة أو الصنف')
  WHERE NOT EXISTS (SELECT 1 FROM purchase_lines l WHERE l.id=NEW.purchase_line_id
                    AND l.invoice_id=NEW.purchase_invoice_id AND l.item_id=NEW.item_id);
  SELECT RAISE(ABORT, 'طبقة التكلفة لا تطابق صنف الشراء')
  WHERE NOT EXISTS (SELECT 1 FROM cost_layers k WHERE k.id=NEW.cost_layer_id
                    AND k.purchase_line_id=NEW.purchase_line_id);
  SELECT RAISE(ABORT, 'توجد حركة أو تقييم على الدفعة؛ لا تصحيح آمن لتكلفتها')
  WHERE EXISTS (SELECT 1 FROM cost_allocations a LEFT JOIN quantity_corrections q ON q.id=a.correction_id
                WHERE a.layer_id=NEW.cost_layer_id
                AND NOT coalesce(q.path='purchase_layer' AND q.purchase_line_id=NEW.purchase_line_id, 0))
     OR EXISTS (SELECT 1 FROM stock_movements m JOIN stock_lots t ON t.id=m.lot_id
                LEFT JOIN quantity_corrections q ON q.id=m.correction_id
                WHERE t.purchase_line_id=NEW.purchase_line_id AND m.kind <> 'receipt'
                AND NOT coalesce(q.path='purchase_layer' AND q.purchase_line_id=NEW.purchase_line_id, 0))
     OR EXISTS (SELECT 1 FROM inventory_writedown_lines l JOIN inventory_writedowns n ON n.id=l.writedown_id
                WHERE l.layer_id=NEW.cost_layer_id AND n.status='posted');
  SELECT RAISE(ABORT, 'رصيد الدفعة يتجاوز الكمية المصححة')
  WHERE EXISTS (SELECT 1 FROM cost_layers k WHERE k.id=NEW.cost_layer_id AND k.qty_remaining >
      k.qty_received + CASE WHEN NEW.kind='reversal' THEN 0 WHEN NEW.direction='increase' THEN NEW.qty ELSE -NEW.qty END)
     OR EXISTS (SELECT 1 FROM stock_lots t WHERE t.purchase_line_id=NEW.purchase_line_id AND t.qty_on_hand >
      t.qty_received + CASE WHEN NEW.kind='reversal' THEN 0 WHEN NEW.direction='increase' THEN NEW.qty ELSE -NEW.qty END);
  SELECT RAISE(ABORT, 'صنف الشراء مرتبط بتصحيح فعّال آخر')
  WHERE NEW.kind='correction'
    AND EXISTS (SELECT 1 FROM active_quantity_corrections q WHERE q.purchase_line_id=NEW.purchase_line_id);
  SELECT RAISE(ABORT, 'تاريخ الترحيل سابق لتاريخ الاستلام')
  WHERE NEW.posting_date < (SELECT received_date FROM purchase_invoices WHERE id=NEW.purchase_invoice_id);
END;

CREATE TRIGGER quantity_corrections_chronology BEFORE INSERT ON quantity_corrections
BEGIN
  SELECT RAISE(ABORT, 'تاريخ الترحيل يسبق آخر عكس أو تصحيح مرتبط بالصنف')
  WHERE NOT (NEW.kind='reversal' AND NEW.posting_date <
    (SELECT posting_date FROM quantity_corrections WHERE id=NEW.reverses_id))
    AND EXISTS (SELECT 1 FROM quantity_corrections q WHERE q.posting_date > NEW.posting_date
    AND (q.sale_line_id=NEW.sale_line_id OR q.purchase_line_id=NEW.purchase_line_id
         OR q.adjustment_line_id=NEW.adjustment_line_id));
  SELECT RAISE(ABORT, 'الكمية بعد التصحيح أو العكس يجب ألا تقل عن وحدة واحدة')
  WHERE NEW.doc_type='sale' AND ((NEW.kind='reversal')=(NEW.direction='increase'))
    AND (SELECT effective_qty FROM sale_line_quantities WHERE sale_line_id=NEW.sale_line_id) <= NEW.qty;
  SELECT RAISE(ABORT, 'اعكس أولًا تصحيح النقص اللاحق المرتبط بهذا الصنف')
  WHERE NEW.kind='reversal' AND NEW.path='direct' AND NEW.direction='decrease'
    AND EXISTS (SELECT 1 FROM active_quantity_corrections q WHERE q.path='direct' AND q.direction='decrease'
                AND q.sale_line_id=NEW.sale_line_id AND q.id>NEW.reverses_id);
END;
