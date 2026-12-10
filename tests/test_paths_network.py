"""Check that network and synced data folders are recognised on every platform."""
import os
import unittest
from pathlib import Path, PureWindowsPath
from unittest.mock import patch

from morv.infra import paths

MOUNTS = ("/dev/sda1 / ext4 rw 0 0\n"
          "//nas/share /mnt/shop cifs rw 0 0\n"
          "server:/export /srv/nfs nfs4 rw 0 0\n"
          "tmpfs /run tmpfs rw 0 0\n")


class NetworkFolderTest(unittest.TestCase):
    def test_unc_and_sync_folders_are_recognised(self):
        self.assertTrue(paths.looks_synced_or_network(Path("\\\\server\\share\\morv")))
        self.assertTrue(paths.looks_synced_or_network(Path("/home/u/Dropbox/morv")))
        self.assertFalse(paths.looks_synced_or_network(Path("/home/u/.local/share/morv")))

    def test_network_mount_is_recognised_from_mount_table(self):
        self.assertTrue(paths._remote_mount("/mnt/shop/data", MOUNTS))
        self.assertTrue(paths._remote_mount("/srv/nfs", MOUNTS))
        self.assertFalse(paths._remote_mount("/home/u/data", MOUNTS))
        self.assertFalse(paths._remote_mount("/mnt/shopping", MOUNTS))
        self.assertFalse(paths._remote_mount("/mnt/shop", ""))
        nested = "//n/s /mnt cifs rw 0 0\n/dev/x /mnt/a ext4 rw 0 0\n"
        self.assertFalse(paths._remote_mount("/mnt/a/b", nested))
        self.assertTrue(paths._remote_mount("/mnt/other", nested))

    @unittest.skipIf(os.name == "nt", "mount table is read on Linux only")
    def test_linux_path_uses_the_mount_table(self):
        with patch.object(paths, "_mount_table", return_value=MOUNTS), patch.object(paths.sys, "platform", "linux"):
            self.assertTrue(paths.looks_synced_or_network(Path("/mnt/shop/data")))
            self.assertFalse(paths.looks_synced_or_network(Path("/home/u/data")))

    @unittest.skipIf(os.name == "nt", "mount table is read on Linux only")
    def test_unresponsive_mount_is_treated_as_network_without_hanging(self):
        import threading
        import time
        release = threading.Event()
        self.addCleanup(release.set)
        with patch.object(paths, "_RESOLVE_SECONDS", 0.2), patch.object(paths.sys, "platform", "linux"), \
                patch.object(Path, "resolve", lambda self, *a, **k: (release.wait(10), self)[1]):
            started = time.monotonic()
            self.assertTrue(paths.looks_synced_or_network(Path("/mnt/dead/data")))
            self.assertLess(time.monotonic() - started, 2)

    def test_mapped_windows_drive_is_recognised(self):
        with patch.object(paths.sys, "platform", "win32"), patch.object(paths, "_drive_is_remote", return_value=True):
            self.assertTrue(paths.looks_synced_or_network(PureWindowsPath("Z:\\morv")))
        with patch.object(paths.sys, "platform", "win32"), patch.object(paths, "_drive_is_remote", return_value=False):
            self.assertFalse(paths.looks_synced_or_network(PureWindowsPath("C:\\morv")))


if __name__ == "__main__":
    unittest.main()
