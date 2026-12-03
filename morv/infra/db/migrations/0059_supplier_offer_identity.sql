-- Stable supplier offer identities, shared availability and immutable comparison evidence.
CREATE TABLE supplier_quotes (
 id INTEGER PRIMARY KEY, supplier_id INTEGER NOT NULL REFERENCES suppliers(id),
 legacy_rfq_revision_id INTEGER REFERENCES rfq_revisions(id),
 independence_reference TEXT CHECK(independence_reference IS NULL OR length(trim(independence_reference))>=3),
 UNIQUE(legacy_rfq_revision_id,supplier_id), UNIQUE(id,supplier_id)
);
CREATE TABLE supplier_availability_groups (
 id INTEGER PRIMARY KEY, supplier_id INTEGER NOT NULL REFERENCES suppliers(id),
 item_id INTEGER NOT NULL REFERENCES items(id), scope_key TEXT NOT NULL DEFAULT 'shared',
 UNIQUE(supplier_id,item_id,scope_key), UNIQUE(id,supplier_id,item_id)
);
CREATE TABLE supplier_quote_lots (
 id INTEGER PRIMARY KEY, quote_id INTEGER NOT NULL REFERENCES supplier_quotes(id),
 group_id INTEGER NOT NULL REFERENCES supplier_availability_groups(id),
 item_id INTEGER NOT NULL REFERENCES items(id), source_key TEXT NOT NULL,
 UNIQUE(quote_id,source_key), UNIQUE(id,quote_id)
);
CREATE TABLE supplier_availability_changes (
 id INTEGER PRIMARY KEY, lot_id INTEGER NOT NULL REFERENCES supplier_quote_lots(id),
 group_id INTEGER NOT NULL REFERENCES supplier_availability_groups(id),
 mode TEXT NOT NULL CHECK(mode IN ('legacy','initial','balance','add')),
 quantity INTEGER NOT NULL CHECK(quantity>=0),
 lot_ceiling INTEGER NOT NULL CHECK(lot_ceiling>=0),
 group_ceiling INTEGER NOT NULL CHECK(group_ceiling>=0),
 verified INTEGER NOT NULL CHECK(verified IN (0,1)),
 request_key TEXT NOT NULL UNIQUE CHECK(length(request_key)>=8), payload_hash TEXT NOT NULL,
 reason TEXT NOT NULL, user_id INTEGER NOT NULL REFERENCES users(id),
 created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);
CREATE INDEX supplier_availability_changes_group ON supplier_availability_changes(group_id,id);
CREATE INDEX supplier_availability_changes_lot ON supplier_availability_changes(lot_id,id);
CREATE TABLE comparison_cycles (
 id INTEGER PRIMARY KEY, source_request_id INTEGER REFERENCES rfq_requests(id),
 legacy_incomplete INTEGER NOT NULL DEFAULT 0 CHECK(legacy_incomplete IN (0,1)),
 sealed INTEGER NOT NULL DEFAULT 0 CHECK(sealed IN (0,1))
);
CREATE TABLE comparison_needs (
 id INTEGER PRIMARY KEY, cycle_id INTEGER NOT NULL REFERENCES comparison_cycles(id),
 legacy_line_id INTEGER REFERENCES rfq_lines(id), item_id INTEGER NOT NULL REFERENCES items(id),
 qty INTEGER NOT NULL CHECK(typeof(qty)='integer' AND qty>0), minimum_year INTEGER CHECK(minimum_year BETWEEN 2000 AND 2099), item_snapshot TEXT NOT NULL CHECK(json_valid(item_snapshot)),
 UNIQUE(cycle_id,legacy_line_id), UNIQUE(id,cycle_id)
);
CREATE TABLE comparison_offers (
 cycle_id INTEGER NOT NULL REFERENCES comparison_cycles(id),
 quote_revision_id INTEGER NOT NULL REFERENCES supplier_quote_revisions(id),
 PRIMARY KEY(cycle_id,quote_revision_id)
);
CREATE TABLE comparison_matches (
 cycle_id INTEGER NOT NULL, need_id INTEGER NOT NULL, quote_line_id INTEGER NOT NULL REFERENCES supplier_quote_lines(id),
 lot_token INTEGER REFERENCES supplier_availability_changes(id), group_token INTEGER REFERENCES supplier_availability_changes(id),
 lot_used INTEGER, group_used INTEGER,
 PRIMARY KEY(cycle_id,quote_line_id), FOREIGN KEY(need_id,cycle_id) REFERENCES comparison_needs(id,cycle_id)
);
INSERT INTO supplier_quotes(id,supplier_id,legacy_rfq_revision_id)
 SELECT min(id),supplier_id,rfq_revision_id FROM supplier_quote_revisions GROUP BY rfq_revision_id,supplier_id;
INSERT INTO supplier_availability_groups(supplier_id,item_id)
 SELECT DISTINCT q.supplier_id,l.offered_item_id FROM supplier_quote_lines l
 JOIN supplier_quote_revisions q ON q.id=l.quote_revision_id ORDER BY q.supplier_id,l.offered_item_id;
INSERT INTO supplier_quote_lots(id,quote_id,group_id,item_id,source_key)
 SELECT min(l.id),s.id,g.id,l.offered_item_id,
 json_array(l.request_line_id,l.lot_key,l.offered_item_id,coalesce(json_extract(l.data_json,'$.dot'),''))
 FROM supplier_quote_lines l JOIN supplier_quote_revisions q ON q.id=l.quote_revision_id
 JOIN supplier_quotes s ON s.legacy_rfq_revision_id=q.rfq_revision_id AND s.supplier_id=q.supplier_id
 JOIN supplier_availability_groups g ON g.supplier_id=q.supplier_id AND g.item_id=l.offered_item_id
 GROUP BY s.id,l.request_line_id,l.lot_key,l.offered_item_id,coalesce(json_extract(l.data_json,'$.dot'),'');
INSERT INTO comparison_cycles(id,source_request_id,legacy_incomplete,sealed)
 SELECT id,request_id,1,1 FROM rfq_awards;
INSERT INTO comparison_needs(cycle_id,legacy_line_id,item_id,qty,minimum_year,item_snapshot)
 SELECT a.id,l.id,l.item_id,l.qty,l.minimum_year,l.item_snapshot FROM rfq_awards a
 JOIN rfq_lines l ON l.revision_id=a.rfq_revision_id ORDER BY a.id,l.id;
INSERT INTO comparison_offers(cycle_id,quote_revision_id)
 SELECT DISTINCT a.award_id,l.quote_revision_id FROM rfq_award_lines a JOIN supplier_quote_lines l ON l.id=a.quote_line_id;
INSERT INTO comparison_matches(cycle_id,need_id,quote_line_id)
 SELECT a.award_id,n.id,a.quote_line_id FROM rfq_award_lines a JOIN supplier_quote_lines l ON l.id=a.quote_line_id
 JOIN comparison_needs n ON n.cycle_id=a.award_id AND n.legacy_line_id=l.request_line_id;

DROP TRIGGER supplier_quote_revisions_seal_only;
DROP TRIGGER supplier_quote_revisions_no_delete;
DROP TRIGGER supplier_quote_lines_append_open;
DROP TRIGGER supplier_quote_lines_no_update;
DROP TRIGGER supplier_quote_lines_no_delete;
DROP TRIGGER supplier_quote_chain;
DROP TRIGGER supplier_quote_seal_has_lines;
DROP TRIGGER rfq_awards_chain;
DROP TRIGGER rfq_awards_seal_only;
DROP TRIGGER rfq_awards_no_delete;
DROP TRIGGER rfq_awards_seal_has_lines;
DROP TRIGGER rfq_award_lines_valid;
DROP TRIGGER rfq_award_lines_no_update;
DROP TRIGGER rfq_award_lines_no_delete;
DROP TRIGGER rfq_award_cancellations_valid;
DROP TRIGGER purchase_rfq_links_valid;
DROP TRIGGER rfq_award_cancellations_not_received;
DROP VIEW rfq_award_balances;
DROP TRIGGER rfq_awards_one_effective;
DROP TRIGGER rfq_revisions_blocked_by_award;
CREATE TABLE supplier_quote_revisions_r1 (
 id INTEGER PRIMARY KEY,
 rfq_revision_id INTEGER REFERENCES rfq_revisions(id),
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
 quote_id INTEGER NOT NULL REFERENCES supplier_quotes(id),
 FOREIGN KEY(rfq_revision_id,supplier_id) REFERENCES rfq_invites(revision_id,supplier_id),
 UNIQUE(id,rfq_revision_id)
);
INSERT INTO supplier_quote_revisions_r1(id,rfq_revision_id,supplier_id,revision_no,previous_id,request_key,payload_hash,supplier_reference,issued_on,expires_on,terms_json,reason,state,sealed,user_id,created_at,quote_id) SELECT t.id,t.rfq_revision_id,t.supplier_id,t.revision_no,t.previous_id,t.request_key,t.payload_hash,t.supplier_reference,t.issued_on,t.expires_on,t.terms_json,t.reason,t.state,t.sealed,t.user_id,t.created_at,(SELECT s.id FROM supplier_quotes s WHERE s.legacy_rfq_revision_id=t.rfq_revision_id AND s.supplier_id=t.supplier_id) FROM supplier_quote_revisions t;
DROP TABLE supplier_quote_revisions;
ALTER TABLE supplier_quote_revisions_r1 RENAME TO supplier_quote_revisions;
CREATE TABLE supplier_quote_lines_r1 (
 id INTEGER PRIMARY KEY,
 quote_revision_id INTEGER NOT NULL REFERENCES supplier_quote_revisions(id),
 rfq_revision_id INTEGER,
 request_line_id INTEGER,
 line_no INTEGER NOT NULL CHECK(line_no>0),
 lot_key TEXT NOT NULL CHECK(length(trim(lot_key))>0),
 offered_item_id INTEGER NOT NULL REFERENCES items(id),
 available_qty INTEGER NOT NULL CHECK(available_qty>=0),
 unit_price INTEGER CHECK(unit_price>0),
 data_json TEXT NOT NULL CHECK(json_valid(data_json)),
 item_snapshot TEXT NOT NULL CHECK(json_valid(item_snapshot)),
 lot_id INTEGER NOT NULL REFERENCES supplier_quote_lots(id),
 FOREIGN KEY(quote_revision_id,rfq_revision_id) REFERENCES supplier_quote_revisions(id,rfq_revision_id),
 FOREIGN KEY(request_line_id,rfq_revision_id) REFERENCES rfq_lines(id,revision_id),
 UNIQUE(quote_revision_id,line_no), UNIQUE(quote_revision_id,request_line_id,lot_key)
);
INSERT INTO supplier_quote_lines_r1(id,quote_revision_id,rfq_revision_id,request_line_id,line_no,lot_key,offered_item_id,available_qty,unit_price,data_json,item_snapshot,lot_id) SELECT t.id,t.quote_revision_id,t.rfq_revision_id,t.request_line_id,t.line_no,t.lot_key,t.offered_item_id,t.available_qty,t.unit_price,t.data_json,t.item_snapshot,(SELECT s.id FROM supplier_quote_lots s JOIN supplier_quotes q ON q.id=s.quote_id WHERE q.legacy_rfq_revision_id=t.rfq_revision_id AND q.supplier_id=(SELECT supplier_id FROM supplier_quote_revisions WHERE id=t.quote_revision_id) AND s.source_key=json_array(t.request_line_id,t.lot_key,t.offered_item_id,coalesce(json_extract(t.data_json,'$.dot'),''))) FROM supplier_quote_lines t;
DROP TABLE supplier_quote_lines;
ALTER TABLE supplier_quote_lines_r1 RENAME TO supplier_quote_lines;
CREATE TABLE rfq_awards_r1 (
 id INTEGER PRIMARY KEY,
 request_id INTEGER REFERENCES rfq_requests(id),
 rfq_revision_id INTEGER,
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
 cycle_id INTEGER NOT NULL REFERENCES comparison_cycles(id),
 FOREIGN KEY(rfq_revision_id,request_id) REFERENCES rfq_revisions(id,request_id),
 UNIQUE(request_id,award_no)
);
INSERT INTO rfq_awards_r1(id,request_id,rfq_revision_id,award_no,previous_award_id,request_key,payload_hash,method,economic,payable,baskets_json,search_json,warnings_json,reason,sealed,user_id,created_at,cycle_id) SELECT t.id,t.request_id,t.rfq_revision_id,t.award_no,t.previous_award_id,t.request_key,t.payload_hash,t.method,t.economic,t.payable,t.baskets_json,t.search_json,t.warnings_json,t.reason,t.sealed,t.user_id,t.created_at,t.id FROM rfq_awards t;
DROP TABLE rfq_awards;
ALTER TABLE rfq_awards_r1 RENAME TO rfq_awards;
CREATE TABLE rfq_award_lines_r1 (
 id INTEGER PRIMARY KEY,
 award_id INTEGER NOT NULL REFERENCES rfq_awards(id),
 quote_line_id INTEGER NOT NULL REFERENCES supplier_quote_lines(id),
 qty INTEGER NOT NULL CHECK(qty>0),
 cost INTEGER NOT NULL CHECK(cost>=0),
 payable INTEGER NOT NULL CHECK(payable>=0),
 invoice_share INTEGER NOT NULL,
 freight_share INTEGER NOT NULL,
 need_id INTEGER NOT NULL REFERENCES comparison_needs(id),
 UNIQUE(award_id,quote_line_id)
);
INSERT INTO rfq_award_lines_r1(id,award_id,quote_line_id,qty,cost,payable,invoice_share,freight_share,need_id) SELECT t.id,t.award_id,t.quote_line_id,t.qty,t.cost,t.payable,t.invoice_share,t.freight_share,(SELECT n.id FROM comparison_needs n JOIN supplier_quote_lines l ON l.request_line_id=n.legacy_line_id WHERE n.cycle_id=t.award_id AND l.id=t.quote_line_id) FROM rfq_award_lines t;
DROP TABLE rfq_award_lines;
ALTER TABLE rfq_award_lines_r1 RENAME TO rfq_award_lines;
CREATE TRIGGER supplier_quote_revisions_seal_only BEFORE UPDATE ON supplier_quote_revisions
WHEN NEW.quote_id IS NOT OLD.quote_id OR OLD.sealed<>0 OR NEW.sealed<>1 OR NEW.id IS NOT OLD.id OR NEW.rfq_revision_id IS NOT OLD.rfq_revision_id OR NEW.supplier_id IS NOT OLD.supplier_id OR NEW.revision_no IS NOT OLD.revision_no OR NEW.previous_id IS NOT OLD.previous_id OR NEW.request_key IS NOT OLD.request_key OR NEW.payload_hash IS NOT OLD.payload_hash OR NEW.supplier_reference IS NOT OLD.supplier_reference OR NEW.issued_on IS NOT OLD.issued_on OR NEW.expires_on IS NOT OLD.expires_on OR NEW.terms_json IS NOT OLD.terms_json OR NEW.reason IS NOT OLD.reason OR NEW.state IS NOT OLD.state OR NEW.user_id IS NOT OLD.user_id OR NEW.created_at IS NOT OLD.created_at
BEGIN SELECT RAISE(ABORT,'إصدار محفوظ: التعديل ممنوع'); END;
CREATE TRIGGER supplier_quote_revisions_no_delete BEFORE DELETE ON supplier_quote_revisions
BEGIN SELECT RAISE(ABORT,'إصدار محفوظ: الحذف ممنوع'); END;
CREATE TRIGGER supplier_quote_lines_append_open BEFORE INSERT ON supplier_quote_lines
WHEN (SELECT sealed FROM supplier_quote_revisions WHERE id=NEW.quote_revision_id) IS NOT 0
BEGIN SELECT RAISE(ABORT,'لا تضاف أسطر إلى إصدار مختوم'); END;
CREATE TRIGGER supplier_quote_lines_no_update BEFORE UPDATE ON supplier_quote_lines
BEGIN SELECT RAISE(ABORT,'أسطر الإصدار لا تعدل ولا تحذف'); END;
CREATE TRIGGER supplier_quote_lines_no_delete BEFORE DELETE ON supplier_quote_lines
BEGIN SELECT RAISE(ABORT,'أسطر الإصدار لا تعدل ولا تحذف'); END;
CREATE TRIGGER supplier_quote_chain BEFORE INSERT ON supplier_quote_revisions
WHEN NEW.revision_no<>coalesce((SELECT max(revision_no) FROM supplier_quote_revisions
       WHERE quote_id=NEW.quote_id AND sealed=1),0)+1
 OR NEW.previous_id IS NOT (SELECT id FROM supplier_quote_revisions WHERE quote_id=NEW.quote_id
       AND sealed=1 ORDER BY revision_no DESC LIMIT 1)
BEGIN SELECT RAISE(ABORT,'سلسلة إصدارات العرض غير صحيحة'); END;
CREATE TRIGGER supplier_quote_seal_has_lines BEFORE UPDATE OF sealed ON supplier_quote_revisions
WHEN NEW.sealed=1 AND NEW.state='offered' AND NOT EXISTS(SELECT 1 FROM supplier_quote_lines WHERE quote_revision_id=NEW.id)
BEGIN SELECT RAISE(ABORT,'العرض بلا أسطر'); END;
CREATE TRIGGER rfq_awards_chain BEFORE INSERT ON rfq_awards
WHEN NEW.sealed<>0 OR ((NEW.request_id IS NULL)<>(NEW.rfq_revision_id IS NULL))
 OR (NEW.request_id IS NOT NULL AND (
 NEW.award_no<>coalesce((SELECT max(award_no) FROM rfq_awards WHERE request_id=NEW.request_id),0)+1
 OR NEW.previous_award_id IS NOT (SELECT id FROM rfq_awards WHERE request_id=NEW.request_id ORDER BY award_no DESC LIMIT 1)
 OR NEW.rfq_revision_id IS NOT (SELECT current_revision_id FROM rfq_requests WHERE id=NEW.request_id)
 OR (SELECT state FROM rfq_revisions WHERE id=NEW.rfq_revision_id) IS NOT 'open'
))
BEGIN SELECT RAISE(ABORT,'سلسلة الاعتماد أو إصدار الطلب غير صحيحة'); END;
CREATE TRIGGER rfq_awards_seal_only BEFORE UPDATE ON rfq_awards
WHEN NEW.cycle_id IS NOT OLD.cycle_id OR OLD.sealed<>0 OR NEW.sealed<>1 OR NEW.id IS NOT OLD.id OR NEW.request_id IS NOT OLD.request_id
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
 OR ( (SELECT request_id FROM rfq_awards WHERE id=NEW.award_id) IS NOT NULL AND (NOT EXISTS(SELECT 1 FROM supplier_quote_lines l JOIN supplier_quote_revisions q ON q.id=l.quote_revision_id
   JOIN rfq_awards a ON a.rfq_revision_id=l.rfq_revision_id
   WHERE l.id=NEW.quote_line_id AND a.id=NEW.award_id AND q.state='offered' AND q.sealed=1
   AND NEW.qty<=l.available_qty)
 OR coalesce((SELECT sum(x.qty) FROM rfq_award_lines x JOIN supplier_quote_lines xl ON xl.id=x.quote_line_id
   WHERE x.award_id=NEW.award_id AND xl.request_line_id=
   (SELECT request_line_id FROM supplier_quote_lines WHERE id=NEW.quote_line_id)),0)+NEW.qty
   >(SELECT r.qty FROM rfq_lines r JOIN supplier_quote_lines l ON l.request_line_id=r.id WHERE l.id=NEW.quote_line_id)
))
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
CREATE TRIGGER purchase_rfq_links_valid BEFORE INSERT ON purchase_rfq_links
WHEN NOT EXISTS(
  SELECT 1 FROM purchase_lines p JOIN purchase_invoices i ON i.id=p.invoice_id
  JOIN rfq_award_lines a ON a.id=NEW.award_line_id
  JOIN supplier_quote_lines ql ON ql.id=a.quote_line_id
  JOIN supplier_quote_revisions q ON q.id=ql.quote_revision_id
  WHERE p.id=NEW.purchase_line_id AND i.supplier_id=q.supplier_id AND p.item_id=ql.offered_item_id)
 OR coalesce((SELECT sum(p.qty) FROM purchase_rfq_links l JOIN purchase_lines p ON p.id=l.purchase_line_id
              WHERE l.award_line_id=NEW.award_line_id),0)
    + (SELECT qty FROM purchase_lines WHERE id=NEW.purchase_line_id)
    + coalesce((SELECT sum(qty) FROM rfq_award_cancellations WHERE award_line_id=NEW.award_line_id),0)
    > (SELECT qty FROM rfq_award_lines WHERE id=NEW.award_line_id)
BEGIN SELECT RAISE(ABORT,'ربط الاستلام يخالف المصدر أو يتجاوز المتبقي'); END;
CREATE TRIGGER rfq_award_cancellations_not_received BEFORE INSERT ON rfq_award_cancellations
WHEN coalesce((SELECT sum(p.qty) FROM purchase_rfq_links l JOIN purchase_lines p ON p.id=l.purchase_line_id
               WHERE l.award_line_id=NEW.award_line_id),0)
   + coalesce((SELECT sum(qty) FROM rfq_award_cancellations WHERE award_line_id=NEW.award_line_id),0)
   + NEW.qty > (SELECT qty FROM rfq_award_lines WHERE id=NEW.award_line_id)
BEGIN SELECT RAISE(ABORT,'لا يلغى ما استُلم فعليًا'); END;
CREATE VIEW rfq_award_balances AS
SELECT a.id AS award_id, a.request_id, a.rfq_revision_id, a.award_no,
 (SELECT coalesce(sum(l.qty),0) FROM rfq_award_lines l WHERE l.award_id=a.id) AS qty,
 (SELECT coalesce(sum(c.qty),0) FROM rfq_award_cancellations c JOIN rfq_award_lines l ON l.id=c.award_line_id
   WHERE l.award_id=a.id) AS cancelled,
 (SELECT coalesce(sum(p.qty),0) FROM purchase_rfq_links k JOIN purchase_lines p ON p.id=k.purchase_line_id
   JOIN rfq_award_lines l ON l.id=k.award_line_id WHERE l.award_id=a.id) AS received
FROM rfq_awards a WHERE a.sealed=1;
CREATE TRIGGER rfq_awards_one_effective BEFORE INSERT ON rfq_awards
WHEN EXISTS(SELECT 1 FROM rfq_award_balances WHERE request_id=NEW.request_id AND qty>cancelled+received)
BEGIN SELECT RAISE(ABORT,'يوجد اعتماد ساري لهذا الطلب؛ ألغه أولًا'); END;
CREATE TRIGGER rfq_revisions_blocked_by_award BEFORE INSERT ON rfq_revisions
WHEN NEW.revision_no>1 AND EXISTS(SELECT 1 FROM rfq_award_balances WHERE request_id=NEW.request_id AND qty>cancelled+received)
BEGIN SELECT RAISE(ABORT,'يوجد اعتماد ساري؛ ألغه قبل تعديل الطلب أو إلغائه'); END;
CREATE INDEX supplier_quotes_history ON supplier_quote_revisions(supplier_id,issued_on,id);
CREATE INDEX supplier_quote_lines_item ON supplier_quote_lines(offered_item_id,quote_revision_id);
CREATE INDEX rfq_award_lines_quote ON rfq_award_lines(quote_line_id);

CREATE UNIQUE INDEX supplier_quotes_revision ON supplier_quote_revisions(quote_id,revision_no);
CREATE INDEX supplier_quote_lines_lot ON supplier_quote_lines(lot_id);
CREATE UNIQUE INDEX rfq_awards_cycle ON rfq_awards(cycle_id);
CREATE VIEW supplier_lot_usage AS
 SELECT l.id AS lot_id,l.group_id,coalesce((SELECT sum(a.qty) FROM rfq_award_lines a
 JOIN supplier_quote_lines q ON q.id=a.quote_line_id WHERE q.lot_id=l.id),0)
 -coalesce((SELECT sum(c.qty) FROM rfq_award_cancellations c JOIN rfq_award_lines a ON a.id=c.award_line_id
 JOIN supplier_quote_lines q ON q.id=a.quote_line_id WHERE q.lot_id=l.id),0) AS used
 FROM supplier_quote_lots l;
CREATE VIEW supplier_lot_availability AS
 SELECT u.lot_id,u.group_id,u.used,
 (SELECT coalesce(sum(x.used),0) FROM supplier_lot_usage x WHERE x.group_id=u.group_id) AS group_used,
 (SELECT lot_ceiling FROM supplier_availability_changes WHERE lot_id=u.lot_id ORDER BY id DESC LIMIT 1) AS lot_ceiling,
 (SELECT group_ceiling FROM supplier_availability_changes WHERE group_id=u.group_id ORDER BY id DESC LIMIT 1) AS group_ceiling,
 (SELECT verified FROM supplier_availability_changes WHERE lot_id=u.lot_id ORDER BY id DESC LIMIT 1) AS lot_verified,
 (SELECT verified FROM supplier_availability_changes WHERE group_id=u.group_id ORDER BY id DESC LIMIT 1) AS group_verified
 FROM supplier_lot_usage u;
INSERT INTO supplier_availability_changes(lot_id,group_id,mode,quantity,lot_ceiling,group_ceiling,verified,
 request_key,payload_hash,reason,user_id)
 SELECT l.id,l.group_id,'legacy',0,
 coalesce((SELECT q.available_qty FROM supplier_quote_lines q WHERE q.lot_id=l.id ORDER BY q.quote_revision_id DESC LIMIT 1),0),
 0,0,'rfq-r1-legacy-'||l.id,'legacy','Historical availability requires supplier confirmation',
 (SELECT user_id FROM supplier_quote_revisions WHERE quote_id=l.quote_id ORDER BY id LIMIT 1)
 FROM supplier_quote_lots l;
CREATE TRIGGER supplier_quote_identity_valid BEFORE INSERT ON supplier_quote_revisions
WHEN NEW.quote_id IS NULL OR NOT EXISTS(SELECT 1 FROM supplier_quotes s WHERE s.id=NEW.quote_id AND s.supplier_id=NEW.supplier_id)
BEGIN SELECT RAISE(ABORT,'هوية عرض المورد غير صالحة'); END;
CREATE TRIGGER supplier_quote_lot_valid BEFORE INSERT ON supplier_quote_lines
WHEN NOT EXISTS(SELECT 1 FROM supplier_quote_lots l JOIN supplier_quote_revisions q ON q.quote_id=l.quote_id
 WHERE l.id=NEW.lot_id AND q.id=NEW.quote_revision_id AND l.item_id=NEW.offered_item_id)
 OR ((NEW.rfq_revision_id IS NULL)<>(NEW.request_line_id IS NULL))
 OR NEW.rfq_revision_id IS NOT (SELECT rfq_revision_id FROM supplier_quote_revisions WHERE id=NEW.quote_revision_id)
BEGIN SELECT RAISE(ABORT,'هوية دفعة العرض أو مصدرها غير صالح'); END;
CREATE TRIGGER rfq_award_context_valid BEFORE INSERT ON rfq_award_lines
WHEN NOT EXISTS(SELECT 1 FROM rfq_awards a JOIN comparison_matches m ON m.cycle_id=a.cycle_id
 JOIN comparison_needs n ON n.id=m.need_id WHERE a.id=NEW.award_id AND m.quote_line_id=NEW.quote_line_id
 AND n.id=NEW.need_id)
 OR NEW.qty+coalesce((SELECT sum(x.qty) FROM rfq_award_lines x WHERE x.award_id=NEW.award_id AND x.need_id=NEW.need_id),0)
 >(SELECT qty FROM comparison_needs WHERE id=NEW.need_id)
BEGIN SELECT RAISE(ABORT,'سطر الاعتماد لا يطابق احتياج المقارنة'); END;
CREATE TRIGGER rfq_award_availability_valid BEFORE INSERT ON rfq_award_lines
WHEN NOT EXISTS(SELECT 1 FROM supplier_lot_availability v JOIN supplier_quote_lines q ON q.lot_id=v.lot_id
 WHERE q.id=NEW.quote_line_id AND v.lot_verified=1 AND v.group_verified=1
 AND NEW.qty+v.used<=v.lot_ceiling AND NEW.qty+v.group_used<=v.group_ceiling)
BEGIN SELECT RAISE(ABORT,'إتاحة المورد غير مؤكدة أو الكمية محجوزة في اعتماد آخر'); END;
CREATE TRIGGER supplier_availability_change_valid BEFORE INSERT ON supplier_availability_changes
WHEN NEW.group_id IS NOT (SELECT group_id FROM supplier_quote_lots WHERE id=NEW.lot_id)
BEGIN SELECT RAISE(ABORT,'مجموعة إتاحة الدفعة غير صحيحة'); END;
CREATE TRIGGER comparison_match_valid BEFORE INSERT ON comparison_matches
WHEN NOT EXISTS(SELECT 1 FROM supplier_quote_lines l JOIN comparison_offers o ON o.quote_revision_id=l.quote_revision_id
 WHERE l.id=NEW.quote_line_id AND o.cycle_id=NEW.cycle_id)
BEGIN SELECT RAISE(ABORT,'مصدر المقارنة غير مثبت'); END;
CREATE TRIGGER supplier_quotes_no_update BEFORE UPDATE ON supplier_quotes
BEGIN SELECT RAISE(ABORT,'هوية أو حركة محفوظة لا تعدل ولا تحذف'); END;
CREATE TRIGGER supplier_quotes_no_delete BEFORE DELETE ON supplier_quotes
BEGIN SELECT RAISE(ABORT,'هوية أو حركة محفوظة لا تعدل ولا تحذف'); END;
CREATE TRIGGER supplier_availability_groups_no_update BEFORE UPDATE ON supplier_availability_groups
BEGIN SELECT RAISE(ABORT,'هوية أو حركة محفوظة لا تعدل ولا تحذف'); END;
CREATE TRIGGER supplier_availability_groups_no_delete BEFORE DELETE ON supplier_availability_groups
BEGIN SELECT RAISE(ABORT,'هوية أو حركة محفوظة لا تعدل ولا تحذف'); END;
CREATE TRIGGER supplier_quote_lots_no_update BEFORE UPDATE ON supplier_quote_lots
BEGIN SELECT RAISE(ABORT,'هوية أو حركة محفوظة لا تعدل ولا تحذف'); END;
CREATE TRIGGER supplier_quote_lots_no_delete BEFORE DELETE ON supplier_quote_lots
BEGIN SELECT RAISE(ABORT,'هوية أو حركة محفوظة لا تعدل ولا تحذف'); END;
CREATE TRIGGER supplier_availability_changes_no_update BEFORE UPDATE ON supplier_availability_changes
BEGIN SELECT RAISE(ABORT,'هوية أو حركة محفوظة لا تعدل ولا تحذف'); END;
CREATE TRIGGER supplier_availability_changes_no_delete BEFORE DELETE ON supplier_availability_changes
BEGIN SELECT RAISE(ABORT,'هوية أو حركة محفوظة لا تعدل ولا تحذف'); END;
CREATE TRIGGER comparison_needs_append_open BEFORE INSERT ON comparison_needs WHEN (SELECT sealed FROM comparison_cycles WHERE id=NEW.cycle_id) IS NOT 0
BEGIN SELECT RAISE(ABORT,'مقارنة محفوظة'); END;
CREATE TRIGGER comparison_needs_no_update BEFORE UPDATE ON comparison_needs
BEGIN SELECT RAISE(ABORT,'مقارنة محفوظة'); END;
CREATE TRIGGER comparison_needs_no_delete BEFORE DELETE ON comparison_needs
BEGIN SELECT RAISE(ABORT,'مقارنة محفوظة'); END;
CREATE TRIGGER comparison_offers_append_open BEFORE INSERT ON comparison_offers WHEN (SELECT sealed FROM comparison_cycles WHERE id=NEW.cycle_id) IS NOT 0
BEGIN SELECT RAISE(ABORT,'مقارنة محفوظة'); END;
CREATE TRIGGER comparison_offers_no_update BEFORE UPDATE ON comparison_offers
BEGIN SELECT RAISE(ABORT,'مقارنة محفوظة'); END;
CREATE TRIGGER comparison_offers_no_delete BEFORE DELETE ON comparison_offers
BEGIN SELECT RAISE(ABORT,'مقارنة محفوظة'); END;
CREATE TRIGGER comparison_matches_append_open BEFORE INSERT ON comparison_matches WHEN (SELECT sealed FROM comparison_cycles WHERE id=NEW.cycle_id) IS NOT 0
BEGIN SELECT RAISE(ABORT,'مقارنة محفوظة'); END;
CREATE TRIGGER comparison_matches_no_update BEFORE UPDATE ON comparison_matches
BEGIN SELECT RAISE(ABORT,'مقارنة محفوظة'); END;
CREATE TRIGGER comparison_matches_no_delete BEFORE DELETE ON comparison_matches
BEGIN SELECT RAISE(ABORT,'مقارنة محفوظة'); END;
CREATE TRIGGER comparison_cycles_seal_only BEFORE UPDATE ON comparison_cycles
WHEN OLD.sealed<>0 OR NEW.sealed<>1 OR NEW.id IS NOT OLD.id OR NEW.source_request_id IS NOT OLD.source_request_id
 OR NEW.legacy_incomplete IS NOT OLD.legacy_incomplete
BEGIN SELECT RAISE(ABORT,'مقارنة محفوظة'); END;
CREATE TRIGGER comparison_cycles_no_delete BEFORE DELETE ON comparison_cycles
BEGIN SELECT RAISE(ABORT,'مقارنة محفوظة'); END;
CREATE TRIGGER supplier_quote_lot_group_valid BEFORE INSERT ON supplier_quote_lots
WHEN NOT EXISTS(SELECT 1 FROM supplier_quotes q JOIN supplier_availability_groups g ON g.supplier_id=q.supplier_id
 WHERE q.id=NEW.quote_id AND g.id=NEW.group_id AND g.item_id=NEW.item_id
 AND g.scope_key=CASE WHEN q.independence_reference IS NULL THEN 'shared' ELSE 'quote:'||q.id END)
BEGIN SELECT RAISE(ABORT,'هوية المورد أو الصنف في مجموعة الإتاحة غير متسقة'); END;
CREATE TRIGGER comparison_cycles_new_open BEFORE INSERT ON comparison_cycles
WHEN NEW.legacy_incomplete<>0 OR NEW.sealed<>0
BEGIN SELECT RAISE(ABORT,'المقارنة الجديدة تبدأ مسودة دون وسم تاريخي'); END;
CREATE TRIGGER comparison_cycles_has_inputs BEFORE UPDATE OF sealed ON comparison_cycles
WHEN NOT EXISTS(SELECT 1 FROM comparison_needs WHERE cycle_id=NEW.id)
 OR NOT EXISTS(SELECT 1 FROM comparison_offers WHERE cycle_id=NEW.id)
BEGIN SELECT RAISE(ABORT,'المقارنة بلا احتياج أو مصادر'); END;
CREATE TRIGGER rfq_awards_context_sealed BEFORE INSERT ON rfq_awards
WHEN NOT EXISTS(SELECT 1 FROM comparison_cycles c WHERE c.id=NEW.cycle_id AND c.sealed=1
 AND c.source_request_id IS NEW.request_id)
 OR (NEW.request_id IS NULL AND (NEW.award_no<>1 OR NEW.previous_award_id IS NOT NULL))
BEGIN SELECT RAISE(ABORT,'سياق اعتماد المقارنة غير صالح'); END;
CREATE TRIGGER rfq_awards_sources_current BEFORE INSERT ON rfq_awards
WHEN EXISTS(SELECT 1 FROM comparison_offers o JOIN supplier_quote_revisions q ON q.id=o.quote_revision_id
 WHERE o.cycle_id=NEW.cycle_id AND (q.sealed<>1 OR q.id IS NOT
 (SELECT n.id FROM supplier_quote_revisions n WHERE n.quote_id=q.quote_id AND n.sealed=1 ORDER BY n.revision_no DESC LIMIT 1)))
BEGIN SELECT RAISE(ABORT,'تغير إصدار مصدر المقارنة'); END;
CREATE TRIGGER rfq_awards_source_line_valid BEFORE INSERT ON rfq_award_lines
WHEN NOT EXISTS(SELECT 1 FROM supplier_quote_lines l JOIN supplier_quote_revisions q ON q.id=l.quote_revision_id
 WHERE l.id=NEW.quote_line_id AND q.sealed=1 AND q.state='offered' AND NEW.qty<=l.available_qty)
BEGIN SELECT RAISE(ABORT,'مصدر سطر الاعتماد غير صالح'); END;
CREATE TRIGGER supplier_availability_formula BEFORE INSERT ON supplier_availability_changes
WHEN typeof(NEW.quantity)<>'integer' OR typeof(NEW.lot_ceiling)<>'integer' OR typeof(NEW.group_ceiling)<>'integer'
 OR (NEW.mode='balance' AND (NEW.verified<>1
 OR NEW.lot_ceiling<>NEW.quantity+(SELECT used FROM supplier_lot_availability WHERE lot_id=NEW.lot_id)
 OR NEW.group_ceiling<>NEW.quantity+(SELECT group_used FROM supplier_lot_availability WHERE lot_id=NEW.lot_id)))
 OR (NEW.mode='add' AND NOT EXISTS(SELECT 1 FROM supplier_lot_availability v WHERE v.lot_id=NEW.lot_id
 AND v.lot_verified=1 AND v.group_verified=1 AND NEW.verified=1
 AND NEW.lot_ceiling=v.lot_ceiling+NEW.quantity AND NEW.group_ceiling=v.group_ceiling+NEW.quantity))
BEGIN SELECT RAISE(ABORT,'دلالة تعديل الإتاحة غير متسقة'); END;

CREATE TRIGGER rfq_award_shared_offer_valid BEFORE INSERT ON rfq_award_lines
WHEN EXISTS(SELECT 1 FROM supplier_quote_lines incoming JOIN supplier_quotes iq ON iq.id=(SELECT quote_id FROM supplier_quote_revisions WHERE id=incoming.quote_revision_id)
 JOIN rfq_award_lines a JOIN supplier_quote_lines existing ON existing.id=a.quote_line_id
 JOIN supplier_quote_revisions eq ON eq.id=existing.quote_revision_id JOIN supplier_quotes q ON q.id=eq.quote_id
 WHERE incoming.id=NEW.quote_line_id AND q.supplier_id=iq.supplier_id AND q.id<>iq.id
 AND q.independence_reference IS NULL AND iq.independence_reference IS NULL
 AND a.qty>coalesce((SELECT sum(qty) FROM rfq_award_cancellations WHERE award_line_id=a.id),0)
 +coalesce((SELECT sum(p.qty) FROM purchase_rfq_links k JOIN purchase_lines p ON p.id=k.purchase_line_id WHERE k.award_line_id=a.id),0))
BEGIN SELECT RAISE(ABORT,'عروض المورد بدائل تجارية؛ يوجد التزام مفتوح بعرض آخر غير مثبت الاستقلال'); END;
CREATE UNIQUE INDEX supplier_quote_lines_identity ON supplier_quote_lines(quote_revision_id,lot_id);
CREATE UNIQUE INDEX supplier_quote_lines_incoming_key ON supplier_quote_lines(quote_revision_id,lot_key) WHERE request_line_id IS NULL;
CREATE TRIGGER supplier_availability_initial_once BEFORE INSERT ON supplier_availability_changes
WHEN NEW.mode='legacy'
 OR (NEW.mode='initial' AND (EXISTS(SELECT 1 FROM supplier_availability_changes WHERE lot_id=NEW.lot_id)
 OR NEW.lot_ceiling<>NEW.quantity
 OR NEW.group_ceiling<>coalesce((SELECT group_ceiling FROM supplier_availability_changes WHERE group_id=NEW.group_id ORDER BY id DESC LIMIT 1),NEW.group_ceiling)
 OR NEW.verified<>coalesce((SELECT verified FROM supplier_availability_changes WHERE group_id=NEW.group_id ORDER BY id DESC LIMIT 1),1)))
BEGIN SELECT RAISE(ABORT,'لا يعاد تهيئة رصيد قائم أو تأكيد التاريخ ضمنيًا'); END;
CREATE TRIGGER supplier_quote_line_snapshot_consistent BEFORE INSERT ON supplier_quote_lines
WHEN typeof(NEW.available_qty)<>'integer'
 OR (NEW.unit_price IS NOT NULL AND typeof(NEW.unit_price)<>'integer')
 OR json_extract(NEW.data_json,'$.available_qty') IS NOT NEW.available_qty
 OR json_extract(NEW.data_json,'$.unit_price') IS NOT NEW.unit_price
 OR json_extract(NEW.data_json,'$.offered_item_id') IS NOT NEW.offered_item_id
 OR json_extract(NEW.data_json,'$.request_line_id') IS NOT NEW.request_line_id
 OR json_extract(NEW.data_json,'$.lot_key') IS NOT NEW.lot_key
BEGIN SELECT RAISE(ABORT,'لقطة سطر العرض لا تطابق حقوله'); END;
CREATE INDEX supplier_quote_lots_group ON supplier_quote_lots(group_id);

CREATE TRIGGER comparison_match_availability_snapshot BEFORE INSERT ON comparison_matches
WHEN NOT EXISTS(SELECT 1 FROM supplier_quote_lines l JOIN supplier_lot_availability v ON v.lot_id=l.lot_id
 WHERE l.id=NEW.quote_line_id AND NEW.lot_used=v.used AND NEW.group_used=v.group_used
 AND NEW.lot_token IS (SELECT max(id) FROM supplier_availability_changes WHERE lot_id=v.lot_id)
 AND NEW.group_token IS (SELECT max(id) FROM supplier_availability_changes WHERE group_id=v.group_id))
BEGIN SELECT RAISE(ABORT,'لقطة الإتاحة لا تطابق المصدر'); END;
CREATE TRIGGER rfq_awards_availability_snapshot BEFORE INSERT ON rfq_awards
WHEN EXISTS(SELECT 1 FROM comparison_matches m JOIN supplier_quote_lines l ON l.id=m.quote_line_id
 JOIN supplier_lot_availability v ON v.lot_id=l.lot_id WHERE m.cycle_id=NEW.cycle_id
 AND (m.lot_used IS NOT v.used OR m.group_used IS NOT v.group_used
 OR m.lot_token IS NOT (SELECT max(id) FROM supplier_availability_changes WHERE lot_id=v.lot_id)
 OR m.group_token IS NOT (SELECT max(id) FROM supplier_availability_changes WHERE group_id=v.group_id)))
BEGIN SELECT RAISE(ABORT,'تغيرت الإتاحة أو الحجوزات؛ أعد المقارنة'); END;
