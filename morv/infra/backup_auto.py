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
    if held is None:
        return "baseline"
    entry, audited = backup.split_mark(backup.change_mark(con)) or held
    ops = entry - held[0]
    if ops <= 0 and audited <= held[1]:
        return None                                              # Nothing changed: no copy, however long it has been
    failed = _since(settings.get(con, backup.AUTO_ATTEMPT, ""), now) if settings.get(con, backup.AUTO_ERROR, "") else None
    if failed is not None and failed < INTERVAL_SECONDS:
        return None                                              # A failed try waits out the interval
    if ops >= OPS_LIMIT:
        return "ops"
    quiet = _since(settings.get(con, "backup.last_ok_at", ""), now)
    return "time" if quiet is None or quiet >= INTERVAL_SECONDS else None


def run_if_due(con, username: str | None = None, now: datetime | None = None) -> list[str]:
    """Takes the copy when due and records the outcome; a failure is kept in plain words, never as success."""
    reason = due(con, now)
    if reason is None:
        return []
    if reason == "baseline":                  # The startup and closing copies cover what came before
        backup._put_backup_status(con, backup.AUTO_MARK, backup.change_mark(con))
        return []
    try:
        result = backup.create_auto_backup(con, username)
    except backup.BackupError as e:
        if str(e) == backup.AUTO_BUSY:
            return []                          # Another copy is running; the next tick looks again
        backup._put_backup_status(con, backup.AUTO_ATTEMPT, (now or datetime.now()).strftime(_TS))
        backup._put_backup_status(con, backup.AUTO_ERROR, str(e))
        log.warning("النسخة التلقائية أثناء العمل فشلت: %s", e)
        return [f"فشلت النسخة التلقائية: {e}"]
    backup._put_backup_status(con, backup.AUTO_ERROR, "")
    backup._put_backup_status(con, backup.AUTO_ATTEMPT, (now or datetime.now()).strftime(_TS))
    lines = [f"نسخة تلقائية أثناء العمل ({'بعد 10 عمليات' if reason == 'ops' else 'بعد 5 دقائق'})"]
    lines.extend(f"حُذفت نسخة تلقائية قديمة {p.name}" for p in backup.prune_auto())
    log.info("%s: %s", lines[0], result.path.name)
    return lines
