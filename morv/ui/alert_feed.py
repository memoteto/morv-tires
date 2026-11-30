"""One coalesced asynchronous alert snapshot per session, shared by all visible consumers."""
from PySide6.QtCore import QObject, QTimer, Signal

from morv.infra import business_alerts
from morv.infra.db.connection import ClosedDatabase, read_snapshot
from morv.ui.workers import run_async


class AlertFeed(QObject):
    changed = Signal()
    finished = Signal()

    def __init__(self, session, owner):
        super().__init__(owner)
        self.session = session
        self.alerts = ()
        self.error = ""
        self.loaded = False
        self.busy = False
        self._again = False
        self._revision = session.con.total_changes
        self._ticks = 0
        self._cache = {}
        self.timer = QTimer(self, interval=1000)
        self.timer.timeout.connect(self._poll)
        self.timer.start()

    def _poll(self):
        # total_changes is a connection counter, not a database query. No reports
        # run at idle; a minute tick also catches date and external-file changes.
        self._ticks += 1
        try:
            revision = self.session.con.total_changes
        except ClosedDatabase:
            self.timer.stop()
            return
        if revision != self._revision or self._ticks >= 60:
            self._revision = revision
            self._ticks = 0
            self.refresh()

    def refresh(self):
        if self.busy:
            self._again = True
            return
        self.busy = True
        user = self.session.user

        def fetch(con):
            with read_snapshot(con):
                return business_alerts.active(con, user, cache=self._cache)

        def done(alerts, err):
            result = () if err else business_alerts.visible(self.session.con, self.session.user, alerts)
            changed = not self.loaded or self.error != err or self.alerts != result
            self.busy = False
            self.error = err
            self.loaded = True
            # A failed load is unknown, never a false empty-success snapshot.
            self.alerts = result
            if changed:
                self.changed.emit()
            self.finished.emit()
            if self._again:
                self._again = False
                QTimer.singleShot(0, self.refresh)

        run_async(fetch, done, self, self.session.con)


def feed_for(session, owner):
    from shiboken6 import isValid
    if not hasattr(session, "_alert_feed") or not isValid(session._alert_feed):
        session._alert_feed = AlertFeed(session, owner)
    return session._alert_feed
