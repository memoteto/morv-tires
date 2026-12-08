"""Audit event polling must let real Python reader threads finish without deadlocking Qt."""
import os
from pathlib import Path
import subprocess
import sys
import unittest

from tests.qt_app import require_qt


@require_qt()
class AuditEventWaitTest(unittest.TestCase):
    def test_reader_completion_and_deferred_thread_deletion_keep_progressing(self):
        code = """
import os
from pathlib import Path
import tempfile
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication, QWidget
from morv.infra.db.bootstrap import open_main_db
from morv.ui import workers
from tools.ui_audit import _wait_for_events

app = QApplication([])
owner = QWidget()
completed = []
with tempfile.TemporaryDirectory() as folder:
    os.environ['MORV_DATA_DIR'] = folder
    con = open_main_db(Path(folder) / 'audit-test.db')
    for _ in range(500):
        workers.run_async(lambda reader: reader.execute('SELECT 1').fetchone(),
                          lambda result, error: completed.append((result, error)), owner, con)
        while workers._LIVE:
            app.processEvents()
            _wait_for_events()
    assert completed == [((1,), '')] * 500, completed
    assert not workers._LIVE
    owner.deleteLater()
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    con.close()
print('500 reader completions and native thread deletions completed')
"""
        result = subprocess.run(
            [sys.executable, "-c", code], cwd=Path(__file__).resolve().parents[1],
            env=dict(os.environ, QT_QPA_PLATFORM="offscreen"), capture_output=True,
            text=True, timeout=20, check=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("500 reader completions", result.stdout)
