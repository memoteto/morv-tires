-- Add purchase request consent without granting it; preserve existing grants and high-water mark.
DROP TRIGGER whatsapp_customer_consent_invalidate;
DROP TRIGGER whatsapp_supplier_consent_invalidate;
ALTER TABLE whatsapp_consents RENAME TO whatsapp_consents_old;
CREATE TABLE whatsapp_consents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id INTEGER REFERENCES customers(id) ON DELETE CASCADE,
    supplier_id INTEGER REFERENCES suppliers(id) ON DELETE CASCADE,
    phone TEXT NOT NULL CHECK(length(phone) BETWEEN 8 AND 16 AND substr(phone,1,1)='+'
        AND substr(phone,2,1) BETWEEN '1' AND '9' AND substr(phone,2) NOT GLOB '*[^0-9]*'),
    purpose TEXT NOT NULL,
    granted_by INTEGER NOT NULL REFERENCES users(id),
    granted_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    revoked_by INTEGER REFERENCES users(id),
    revoked_at TEXT,
    reason TEXT,
    CHECK((customer_id IS NOT NULL AND supplier_id IS NULL
           AND purpose IN ('sale','customer_statement','installment_reminder','customer_receipt','installment_receipt','sale_return','sale_quote'))
       OR (supplier_id IS NOT NULL AND customer_id IS NULL AND purpose IN ('supplier_statement','supplier_rfq','purchase_return','purchase_request'))),
    CHECK((revoked_at IS NULL AND revoked_by IS NULL AND reason IS NULL)
       OR (revoked_at IS NOT NULL AND reason IS NOT NULL
           AND ((reason='withdrawn' AND revoked_by IS NOT NULL)
             OR (reason IN ('party_changed','reminder_disabled','backup_restored') AND revoked_by IS NULL))))
);
INSERT INTO whatsapp_consents (id,customer_id,supplier_id,phone,purpose,granted_by,granted_at,revoked_by,revoked_at,reason)
SELECT id,customer_id,supplier_id,phone,purpose,granted_by,granted_at,revoked_by,revoked_at,reason
FROM whatsapp_consents_old;

-- Keep the high-water mark even when a previously issued consent has been deleted.
INSERT INTO sqlite_sequence(name,seq)
SELECT 'whatsapp_consents',seq FROM sqlite_sequence WHERE name='whatsapp_consents_old'
AND NOT EXISTS (SELECT 1 FROM sqlite_sequence WHERE name='whatsapp_consents');
UPDATE sqlite_sequence SET seq=max(seq,coalesce((SELECT seq FROM sqlite_sequence WHERE name='whatsapp_consents_old'),0))
WHERE name='whatsapp_consents';
DROP TABLE whatsapp_consents_old;

CREATE UNIQUE INDEX whatsapp_customer_consent_active
    ON whatsapp_consents(customer_id,phone,purpose) WHERE customer_id IS NOT NULL AND revoked_at IS NULL;
CREATE UNIQUE INDEX whatsapp_supplier_consent_active
    ON whatsapp_consents(supplier_id,phone,purpose) WHERE supplier_id IS NOT NULL AND revoked_at IS NULL;
CREATE INDEX whatsapp_customer_consent_history ON whatsapp_consents(customer_id,phone,purpose,id);
CREATE INDEX whatsapp_supplier_consent_history ON whatsapp_consents(supplier_id,phone,purpose,id);

-- Conservatively invalidate all grants on a phone edit; returning to an old number cannot revive a grant.
CREATE TRIGGER whatsapp_customer_consent_invalidate
AFTER UPDATE OF mobile,mobile2,active,whatsapp_ok ON customers
WHEN OLD.mobile IS NOT NEW.mobile OR OLD.mobile2 IS NOT NEW.mobile2
    OR (OLD.active=1 AND NEW.active=0) OR (OLD.whatsapp_ok=1 AND NEW.whatsapp_ok=0)
BEGIN
    UPDATE whatsapp_consents
       SET revoked_at=strftime('%Y-%m-%dT%H:%M:%fZ','now'),
           reason=CASE WHEN OLD.mobile IS NOT NEW.mobile OR OLD.mobile2 IS NOT NEW.mobile2
                        OR (OLD.active=1 AND NEW.active=0) THEN 'party_changed' ELSE 'reminder_disabled' END
     WHERE customer_id=NEW.id AND revoked_at IS NULL
       AND (OLD.mobile IS NOT NEW.mobile OR OLD.mobile2 IS NOT NEW.mobile2 OR (OLD.active=1 AND NEW.active=0)
            OR (purpose='installment_reminder' AND OLD.whatsapp_ok=1 AND NEW.whatsapp_ok=0));
END;

CREATE TRIGGER whatsapp_supplier_consent_invalidate
AFTER UPDATE OF mobile,phone2,active ON suppliers
WHEN OLD.mobile IS NOT NEW.mobile OR OLD.phone2 IS NOT NEW.phone2 OR (OLD.active=1 AND NEW.active=0)
BEGIN
    UPDATE whatsapp_consents
       SET revoked_at=strftime('%Y-%m-%dT%H:%M:%fZ','now'), reason='party_changed'
     WHERE supplier_id=NEW.id AND revoked_at IS NULL;
END;


CREATE TABLE purchase_requests (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id)
);
CREATE TABLE purchase_request_revisions (
    id INTEGER PRIMARY KEY,
    request_id INTEGER NOT NULL REFERENCES purchase_requests(id),
    revision_no INTEGER NOT NULL CHECK(revision_no > 0),
    request_key TEXT NOT NULL UNIQUE CHECK(length(request_key) BETWEEN 8 AND 200),
    payload_hash TEXT NOT NULL CHECK(length(payload_hash)=64),
    request_date TEXT NOT NULL,
    supplier_id INTEGER REFERENCES suppliers(id),
    supplier_name TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    user_id INTEGER NOT NULL REFERENCES users(id),
    sealed INTEGER NOT NULL DEFAULT 0 CHECK(sealed IN (0,1)),
    UNIQUE(request_id,revision_no)
);
CREATE INDEX purchase_request_supplier ON purchase_request_revisions(supplier_id);
CREATE TABLE purchase_request_lines (
    revision_id INTEGER NOT NULL REFERENCES purchase_request_revisions(id),
    line_no INTEGER NOT NULL CHECK(line_no>0),
    item_id INTEGER NOT NULL REFERENCES items(id),
    item_code TEXT NOT NULL,
    item_name TEXT NOT NULL,
    qty INTEGER NOT NULL CHECK(typeof(qty)='integer' AND qty BETWEEN 1 AND 2147483647),
    PRIMARY KEY(revision_id,line_no),
    UNIQUE(revision_id,item_id)
);
CREATE INDEX purchase_request_item ON purchase_request_lines(item_id);
CREATE TRIGGER purchase_request_no_update BEFORE UPDATE ON purchase_requests
BEGIN SELECT RAISE(ABORT,'immutable purchase request'); END;
CREATE TRIGGER purchase_request_no_delete BEFORE DELETE ON purchase_requests
BEGIN SELECT RAISE(ABORT,'immutable purchase request'); END;
CREATE TRIGGER purchase_request_revision_no_edit
BEFORE UPDATE OF id,request_id,revision_no,request_key,payload_hash,request_date,supplier_id,supplier_name,notes,user_id
ON purchase_request_revisions
BEGIN SELECT RAISE(ABORT,'immutable purchase request revision'); END;
CREATE TRIGGER purchase_request_revision_seal BEFORE UPDATE OF sealed ON purchase_request_revisions
WHEN OLD.sealed<>0 OR NEW.sealed<>1 OR NOT EXISTS(
    SELECT 1 FROM purchase_request_lines WHERE revision_id=OLD.id)
BEGIN SELECT RAISE(ABORT,'invalid purchase request seal'); END;
CREATE TRIGGER purchase_request_revision_no_delete BEFORE DELETE ON purchase_request_revisions
BEGIN SELECT RAISE(ABORT,'immutable purchase request revision'); END;
CREATE TRIGGER purchase_request_revision_insert BEFORE INSERT ON purchase_request_revisions
WHEN NEW.sealed<>0
BEGIN SELECT RAISE(ABORT,'purchase request must start unsealed'); END;
CREATE TRIGGER purchase_request_line_insert BEFORE INSERT ON purchase_request_lines
WHEN (SELECT sealed FROM purchase_request_revisions WHERE id=NEW.revision_id)<>0
BEGIN SELECT RAISE(ABORT,'sealed purchase request'); END;
CREATE TRIGGER purchase_request_line_no_update BEFORE UPDATE ON purchase_request_lines
BEGIN SELECT RAISE(ABORT,'immutable purchase request line'); END;
CREATE TRIGGER purchase_request_line_no_delete BEFORE DELETE ON purchase_request_lines
BEGIN SELECT RAISE(ABORT,'immutable purchase request line'); END;
