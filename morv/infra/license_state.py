"""Store signed licenses apart from shop data and detect ordinary clock rollback."""
import hashlib
import json
import logging
import os
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from morv.core.licensing import License, LicenseError, verify_token

CLOCK_TOLERANCE = 120
_MAX_STATE = 8192
_MAX_TIME = 253402300799


def _os_identity() -> tuple[str, str]:
    if sys.platform.startswith("win"):
        import winreg
        access = winreg.KEY_READ | winreg.KEY_WOW64_64KEY
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0, access) as key:
            value, _ = winreg.QueryValueEx(key, "MachineGuid")
        return "windows", value
    if sys.platform.startswith("linux"):
        return "linux", Path("/etc/machine-id").read_text(encoding="ascii").strip()
    raise LicenseError("نظام التشغيل غير مدعوم للتحقق من الترخيص")


def device_code() -> str:
    try:
        platform, raw = _os_identity()
        identity = UUID(raw)
        if identity.int == 0:
            raise ValueError("empty machine identity")
    except (OSError, ValueError, TypeError, AttributeError) as e:
        raise LicenseError("تعذّر تحديد رمز الجهاز") from e
    return hashlib.sha256(b"morv_tires_license_device_v1\x00" + platform.encode("ascii") +
                          b"\x00" + identity.bytes).hexdigest()


def state_path() -> Path:
    if sys.platform.startswith("win"):
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / "Morv Tires Licensing" / "activation.json"


def trial_data_dir() -> Path:
    return state_path().parent / "trial-shop"


def _valid_time(value) -> bool:
    return type(value) is int and 0 <= value <= _MAX_TIME


@dataclass(frozen=True, slots=True)
class LicenseStatus:
    license: License
    state: str
    effective_now: int


class LicenseStore:
    """A single process owns this state; the caller must serialize access before integration."""
    def __init__(self, trusted_public_key: bytes, device: str, path: Path,
                 wall_clock=None, monotonic_clock=None):
        self._key = trusted_public_key
        self._device = device
        self._path = path
        self._wall = wall_clock if wall_clock is not None else lambda: time.time_ns() // 1_000_000_000
        self._mono = monotonic_clock if monotonic_clock is not None else time.monotonic_ns
        self._anchor = None
        self._anchor_ns = None
        self._verified_token: str | None = None
        self._verified_license: License | None = None

    @property
    def device(self) -> str:
        return self._device

    def _verify(self, token: str) -> License:
        if self._verified_license is not None and token == self._verified_token:
            return self._verified_license
        verified = verify_token(token, self._key, self._device)
        self._verified_token, self._verified_license = token, verified
        return verified

    def _problem(self, reason, message, error=None):
        if getattr(self, "_last_problem", None) != reason:
            logging.getLogger("morv").warning("activation.json stage=%s reason=%s code=%s", reason, message,
                                              getattr(error, "winerror", None) or getattr(error, "errno", None))
            self._last_problem = reason
        return LicenseError(message)

    def _read(self) -> tuple[str, int, License]:
        try:
            with self._path.open("rb") as source:
                raw = source.read(_MAX_STATE + 1)
        except FileNotFoundError as e:
            raise LicenseError("لا يوجد ترخيص محفوظ") from e
        except PermissionError as e:
            raise self._problem("permission", "صلاحيات النظام لا تسمح بقراءة ملف الترخيص", e) from None
        except OSError as e:
            raise self._problem("read", "تعذّرت قراءة ملف الترخيص", e) from None
        if len(raw) > _MAX_STATE:
            raise self._problem("size", "حجم ملف الترخيص يتجاوز الحد المسموح")
        try:
            data = json.loads(raw)
        except (ValueError, RecursionError):
            raise self._problem("json", "تعذّرت قراءة تنسيق ملف الترخيص") from None
        if not isinstance(data, dict) or data.keys() != {"token", "last_seen"} or not isinstance(data["token"], str):
            raise self._problem("fields", "بيانات ملف الترخيص غير مكتملة أو غير صالحة")
        if not _valid_time(data["last_seen"]):
            raise self._problem("clock", "بيانات توقيت الترخيص غير صالحة")
        try:
            verified = self._verify(data["token"])
        except LicenseError as error:
            # The verifier emits fixed messages. Never log the input, its payload or an exception chain.
            raise self._problem("verification", str(error)) from None
        self._last_problem = None
        return data["token"], data["last_seen"], verified

    def _save(self, token: str, last_seen: int) -> None:
        temporary = None
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            fd, name = tempfile.mkstemp(prefix=".activation-", suffix=".tmp", dir=self._path.parent)
            temporary = Path(name)
            with os.fdopen(fd, "w", encoding="ascii") as out:
                json.dump({"token": token, "last_seen": last_seen}, out, separators=(",", ":"))
                out.flush()
                os.fsync(out.fileno())
            os.replace(temporary, self._path)
            self._write_witness(last_seen)
            if os.name != "nt":
                fd = os.open(self._path.parent, os.O_RDONLY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
        except OSError as e:
            raise self._problem("write", "تعذّر حفظ حالة الترخيص", e) from None
        finally:
            if temporary is not None:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass

    @property
    def _witness(self) -> Path:
        return self._path.with_name("activation.seen")

    def _read_witness(self) -> int:
        try:
            value = int(self._witness.read_text(encoding="ascii").strip())
        except (OSError, ValueError, UnicodeError):
            return 0
        return value if _valid_time(value) else 0

    def _write_witness(self, last_seen: int) -> None:
        # Best effort: a second copy only raises the cost of deleting activation.json to reset the clock floor.
        try:
            fd, name = tempfile.mkstemp(prefix=".seen-", suffix=".tmp", dir=self._witness.parent)   # 0600 like activation.json
            with os.fdopen(fd, "w", encoding="ascii") as out:
                out.write(str(last_seen))
            os.replace(name, self._witness)
        except OSError:
            pass

    def _evaluate(self, license_: License, last_seen: int) -> LicenseStatus:
        wall, tick = self._wall(), self._mono()
        if not _valid_time(wall) or type(tick) is not int or tick < 0:
            raise LicenseError("وقت التحقق غير صالح")
        if self._anchor is None:
            self._anchor, self._anchor_ns = max(wall, last_seen), tick
        if tick < self._anchor_ns:
            raise LicenseError("ساعة التشغيل غير صالحة")
        projected = self._anchor + (tick - self._anchor_ns) // 1_000_000_000
        effective = max(wall, last_seen, projected)
        if not _valid_time(effective):
            raise LicenseError("وقت التحقق غير صالح")
        if effective > projected:
            self._anchor, self._anchor_ns = effective, tick
        if license_.kind == "trial" and wall + CLOCK_TOLERANCE < effective:
            return LicenseStatus(license_, "clock_rollback", effective)
        return LicenseStatus(license_, license_.state_at(effective), effective)

    def activate(self, token: str) -> LicenseStatus:
        license_ = self._verify(token)
        try:
            _, last_seen, previous = self._read()
        except LicenseError as e:
            if not isinstance(e.__cause__, FileNotFoundError):
                raise
            last_seen = 0
            previous = None
        last_seen = max(last_seen, self._read_witness())
        if previous is not None and previous.kind == "permanent" and license_.kind == "trial":
            raise LicenseError("لا يمكن استبدال ترخيص دائم بترخيص تجريبي")
        status = self._evaluate(license_, last_seen)
        if status.state != "active":
            raise LicenseError("الترخيص غير ساري أو ساعة الجهاز تحتاج إلى التصحيح")
        self._save(token, status.effective_now)
        self._verified_token, self._verified_license = token, license_
        return status

    def check(self) -> LicenseStatus:
        token, last_seen, license_ = self._read()
        status = self._evaluate(license_, last_seen)
        if status.effective_now > last_seen:
            self._save(token, status.effective_now)
        return status
