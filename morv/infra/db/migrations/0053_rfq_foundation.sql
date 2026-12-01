-- Commercial request and quote snapshots only: no journal, stock, award or receipt tables.
CREATE TABLE rfq_requests (
 id INTEGER PRIMARY KEY,
 number TEXT NOT NULL UNIQUE,
 request_key TEXT NOT NULL UNIQUE CHECK(length(request_key)>=8),
 payload_hash TEXT NOT NULL,
 current_revision_id INTEGER,
 user_id INTEGER NOT NULL REFERENCES users(id),
 created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
 FOREIGN KEY(current_revision_id,id) REFERENCES rfq_revisions(id,request_id) DEFERRABLE INITIALLY DEFERRED
);
CREATE TABLE rfq_revisions (
 id INTEGER PRIMARY KEY,
 request_id INTEGER NOT NULL REFERENCES rfq_requests(id),
 revision_no INTEGER NOT NULL CHECK(revision_no>0),
 request_key TEXT NOT NULL UNIQUE CHECK(length(request_key)>=8),
 payload_hash TEXT NOT NULL,
 request_date TEXT NOT NULL,
 expires_on TEXT NOT NULL,
 notes TEXT NOT NULL,
 reason TEXT NOT NULL,
 state TEXT NOT NULL CHECK(state IN ('open','cancelled')),
 sealed INTEGER NOT NULL DEFAULT 0 CHECK(sealed IN (0,1)),
 user_id INTEGER NOT NULL REFERENCES users(id),
 created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
 UNIQUE(request_id,revision_no), UNIQUE(id,request_id)
);
CREATE TABLE rfq_lines (
 id INTEGER PRIMARY KEY,
 revision_id INTEGER NOT NULL REFERENCES rfq_revisions(id),
 line_no INTEGER NOT NULL CHECK(line_no>0),
 line_key TEXT NOT NULL CHECK(length(trim(line_key))>0),
 item_id INTEGER NOT NULL REFERENCES items(id),
 qty INTEGER NOT NULL CHECK(qty>0),
 minimum_year INTEGER CHECK(minimum_year BETWEEN 2000 AND 2099),
 notes TEXT NOT NULL,
 item_snapshot TEXT NOT NULL CHECK(json_valid(item_snapshot)),
 UNIQUE(revision_id,line_no), UNIQUE(revision_id,line_key), UNIQUE(id,revision_id)
);
CREATE INDEX rfq_lines_item ON rfq_lines(item_id,revision_id);
CREATE TABLE rfq_invites (
 revision_id INTEGER NOT NULL REFERENCES rfq_revisions(id),
 supplier_id INTEGER NOT NULL REFERENCES suppliers(id),
 PRIMARY KEY(revision_id,supplier_id)
);
CREATE INDEX rfq_invites_supplier ON rfq_invites(supplier_id,revision_id);
CREATE TABLE supplier_quote_revisions (
 id INTEGER PRIMARY KEY,
 rfq_revision_id INTEGER NOT NULL REFERENCES rfq_revisions(id),
 supplier_id INTEGER NOT NULL REFERENCES suppliers(id),
 revision_no INTEGER NOT NULL CHECK(revision_no>0),
 previous_id INTEGER REFERENCES supplier_quote_revisions(id),
 request_key TEXT NOT NULL UNIQUE CHECK(length(request_key)>=8),
 payload_hash TEXT NOT NULL,
 supplier_reference TEXT NOT NULL,
 issued_on TEXT NOT NULL,
 expires_on TEXT NOT NULL,
 terms_json TEXT NOT NULL CHECK(json_valid(terms_json)),
 reason TEXT NOT NULL,
 state TEXT NOT NULL CHECK(state IN ('offered','withdrawn')),
 sealed INTEGER NOT NULL DEFAULT 0 CHECK(sealed IN (0,1)),
 user_id INTEGER NOT NULL REFERENCES users(id),
 created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
 FOREIGN KEY(rfq_revision_id,supplier_id) REFERENCES rfq_invites(revision_id,supplier_id),
 UNIQUE(rfq_revision_id,supplier_id,revision_no), UNIQUE(id,rfq_revision_id)
);
CREATE INDEX supplier_quotes_history ON supplier_quote_revisions(supplier_id,issued_on,id);
CREATE TABLE supplier_quote_lines (
 id INTEGER PRIMARY KEY,
 quote_revision_id INTEGER NOT NULL,
 rfq_revision_id INTEGER NOT NULL,
 request_line_id INTEGER NOT NULL,
 line_no INTEGER NOT NULL CHECK(line_no>0),
 lot_key TEXT NOT NULL CHECK(length(trim(lot_key))>0),
 offered_item_id INTEGER NOT NULL REFERENCES items(id),
 available_qty INTEGER NOT NULL CHECK(available_qty>=0),
 unit_price INTEGER CHECK(unit_price>0),
 data_json TEXT NOT NULL CHECK(json_valid(data_json)),
 item_snapshot TEXT NOT NULL CHECK(json_valid(item_snapshot)),
 FOREIGN KEY(quote_revision_id,rfq_revision_id) REFERENCES supplier_quote_revisions(id,rfq_revision_id),
 FOREIGN KEY(request_line_id,rfq_revision_id) REFERENCES rfq_lines(id,revision_id),
 UNIQUE(quote_revision_id,line_no), UNIQUE(quote_revision_id,request_line_id,lot_key)
);
CREATE INDEX supplier_quote_lines_item ON supplier_quote_lines(offered_item_id,quote_revision_id);
CREATE TRIGGER rfq_requests_no_delete BEFORE DELETE ON rfq_requests
BEGIN SELECT RAISE(ABORT,'طلب عرض الأسعار لا يحذف'); END;
CREATE TRIGGER rfq_requests_pointer_only BEFORE UPDATE ON rfq_requests
WHEN NEW.id<>OLD.id OR NEW.number<>OLD.number OR NEW.request_key<>OLD.request_key
 OR NEW.payload_hash<>OLD.payload_hash OR NEW.user_id<>OLD.user_id OR NEW.created_at<>OLD.created_at
 OR NEW.current_revision_id IS NULL
 OR NOT EXISTS(SELECT 1 FROM rfq_revisions r WHERE r.id=NEW.current_revision_id AND r.request_id=OLD.id AND r.sealed=1
               AND r.revision_no=coalesce((SELECT revision_no FROM rfq_revisions WHERE id=OLD.current_revision_id),0)+1)
BEGIN SELECT RAISE(ABORT,'هوية الطلب ثابتة؛ يلزم إصدار جديد مختوم'); END;

CREATE TRIGGER rfq_revisions_seal_only BEFORE UPDATE ON rfq_revisions
WHEN OLD.sealed<>0 OR NEW.sealed<>1 OR NEW.id IS NOT OLD.id OR NEW.request_id IS NOT OLD.request_id OR NEW.revision_no IS NOT OLD.revision_no OR NEW.request_key IS NOT OLD.request_key OR NEW.payload_hash IS NOT OLD.payload_hash OR NEW.request_date IS NOT OLD.request_date OR NEW.expires_on IS NOT OLD.expires_on OR NEW.notes IS NOT OLD.notes OR NEW.reason IS NOT OLD.reason OR NEW.state IS NOT OLD.state OR NEW.user_id IS NOT OLD.user_id OR NEW.created_at IS NOT OLD.created_at
BEGIN SELECT RAISE(ABORT,'إصدار محفوظ: التعديل ممنوع'); END;
CREATE TRIGGER rfq_revisions_no_delete BEFORE DELETE ON rfq_revisions
BEGIN SELECT RAISE(ABORT,'إصدار محفوظ: الحذف ممنوع'); END;

CREATE TRIGGER supplier_quote_revisions_seal_only BEFORE UPDATE ON supplier_quote_revisions
WHEN OLD.sealed<>0 OR NEW.sealed<>1 OR NEW.id IS NOT OLD.id OR NEW.rfq_revision_id IS NOT OLD.rfq_revision_id OR NEW.supplier_id IS NOT OLD.supplier_id OR NEW.revision_no IS NOT OLD.revision_no OR NEW.previous_id IS NOT OLD.previous_id OR NEW.request_key IS NOT OLD.request_key OR NEW.payload_hash IS NOT OLD.payload_hash OR NEW.supplier_reference IS NOT OLD.supplier_reference OR NEW.issued_on IS NOT OLD.issued_on OR NEW.expires_on IS NOT OLD.expires_on OR NEW.terms_json IS NOT OLD.terms_json OR NEW.reason IS NOT OLD.reason OR NEW.state IS NOT OLD.state OR NEW.user_id IS NOT OLD.user_id OR NEW.created_at IS NOT OLD.created_at
BEGIN SELECT RAISE(ABORT,'إصدار محفوظ: التعديل ممنوع'); END;
CREATE TRIGGER supplier_quote_revisions_no_delete BEFORE DELETE ON supplier_quote_revisions
BEGIN SELECT RAISE(ABORT,'إصدار محفوظ: الحذف ممنوع'); END;

CREATE TRIGGER rfq_lines_append_open BEFORE INSERT ON rfq_lines
WHEN (SELECT sealed FROM rfq_revisions WHERE id=NEW.revision_id) IS NOT 0
BEGIN SELECT RAISE(ABORT,'لا تضاف أسطر إلى إصدار مختوم'); END;
CREATE TRIGGER rfq_lines_no_update BEFORE UPDATE ON rfq_lines
BEGIN SELECT RAISE(ABORT,'أسطر الإصدار لا تعدل ولا تحذف'); END;
CREATE TRIGGER rfq_lines_no_delete BEFORE DELETE ON rfq_lines
BEGIN SELECT RAISE(ABORT,'أسطر الإصدار لا تعدل ولا تحذف'); END;

CREATE TRIGGER rfq_invites_append_open BEFORE INSERT ON rfq_invites
WHEN (SELECT sealed FROM rfq_revisions WHERE id=NEW.revision_id) IS NOT 0
BEGIN SELECT RAISE(ABORT,'لا تضاف أسطر إلى إصدار مختوم'); END;
CREATE TRIGGER rfq_invites_no_update BEFORE UPDATE ON rfq_invites
BEGIN SELECT RAISE(ABORT,'أسطر الإصدار لا تعدل ولا تحذف'); END;
CREATE TRIGGER rfq_invites_no_delete BEFORE DELETE ON rfq_invites
BEGIN SELECT RAISE(ABORT,'أسطر الإصدار لا تعدل ولا تحذف'); END;

CREATE TRIGGER supplier_quote_lines_append_open BEFORE INSERT ON supplier_quote_lines
WHEN (SELECT sealed FROM supplier_quote_revisions WHERE id=NEW.quote_revision_id) IS NOT 0
BEGIN SELECT RAISE(ABORT,'لا تضاف أسطر إلى إصدار مختوم'); END;
CREATE TRIGGER supplier_quote_lines_no_update BEFORE UPDATE ON supplier_quote_lines
BEGIN SELECT RAISE(ABORT,'أسطر الإصدار لا تعدل ولا تحذف'); END;
CREATE TRIGGER supplier_quote_lines_no_delete BEFORE DELETE ON supplier_quote_lines
BEGIN SELECT RAISE(ABORT,'أسطر الإصدار لا تعدل ولا تحذف'); END;
CREATE TRIGGER supplier_quote_chain BEFORE INSERT ON supplier_quote_revisions
WHEN NEW.revision_no<>coalesce((SELECT max(revision_no) FROM supplier_quote_revisions
       WHERE rfq_revision_id=NEW.rfq_revision_id AND supplier_id=NEW.supplier_id AND sealed=1),0)+1
 OR NEW.previous_id IS NOT (SELECT id FROM supplier_quote_revisions WHERE rfq_revision_id=NEW.rfq_revision_id
       AND supplier_id=NEW.supplier_id AND sealed=1 ORDER BY revision_no DESC LIMIT 1)
BEGIN SELECT RAISE(ABORT,'سلسلة إصدارات العرض غير صحيحة'); END;
CREATE TRIGGER supplier_quote_seal_has_lines BEFORE UPDATE OF sealed ON supplier_quote_revisions
WHEN NEW.sealed=1 AND NEW.state='offered' AND NOT EXISTS(SELECT 1 FROM supplier_quote_lines WHERE quote_revision_id=NEW.id)
BEGIN SELECT RAISE(ABORT,'العرض بلا أسطر'); END;
CREATE TRIGGER rfq_seal_has_lines BEFORE UPDATE OF sealed ON rfq_revisions
WHEN NEW.sealed=1 AND (NOT EXISTS(SELECT 1 FROM rfq_lines WHERE revision_id=NEW.id)
 OR NOT EXISTS(SELECT 1 FROM rfq_invites WHERE revision_id=NEW.id))
BEGIN SELECT RAISE(ABORT,'الطلب يحتاج أصنافًا وموردين'); END;
