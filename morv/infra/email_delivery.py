"""Record an email attempt before SMTP, with live reauthorization and no automatic retry."""
import json
import re
import sqlite3
from contextlib import closing
from dataclasses import asdict, dataclass
from hashlib import sha256
from uuid import uuid4

from morv.core.email_policy import EmailError
from morv.infra import email_config, email_credentials, email_documents, email_transport, users
from morv.infra.db.connection import db_path, open_db, read_snapshot, require_connection_write, transaction
from morv.infra.license_state import trial_data_dir


_PROCESS = uuid4().hex
# Attempts whose result could not be written; they must not stay pending for the life of the process.
_UNRECORDED: set[int] = set()
_STATUSES = ("accepted", "rejected", "not_sent", "unknown")


@dataclass(frozen=True)
class Previous:
    id: int
    status: str


@dataclass(frozen=True)
class Result:
    attempt_id: int
    status: str


def _key(preview):
    # A new message body, PDF timestamp or template must not silently bypass duplicate protection.
    reference = asdict(preview.ref)
    # Preserve the existing audit/deduplication key for previously supported references.
    if reference.get("account_scope") is None:
        reference.pop("account_scope", None)
    if reference.get("report_scope") is None:
        reference.pop("report_scope", None)
    body = json.dumps([reference, preview.party_kind, preview.party_id, preview.recipient],
                      ensure_ascii=False, sort_keys=True)
    return sha256(body.encode("utf-8")).hexdigest()


def filename(preview):
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", preview.number)[:70].strip("_") or str(preview.ref.id)
    return f"{preview.ref.kind}-{safe}.pdf"


def attachment_filename(preview):
    # Keep the staging filename ASCII; MIME carries a separate human-readable name.
    number = re.sub(r"[^A-Za-z0-9_-]", "_", preview.number)[:60].strip("_") or str(preview.ref.id)
    label = email_documents.KINDS[preview.ref.kind][2]
    return f"{label} {number}.pdf"


def previous(con, preview):
    row = con.execute("SELECT id,detail FROM audit_log WHERE action='email.send.begin' "
                      "AND entity='email.delivery' AND entity_id=? ORDER BY id DESC LIMIT 1",
                      (_key(preview),)).fetchone()
    if row is None:
        return None
    result = con.execute("SELECT detail FROM audit_log WHERE action='email.send.result' "
                         "AND entity='email.attempt' AND entity_id=? ORDER BY id DESC LIMIT 1",
                         (str(row[0]),)).fetchone()
    status = attempt_status(row[1], result)
    return Previous(row[0], "unknown" if status == "pending" and row[0] in _UNRECORDED else status)


def attempt_status(intent_detail, result):
    try:
        if result is not None:
            status = json.loads(result[0])["status"]
            return status if status in _STATUSES else "unknown"
        return "pending" if json.loads(intent_detail)["process"] == _PROCESS else "unknown"
    except (ValueError, KeyError, TypeError):
        return "unknown"


def _review(con, by, expected, credential_token=None):
    if email_documents.prepare(con, by, expected.ref) != expected:
        raise EmailError("تغيرت بيانات المستند أو المستلم أو الحساب؛ أعد فتح المعاينة")
    if credential_token is not None and email_config.credential_token(con) != credential_token:
        raise EmailError(email_credentials.CHANGED)


def begin(con, by, expected, pdf, message_id, *, prior, confirmed, credential_token=None):
    with transaction(con):
        _review(con, by, expected, credential_token)
        current = previous(con, expected)
        if current != prior:
            raise EmailError("تغير سجل الإرسال؛ أعد فتح المعاينة")
        if current and current.status == "pending":
            raise EmailError("توجد محاولة إرسال قائمة؛ لا يمكن تكرارها")
        if current and current.status in ("accepted", "unknown") and confirmed is not True:
            raise EmailError("راجع نتيجة المحاولة السابقة وأكد إعادة الإرسال صراحة")
        detail = json.dumps(dict(
            kind=expected.ref.kind, reference=expected.number, party_kind=expected.party_kind,
            party_id=expected.party_id, domain=expected.recipient.rsplit("@", 1)[1],
            process=_PROCESS, pdf_sha256=sha256(pdf).hexdigest(), message_id=message_id), ensure_ascii=False)
        users.audit(con, by, "email.send.begin", "email.delivery", _key(expected), detail)
        return con.execute("SELECT last_insert_rowid()").fetchone()[0]


def finish(con, by, attempt_id, status):
    if status not in _STATUSES:
        raise EmailError("نتيجة إرسال غير صالحة")
    with transaction(con):
        row = con.execute("SELECT user_id,detail FROM audit_log WHERE id=? AND action='email.send.begin'",
                          (attempt_id,)).fetchone()
        if row is None or by is None or row[0] != by.id:
            raise EmailError("محاولة البريد غير موجودة أو لا تخص المستخدم")
        result = con.execute("SELECT detail FROM audit_log WHERE action='email.send.result' "
                             "AND entity='email.attempt' AND entity_id=?", (str(attempt_id),)).fetchone()
        if result:
            if json.loads(result[0])["status"] != status:
                raise EmailError("سُجلت نتيجة مختلفة لهذه المحاولة")
            return
        detail = json.loads(row[1])
        users.audit(con, by, "email.send.result", "email.attempt", attempt_id,
                    json.dumps(dict(status=status, kind=detail["kind"], reference=detail["reference"],
                                    domain=detail["domain"]), ensure_ascii=False))


def send(con, by, expected, subject, body, pdf, password, *, prior, confirmed=False, credential_token=None):
    from pathlib import Path
    if Path(db_path(con)).resolve().parent == trial_data_dir().resolve():
        raise EmailError("لا يُرسل البريد من مساحة البيانات الوهمية")
    if not isinstance(expected, email_documents.Preview):
        raise EmailError("معاينة المستند غير صالحة")
    if not isinstance(password, str) or not password or len(password) > 4096:
        raise EmailError("أدخل كلمة مرور تطبيق البريد")
    if not isinstance(pdf, bytes):
        raise EmailError("يلزم إرفاق المستند المعتمد بصيغة PDF")
    message_id = f"<{uuid4().hex}@{expected.config.sender.rsplit('@', 1)[1]}>"
    # Validate MIME before the durable intent; no SMTP or DB write occurs here.
    email_transport.prepare_message(expected.config, expected.recipient, subject, body,
                                    pdf=pdf, filename=attachment_filename(expected), message_id=message_id)
    try:
        attempt = begin(con, by, expected, pdf, message_id, prior=prior, confirmed=confirmed,
                        credential_token=credential_token)
    except sqlite3.Error as error:
        raise EmailError("تعذر تسجيل محاولة البريد؛ لم يُطلب الإرسال") from error

    def authorize():
        require_connection_write(con)
        with read_snapshot(con):
            _review(con, by, expected, credential_token)

    try:
        status = email_transport.deliver(expected.config, password, expected.recipient, subject, body,
                                         pdf=pdf, filename=attachment_filename(expected), message_id=message_id,
                                         authorize=authorize)
    except Exception:
        # An unexpected failure after intent must never be presented as proof of non-delivery.
        status = "unknown"
    try:
        finish(con, by, attempt, status)
    except (sqlite3.Error, ValueError) as error:
        _UNRECORDED.add(attempt)
        raise EmailError("تعذر حفظ نتيجة الإرسال؛ تحقق من الخادم ولا تكرر المحاولة") from error
    return Result(attempt, status)


def send_from_worker(reader, by, expected, subject, body, pdf, password, *, prior, confirmed=False):
    # The existing worker owns a read-only connection; a separate writer lives in this thread only.
    path = db_path(reader)
    if not path:
        return send(reader, by, expected, subject, body, pdf, password, prior=prior, confirmed=confirmed)
    with closing(open_db(path)) as con:
        return send(con, by, expected, subject, body, pdf, password, prior=prior, confirmed=confirmed)


def send_saved_from_worker(reader, by, expected, subject, body, pdf, *, prior, confirmed=False):
    # Return None only before a durable intent if the secure store cannot supply a password.
    path = db_path(reader)
    if not path:
        return None
    with closing(open_db(path)) as con:
        try:
            password, token = email_credentials.password_for_send(con, by, expected)
        except email_credentials.CredentialUnavailable:
            return None
        return send(con, by, expected, subject, body, pdf, password, prior=prior,
                    confirmed=confirmed, credential_token=token)
