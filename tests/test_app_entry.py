"""A shipped build must create no administrator of its own, whatever switch it is given."""
import unittest
from pathlib import Path

from tests.qt_app import require_qt

ROOT = Path(__file__).resolve().parent.parent


class EntryArgumentsTest(unittest.TestCase):
    def test_the_old_test_switch_is_refused_before_anything_is_opened(self):
        from morv.app.main import main
        self.assertEqual(2, main(["morv", "--smoke"]))

    def test_the_refusal_survives_a_build_that_has_no_streams(self):
        import sys
        from morv.app.main import main
        saved = sys.stderr
        sys.stderr = None                 # what PyInstaller leaves a windowed build
        try:
            self.assertEqual(2, main(["morv", "--smoke"]))
        finally:
            sys.stderr = saved

    def test_any_unknown_switch_is_refused_rather_than_ignored(self):
        from morv.app.main import main
        for switch in ("--demo", "--reset", "-x"):
            self.assertEqual(2, main(["morv", switch]), switch)

    def test_no_fixed_credential_is_left_anywhere_in_the_program(self):
        leaks = []
        for path in (ROOT / "morv").rglob("*.py"):
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if line.lstrip().startswith("#"):       # a comment saying why it was removed is not a leak
                    continue
                for secret in ("Smoke12345", "Smoke-Backup", "--smoke"):
                    if secret in line:
                        leaks.append(f"{path.relative_to(ROOT)}:{number} {secret}")
        self.assertEqual([], leaks, "a built copy would ship with these")



class RestoreAdmissionTest(unittest.TestCase):
    def test_restore_admission_checks_the_actual_license_and_reports_refusal(self):
        from unittest.mock import Mock
        from morv.app.main import _restore_allowed
        from morv.infra.license_gate import LicenseGate
        from tests import test_license_state
        from tests.test_licensing import DAY, START

        clock = test_license_state.LicenseStateTest()
        clock.setUp()
        self.addCleanup(clock.doCleanups)
        gate = LicenseGate(clock.store)
        gate.activate(clock.token(days=1))
        warn = Mock()
        self.assertTrue(_restore_allowed(None, warn))
        self.assertTrue(_restore_allowed(gate, warn))
        warn.assert_not_called()
        clock.wall = START + DAY
        clock.tick = DAY * 1_000_000_000
        self.assertFalse(_restore_allowed(gate, warn))
        warn.assert_called_once()
        self.assertIn("الترخيص", warn.call_args.args[0])


if __name__ == "__main__":
    unittest.main()


@require_qt()
class ScheduledBackupThreadTest(unittest.TestCase):
    def test_the_worker_is_handed_a_name_and_never_a_connection(self):
        import inspect
        from morv.ui.backup_runner import BackupRunner
        parameters = inspect.signature(BackupRunner.__init__).parameters
        self.assertEqual(["self", "username", "parent", "license_gate"], list(parameters),
                         "a sqlite connection must not cross a thread boundary")
        self.assertEqual(parameters["license_gate"].kind, inspect.Parameter.KEYWORD_ONLY)
        self.assertIsNone(parameters["license_gate"].default)

    def test_the_job_opens_and_closes_a_connection_of_its_own(self):
        import inspect
        from morv.infra import backup_job
        source = inspect.getsource(backup_job.run_scheduled_alone)
        self.assertIn("open_db", source)
        self.assertIn("con.close()", source)


@require_qt()
class OlderProgramNewerDataTest(unittest.TestCase):
    """Rolling back to an older build must not open data it cannot understand."""

    def setUp(self):
        import os
        import shutil
        import sqlite3
        import tempfile
        from morv.infra.db.bootstrap import open_main_db
        self.tmp = Path(tempfile.mkdtemp())
        os.environ["MORV_DATA_DIR"] = str(self.tmp)
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.addCleanup(os.environ.pop, "MORV_DATA_DIR", None)
        con = open_main_db()
        con.close()
        con = sqlite3.connect(self.tmp / "morv_tires.db")
        con.execute("INSERT INTO schema_migrations (version, name, checksum, applied_at) "
                    "VALUES (9999, 'from_a_newer_build', 'x', '2030-01-01 00:00:00')")
        con.commit()
        con.close()

    def test_it_explains_itself_instead_of_crashing_with_no_window(self):
        from unittest import mock
        from morv.app.main import main
        from morv.ui import widgets
        with mock.patch.object(widgets, "info") as shown:
            self.assertEqual(1, main(["morv"]))
        shown.assert_called_once()
        said = " ".join(str(a) for a in shown.call_args.args)
        self.assertIn("9999", said)
        self.assertIn("نسخة احتياطية", said)
