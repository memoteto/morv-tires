"""Turns the dated stock guards off so tests can seed the bad history that data from before them holds."""
from contextlib import contextmanager
from unittest import mock

from morv.infra import inventory


class _Everything(dict):
    def get(self, _key, _default=None):
        return 1_000_000


@contextmanager
def unguarded():
    """Sales may use stock of any date, as they did before the guards."""
    with mock.patch.object(inventory, "require_history"), \
            mock.patch.object(inventory.stock_asof, "free_on", return_value=_Everything()):
        yield
