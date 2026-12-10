"""Store reusable installment clauses and encode immutable contract snapshots."""
import json

from morv.infra import settings, users
from morv.infra.db.connection import transaction
from morv.infra.db.migrator import current_version

SCHEMA_VERSION = 72
KEY = "installment.clauses"


class ClauseError(ValueError):
    pass


def supported(con):
    return current_version(con) >= SCHEMA_VERSION


def validate(values):
    if not isinstance(values, (tuple, list)) or any(not isinstance(v, str) for v in values):
        raise ClauseError("بنود العقد غير صالحة")
    cleaned = tuple(v.strip() for v in values)
    if any(not v for v in cleaned):
        raise ClauseError("لا يمكن حفظ بند فارغ")
    return cleaned


def encode(values):
    return json.dumps(validate(values), ensure_ascii=False)


def decode(raw):
    if raw is None:
        return None
    try:
        return validate(json.loads(raw))
    except (TypeError, ValueError) as error:
        raise ClauseError("تعذر قراءة شروط العقد المحفوظة") from error


def load(con):
    return decode(settings.get(con, KEY, "[]"))


def save(con, by, values):
    with transaction(con):
        users.require(con, by, "settings.edit", ClauseError)
        if not supported(con):
            raise ClauseError("يلزم ترقية قاعدة البيانات لحفظ شروط العقد")
        new = validate(values)
        old = load(con)
        if old != new:
            settings.put(con, KEY, encode(new))
            users.audit(con, by, "installment.clauses.save", "settings",
                        detail=json.dumps({"before": old, "after": new}, ensure_ascii=False))
    return new
