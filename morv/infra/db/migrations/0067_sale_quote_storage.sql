-- Append-only visibility events; commercial states, quote numbers and revisions remain immutable.
CREATE TABLE sale_quote_storage_events (
    id INTEGER PRIMARY KEY,
    quote_id INTEGER NOT NULL REFERENCES sale_quotes(id),
    revision_id INTEGER NOT NULL REFERENCES sale_quote_revisions(id),
    previous_event_id INTEGER NOT NULL CHECK(previous_event_id>=0),
    previous_location TEXT NOT NULL CHECK(previous_location IN ('active','archive','trash')),
    location TEXT NOT NULL CHECK(location IN ('active','archive','trash')),
    expected_state TEXT NOT NULL CHECK(expected_state IN ('draft','sent','accepted','rejected','expired','cancelled')),
    request_key TEXT NOT NULL UNIQUE CHECK(length(request_key)>=8),
    payload_hash TEXT NOT NULL,
    reason TEXT NOT NULL CHECK(length(trim(reason))>0),
    user_id INTEGER NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    CHECK((previous_location='active' AND location IN ('archive','trash'))
          OR (previous_location IN ('archive','trash') AND location='active'))
);
CREATE INDEX sale_quote_storage_latest ON sale_quote_storage_events(quote_id,id);
CREATE TRIGGER sale_quote_storage_no_update BEFORE UPDATE ON sale_quote_storage_events
BEGIN SELECT RAISE(ABORT,'سجل نقل العرض محفوظ: لا تعديل'); END;
CREATE TRIGGER sale_quote_storage_no_delete BEFORE DELETE ON sale_quote_storage_events
BEGIN SELECT RAISE(ABORT,'سجل نقل العرض محفوظ: لا حذف'); END;

CREATE TRIGGER sale_quote_storage_validate BEFORE INSERT ON sale_quote_storage_events
BEGIN
    SELECT CASE WHEN NEW.revision_id IS NOT
        (SELECT id FROM sale_quote_revisions WHERE quote_id=NEW.quote_id ORDER BY revision_no DESC LIMIT 1)
        THEN RAISE(ABORT,'تغير إصدار العرض') END;
    SELECT CASE WHEN NEW.previous_event_id != coalesce(
        (SELECT id FROM sale_quote_storage_events WHERE quote_id=NEW.quote_id ORDER BY id DESC LIMIT 1),0)
        OR NEW.previous_location != coalesce(
        (SELECT location FROM sale_quote_storage_events WHERE quote_id=NEW.quote_id ORDER BY id DESC LIMIT 1),'active')
        THEN RAISE(ABORT,'تغير موضع العرض') END;
    SELECT CASE WHEN NEW.expected_state IS NOT (
        SELECT CASE WHEN r.expires<date('now','localtime') AND s.state IN ('draft','sent','accepted')
                    THEN 'expired' ELSE s.state END
        FROM sale_quote_revisions r JOIN (
            SELECT coalesce((SELECT state FROM sale_quote_events
                             WHERE revision_id=NEW.revision_id ORDER BY id DESC LIMIT 1),'draft') AS state
        ) s ON 1=1 WHERE r.id=NEW.revision_id)
        THEN RAISE(ABORT,'تغيرت حالة العرض') END;
    SELECT CASE WHEN NEW.location='archive' AND NEW.expected_state NOT IN ('rejected','expired','cancelled')
        THEN RAISE(ABORT,'لا يؤرشف عرض نشط') END;
    SELECT CASE WHEN NEW.location='trash' AND (NEW.expected_state!='draft' OR
        EXISTS (SELECT 1 FROM sale_quote_events e JOIN sale_quote_revisions r ON r.id=e.revision_id
                WHERE r.quote_id=NEW.quote_id)
        OR EXISTS (SELECT 1 FROM audit_log a WHERE
                   (a.action='whatsapp.contact.sale_quote' AND
                    CASE WHEN json_valid(a.detail) THEN json_extract(a.detail,'$.document_id') END=NEW.quote_id)
                   OR (a.action='email.send.begin' AND a.entity='email.delivery' AND
                       CASE WHEN json_valid(a.detail) THEN json_extract(a.detail,'$.kind') END='sale_quote' AND
                       CASE WHEN json_valid(a.detail) THEN json_extract(a.detail,'$.reference') END
                           GLOB printf('SQ-%06d-R*',NEW.quote_id))))
        THEN RAISE(ABORT,'لا يحذف عرض له تاريخ تداول؛ ألغ العرض أولًا') END;
END;

CREATE TRIGGER sale_quote_hidden_no_revision BEFORE INSERT ON sale_quote_revisions
WHEN coalesce((SELECT location FROM sale_quote_storage_events WHERE quote_id=NEW.quote_id
               ORDER BY id DESC LIMIT 1),'active')!='active'
BEGIN SELECT RAISE(ABORT,'استعد العرض قبل تعديله'); END;

CREATE TRIGGER sale_quote_hidden_no_state BEFORE INSERT ON sale_quote_events
WHEN coalesce((SELECT location FROM sale_quote_storage_events
               WHERE quote_id=(SELECT quote_id FROM sale_quote_revisions WHERE id=NEW.revision_id)
               ORDER BY id DESC LIMIT 1),'active')!='active'
BEGIN SELECT RAISE(ABORT,'استعد العرض قبل تغيير حالته'); END;

INSERT OR IGNORE INTO user_permissions(user_id,perm,allowed)
SELECT u.id,p.perm,1 FROM users u CROSS JOIN (
    SELECT 'sales.quote.delete' AS perm UNION ALL SELECT 'sales.quote.archive'
    UNION ALL SELECT 'sales.quote.restore'
) p WHERE u.role='manager';
