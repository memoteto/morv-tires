ALTER TABLE sale_return_lines ADD COLUMN writedown_released INTEGER NOT NULL DEFAULT 0
  CHECK (writedown_released >= 0 AND writedown_released <= cost);

CREATE TABLE inventory_revaluation_requests (
  id                    INTEGER PRIMARY KEY,
  return_line_id        INTEGER NOT NULL REFERENCES sale_return_lines(id),
  layer_id              INTEGER NOT NULL REFERENCES cost_layers(id),
  item_id               INTEGER NOT NULL REFERENCES items(id),
  return_date           TEXT NOT NULL,
  released              INTEGER NOT NULL CHECK (released >= 0),
  restored              INTEGER NOT NULL CHECK (restored >= 0),
  reason                TEXT NOT NULL CHECK (reason IN ('missing', 'stale')),
  status                TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'closed')),
  closed_by_writedown_id INTEGER REFERENCES inventory_writedowns(id),
  closed_at             TEXT,
  created_at            TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
  UNIQUE (return_line_id, layer_id),
  CHECK ((status = 'closed') = (closed_by_writedown_id IS NOT NULL AND closed_at IS NOT NULL))
);
CREATE INDEX inventory_revaluation_open ON inventory_revaluation_requests(status, return_date);

CREATE TRIGGER inventory_revaluation_no_delete BEFORE DELETE ON inventory_revaluation_requests
BEGIN SELECT RAISE(ABORT, 'طلب إعادة التقييم لا يُحذف'); END;

CREATE TRIGGER inventory_revaluation_close_only BEFORE UPDATE ON inventory_revaluation_requests
WHEN OLD.status = 'closed' OR NEW.return_line_id <> OLD.return_line_id OR NEW.layer_id <> OLD.layer_id
  OR NEW.item_id <> OLD.item_id OR NEW.return_date <> OLD.return_date OR NEW.released <> OLD.released
  OR NEW.restored <> OLD.restored OR NEW.reason <> OLD.reason
BEGIN SELECT RAISE(ABORT, 'طلب إعادة التقييم يُغلق فقط ولا يُعدَّل'); END;
