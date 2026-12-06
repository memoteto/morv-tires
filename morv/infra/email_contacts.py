"""Update address-bound consent with the party transaction and invalidate restored grants."""
from morv.core.email_policy import EmailError, address
from morv.infra.users import audit, require


_TABLES = {"customer": "customers", "supplier": "suppliers"}


def row_values(row):
    # Historical migration fixtures can still read parties before the feature exists.
    return (row["email"], bool(row["email_ok"])) if "email" in row.keys() else (None, None)


def apply(con, by, kind, party_id, email, consent, *, expected=None, creating=False, confirmed=False):
    if email is None and consent is None:
        return
    if not con.in_transaction:
        raise EmailError("حفظ البريد يجب أن يكون ضمن معاملة بيانات الطرف")
    table = _TABLES[kind]
    old = con.execute(f"SELECT email,email_ok FROM {table} WHERE id=?", (party_id,)).fetchone()
    if old is None:
        raise EmailError("المستلم غير موجود")
    before = (old[0], bool(old[1]))
    new = before[0] if email is None else address(email)
    if consent is not None and type(consent) is not bool:
        raise EmailError("موافقة البريد غير صالحة")
    allowed = (before[1] if new == before[0] else False) if consent is None else consent
    if allowed and not creating and (new != before[0] or not before[1]) and confirmed is not True:
        raise EmailError("أكد موافقة المستلم على عنوان البريد الحالي")
    if allowed and not new:
        raise EmailError("أدخل البريد قبل تأكيد الموافقة")
    after = (new, allowed)
    if not creating and expected is not None and before != expected:
        raise EmailError("تغير البريد أو الموافقة؛ أعد فتح البطاقة")
    if after == before:
        return
    if not creating and expected is None:
        raise EmailError("أعد فتح البطاقة قبل تغيير البريد أو الموافقة")
    con.execute(f"UPDATE {table} SET email=?,email_ok=? WHERE id=?", (new, int(allowed), party_id))
    detail = "تغيير عنوان البريد" if new != before[0] else "تغيير موافقة البريد"
    detail += " · موافقة مؤكدة" if allowed else " · الإرسال غير مسموح"
    audit(con, by, "email.contact.change", kind, party_id, detail)


def current_recipient(con, by, kind, party_id):
    require(con, by, "email.communicate", EmailError)
    if not con.in_transaction:
        raise EmailError("تحقق من المستلم ضمن لقطة المستند")
    if kind not in _TABLES or type(party_id) is not int or party_id <= 0:
        raise EmailError("هوية المستلم غير صالحة")
    table = _TABLES[kind]
    row = con.execute(f"SELECT name,email,email_ok,active FROM {table} WHERE id=?", (party_id,)).fetchone()
    if row is None or not row[3] or not row[2]:
        raise EmailError("المستلم غير متاح أو لا توجد موافقة بريد سارية")
    return row[0], address(row[1], required=True)


def revoke_restored(con):
    if not con.in_transaction:
        raise EmailError("إبطال الموافقات يتطلب معاملة")
    count = sum(con.execute(f"UPDATE {table} SET email_ok=0 WHERE email_ok=1").rowcount
                for table in _TABLES.values())
    if count:
        audit(con, None, "email.consent.restore", detail=f"عدد الموافقات التي أُبطلت: {count}")
    return count
