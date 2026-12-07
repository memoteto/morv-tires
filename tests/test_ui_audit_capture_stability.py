"""Verify that capture waits for geometry stability without accepting persistent overflow."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from tools import ui_audit as audit


class CaptureStabilityTest(unittest.TestCase):
    def test_post_paint_scroll_update_recaptures_before_recording(self):
        root = Mock()
        root.isVisible.return_value = True
        first, second = Mock(), Mock()
        root.grab.side_effect = [first, second]
        values = iter((0, 2, 0, 0))
        report = {"pages": {}}
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(audit, "_table_capture_state", side_effect=lambda view: next(values)), \
                patch.object(audit, "_settle") as settle, \
                patch.object(audit, "_wait_for_events") as turn, \
                patch.object(audit, "_measure", return_value={"scroll_max": 0}):
            audit._capture_checked(root, Mock(), Path(folder), "selected", report,
                                   stable_table=Mock())
            self.assertEqual(settle.call_count, 4)
            self.assertEqual(turn.call_count, 2)
            first.save.assert_not_called()
            second.save.assert_called_once_with(str(Path(folder) / "selected.png"))
        self.assertEqual(report["pages"]["selected"]["scroll_max"], 0)

    def test_stable_nonzero_range_is_not_retried_until_zero(self):
        root = Mock()
        with patch.object(audit, "_settle"), patch.object(audit, "_wait_for_events") as turn:
            self.assertIs(audit._stable_grab(root, Mock(), lambda: (1011, 1013, 2)),
                          root.grab.return_value)
            turn.assert_called_once_with()
            root.grab.assert_called_once_with()

    def test_unstable_geometry_is_a_failure_not_a_retry_to_success(self):
        with patch.object(audit, "_settle"), patch.object(audit, "_wait_for_events"), \
                patch("time.monotonic", side_effect=[0, 4]):
            state = Mock(side_effect=[(1011, 2), (1011, 0)])
            with self.assertRaisesRegex(RuntimeError, "geometry did not settle"):
                audit._stable_grab(Mock(), Mock(), state)

    def test_existing_capture_path_still_uses_one_grab(self):
        root = Mock()
        report = {"pages": {}}
        with tempfile.TemporaryDirectory() as folder, patch.object(audit, "_settle") as settle, \
                patch.object(audit, "_wait_for_events") as turn, \
                patch.object(audit, "_measure", return_value={}):
            audit._capture_checked(root, Mock(), Path(folder), "other", report)
        settle.assert_called_once()
        root.grab.assert_called_once()
        turn.assert_not_called()
