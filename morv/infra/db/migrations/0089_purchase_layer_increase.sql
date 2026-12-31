-- Allow a purchase-quantity-correction increase: qty_remaining may exceed qty_received only through the
-- audited quantity_corrections path (preview_purchase/post_purchase_correction), never by a direct write; the
-- immutable received facts (qty_received, cost_total) are untouched by that path, same as decrease already is.

-- quantity_corrections_purchase_layer (0087) is a trigger on another table that references cost_layers by
-- name; drop it first so the cost_layers rebuild below never needs SQLite to rewrite or validate that
-- reference mid-rebuild (renaming cost_layers itself, even briefly, makes SQLite rewrite every other object's
-- stored body that names it, which this project's SQLite/Python build does not reliably undo on a later
-- rename back). Recreated unchanged, word for word, once the new cost_layers is in place under its own name.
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

-- A layer can only grow qty_remaining above qty_received through quantity_corrections_purchase_layer's own
-- "untouched" guard (qty_remaining = qty_received, writedown_remaining = 0 at insert time), so this cannot be
-- used to silently inflate stock outside that audited, permissioned, reversible path.
CREATE TRIGGER quantity_corrections_purchase_layer BEFORE INSERT ON quantity_corrections
WHEN NEW.kind = 'correction' AND NEW.path = 'purchase_layer'
BEGIN
  SELECT RAISE(ABORT, 'سطر الشراء لا يطابق الفاتورة أو الصنف')
  WHERE NOT EXISTS (SELECT 1 FROM purchase_lines l WHERE l.id = NEW.purchase_line_id
                    AND l.invoice_id = NEW.purchase_invoice_id AND l.item_id = NEW.item_id);
  SELECT RAISE(ABORT, 'طبقة التكلفة لا تطابق سطر الشراء')
  WHERE NOT EXISTS (SELECT 1 FROM cost_layers k WHERE k.id = NEW.cost_layer_id
                    AND k.purchase_line_id = NEW.purchase_line_id);
  -- Narrowed (owner-directed, migration 0089) from "ever touched at all" to "touched on or before this very
  -- posting_date": a layer consumed or returned to strictly AFTER it is not retroactively affected by this
  -- correction and stays safe to correct; mirrors stock_asof.layer_touched_on_or_before, which the Python
  -- preview already checks before reaching this insert. A writedown still blocks unconditionally (any row in
  -- cost_layers.writedown_remaining), since its own cost-per-unit calc depends on the qty/cost split as it
  -- stood when applied, which an earlier-dated correction could invalidate either way around.
  SELECT RAISE(ABORT, 'توجد حركة على الدفعة بتاريخ يساوي أو يسبق تاريخ الترحيل، أو انخفضت قيمتها؛ لا تصحيح آمن لتكلفتها')
  WHERE EXISTS (
    SELECT 1 FROM cost_allocations a
    LEFT JOIN stock_issues si ON si.id = a.issue_id
    LEFT JOIN journal_entries je ON je.id = si.journal_entry_id
    LEFT JOIN sale_return_lines rl ON rl.id = a.return_line_id
    LEFT JOIN sale_returns sr ON sr.id = rl.return_id
    LEFT JOIN journal_entries jr ON jr.id = sr.journal_entry_id
    LEFT JOIN purchase_return_lines prl ON prl.id = a.purchase_return_line_id
    LEFT JOIN purchase_returns pr ON pr.id = prl.return_id
    LEFT JOIN journal_entries jp ON jp.id = pr.journal_entry_id
    LEFT JOIN stock_adjustment_lines sal ON sal.id = a.adjustment_line_id
    LEFT JOIN stock_adjustments sa ON sa.id = sal.adjustment_id
    LEFT JOIN journal_entries ja ON ja.id = sa.journal_entry_id
    LEFT JOIN opening_balance_lines obl ON obl.id = a.opening_line_id
    LEFT JOIN opening_balances ob ON ob.id = obl.opening_id
    LEFT JOIN journal_entries jo ON jo.id = obl.journal_entry_id
    WHERE a.layer_id = NEW.cost_layer_id AND a.correction_id IS NULL
      AND coalesce(je.entry_date, jr.entry_date, jp.entry_date, ja.entry_date, jo.entry_date,
                   sr.return_date, pr.return_date, sa.adjust_date, ob.opening_date) <= NEW.posting_date
  ) OR EXISTS (SELECT 1 FROM cost_layers k WHERE k.id = NEW.cost_layer_id AND k.writedown_remaining <> 0);
  SELECT RAISE(ABORT, 'سطر الشراء مرتبط بتصحيح فعّال آخر')
  WHERE EXISTS (SELECT 1 FROM active_quantity_corrections c WHERE c.purchase_line_id = NEW.purchase_line_id);
  SELECT RAISE(ABORT, 'تاريخ الترحيل سابق لتاريخ الاستلام')
  WHERE NEW.posting_date < (SELECT received_date FROM purchase_invoices WHERE id = NEW.purchase_invoice_id);
  SELECT RAISE(ABORT, 'تاريخ الترحيل يسبق آخر عكس مرتبط بالسطر')
  WHERE NEW.posting_date < coalesce((SELECT max(r.posting_date) FROM quantity_corrections r
                                     WHERE r.kind = 'reversal' AND r.purchase_line_id = NEW.purchase_line_id), '');
END;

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

-- Dropping cost_layers' old "qty_remaining <= qty_received" CHECK above (replaced by ">= 0" alone) removed
-- every DB-level ceiling on it; this puts a real one back, without reinstating the old blanket limit the
-- increase correction needs to cross: the excess over qty_received may never be more than what an active,
-- audited purchase_layer correction on this specific layer has added (the "documented correction"). A ">"
-- comparison, not "<>", so ordinary consumption afterward (qty_remaining falling back toward qty_received)
-- is never blocked by this trigger; only growth past what the audited corrections justify is.
CREATE TRIGGER cost_layers_qty_remaining_bounded BEFORE UPDATE OF qty_remaining ON cost_layers
WHEN NEW.qty_remaining > OLD.qty_received
BEGIN
  SELECT RAISE(ABORT, 'رصيد الدفعة يتجاوز ما تبرره التصحيحات الموثقة')
  WHERE NEW.qty_remaining > OLD.qty_received + coalesce(
    (SELECT CASE direction WHEN 'increase' THEN qty ELSE -qty END FROM active_quantity_corrections
     WHERE doc_type = 'purchase' AND cost_layer_id = OLD.id), 0);
END;
