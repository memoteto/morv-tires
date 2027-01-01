"""Read posted return settlements without exposing internal inventory valuation."""
from contextlib import nullcontext
from dataclasses import dataclass

from morv.core.money import fmt
from morv.core.whatsapp import WhatsAppError
from morv.core.whatsapp_policy import configured_message, require_enabled
from morv.infra import items, old_goods, shop, users, whatsapp, whatsapp_consents
from morv.infra.db.connection import read_snapshot
from morv.infra.whatsapp_receipts import METHOD_LABELS

KINDS = {"sale_return": ("customer", "sales.return"), "purchase_return": ("supplier", "purchases.post")}


@dataclass(frozen=True)
class ReturnItem:
    name: str
    quantity: int
    invoice: str
    tax: int
    value: int | None = None
    dot: str = ""


@dataclass(frozen=True)
class ReturnDocument:
    kind: str
    id: int
    number: str
    party_id: int
    party_name: str
    day: str
    amount: int
    tax: int
    items: tuple[ReturnItem, ...]
    invoice: str = ""
    credit_reduced: int = 0
    contract: str = ""
    markup: int = 0
    installments_cancelled: int = 0
    refunds: tuple[tuple[str, int], ...] = ()
    credit_note: str = ""
    state: str = ""
    old_goods_handling: str = ""
    old_goods_value: int = 0


@dataclass(frozen=True)
class ReturnRecipient:
    party_id: int
    name: str
    phones: tuple[str, ...]


@dataclass(frozen=True)
class ReturnPreview:
    document: ReturnDocument
    phone: str
    shop: shop.Shop
    message: str


def _authorize(con, by, kind):
    if type(kind) is not str or kind not in KINDS:
        raise WhatsAppError("نوع المرتجع غير صالح")
    whatsapp.require_communication(con, by, KINDS[kind][1])
    config = whatsapp.load(con)
    require_enabled(config, kind)
    return config


def _identity(value):
    if type(value) is not int or value <= 0:
        raise WhatsAppError("هوية المستند غير صالحة")


def _sale_document(con, document_id, *, historical=False):
    row = con.execute(
        "SELECT r.id,r.number,coalesce(c.id,0),coalesce(c.name,'عميل نقدي'),"
        "r.return_date,r.total,r.tax_total,s.number,r.refund_method,r.credit_part "
        "FROM sale_returns r JOIN sales s ON s.id=r.sale_id LEFT JOIN customers c ON c.id=s.customer_id "
        "WHERE r.id=? AND (? OR c.active=1)", (document_id, historical)).fetchone()
    if not row:
        raise WhatsAppError("مرتجع البيع غير موجود أو لا يخص عميلًا مسجلًا ونشطًا")
    identity, number, party_id, name, day, total, tax, invoice, method, credit = row
    lines = tuple(ReturnItem(*r) for r in con.execute(
        f"SELECT {items.name_sql(con, 'sale_return_lines', 'l', 'i')},l.qty,s.number,l.tax_amount,l.value "
        "FROM sale_return_lines l JOIN sale_lines sl ON sl.id=l.sale_line_id "
        "JOIN items i ON i.id=sl.item_id JOIN sales s ON s.id=sl.sale_id "
        "WHERE l.return_id=? ORDER BY l.line_no", (document_id,)))
    if not lines or sum(line.value for line in lines) != total or sum(line.tax for line in lines) != tax:
        raise WhatsAppError("تفاصيل مرتجع البيع لا تطابق المستند المرحّل")
    contract, markup, cancelled, refunds = "", 0, 0, ()
    old_handling, old_value = "", 0
    if method == "installment":
        adjustment = con.execute(
            "SELECT c.number,a.principal,a.markup,a.refunded,a.receivable_reduced "
            "FROM installment_return_adjustments a JOIN installment_contracts c ON c.id=a.contract_id "
            "WHERE a.return_id=?", (document_id,)).fetchone()
        if adjustment is None:
            raise WhatsAppError("تسوية مرتجع التقسيط غير موجودة")
        contract, principal, markup, refunded, cancelled = adjustment
        refunds = tuple(con.execute(
            "SELECT method,amount FROM installment_return_refunds WHERE return_id=? ORDER BY method",
            (document_id,)))
        if (principal != total or credit or total + markup != refunded + cancelled
                or sum(amount for _, amount in refunds) != refunded):
            raise WhatsAppError("تسوية مرتجع التقسيط لا تطابق المستند")
    else:
        # Migration 0025 retains zero in historical credit-only rows.
        credit = total if method == "credit" else credit
        if not 0 <= credit <= total:
            raise WhatsAppError("تسوية مرتجع البيع غير صالحة")
        held = con.execute("SELECT handling, value FROM sale_return_trade_ins WHERE return_id=?",
                           (document_id,)).fetchone() if old_goods.enabled(con) else None
        old_handling, old_value = held or ("", 0)
        # Returning the old item itself means that part of the total goes back as goods, not money.
        money = total - credit - (old_value if old_handling == "item" else 0)
        if money < 0:
            raise WhatsAppError("تسوية مرتجع البيع غير صالحة")
        if money:
            refunds = ((method, money),)
    if any(method not in METHOD_LABELS or amount <= 0 for method, amount in refunds):
        raise WhatsAppError("وسيلة رد مبلغ المرتجع غير صالحة")
    return ReturnDocument("sale_return", identity, number, party_id, name, day, total, tax, lines,
                          invoice, credit, contract, markup, cancelled, refunds,
                          old_goods_handling=old_handling, old_goods_value=old_value)


def _purchase_document(con, document_id, *, historical=False):
    row = con.execute(
        "SELECT r.id,r.number,s.id,s.name,r.return_date,r.settlement_amount,r.tax_total,r.credit_note_ref,"
        "r.kind,EXISTS(SELECT 1 FROM purchase_returns x WHERE x.reverses_id=r.id) "
        "FROM purchase_returns r JOIN suppliers s ON s.id=r.supplier_id "
        "WHERE r.id=? AND (? OR (s.active=1 AND r.kind='return' "
        "AND NOT EXISTS(SELECT 1 FROM purchase_returns x WHERE x.reverses_id=r.id)))",
        (document_id, historical)).fetchone()
    if not row:
        raise WhatsAppError("مرتجع المشتريات غير موجود أو معكوس أو المورد موقوف")
    identity, number, party_id, name, day, amount, tax, credit_note, kind, reversed_ = row
    lines = tuple(ReturnItem(*r) for r in con.execute(
        f"SELECT {items.name_sql(con, 'purchase_return_lines', 'l', 'i')},l.qty,"
        "coalesce(nullif(p.supplier_invoice_no,''),p.number),l.tax_amount,NULL,coalesce(pl.dot,'') "
        "FROM purchase_return_lines l JOIN purchase_lines pl ON pl.id=l.purchase_line_id "
        "JOIN purchase_invoices p ON p.id=pl.invoice_id JOIN items i ON i.id=pl.item_id "
        "WHERE l.return_id=? ORDER BY l.line_no", (document_id,)))
    if not lines or sum(line.tax for line in lines) != tax:
        raise WhatsAppError("تفاصيل ضريبة مرتجع المشتريات لا تطابق المستند المرحّل")
    # No book cost, deductible VAT or internal settlement difference in the external snapshot.
    state = ("مستند عكس" if kind == "reversal" else "معكوس" if reversed_ else "")
    return ReturnDocument("purchase_return", identity, number, party_id, name, day, amount, tax, lines,
                          credit_note=credit_note, state=state)


def _document(con, kind, document_id):
    _identity(document_id)
    if kind == "sale_return":
        return _sale_document(con, document_id)
    return _purchase_document(con, document_id)


def local_document(con, by, kind, document_id, *, sale_id=None):
    if kind not in KINDS:
        raise ValueError("نوع المرتجع غير صالح")
    with nullcontext() if con.in_transaction else read_snapshot(con):
        users.require(con, by, KINDS[kind][1], ValueError)
        try:
            _identity(document_id)
            if sale_id is not None and (kind != "sale_return" or not con.execute(
                    "SELECT 1 FROM sale_returns WHERE id=? AND sale_id=?", (document_id, sale_id)).fetchone()):
                raise ValueError("المرتجع لا يخص الفاتورة المحددة")
            reader = _sale_document if kind == "sale_return" else _purchase_document
            return reader(con, document_id, historical=True)
        except WhatsAppError as error:
            raise ValueError(str(error)) from error


@dataclass(frozen=True)
class SaleReturnRow:
    id: int
    number: str
    day: str
    amount: int
    party_id: int
    kind: str = "sale_return"


def local_sale_returns(con, by, sale_id, *, offset=0, limit=100):
    with nullcontext() if con.in_transaction else read_snapshot(con):
        users.require(con, by, "sales.return", ValueError)
        if (type(sale_id) is not int or sale_id <= 0 or type(offset) is not int
                or offset < 0 or type(limit) is not int or not 1 <= limit <= 100):
            raise ValueError("مرجع سجل المرتجعات غير صالح")
        return tuple(SaleReturnRow(*row) for row in con.execute(
            "SELECT r.id,r.number,r.return_date,r.total,coalesce(s.customer_id,0) "
            "FROM sale_returns r JOIN sales s ON s.id=r.sale_id WHERE r.sale_id=? "
            "ORDER BY r.id DESC LIMIT ? OFFSET ?", (sale_id, limit, offset)))


def settlement_details(doc):
    if doc.kind == "purchase_return":
        return (("مبلغ تسوية المورد", doc.amount),)
    details = [("إجمالي مرتجع البيع", doc.amount)]
    details.extend((f"مبلغ مردود — {METHOD_LABELS[method]}", amount) for method, amount in doc.refunds)
    if doc.old_goods_handling == "item":
        details.append(("رد القديم بعينه بقيمته", doc.old_goods_value))
    elif doc.old_goods_handling == "value":
        details.append(("منها قيمة القديم (يبقى القديم لدى المحل)", doc.old_goods_value))
    if doc.credit_reduced:
        details.append(("تخفيض مديونية العميل", doc.credit_reduced))
    if doc.contract:
        details.extend((("الفوائد الملغاة", doc.markup), ("مديونية الأقساط الملغاة", doc.installments_cancelled)))
    return tuple(details)


def _recipient(con, doc):
    phones = whatsapp_consents.consented_phones(con, KINDS[doc.kind][0], doc.party_id, doc.kind)
    if not phones:
        raise WhatsAppError("لا توجد موافقة واتساب سارية لهذا النوع من المرتجعات")
    return ReturnRecipient(doc.party_id, doc.party_name, phones)


def return_recipient(con, by, kind, document_id):
    with read_snapshot(con):
        _authorize(con, by, kind)
        return _recipient(con, _document(con, kind, document_id))


def prepare_return_preview(con, by, kind, document_id, party_id, selected_phone):
    with nullcontext() if con.in_transaction else read_snapshot(con):
        config = _authorize(con, by, kind)
        doc = _document(con, kind, document_id)
        if type(party_id) is not int or party_id != doc.party_id:
            raise WhatsAppError("المرتجع لا يخص المستلم المحدد")
        phone = whatsapp_consents.require_current(con, KINDS[kind][0], party_id, kind, selected_phone)
        identity = shop.load(con)
        values = {"رقم_المرتجع": doc.number, "التاريخ": doc.day,
                  "ضريبة_المرتجع": fmt(doc.tax), "اسم_المحل": identity.name,
                  "رقم_التواصل": identity.whatsapp or identity.phone}
        if kind == "sale_return":
            values.update({"اسم_العميل": doc.party_name, "رقم_الفاتورة": doc.invoice,
                           "إجمالي_المرتجع": fmt(doc.amount),
                           "تفاصيل_التسوية": "\n".join(f"{label}: {fmt(amount)} جنيه"
                                                        for label, amount in settlement_details(doc))})
        else:
            values.update({"اسم_المورد": doc.party_name, "مبلغ_التسوية": fmt(doc.amount)})
        return ReturnPreview(doc, phone, identity, configured_message(config, kind, values))


def sale_return_documents(con, by, sale_id, *, offset=0, limit=100):
    _identity(sale_id)
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 100:
        raise WhatsAppError("مرجع سجل المرتجعات غير صالح")
    with read_snapshot(con):
        _authorize(con, by, "sale_return")
        party = con.execute("SELECT c.id FROM sales s JOIN customers c ON c.id=s.customer_id "
                            "WHERE s.id=? AND c.active=1", (sale_id,)).fetchone()
        if not party or not whatsapp_consents.consented_phones(con, "customer", party[0], "sale_return"):
            raise WhatsAppError("لا توجد موافقة سارية للعميل على مرتجعات البيع")
        ids = con.execute("SELECT id FROM sale_returns WHERE sale_id=? ORDER BY id DESC LIMIT ? OFFSET ?",
                          (sale_id, limit, offset)).fetchall()
        return tuple(_sale_document(con, rid) for (rid,) in ids)
