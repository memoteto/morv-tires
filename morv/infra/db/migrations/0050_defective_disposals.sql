-- تصرفات المخزون المعيب: رأس لكل عملية وسطر لكل قطعة. القيد صفريًا يعني لا قيد؛ لا حذف ولا تعديل.
CREATE TABLE defective_disposals (
  id             INTEGER PRIMARY KEY,
  number         TEXT NOT NULL UNIQUE,
  kind           TEXT NOT NULL CHECK (kind IN ('classify', 'sell', 'supplier_return', 'repair', 'scrap_loss',
                                               'impair', 'recover')),
  disposal_date  TEXT NOT NULL,
  reference      TEXT NOT NULL CHECK (length(reference) >= 3),
  reason         TEXT NOT NULL CHECK (length(reason) >= 3),
  request_key    TEXT NOT NULL UNIQUE,
  payload_hash   TEXT NOT NULL,
  reverses_id    INTEGER UNIQUE REFERENCES defective_disposals(id),
  ledger_amount  INTEGER NOT NULL CHECK (ledger_amount >= 0),
  entry_id       INTEGER UNIQUE REFERENCES journal_entries(id),
  user_id        INTEGER NOT NULL REFERENCES users(id),
  created_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
  CHECK ((entry_id IS NULL) = (ledger_amount = 0))
);

CREATE TABLE defective_disposal_lines (
  id           INTEGER PRIMARY KEY,
  disposal_id  INTEGER NOT NULL REFERENCES defective_disposals(id),
  segment_id   INTEGER NOT NULL REFERENCES defective_stock(id),
  unit_from    INTEGER NOT NULL CHECK (unit_from >= 0),
  qty          INTEGER NOT NULL CHECK (qty > 0),
  carried      INTEGER NOT NULL DEFAULT 0 CHECK (carried >= 0),
  hist         INTEGER NOT NULL DEFAULT 0 CHECK (hist >= 0),
  amount       INTEGER NOT NULL DEFAULT 0 CHECK (amount >= 0),
  status_from  TEXT CHECK (status_from IN ('pending', 'cosmetic', 'safety')),
  status_to    TEXT CHECK (status_to IN ('pending', 'cosmetic', 'safety')),
  UNIQUE (disposal_id, segment_id)
);
CREATE INDEX defective_disposal_lines_segment ON defective_disposal_lines(segment_id, id);

CREATE TRIGGER defective_disposal_lines_range BEFORE INSERT ON defective_disposal_lines
WHEN NEW.unit_from + NEW.qty > (SELECT qty_in FROM defective_stock WHERE id = NEW.segment_id)
BEGIN SELECT RAISE(ABORT, 'وحدات التصرف خارج وحدات القطعة'); END;

CREATE TRIGGER defective_disposals_immutable BEFORE UPDATE ON defective_disposals
BEGIN SELECT RAISE(ABORT, 'مستند تصرف المعيب لا يُعدَّل'); END;
CREATE TRIGGER defective_disposals_no_delete BEFORE DELETE ON defective_disposals
BEGIN SELECT RAISE(ABORT, 'مستند تصرف المعيب لا يُحذف'); END;
CREATE TRIGGER defective_disposal_lines_immutable BEFORE UPDATE ON defective_disposal_lines
BEGIN SELECT RAISE(ABORT, 'سطر تصرف المعيب لا يُعدَّل'); END;
CREATE TRIGGER defective_disposal_lines_no_delete BEFORE DELETE ON defective_disposal_lines
BEGIN SELECT RAISE(ABORT, 'سطر تصرف المعيب لا يُحذف'); END;
