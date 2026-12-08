"""Bounded portable device requests and signed license files for offline transfer."""
import os
import re
from pathlib import Path

from morv.core.licensing import LicenseError

DEVICE_SUFFIX = ".morvdevice"
LICENSE_SUFFIX = ".morvlicense"
_LIMIT = 4096
_DEVICE = re.compile(r"[0-9a-f]{64}")
_TOKEN = re.compile(r"MORV1\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+")


def _validate(value: str, suffix: str) -> str:
    pattern = {DEVICE_SUFFIX: _DEVICE, LICENSE_SUFFIX: _TOKEN}[suffix]
    if not isinstance(value, str) or len(value) > _LIMIT or not pattern.fullmatch(value):
        raise LicenseError("محتوى ملف التفعيل غير صالح")
    return value


def _read(path, suffix: str) -> str:
    source = Path(path)
    if source.suffix.lower() != suffix or not source.is_file():
        raise LicenseError("اختر ملفًا صالحًا من النوع المطلوب")
    with source.open("rb") as stream:
        raw = stream.read(_LIMIT + 3)
    if len(raw) > _LIMIT + 2:
        raise LicenseError("حجم ملف التفعيل أكبر من المسموح")
    try:
        value = raw.decode("ascii").removesuffix("\n").removesuffix("\r")
    except UnicodeError as error:
        raise LicenseError("ترميز ملف التفعيل غير صالح") from error
    return _validate(value, suffix)


def _write(path, value: str, suffix: str) -> Path:
    raw = (_validate(value, suffix) + "\n").encode("ascii")
    target = Path(path)
    if not target.suffix:
        target = target.with_suffix(suffix)
    if target.suffix.lower() != suffix:
        raise LicenseError("امتداد الملف غير صحيح")
    try:
        stream = target.open("xb")
    except FileExistsError as error:
        raise LicenseError("الملف موجود بالفعل؛ اختر اسمًا آخر") from error
    try:
        with stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    return target


def read_device(path) -> str:
    return _read(path, DEVICE_SUFFIX)


def write_device(path, device: str) -> Path:
    return _write(path, device, DEVICE_SUFFIX)


def read_license(path) -> str:
    return _read(path, LICENSE_SUFFIX)


def write_license(path, token: str) -> Path:
    return _write(path, token, LICENSE_SUFFIX)
