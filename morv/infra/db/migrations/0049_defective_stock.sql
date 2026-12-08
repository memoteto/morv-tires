-- المخزون المعيب: قطعة لكل (طبقة، دفعة DOT) بأساس قيمة ثابت. لا تُكتب بيانات قديمة هنا؛ الترحيل أداة منفصلة بموافقة.
CREATE TABLE defective_stock (
  id                INTEGER PRIMARY KEY,
  return_line_id    INTEGER NOT NULL REFERENCES sale_return_lines(id),
  segment_no        INTEGER NOT NULL CHECK (segment_no > 0),
  item_id           INTEGER NOT NULL REFERENCES items(id),
  layer_id          INTEGER NOT NULL REFERENCES cost_layers(id),
  lot_id            INTEGER REFERENCES stock_lots(id),
  status            TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'cosmetic', 'safety')),
  qty_in            INTEGER NOT NULL CHECK (qty_in > 0),
  qty_remaining     INTEGER NOT NULL CHECK (qty_remaining >= 0 AND qty_remaining <= qty_in),
  hist_in           INTEGER NOT NULL CHECK (hist_in >= 0),
  base_in           INTEGER NOT NULL CHECK (base_in >= 0),
  carried_remaining INTEGER NOT NULL CHECK (carried_remaining >= 0 AND carried_remaining <= base_in),
  received_date     TEXT NOT NULL,
  created_at        TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
  UNIQUE (return_line_id, segment_no),
  CHECK (qty_remaining > 0 OR carried_remaining = 0)
);
CREATE INDEX defective_stock_item ON defective_stock(item_id, status);

CREATE TRIGGER defective_stock_no_delete BEFORE DELETE ON defective_stock
BEGIN SELECT RAISE(ABORT, 'قطعة المعيب لا تُحذف'); END;

CREATE TRIGGER defective_stock_frozen_columns BEFORE UPDATE ON defective_stock
WHEN NEW.return_line_id <> OLD.return_line_id OR NEW.segment_no <> OLD.segment_no OR NEW.item_id <> OLD.item_id
  OR NEW.layer_id <> OLD.layer_id OR coalesce(NEW.lot_id, 0) <> coalesce(OLD.lot_id, 0) OR NEW.qty_in <> OLD.qty_in
  OR NEW.hist_in <> OLD.hist_in OR NEW.base_in <> OLD.base_in OR NEW.received_date <> OLD.received_date
BEGIN SELECT RAISE(ABORT, 'أعمدة الدخول في قطعة المعيب لا تُعدَّل'); END;
