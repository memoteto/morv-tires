"""Resolve current, permitted, recipient-bound business documents for email."""
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import date
from hashlib import sha256
from pathlib import Path

from morv.core.email_policy import EmailError, render_template
from morv.core.whatsapp import WhatsAppError
from morv.core.rfq import decode_line
import json
from morv.infra import (email_config, email_contacts, installment_view, purchase_view, reports,
                        rfq, rfq_documents, rfq_purchase, sale_quotes, sale_view, shop, statement_document,
                        supplier_offers, users, whatsapp_receipts, whatsapp_returns)
from morv.infra.db.connection import read_snapshot


KINDS = {
    "purchase_request": ("supplier", "purchases.requests.view", "طلب شراء"),
    "sale": ("customer", "sales.post", "فاتورة بيع"),
    "sale_quote": ("customer", "sales.quote.view", "عرض سعر"),
    "purchase_invoice": ("supplier", "purchases.post", "بيان فاتورة شراء"),
    "supplier_rfq": ("supplier", "purchases.rfq.view", "طلب عرض أسعار"),
    "supplier_offer": ("supplier", "purchases.rfq.view", "تأكيد بيانات عرض المورد"),
    "supplier_award": ("supplier", "purchases.rfq.view", "بيان اعتماد مورد"),
    "customer_statement": ("customer", "reports.view", "كشف حساب عميل"),
    "supplier_statement": ("supplier", "reports.view", "كشف حساب مورد"),
    "customer_receipt": ("customer", "receipts.post", "سند قبض"),
    "installment_receipt": ("customer", "installments.manage", "إيصال تحصيل قسط"),
    "sale_return": ("customer", "sales.return", "مرتجع بيع"),
    "purchase_return": ("supplier", "purchases.post", "مرتجع شراء"),
    "installment_schedule": ("customer", "installments.manage", "جدول أقساط"),
    "installment_reminder": ("customer", "installments.manage", "تذكير بقسط"),
    "supplier_payment": ("supplier", "treasury.manage", "سند سداد مورد"),
}


@dataclass(frozen=True)
class Ref:
    kind: str
    id: int
    revision: int | None = None
    supplier: int | None = None
    start: str = ""
    end: str = ""
    row_no: int | None = None


@dataclass(frozen=True)
class Preview:
    ref: Ref
    party_kind: str
    party_id: int
    name: str
    recipient: str
    number: str
    label: str
    document: object
    shop: shop.Shop
    logo_digest: str
    config: object

    def templates(self):
        values = dict(document=self.label, number=self.number, recipient=self.name, shop=self.shop.name)
        return render_template(self.config.subject, values), render_template(self.config.body, values)


def _id(value):
    if type(value) is not int or value <= 0:
        raise EmailError("هوية المستند غير صالحة")
    return value


def _one(con, sql, args):
    row = con.execute(sql, args).fetchone()
    if row is None:
        raise EmailError("المستند غير موجود")
    return row


def _logo_digest(identity):
    path = identity.logo_path if identity.show_logo else None
    if path is None:
        return ""
    try:
        with Path(path).open("rb") as stream:
            digest = sha256()
            while chunk := stream.read(65536):
                digest.update(chunk)
            return digest.hexdigest()
    except OSError as error:
        raise EmailError("تعذر قراءة شعار المحل") from error


def _table(key, title, subtitle, headers, kinds, rows):
    return reports.Table(key, title, subtitle, tuple(headers), tuple(kinds), tuple(rows))


def _purchase(con, identity):
    inv = purchase_view.get_invoice(con, identity)
    if inv.returned:
        raise EmailError("للفاتورة مرتجعات؛ اختر بيان المرتجع أو كشف حساب المورد")
    # No FIFO, allocated economic cost, deductible VAT or internal notes.
    payable, = _one(con, "SELECT coalesce(sum(l.credit-l.debit),0) FROM purchase_invoices p "
                    "JOIN journal_entries e ON e.id=p.journal_entry_id AND e.status='posted' "
                    "JOIN journal_lines l ON l.entry_id=e.id AND l.account_code='2110' WHERE p.id=?", (identity,))
    if payable != inv.total or not inv.lines:
        raise EmailError("قيمة الفاتورة لا تطابق القيد المرحّل")
    rows = [("line", (ln.item_name, ln.dot or "", str(ln.qty), ln.unit_cost, ln.line_discount))
            for ln in inv.lines]
    rows += [("total", ("إجمالي الأصناف قبل الخصم", "", "", None, sum(ln.line_total for ln in inv.lines))),
             ("total", ("خصم الأصناف", "", "", None, sum(ln.line_discount for ln in inv.lines))),
             ("total", ("خصم الفاتورة", "", "", None, inv.invoice_discount)),
             ("total", ("الشحن المثبت", "", "", None, inv.freight_amount)),
             ("total", ("ضريبة الفاتورة", "", "", None, inv.tax_total)),
             ("grand", ("إجمالي المستند المرحّل", "", "", None, payable))]
    table = _table("email_purchase", f"بيان فاتورة شراء {inv.number}",
                   f"{inv.supplier_name} · مرجع المورد {inv.supplier_invoice_no} · {inv.invoice_date}"
                   f" · الاستلام {inv.received_date} · "
                   + ("الأسعار شاملة الضريبة" if inv.prices_tax_inclusive else "الأسعار غير شاملة الضريبة")
                   + " · ليس فاتورة ضريبية صادرة من المحل",
                   ("الصنف / البيان", "DOT", "الكمية", "سعر الوحدة", "المبلغ / الخصم"),
                   (reports.TEXT, reports.CODE, reports.CODE, reports.MONEY, reports.MONEY), rows)
    return inv.supplier_id, inv.number, table


def _offer(con, by, ref):
    quote = supplier_offers.get_offer(con, by, ref.id)
    if quote["id"] != ref.revision or quote["state"] != "offered" or quote["expires"] < date.today().isoformat():
        raise EmailError("العرض غير حالي أو منتهي أو مسحوب")
    # Deliberate external projection: original quoted fields, not availability or comparison results.
    rows = [("line", (detail["item"]["name"], line.dot or "", str(line.available_qty),
                      line.unit_price, line.tax_rate_bp))
            for line, detail in zip(quote["lines"], quote["line_details"], strict=True)]
    rows = [("line", (name, dot, qty, price, "" if rate is None else f"{rate // 100}.{rate % 100:02d}%"))
            for _, (name, dot, qty, price, rate) in rows]
    number = f"عرض {ref.id} / {quote['revision_no']}"
    table = _table("email_supplier_offer", f"تأكيد بيانات {number}",
                   f"{quote['supplier_name']} · مرجع {quote['reference']} · {quote['issued']} حتى {quote['expires']}"
                   " · للتأكد من بيانات الأصناف والأسعار الأولية فقط؛ ليس قبولًا أو طلب شراء",
                   ("الصنف", "DOT", "الكمية المعروضة", "سعر الوحدة (ج.م)", "نسبة الضريبة"),
                   (reports.TEXT, reports.CODE, reports.CODE, reports.MONEY, reports.TEXT), rows)
    return quote["supplier_id"], number, table


def _award(con, ref):
    basket = rfq_purchase._basket(con, ref.id, ref.revision)
    quote = _one(con, "SELECT supplier_reference,revision_no FROM supplier_quote_revisions WHERE id=?",
                 (ref.revision,))
    rows = []
    for snapshot, encoded, qty, payable, received, cancelled in con.execute(
            "SELECT q.item_snapshot,q.data_json,a.qty,a.payable,"
            "coalesce((SELECT sum(p.qty) FROM purchase_rfq_links k JOIN purchase_lines p "
            "ON p.id=k.purchase_line_id WHERE k.award_line_id=a.id),0),"
            "coalesce((SELECT sum(c.qty) FROM rfq_award_cancellations c WHERE c.award_line_id=a.id),0) "
            "FROM rfq_award_lines a JOIN supplier_quote_lines q ON q.id=a.quote_line_id "
            "WHERE a.award_id=? AND q.quote_revision_id=? ORDER BY a.id", (ref.id, ref.revision)):
        rows.append(("line", (json.loads(snapshot)["name"], decode_line(encoded).dot or "",
                             str(qty), str(received), str(cancelled), str(qty-received-cancelled), payable)))
    if not rows or sum(row[1][-1] for row in rows) != basket["price"].payable:
        raise EmailError("بيان الاعتماد لا يطابق السلة المحفوظة")
    table = _table("email_award", f"بيان اعتماد مورد {ref.id}",
                   f"مرجع المورد {quote[0]} · إصدار {quote[1]} · بيان تاريخي للكميات الأصلية وليس مديونية جديدة",
                   ("الصنف", "DOT", "المعتمد", "المستلم", "الملغى", "المتبقي", "المستحق الأصلي"),
                   (reports.TEXT, reports.CODE, reports.CODE, reports.CODE, reports.CODE, reports.CODE, reports.MONEY),
                   rows)
    return basket["supplier_id"], f"{ref.id}-R{ref.revision}", table


def _schedule(con, identity, row_no=None):
    cid, = _one(con, "SELECT customer_id FROM installment_contracts WHERE id=?", (identity,))
    view = installment_view.collection_view(con, identity)
    selected = view.rows if row_no is None else tuple(r for r in view.rows if r.no == row_no and r.remaining > 0)
    if not selected:
        raise EmailError("القسط غير موجود أو مسدد بالكامل")
    rows = [("line", (str(r.no), r.due_date, r.amount, r.paid, r.remaining, r.status)) for r in selected]
    if row_no is None:
        rows.append(("grand", ("", "", sum(r.amount for r in selected), view.paid_total, view.remaining_total, "")))
    title = f"جدول أقساط {view.number}" if row_no is None else f"تذكير بالقسط {row_no} — {view.number}"
    table = _table("email_installments", title,
                   f"{view.customer_name} · فاتورة {view.sale_number} · حتى {date.today().isoformat()}",
                   ("القسط", "الاستحقاق", "المبلغ", "المسدد", "المتبقي", "الحالة"),
                   (reports.CODE, reports.DATE, reports.MONEY, reports.MONEY, reports.MONEY, reports.TEXT), rows)
    return cid, view.number if row_no is None else f"{view.number}-{row_no}", table


def _payment(con, identity):
    supplier, name, number, day, amount = _one(con, "SELECT m.supplier_id,s.name,m.number,m.movement_date,m.amount "
        "FROM treasury_movements m JOIN suppliers s ON s.id=m.supplier_id WHERE m.id=? AND m.kind='supplier_payment' "
        "AND NOT EXISTS(SELECT 1 FROM treasury_movements r WHERE r.reverses_id=m.id)", (identity,))
    table = _table("email_supplier_payment", f"سند سداد مورد {number}", f"{name} · التاريخ {day}",
                   ("البيان", "المبلغ (ج.م)"), (reports.TEXT, reports.MONEY),
                   (("grand", ("المبلغ المسدد", amount)),))
    return supplier, number, table


def _document(con, by, ref, party_kind):
    kind, identity = ref.kind, ref.id
    if kind == "sale":
        cid, = _one(con, "SELECT customer_id FROM sales WHERE id=?", (identity,))
        doc = sale_view.get_sale(con, identity)
        if doc.returned:
            raise EmailError("للفاتورة مرتجعات؛ اختر مستند المرتجع")
        return cid, doc.number, doc
    if kind == "sale_quote":
        doc = sale_quotes.get_quote(con, by, identity)
        if (doc["revision_id"] != ref.revision or doc["location"] != "active" or doc["expired"]
                or doc["state"] not in ("draft", "sent", "accepted")):
            raise EmailError("تغير إصدار العرض أو لم يعد صالحًا للمشاركة")
        return doc["customer_id"], f"{doc['number']}-R{doc['revision_no']}", doc
    if kind == "purchase_request":
        from morv.infra import purchase_requests
        request = purchase_requests.get(con, by, identity)
        if request.revision_id != ref.revision:
            raise EmailError("تغير إصدار الطلب؛ أعد فتحه")
        purchase_requests.recipient_name(con, request, ref.supplier)
        return ref.supplier, f"{request.number}-R{request.revision_no}", request
    if kind == "supplier_rfq":
        request = rfq.get_request(con, by, identity)
        if (request["revision_id"] != ref.revision or request["state"] != "open"
                or request["expires"] < date.today().isoformat() or ref.supplier not in request["supplier_ids"]):
            raise EmailError("تغير الطلب أو انتهى أو المورد غير مدعو إليه")
        return ref.supplier, f"{request['number']}-R{request['revision_no']}", rfq_documents.request_table(
            con, by, identity, revision_id=ref.revision)
    if kind == "supplier_offer":
        return _offer(con, by, ref)
    if kind == "supplier_award":
        return _award(con, ref)
    if kind == "purchase_invoice":
        return _purchase(con, identity)
    if kind in ("installment_schedule", "installment_reminder"):
        return _schedule(con, identity, ref.row_no)
    if kind == "supplier_payment":
        return _payment(con, identity)
    if kind in ("customer_receipt", "installment_receipt"):
        doc = whatsapp_receipts._document(con, kind, identity)
        return doc.customer_id, doc.number, doc
    if kind in ("sale_return", "purchase_return"):
        doc = whatsapp_returns._document(con, kind, identity)
        return doc.party_id, doc.number, doc
    # This path is only reached for the two statement kinds in KINDS.
    name, _ = email_contacts.current_recipient(con, by, party_kind, identity)
    start, end, _, _, table = statement_document.build(con, party_kind, identity, name, ref.start, ref.end)
    return identity, f"{start}_{end}", table


def prepare(con, by, ref):
    if not isinstance(ref, Ref) or ref.kind not in KINDS:
        raise EmailError("نوع المستند غير مدعوم")
    _id(ref.id)
    if ref.kind in ("sale_quote", "supplier_rfq", "supplier_offer", "supplier_award", "purchase_request"):
        _id(ref.revision)
    elif ref.revision is not None:
        raise EmailError("إصدار غير صالح لهذا المستند")
    if ref.kind in ("supplier_rfq", "purchase_request"):
        _id(ref.supplier)
    elif ref.supplier is not None:
        raise EmailError("لا يمكن تغيير مستلم المستند")
    if ref.kind not in ("customer_statement", "supplier_statement") and (ref.start or ref.end):
        raise EmailError("فترة غير صالحة لهذا المستند")
    if ref.kind == "installment_reminder":
        _id(ref.row_no)
    elif ref.row_no is not None:
        raise EmailError("رقم قسط غير صالح لهذا المستند")
    party_kind, permission, label = KINDS[ref.kind]
    try:
        with nullcontext() if con.in_transaction else read_snapshot(con):
            users.require(con, by, "email.communicate", EmailError)
            users.require(con, by, permission, EmailError)
            config = email_config.load(con)
            if not config.enabled:
                raise EmailError("البريد الإلكتروني غير مفعّل")
            cid, number, document = _document(con, by, ref, party_kind)
            _id(cid)
            name, recipient = email_contacts.current_recipient(con, by, party_kind, cid)
            identity = shop.load(con)
            if not identity.name.strip():
                raise EmailError("أكمل اسم المحل قبل إرسال المستند")
            return Preview(ref, party_kind, cid, name, recipient, number, label, document, identity,
                           _logo_digest(identity), config)
    except (LookupError, WhatsAppError, ValueError) as error:
        if isinstance(error, EmailError):
            raise
        raise EmailError(str(error)) from error


def _recent(con, sql, args, kind):
    return [(Ref(kind, rid), f"{KINDS[kind][2]} · {number}") for rid, number in con.execute(sql, args)]


def choices(con, by, scope, identity):
    """List one selected record's eligible document identities; no cross-party search."""
    _id(identity)
    today = date.today()
    start, end = today.replace(day=1).isoformat(), today.isoformat()
    with read_snapshot(con):
        users.require(con, by, "email.communicate", EmailError)
        if not email_config.load(con).enabled:
            return ()
        candidates = []
        if scope == "sale":
            if users.has_permission(con, by, "sales.post"):
                candidates.append((Ref("sale", identity), "فاتورة البيع"))
            if users.has_permission(con, by, "sales.return"):
                candidates += _recent(con, "SELECT id,number FROM sale_returns WHERE sale_id=? "
                                      "ORDER BY id DESC LIMIT 100", (identity,), "sale_return")
        elif scope == "sale_quote":
            users.require(con, by, "sales.quote.view", EmailError)
            q = sale_quotes.get_quote(con, by, identity)
            candidates.append((Ref(scope, identity, q["revision_id"]), q["number"]))
        elif scope == "purchase_request":
            from morv.infra import purchase_requests
            request = purchase_requests.get(con, by, identity)
            for supplier, _ in purchase_requests.recipients(con, request):
                try:
                    name, recipient = email_contacts.current_recipient(con, by, "supplier", supplier)
                except EmailError:
                    continue
                candidates.append((Ref(scope, identity, request.revision_id, supplier), f"{name} · {recipient}"))
        elif scope == "supplier_rfq":
            users.require(con, by, "purchases.rfq.view", EmailError)
            request = rfq.get_request(con, by, identity)
            for supplier in request["supplier_ids"]:
                try:
                    name, recipient = email_contacts.current_recipient(con, by, "supplier", supplier)
                except EmailError:
                    continue
                candidates.append((Ref(scope, identity, request["revision_id"], supplier), f"{name} · {recipient}"))
        elif scope == "supplier_offer":
            users.require(con, by, "purchases.rfq.view", EmailError)
            q = supplier_offers.get_offer(con, by, identity)
            candidates.append((Ref(scope, identity, q["id"]), KINDS[scope][2]))
        elif scope == "supplier_award":
            users.require(con, by, "purchases.rfq.view", EmailError)
            candidates.extend((Ref(scope, identity, revision=qid), f"{name} · {reference} · إصدار {revision}")
                              for qid, name, _offer, revision, reference in rfq_documents.award_sources(con, by, identity))
        elif scope == "purchase_invoice":
            users.require(con, by, "purchases.post", EmailError)
            candidates.append((Ref(scope, identity), KINDS[scope][2]))
            candidates += _recent(con, "SELECT DISTINCT r.id,r.number FROM purchase_returns r "
                "JOIN purchase_return_lines l ON l.return_id=r.id JOIN purchase_lines p ON p.id=l.purchase_line_id "
                "WHERE p.invoice_id=? AND r.kind='return' ORDER BY r.id DESC LIMIT 100", (identity,), "purchase_return")
        elif scope in ("customer", "supplier"):
            email_contacts.current_recipient(con, by, scope, identity)
            if users.has_permission(con, by, "reports.view"):
                kind = f"{scope}_statement"
                candidates.append((Ref(kind, identity, start=start, end=end), KINDS[kind][2]))
            if scope == "customer" and users.has_permission(con, by, "receipts.post"):
                candidates += _recent(con, "SELECT id,number FROM customer_receipts WHERE customer_id=? AND kind='receipt' "
                                      "ORDER BY id DESC LIMIT 100", (identity,), "customer_receipt")
            if scope == "supplier" and users.has_permission(con, by, "treasury.manage"):
                candidates += _recent(con, "SELECT id,number FROM treasury_movements WHERE supplier_id=? "
                                      "AND kind='supplier_payment' ORDER BY id DESC LIMIT 100",
                                      (identity,), "supplier_payment")
        elif scope == "installment_schedule":
            users.require(con, by, "installments.manage", EmailError)
            candidates.append((Ref(scope, identity), KINDS[scope][2]))
            view = installment_view.collection_view(con, identity)
            candidates.extend((Ref("installment_reminder", identity, row_no=row.no), f"تذكير بالقسط {row.no}")
                              for row in view.rows if row.remaining > 0)
            candidates += _recent(con, "SELECT id,number FROM installment_payments WHERE contract_id=? "
                                  "ORDER BY id DESC LIMIT 100", (identity,), "installment_receipt")
        else:
            raise EmailError("نوع المستند غير مدعوم")
        eligible = []
        for ref, title in candidates:
            try:
                prepare(con, by, ref)
            except EmailError:
                continue
            eligible.append((ref, title))
        return tuple(eligible)
