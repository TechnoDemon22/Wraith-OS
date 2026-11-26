"""wraith-persist: which disks it accepts, and the commands it runs.

Nothing here touches real disks: lsblk's view, /proc/mounts and every
command are replaced with fakes.
"""

import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import helpers

persist = helpers.load_script("wraith-persist")

GB = 1 << 30


def disk(name, size=30 * GB, children=None, model="VBOX HARDDISK", **extra):
    return {"name": name, "type": "disk", "size": size, "model": model, "tran": "sata",
            "rm": False, "fstype": None, "pttype": None, "label": None, "mountpoint": None,
            "children": children or [], **extra}


def part(name, **extra):
    return {"name": name, "type": "part", "size": 30 * GB, "fstype": None, "label": None,
            "mountpoint": None, **extra}


CDROM = {"name": "/dev/sr0", "type": "rom", "size": 5 * GB, "model": "CD-ROM", "children": []}
LIVE_MOUNTS = {"/run/live/medium": "/dev/sr0", "/": "overlay"}


class Recorder:
    """Stands in for run(): records commands, and lets sfdisk "create" the partition."""

    def __init__(self, devices):
        self.devices = devices
        self.commands = []
        self.mountpoint = None

    def run(self, cmd, **kwargs):
        self.commands.append((cmd, kwargs.get("input")))
        if cmd[0] == "sfdisk":
            target = next(d for d in self.devices if d["name"] == cmd[-1])
            name = target["name"] + ("p1" if target["name"][-1].isdigit() else "1")
            target["children"] = [part(name)]
        if cmd[0] == "mount":
            self.mountpoint = cmd[-1]

    def names(self):
        return [cmd[0] if cmd[0] not in ("cryptsetup", "wipefs") else " ".join(cmd[:2]) for cmd, _ in self.commands]


class PersistTests(unittest.TestCase):
    def setUp(self):
        self.devices = [CDROM, disk("/dev/sda")]
        self.mount_table = dict(LIVE_MOUNTS)
        self.recorder = Recorder(self.devices)
        patches = [
            mock.patch.object(persist, "block_devices", lambda: self.devices),
            mock.patch.object(persist, "mounts", lambda: self.mount_table),
            mock.patch.object(persist, "run", self.recorder.run),
            mock.patch.object(persist.os, "geteuid", lambda: 0),
            mock.patch.object(persist.time, "sleep", lambda _s: None),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def main(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = persist.main(list(args))
        return code, out.getvalue(), err.getvalue()

    # -- setting up a disk ------------------------------------------------------

    def test_sets_up_an_empty_disk(self):
        code, out, err = self.main("/dev/sda", "--yes")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.recorder.names(),
                         ["wipefs --all", "sfdisk", "udevadm", "udevadm", "mkfs.ext4", "udevadm", "mount", "umount"])
        sfdisk_input = self.recorder.commands[1][1]
        self.assertIn("label: gpt", sfdisk_input)
        self.assertIn('name="persistence"', sfdisk_input)
        mkfs = self.recorder.commands[4][0]
        self.assertEqual(mkfs[-3:], ["-L", "persistence", "/dev/sda1"])
        mount = self.recorder.commands[6][0]
        self.assertEqual(mount[:4], ["mount", "-t", "ext4", "/dev/sda1"])
        conf = Path(self.recorder.mountpoint, "persistence.conf")
        self.assertEqual(conf.read_text(), "/ union\n")
        self.assertIn("Live system with persistence", out)

    def test_nvme_partition_name_and_short_disk_name(self):
        self.devices.append(disk("/dev/nvme0n1", model="Samsung SSD"))
        with mock.patch.object(persist.os.path, "realpath", lambda p: p):
            code, _out, err = self.main("nvme0n1", "--yes")
        self.assertEqual(code, 0, err)
        mkfs = next(cmd for cmd, _ in self.recorder.commands if cmd[0] == "mkfs.ext4")
        self.assertEqual(mkfs[-1], "/dev/nvme0n1p1")

    def test_encrypted_setup(self):
        with tempfile.NamedTemporaryFile("w", suffix=".key") as key:
            key.write("correct horse")
            key.flush()
            code, out, err = self.main("/dev/sda", "--yes", "--encrypt", "--key-file", key.name)
        self.assertEqual(code, 0, err)
        self.assertEqual(self.recorder.names(),
                         ["wipefs --all", "sfdisk", "udevadm", "udevadm", "cryptsetup luksFormat", "cryptsetup open",
                          "mkfs.ext4", "udevadm", "mount", "umount", "cryptsetup close"])
        luks_format = self.recorder.commands[4][0]
        self.assertIn("--key-file", luks_format)
        self.assertEqual(luks_format[-1], "/dev/sda1")
        mkfs = self.recorder.commands[6][0]
        self.assertEqual(mkfs[-1], "/dev/mapper/wraith-persistence")
        self.assertIn("encrypted persistence", out)

    def test_wipe_erases_old_partitions_first(self):
        self.devices[1] = disk("/dev/sda", pttype="gpt", children=[part("/dev/sda1", fstype="ntfs")])
        code, _out, err = self.main("/dev/sda", "--yes")
        self.assertEqual(code, 1)
        self.assertIn("--wipe", err)
        self.assertEqual(self.recorder.commands, [])

        code, _out, err = self.main("/dev/sda", "--yes", "--wipe")
        self.assertEqual(code, 0, err)
        wiped = [cmd[-1] for cmd, _ in self.recorder.commands if cmd[0] == "wipefs"]
        self.assertEqual(wiped, ["/dev/sda1", "/dev/sda"])

    # -- refusals ------------------------------------------------------------------

    def assert_refused(self, args, message):
        code, _out, err = self.main(*args)
        self.assertEqual(code, 1, err)
        self.assertIn(message, err)
        self.assertEqual(self.recorder.commands, [], "nothing may run when refusing")

    def test_refuses_the_live_medium(self):
        self.devices.append(disk("/dev/sdb", model="USB stick", tran="usb", pttype="dos",
                                 children=[part("/dev/sdb1", fstype="iso9660")]))
        self.mount_table["/run/live/medium"] = "/dev/sdb1"
        self.assert_refused(["/dev/sdb", "--yes", "--wipe"], "holds the running live system")

    def test_refuses_mounted_disks(self):
        self.devices[1]["children"] = [part("/dev/sda1", fstype="ext4", mountpoint="/media/data")]
        self.assert_refused(["/dev/sda", "--yes", "--wipe"], "in use (/dev/sda1 mounted)")

    def test_refuses_active_persistence(self):
        self.devices[1]["children"] = [part("/dev/sda1", fstype="ext4", label="persistence")]
        self.mount_table["/run/live/persistence/sda1"] = "/dev/sda1"
        self.assert_refused(["/dev/sda", "--yes", "--wipe"], "in use")

    def test_refuses_partitions_cdroms_and_small_disks(self):
        self.devices[1]["children"] = [part("/dev/sda1")]
        self.assert_refused(["/dev/sda1", "--yes", "--wipe"], "is a partition. Give the whole disk, /dev/sda")
        self.assert_refused(["/dev/sr0", "--yes"], "CD/DVD drive")
        self.devices.append(disk("/dev/sdc", size=512 << 20))
        self.assert_refused(["/dev/sdc", "--yes"], "too small")
        self.assert_refused(["/dev/sdz", "--yes"], "no disk called /dev/sdz")

    def test_needs_root_and_confirmation(self):
        with mock.patch.object(persist.os, "geteuid", lambda: 1000):
            self.assert_refused(["/dev/sda"], "run it as root")
        with mock.patch.object(persist.sys.stdin, "isatty", lambda: False):
            self.assert_refused(["/dev/sda"], "add --yes")
        with mock.patch.object(persist.sys.stdin, "isatty", lambda: True), \
                mock.patch("builtins.input", lambda _prompt: "sdb"):
            self.assert_refused(["/dev/sda"], "cancelled")
        with mock.patch.object(persist.sys.stdin, "isatty", lambda: True), \
                mock.patch("builtins.input", lambda _prompt: "sda"):
            code, _out, err = self.main("/dev/sda")
        self.assertEqual(code, 0, err)

    def test_key_file_needs_encrypt(self):
        self.assert_refused(["/dev/sda", "--yes", "--key-file", "/tmp/k"], "only goes with --encrypt")

    def test_retries_while_the_partition_reappears(self):
        attempts = []

        def flaky(cmd, **kwargs):
            self.recorder.run(cmd, **kwargs)
            if cmd[0] == "mount":
                attempts.append(cmd)
                if len(attempts) < 3:
                    raise persist.subprocess.CalledProcessError(32, cmd)
        with mock.patch.object(persist, "run", flaky):
            code, _out, err = self.main("/dev/sda", "--yes")
        self.assertEqual(code, 0, err)
        self.assertEqual(len(attempts), 3)

    def test_failed_command_is_reported(self):
        def failing(cmd, **kwargs):
            self.recorder.run(cmd, **kwargs)
            if cmd[0] == "mkfs.ext4":
                raise persist.subprocess.CalledProcessError(1, cmd)
        with mock.patch.object(persist, "run", failing):
            code, _out, err = self.main("/dev/sda", "--yes")
        self.assertEqual(code, 1)
        self.assertIn("mkfs.ext4", err)

    # -- listing --------------------------------------------------------------------

    def test_list(self):
        self.devices.append(disk("/dev/sdb", model="SanDisk", tran="usb", pttype="dos",
                                 children=[part("/dev/sdb1", fstype="vfat")]))
        self.devices.append(disk("/dev/zram0", model=None))
        self.devices.append(disk("/dev/fd0", size=4096, model=None))
        code, out, _err = self.main()
        self.assertEqual(code, 0)
        self.assertIn("Persistence: off", out)
        self.assertRegex(out, r"/dev/sda .*VBOX HARDDISK\s+empty")
        self.assertRegex(out, r"/dev/sdb .*SanDisk \(USB\)\s+has data \(needs --wipe\)")
        self.assertNotIn("zram", out)
        self.assertNotIn("fd0", out)
        self.assertNotIn("sr0", out)

        self.mount_table["/run/live/persistence/sda1"] = "/dev/sda1"
        self.devices[1]["children"] = [part("/dev/sda1", fstype="ext4", label="persistence")]
        code, out, _err = self.main("--list")
        self.assertIn("Persistence: ON, changes are saved on /dev/sda1", out)
        self.assertRegex(out, r"/dev/sda .*in use")


if __name__ == "__main__":
    unittest.main()
