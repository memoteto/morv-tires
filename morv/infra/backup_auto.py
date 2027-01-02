"""Work-time backup: an encrypted copy after 10 operations or 5 minutes when something changed."""
from datetime import datetime

from morv.infra import backup, settings
from morv.infra.logs import log

OPS_LIMIT = 10            # Posted operations (ledger entries) since the newest copy of any kind
INTERVAL_SECONDS = 300    # Since the last successful copy of any kind, counted only when something changed
_TS = "%Y-%m-%d %H:%M:%S"


def _since(text: str, now: datetime) -> float | None:
    """Seconds since a stored time; None when it is missing, unreadable or ahead of the clock."""
    try:
        then = datetime.strptime(text, _TS)
    except (TypeError, ValueError):
        return None
    seconds = (now - then).total_seconds()
    return seconds if seconds >= 0 else None


def due(con, now: datetime | None = None) -> str | None:
    """Why a copy is due now: 'baseline' (no position yet), 'ops' or 'time'; None when none is. Reads only."""
    if not backup.is_encryption_ready(con):
        return None
    now = now or datetime.now()
    held = backup.split_mark(settings.get(con, backup.AUTO_MARK, ""))
    failed = _since(settings.get(con, backup.AUTO_ATTEMPT, ""), now) if settings.get(con, backup.AUTO_ERROR, "") else None
    if held is None:
        return None if failed is not None and failed < INTERVAL_SECONDS else "baseline"
    current = backup.split_mark(backup.change_mark(con)) or held
    ops = current[0] - held[0]
    if ops <= 0 and current[1] <= held[1] and current[2] == held[2]:
        # Nothing changed: no copy, however long it has been, unless the newest copy is missing or damaged
        if backup.local_copy_state(con)[0] != "danger" or (failed is not None and failed < INTERVAL_SECONDS):
            return None
        return "time"
    if failed is not None and failed < INTERVAL_SECONDS:
        return None                                              # A failed try waits out the interval
    if ops >= OPS_LIMIT:
        return "ops"
    quiet = _since(settings.get(con, "backup.last_ok_at", ""), now)
    return "time" if quiet is None or quiet >= INTERVAL_SECONDS else None


def record_failure(con, error: str, now: datetime | None = None) -> list[str]:
    """Keeps a failed try in the data (time and reason), apart from the last good copy."""
    now = now or datetime.now()
    stamp = now.strftime(_TS)
    backup._put_backup_status(con, backup.AUTO_ATTEMPT, stamp)
    backup._put_backup_status(con, backup.AUTO_ERROR_AT, stamp)
    backup._put_backup_status(con, backup.AUTO_ERROR, error)
    log.warning("النسخة التلقائية أثناء العمل فشلت: %s", error)
    return [f"فشلت النسخة التلقائية: {error}"]


def run_if_due(con, username: str | None = None, now: datetime | None = None, cancel=None) -> list[str]:
    """Takes the copy when due and records the outcome; a failure is kept in plain words, never as success.

    The first run after an upgrade (no position yet) takes a real, verified copy: the position is recorded
    only by a copy that was written and read back, never merely because the position was read.
    """
    reason = due(con, now)
    if reason is None:
        return []
    when = now or datetime.now()
    try:
        result = backup.create_auto_backup(con, username, cancel)
    except backup.BackupCancelled:
        return []                              # Stopped on purpose; nothing is a failure and nothing was published
    except backup.BackupError as e:
        if str(e) == backup.AUTO_BUSY:
            return []                          # Another copy is running; the next tick looks again
        return record_failure(con, str(e), when)
    backup._put_backup_status(con, backup.AUTO_ATTEMPT, when.strftime(_TS))
    names = {"ops": "بعد 10 عمليات ترحيل في دفتر الأستاذ", "time": "بعد 5 دقائق", "baseline": "نقطة البداية بعد التحديث"}
    lines = [f"نسخة تلقائية أثناء العمل ({names[reason]})"]
    lines.extend(f"حُذفت نسخة تلقائية قديمة {p.name}" for p in backup.prune_auto())
    log.info("%s: %s", lines[0], result.path.name)
    return lines
