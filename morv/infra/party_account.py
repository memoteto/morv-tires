"""Read one party's posted documents without combining independent ledger balances."""
from contextlib import nullcontext
from dataclasses import dataclass

from morv.infra import customer_deposits, customer_receipts, ledger, treasury, users
from morv.infra.db.connection import read_snapshot

LABELS = {
    "sale": "فواتير البيع",
    "sale_return": "مرتجعات البيع",
    "customer_receipt": "سندات القبض",
    "customer_deposit": "العربون",
    "installment_contract": "عقود التقسيط",
    "installment_receipt": "تحصيلات الأقساط",
    "installment_receipt_reversal": "عكس تحصيلات الأقساط",
    "purchase_invoice": "فواتير الشراء",
    "purchase_return": "مرتجعات الشراء",
    "supplier_payment": "سندات السداد",
    "supplier_direct": "السداد المباشر",
    "opening_balance": "الأرصدة الافتتاحية",
}
# Existing customer account access includes receipts/deposits and the 1310 statement.
# New document categories must independently satisfy their original read permissions.
_CUSTOMER = {
    "sale": ("sales.post",),
    "sale_return": ("sales.return",),
    "customer_receipt": (),
    "customer_deposit": (),
    "installment_contract": ("installments.manage",),
    "installment_receipt": ("installments.manage",),
    "installment_receipt_reversal": ("installments.manage",),
    "opening_balance": (),
}
_SUPPLIER = {
    "purchase_invoice": ("purchases.post", "items.cost_view"),
    "purchase_return": ("purchases.post",),
    "supplier_payment": (),
    "supplier_direct": (),
    "opening_balance": (),
}
_PREVIEW = {"customer_receipt": "receipts.post", "customer_deposit": "receipts.post"}

# Columns: source kind, source id, number, business date, document value, variant,
# payment method, linked document reference, reversed flag, has-return flag, details, entry id.
_SQL = {
    "sale": (
        "SELECT 'sale',s.id,s.number,s.sale_date,s.total,'sale',"
        "coalesce((SELECT group_concat(p.method,',') FROM sale_payments p WHERE p.sale_id=s.id),''),"
        "'',0,EXISTS(SELECT 1 FROM sale_returns r WHERE r.sale_id=s.id),coalesce(s.notes,''),s.journal_entry_id "
        "FROM sales s WHERE s.customer_id=:party"
    ),
    "sale_return": (
        "SELECT 'sale_return',r.id,r.number,r.return_date,r.total,'return',r.refund_method,s.number,0,0,r.reason,r.journal_entry_id "
        "FROM sales s JOIN sale_returns r ON r.sale_id=s.id WHERE s.customer_id=:party"
    ),
    "customer_receipt": (
        "SELECT 'customer_receipt',r.id,r.number,r.receipt_date,r.amount,r.kind,r.method,"
        "coalesce(o.number,''),EXISTS(SELECT 1 FROM customer_receipts x WHERE x.reverses_id=r.id),0,"
        "coalesce(r.notes,''),r.journal_entry_id "
        "FROM customer_receipts r LEFT JOIN customer_receipts o ON o.id=r.reverses_id "
        "WHERE r.customer_id=:party"
    ),
    "customer_deposit": (
        "SELECT 'customer_deposit',d.id,d.number,d.doc_date,d.amount,d.kind,coalesce(d.method,''),"
        "coalesce(o.number,''),EXISTS(SELECT 1 FROM customer_deposits x WHERE x.reverses_id=d.id),0,"
        "coalesce(d.notes,''),d.journal_entry_id "
        "FROM customer_deposits d LEFT JOIN customer_deposits o ON o.id=d.reverses_id "
        "WHERE d.customer_id=:party"
    ),
    "installment_contract": (
        "SELECT 'installment_contract',c.id,c.number,c.contract_date,c.contract_total+coalesce(c.tax_amount,0),"
        "'contract',coalesce(c.down_method,''),s.number,0,"
        "EXISTS(SELECT 1 FROM installment_return_adjustments a WHERE a.contract_id=c.id AND a.principal>=c.cash_price),"
        "'',c.journal_entry_id "
        "FROM installment_contracts c JOIN sales s ON s.id=c.sale_id WHERE c.customer_id=:party"
    ),
    "installment_receipt": (
        "SELECT 'installment_receipt',p.id,p.number,p.payment_date,p.amount,'receipt',p.method,c.number,"
        "EXISTS(SELECT 1 FROM installment_payment_reversals x WHERE x.payment_id=p.id),0,'',p.journal_entry_id "
        "FROM installment_contracts c JOIN installment_payments p ON p.contract_id=c.id "
        "WHERE c.customer_id=:party"
    ),
    "installment_receipt_reversal": (
        "SELECT 'installment_receipt_reversal',v.id,v.number,v.reversal_date,p.amount,'reversal',p.method,p.number,0,0,"
        "v.reason,v.journal_entry_id FROM installment_contracts c JOIN installment_payments p ON p.contract_id=c.id "
        "JOIN installment_payment_reversals v ON v.payment_id=p.id WHERE c.customer_id=:party"
    ),
    "purchase_invoice": (
        "SELECT 'purchase_invoice',p.id,p.number,p.invoice_date,p.total,'invoice','',p.supplier_invoice_no,0,"
        "EXISTS(SELECT 1 FROM purchase_lines l JOIN purchase_return_lines rl ON rl.purchase_line_id=l.id "
        "JOIN purchase_returns r ON r.id=rl.return_id WHERE l.invoice_id=p.id AND r.kind='return' "
        "AND NOT EXISTS(SELECT 1 FROM purchase_returns x WHERE x.reverses_id=r.id)),coalesce(p.notes,''),p.journal_entry_id "
        "FROM purchase_invoices p WHERE p.supplier_id=:party"
    ),
    "purchase_return": (
        "SELECT 'purchase_return',r.id,r.number,r.return_date,r.settlement_amount,r.kind,'',"
        "coalesce(o.number,''),EXISTS(SELECT 1 FROM purchase_returns x WHERE x.reverses_id=r.id),0,r.reason,r.journal_entry_id "
        "FROM purchase_returns r LEFT JOIN purchase_returns o ON o.id=r.reverses_id "
        "WHERE r.supplier_id=:party"
    ),
    "supplier_payment": (
        "SELECT 'supplier_payment',m.id,m.number,m.movement_date,m.amount,m.kind,'',"
        "coalesce(o.number,m.reference,''),EXISTS(SELECT 1 FROM treasury_movements x WHERE x.reverses_id=m.id),0,'',m.journal_entry_id "
        "FROM treasury_movements m LEFT JOIN treasury_movements o ON o.id=m.reverses_id "
        "WHERE m.supplier_id=:party AND (m.kind='supplier_payment' OR "
        "(m.kind='reversal' AND o.kind='supplier_payment'))"
    ),
    "supplier_direct": (
        "SELECT 'supplier_direct',p.id,p.number,p.movement_date,p.amount,p.kind,'',"
        "coalesce(o.number,''),EXISTS(SELECT 1 FROM personal_funding_documents x WHERE x.reverses_id=p.id),0,'',p.journal_entry_id "
        "FROM personal_funding_documents p LEFT JOIN personal_funding_documents o ON o.id=p.reverses_id "
        "WHERE p.supplier_id=:party AND (p.kind='supplier_direct' OR "
        "(p.kind='reversal' AND o.kind='supplier_direct'))"
    ),
    "opening_balance": (
        "SELECT 'opening_balance',o.id,o.number,o.opening_date,sum(l.amount),o.kind,'',"
        "coalesce(original.number,''),EXISTS(SELECT 1 FROM opening_balances x WHERE x.reverses_id=o.id),0,'',NULL "
        "FROM opening_balance_lines l JOIN opening_balances o ON o.id=l.opening_id "
        "LEFT JOIN opening_balances original ON original.id=o.reverses_id "
        "WHERE l.{party}_id=:party GROUP BY o.id"
    ),
}


@dataclass(frozen=True)
class Record:
    kind: str
    id: int
    number: str
    day: str
    amount: int
    variant: str
    method: str
    reference: str
    reversed: bool
    returned: bool
    details: str

    @property
    def key(self):
        return self.kind, self.id

    @property
    def label(self):
        if self.kind == "customer_deposit":
            return "عكس عربون" if self.variant == "reversal" else customer_deposits.LABELS[self.variant]
        labels = {
            "sale": "فاتورة بيع", "sale_return": "مرتجع بيع",
            "customer_receipt": "سند قبض", "installment_contract": "عقد تقسيط",
            "installment_receipt": "تحصيل قسط", "installment_receipt_reversal": "تحصيل قسط",
            "purchase_invoice": "فاتورة شراء",
            "purchase_return": "مرتجع شراء", "supplier_payment": "سند سداد",
            "supplier_direct": "سداد مورد مباشر", "opening_balance": "رصيد افتتاحي",
        }
        return ("عكس " if self.variant == "reversal" else "") + labels[self.kind]

    @property
    def state(self):
        if self.variant == "reversal":
            return "مستند عكس"
        if self.reversed:
            return "معكوس"
        if self.returned:
            return "ملغى بمرتجع كامل" if self.kind == "installment_contract" else "له مرتجعات"
        if self.kind == "installment_contract":
            return "معتمد"
        return "مرحّل"

    @property
    def reversible(self):
        return (self.kind in ("customer_receipt", "customer_deposit", "purchase_return", "installment_receipt")
                and self.variant != "reversal" and not self.reversed)


@dataclass(frozen=True)
class AccountPage:
    name: str
    mobile: str
    kinds: tuple
    metrics: tuple
    records: tuple
    has_more: bool


def _access(con, by, party):
    if party not in ("customer", "supplier") or by is None:
        raise ValueError("نوع الحساب أو المستخدم غير صالح")
    fresh = users.get_user(con, by.id)
    if not fresh.active or fresh.must_change_pw:
        raise ValueError("لا تملك صلاحية الاطلاع على الحساب")
    permissions = users.permissions(con, fresh)
    if party == "supplier" and "reports.view" not in permissions:
        raise ValueError("لا تملك صلاحية عرض كشف حساب المورد")
    rules = _CUSTOMER if party == "customer" else _SUPPLIER
    return tuple(kind for kind, required in rules.items()
                 if not required or any(p in permissions for p in required)), permissions


def can_preview(con, by, party, record):
    kinds, permissions = _access(con, by, party)
    return record.kind in kinds and (record.kind not in _PREVIEW or _PREVIEW[record.kind] in permissions)


_DOC_COLUMNS = "kind,id,number,day,amount,variant,method,reference,reversed,returned,details"


def document_sources(party, kinds):
    if party not in ("customer", "supplier"):
        raise ValueError("نوع الحساب غير صالح")
    return ("docs(" + _DOC_COLUMNS + ",entry_id) AS ("
            + " UNION ALL ".join(_SQL[kind].format(party=party) for kind in kinds) + ")")


def _records(con, party, party_id, kinds, *, query="", start="", end="", offset=0, limit=100, key=None,
             keys=(), oldest=False):
    if type(party_id) is not int or party_id <= 0 or type(offset) is not int or offset < 0:
        raise ValueError("مرجع الحساب غير صالح")
    if not 1 <= limit <= 101:
        raise ValueError("حجم الصفحة غير صالح")
    start = ledger.valid_date(start, "تاريخ البداية") if start else ""
    end = ledger.valid_date(end, "تاريخ النهاية") if end else ""
    if start and end and start > end:
        raise ValueError("تاريخ البداية بعد تاريخ النهاية")
    if not kinds:
        return ()
    sql = ("WITH " + document_sources(party, kinds) + " SELECT " + _DOC_COLUMNS
           + " FROM docs WHERE (:start='' OR day>=:start) "
           "AND (:end='' OR day<=:end) AND (:query='' OR instr(lower(number),lower(:query))>0 "
           "OR instr(lower(reference),lower(:query))>0 OR instr(lower(details),lower(:query))>0) "
           "AND (:key_kind='' OR (kind=:key_kind AND id=:key_id)) ")
    params = dict(party=party_id, start=start, end=end, query=query.strip(), offset=offset, limit=limit,
                  key_kind=key[0] if key else "", key_id=key[1] if key else 0)
    if keys:
        if len(keys) > 101:
            raise ValueError("عدد المستندات غير صالح")
        names = []
        for i, (source, identity) in enumerate(keys):
            names.append(f"(:kind{i},:id{i})")
            params.update({f"kind{i}": source, f"id{i}": identity})
        sql += "AND (kind,id) IN (" + ",".join(names) + ") "
    sql += ("ORDER BY day,kind,id LIMIT :limit OFFSET :offset" if oldest else
            "ORDER BY day DESC,kind,id DESC LIMIT :limit OFFSET :offset")
    return tuple(Record(*row) for row in con.execute(sql, params))


def _metrics(con, party, party_id, permissions):
    if party == "supplier":
        return (treasury.supplier_owed(con, party_id),)
    credit = customer_receipts.customer_balance(con, party_id)
    held = customer_receipts.deposit_balance(con, party_id)
    installments = (customer_receipts.installment_balance(con, party_id)
                    if "installments.manage" in permissions else None)
    return credit, installments, held, credit + installments if installments is not None else None


def page(con, by, party, party_id, *, kind="", query="", start="", end="", offset=0, limit=100):
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("حجم الصفحة غير صالح")
    with nullcontext() if con.in_transaction else read_snapshot(con):
        kinds, permissions = _access(con, by, party)
        table = "customers" if party == "customer" else "suppliers"
        head = con.execute(f"SELECT name,coalesce(mobile,'') FROM {table} WHERE id=?", (party_id,)).fetchone()
        if head is None:
            raise LookupError("صاحب الحساب غير موجود")
        selected = kinds if not kind else (kind,) if kind in kinds else ()
        rows = _records(con, party, party_id, selected, query=query, start=start, end=end,
                        offset=offset, limit=limit + 1)
        return AccountPage(*head, kinds, _metrics(con, party, party_id, permissions), rows[:limit], len(rows) > limit)


def record(con, by, party, party_id, key):
    with nullcontext() if con.in_transaction else read_snapshot(con):
        kinds, _ = _access(con, by, party)
        if (not isinstance(key, tuple) or len(key) != 2 or key[0] not in kinds
                or type(key[1]) is not int or key[1] <= 0):
            raise ValueError("هوية المستند أو صلاحية عرضه غير صالحة")
        rows = _records(con, party, party_id, (key[0],), key=key, limit=1)
        if not rows:
            raise ValueError("المستند لا يخص هذا الحساب")
        return rows[0]
