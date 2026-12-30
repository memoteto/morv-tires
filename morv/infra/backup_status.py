"""Read-only backup status for the shell indicator, built on the existing backup health evaluation."""
from dataclasses import dataclass

from morv.core.text import ltr
from morv.infra import backup, settings

LEVEL_TEXT = {"ok": "سليم", "warn": "يحتاج إلى مراجعة", "danger": "يوجد خلل"}
UNKNOWN_TEXT = "تعذر التحقق من حالة النسخ الاحتياطي"
ACTION_TEXT = "افتح الإعدادات ثم النسخ الاحتياطي"


@dataclass(frozen=True)
class BackupStatus:
    level: str | None            # ok / warn / danger, or None when the check could not finish
    lines: tuple[str, ...]


def snapshot(con) -> BackupStatus:
    try:
        level, text = backup.health(con)
        last_ok = settings.get(con, "backup.last_ok_at", "")
        off_state, off_text = backup.off_device_state(con)
    except Exception:                      # an unfinished check is unknown, never shown as healthy
        return BackupStatus(None, (UNKNOWN_TEXT,))
    lines = [f"حالة النسخ الاحتياطي: {LEVEL_TEXT[level]}"]
    if last_ok:
        lines.append(f"آخر نسخة مسجّلة: {ltr(last_ok[:16])}")
    lines.append("النسخ الخارجي: النسخة المسجّلة موجودة" if off_state == "ok" else f"النسخ الخارجي: {off_text}")
    try:
        lines.extend(backup.auto_summary(con))
    except Exception:                      # noqa: BLE001 - the extra lines never decide the level
        pass
    if level != "ok":
        shown = settings.get(con, backup.AUTO_ERROR, "")                      # already told by the failed-try line
        if text != off_text and not (shown and shown in text):
            lines.append(f"السبب: {text}")
        lines.append(f"الإجراء المطلوب: {ACTION_TEXT}")
    return BackupStatus(level, tuple(lines))
