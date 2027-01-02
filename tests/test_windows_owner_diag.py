"""Measure native Windows file ownership and SQLite side effects in disposable CI folders."""
import ctypes
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import traceback
import unittest
from contextlib import closing
from ctypes import wintypes as wt
from pathlib import Path

from morv import APP_ID
from morv.infra import windows_private_files as win
from morv.infra.db import connection

ADMIN = "S-1-5-32-544"
ROOT = Path(__file__).resolve().parents[1]
HOSTED = (os.name == "nt" and os.environ.get("GITHUB_ACTIONS") == "true"
          and os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted")
TAG = "WIN_OWNER_DIAG"


def emit(label, **values):
    print(TAG, label, json.dumps(values, sort_keys=True), flush=True)


def _identity(request):
    api = win._api()
    token = wt.HANDLE()
    win._check(api.open_token(api.process(), 8 if request == "default" else 0x88, ctypes.byref(token)))
    try:
        user = api.token_sid(token, 1)
        initial = api.token_sid(token, 4)
        desired = {"default": initial, "user": user, "group": ADMIN}[request]
        if initial != desired:
            # Change only this short-lived child's default for NEW objects. No file owner or rights are edited.
            adv = ctypes.WinDLL("advapi32", use_last_error=True)
            convert = win._function(adv, "ConvertStringSidToSidW", wt.BOOL, wt.LPCWSTR, win._PTR_PTR)
            set_info = win._function(adv, "SetTokenInformation", wt.BOOL, wt.HANDLE, ctypes.c_int,
                                     win._PTR, wt.DWORD)
            sid = win._PTR()
            win._check(convert(desired, ctypes.byref(sid)))
            try:
                win._check(set_info(token, 4, ctypes.byref(sid), ctypes.sizeof(sid)))
            finally:
                api.free(sid)
        elevated, size = wt.DWORD(), wt.DWORD()
        win._check(api.token_info(token, 20, ctypes.byref(elevated), ctypes.sizeof(elevated), ctypes.byref(size)))
        assert api.token_sid(token, 4) == desired and win._identity() == (user, desired)
        return user, initial, desired, elevated.value
    finally:
        api.close(token)


def _info(path, user):
    api = win._api()
    handle = api.create_file(str(path), 0x20080, 7, None, 3, 0x02200000, None)
    if handle == win._INVALID:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        with win._security(handle) as (owner, acl, protected):
            # Hash the exact DACL including ACE order, not just the sorted allow entries.
            size = wt.WORD.from_address(acl.value + 2).value if acl.value else 0
            raw = ctypes.string_at(acl, size) if size else b""
            result = {"owner": "user" if owner == user else owner, "protected": protected,
                      "acl": hashlib.sha256(raw).hexdigest()}
    finally:
        api.close(handle)
    if path.is_file():
        data = path.read_bytes()
        result.update(size=len(data), sha=hashlib.sha256(data).hexdigest())
    return result


def _state(folder, user):
    return {p.name: _info(p, user) for p in [folder, *folder.iterdir()]}


def _summary(state):
    return {name: [info["owner"], info.get("size")] for name, info in state.items()}


def _seed(db, mode, foreign=False):
    with closing(sqlite3.connect(db) if foreign else connection.open_db(db, create=True)) as con:
        assert con.execute("PRAGMA journal_mode=" + mode).fetchone()[0] == mode.lower()
        con.execute("CREATE TABLE ledger_probe(n INTEGER)")
        con.execute("INSERT INTO ledger_probe VALUES (1)")
        if not foreign:
            con.execute("CREATE TABLE app_meta(k TEXT PRIMARY KEY,v TEXT)")
            con.execute("INSERT INTO app_meta VALUES('app_id',?)", (APP_ID,))
        con.commit()
    assert list(db.parent.iterdir()) == [db]


def _foreign(db, user, action):
    folder = db.parent
    if action != "foreign_existing":
        _seed(db, "DELETE" if action == "foreign_delete" else "WAL", foreign=True)
    if action == "foreign_populate":
        raw = sqlite3.connect(db, isolation_level=None)
        raw.execute("INSERT INTO ledger_probe VALUES(2)")
        os._exit(41)
    if action == "foreign_existing":
        assert Path(str(db) + "-wal").stat().st_size > 0 and Path(str(db) + "-shm").exists()
    before = _state(folder, user)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    watch = win._function(kernel, "FindFirstChangeNotificationW", wt.HANDLE, wt.LPCWSTR, wt.BOOL, wt.DWORD)
    wait = win._function(kernel, "WaitForSingleObject", wt.DWORD, wt.HANDLE, wt.DWORD)
    finish = win._function(kernel, "FindCloseChangeNotification", wt.BOOL, wt.HANDLE)
    handle = watch(str(folder), False, 1)
    if handle == win._INVALID:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if action == "foreign_start":
            from morv.infra.backup import database_damage
            assert database_damage(db) is None
        try:
            with closing(connection.open_db(db, create=True)):
                raise AssertionError("foreign file accepted")
        except connection.UnsafeDatabase:
            pass
        signal = wait(handle, 150)
        assert signal in (0, 258)
    finally:
        win._check(finish(handle))
    after = _state(folder, user)
    result = dict(rejected=True, original_unchanged=all(after.get(k) == v for k, v in before.items()),
                  acl_unchanged=all(after.get(k, {}).get("acl") == v["acl"] for k, v in before.items()),
                  filename_event=signal == 0, created=sorted(after.keys() - before.keys()))
    emit(action, **result, files=_summary(after))
    return result


def _entry(folder, user):
    from unittest.mock import patch
    from morv.app import main
    from morv.infra import paths

    folder.mkdir()
    db = folder / paths.DB_FILE
    _seed(db, "WAL", foreign=True)
    before = _state(folder, user)
    with patch.object(main, "_startup_error", return_value=1) as error:
        exit_code = main.main(["morv"])
        error.assert_called_once()
        message = error.call_args.args[-1]
    after = {p.name: _info(p, user) for p in (folder, db)}
    result = dict(exit_code=exit_code, rejected="هذه ليست قاعدة" in message,
                  file_bytes_same=before[db.name]["sha"] == after[db.name]["sha"],
                  owner_same=before[db.name]["owner"] == after[db.name]["owner"],
                  db_acl_same=before[db.name]["acl"] == after[db.name]["acl"],
                  folder_acl_same=before[folder.name]["acl"] == after[folder.name]["acl"],
                  created=sorted(p.name for p in folder.glob(db.name + "-*")))
    emit("foreign_entry", **result)
    return result


def _exercise(db, action):
    if action == "damage":
        from morv.infra.backup import database_damage
        assert database_damage(db) is None
    elif action == "app_id":
        assert connection.read_app_id(db) == APP_ID
    elif action == "empty":
        assert not connection._is_empty(db)
    elif action in ("reader", "reader_after_crash"):
        with closing(connection.open_reader(db)) as con:
            expected = 3 if action == "reader_after_crash" else 1
            assert con.execute("SELECT sum(n) FROM ledger_probe").fetchone() == (expected,)
    elif action == "eir":
        from morv.infra import eir_worker
        assert eir_worker.run(once=True, db=db) == 0
    elif action in ("crash", "legacy_crash"):
        # The independent legacy producer must not pass through the new ownership policy.
        con = sqlite3.connect(db, isolation_level=None) if action == "legacy_crash" else connection.open_db(db)
        con.execute("PRAGMA wal_autocheckpoint=0")
        con.execute("INSERT INTO ledger_probe VALUES(2)")
        assert not con.in_transaction
        emit(action, committed=True, wal=Path(str(db) + "-wal").stat().st_size)
        os._exit(41)
    elif action in ("reopen", "clean"):
        with closing(connection.open_db(db)) as con:
            assert con.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
            assert con.execute("PRAGMA foreign_key_check").fetchall() == []
            return con.execute("SELECT sum(n) FROM ledger_probe").fetchone()[0]
    else:
        raise ValueError(action)
    return None


def _child(folder, request, action):
    assert HOSTED and folder.is_relative_to(Path(os.environ["RUNNER_TEMP"]).resolve())
    assert folder.name.startswith("morv-owner-") and not folder.is_symlink()
    user, initial, effective, elevated = _identity(request)
    if not action.startswith("foreign_"):
        folder = folder / "shop"
    db = folder / "synthetic.db"
    identity = {"user": hashlib.sha256(user.encode()).hexdigest()[:12], "elevated": elevated,
                "initial": "user" if initial == user else initial,
                "effective": "user" if effective == user else effective}
    if action == "entry":
        return _entry(folder, user)
    if action.startswith("foreign_"):
        return _foreign(db, user, action)
    if action == "seed_eir":
        from morv.infra import private_files
        from morv.infra.db.bootstrap import open_main_db
        private_files.directory(folder)
        with closing(open_main_db(db)) as con:
            con.execute("CREATE TABLE ledger_probe(n INTEGER)")
            con.execute("INSERT INTO ledger_probe VALUES(1)")
    if action == "seed":
        from morv.infra import private_files
        private_files.directory(folder)
        _seed(db, "WAL")
    before = _state(folder, user)
    total = None
    failure = []
    try:
        if action in ("-wal", "-shm"):
            # Isolated synthetic stand-ins, never opened by SQLite.
            with Path(str(db) + action).open("xb"):
                pass
        elif action == "inspect":
            win.prepare_database(db)
        elif action not in ("seed", "seed_eir", "observe"):
            total = _exercise(db, action)
    except PermissionError as error:
        failure = [frame.name for frame in traceback.extract_tb(error.__traceback__)]
        emit("denial", trace=failure, message=str(error))
    after = _state(folder, user)
    acl_same = all(after.get(k, {}).get("acl") == v["acl"] for k, v in before.items())
    changed = {k: sorted(f for f in before[k] if before[k][f] != after[k].get(f))
               for k in before.keys() & after.keys() if before[k] != after[k]}
    outcome = dict(identity=identity, action=action, request=request, failed=failure, changed=changed,
                   unchanged=after == before, acl_same=acl_same, total=total, files=_summary(after))
    emit("result", before=_summary(before), **outcome)
    return outcome


@unittest.skipUnless(HOSTED, "Disposable Windows runner only")
class WindowsOwnerDiagnostic(unittest.TestCase):
    def fresh(self):
        temp = tempfile.TemporaryDirectory(prefix="morv-owner-", dir=os.environ["RUNNER_TEMP"])
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()

    def step(self, request, action):
        env = dict(os.environ, MORV_DATA_DIR=str(self.root / "shop"), LOCALAPPDATA=str(self.root / "isolated"),
                   PYTHONUTF8="1")
        child = subprocess.run([sys.executable, "-m", "tests.test_windows_owner_diag",
                                str(self.root), request, action], cwd=ROOT, env=env,
                               capture_output=True, encoding="utf-8", timeout=40)
        print(child.stdout.split("RESULT_JSON ")[0], end="", flush=True)
        killed = action in ("crash", "legacy_crash", "foreign_populate")
        self.assertEqual(child.returncode, 41 if killed else 0, child.stderr)
        if killed:
            return None
        return json.loads(child.stdout.split("RESULT_JSON ")[-1])

    def test_foreign_application_entry(self):
        self.fresh()
        result = self.step("default", "entry")
        self.assertEqual(result["exit_code"], 1)
        self.assertTrue(result["rejected"] and result["file_bytes_same"] and result["owner_same"])
        with self.subTest(check="file ACL"):
            self.assertTrue(result["db_acl_same"] and result["folder_acl_same"], result)
        with self.subTest(check="sidecar files"):
            self.assertEqual(result["created"], [], result)

    def test_crash_read_boundaries(self):
        for probe in ("observe", "damage", "app_id", "reader_after_crash"):
            with self.subTest(probe=probe):
                self.fresh()
                self.step("user", "seed")
                self.step("group", "crash")
                result = self.step("user", probe)
                emit("post_crash", probe=probe, changed=result["changed"], files=result["files"])
                self.assertFalse(result["failed"])
                self.assertNotIn("synthetic.db", result["changed"])
                self.assertNotIn("synthetic.db-wal", result["changed"])
                self.assertTrue(result["acl_same"])
                self.assertEqual(self.step("group", "reopen")["total"], 3)

    def test_foreign_database_remains_untouched(self):
        for action in ("foreign_delete", "foreign_wal", "foreign_start", "foreign_existing"):
            with self.subTest(action=action):
                self.fresh()
                if action == "foreign_existing":
                    self.step("default", "foreign_populate")
                result = self.step("default", action)
                self.assertTrue(result["rejected"] and result["original_unchanged"] and result["acl_unchanged"])
                self.assertEqual(result["created"], [], result)
                self.assertFalse(result["filename_event"], result)

    def test_controls(self):
        for owner in ("default", "user", "group"):
            with self.subTest(owner=owner):
                self.fresh()
                seed = self.step(owner, "seed")
                self.assertEqual(seed["files"]["synthetic.db"][0], "user")
                self.assertEqual(seed["files"]["shop"][0], "user")
                self.assertEqual(self.step(owner, "clean")["total"], 1)
                self.step(owner, "crash")
                self.assertGreater(self.step(owner, "observe")["files"]["synthetic.db-wal"][1], 0)
                self.assertEqual(self.step(owner, "reopen")["total"], 3)

    def test_individual_synthetic_sidecars(self):
        for suffix in ("-wal", "-shm"):
            with self.subTest(suffix=suffix):
                self.fresh()
                self.step("user", "seed")
                created = self.step("group", suffix)
                self.assertEqual(created["files"]["synthetic.db" + suffix][0], ADMIN)
                checked = self.step("user", "inspect")
                self.assertEqual(checked["failed"][-3:], ["prepare_database", "restrict_existing", "_ensure"])
                self.assertTrue(checked["unchanged"])

    def test_preexisting_conflict_stops_before_sqlite(self):
        self.fresh()
        self.step("user", "seed")
        self.step("group", "legacy_crash")
        before = self.step("user", "observe")
        self.assertEqual(before["files"]["synthetic.db-wal"][0], ADMIN)
        self.assertGreater(before["files"]["synthetic.db-wal"][1], 0)
        for probe in ("app_id", "reader", "reopen"):
            checked = self.step("user", probe)
            self.assertEqual(checked["failed"][-1], "_ensure")
            self.assertTrue(checked["unchanged"])

    def test_same_account_across_processes(self):
        for action in ("clean", "damage", "app_id", "empty", "reader", "eir", "crash"):
            with self.subTest(action=action):
                self.fresh()
                seed = self.step("user", "seed_eir" if action == "eir" else "seed")
                run = self.step("group", action)
                if run is not None:
                    self.assertFalse(run["failed"])
                measured = self.step("group", "observe")
                self.assertEqual(seed["identity"]["user"], measured["identity"]["user"])
                self.assertEqual(seed["identity"]["elevated"], measured["identity"]["elevated"])
                self.assertEqual(measured["files"]["synthetic.db"][0], "user")
                reopened = self.step("user", "reopen")
                emit("transition", trigger=action, files=measured["files"],
                     refused=bool(reopened["failed"]), unchanged=reopened["unchanged"], changed=reopened["changed"])
                self.assertFalse(reopened["failed"])
                self.assertEqual(reopened["total"], 3 if action == "crash" else 1)
                for suffix in ("-wal", "-shm"):
                    key = "synthetic.db" + suffix
                    if action in ("damage", "app_id", "empty", "clean"):
                        self.assertNotIn(key, measured["files"])
                    else:
                        self.assertEqual(measured["files"][key][0], "user")
                recovered = self.step("group", "reopen")
                self.assertEqual(recovered["total"], 3 if action == "crash" else 1)
                self.assertEqual(self.step("user", "reopen")["total"], recovered["total"])


if __name__ == "__main__":
    print("RESULT_JSON " + json.dumps(_child(Path(sys.argv[1]).resolve(), sys.argv[2], sys.argv[3])))
