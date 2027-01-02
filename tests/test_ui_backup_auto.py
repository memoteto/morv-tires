"""The window asks for a work-time backup on a timer and runs it off its own thread."""
from unittest import mock

from morv.infra import backup, backup_auto, ledger, settings
from morv.infra.db.connection import transaction
from tests import test_ui_phase1
from tests.qt_app import own_widget, require_qt


@require_qt()
class WindowAutoBackupTest(test_ui_phase1._Base):
    def _window(self):
        from morv.ui.shell import MainWindow
        self.make_admin()
        w = own_widget(self, MainWindow(self.session(), self.app))
        w.health_timer.stop()
        w.auto_backup_timer.stop()
        backup.create_backup(self.con, "daily")                  # the startup copy: positions are in place
        return w

    def _operate(self, times):
        for n in range(times):
            with transaction(self.con):
                ledger.post_entry(self.con, self.admin, "2026-12-29", "test", 7000 + n, "عملية وهمية",
                                  [("1110", 100, 0), ("4110", 0, 100)])

    def _autos(self):
        return [b for b in backup.list_backups() if b.kind == backup.AUTO]

    def test_the_timer_is_on_and_nothing_starts_when_nothing_is_due(self):
        from morv.ui import shell
        from morv.ui.shell import MainWindow
        w = self._window()
        w.auto_backup_timer.start()
        self.assertTrue(w.auto_backup_timer.isActive())
        self.assertEqual(w.auto_backup_timer.interval(), shell.AUTO_BACKUP_TICK_MS)
        w.auto_backup_timer.stop()
        del MainWindow
        with mock.patch.object(shell, "AutoBackup") as job:
            w.auto_backup_tick()
        job.assert_not_called()

    def test_ten_operations_start_one_runner_and_a_second_tick_does_not_add_another(self):
        from morv.ui import shell
        w = self._window()
        self._operate(10)
        with mock.patch.object(shell, "AutoBackup") as job:
            job.return_value.running = True
            w.auto_backup_tick()
            w.auto_backup_tick()
        job.assert_called_once()
        job.return_value.start.assert_called_once()

    def test_the_real_runner_takes_the_copy_and_closing_waits_for_it(self):
        w = self._window()
        self._operate(10)
        self.assertEqual(backup_auto.due(self.con), "ops")
        w.auto_backup_tick()
        self.assertTrue(w._auto_job.wait(30))
        self.assertEqual(len(self._autos()), 1)
        self.assertIsNone(backup_auto.due(self.con))
        self.assertEqual(settings.get(self.con, backup.AUTO_ERROR, ""), "")
        w.close()                                                # closing still takes its own fresh daily
        self.assertEqual(len([b for b in backup.list_backups() if b.kind == "daily"]), 2)
        self.assertEqual(len(self._autos()), 1)

    def test_completed_copy_refreshes_the_page_and_preserves_the_selected_file(self):
        w = self._window()
        w.open_backup()
        tab = w.pages["settings"].backup_tab
        self.assertGreater(len(tab.model.items), 0)
        tab.view.setCurrentIndex(tab.model.index(0, 0))
        selected = tab._selected().path
        before = len(tab.model.items)
        tab.usb_dir.setText("unsaved-folder")
        self._operate(10)
        w.auto_backup_timer.start()
        w.auto_backup_tick()
        self.assertTrue(w._auto_job.wait(30))
        w._poll_auto_backup()
        self.assertEqual(len(tab.model.items), before + 1)
        self.assertEqual(tab.model.items[0].kind, backup.AUTO)
        self.assertEqual(tab._selected().path, selected)
        self.assertEqual(tab.usb_dir.text(), "unsaved-folder")
        self.assertIn("آخر تلقائية", tab.stat_local[2].text())
        w.auto_backup_timer.stop()
        selected.unlink()
        tab.refresh()
        self.assertFalse(tab.view.currentIndex().isValid())
        self.assertFalse(tab.view.selectionModel().selectedRows())

    def test_reopening_backup_from_settings_refreshes_an_existing_page(self):
        w = self._window()
        w.open_backup()
        page = w.pages["settings"]
        tab = page.backup_tab
        before = len(tab.model.items)
        page.show_hub()
        backup.create_backup(self.con, "manual")
        self.assertTrue(page.open_page("backup"))
        self.assertEqual(len(tab.model.items), before + 1)

    def test_failed_copy_refreshes_the_open_backup_status(self):
        w = self._window()
        w.open_backup()
        tab = w.pages["settings"].backup_tab
        before = len(tab.model.items)
        self._operate(10)
        w.auto_backup_timer.start()
        with mock.patch("morv.infra.backup_job.open_db", side_effect=OSError("cannot open")):
            w.auto_backup_tick()
            self.assertTrue(w._auto_job.wait(30))
            w._poll_auto_backup()
        self.assertEqual(len(tab.model.items), before)
        self.assertIn(backup.failure_reason(OSError()), tab.health.text())
        w.auto_backup_timer.stop()

    def test_a_read_only_window_never_starts_one(self):
        from morv.ui import shell
        w = self._window()
        self._operate(10)
        w.session.license_readonly = True
        with mock.patch.object(type(w.session), "readonly", new_callable=mock.PropertyMock, return_value=True), \
                mock.patch.object(shell, "AutoBackup") as job:
            w.auto_backup_tick()
        job.assert_not_called()

    def test_an_unrecorded_failure_shows_on_the_indicator_once_and_clears_with_the_next_success(self):
        w = self._window()
        self._operate(10)
        w.auto_backup_timer.start()
        with mock.patch("morv.infra.backup_job.open_db", side_effect=OSError("cannot open")):
            w.auto_backup_tick()
            self.assertTrue(w._auto_job.wait(30))
            w._poll_auto_backup()
        self.assertEqual(settings.get(self.con, backup.AUTO_ERROR, ""), backup.failure_reason(OSError()))
        self.assertEqual(w._auto_failure, "")
        tip = w.backup_led.toolTip()
        self.assertTrue(tip.splitlines()[0].endswith("يوجد خلل"))                  # the first line agrees with the LED
        reason = backup.failure_reason(OSError())
        self.assertEqual(sum(reason in line for line in tip.splitlines()), 1)          # and the reason is told once
        self.assertNotIn("cannot open", tip)                                          # the raw text stays in the log
        w._poll_auto_backup()
        self.assertEqual(w.backup_led.toolTip(), tip)                # nothing is stacked or repeated
        w._auto_retry_after = 0.0                                     # (after its wait) the connection works again
        settings.put(self.con, backup.AUTO_ATTEMPT, "2020-01-01 00:00:00")
        w.auto_backup_tick()                                          # a real copy
        self.assertTrue(w._auto_job.wait(30))
        w._poll_auto_backup()
        self.assertEqual(w._auto_failure, "")
        self.assertNotIn(backup.failure_reason(OSError()), w.backup_led.toolTip())
        w.auto_backup_timer.stop()

    def test_closing_and_a_second_close_are_not_stacked_and_the_copy_is_stopped_first(self):
        w = self._window()
        self._operate(10)
        w.auto_backup_tick()
        job = w._auto_job
        w.close()
        self.assertFalse(job.running)
        self.assertTrue(w._closing)
        from PySide6.QtGui import QCloseEvent
        again = QCloseEvent()
        w.closeEvent(again)
        self.assertFalse(again.isAccepted())                           # re-entry is refused

    def test_a_restore_waits_for_the_running_copy_and_is_refused_when_it_does_not_stop(self):
        w = self._window()
        fake = mock.Mock(running=True)
        fake.wait.return_value = False
        w._auto_job = fake
        self.assertFalse(w.stop_auto_backup(limit=0.1))
        fake.cancel.assert_called_once()
        self.assertFalse(w.auto_backup_timer.isActive())
        w.resume_auto_backup()
        self.assertTrue(w.auto_backup_timer.isActive())
        w._auto_job = mock.Mock(running=False)
        self.assertTrue(w.stop_auto_backup())
        w.auto_backup_timer.stop()

    def test_a_job_that_ended_in_an_error_is_not_restarted_at_every_tick(self):
        from morv.ui import shell
        w = self._window()
        self._operate(10)
        w.auto_backup_timer.start()
        with mock.patch("morv.infra.backup_job.open_db", side_effect=OSError("unable to open")):
            w.auto_backup_tick()
            self.assertTrue(w._auto_job.wait(20))
        w._poll_auto_backup()
        self.assertTrue(settings.get(self.con, backup.AUTO_ERROR, ""))
        with mock.patch.object(shell, "AutoBackup") as job:
            w.auto_backup_tick()
            w.auto_backup_tick()
        job.assert_not_called()                                   # it waits out AUTO_ERROR_WAIT_SECONDS
        w.auto_backup_timer.stop()
        w._auto_retry_after = 0.0
        settings.put(self.con, backup.AUTO_ATTEMPT, "2020-01-01 00:00:00")
        w.auto_backup_timer.start()
        with mock.patch.object(shell, "AutoBackup") as job:
            w.auto_backup_tick()
        job.assert_called_once()
        w.auto_backup_timer.stop()


@require_qt()
class BackupLifecycleReviewTest(test_ui_phase1._Base):
    def test_startup_timeout_vetoes_close_and_keeps_the_window_usable(self):
        from morv.ui import shell
        self.make_admin()
        w = own_widget(self, shell.MainWindow(self.session(), self.app))
        w.show()
        runner = mock.Mock()
        runner.wait.return_value = False
        w.startup_backup = runner
        with mock.patch.object(shell, "info"), mock.patch.object(shell, "BackupRunner") as closing, \
                mock.patch.object(shell, "AUTO_STOP_LIMIT_SECONDS", 0):
            self.assertFalse(w.close())
            closing.assert_not_called()
        self.assertTrue(w.isEnabled())
        self.assertTrue(w.auto_backup_timer.isActive())
        self.assertFalse(w._closing)
        runner.wait.return_value = True
        self.assertTrue(w.close())

    def test_stalled_work_time_copy_vetoes_logout_before_drafts_and_resumes_timers(self):
        from morv.ui import shell
        self.make_admin()
        w = own_widget(self, shell.MainWindow(self.session(), self.app))
        w.startup_timer.start(1500)
        w.session.on_logout = mock.Mock()
        w._auto_job = mock.Mock(running=True)
        w._auto_job.wait.return_value = False
        with mock.patch.object(shell, "info") as warning, mock.patch.object(shell, "AUTO_STOP_LIMIT_SECONDS", 0), \
                mock.patch.object(w, "confirm_leave") as confirm:
            w.logout()
        warning.assert_called_once()
        w.session.on_logout.assert_not_called()
        confirm.assert_not_called()
        w._auto_job.cancel.assert_called_once()
        self.assertTrue(w.isEnabled() and w.auto_backup_timer.isActive() and w.startup_timer.isActive())
        self.assertFalse(w._closing)

    def test_startup_completion_refreshes_open_table_without_losing_selection(self):
        from morv.ui import shell
        self.make_admin()
        w = own_widget(self, shell.MainWindow(self.session(), self.app))
        backup.create_backup(self.con, "manual")
        w.open_backup()
        tab = w.pages["settings"].backup_tab
        tab.view.setCurrentIndex(tab.model.index(0, 0))
        selected = tab._selected().path
        daily = backup.create_backup(self.con, "daily")
        w.refresh_backup_views()
        self.assertEqual(tab.model.items[0].path, daily.path)
        self.assertEqual(tab._selected().path, selected)
        self.assertIn("قيود", tab.stat_local[2].text())

    def test_periodic_check_and_both_health_views_read_files_off_the_gui_thread(self):
        import threading
        from morv.ui import shell, workers
        from tests.qt_app import wait_until
        self.make_admin()
        w = own_widget(self, shell.MainWindow(self.session(), self.app))
        w.open_backup()
        w.health_timer.stop()
        w.auto_backup_timer.stop()
        backup.create_auto_backup(self.con)
        gui = threading.get_ident()
        calls = []
        original = backup._sha256

        def observe(path):
            calls.append(threading.get_ident())
            return original(path)

        with mock.patch.object(workers, "SYNC", False), mock.patch.object(backup, "_sha256", observe):
            for check in (w.auto_backup_tick, w.refresh_health, w.pages["settings"].backup_tab.refresh):
                calls.clear()
                backup._proven.clear()
                check()
                self.assertTrue(wait_until(lambda: not workers._LIVE, timeout_ms=15000))
                self.assertTrue(calls)
                self.assertNotIn(gui, calls)
