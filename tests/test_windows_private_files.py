"""Windows ACL diagnostics using native access checks on synthetic shop files."""
import ctypes
import os
import re
import subprocess
import tempfile
import unittest
from contextlib import contextmanager
from ctypes import wintypes as wt
from pathlib import Path
from unittest import mock

from morv.infra import backup, paths, private_files
from morv.infra.db.bootstrap import open_main_db
from tests import test_backup_crypto


def native(dll, name, result, *args):
    function = getattr(dll, name)
    function.restype = result
    function.argtypes = args
    return function


def checked(result):
    if not result:
        raise ctypes.WinError(ctypes.get_last_error())


class SidAndAttributes(ctypes.Structure):
    _fields_ = [("sid", ctypes.c_void_p), ("attributes", wt.DWORD)]


class GenericMapping(ctypes.Structure):
    _fields_ = [("read", wt.DWORD), ("write", wt.DWORD),
                ("execute", wt.DWORD), ("all", wt.DWORD)]


@contextmanager
def everyone_token():
    """Require both the runner's normal rights and an explicit Everyone grant."""
    api = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = ctypes.POINTER(wt.HANDLE)
    pointer = ctypes.POINTER(ctypes.c_void_p)
    current = native(kernel, "GetCurrentProcess", wt.HANDLE)
    close = native(kernel, "CloseHandle", wt.BOOL, wt.HANDLE)
    free = native(kernel, "LocalFree", ctypes.c_void_p, ctypes.c_void_p)
    get_token = native(api, "OpenProcessToken", wt.BOOL, wt.HANDLE, wt.DWORD, handle)
    convert = native(api, "ConvertStringSidToSidW", wt.BOOL, wt.LPCWSTR, pointer)
    restrict = native(api, "CreateRestrictedToken", wt.BOOL, wt.HANDLE, wt.DWORD,
                      wt.DWORD, ctypes.c_void_p, wt.DWORD, ctypes.c_void_p,
                      wt.DWORD, ctypes.POINTER(SidAndAttributes), handle)
    duplicate = native(api, "DuplicateToken", wt.BOOL, wt.HANDLE, ctypes.c_int, handle)
    original, limited, impersonation = wt.HANDLE(), wt.HANDLE(), wt.HANDLE()
    sid = ctypes.c_void_p()
    try:
        checked(get_token(current(), 0x000A, ctypes.byref(original)))
        checked(convert("S-1-1-0", ctypes.byref(sid)))
        restriction = SidAndAttributes(sid.value, 0)
        checked(restrict(original, 1, 0, None, 0, None, 1,
                         ctypes.byref(restriction), ctypes.byref(limited)))
        checked(duplicate(limited, 2, ctypes.byref(impersonation)))
        yield impersonation
    finally:
        for token in (impersonation, limited, original):
            if token:
                close(token)
        if sid:
            free(sid)


def everyone_can_read(path, token):
    """Test FILE_READ_DATA/LIST_DIRECTORY against the actual NTFS descriptor."""
    api = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    ptr = ctypes.c_void_p
    get_security = native(api, "GetNamedSecurityInfoW", wt.DWORD, wt.LPWSTR,
                          ctypes.c_int, wt.DWORD, ptr, ptr, ptr, ptr, ctypes.POINTER(ptr))
    access = native(api, "AccessCheck", wt.BOOL, ptr, wt.HANDLE, wt.DWORD,
                    ctypes.POINTER(GenericMapping), ptr, ctypes.POINTER(wt.DWORD),
                    ctypes.POINTER(wt.DWORD), ctypes.POINTER(wt.BOOL))
    free = native(kernel, "LocalFree", ptr, ptr)
    descriptor = ptr()
    error = get_security(str(path), 1, 7, None, None, None, None, ctypes.byref(descriptor))
    if error:
        raise ctypes.WinError(error)
    try:
        mapping = GenericMapping(0x120089, 0x120116, 0x1200A0, 0x1F01FF)
        privileges = ctypes.create_string_buffer(1024)
        size = wt.DWORD(ctypes.sizeof(privileges))
        granted, allowed = wt.DWORD(), wt.BOOL()
        checked(access(descriptor, token, 1, ctypes.byref(mapping), privileges,
                       ctypes.byref(size), ctypes.byref(granted), ctypes.byref(allowed)))
        return bool(allowed.value)
    finally:
        free(descriptor)


def allow_everyone(path, *, directory=False):
    rights = "(OI)(CI)(RX)" if directory else "(RX)"
    subprocess.run(["icacls.exe", str(path), "/grant", f"*S-1-1-0:{rights}"],
                   check=True, capture_output=True, timeout=20)


@unittest.skipUnless(os.name == "nt", "Windows NTFS ACL diagnostics")
class WindowsPrivateFilesTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="morv_acl_probe_")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        allow_everyone(self.root, directory=True)
        self.data = self.root / "shop"
        self.enterContext(mock.patch.dict(os.environ, {"MORV_DATA_DIR": str(self.data)}))
        self.token = self.enterContext(everyone_token())
        control = self.root / "public-control.txt"
        control.write_bytes(b"synthetic")
        allow_everyone(control)
        self.assertTrue(everyone_can_read(control, self.token), "invalid permissive fixture")
        self.assertEqual(control.read_bytes(), b"synthetic")

    def check_private(self, path):
        self.assertTrue(path.exists(), str(path))
        exposed = everyone_can_read(path, self.token)
        print(f"SEC02_WINDOWS path={path.name} everyone_read={exposed}", flush=True)
        self.assertFalse(exposed, f"Everyone can read {path.name}")

    def test_control_restricted_token_denies_private_descriptor(self):
        # This independent control validates the access probe, not the product.
        target = self.root / "private-control.txt"
        target.write_bytes(b"synthetic")
        self.assertTrue(everyone_can_read(target, self.token), "invalid inherited ACL control")

        def run_control(*args):
            result = subprocess.run(args, capture_output=True, timeout=30)
            self.assertEqual(result.returncode, 0,
                             f"{args[0]}: {result.stdout!r} {result.stderr!r}")
            return result.stdout

        identity = run_control("whoami.exe", "/user", "/fo", "csv", "/nh")
        match = re.search(rb"S-1-\d+(?:-\d+)+", identity)
        self.assertIsNotNone(match, f"Cannot resolve current user SID: {identity!r}")
        owner = match.group().decode("ascii")
        run_control("icacls.exe", str(target), "/grant:r", f"*{owner}:F", "*S-1-5-18:F")
        run_control("icacls.exe", str(target), "/inheritance:r")
        run_control("icacls.exe", str(target), "/remove", "*S-1-1-0")
        self.assertEqual(target.read_bytes(), b"synthetic")
        self.check_private(target)

    def test_existing_shop_live_database_and_sidecars_deny_everyone(self):
        self.data.mkdir()
        allow_everyone(self.data, directory=True)
        con = open_main_db()
        self.addCleanup(con.close)
        con.execute("CREATE TABLE privacy_probe (value TEXT)")
        con.execute("INSERT INTO privacy_probe VALUES ('synthetic')")
        self.assertEqual(con.execute("SELECT value FROM privacy_probe").fetchone(), ("synthetic",))
        db = paths.db_path()
        for path in (self.data, db, Path(str(db) + "-wal"), Path(str(db) + "-shm")):
            with self.subTest(path=path.name):
                self.check_private(path)
        self.assertEqual(con.execute("PRAGMA integrity_check").fetchone(), ("ok",))

    def test_plaintext_snapshot_and_restore_output_deny_everyone(self):
        con = open_main_db()
        self.addCleanup(con.close)
        outside = self.root / "exports"
        outside.mkdir()
        allow_everyone(outside, directory=True)
        observed = []
        snapshot = backup._snapshot

        def inspect_snapshot(connection, target):
            snapshot(connection, target)
            observed.append((target.name, everyone_can_read(target, self.token)))

        with mock.patch.object(backup, "_snapshot", inspect_snapshot):
            result = backup.create_backup(con, "manual", dest_dir=outside, plain=True)
        self.assertTrue(result.ok)
        self.assertTrue(backup.verify_db_file(result.path)[0])
        self.assertEqual(len(observed), 1)
        name, exposed = observed[0]
        print(f"SEC02_WINDOWS path={name} everyone_read={exposed}", flush=True)
        with self.subTest(path="snapshot"):
            self.assertFalse(exposed, "Everyone can read the plaintext snapshot")
        with self.subTest(path="published plaintext"):
            self.check_private(result.path)
        staged = outside / "restore-new.part"
        with private_files.open_output(staged) as stream:
            stream.write(b"synthetic")
        self.assertEqual(staged.read_bytes(), b"synthetic")
        with self.subTest(path="decryption staging"):
            self.check_private(staged)
        self.assertTrue(everyone_can_read(outside, self.token),
                        "a user-selected external directory must remain unchanged")


    def test_existing_explicit_file_grants_are_removed_without_data_changes(self):
        con = open_main_db()
        try:
            con.execute("CREATE TABLE privacy_probe (value TEXT)")
            con.execute("INSERT INTO privacy_probe VALUES ('synthetic')")
            expected = tuple(con.iterdump())
        finally:
            con.close()
        db = paths.db_path()
        allow_everyone(db)
        self.assertTrue(everyone_can_read(db, self.token))
        con = open_main_db()
        self.addCleanup(con.close)
        self.check_private(db)
        self.assertEqual(tuple(con.iterdump()), expected)
        self.assertEqual(con.execute("PRAGMA integrity_check").fetchone(), ("ok",))
        self.assertEqual(con.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_hardlink_is_refused_without_changing_target(self):
        target = self.root / "unrelated.txt"
        target.write_bytes(b"synthetic unrelated")
        allow_everyone(target)
        alias = self.root / "linked-output.txt"
        os.link(target, alias)
        with self.assertRaises(PermissionError):
            private_files.restrict_existing(alias)
        with self.assertRaises(PermissionError):
            with private_files.open_output(alias) as stream:
                stream.write(b"must not be written")
        self.assertEqual(target.read_bytes(), b"synthetic unrelated")
        self.assertTrue(everyone_can_read(target, self.token))

    def test_broad_temp_override_is_refused(self):
        with mock.patch.dict(os.environ, {"MORV_DATA_DIR": tempfile.gettempdir()}):
            with self.assertRaises(PermissionError):
                paths.data_dir()


@unittest.skipUnless(os.name == "nt", "Windows NTFS ACL diagnostics")
class WindowsEncryptedRecoveryTest(test_backup_crypto._Device):
    def test_external_export_local_snapshot_and_both_recovery_secrets(self):
        token = self.enterContext(everyone_token())
        outside = self.dir / "external"
        outside.mkdir()
        allow_everyone(outside, directory=True)
        self.assertTrue(everyone_can_read(outside, token))
        observed = []
        original = backup._snapshot

        def inspect_snapshot(con, target):
            original(con, target)
            observed.append(target)
            self.assertEqual(target.parent, paths.backups_dir())
            self.assertFalse(everyone_can_read(target, token))

        with mock.patch.object(backup, "_snapshot", inspect_snapshot):
            result = backup.create_backup(self.con, "manual", dest_dir=outside)
        self.assertTrue(result.ok)
        self.assertEqual(len(observed), 1)
        self.assertFalse(observed[0].exists())
        self.assertEqual(list(outside.iterdir()), [result.path])
        self.assertTrue(everyone_can_read(outside, token))
        self.assertTrue(backup.restore_test(self.con, result.path, secret=self.rk).ok)
        for i, secret in enumerate((test_backup_crypto.PW, self.rk)):
            with self.subTest(secret_index=i):
                folder = private_files.directory(self.dir / f"recovery-{i}")
                db = folder / paths.DB_FILE
                backup.restore_file(db, result.path, secret=secret)
                self.assertTrue(backup.verify_db_file(db)[0])
                self.assertFalse(everyone_can_read(db, token))
                con = open_main_db(db)
                try:
                    self.assertEqual(con.execute("SELECT username FROM users").fetchall(), [("admin",)])
                    self.assertEqual(con.execute("PRAGMA integrity_check").fetchone(), ("ok",))
                    self.assertEqual(con.execute("PRAGMA foreign_key_check").fetchall(), [])
                finally:
                    con.close()
        self.assertFalse(any(paths.backups_dir().glob("*.snapshot*")))
