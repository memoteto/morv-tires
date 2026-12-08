-- P07 stage 2: NRV valuation documents and the per-layer writedown balance (decisions d1-d5, 30 Nov 2026).
-- cost_layers.cost_remaining is never touched; the writedown lives beside it and ties to account 1490.

ALTER TABLE cost_layers ADD COLUMN writedown_remaining INTEGER NOT NULL DEFAULT 0
  CHECK (writedown_remaining >= 0 AND writedown_remaining <= cost_remaining);

CREATE TABLE inventory_writedowns (
  id              INTEGER PRIMARY KEY,
  number          TEXT NOT NULL UNIQUE,
  request_key     TEXT NOT NULL UNIQUE CHECK (length(request_key) >= 8),
  payload_hash    TEXT NOT NULL,
  kind            TEXT NOT NULL CHECK (kind IN ('valuation', 'void')),
  status          TEXT NOT NULL CHECK (status IN ('prepared', 'posted', 'rejected', 'cancelled')),
  valuation_date  TEXT NOT NULL CHECK (valuation_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
  reason          TEXT NOT NULL CHECK (length(trim(reason)) >= 3),
  basis           TEXT NOT NULL CHECK (length(trim(basis)) >= 3),
  reverses_id     INTEGER UNIQUE REFERENCES inventory_writedowns(id),
  entry_id        INTEGER UNIQUE REFERENCES journal_entries(id),
  prepared_by     INTEGER NOT NULL REFERENCES users(id),
  prepared_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S', 'now', 'localtime')),
  decided_by      INTEGER REFERENCES users(id),
  decided_at      TEXT,
  decision_reason TEXT,
  CHECK ((kind = 'void') = (reverses_id IS NOT NULL)),
  CHECK (kind = 'valuation' OR status = 'posted'),
  CHECK ((status = 'prepared') = (decided_by IS NULL AND decided_at IS NULL AND decision_reason IS NULL)),
  CHECK (status = 'prepared' OR (decided_by IS NOT NULL AND decided_at IS NOT NULL)),
  CHECK (status = 'prepared' OR status = 'posted' OR length(trim(coalesce(decision_reason, ''))) >= 3),
  CHECK (status = 'posted' OR entry_id IS NULL)
);
CREATE INDEX inventory_writedowns_prepared ON inventory_writedowns(valuation_date) WHERE status = 'prepared';

CREATE TABLE inventory_writedown_lines (
  id               INTEGER PRIMARY KEY,
  writedown_id     INTEGER NOT NULL REFERENCES inventory_writedowns(id),
  line_no          INTEGER NOT NULL CHECK (line_no > 0),
  layer_id         INTEGER NOT NULL REFERENCES cost_layers(id),
  qty_at_time      INTEGER NOT NULL CHECK (qty_at_time > 0),
  cost_at_time     INTEGER NOT NULL CHECK (cost_at_time > 0),
  writedown_before INTEGER NOT NULL,
  expected_price   INTEGER NOT NULL CHECK (expected_price >= 0),
  selling_cost     INTEGER NOT NULL CHECK (selling_cost >= 0),
  nrv_unit         INTEGER NOT NULL CHECK (nrv_unit >= 0),
  target           INTEGER NOT NULL,
  delta            INTEGER NOT NULL,
  movement_mark    INTEGER NOT NULL CHECK (movement_mark >= 0),
  UNIQUE (writedown_id, line_no),
  UNIQUE (writedown_id, layer_id),
  CHECK (writedown_before >= 0 AND writedown_before <= cost_at_time),
  CHECK (target >= 0 AND target <= cost_at_time),
  CHECK (delta = target - writedown_before)
);
CREATE INDEX inventory_writedown_lines_layer ON inventory_writedown_lines(layer_id);

CREATE TRIGGER inventory_writedowns_no_delete BEFORE DELETE ON inventory_writedowns
BEGIN SELECT RAISE(ABORT, 'مستند تقييم: الحذف ممنوع'); END;
CREATE TRIGGER inventory_writedown_lines_no_delete BEFORE DELETE ON inventory_writedown_lines
BEGIN SELECT RAISE(ABORT, 'سطر تقييم: الحذف ممنوع'); END;
CREATE TRIGGER inventory_writedown_lines_no_update BEFORE UPDATE ON inventory_writedown_lines
BEGIN SELECT RAISE(ABORT, 'سطر تقييم: التعديل ممنوع'); END;

CREATE TRIGGER inventory_writedowns_final BEFORE UPDATE ON inventory_writedowns
WHEN OLD.status <> 'prepared'
BEGIN SELECT RAISE(ABORT, 'مستند تقييم في حالته النهائية: التعديل ممنوع'); END;
CREATE TRIGGER inventory_writedowns_identity BEFORE UPDATE OF number, request_key, payload_hash, kind, valuation_date,
  reason, basis, reverses_id, prepared_by, prepared_at ON inventory_writedowns
BEGIN SELECT RAISE(ABORT, 'مستند تقييم: بيانات الهوية ثابتة'); END;
CREATE TRIGGER inventory_writedowns_new_valuation BEFORE INSERT ON inventory_writedowns
WHEN NEW.kind = 'valuation' AND NEW.status <> 'prepared'
BEGIN SELECT RAISE(ABORT, 'مستند التقييم يبدأ معدًّا'); END;

-- A posted document with no journal entry (a confirmation) must still respect the period lock.
CREATE TRIGGER inventory_writedowns_period_posted BEFORE UPDATE OF status ON inventory_writedowns
WHEN NEW.status = 'posted' AND NEW.valuation_date <= coalesce((
  SELECT max(l.through_date) FROM period_locks l
   WHERE l.kind = 'lock' AND NOT EXISTS (SELECT 1 FROM period_locks x WHERE x.cancels_id = l.id)), '')
BEGIN SELECT RAISE(ABORT, 'الفترة المالية مقفلة: لا يُرحَّل تقييم بتاريخ داخلها'); END;
CREATE TRIGGER inventory_writedowns_period_void BEFORE INSERT ON inventory_writedowns
WHEN NEW.status = 'posted' AND NEW.valuation_date <= coalesce((
  SELECT max(l.through_date) FROM period_locks l
   WHERE l.kind = 'lock' AND NOT EXISTS (SELECT 1 FROM period_locks x WHERE x.cancels_id = l.id)), '')
BEGIN SELECT RAISE(ABORT, 'الفترة المالية مقفلة: لا يُرحَّل تقييم بتاريخ داخلها'); END;
