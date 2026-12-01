-- RFQ approvals: immutable plan snapshots and additive cancellations; no journal, stock, payable or receipt links.
CREATE TABLE rfq_awards (
 id INTEGER PRIMARY KEY,
 request_id INTEGER NOT NULL REFERENCES rfq_requests(id),
 rfq_revision_id INTEGER NOT NULL,
 award_no INTEGER NOT NULL CHECK(award_no>0),
 previous_award_id INTEGER UNIQUE REFERENCES rfq_awards(id),
 request_key TEXT NOT NULL UNIQUE CHECK(length(request_key)>=8),
 payload_hash TEXT NOT NULL,
 method TEXT NOT NULL CHECK(method IN ('best_complete','suggestion','manual')),
 economic INTEGER NOT NULL CHECK(economic>=0),
 payable INTEGER NOT NULL CHECK(payable>=0),
 baskets_json TEXT NOT NULL CHECK(json_valid(baskets_json)),
 search_json TEXT NOT NULL CHECK(json_valid(search_json)),
 warnings_json TEXT NOT NULL CHECK(json_valid(warnings_json)),
 reason TEXT NOT NULL,
 sealed INTEGER NOT NULL DEFAULT 0 CHECK(sealed IN (0,1)),
 user_id INTEGER NOT NULL REFERENCES users(id),
 created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
 FOREIGN KEY(rfq_revision_id,request_id) REFERENCES rfq_revisions(id,request_id),
 UNIQUE(request_id,award_no)
);
CREATE TABLE rfq_award_lines (
 id INTEGER PRIMARY KEY,
 award_id INTEGER NOT NULL REFERENCES rfq_awards(id),
 quote_line_id INTEGER NOT NULL REFERENCES supplier_quote_lines(id),
 qty INTEGER NOT NULL CHECK(qty>0),
 cost INTEGER NOT NULL CHECK(cost>=0),
 payable INTEGER NOT NULL CHECK(payable>=0),
 invoice_share INTEGER NOT NULL,
 freight_share INTEGER NOT NULL,
 UNIQUE(award_id,quote_line_id)
);
CREATE TABLE rfq_award_cancellations (
 id INTEGER PRIMARY KEY,
 award_line_id INTEGER NOT NULL REFERENCES rfq_award_lines(id),
 qty INTEGER NOT NULL CHECK(qty>0),
 request_key TEXT NOT NULL UNIQUE CHECK(length(request_key)>=8),
 payload_hash TEXT NOT NULL,
 reason TEXT NOT NULL CHECK(length(trim(reason))>=3),
 user_id INTEGER NOT NULL REFERENCES users(id),
 created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);
CREATE INDEX rfq_award_lines_quote ON rfq_award_lines(quote_line_id);
CREATE INDEX rfq_award_cancellations_line ON rfq_award_cancellations(award_line_id);

CREATE VIEW rfq_award_balances AS
SELECT a.id AS award_id, a.request_id, a.rfq_revision_id, a.award_no,
 (SELECT coalesce(sum(l.qty),0) FROM rfq_award_lines l WHERE l.award_id=a.id) AS qty,
 (SELECT coalesce(sum(c.qty),0) FROM rfq_award_cancellations c JOIN rfq_award_lines l ON l.id=c.award_line_id
   WHERE l.award_id=a.id) AS cancelled
FROM rfq_awards a WHERE a.sealed=1;

CREATE TRIGGER rfq_awards_chain BEFORE INSERT ON rfq_awards
WHEN NEW.sealed<>0
 OR NEW.award_no<>coalesce((SELECT max(award_no) FROM rfq_awards WHERE request_id=NEW.request_id),0)+1
 OR NEW.previous_award_id IS NOT (SELECT id FROM rfq_awards WHERE request_id=NEW.request_id ORDER BY award_no DESC LIMIT 1)
 OR NEW.rfq_revision_id IS NOT (SELECT current_revision_id FROM rfq_requests WHERE id=NEW.request_id)
 OR (SELECT state FROM rfq_revisions WHERE id=NEW.rfq_revision_id) IS NOT 'open'
BEGIN SELECT RAISE(ABORT,'سلسلة الاعتماد أو إصدار الطلب غير صحيحة'); END;
CREATE TRIGGER rfq_awards_one_effective BEFORE INSERT ON rfq_awards
WHEN EXISTS(SELECT 1 FROM rfq_award_balances WHERE request_id=NEW.request_id AND qty>cancelled)
BEGIN SELECT RAISE(ABORT,'يوجد اعتماد ساري لهذا الطلب؛ ألغه أولًا'); END;
CREATE TRIGGER rfq_awards_seal_only BEFORE UPDATE ON rfq_awards
WHEN OLD.sealed<>0 OR NEW.sealed<>1 OR NEW.id IS NOT OLD.id OR NEW.request_id IS NOT OLD.request_id
 OR NEW.rfq_revision_id IS NOT OLD.rfq_revision_id OR NEW.award_no IS NOT OLD.award_no
 OR NEW.previous_award_id IS NOT OLD.previous_award_id OR NEW.request_key IS NOT OLD.request_key
 OR NEW.payload_hash IS NOT OLD.payload_hash OR NEW.method IS NOT OLD.method OR NEW.economic IS NOT OLD.economic
 OR NEW.payable IS NOT OLD.payable OR NEW.baskets_json IS NOT OLD.baskets_json OR NEW.search_json IS NOT OLD.search_json
 OR NEW.warnings_json IS NOT OLD.warnings_json OR NEW.reason IS NOT OLD.reason OR NEW.user_id IS NOT OLD.user_id
 OR NEW.created_at IS NOT OLD.created_at
BEGIN SELECT RAISE(ABORT,'الاعتماد محفوظ: التعديل ممنوع'); END;
CREATE TRIGGER rfq_awards_no_delete BEFORE DELETE ON rfq_awards
BEGIN SELECT RAISE(ABORT,'الاعتماد محفوظ: الحذف ممنوع'); END;
CREATE TRIGGER rfq_awards_seal_has_lines BEFORE UPDATE OF sealed ON rfq_awards
WHEN NEW.sealed=1 AND NOT EXISTS(SELECT 1 FROM rfq_award_lines WHERE award_id=NEW.id)
BEGIN SELECT RAISE(ABORT,'الاعتماد بلا أسطر'); END;

CREATE TRIGGER rfq_award_lines_valid BEFORE INSERT ON rfq_award_lines
WHEN (SELECT sealed FROM rfq_awards WHERE id=NEW.award_id) IS NOT 0
 OR NOT EXISTS(SELECT 1 FROM supplier_quote_lines l JOIN supplier_quote_revisions q ON q.id=l.quote_revision_id
   JOIN rfq_awards a ON a.rfq_revision_id=l.rfq_revision_id
   WHERE l.id=NEW.quote_line_id AND a.id=NEW.award_id AND q.state='offered' AND q.sealed=1
   AND NEW.qty<=l.available_qty)
 OR coalesce((SELECT sum(x.qty) FROM rfq_award_lines x JOIN supplier_quote_lines xl ON xl.id=x.quote_line_id
   WHERE x.award_id=NEW.award_id AND xl.request_line_id=
   (SELECT request_line_id FROM supplier_quote_lines WHERE id=NEW.quote_line_id)),0)+NEW.qty
   >(SELECT r.qty FROM rfq_lines r JOIN supplier_quote_lines l ON l.request_line_id=r.id WHERE l.id=NEW.quote_line_id)
BEGIN SELECT RAISE(ABORT,'سطر اعتماد غير صالح أو كمية زائدة'); END;
CREATE TRIGGER rfq_award_lines_no_update BEFORE UPDATE ON rfq_award_lines
BEGIN SELECT RAISE(ABORT,'أسطر الاعتماد لا تعدل ولا تحذف'); END;
CREATE TRIGGER rfq_award_lines_no_delete BEFORE DELETE ON rfq_award_lines
BEGIN SELECT RAISE(ABORT,'أسطر الاعتماد لا تعدل ولا تحذف'); END;

CREATE TRIGGER rfq_award_cancellations_valid BEFORE INSERT ON rfq_award_cancellations
WHEN (SELECT a.sealed FROM rfq_award_lines l JOIN rfq_awards a ON a.id=l.award_id WHERE l.id=NEW.award_line_id) IS NOT 1
 OR coalesce((SELECT sum(qty) FROM rfq_award_cancellations WHERE award_line_id=NEW.award_line_id),0)+NEW.qty
   >(SELECT qty FROM rfq_award_lines WHERE id=NEW.award_line_id)
BEGIN SELECT RAISE(ABORT,'كمية الإلغاء أكبر من المعتمد'); END;
CREATE TRIGGER rfq_award_cancellations_no_update BEFORE UPDATE ON rfq_award_cancellations
BEGIN SELECT RAISE(ABORT,'سجل الإلغاء لا يعدل ولا يحذف'); END;
CREATE TRIGGER rfq_award_cancellations_no_delete BEFORE DELETE ON rfq_award_cancellations
BEGIN SELECT RAISE(ABORT,'سجل الإلغاء لا يعدل ولا يحذف'); END;

CREATE TRIGGER rfq_revisions_blocked_by_award BEFORE INSERT ON rfq_revisions
WHEN NEW.revision_no>1 AND EXISTS(SELECT 1 FROM rfq_award_balances WHERE request_id=NEW.request_id AND qty>cancelled)
BEGIN SELECT RAISE(ABORT,'يوجد اعتماد ساري؛ ألغه قبل تعديل الطلب أو إلغائه'); END;
