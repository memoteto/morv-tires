-- 0083: unposted document drafts and battery warranty records; neither touches invoices, entries or stock.
-- A draft is a private working copy (owner + version for conflict checks); it holds no stock and no number.
CREATE TABLE document_drafts (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  request_key TEXT NOT NULL CHECK (length(request_key) >= 8),
  kind       TEXT NOT NULL CHECK (kind IN ('sale', 'purchase')),
  owner_id   INTEGER NOT NULL REFERENCES users(id),
  title      TEXT NOT NULL DEFAULT '' CHECK (length(title) <= 200),
  payload    TEXT NOT NULL CHECK (json_valid(payload) AND length(payload) <= 2000000),
  version    INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S', 'now', 'localtime')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S', 'now', 'localtime'))
);
CREATE INDEX document_drafts_owner ON document_drafts(owner_id, kind, updated_at);
-- Ids are never reused (AUTOINCREMENT), so a stale window cannot reach a newer draft; a creation key makes retries idempotent.
CREATE UNIQUE INDEX document_drafts_request ON document_drafts(owner_id, request_key);
CREATE TRIGGER document_drafts_keep_identity BEFORE UPDATE ON document_drafts
WHEN NEW.id <> OLD.id OR NEW.kind <> OLD.kind OR NEW.owner_id <> OLD.owner_id OR NEW.request_key <> OLD.request_key
  OR NEW.created_at <> OLD.created_at OR NEW.version <> OLD.version + 1
BEGIN SELECT RAISE(ABORT, 'مسودة: لا تغيير للهوية أو النوع أو المالك أو تاريخ الإنشاء، والإصدار يزيد بواحد'); END;

-- One row per battery unit sold. The sale line stays as posted; the warranty only records what the shop entered.
CREATE TABLE battery_warranties (
  id               INTEGER PRIMARY KEY,
  sale_line_id     INTEGER NOT NULL REFERENCES sale_lines(id),
  serial           TEXT NOT NULL CHECK (length(serial) BETWEEN 3 AND 60 AND serial = upper(trim(serial))),
  start_date       TEXT NOT NULL CHECK (start_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
  end_date         TEXT NOT NULL CHECK (end_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
  terms            TEXT NOT NULL DEFAULT '' CHECK (length(terms) <= 1000),
  source           TEXT NOT NULL CHECK (source IN ('manual', 'item', 'supplier')),
  replaces_id      INTEGER REFERENCES battery_warranties(id),
  closed_return_id INTEGER REFERENCES sale_returns(id),
  user_id          INTEGER REFERENCES users(id),
  at               TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S', 'now', 'localtime')),
  CHECK (end_date >= start_date)
);
CREATE INDEX battery_warranties_serial ON battery_warranties(serial);
CREATE INDEX battery_warranties_line ON battery_warranties(sale_line_id);
-- The same unit cannot hold two warranties at once; a returned (closed) or expired one never blocks a new sale.
CREATE TRIGGER battery_warranties_one_active_serial BEFORE INSERT ON battery_warranties
WHEN EXISTS (SELECT 1 FROM battery_warranties w WHERE w.serial = NEW.serial AND w.closed_return_id IS NULL
             AND w.end_date >= NEW.start_date)
BEGIN SELECT RAISE(ABORT, 'الرقم التسلسلي مسجّل بضمان فعال'); END;
-- History is kept: only the closing return may be set, once.
CREATE TRIGGER battery_warranties_close_only BEFORE UPDATE ON battery_warranties
WHEN OLD.closed_return_id IS NOT NULL OR NEW.closed_return_id IS NULL
  OR NEW.id <> OLD.id OR NEW.sale_line_id <> OLD.sale_line_id OR NEW.serial <> OLD.serial
  OR NEW.start_date <> OLD.start_date OR NEW.end_date <> OLD.end_date OR NEW.terms <> OLD.terms
  OR NEW.source <> OLD.source OR NEW.replaces_id IS NOT OLD.replaces_id
  OR NEW.user_id IS NOT OLD.user_id OR NEW.at <> OLD.at
BEGIN SELECT RAISE(ABORT, 'ضمان مسجّل: لا تعديل سوى الإغلاق بمرتجع مرة واحدة'); END;
CREATE TRIGGER battery_warranties_no_delete BEFORE DELETE ON battery_warranties
BEGIN SELECT RAISE(ABORT, 'ضمان مسجّل: لا حذف'); END;
