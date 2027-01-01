"""A simulated clock for tests: moves `date.today()` and `datetime.now()` inside morv without touching the device."""
import datetime as real
import sys


class SimClock:
    """Patch the `date` and `datetime` names every morv module imported; leaving the block restores them."""

    def __init__(self, moment: real.datetime):
        self.moment = moment
        clock = self

        class SimDate(real.date):
            @classmethod
            def today(cls):
                return clock.moment.date()

        class SimDateTime(real.datetime):
            @classmethod
            def now(cls, tz=None):
                return clock.moment if tz is None else clock.moment.astimezone(tz)

            @classmethod
            def today(cls):
                return clock.moment

        self._sim = {real.date: SimDate, real.datetime: SimDateTime}
        self._patched: list = []

    def set(self, moment: real.datetime) -> None:
        self.moment = moment

    def __enter__(self):
        for name, module in list(sys.modules.items()):
            if not name.startswith("morv.") or module is None:
                continue
            for attr in ("date", "datetime"):
                original = getattr(module, attr, None)
                if original in self._sim:
                    setattr(module, attr, self._sim[original])
                    self._patched.append((module, attr, original))
        return self

    def __exit__(self, *_exc):
        for module, attr, original in reversed(self._patched):
            setattr(module, attr, original)
        self._patched.clear()
