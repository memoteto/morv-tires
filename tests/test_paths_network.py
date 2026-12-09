"""Check that network and synced data folders are recognised on every platform."""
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
        with patch.object(paths, "_mount_table", return_value=MOUNTS), patch.object(paths.sys, "platform", "linux"):
            self.assertTrue(paths.looks_synced_or_network(Path("/mnt/shop/data")))
            self.assertTrue(paths.looks_synced_or_network(Path("/srv/nfs")))
            self.assertFalse(paths.looks_synced_or_network(Path("/home/u/data")))
            self.assertFalse(paths.looks_synced_or_network(Path("/mnt/shopping")))

    def test_unreadable_mount_table_is_not_an_error(self):
        with patch.object(paths, "_mount_table", return_value=""), patch.object(paths.sys, "platform", "linux"):
            self.assertFalse(paths.looks_synced_or_network(Path("/mnt/shop")))

    def test_mapped_windows_drive_is_recognised(self):
        with patch.object(paths.sys, "platform", "win32"), patch.object(paths, "_drive_is_remote", return_value=True):
            self.assertTrue(paths.looks_synced_or_network(PureWindowsPath("Z:\\morv")))
        with patch.object(paths.sys, "platform", "win32"), patch.object(paths, "_drive_is_remote", return_value=False):
            self.assertFalse(paths.looks_synced_or_network(PureWindowsPath("C:\\morv")))


if __name__ == "__main__":
    unittest.main()
