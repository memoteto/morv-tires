"""Direct-method cash flow from posted entries: actual receipts and payments per document category."""
import sqlite3
from dataclasses import dataclass

from morv.core import cash_flow_rules as rules
from morv.core.money import fmt

UNCLASSIFIED = "unclassified"
SOURCE_NAMES = {"sale": "بيع", "old_goods_sale": "بيع قديم", "sale_return": "مرتجع بيع", "purchase_invoice": "فاتورة شراء",
                "purchase_return": "مرتجع شراء", "customer_receipt": "سند قبض", "customer_deposit": "عربون",
                "installment_contract": "عقد تقسيط", "installment_payment": "تحصيل قسط",
                "installment_payment_reversal": "عكس تحصيل قسط", "old_goods_sale_reversal": "عكس بيع قديم",
                "treasury_movement": "حركة خزينة", "cash_closing": "إقفال صندوق", "safe_count": "جرد خزنة",
                "opening_balance": "أرصدة افتتاحية", "profit_distribution": "توزيع أرباح",
                "personal_funding": "مستحقات المسؤولين"}


def source_name(source: str) -> str:
    """Unknown sources keep their Latin id inside bidi isolates so it cannot scramble the Arabic line."""
    return SOURCE_NAMES.get(source) or f"مصدر غير معروف \u2066{source}\u2069"


_MARKS = ",".join("?" * len(rules.CASH_ACCOUNTS))


@dataclass(frozen=True)
class Flow:
    key: str
    receipts: int
    payments: int


@dataclass(frozen=True)
class Statement:
    start: str
    end: str
    opening: int
    closing: int
    flows: tuple[Flow, ...]                 # classified categories in catalogue order
    unclassified: tuple[tuple[str, int, int, int], ...]     # (source, entries, receipts, payments)
    adjustment: int                          # cash brought in by opening balances: not a cash flow
    difference: int                          # ledger change minus everything shown; 0 when it ties
    warnings: tuple[str, ...]


def _cash_balance(con: sqlite3.Connection, day: str, before: bool = False) -> int:
    """Cash balance up to day inclusive, or strictly before it; no date arithmetic so 0001-01-01 is safe."""
    return con.execute(
        "SELECT coalesce(sum(l.debit) - sum(l.credit), 0) FROM journal_lines l JOIN journal_entries e "
        f"ON e.id = l.entry_id WHERE e.status = 'posted' AND e.entry_date {'<' if before else '<='} ? "
        f"AND l.account_code IN ({_MARKS})",
        (day, *rules.CASH_ACCOUNTS)).fetchone()[0]


def _effective_kinds(con: sqlite3.Connection) -> dict[tuple[str, int], str]:
    """Kind of each movement document, a reversal taking the kind of the document it reverses."""
    kinds = {}
    for source, table in (("treasury_movement", "treasury_movements"), ("customer_deposit", "customer_deposits")):
        for doc_id, kind in con.execute(
                f"SELECT t.id, CASE WHEN t.kind = 'reversal' THEN o.kind ELSE t.kind END FROM {table} t "
                f"LEFT JOIN {table} o ON o.id = t.reverses_id"):
            kinds[(source, doc_id)] = kind
    return kinds


def _entries(con: sqlite3.Connection, start: str, end: str):
    return con.execute(
        "SELECT e.source_type, e.source_id, "
        f"coalesce(sum(CASE WHEN l.account_code IN ({_MARKS}) THEN l.debit END), 0) AS received, "
        f"coalesce(sum(CASE WHEN l.account_code IN ({_MARKS}) THEN l.credit END), 0) AS paid, "
        f"group_concat(DISTINCT CASE WHEN l.account_code NOT IN ({_MARKS}) THEN l.account_code END) "
        "FROM journal_entries e JOIN journal_lines l ON l.entry_id = e.id "
        "WHERE e.status = 'posted' AND e.entry_date BETWEEN ? AND ? GROUP BY e.id HAVING received > 0 OR paid > 0",
        (*rules.CASH_ACCOUNTS, *rules.CASH_ACCOUNTS, *rules.CASH_ACCOUNTS, start, end)).fetchall()


def build(con: sqlite3.Connection, start: str, end: str) -> Statement:
    """Receipts and payments are the real cash lines of each entry; nothing is derived from counter lines."""
    kinds = _effective_kinds(con)
    totals: dict[str, list[int]] = {}
    odd: dict[str, list[int]] = {}
    custody, adjustment = False, 0
    for source, source_id, received, paid, others_text in _entries(con, start, end):
        others = frozenset((others_text or "").split(",")) - {""}
        key = rules.classify(source, kinds.get((source, source_id)), others, bool(received and paid))
        if key == rules.INTERNAL:
            continue
        if key == rules.ADJUSTMENT:
            adjustment += received - paid
            continue
        if key is None:
            custody = custody or rules.CUSTODY in others
            bucket = odd.setdefault(source, [0, 0, 0])
            bucket[0] += 1
            bucket[1] += received
            bucket[2] += paid
            continue
        bucket = totals.setdefault(key, [0, 0])
        bucket[0] += received
        bucket[1] += paid
    flows = tuple(Flow(k, *totals[k]) for k in rules.CATEGORIES if k in totals)
    unclassified = tuple((s, *v) for s, v in sorted(odd.items()))
    opening, closing = _cash_balance(con, start, before=True), _cash_balance(con, end)
    shown = (sum(f.receipts - f.payments for f in flows) + sum(r - p for _s, _n, r, p in unclassified) + adjustment)
    warnings = [f"{source_name(s)}: {n} قيد نقدي غير مصنف بثقة (مقبوض {fmt(r)}، مدفوع {fmt(p)})؛ راجعه"
                for s, n, r, p in unclassified]
    if custody:
        warnings.append(f"حركة نقد مع العهد {rules.CUSTODY} وهي خارج تعريف النقد المعتمد؛ تحتاج قرار تصنيف")
    return Statement(start, end, opening, closing, flows, unclassified, adjustment, closing - opening - shown,
                     tuple(warnings))


def table_rows(s: Statement):
    """Rows of (kind, label, receipts, payments, net); every figure is an actual cash movement."""
    rows = [("head", f"تنبيه: {w}", None, None, None) for w in s.warnings]
    if s.difference:
        rows.append(("head", f"تنبيه: لا يطابق الدفتر؛ الفرق {fmt(abs(s.difference))}", None, None, None))
    rows.append(("grand", "النقد وما في حكمه أول الفترة", None, None, s.opening))
    by_key = {f.key: f for f in s.flows}
    total_net = 0
    for activity, title in ((rules.OPERATING, "الأنشطة التشغيلية"), (rules.INVESTING, "الأنشطة الاستثمارية"),
                            (rules.FINANCING, "الأنشطة التمويلية")):
        rows.append(("head", title, None, None, None))
        mine = [by_key[k] for k, (a, _label) in rules.CATEGORIES.items() if a == activity and k in by_key]
        for f in mine:
            rows.append(("line", rules.CATEGORIES[f.key][1], f.receipts, f.payments, f.receipts - f.payments))
        if activity == rules.INVESTING and not mine:
            rows.append(("line", "لا مستند في البرنامج ينشئ تدفقًا استثماريًا", None, None, 0))
        net = sum(f.receipts - f.payments for f in mine)
        total_net += net
        rows.append(("total", f"صافي {title}", sum(f.receipts for f in mine), sum(f.payments for f in mine), net))
    if s.unclassified:
        rows.append(("head", "غير مصنف (يحتاج مراجعة)", None, None, None))
        for source, n, received, paid in s.unclassified:
            rows.append(("line", f"{source_name(source)} ({n})", received, paid, received - paid))
        total_net += sum(r - p for _s, _n, r, p in s.unclassified)
    rows.append(("grand", "صافي التدفق النقدي", None, None, total_net))
    if s.adjustment:
        rows.append(("line", "تسوية أرصدة بدء التشغيل (ليست تدفقًا نقديًا)", None, None, s.adjustment))
    rows.append(("grand", "النقد وما في حكمه آخر الفترة", None, None, s.closing))
    rows.append(("line", "النقد = 1110 و1130 و1210 و1220 و1230؛ العهد 1120 خارج التعريف؛ التحويلات الداخلية مستبعدة", None, None, None))
    rows.append(("line", "الضريبة: السطر يعرض المسدد فعليًا لمصلحة الضرائب فقط؛ المحصّل من العملاء ضمن مقبوضاتهم ولا يُفصل", None, None, None))
    return rows
