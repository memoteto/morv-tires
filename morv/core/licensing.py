"""Verify owner-signed, device-bound trial and permanent Morv Tires licenses."""
import base64
import binascii
import json
import re
from dataclasses import dataclass

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from morv import APP_ID

_PREFIX = "MORV1"
_MAX_TOKEN = 4096
_MAX_TIME = 253402300799
_FIELDS = frozenset(("product", "id", "device", "kind", "starts_at", "expires_at"))


class LicenseError(ValueError):
    pass


def _timestamp(value) -> bool:
    return type(value) is int and 0 <= value <= _MAX_TIME


def _hex(value, length: int) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{%d}" % length, value) is not None


@dataclass(frozen=True, slots=True)
class License:
    id: str
    device: str
    kind: str
    starts_at: int
    expires_at: int | None

    def state_at(self, now: int) -> str:
        if not _timestamp(now):
            raise LicenseError("وقت التحقق غير صالح")
        if now < self.starts_at:
            return "not_started"
        if self.expires_at is not None and now >= self.expires_at:
            return "expired"
        return "active"


def _decode(part: str) -> bytes:
    if re.fullmatch(r"[A-Za-z0-9_-]+", part) is None:
        raise LicenseError("صيغة الترخيص غير صالحة")
    try:
        raw = base64.b64decode(part + "=" * (-len(part) % 4), altchars=b"-_", validate=True)
    except (binascii.Error, ValueError) as e:
        raise LicenseError("صيغة الترخيص غير صالحة") from e
    if base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=") != part:
        raise LicenseError("صيغة الترخيص غير صالحة")
    return raw


def verify_token(token: str, trusted_public_key: bytes, device: str) -> License:
    """Verify against a caller-supplied trusted key, never a key supplied by the license itself."""
    if not isinstance(token, str) or len(token) > _MAX_TOKEN:
        raise LicenseError("صيغة الترخيص غير صالحة")
    parts = token.split(".")
    if len(parts) != 3 or parts[0] != _PREFIX:
        raise LicenseError("صيغة الترخيص غير صالحة")
    raw, signature = _decode(parts[1]), _decode(parts[2])
    try:
        key = Ed25519PublicKey.from_public_bytes(trusted_public_key)
        key.verify(signature, (_PREFIX + "." + parts[1]).encode("ascii"))
    except (InvalidSignature, ValueError, TypeError) as e:
        raise LicenseError("توقيع الترخيص غير صالح") from e
    try:
        payload = json.loads(raw)
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                               allow_nan=False).encode("ascii")
    except (ValueError, UnicodeError, RecursionError) as e:
        raise LicenseError("بيانات الترخيص غير صالحة") from e
    if not isinstance(payload, dict) or payload.keys() != _FIELDS or canonical != raw:
        raise LicenseError("بيانات الترخيص غير صالحة")
    if payload["product"] != APP_ID or not _hex(payload["id"], 32) or not _hex(payload["device"], 64):
        raise LicenseError("بيانات الترخيص غير صالحة")
    if not _hex(device, 64) or payload["device"] != device:
        raise LicenseError("الترخيص مخصص لجهاز آخر")
    kind, start, end = payload["kind"], payload["starts_at"], payload["expires_at"]
    if not _timestamp(start):
        raise LicenseError("تاريخ بدء الترخيص غير صالح")
    if kind == "trial":
        if not _timestamp(end) or end <= start or (end - start) % 86400:
            raise LicenseError("مدة التجربة غير صالحة")
    elif kind == "permanent":
        if end is not None:
            raise LicenseError("الترخيص الدائم لا يحمل تاريخ انتهاء")
    else:
        raise LicenseError("نوع الترخيص غير صالح")
    return License(payload["id"], device, kind, start, end)
