-- Immutable commercial quotations; no posting, reservation or accounting tables.
CREATE TABLE sale_quotes (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);
CREATE TABLE sale_quote_revisions (
    id INTEGER PRIMARY KEY,
    quote_id INTEGER NOT NULL REFERENCES sale_quotes(id),
    revision_no INTEGER NOT NULL CHECK(revision_no>0),
    request_key TEXT NOT NULL UNIQUE CHECK(length(request_key)>=8),
    payload_hash TEXT NOT NULL,
    issued TEXT NOT NULL,
    expires TEXT NOT NULL CHECK(expires>=issued),
    customer_id INTEGER REFERENCES customers(id),
    customer_snapshot TEXT NOT NULL CHECK(json_valid(customer_snapshot)),
    lines_snapshot TEXT NOT NULL CHECK(json_valid(lines_snapshot)),
    totals_snapshot TEXT NOT NULL CHECK(json_valid(totals_snapshot)),
    total INTEGER NOT NULL CHECK(total>0),
    notes TEXT NOT NULL,
    reason TEXT NOT NULL,
    user_id INTEGER NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    UNIQUE(quote_id,revision_no)
);
CREATE TRIGGER sale_quotes_no_update BEFORE UPDATE ON sale_quotes
BEGIN SELECT RAISE(ABORT,'عرض سعر محفوظ: لا تعديل'); END;
CREATE TRIGGER sale_quotes_no_delete BEFORE DELETE ON sale_quotes
BEGIN SELECT RAISE(ABORT,'عرض سعر محفوظ: لا حذف'); END;
CREATE TRIGGER sale_quote_revisions_no_update BEFORE UPDATE ON sale_quote_revisions
BEGIN SELECT RAISE(ABORT,'إصدار عرض سعر محفوظ: لا تعديل'); END;
CREATE TRIGGER sale_quote_revisions_no_delete BEFORE DELETE ON sale_quote_revisions
BEGIN SELECT RAISE(ABORT,'إصدار عرض سعر محفوظ: لا حذف'); END;
CREATE TRIGGER sale_quote_revisions_sequence BEFORE INSERT ON sale_quote_revisions
WHEN NEW.revision_no != (SELECT coalesce(max(revision_no),0)+1 FROM sale_quote_revisions WHERE quote_id=NEW.quote_id)
BEGIN SELECT RAISE(ABORT,'تسلسل إصدار عرض السعر غير صحيح'); END;

INSERT OR IGNORE INTO user_permissions(user_id,perm,allowed)
SELECT id,'sales.quote.view',1 FROM users
WHERE role='manager' OR (role='cashier' AND EXISTS(
    SELECT 1 FROM user_permissions p WHERE p.user_id=users.id AND p.perm='sales.post' AND p.allowed=1));
INSERT OR IGNORE INTO user_permissions(user_id,perm,allowed)
SELECT id,'sales.quote.manage',1 FROM users
WHERE role='manager' OR (role='cashier' AND EXISTS(
    SELECT 1 FROM user_permissions p WHERE p.user_id=users.id AND p.perm='sales.post' AND p.allowed=1));

-- Events pin the exact revision; an edited offer never inherits a previous acceptance.
CREATE TABLE sale_quote_events (
    id INTEGER PRIMARY KEY,
    revision_id INTEGER NOT NULL REFERENCES sale_quote_revisions(id),
    request_key TEXT NOT NULL UNIQUE CHECK(length(request_key)>=8),
    state TEXT NOT NULL CHECK(state IN ('sent','accepted','rejected','cancelled')),
    reason TEXT NOT NULL,
    user_id INTEGER NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);
CREATE INDEX sale_quote_events_revision ON sale_quote_events(revision_id,id);
CREATE TRIGGER sale_quote_events_no_update BEFORE UPDATE ON sale_quote_events
BEGIN SELECT RAISE(ABORT,'حالة عرض سعر محفوظة: لا تعديل'); END;
CREATE TRIGGER sale_quote_events_no_delete BEFORE DELETE ON sale_quote_events
BEGIN SELECT RAISE(ABORT,'حالة عرض سعر محفوظة: لا حذف'); END;
CREATE TRIGGER sale_quote_events_current BEFORE INSERT ON sale_quote_events
WHEN EXISTS (SELECT 1 FROM sale_quote_revisions old JOIN sale_quote_revisions newer
             ON newer.quote_id=old.quote_id AND newer.revision_no>old.revision_no
             WHERE old.id=NEW.revision_id)
BEGIN SELECT RAISE(ABORT,'لا تغير حالة إصدار قديم'); END;

INSERT OR IGNORE INTO user_permissions(user_id,perm,allowed)
SELECT id,'sales.quote.cancel',1 FROM users WHERE role='manager';
