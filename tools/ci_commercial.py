"""Exercise the built commercial executable and installer with disposable CI licenses."""
import json
import os
import secrets
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from morv.infra import license_state  # noqa: E402
from tools.license_owner import issue_token  # noqa: E402


def prepare(folder):
    folder.mkdir(parents=True, exist_ok=False)
    key = Ed25519PrivateKey.generate()
    public = key.public_key().public_bytes_raw()
    now = int(time.time())
    device = license_state.device_code()
    tokens = {"trial": issue_token(key, device, starts_at=now, days=2),
              "expired": issue_token(key, device, starts_at=now - 3 * 86400, days=1),
              "permanent": issue_token(key, device, starts_at=now, days=None)}
    (folder / "public.hex").write_text(public.hex(), encoding="ascii")
    (folder / "tokens.json").write_text(json.dumps(tokens), encoding="ascii")
    store = license_state.LicenseStore(public, device, license_state.state_path())
    store.activate(tokens["trial"])


def verify_install(folder):
    from PySide6.QtCore import qVersion

    from morv.core import security
    from morv.infra import paths, setup
    from morv.infra.db.bootstrap import open_main_db

    exe = ROOT / "dist/MorvTires/MorvTires.exe"
    setup_exe, = (ROOT / "dist").glob("MorvTires-Setup-TEST-ONLY-*.exe")
    tokens = json.loads((folder / "tokens.json").read_text(encoding="ascii"))
    public = bytes.fromhex((folder / "public.hex").read_text(encoding="ascii"))
    store = license_state.LicenseStore(public, license_state.device_code(), license_state.state_path())
    os.environ["MORV_DATA_DIR"] = str(folder / "shop")
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    with closing(open_main_db()) as con:
        setup.run_first_setup(con, shop_name="محل اختبار فقط", shop_phone="01000000000", shop_address="",
                              admin_username="ciadmin", admin_name="مدير اختبار",
                              admin_password="Aa1!" + secrets.token_urlsafe(24),
                              backup_password="Bb2!" + secrets.token_urlsafe(24),
                              recovery_key=security.new_recovery_key())
        expected = list(con.iterdump())

    def run(binary, *args, expected_code=0):
        result = subprocess.run([str(binary), *args], timeout=180, check=False)
        if result.returncode != expected_code:
            raise RuntimeError(f"{binary.name} exit={result.returncode}, expected={expected_code}")

    def assert_shop():
        with closing(sqlite3.connect(paths.db_path())) as con:
            assert con.execute("PRAGMA integrity_check").fetchone() == ("ok",)
            assert list(con.iterdump()) == expected

    install = folder / "installed"
    flags = ("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-", "/NOICONS", f"/DIR={install}")
    run(setup_exe, *flags)
    installed = install / exe.name
    run(installed, "--selfcheck")
    startup = (paths.data_dir() / "startup.txt").read_text(encoding="utf-8").split()
    expected_qt, = [line.split("==", 1)[1] for line in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()
                    if line.startswith("PySide6-Essentials==")]
    assert qVersion() == expected_qt
    assert f"qt={expected_qt}" in startup, startup
    print(f"DEP02_QT installed_exe={expected_qt}", flush=True)
    assert_shop()
    run(installed, "--trial-demo", "--selfcheck")
    assert (license_state.trial_data_dir() / paths.DB_FILE).is_file()
    assert_shop()
    store._save(tokens["expired"], int(time.time()))
    run(installed, "--selfcheck")
    assert_shop()
    old_dir = os.environ["MORV_DATA_DIR"]
    os.environ["MORV_DATA_DIR"] = str(folder / "denied-new-shop")
    run(installed, "--selfcheck", expected_code=1)
    assert not paths.db_path().exists()
    os.environ["MORV_DATA_DIR"] = old_dir
    store.activate(tokens["permanent"])
    run(installed, "--selfcheck")
    assert_shop()
    run(setup_exe, *flags)
    run(installed, "--selfcheck")
    assert_shop()
    before = license_state.state_path().read_bytes()
    uninstaller, = install.glob("unins*.exe")
    run(uninstaller, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART")
    assert_shop()
    assert license_state.state_path().read_bytes() == before
    print("OK: licensed executable, trial expiry, permanent activation, install/upgrade/uninstall preservation")


def main():
    if sys.platform != "win32" or not os.environ.get("RUNNER_TEMP"):
        raise SystemExit("Windows CI only")
    folder = Path(os.environ["RUNNER_TEMP"]) / "morv-license-ci"
    os.environ["LOCALAPPDATA"] = str(folder / "config")
    if sys.argv[1:] == ["prepare"]:
        prepare(folder)
    elif sys.argv[1:] == ["verify-install"]:
        verify_install(folder)
    else:
        raise SystemExit("Expected prepare or verify-install")
    return 0


if __name__ == "__main__":
    sys.exit(main())
