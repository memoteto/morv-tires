-- 0088: the "direct" sale paths need their own stock trail, distinct from a sale, a return or an adjustment.
-- An increase is a plain stock_issues row (source_type='quantity_correction'); nothing new there. A decrease
-- restores part of the *original* issue's own layers and lots, so cost_allocations and stock_movements need a
-- correction_id reference of their own, never borrowed from return_line_id or adjustment_line_id. Not 0088:
-- that number belongs to PR #500's own migration on a separate branch.
CREATE TABLE cost_allocations_new (
  id                      INTEGER PRIMARY KEY,
  issue_id                INTEGER REFERENCES stock_issues(id),
  return_line_id          INTEGER REFERENCES sale_return_lines(id),
  purchase_return_line_id INTEGER REFERENCES purchase_return_lines(id),
  adjustment_line_id      INTEGER REFERENCES stock_adjustment_lines(id),
  opening_line_id         INTEGER REFERENCES opening_balance_lines(id),
  correction_id           INTEGER REFERENCES quantity_corrections(id),
  layer_id                INTEGER NOT NULL REFERENCES cost_layers(id),
  qty                     INTEGER NOT NULL CHECK (qty <> 0),
  cost                    INTEGER NOT NULL,
  writedown_released      INTEGER NOT NULL DEFAULT 0
    CHECK ((cost >= 0 AND writedown_released >= 0 AND writedown_released <= cost)
        OR (cost < 0 AND writedown_released <= 0 AND writedown_released >= cost)),
  CHECK ((issue_id IS NOT NULL) + (return_line_id IS NOT NULL) + (purchase_return_line_id IS NOT NULL)
         + (adjustment_line_id IS NOT NULL) + (opening_line_id IS NOT NULL) + (correction_id IS NOT NULL) = 1),
  -- correction_id takes either sign: a forward decrease restores to stock (qty<0), a reversal of either
  -- direction inverts whatever its own correction originally moved, so it can land on either side too.
  CHECK (CASE WHEN issue_id IS NOT NULL THEN qty > 0 AND cost >= 0
              WHEN adjustment_line_id IS NOT NULL OR opening_line_id IS NOT NULL OR correction_id IS NOT NULL
                THEN (qty > 0 AND cost >= 0) OR (qty < 0 AND cost <= 0)
              ELSE qty < 0 AND cost <= 0 END)
);
INSERT INTO cost_allocations_new (id, issue_id, return_line_id, purchase_return_line_id, adjustment_line_id,
                                  opening_line_id, layer_id, qty, cost, writedown_released)
  SELECT id, issue_id, return_line_id, purchase_return_line_id, adjustment_line_id, opening_line_id, layer_id,
         qty, cost, writedown_released FROM cost_allocations;
DROP TABLE cost_allocations;
ALTER TABLE cost_allocations_new RENAME TO cost_allocations;
CREATE INDEX cost_allocations_issue ON cost_allocations(issue_id);
CREATE INDEX cost_allocations_layer ON cost_allocations(layer_id);
CREATE INDEX cost_allocations_return ON cost_allocations(return_line_id);
CREATE INDEX cost_allocations_purchase_return ON cost_allocations(purchase_return_line_id);
CREATE INDEX cost_allocations_adjustment ON cost_allocations(adjustment_line_id);
CREATE INDEX cost_allocations_opening ON cost_allocations(opening_line_id);
CREATE INDEX cost_allocations_correction ON cost_allocations(correction_id);
CREATE TRIGGER cost_allocations_no_update BEFORE UPDATE ON cost_allocations BEGIN SELECT RAISE(ABORT, 'تخصيص مرحّل: التعديل ممنوع'); END;
CREATE TRIGGER cost_allocations_no_delete BEFORE DELETE ON cost_allocations BEGIN SELECT RAISE(ABORT, 'تخصيص مرحّل: الحذف ممنوع'); END;

CREATE TABLE stock_movements_new (
  id                      INTEGER PRIMARY KEY,
  item_id                 INTEGER NOT NULL REFERENCES items(id),
  lot_id                  INTEGER NOT NULL REFERENCES stock_lots(id),
  kind                    TEXT NOT NULL CHECK (kind IN ('receipt', 'issue', 'return', 'restock', 'adjust_in',
                                                        'adjust_out', 'opening_in', 'opening_out', 'correction_in', 'correction_out')),
  qty                     INTEGER NOT NULL CHECK (qty <> 0),
  purchase_line_id        INTEGER REFERENCES purchase_lines(id),
  issue_id                INTEGER REFERENCES stock_issues(id),
  return_line_id          INTEGER REFERENCES sale_return_lines(id),
  purchase_return_line_id INTEGER REFERENCES purchase_return_lines(id),
  adjustment_line_id      INTEGER REFERENCES stock_adjustment_lines(id),
  opening_line_id         INTEGER REFERENCES opening_balance_lines(id),
  correction_id           INTEGER REFERENCES quantity_corrections(id),
  picked_non_oldest       INTEGER NOT NULL DEFAULT 0 CHECK (picked_non_oldest IN (0, 1)),
  override_reason         TEXT,
  user_id                 INTEGER REFERENCES users(id),
  at                      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S', 'now', 'localtime')),
  CHECK ((kind IN ('issue', 'adjust_out', 'opening_out', 'correction_out')) = (qty < 0)),
  CHECK ((kind = 'receipt') = (purchase_line_id IS NOT NULL)),
  CHECK ((kind = 'issue') = (issue_id IS NOT NULL)),
  CHECK ((kind = 'return') = (return_line_id IS NOT NULL)),
  CHECK ((kind = 'restock') = (purchase_return_line_id IS NOT NULL)),
  CHECK ((kind IN ('adjust_in', 'adjust_out')) = (adjustment_line_id IS NOT NULL)),
  CHECK ((kind IN ('opening_in', 'opening_out')) = (opening_line_id IS NOT NULL)),
  CHECK ((kind IN ('correction_in', 'correction_out')) = (correction_id IS NOT NULL)),
  CHECK (picked_non_oldest = 0 OR length(trim(coalesce(override_reason, ''))) >= 3)
);
INSERT INTO stock_movements_new (id, item_id, lot_id, kind, qty, purchase_line_id, issue_id, return_line_id,
                                 purchase_return_line_id, adjustment_line_id, opening_line_id, picked_non_oldest,
                                 override_reason, user_id, at)
  SELECT id, item_id, lot_id, kind, qty, purchase_line_id, issue_id, return_line_id, purchase_return_line_id,
         adjustment_line_id, opening_line_id, picked_non_oldest, override_reason, user_id, at FROM stock_movements;
DROP TABLE stock_movements;
ALTER TABLE stock_movements_new RENAME TO stock_movements;
CREATE INDEX stock_movements_item ON stock_movements(item_id);
CREATE INDEX stock_movements_lot ON stock_movements(lot_id);
CREATE INDEX stock_movements_issue ON stock_movements(issue_id);
CREATE INDEX stock_movements_return ON stock_movements(return_line_id);
CREATE INDEX stock_movements_purchase_return ON stock_movements(purchase_return_line_id);
CREATE INDEX stock_movements_adjustment ON stock_movements(adjustment_line_id);
CREATE INDEX stock_movements_opening ON stock_movements(opening_line_id);
CREATE INDEX stock_movements_correction ON stock_movements(correction_id);
CREATE TRIGGER stock_movements_no_update BEFORE UPDATE ON stock_movements BEGIN SELECT RAISE(ABORT, 'حركة مرحّلة: التعديل ممنوع'); END;
CREATE TRIGGER stock_movements_no_delete BEFORE DELETE ON stock_movements BEGIN SELECT RAISE(ABORT, 'حركة مرحّلة: الحذف ممنوع'); END;
