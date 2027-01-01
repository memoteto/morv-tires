"""Store reusable installment clauses and encode immutable contract snapshots."""
import json
import re
from dataclasses import dataclass

from morv.infra import settings, shop, users
from morv.infra.db.connection import transaction
from morv.infra.db.migrator import current_version

SCHEMA_VERSION = 72
KEY = "installment.clauses"
DEFAULT_TITLE = "شروط العقد"


class ClauseError(ValueError):
    pass


def supported(con):
    return current_version(con) >= SCHEMA_VERSION


def clause_text(text):
    return re.sub(r"^\s*[0-9٠-٩]+[.)،:-]\s+", "", text, count=1)


def validate(values):
    if not isinstance(values, (tuple, list)) or any(not isinstance(v, str) for v in values):
        raise ClauseError("بنود العقد غير صالحة")
    cleaned = tuple(v.strip() for v in values)
    if any(not v for v in cleaned):
        raise ClauseError("لا يمكن حفظ بند فارغ")
    return cleaned


@dataclass(frozen=True)
class ClauseSet:
    title: str = DEFAULT_TITLE
    clauses: tuple[str, ...] = ()

    def __post_init__(self):
        if not isinstance(self.title, str) or not self.title.strip():
            raise ClauseError("عنوان شروط العقد مطلوب")
        object.__setattr__(self, "title", self.title.strip())
        object.__setattr__(self, "clauses", validate(self.clauses))


def encode(values):
    if not isinstance(values, ClauseSet):
        raise ClauseError("شروط العقد غير صالحة")
    return json.dumps({"title": values.title, "clauses": values.clauses}, ensure_ascii=False)


def encode_contract(values, identity):
    """Extend the immutable contract JSON; settings retain the clause-only format."""
    data = json.loads(encode(values))
    data["seller"] = shop.identity_snapshot(identity)
    return json.dumps(data, ensure_ascii=False)


def decode_seller(raw):
    if raw is None:
        return None
    data = json.loads(raw)
    if not isinstance(data, dict) or "seller" not in data:
        return None
    identity = data["seller"]
    if not shop.valid_identity_snapshot(identity):
        raise ClauseError("هوية البائع المحفوظة غير صالحة")
    return identity


def decode(raw):
    if raw is None:
        return None
    try:
        data = json.loads(raw)
        if isinstance(data, list):
            return ClauseSet(clauses=tuple(data))
        if isinstance(data, dict) and set(data) in ({"title", "clauses"}, {"title", "clauses", "seller"}):
            decode_seller(raw)
            return ClauseSet(data["title"], data["clauses"])
        raise ClauseError("صيغة شروط العقد غير صالحة")
    except (TypeError, ValueError) as error:
        raise ClauseError("تعذر قراءة شروط العقد المحفوظة") from error


def load(con):
    return decode(settings.get(con, KEY, "[]"))


def save(con, by, values):
    with transaction(con):
        users.require(con, by, "settings.edit", ClauseError)
        if not supported(con):
            raise ClauseError("يلزم ترقية قاعدة البيانات لحفظ شروط العقد")
        encoded = encode(values)
        old = load(con)
        if old != values:
            settings.put(con, KEY, encoded)
            users.audit(con, by, "installment.clauses.save", "settings",
                        detail=json.dumps({"before": json.loads(encode(old)), "after": json.loads(encoded)},
                                          ensure_ascii=False))
    return values
