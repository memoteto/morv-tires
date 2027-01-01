-- 0087: one central, immutable document corrects a posted quantity on a sale or purchase line for tires,
-- batteries and accessories (services excluded: they carry no stock cost). Three paths, never mixed:
--   direct          sale increase (a fresh stock issue) or sale decrease (units returned to the original
--                   issue's own allocations and lots, at their original cost, writedown included).
--   adjustment_link sale increase reclassified from an already-posted count shortage (established in #499);
--                   never used for a purchase or a sale decrease.
--   purchase_layer  a purchase line whose single cost layer is still exactly as received (nothing consumed,
--                   returned, adjusted or written down): its total cost is redivided over the corrected
--                   quantity: same cost_total, new qty_received, no journal entry, because no value moved.
-- Every path refuses outside a single, explicitly chosen error; a wrong link is never inferred from the item
-- matching alone. Corrections and their reversals are immutable; a reversal always restores what its own
-- path moved, never a different one.
CREATE TABLE quantity_corrections (
  id                  INTEGER PRIMARY KEY,
  number              TEXT NOT NULL UNIQUE,
  request_key         TEXT NOT NULL UNIQUE CHECK (length(request_key) >= 8),
  payload_hash        TEXT NOT NULL,
  kind                TEXT NOT NULL CHECK (kind IN ('correction', 'reversal')),
  doc_type            TEXT NOT NULL CHECK (doc_type IN ('sale', 'purchase')),
  path                TEXT NOT NULL CHECK (path IN ('direct', 'adjustment_link', 'purchase_layer')),
  direction           TEXT NOT NULL CHECK (direction IN ('increase', 'decrease')),
  sale_id             INTEGER REFERENCES sales(id),
  sale_line_id        INTEGER REFERENCES sale_lines(id),
  purchase_invoice_id INTEGER REFERENCES purchase_invoices(id),
  purchase_line_id    INTEGER REFERENCES purchase_lines(id),
  item_id             INTEGER NOT NULL REFERENCES items(id),
  item_kind           TEXT NOT NULL CHECK (item_kind IN ('tire', 'battery', 'accessory')),
  qty                 INTEGER NOT NULL CHECK (qty > 0),                          -- the delta, never the new total
  adjustment_id       INTEGER REFERENCES stock_adjustments(id),                  -- adjustment_link only
  adjustment_line_id  INTEGER REFERENCES stock_adjustment_lines(id),             -- adjustment_link only
  stock_issue_id      INTEGER REFERENCES stock_issues(id),                       -- direct/sale only: the new
                                                                                 -- issue (increase) or the
                                                                                 -- original issue being partly
                                                                                 -- unwound (decrease)
  cost_layer_id       INTEGER REFERENCES cost_layers(id),                        -- purchase_layer only
  amount              INTEGER NOT NULL CHECK (amount > 0),                       -- posted amount (sale) or the
                                                                                 -- layer's unchanged cost_total
                                                                                 -- (purchase, for audit only)
  cogs_account        TEXT CHECK (cogs_account IS NULL OR cogs_account GLOB '5[0-9][0-9][0-9]'),
  reason              TEXT NOT NULL CHECK (length(trim(reason)) >= 3),
  reference           TEXT,
  confirmed_same_doc  INTEGER NOT NULL DEFAULT 0 CHECK (confirmed_same_doc IN (0, 1)),
  confirmed_wrong_link INTEGER NOT NULL DEFAULT 0 CHECK (confirmed_wrong_link IN (0, 1)),
  correction_date     TEXT NOT NULL CHECK (correction_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
  posting_date        TEXT NOT NULL CHECK (posting_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
  reverses_id         INTEGER UNIQUE REFERENCES quantity_corrections(id),
  journal_entry_id    INTEGER UNIQUE REFERENCES journal_entries(id),
  user_id             INTEGER NOT NULL REFERENCES users(id),
  at                  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S', 'now', 'localtime')),
  CHECK ((kind = 'reversal') = (reverses_id IS NOT NULL)),
  CHECK (kind = 'correction' OR confirmed_wrong_link = 1),
  CHECK (kind = 'reversal' OR confirmed_same_doc = 1),
  CHECK ((doc_type = 'sale') = (sale_id IS NOT NULL AND sale_line_id IS NOT NULL)),
  CHECK ((doc_type = 'sale') = (purchase_invoice_id IS NULL AND purchase_line_id IS NULL)),
  CHECK ((doc_type = 'purchase') = (purchase_invoice_id IS NOT NULL AND purchase_line_id IS NOT NULL)),
  CHECK ((doc_type = 'purchase') = (sale_id IS NULL AND sale_line_id IS NULL)),
  CHECK ((doc_type = 'sale') = (cogs_account IS NOT NULL)),
  CHECK ((doc_type = 'purchase') = (journal_entry_id IS NULL)),                  -- same total value, no entry
  CHECK (path <> 'adjustment_link' OR (doc_type = 'sale' AND direction = 'increase'
         AND adjustment_id IS NOT NULL AND adjustment_line_id IS NOT NULL AND cost_layer_id IS NULL)),
  CHECK (path <> 'purchase_layer' OR (doc_type = 'purchase' AND cost_layer_id IS NOT NULL
         AND adjustment_id IS NULL AND adjustment_line_id IS NULL)),
  CHECK (path <> 'direct' OR (doc_type = 'sale' AND adjustment_id IS NULL AND adjustment_line_id IS NULL
         AND cost_layer_id IS NULL)),
  CHECK (path <> 'direct' OR direction <> 'increase' OR stock_issue_id IS NOT NULL)
);
CREATE INDEX quantity_corrections_sale_line ON quantity_corrections(sale_line_id);
CREATE INDEX quantity_corrections_purchase_line ON quantity_corrections(purchase_line_id);
CREATE INDEX quantity_corrections_adjustment ON quantity_corrections(adjustment_line_id);
CREATE INDEX quantity_corrections_cost_layer ON quantity_corrections(cost_layer_id);
CREATE INDEX quantity_corrections_stock_issue ON quantity_corrections(stock_issue_id);

CREATE TRIGGER quantity_corrections_fixed BEFORE UPDATE ON quantity_corrections
BEGIN SELECT RAISE(ABORT, 'تصحيح الكمية مرحّل: لا يُعدَّل'); END;
CREATE TRIGGER quantity_corrections_no_delete BEFORE DELETE ON quantity_corrections
BEGIN SELECT RAISE(ABORT, 'تصحيح الكمية مرحّل: الحذف ممنوع'); END;

CREATE VIEW active_quantity_corrections AS
SELECT c.* FROM quantity_corrections c
WHERE c.kind = 'correction' AND NOT EXISTS (SELECT 1 FROM quantity_corrections r WHERE r.reverses_id = c.id);

-- Signed net effect per line: an increase adds, a decrease subtracts; a sale line and a purchase line never share an id.
CREATE VIEW sale_line_quantities AS
SELECT l.id AS sale_line_id, l.qty AS recorded_qty,
       coalesce((SELECT sum(CASE c.direction WHEN 'increase' THEN c.qty ELSE -c.qty END)
                 FROM active_quantity_corrections c WHERE c.doc_type = 'sale' AND c.sale_line_id = l.id), 0) AS added_qty,
       l.qty + coalesce((SELECT sum(CASE c.direction WHEN 'increase' THEN c.qty ELSE -c.qty END)
                 FROM active_quantity_corrections c WHERE c.doc_type = 'sale' AND c.sale_line_id = l.id), 0)
         AS effective_qty
FROM sale_lines l;

CREATE VIEW purchase_line_quantities AS
SELECT l.id AS purchase_line_id, l.qty AS recorded_qty,
       coalesce((SELECT sum(CASE c.direction WHEN 'increase' THEN c.qty ELSE -c.qty END)
                 FROM active_quantity_corrections c WHERE c.doc_type = 'purchase' AND c.purchase_line_id = l.id), 0)
         AS added_qty,
       l.qty + coalesce((SELECT sum(CASE c.direction WHEN 'increase' THEN c.qty ELSE -c.qty END)
                 FROM active_quantity_corrections c WHERE c.doc_type = 'purchase' AND c.purchase_line_id = l.id), 0)
         AS effective_qty
FROM purchase_lines l;

-- adjustment_link: the sale-increase-linked-to-shortage path established in #499, unchanged in effect.
CREATE TRIGGER quantity_corrections_adjustment_link BEFORE INSERT ON quantity_corrections
WHEN NEW.kind = 'correction' AND NEW.path = 'adjustment_link'
BEGIN
  SELECT RAISE(ABORT, 'سطر البيع لا يطابق الفاتورة أو الصنف')
  WHERE NOT EXISTS (SELECT 1 FROM sale_lines l WHERE l.id = NEW.sale_line_id AND l.sale_id = NEW.sale_id
                    AND l.item_id = NEW.item_id);
  SELECT RAISE(ABORT, 'سطر التسوية ليس عجزًا مرحّلًا لنفس الصنف')
  WHERE NOT EXISTS (SELECT 1 FROM stock_adjustment_lines a JOIN stock_adjustments h ON h.id = a.adjustment_id
                    WHERE a.id = NEW.adjustment_line_id AND a.adjustment_id = NEW.adjustment_id
                      AND a.item_id = NEW.item_id AND a.direction = 'loss' AND h.kind = 'adjustment');
  SELECT RAISE(ABORT, 'تسوية الجرد معكوسة')
  WHERE EXISTS (SELECT 1 FROM stock_adjustments r WHERE r.reverses_id = NEW.adjustment_id);
  SELECT RAISE(ABORT, 'سطر البيع عليه مرتجع؛ لا يُصحَّح بعده')
  WHERE EXISTS (SELECT 1 FROM sale_return_lines x WHERE x.sale_line_id = NEW.sale_line_id);
  SELECT RAISE(ABORT, 'تاريخ الترحيل سابق لتاريخ الفاتورة أو التسوية')
  WHERE NEW.posting_date < (SELECT sale_date FROM sales WHERE id = NEW.sale_id)
     OR NEW.posting_date < (SELECT h.adjust_date FROM stock_adjustments h WHERE h.id = NEW.adjustment_id);
  SELECT RAISE(ABORT, 'تاريخ الترحيل يسبق آخر عكس مرتبط بالسطر أو التسوية نفسها')
  WHERE NEW.posting_date < coalesce((SELECT max(r.posting_date) FROM quantity_corrections r
                                     WHERE r.kind = 'reversal' AND (r.sale_line_id = NEW.sale_line_id
                                        OR r.adjustment_line_id = NEW.adjustment_line_id)), '');
  SELECT RAISE(ABORT, 'تاريخ الترحيل لا يطابق تاريخ القيد')
  WHERE NEW.posting_date <> (SELECT entry_date FROM journal_entries WHERE id = NEW.journal_entry_id);
  SELECT RAISE(ABORT, 'تسوية الجرد سابقة لتاريخ البيع')
  WHERE (SELECT h.adjust_date FROM stock_adjustments h WHERE h.id = NEW.adjustment_id)
        < (SELECT sale_date FROM sales WHERE id = NEW.sale_id);
  SELECT RAISE(ABORT, 'يُربط سطر التسوية بكامل كميته فقط')
  WHERE NEW.qty <> (SELECT qty FROM stock_adjustment_lines WHERE id = NEW.adjustment_line_id);
  SELECT RAISE(ABORT, 'سطر التسوية مرتبط بتصحيح فعّال')
  WHERE EXISTS (SELECT 1 FROM active_quantity_corrections c WHERE c.adjustment_line_id = NEW.adjustment_line_id);
END;

-- direct: sale increase (a fresh stock_issues row already carries its own cost; this just links it) or sale
-- decrease (restores part of the line's own stock_issues row; no new issue, so stock_issue_id is the original).
CREATE TRIGGER quantity_corrections_direct_sale BEFORE INSERT ON quantity_corrections
WHEN NEW.kind = 'correction' AND NEW.path = 'direct'
BEGIN
  SELECT RAISE(ABORT, 'سطر البيع لا يطابق الفاتورة أو الصنف')
  WHERE NOT EXISTS (SELECT 1 FROM sale_lines l WHERE l.id = NEW.sale_line_id AND l.sale_id = NEW.sale_id
                    AND l.item_id = NEW.item_id);
  SELECT RAISE(ABORT, 'سطر البيع عليه مرتجع؛ لا يُصحَّح بعده')
  WHERE EXISTS (SELECT 1 FROM sale_return_lines x WHERE x.sale_line_id = NEW.sale_line_id);
  SELECT RAISE(ABORT, 'الصرف الجديد لا يطابق هذا التصحيح')
  WHERE NEW.direction = 'increase'
    AND NOT EXISTS (SELECT 1 FROM stock_issues i WHERE i.id = NEW.stock_issue_id AND i.item_id = NEW.item_id
                    AND i.source_type = 'quantity_correction' AND i.source_id = NEW.id AND i.qty = NEW.qty);
  SELECT RAISE(ABORT, 'لا يوجد صرف مخزون أصلي لهذا السطر')
  WHERE NEW.direction = 'decrease'
    AND NOT EXISTS (SELECT 1 FROM stock_issues i WHERE i.id = NEW.stock_issue_id
                    AND i.source_type = 'sale' AND i.source_id = NEW.sale_id AND i.source_line_id = NEW.sale_line_id);
  SELECT RAISE(ABORT, 'تاريخ الترحيل سابق لتاريخ الفاتورة')
  WHERE NEW.posting_date < (SELECT sale_date FROM sales WHERE id = NEW.sale_id);
  SELECT RAISE(ABORT, 'تاريخ الترحيل يسبق آخر عكس مرتبط بالسطر')
  WHERE NEW.posting_date < coalesce((SELECT max(r.posting_date) FROM quantity_corrections r
                                     WHERE r.kind = 'reversal' AND r.sale_line_id = NEW.sale_line_id), '');
  SELECT RAISE(ABORT, 'تاريخ الترحيل لا يطابق تاريخ القيد')
  WHERE NEW.posting_date <> (SELECT entry_date FROM journal_entries WHERE id = NEW.journal_entry_id);
END;

-- purchase_layer: the purchase line's one cost layer must still be exactly as received; the engine proves
-- this before insert, and this trigger proves it again so no other path can bypass it.
CREATE TRIGGER quantity_corrections_purchase_layer BEFORE INSERT ON quantity_corrections
WHEN NEW.kind = 'correction' AND NEW.path = 'purchase_layer'
BEGIN
  SELECT RAISE(ABORT, 'سطر الشراء لا يطابق الفاتورة أو الصنف')
  WHERE NOT EXISTS (SELECT 1 FROM purchase_lines l WHERE l.id = NEW.purchase_line_id
                    AND l.invoice_id = NEW.purchase_invoice_id AND l.item_id = NEW.item_id);
  SELECT RAISE(ABORT, 'طبقة التكلفة لا تطابق سطر الشراء')
  WHERE NOT EXISTS (SELECT 1 FROM cost_layers k WHERE k.id = NEW.cost_layer_id
                    AND k.purchase_line_id = NEW.purchase_line_id);
  SELECT RAISE(ABORT, 'الدفعة استُهلك جزء منها أو انخفضت قيمتها؛ لا تصحيح آمن لتكلفتها')
  WHERE EXISTS (SELECT 1 FROM cost_layers k WHERE k.id = NEW.cost_layer_id
                AND (k.qty_remaining <> k.qty_received OR k.writedown_remaining <> 0));
  SELECT RAISE(ABORT, 'سطر الشراء مرتبط بتصحيح فعّال آخر')
  WHERE EXISTS (SELECT 1 FROM active_quantity_corrections c WHERE c.purchase_line_id = NEW.purchase_line_id);
  SELECT RAISE(ABORT, 'تاريخ الترحيل سابق لتاريخ الاستلام')
  WHERE NEW.posting_date < (SELECT received_date FROM purchase_invoices WHERE id = NEW.purchase_invoice_id);
  SELECT RAISE(ABORT, 'تاريخ الترحيل يسبق آخر عكس مرتبط بالسطر')
  WHERE NEW.posting_date < coalesce((SELECT max(r.posting_date) FROM quantity_corrections r
                                     WHERE r.kind = 'reversal' AND r.purchase_line_id = NEW.purchase_line_id), '');
END;

CREATE TRIGGER quantity_corrections_reversal BEFORE INSERT ON quantity_corrections
WHEN NEW.kind = 'reversal'
BEGIN
  SELECT RAISE(ABORT, 'العكس يطابق التصحيح الأصلي فقط')
  WHERE NOT EXISTS (SELECT 1 FROM quantity_corrections c
                    WHERE c.id = NEW.reverses_id AND c.kind = 'correction' AND c.doc_type = NEW.doc_type
                      AND c.path = NEW.path AND c.direction = NEW.direction
                      AND coalesce(c.sale_id, 0) = coalesce(NEW.sale_id, 0)
                      AND coalesce(c.sale_line_id, 0) = coalesce(NEW.sale_line_id, 0)
                      AND coalesce(c.purchase_invoice_id, 0) = coalesce(NEW.purchase_invoice_id, 0)
                      AND coalesce(c.purchase_line_id, 0) = coalesce(NEW.purchase_line_id, 0)
                      AND c.item_id = NEW.item_id AND c.qty = NEW.qty AND c.amount = NEW.amount);
  SELECT RAISE(ABORT, 'تاريخ ترحيل العكس سابق لتاريخ ترحيل التصحيح')
  WHERE NEW.posting_date < (SELECT c.posting_date FROM quantity_corrections c WHERE c.id = NEW.reverses_id);
  SELECT RAISE(ABORT, 'تاريخ الترحيل لا يطابق تاريخ القيد')
  WHERE NEW.journal_entry_id IS NOT NULL
    AND NEW.posting_date <> (SELECT entry_date FROM journal_entries WHERE id = NEW.journal_entry_id);
  SELECT RAISE(ABORT, 'سطر البيع عليه مرتجع؛ لا يُعكس التصحيح')
  WHERE NEW.sale_line_id IS NOT NULL
    AND EXISTS (SELECT 1 FROM sale_return_lines x WHERE x.sale_line_id = NEW.sale_line_id);
END;

-- Unchanged guards from #499: a shortage a live correction relies on cannot be reversed, and a corrected
-- sale line cannot be returned, until the correction itself is reversed or its support is proven.
CREATE TRIGGER stock_adjustments_correction_in_use BEFORE INSERT ON stock_adjustments
WHEN NEW.kind = 'reversal'
 AND EXISTS (SELECT 1 FROM active_quantity_corrections c WHERE c.adjustment_id = NEW.reverses_id)
BEGIN SELECT RAISE(ABORT, 'التسوية مرتبطة بتصحيح كمية فعّال؛ اعكس التصحيح أولًا'); END;
CREATE TRIGGER sale_return_lines_corrected_quantity BEFORE INSERT ON sale_return_lines
WHEN EXISTS (SELECT 1 FROM active_quantity_corrections c WHERE c.sale_line_id = NEW.sale_line_id)
BEGIN SELECT RAISE(ABORT, 'كمية سطر البيع مصحَّحة؛ المرتجع منه موقوف حتى اعتماد معالجته'); END;
