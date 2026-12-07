"""Run session: database connection, signed-in user, app-wide requests."""
from dataclasses import dataclass, field
from typing import Callable

from morv.infra import users
from morv.infra.license_gate import LicenseGate


_READ_PERMISSIONS = frozenset(("items.cost_view", "purchases.rfq.view", "purchases.requests.view",
                               "sales.quote.view", "treasury.view", "reports.view"))


@dataclass
class Session:
    con: object
    user: users.User
    on_logout: Callable[[], None] = field(default=lambda: None)
    on_restore: Callable[[str, str], None] = field(default=lambda path, secret: None)
    license_gate: LicenseGate | None = None

    @property
    def readonly(self) -> bool:
        return self.license_gate is not None and not self.license_gate.can_write()

    def can_read(self, perm: str, con=None) -> bool:
        return users.has_permission(con or self.con, self.user, perm)

    def can(self, perm: str, con=None) -> bool:
        return self.can_read(perm, con) and (perm in _READ_PERMISSIONS or not self.readonly)

    def refresh_user(self) -> None:
        self.user = users.get_user(self.con, self.user.id)
