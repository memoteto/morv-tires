"""Users, login, permissions and the audit trail (database layer)."""
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from morv.core import security
from morv.infra.db.connection import _license_maintenance, transaction

_TS = "%Y-%m-%d %H:%M:%S"


class AuthError(ValueError):
    """Login or user action refused, with a message fit to show."""


@dataclass(frozen=True)
class User:
    id: int
    username: str
    display_name: str
    role: str
    active: bool
    must_change_pw: bool

    @property
    def is_manager(self) -> bool:
        return self.role == "manager"


def _now() -> datetime:
    return datetime.now()


def _row_user(r) -> User:
    return User(r["id"], r["username"], r["display_name"], r["role"], bool(r["active"]), bool(r["must_change_pw"]))


def audit(con: sqlite3.Connection, user: User | None, action: str, entity: str | None = None,
          entity_id=None, detail: str | None = None) -> None:
    con.execute("INSERT INTO audit_log (user_id, username, action, entity, entity_id, detail) VALUES (?,?,?,?,?,?)",
                (user.id if user else None, user.username if user else None, action, entity,
                 str(entity_id) if entity_id is not None else None, detail))


def count_users(con) -> int:
    return con.execute("SELECT count(*) FROM users").fetchone()[0]


def list_users(con) -> list[User]:
    con.row_factory = sqlite3.Row
    rows = con.execute("SELECT * FROM users ORDER BY id").fetchall()
    con.row_factory = None
    return [_row_user(r) for r in rows]


def get_user(con, user_id: int) -> User:
    con.row_factory = sqlite3.Row
    r = con.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
    con.row_factory = None
    if not r:
        raise AuthError("المستخدم غير موجود")
    return _row_user(r)


def _check_username(username: str) -> str:
    u = (username or "").strip()
    if len(u) < 3 or not all(c.isascii() and (c.isalnum() or c in "_.") for c in u):
        raise AuthError("اسم الدخول أحرف إنجليزية أو أرقام، 3 على الأقل")
    return u


def check_new_user(username: str, display_name: str, password: str, role: str) -> tuple[str, str]:
    u = _check_username(username)
    if role not in security.ROLES:
        raise AuthError("دور غير معروف")
    if not (display_name or "").strip():
        raise AuthError("الاسم مطلوب")
    try:
        return u, security.hash_password(password)
    except ValueError as e:
        raise AuthError(str(e)) from e


def create_user(con, by: User | None, username: str, display_name: str, password: str, role: str,
                must_change_pw: bool = False) -> User:
    u, pw_hash = check_new_user(username, display_name, password, role)
    with transaction(con):
        if not (by is None and con.execute("SELECT 1 FROM users").fetchone() is None):
            require(con, by, "users.manage")
            _guard_manager_scope(con, by, None, role)
        uid = insert_user(con, by, u, display_name.strip(), role, pw_hash, must_change_pw)
    return get_user(con, uid)


def insert_user(con, by: User | None, username: str, display_name: str, role: str, pw_hash: str,
                must_change_pw: bool = False) -> int:
    try:
        cur = con.execute(
            "INSERT INTO users (username, display_name, role, pw_hash, must_change_pw) VALUES (?,?,?,?,?)",
            (username, display_name, role, pw_hash, int(must_change_pw)))
    except sqlite3.IntegrityError as e:
        raise AuthError("اسم الدخول مستخدم من قبل") from e
    uid = cur.lastrowid
    _reset_permissions(con, uid, role)
    audit(con, by, "user.create", "user", uid, f"{username} ({security.ROLES[role]})")
    return uid


def put_first_manager(con, username: str, display_name: str, pw_hash: str) -> int:
    row = con.execute("SELECT id FROM users ORDER BY id LIMIT 1").fetchone()
    if not row:
        return insert_user(con, None, username, display_name, "manager", pw_hash)
    try:
        con.execute("UPDATE users SET username=?, display_name=?, role='manager', pw_hash=?, must_change_pw=0, "
                    "active=1, failed_count=0, locked_until=NULL WHERE id=?", (username, display_name, pw_hash, row[0]))
    except sqlite3.IntegrityError as e:
        raise AuthError("اسم الدخول مستخدم من قبل") from e
    _reset_permissions(con, row[0], "manager")
    audit(con, None, "user.setup_resume", "user", row[0], f"{username}: استكمال إعداد انقطع سابقًا")
    return row[0]


def _reset_permissions(con, user_id: int, role: str) -> None:
    con.execute("DELETE FROM user_permissions WHERE user_id=?", (user_id,))
    for perm in security.role_permissions(role):
        con.execute("INSERT INTO user_permissions (user_id, perm, allowed) VALUES (?,?,1)", (user_id, perm))


def _active_managers(con, excluding: int | None = None) -> int:
    return con.execute("SELECT count(*) FROM users WHERE role='manager' AND active=1 AND id IS NOT ?",
                       (excluding,)).fetchone()[0]


def _guard_permission_grant(con, by: User, perm: str, limit_value: int | None = None) -> None:
    """Use the same delegation rule for direct grants and role templates."""
    if is_active_manager(con, by):
        return
    held = permission_limit(con, by, perm) or 0
    if not has_permission(con, by, perm) or perm == "users.manage" or (limit_value or 0) > held:
        raise AuthError("لا يمكن منح صلاحية لا تملكها أو منح إدارة المستخدمين")


def _guard_manager_scope(con, by: User, target: User | None = None, new_role: str | None = None) -> None:
    """Protect managers and check every grant in a new role before any write."""
    if is_active_manager(con, by):
        return
    if new_role == "manager" or (target is not None and target.is_manager):
        raise AuthError("إدارة حسابات المديرين تتطلب مديرًا")
    if new_role is not None:
        for perm in security.role_permissions(new_role):
            _guard_permission_grant(con, by, perm)


def _guard_password_reset(con, by: User, target: User) -> None:
    """Refuse a reset for a user whose saved rights or caps exceed the acting delegate's own."""
    if is_active_manager(con, by):
        return
    for perm in configured_permissions(con, target):
        try:
            _guard_permission_grant(con, by, perm, configured_permission_limit(con, target, perm))
        except AuthError as error:
            raise AuthError("لا يمكن تعيين كلمة مرور لمستخدم صلاحياته أعلى من صلاحياتك") from error


def set_active(con, by: User, user_id: int, active: bool) -> None:
    with transaction(con):
        require(con, by, "users.manage", AuthError)
        target = get_user(con, user_id)
        if not active:
            if by.id == user_id:
                raise AuthError("لا يمكنك إيقاف حسابك الحالي")
            if target.is_manager and _active_managers(con, excluding=user_id) == 0:
                raise AuthError("لا بد من مدير واحد نشط على الأقل")
        _guard_manager_scope(con, by, target)
        con.execute("UPDATE users SET active=? WHERE id=?", (int(active), user_id))
        audit(con, by, "user.activate" if active else "user.deactivate", "user", user_id, target.username)


def set_role(con, by: User, user_id: int, role: str) -> None:
    with transaction(con):
        require(con, by, "users.manage", AuthError)
        if role not in security.ROLES:
            raise AuthError("دور غير معروف")
        target = get_user(con, user_id)
        if target.is_manager and role != "manager" and _active_managers(con, excluding=user_id) == 0:
            raise AuthError("لا بد من مدير واحد نشط على الأقل")
        _guard_manager_scope(con, by, target, role)
        con.execute("UPDATE users SET role=? WHERE id=?", (role, user_id))
        _reset_permissions(con, user_id, role)
        audit(con, by, "user.role", "user", user_id, f"{target.username} → {security.ROLES[role]}")


def set_permission(con, by: User, user_id: int, perm: str, allowed: bool, limit_value: int | None = None) -> None:
    with transaction(con):
        require(con, by, "users.manage", AuthError)
        if perm not in security.PERMISSIONS:
            raise AuthError("صلاحية غير معروفة")
        _guard_manager_scope(con, by, get_user(con, user_id))
        if allowed:
            _guard_permission_grant(con, by, perm, limit_value)
        old = con.execute("SELECT limit_value FROM user_permissions WHERE user_id=? AND perm=?",
                          (user_id, perm)).fetchone()
        con.execute("INSERT INTO user_permissions (user_id, perm, allowed, limit_value) VALUES (?,?,?,?) "
                    "ON CONFLICT(user_id, perm) DO UPDATE SET allowed=excluded.allowed, limit_value=excluded.limit_value",
                    (user_id, perm, int(allowed), limit_value))
        detail = f"{perm}={'1' if allowed else '0'}"
        before, after = (old[0] if old else 0) or 0, limit_value or 0
        if before != after:   # a cap change keeps its old and new value in the same audit row
            detail += f" · الحد {before} → {after}"
        audit(con, by, "user.permission", "user", user_id, detail)


def _permission_rows(con, user: User):
    return con.execute(
        "SELECT u.role, u.active, p.perm, u.must_change_pw FROM users u LEFT JOIN user_permissions p "
        "ON p.user_id=u.id AND p.allowed=1 WHERE u.id=?", (user.id,)).fetchall()


def _permissions(con, user: User, effective: bool) -> set:
    rows = _permission_rows(con, user)
    # A temporary password carries no permissions until the user has set their own
    if not rows or (effective and (not rows[0][1] or rows[0][3])):
        return set()
    if rows[0][0] == "manager":
        return set(security.PERMISSIONS)
    return {r[2] for r in rows} & set(security.PERMISSIONS)


def permissions(con, user: User) -> set:
    return _permissions(con, user, effective=True)


def configured_permissions(con, user: User) -> set:
    """Show saved permissions in user administration, not for authorization."""
    return _permissions(con, user, effective=False)


def is_active_manager(con, user: User) -> bool:
    row = con.execute("SELECT role, active FROM users WHERE id=?", (user.id,)).fetchone()
    return bool(row and row[1] and row[0] == "manager")


def has_permission(con, user: User, perm: str) -> bool:
    return perm in permissions(con, user)


def require(con, by, perm: str, error=AuthError) -> None:
    """Refuse the write unless the acting user holds the permission (the UI is not the only gate)."""
    if by is None or not has_permission(con, by, perm):
        raise error(f"لا تملك صلاحية: {security.PERMISSIONS[perm]}")


def _permission_limit(con, user: User, perm: str, effective: bool) -> int | None:
    row = con.execute(
        "SELECT u.role, u.active, p.limit_value, u.must_change_pw FROM users u LEFT JOIN user_permissions p "
        "ON p.user_id=u.id AND p.perm=? AND (p.allowed=1 OR ?=0) WHERE u.id=?",
        (perm, int(effective), user.id)).fetchone()
    if not row or (effective and (not row[1] or row[3])):
        return 0
    return None if row[0] == "manager" else (row[2] or 0)


def permission_limit(con, user: User, perm: str) -> int | None:
    """Numeric cap for a permission; None means unlimited (active managers)."""
    return _permission_limit(con, user, perm, effective=True)


def configured_permission_limit(con, user: User, perm: str) -> int | None:
    """Display the saved cap even for an inactive account or a disabled right."""
    return _permission_limit(con, user, perm, effective=False)


def set_password(con, by: User, user_id: int, new_password: str, must_change: bool = False) -> None:
    try:
        pw_hash = security.hash_password(new_password)
    except ValueError as e:
        raise AuthError(str(e)) from e
    with transaction(con):
        if by is None or by.id != user_id:
            require(con, by, "users.manage")
            target = get_user(con, user_id)
            _guard_manager_scope(con, by, target)
            _guard_password_reset(con, by, target)
        elif not get_user(con, by.id).active:
            raise AuthError("الحساب موقوف")
        con.execute("UPDATE users SET pw_hash=?, must_change_pw=?, failed_count=0, locked_until=NULL WHERE id=?",
                    (pw_hash, int(must_change), user_id))
        audit(con, by, "user.password", "user", user_id, "تعيين كلمة مرور" if by.id != user_id else "تغيير كلمة المرور")


def change_own_password(con, user: User, old_password: str, new_password: str) -> None:
    row = con.execute("SELECT pw_hash FROM users WHERE id=? AND active=1", (user.id,)).fetchone()
    if row is None:
        raise AuthError("الحساب غير موجود أو موقوف")
    if not security.verify_password(old_password, row[0]):
        raise AuthError("كلمة المرور الحالية غير صحيحة")
    # Found in testing: the temporary password was accepted again, so the manager still knew it
    if new_password == old_password:
        raise AuthError("كلمة المرور الجديدة يجب أن تختلف عن الحالية")
    with _license_maintenance(con, "password"):
        set_password(con, user, user.id, new_password, must_change=False)


_BAD_CREDENTIALS = "اسم المستخدم أو كلمة المرور غير صحيحة"
_dummy_hash: str | None = None


def _burn_verify_time(password: str) -> None:
    """Spend the same hashing time as a real check so response time does not reveal unknown names."""
    global _dummy_hash
    if _dummy_hash is None:
        _dummy_hash = security.hash_password("unused-account-padding-1")
    security.verify_password(password or "", _dummy_hash)


def login(con, username: str, password: str) -> User:
    with _license_maintenance(con, "login"):
        return _login(con, username, password)


def _login(con, username: str, password: str) -> User:
    con.row_factory = sqlite3.Row
    r = con.execute("SELECT * FROM users WHERE username=?", ((username or "").strip(),)).fetchone()
    con.row_factory = None
    if not r or not r["active"]:
        _burn_verify_time(password)
        # The typed name is not stored: it may be a password typed into the wrong field
        audit(con, None, "login.failed", "user", None, "محاولة بمستخدم غير موجود أو موقوف")
        raise AuthError(_BAD_CREDENTIALS)
    now = _now()
    if r["locked_until"] and datetime.strptime(r["locked_until"], _TS) > now:
        left = int((datetime.strptime(r["locked_until"], _TS) - now).total_seconds() // 60) + 1
        raise AuthError(f"الحساب موقوف مؤقتًا. حاول بعد {left} دقيقة")
    if not security.verify_password(password, r["pw_hash"]):
        failed = r["failed_count"] + 1
        locked = None
        if failed >= security.MAX_LOGIN_FAILURES:
            locked = (now + timedelta(minutes=security.LOCK_MINUTES)).strftime(_TS)
            failed = 0
        with transaction(con):
            con.execute("UPDATE users SET failed_count=?, locked_until=? WHERE id=?", (failed, locked, r["id"]))
            audit(con, None, "login.failed", "user", r["id"], f"{r['username']}: كلمة مرور خطأ" + (" — قُفل الحساب" if locked else ""))
        if locked:
            raise AuthError(f"تم إيقاف الدخول {security.LOCK_MINUTES} دقائق بعد {security.MAX_LOGIN_FAILURES} محاولات خاطئة")
        raise AuthError(_BAD_CREDENTIALS)
    user = _row_user(r)
    with transaction(con):
        con.execute("UPDATE users SET failed_count=0, locked_until=NULL, last_login_at=? WHERE id=?",
                    (now.strftime(_TS), r["id"]))
        audit(con, user, "login.ok", "user", user.id, None)
    return user


def audit_filter_choices(con) -> tuple[list[str], list[str]]:
    usernames = [r[0] for r in con.execute(
        "SELECT DISTINCT coalesce(username,'') FROM audit_log ORDER BY 1")]
    actions = [r[0] for r in con.execute("SELECT DISTINCT action FROM audit_log ORDER BY action")]
    return usernames, actions


def audit_rows(con, limit: int = 200, before_id: int | None = None, *, query: str = "",
               username: str | None = None, action: str | None = None,
               start: str = "", end: str = "") -> list[tuple]:
    """Filter the entire audit trail before applying its descending ID cursor and page limit."""
    try:
        start = date.fromisoformat(start).isoformat() if start else ""
        end = date.fromisoformat(end).isoformat() if end else ""
    except ValueError as exc:
        raise ValueError("تاريخ غير صالح") from exc
    if start and end and start > end:
        raise ValueError("تاريخ البداية بعد تاريخ النهاية")
    where, args = [], []
    if before_id is not None:
        where.append("id < ?")
        args.append(before_id)
    if username is not None:
        where.append("coalesce(username,'') = ?")
        args.append(username)
    if action is not None:
        where.append("action = ?")
        args.append(action)
    if start:
        where.append("at >= ?")
        args.append(start + " 00:00:00")
    if end:
        where.append("at <= ?")
        args.append(end + " 23:59:59")
    query = query.strip()
    if query:
        where.append("(instr(lower(coalesce(detail,'')), lower(?)) > 0 OR entity_id = ?)")
        args.extend((query, query))
    clause = " WHERE " + " AND ".join(where) if where else ""
    return con.execute(
        "SELECT id, at, username, action, entity, entity_id, detail FROM audit_log"
        + clause + " ORDER BY id DESC LIMIT ?", (*args, limit)).fetchall()
