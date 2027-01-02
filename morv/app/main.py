"""App entry: logging, database, first-run setup, login, main window."""
import os
import subprocess
import sys
import time

T_START = time.perf_counter()


SELFCHECK = "--selfcheck"
EIR_PREPARE = "--eir-prepare"
# --smoke was removed: a shipped build must never create a known administrator, whatever it is passed


def _selfcheck(argv, con, paths) -> int:
    """Proves a built copy opens its database and raises Qt, creating neither a shop nor a user."""
    from PySide6.QtCore import qVersion
    from PySide6.QtWidgets import QApplication

    from morv import APP_NAME
    from morv.infra import setup
    from morv.ui import theme
    app = QApplication(argv)
    app.setApplicationName(APP_NAME)
    theme.apply(app, False)
    if setup.is_complete(con):
        from morv.ui.login import LoginDialog
        dialog = LoginDialog(con)
    else:
        from morv.ui.setup_wizard import SetupWizard
        dialog = SetupWizard(con)
    ok = dialog.sizeHint().isValid() and bool(theme.pick_font().family())
    ms = (time.perf_counter() - T_START) * 1000
    (paths.data_dir() / "startup.txt").write_text(
        f"{'ok' if ok else 'fail'} {ms:.0f}ms qt={qVersion()}\n", encoding="utf-8")
    from morv.ui.widgets import dispose
    dispose(dialog, app)
    return 0 if ok else 1


AUTO_COPIES_LIMIT = 60      # Seconds a restore or a new session waits for a running copy to reach a safe point


def _startup_error(argv, title, message) -> int:
    """Style startup failures before shop settings or the normal Qt bootstrap are available."""
    from PySide6.QtWidgets import QApplication
    from morv.ui import theme, widgets

    app = QApplication.instance() or QApplication(argv)
    theme.load_bundled_fonts()
    theme.apply(app)
    widgets.info(None, title, message, error=True)
    del app
    return 1


def _cannot_open(argv, error) -> int:
    from morv.infra.db.migrator import MigrationError

    if isinstance(error, PermissionError):
        return _startup_error(argv, "حماية بيانات المحل",
                              f"{error}\n\nتعذّر التحقق من صلاحيات الملفات. لا تحذف أي ملف، وتواصل مع الدعم الفني.")
    detail = str(error)
    if isinstance(error, MigrationError) and "غير موجودة في هذا الإصدار" in detail:
        detail += "\n\nثبّت أحدث إصدار أو استعد نسخة احتياطية متوافقة."
    return _startup_error(argv, "تعذّر فتح بيانات المحل", detail)


def _cannot_back_up(argv, error) -> int:
    """A failed safety copy stops start-up before any data upgrade, and says why."""
    return _startup_error(argv, "تعذّر فتح بيانات المحل",
                          f"{error}\n\nتعذّر حفظ نسخة أمان قبل ترقية البيانات، فلم تبدأ الترقية "
                          "ولم يتغيّر شيء في بياناتك. لا تحذف أي ملف من مجلد البيانات، "
                          "وأبلغ الدعم الفني.")


def _restore_damaged(argv, license_gate, reason) -> int:
    """Before login: offers the verified restore of a damaged database, then starts the program again."""
    from PySide6.QtWidgets import QApplication, QDialog

    from morv.infra import paths
    from morv.infra.logs import log
    from morv.ui import theme
    from morv.ui.damaged_restore import DamagedRestoreDialog
    from morv.ui.widgets import dispose

    log.error("قاعدة بيانات المحل تالفة: %s", reason)
    app = QApplication.instance() or QApplication(argv)
    theme.load_bundled_fonts()
    theme.apply(app)
    dlg = DamagedRestoreDialog(paths.db_path(), reason, license_gate)
    try:
        accepted = dlg.exec() == QDialog.DialogCode.Accepted
        kept = dlg.kept
    finally:
        dispose(dlg, app)
    if not accepted:
        return 1
    log.info("استُعيدت بيانات تالفة؛ نسخة الفحص: %s", kept)
    _relaunch()
    return 0


def _relaunch() -> None:
    if getattr(sys, "frozen", False):
        subprocess.Popen([sys.executable])
    else:
        subprocess.Popen([sys.executable, sys.argv[0]])


def _mark(log, label: str) -> None:
    log.info("startup %s %.0fms", label, (time.perf_counter() - T_START) * 1000)


def _restore_allowed(license_gate, warn) -> bool:
    from morv.core.licensing import LicenseError

    if license_gate is not None:
        try:
            license_gate.require_write()
        except LicenseError as e:
            warn(str(e))
            return False
    return True


def commercial_main(trusted_public_key: bytes, argv: list[str] | None = None) -> int:
    """The commercial launcher pins the public key and never falls back to unlicensed operation."""
    from contextlib import ExitStack

    from morv.core.licensing import LicenseError
    from morv.infra.license_gate import owned_gate

    argv = list(sys.argv if argv is None else argv)
    if EIR_PREPARE in argv[1:]:
        return main(argv)
    if not isinstance(trusted_public_key, bytes) or len(trusted_public_key) != 32:
        return _startup_error(argv, "الترخيص", "مفتاح التحقق الخاص بالإصدار غير صالح")
    with ExitStack() as stack:
        try:
            gate = stack.enter_context(owned_gate(trusted_public_key, wait=4.0))
        except (LicenseError, OSError) as e:
            return _startup_error(argv, "الترخيص", str(e))
        if "--trial-demo" not in argv[1:]:
            return main(argv, license_gate=gate)
        from morv.infra.license_state import trial_data_dir

        folder = trial_data_dir()
        if folder.is_symlink() or (folder / "morv_tires.db").is_symlink():
            return _startup_error(argv, "مساحة العرض", "مسار البيانات التجريبية غير آمن")
        previous = os.environ.get("MORV_DATA_DIR")
        os.environ["MORV_DATA_DIR"] = str(folder)
        try:
            return main([arg for arg in argv if arg != "--trial-demo"], license_gate=gate)
        finally:
            if previous is None:
                os.environ.pop("MORV_DATA_DIR", None)
            else:
                os.environ["MORV_DATA_DIR"] = previous


def _activation_prompt(argv, gate, allow_continue):
    from PySide6.QtWidgets import QApplication, QDialog

    from morv.ui import theme
    from morv.ui.license_dialog import LicenseDialog
    from morv.ui.widgets import dispose

    app = QApplication.instance() or QApplication(argv)
    theme.load_bundled_fonts()
    theme.apply(app)
    dlg = LicenseDialog(gate, allow_continue=allow_continue)
    try:
        accepted = dlg.exec() == QDialog.DialogCode.Accepted
        proceed = accepted or dlg.continue_readonly
    finally:
        dispose(dlg, app)
    return app, proceed


def _license_open_error(argv, error) -> int:
    """Older schemas must not migrate without a license, but encrypted recovery stays available."""
    from morv.infra import backup, paths

    source = paths.db_path()
    if not source.is_file() or source.stat().st_size == 0:
        return _startup_error(argv, "الترخيص", str(error))
    from PySide6.QtWidgets import QApplication, QDialog

    from morv.ui import theme, widgets
    from morv.ui.settings_page import SecretDialog

    app = QApplication.instance() or QApplication(argv)
    theme.load_bundled_fonts()
    theme.apply(app)
    if widgets.ask(None, "الترخيص", f"{error}\n\nهل تريد حفظ نسخة مشفّرة من بياناتك الحالية؟"):
        dlg = SecretDialog("حفظ نسخة مشفّرة", "كلمة مرور النسخ أو مفتاح الاسترداد")
        if dlg.exec() == QDialog.DialogCode.Accepted:
            try:
                result = backup.export_encrypted_readonly(source, paths.backups_dir(), dlg.secret)
            except backup.BackupError as e:
                widgets.info(None, "النسخ الاحتياطي", str(e), error=True)
            else:
                widgets.info(None, "النسخ الاحتياطي", f"حُفظت النسخة المشفّرة: {result.path.name}")
        widgets.dispose(dlg, app)
    del app
    return 1


def main(argv: list[str] | None = None, *, license_gate=None) -> int:
    argv = list(sys.argv if argv is None else argv)
    if EIR_PREPARE in argv[1:]:     # background helper: no instance lock, no migrations, no Qt
        from morv.infra import eir_worker
        return eir_worker.main(argv)
    unknown = [a for a in argv[1:] if a.startswith("-") and a != SELFCHECK]
    if unknown:
        if sys.stderr is not None:      # A windowed build has no streams; writing to one would hang it
            sys.stderr.write("وسيطة غير معروفة: " + " ".join(unknown) + "\n")
        return 2
    from morv.infra import paths
    from morv.infra.db.connection import bind_live_license

    try:
        database = paths.db_path()
    except OSError as e:
        return _startup_error(argv, "حماية بيانات المحل", str(e))
    with bind_live_license(database, license_gate):
        from morv.infra.backup import BackupError
        try:
            return _run(argv, license_gate)
        except BackupError as error:
            return _cannot_open(argv, error)


def _run(argv, license_gate) -> int:
    selfcheck = SELFCHECK in argv
    import sqlite3

    from morv.core.licensing import LicenseError
    from morv.infra import paths, private_files
    from morv.infra.backup import BackupError, database_damage, recover_interrupted_restore
    from morv.infra.db.bootstrap import open_main_db
    from morv.infra.db.connection import UnsafeDatabase
    from morv.infra.db.migrator import MigrationError
    from morv.infra.logs import log, setup_logging

    try:
        setup_logging()
    except OSError as e:
        return _startup_error(argv, "حماية بيانات المحل", str(e))
    log.info("startup selfcheck=%s %s", selfcheck, private_files.initialize_owner())
    from morv.infra import instance_lock
    if not instance_lock.acquire(paths.data_dir(), wait=4.0):      # a relaunch may overlap a closing copy
        return _startup_error(argv, "البرنامج يعمل بالفعل",
                              "نسخة أخرى من البرنامج تعمل على بيانات المحل نفسها. أغلقها أولًا، "
                              "فتشغيل نسختين قد يُتلف البيانات.")
    _mark(log, "logging_ready")
    try:
        recovered = recover_interrupted_restore(paths.db_path())
    except BackupError as e:
        log.exception("تعذّر إكمال استعادة منقطعة")
        return _startup_error(argv, "استعادة غير مكتملة", f"{e}\n\nلم يتغيّر شيء في بياناتك.")
    if recovered:
        log.warning("استعادة انقطعت في المرة السابقة: %s", recovered)
    from morv.infra.license_state import trial_data_dir

    trial_demo = license_gate is not None and paths.data_dir().resolve() == trial_data_dir().resolve()
    activation_app = None
    if license_gate is not None and not selfcheck and not license_gate.can_write():
        activation_app, proceed = _activation_prompt(argv, license_gate, paths.db_path().is_file())
        if not proceed:
            return 0
    from morv.core.whatsapp import WhatsAppError
    from morv.infra.whatsapp_attachments import cleanup_abandoned_pdfs

    try:
        removed = cleanup_abandoned_pdfs()
        if removed:
            log.info("Abandoned WhatsApp PDF staging folders removed: %s", removed)
    except WhatsAppError:
        log.warning("تعذر تنظيف بعض ملفات واتساب المؤقتة؛ لم تُمس ملفات المستخدم")
    offer_restore = not selfcheck and not trial_demo
    damage = database_damage(paths.db_path()) if offer_restore else None
    if damage:
        return _restore_damaged(argv, license_gate, damage)
    try:
        con = open_main_db(license_gate=license_gate)
    except LicenseError as e:
        if selfcheck:
            return 1
        return _license_open_error(argv, e)
    except BackupError as e:
        log.exception("تعذّرت النسخة الاحتياطية قبل ترقية قاعدة البيانات")
        return _cannot_back_up(argv, e)
    except (OSError, UnsafeDatabase) as e:
        log.exception("تعذّر التحقق من مسار قاعدة البيانات")
        return _cannot_open(argv, e)
    except (MigrationError, sqlite3.DatabaseError) as e:
        log.exception("تعذّر فتح قاعدة البيانات")
        damage = database_damage(paths.db_path()) if offer_restore else None
        if damage:
            return _restore_damaged(argv, license_gate, damage)
        return _cannot_open(argv, e)
    _mark(log, "db_opened")
    if selfcheck:
        code = _selfcheck(argv, con, paths)
        con.close()
        return code

    from PySide6.QtCore import QLocale, QTimer
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication, QDialog
    from shiboken6 import isValid

    from morv import APP_NAME
    from morv.infra import backup, backup_job, eir_cache, eir_worker, keystore, setup, users, vault
    from morv.ui import theme, workers
    from morv.ui.login import LoginDialog
    from morv.ui.session import Session
    from morv.ui.setup_wizard import SetupWizard
    from morv.ui.shell import MainWindow
    from morv.ui.widgets import dispose
    _mark(log, "imports_done")

    QLocale.setDefault(QLocale("en_US"))   # Latin digits whatever the system locale
    app = activation_app or QApplication(argv)
    app.setApplicationName(APP_NAME)
    app.setWindowIcon(QIcon(str(theme.ASSETS_DIR / "app_icon.ico")))
    theme.apply(app, False)

    if paths.looks_synced_or_network(paths.data_dir()):
        # Owner rule: cloud sync can corrupt a live SQLite file. Warn, never block.
        from morv.ui.widgets import info
        log.warning("مجلد البيانات داخل مجلد مزامنة أو شبكة: %s", paths.data_dir())
        info(None, "تحذير: مكان البيانات",
             "مجلد بيانات البرنامج يقع داخل مجلد مزامنة (مثل OneDrive أو Google Drive) أو مجلد شبكة.\n"
             "المزامنة أثناء العمل قد تُتلف قاعدة البيانات. انقل البيانات إلى مجلد محلي عادي.", error=True)

    # First run, or restore on a new device; resumes an interrupted one
    if not setup.is_complete(con):
        if license_gate is not None and not license_gate.can_write():
            from morv.ui.widgets import info
            info(None, "الترخيص", "يلزم ترخيص سارٍ لإكمال إعداد المحل. لم تتغير بياناتك.", error=True)
            con.close()
            return 1
        wiz = SetupWizard(con, trial_demo=trial_demo)
        if wiz.exec() != QDialog.DialogCode.Accepted:
            con.close()
            return 0
        if wiz.result_kind == "restore":
            con.close()
            try:
                safety = backup.restore_file(paths.db_path(), wiz.restore_path, secret=wiz.restore_secret,
                                             license_gate=license_gate)
            except (backup.BackupError, vault.VaultError) as e:
                # Restore is atomic: nothing changed. Close; the wizard returns on next start.
                log.exception("فشلت الاستعادة على جهاز جديد")
                from morv.ui.widgets import info
                info(None, "الاستعادة", f"لم تتم الاستعادة ولم يتغير شيء: {e}\nافتح البرنامج وأعد المحاولة.", error=True)
                return 1
            con = open_main_db(license_gate=license_gate)
            try:
                backup.relink_device(con, wiz.restore_secret)   # Writes the key fingerprint into an old keyring
            except (backup.BackupError, vault.VaultError) as e:
                log.warning("استُعيدت البيانات لكن تعذّر ربط الجهاز: %s", e)
            users.audit(con, None, "backup.restore", None, None,
                        f"استعادة على جهاز جديد من {wiz.restore_path}" + (f" (نسخة أمان: {safety.name})" if safety else ""))
            log.info("استعادة على جهاز جديد من %s", wiz.restore_path)

    state = {"con": con, "window": None, "code": 0, "eir": eir_worker.Preparer()}

    def copies_ended(limit: float) -> bool:
        """True once every background copy (work-time and start-up) has ended, so none holds the data."""
        if not backup_job.stop_all_background(limit):
            return False
        runner = state.get("runner")
        return runner is None or not isValid(runner) or not runner.isRunning() or runner.wait(int(limit * 1000))

    def do_restore(path: str, secret: str | None) -> None:
        from morv.ui.widgets import info

        if trial_demo:
            info(state["window"], "الاستعادة", "لا تُستعاد بيانات المحل في مساحة العرض التجريبية.", error=True)
            return
        if not _restore_allowed(license_gate, lambda message: info(state["window"], "الترخيص", message, error=True)):
            return
        dek = keystore.load_dek() if secret is None else None
        if dek is None and secret is None:
            from morv.ui.widgets import info
            info(state["window"], "الاستعادة", "مفتاح الجهاز مفقود؛ أعد ربط الجهاز أولًا من تبويب النسخ الاحتياطي", error=True)
            return
        win = state["window"]
        if state.get("restoring"):                  # A second request while the first still runs: ignored
            return
        if not win.confirm_leave(restore=True):     # The restart that follows would drop any unposted invoice
            return
        state["restoring"] = True
        win.setEnabled(False)                       # No click or close can enter while the copy stops and the swap runs
        startup_remaining = win.startup_timer.remainingTime()
        win.startup_timer.stop()
        if not win.stop_auto_backup() or not copies_ended(AUTO_COPIES_LIMIT):   # A copy still holds the data
            win.setEnabled(True)
            win.resume_auto_backup()
            if startup_remaining >= 0:
                win.startup_timer.start(startup_remaining)
            state["restoring"] = False
            info(win, "الاستعادة", "نسخة احتياطية قيد الكتابة لم تتوقف بعد؛ لم تتم الاستعادة ولم يتغيّر شيء. "
                 "أعد المحاولة بعد لحظات.", error=True)
            return
        restoring_user = win.session.user
        win.health_timer.stop()
        win.hide()
        state["eir"].stop()
        workers.wait_all()
        state["con"].close()
        try:
            backup.restore_file(paths.db_path(), path, secret=secret, dek=dek, license_gate=license_gate,
                                by=restoring_user)
            log.info("تمت الاستعادة من %s", path)
        except backup.RestoreRecordError as e:
            log.warning("%s", e)
            from morv.ui.widgets import info
            info(None, "الاستعادة", str(e), error=True)   # The swap happened: the program restarts below
        except Exception as e:   # noqa: BLE001 - any failure here must reach the user
            # restore_file is atomic: a failure lands before the swap, so the database stands
            log.exception("فشلت الاستعادة")
            state["con"] = open_main_db(license_gate=license_gate)
            win.session.con = state["con"]
            from morv.ui.widgets import info
            info(None, "الاستعادة", f"لم تتم الاستعادة، والبيانات الحالية كما هي: {e}", error=True)
            win.setEnabled(True)
            win.show()
            win.health_timer.start()
            win.resume_auto_backup()
            if startup_remaining >= 0:
                win.startup_timer.start(startup_remaining)
            state["restoring"] = False
            state["eir"].start()
            return
        _relaunch()
        app.quit()

    def do_logout() -> None:
        win = state["window"]
        if win is None:         # a second request while the first one is still closing the window
            return
        state["window"] = None
        state["eir"].stop()
        win.health_timer.stop()
        # Qt quits when the last window closes; that quit would reject the login dialog shown next.
        app.setQuitOnLastWindowClosed(False)
        if not win.close():
            state["window"] = win
            app.setQuitOnLastWindowClosed(True)
            win.health_timer.start()
            state["eir"].start()
            return
        QTimer.singleShot(0, lambda: back_to_login(win))

    def release_window(window) -> None:
        """Destroy a window after its backup thread ended; Qt aborts on a running child thread."""
        if window is not None:
            window.stop_session()
            if window.closing_copy_pending:
                state["closing_copy_pending"] = True
        runner = state.get("runner")
        if runner is not None and isValid(runner):
            # Normal closes were gated by closeEvent. A direct app.quit() can bypass it.
            runner.wait()
        state.pop("runner", None)
        if not state.get("closing_copy_pending") and not backup_job.stop_all_background(30):
            log.warning("النسخة التلقائية ما زالت تعمل عند إغلاق النافذة")
        workers.wait_all()
        dispose(window, app)

    def open_login_when_copies_end(deadline: float) -> None:
        """No new session, restore or swap of the data beside a copy that still runs; the wait is bounded.

        The copy is told to stop at its next safe point (nothing half-written is ever published). If it still
        runs at the deadline the program ends instead: a copy cut off then leaves only temporary files, which
        the next start sweeps, and the data and every published copy stay whole.
        """
        try:
            if backup.background_running() and not copies_ended(0.2):
                if time.monotonic() < deadline:
                    QTimer.singleShot(500, lambda: open_login_when_copies_end(deadline))
                    return
                log.warning("نسخة احتياطية ما زالت تُكتب بعد المهلة؛ يُغلق البرنامج بدل فتح جلسة جديدة")
                app.setQuitOnLastWindowClosed(True)
                _startup_error(argv, "نسخة احتياطية قيد الكتابة",
                               "ما زالت نسخة احتياطية تُكتب ولا يمكن بدء جلسة جديدة بجانبها. لم يتغيّر شيء في "
                               "بياناتك ولا في نسخك. شغّل البرنامج من جديد بعد لحظات.")
                app.exit(0)
                return
            show_login()
        except Exception as e:  # noqa: BLE001 - Qt swallows slot errors and the program would hang
            login_failed(e)

    def login_failed(e: Exception) -> None:
        log.exception("تعذّرت العودة إلى شاشة الدخول بعد تسجيل الخروج")
        app.setQuitOnLastWindowClosed(True)
        try:
            _startup_error(argv, "تعذّر فتح البرنامج",
                           f"{e}\n\nتعذّر فتح شاشة الدخول بعد تسجيل الخروج، وسيُغلق البرنامج. "
                           "لم يتغيّر شيء في بياناتك. شغّل البرنامج من جديد، "
                           "وإن تكرر ذلك فأبلغ الدعم الفني.")
        finally:        # the program must end even when the message cannot be shown
            app.exit(1)

    def back_to_login(closed_window) -> None:
        try:
            pending = closed_window.closing_copy_pending
            release_window(closed_window)       # runs outside the slot that asked to log out
            if pending:
                # A timed-out writer has no Qt parent and must not overlap the next session.
                app.setQuitOnLastWindowClosed(True)
                _startup_error(argv, "نسخة احتياطية قيد الكتابة",
                               "انتهت مهلة نسخة الإغلاق. سيُغلق البرنامج لتجنب بدء جلسة أثناء الكتابة.")
                app.exit(0)
                return
            open_login_when_copies_end(time.monotonic() + AUTO_COPIES_LIMIT)
        except Exception as e:  # noqa: BLE001 - Qt swallows slot errors and the program would hang
            login_failed(e)

    def show_login() -> bool:
        """False when the login was cancelled; start-up then skips the event loop."""
        dlg = LoginDialog(state["con"])
        _mark(log, "login_shown")
        if dlg.exec() != QDialog.DialogCode.Accepted:
            app.quit()      # no effect before the loop runs, so start-up checks the flag
            return False
        user = dlg.user
        _mark(log, "login_accepted")
        session = Session(state["con"], user, on_logout=do_logout, on_restore=do_restore,
                          license_gate=license_gate, trial_demo=trial_demo)
        window = MainWindow(session, app)
        _mark(log, "window_built")
        state["window"] = window
        window.showMaximized()
        _mark(log, "window_shown")
        app.setQuitOnLastWindowClosed(True)     # closing this window ends the program again
        eir_cache.enable()
        window.startup_timer.timeout.connect(lambda: _scheduled(window, session))
        window.startup_timer.start(1500)
        timer = QTimer(window, singleShot=True)
        timer.timeout.connect(state["eir"].start)
        timer.start(10_000)
        return True

    def _scheduled(window, session) -> None:
        if state["window"] is not window or window._closing or state.get("restoring"):
            return
        from morv.ui.backup_runner import BackupRunner
        runner = BackupRunner(session.user.username, window, license_gate=license_gate)
        state["runner"] = window.startup_backup = runner
        runner.done.connect(lambda lines: _scheduled_done(window, lines))
        runner.start()

    def _scheduled_done(window, lines) -> None:
        for line in lines:
            log.info("نسخ مجدول: %s", line)
        if state["window"] is window and not window._closing and not state.get("restoring"):
            window.refresh_backup_views()

    code = app.exec() if show_login() else 0
    state["eir"].stop()
    release_window(state["window"])
    state["window"] = None
    if state["con"]:
        try:
            state["con"].close()
        except Exception:   # noqa: BLE001 - the restore may have closed it
            pass
    log.info("إغلاق البرنامج")
    return code

