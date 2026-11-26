"""tools/wsl-build.sh in a simulated WSL + Windows setup.

Windows programs (powershell.exe, cmd.exe, wslpath, VBoxManage.exe), sudo,
apt-get and the real build are replaced by small fakes that log their
arguments; Windows drive paths point into a temp dir.
"""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import helpers

FAKE_BUILD = """#!/bin/sh
echo "build.sh $*" >>"$FAKE_LOG"
echo "HOST_UID=$HOST_UID" >>"$FAKE_LOG"
mkdir -p images
echo iso >images/wraith-0.1-live-amd64.iso
echo sum >images/wraith-0.1-live-amd64.iso.sha256
echo report >images/wraith-0.1-live-amd64.build-report.txt
"""


def script(path: Path, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(0o755)


class WslBuildTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="wraith-wsl-"))
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        r = self.root
        self.drive = r / "mnt/c"
        self.downloads = self.drive / "Users/test/Downloads"
        self.downloads.mkdir(parents=True)
        self.vbox = self.drive / "Program Files/Oracle/VirtualBox/VBoxManage.exe"
        self.log = r / "calls.log"
        bin_dir = r / "bin"

        # The kit as unzipped by Windows Explorer: CRLF in one script, no
        # executable bits, and the `wr` symlink turned into a text file.
        kit = self.downloads / "wraith-os"
        shutil.copytree(helpers.REPO, kit, symlinks=True,
                        ignore=shutil.ignore_patterns(".git", ".work", "images", "__pycache__"))
        (kit / "build.sh").write_text(FAKE_BUILD)
        for path in kit.rglob("*"):
            if path.is_file() and not path.is_symlink():
                path.chmod(0o644)
        hook = kit / "variant/hooks/live/wraith-30-services.hook.chroot"
        hook.write_bytes(hook.read_bytes().replace(b"\n", b"\r\n"))
        wr = kit / "variant/includes.chroot/usr/local/bin/wr"
        wr.unlink()
        wr.write_text("wraith-run")
        self.kit = kit

        # Point the script at the fake drive, /proc and /etc files
        src = (helpers.REPO / "tools/wsl-build.sh").read_text()
        osrelease = r / "osrelease"
        osrelease.write_text("6.6.87.2-microsoft-standard-WSL2\n")
        os_release = r / "os-release"
        os_release.write_text('ID=kali\nPRETTY_NAME="Kali GNU/Linux Rolling"\n')
        src = (src.replace("/proc/sys/kernel/osrelease", str(osrelease))
                  .replace(". /etc/os-release", f". {os_release}")
                  .replace('"$SRC" == /mnt/*', f'"$SRC" == {r}/mnt/*')
                  .replace("/mnt/c", str(self.drive)))
        (kit / "tools/wsl-build.sh").write_text(src)

        win_root = str(self.drive)
        script(bin_dir / "sudo", 'echo "sudo $*" >>"$FAKE_LOG"\nexec env "$@"\n')
        script(bin_dir / "apt-get", 'echo "apt-get $*" >>"$FAKE_LOG"\n')
        # Plenty of free space on "drive C:", whatever the test machine has
        script(bin_dir / "df", 'echo "Filesystem 1K-blocks Used Available Use% Mounted on"\n'
                               'echo "C: 1000000000 100 900000000 1% /mnt/c"\n')
        # printf, not echo: dash's echo would turn "\\t" in "C:\\Users\\test" into a tab
        script(bin_dir / "powershell.exe", "printf '%s\\r\\n' 'C:\\Users\\test\\Downloads'\n")
        script(bin_dir / "cmd.exe", 'case "$*" in\n'
                                    "  *VBOX_MSI_INSTALL_PATH*) printf '%s\\r\\n' 'C:\\Program Files\\Oracle\\VirtualBox\\' ;;\n"
                                    "  *USERPROFILE*) printf '%s\\r\\n' 'C:\\Users\\test' ;;\n"
                                    "esac\n")
        script(bin_dir / "wslpath",
               'mode=$1; p=$2\n'
               'if [ "$mode" = -u ]; then\n'
               f'  printf "%s\\n" "$p" | sed -e "s|^C:|{win_root}|" -e "s|\\\\\\\\|/|g" -e "s|/$||"\n'
               'else\n'
               f'  printf "%s\\n" "$p" | sed -e "s|^{win_root}|C:|" -e "s|/|\\\\\\\\|g"\n'
               'fi\n')
        script(self.vbox, 'printf "%s\\n" "VBoxManage $*" >>"$FAKE_LOG"\n'
                          '[ "$1" = showvminfo ] && [ ! -e "$FAKE_VM" ] && exit 1\n'
                          '[ "$1" = createvm ] && touch "$FAKE_VM"\nexit 0\n')
        self.env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "FAKE_LOG": str(self.log),
                    "FAKE_VM": str(r / "vm-exists"), "HOME": str(r / "home")}
        (r / "home").mkdir()

    def run_script(self, *args):
        return subprocess.run(["bash", str(self.kit / "tools/wsl-build.sh"), *args], env=self.env,
                              capture_output=True, text=True, timeout=120)

    def test_full_run(self):
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        calls = self.log.read_text()
        work = self.root / "home/wraith-os"

        # Built from the WSL home folder with the quick default
        self.assertIn("build.sh --tools none", calls)
        self.assertTrue((work / "build.sh").exists())
        self.assertIn("apt-get install -y --no-install-recommends live-build", calls)
        # Windows unzip damage repaired
        hook = work / "variant/hooks/live/wraith-30-services.hook.chroot"
        self.assertNotIn(b"\r", hook.read_bytes())
        self.assertTrue(os.access(hook, os.X_OK))
        self.assertTrue(os.access(work / "variant/includes.chroot/usr/local/bin/wraith-tune", os.X_OK))
        self.assertFalse(os.access(work / "README.md", os.X_OK))
        wr = work / "variant/includes.chroot/usr/local/bin/wr"
        self.assertTrue(wr.is_symlink())
        self.assertEqual(os.readlink(wr), "wraith-run")
        # ISO and reports copied to Windows Downloads
        self.assertTrue((self.downloads / "wraith-0.1-live-amd64.iso").exists())
        self.assertTrue((self.downloads / "wraith-0.1-live-amd64.iso.sha256").exists())
        self.assertTrue((self.downloads / "wraith-0.1-live-amd64.build-report.txt").exists())
        # VirtualBox VM created and pointed at the ISO (Windows path)
        self.assertIn("VBoxManage createvm --name Wraith OS --ostype Debian_64 --register", calls)
        self.assertIn("--graphicscontroller vmsvga", calls)
        self.assertIn("--memory 4096", calls)
        self.assertIn("storageattach Wraith OS --storagectl SATA --port 0 --device 0 --type dvddrive "
                      "--medium C:\\Users\\test\\Downloads\\wraith-0.1-live-amd64.iso", calls)
        self.assertIn("start \"Wraith OS\"", result.stdout)

    def test_second_run_updates_vm_and_keeps_downloads(self):
        self.assertEqual(self.run_script().returncode, 0)
        cache = self.root / "home/wraith-os/.work/live/cache"
        cache.mkdir(parents=True)
        (cache / "kept.deb").write_text("x")
        self.log.write_text("")
        result = self.run_script("--tools", "default", "--vm-memory", "6144")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        calls = self.log.read_text()
        self.assertIn("build.sh --tools default", calls)
        self.assertNotIn("createvm", calls)  # VM already exists: only the ISO is re-attached
        self.assertIn("storageattach", calls)
        self.assertTrue((cache / "kept.deb").exists(), "downloaded packages must survive a re-run")

    def test_refuses_outside_wsl(self):
        src = (self.kit / "tools/wsl-build.sh").read_text().replace("microsoft|wsl", "not-this-machine")
        (self.kit / "tools/wsl-build.sh").write_text(src)
        result = self.run_script()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("for WSL on Windows", result.stderr)

    def test_no_vm(self):
        result = self.run_script("--no-vm")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("VBoxManage", self.log.read_text())


if __name__ == "__main__":
    unittest.main()
