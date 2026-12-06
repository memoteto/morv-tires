"""Read one party's authorized WhatsApp and email attempts without storing additional data."""
import json
import sqlite3
from contextlib import nullcontext
from dataclasses import dataclass

from morv.core.email_policy import EmailError, host_name
from morv.infra import email_delivery, email_documents, users, whatsapp_history
from morv.infra.db.connection import read_snapshot


@dataclass(frozen=True)
class Contact:
    id: int
    at: str
    user_id: int
    username: str
    kind: str
    reference: str
    destination: str
    status: str
    confirmed_at: str | None
    channel: str


def _email_kinds(con, by, party_kind):
    permissions = users.permissions(con, by) if by is not None else set()
    return tuple(kind for kind, (party, permission, _) in email_documents.KINDS.items()
                 if party == party_kind and permission in permissions and "email.communicate" in permissions)


def channels(con, by, party_kind):
    return tuple(channel for channel, kinds in (
        ("whatsapp", whatsapp_history._kinds(con, by, party_kind)),
        ("email", _email_kinds(con, by, party_kind))) if kinds)


def can_view(con, by, party_kind):
    return bool(channels(con, by, party_kind))


def history(con, by, party_kind, party_id, *, channel="all", offset=0, limit=100):
    if (party_kind not in ("customer", "supplier") or type(party_id) is not int or party_id <= 0
            or channel not in ("all", "whatsapp", "email") or type(offset) is not int or offset < 0
            or type(limit) is not int or not 1 <= limit <= 100):
        raise EmailError("مرجع سجل التواصل غير صالح")
    try:
        with nullcontext() if con.in_transaction else read_snapshot(con):
            return _history(con, by, party_kind, party_id, channel, offset, limit)
    except (sqlite3.Error, KeyError, TypeError, ValueError) as error:
        if isinstance(error, EmailError):
            raise
        raise EmailError("تعذر قراءة سجل التواصل") from error


def _history(con, by, party_kind, party_id, channel, offset, limit):
    wa = whatsapp_history._kinds(con, by, party_kind) if channel != "email" else ()
    email = _email_kinds(con, by, party_kind) if channel != "whatsapp" else ()
    if not (wa or email):
        raise EmailError("لا تملك صلاحية الاطلاع على سجل التواصل")
    clauses, args = [], []
    if wa:
        marks = ",".join("?" for _ in wa)
        clauses.append(f"(entity=? AND entity_id=? AND action IN ({marks}))")
        args.extend((party_kind, str(party_id), *(whatsapp_history._PREFIX + kind for kind in wa)))
    if email:
        marks = ",".join("?" for _ in email)
        # Historical email attempts identify their party in JSON, not in entity_id.
        safe = "CASE WHEN json_valid(detail) THEN detail ELSE '{}' END"
        clauses.append("(action='email.send.begin' AND entity='email.delivery' "
                       f"AND json_extract({safe},'$.party_kind')=? "
                       f"AND json_type({safe},'$.party_id')='integer' "
                       f"AND json_extract({safe},'$.party_id')=? "
                       f"AND json_extract({safe},'$.kind') IN ({marks}))")
        args.extend((party_kind, party_id, *email))
    attempts = con.execute(
        "SELECT id,at,user_id,username,action,detail FROM audit_log WHERE "
        + " OR ".join(clauses) + " ORDER BY id DESC LIMIT ? OFFSET ?",
        (*args, limit, offset)).fetchall()
    wa_rows = whatsapp_history._contacts(con, [row for row in attempts if row[4] != "email.send.begin"])
    result = {row.id: Contact(row.id, row.at, row.user_id, row.username, row.kind, row.reference,
                             row.phone_suffix, row.status, row.confirmed_at, "whatsapp") for row in wa_rows}
    email_rows = [row for row in attempts if row[4] == "email.send.begin"]
    if email_rows:
        result.update(_email_contacts(con, email_rows))
    return tuple(result[row[0]] for row in attempts)


def _email_contacts(con, attempts):
    marks = ",".join("?" for _ in attempts)
    outcomes = {}
    for identity, detail in con.execute(
            "SELECT entity_id,detail FROM audit_log WHERE entity='email.attempt' "
            f"AND action='email.send.result' AND entity_id IN ({marks}) ORDER BY id",
            tuple(str(row[0]) for row in attempts)):
        outcomes[identity] = (detail,)
    result = {}
    for identity, at, user_id, username, _action, detail in attempts:
        data = json.loads(detail)
        reference, domain = data["reference"], data["domain"]
        if not isinstance(reference, str) or host_name(domain) != domain:
            raise EmailError("بيانات سجل البريد غير صالحة")
        status = email_delivery.attempt_status(detail, outcomes.get(str(identity)))
        result[identity] = Contact(identity, at, user_id, username, data["kind"], reference,
                                   domain, status, None, "email")
    return result
