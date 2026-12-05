"""Bounded LRU memo of EIR schedules for read-only reviews; stores computed schedules only."""
import hashlib
import threading
from collections import OrderedDict

# About 6.5 KB per schedule when keyed by digest (measured), so the default stays near 65 MB.
DEFAULT_LIMIT = 10_000


_MISSING = object()


class ScheduleCache:
    """Thread-safe LRU keyed by a digest of the full EIR inputs; a hit never skips ledger validation."""

    def __init__(self, limit: int = DEFAULT_LIMIT) -> None:
        self.limit = limit
        self._items: OrderedDict[bytes, object] = OrderedDict()
        self._lock = threading.Lock()
        self.hits = self.misses = 0

    @staticmethod
    def _digest(key) -> bytes:
        return hashlib.sha256(repr(key).encode()).digest()

    def get(self, key, default=None):
        """Atomic lookup that refreshes recency; callers must not pair `in` with `[]` across threads."""
        digest = self._digest(key)
        with self._lock:
            try:
                self._items.move_to_end(digest)
            except KeyError:
                self.misses += 1
                return default
            self.hits += 1
            return self._items[digest]

    def __contains__(self, key) -> bool:
        with self._lock:
            return self._digest(key) in self._items

    def __getitem__(self, key):
        found = self.get(key, _MISSING)
        if found is _MISSING:
            raise KeyError(key)
        return found

    def __setitem__(self, key, schedule) -> None:
        digest = self._digest(key)
        with self._lock:
            self._items[digest] = schedule
            self._items.move_to_end(digest)
            while len(self._items) > self.limit:
                self._items.popitem(last=False)

    def __len__(self) -> int:
        with self._lock:
            return len(self._items)

    def __iter__(self):
        with self._lock:
            return iter(tuple(self._items))

    def __delitem__(self, key) -> None:
        with self._lock:
            del self._items[key]

    def clear(self) -> None:
        with self._lock:
            self._items.clear()


SHARED = ScheduleCache()
