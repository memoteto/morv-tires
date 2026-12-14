-- Extend supplier-direct and party-opening consent purposes without granting new consent.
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
           AND purpose IN ('sale','customer_statement','installment_reminder','customer_receipt','installment_receipt','sale_return','sale_quote','installment_contract','installment_original_schedule','installment_bundle','installment_schedule','customer_deposit','customer_operations','customer_installment_statement','customer_deposit_statement','customer_opening_balance'))
       OR (supplier_id IS NOT NULL AND customer_id IS NULL AND purpose IN ('supplier_statement','supplier_rfq','purchase_return','purchase_request','supplier_offer','supplier_award','supplier_payment','supplier_operations','purchase_invoice','supplier_direct','supplier_opening_balance'))),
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
