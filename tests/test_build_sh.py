"""build.sh --dry-run: the configuration it prepares and the live-build
settings it passes to "lb config". (The real build needs root and Kali's
live-build; CI runs it in a container.)"""

import os
import shlex
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import helpers

branding = helpers.load_tool("branding.py")


class BuildDryRunTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="wraith-build-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.config = self.tmp / "work/config"
        self.values = branding.load(helpers.REPO / "branding.env")

    def run_build(self, *args, kit=helpers.REPO):
        env = {**os.environ, "WORK_DIR": str(self.tmp / "work"), "OUT_DIR": str(self.tmp / "out")}
        return subprocess.run(["bash", str(kit / "build.sh"), "--dry-run", "--arch", "amd64", *args],
                              env=env, capture_output=True, text=True, timeout=120)

    def lb_config(self, *args, **kwargs):
        """Run a dry run and return the arguments it would give "lb config"."""
        result = self.run_build(*args, **kwargs)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        line = next(line for line in result.stdout.splitlines() if line.strip().startswith("lb config "))
        return shlex.split(line)[2:]

    @staticmethod
    def option(args, name):
        # The last occurrence wins in live-build, as in build.sh
        index = len(args) - 1 - args[::-1].index(name)
        return args[index + 1]

    def tool_packages(self):
        text = (self.config / "package-lists/wraith-tools.list.chroot").read_text()
        return [line for line in text.splitlines() if line and not line.startswith("#")]

    def test_live_image_settings(self):
        args = self.lb_config("--tools", "none")
        self.assertEqual(args[0], "noauto")
        self.assertEqual(self.option(args, "-a"), "amd64")
        self.assertEqual(self.option(args, "--distribution"), "kali-rolling")
        self.assertEqual(self.option(args, "--archive-areas"), "main contrib non-free non-free-firmware")
        self.assertIn("kali-archive-keyring.gpg", self.option(args, "--debootstrap-options"))
        self.assertEqual(self.option(args, "--iso-application"), self.values["OS_NAME"])
        self.assertEqual(self.option(args, "--iso-volume"), self.values["ISO_VOLUME"])
        self.assertEqual(self.option(args, "--debian-installer"), "none")
        self.assertEqual(self.option(args, "--firmware-binary"), "false")
        append = self.option(args, "--bootappend-live").split()
        self.assertEqual(append[:2], ["boot=live", "components"])
        self.assertIn("zswap.enabled=0", append)  # zram is the swap
        self.assertIn("nomodeset", self.option(args, "--bootappend-live-failsafe").split())
        self.assertNotIn("--linux-flavours", args)

        self.assertEqual(self.tool_packages(), [])
        self.assertFalse((self.config / "includes.installer").exists())
        build_conf = (self.config / "includes.chroot/etc/wraith/build.conf").read_text()
        self.assertIn('BUILD_TOOLS="none"', build_conf)
        self.assertIn('BUILD_MIRROR="http://kali.download/kali"', build_conf)
        # Everything rendered, scripts executable, the wr shortcut a symlink
        for hook in (self.config / "hooks/live").iterdir():
            self.assertTrue(os.access(hook, os.X_OK), hook.name)
            self.assertNotIn("{{", hook.read_text(), hook.name)
        self.assertEqual(os.readlink(self.config / "includes.chroot/usr/local/bin/wr"), "wraith-run")
        self.assertTrue((self.config / "bootloaders/grub-pc/splash.png").exists())

    def test_tool_selection(self):
        self.lb_config("--tools", "large", "--with-defensive")
        self.assertEqual(self.tool_packages(), [
            "kali-linux-large", "kali-tools-identify", "kali-tools-protect",
            "kali-tools-detect", "kali-tools-respond", "kali-tools-recover"])

    def test_ctf_tools(self):
        self.lb_config("--tools", "ctf")
        self.assertEqual(self.tool_packages(), [
            "kali-linux-default", "kali-tools-forensics",
            "kali-tools-reverse-engineering", "kali-tools-crypto-stego"])
        optional = (self.config / "package-lists/wraith-tools-optional.list.chroot").read_text().split()
        self.assertIn("ghidra", optional)
        self.assertIn("volatility3", optional)

        # Other tool sets have no optional list
        self.lb_config("--tools", "default")
        self.assertFalse((self.config / "package-lists/wraith-tools-optional.list.chroot").exists())

    def test_installer(self):
        args = self.lb_config("--installer", "--mirror", "http://mirror.example/kali/")
        self.assertEqual(self.option(args, "--debian-installer"), "live")
        self.assertEqual(self.option(args, "--debian-installer-gui"), "false")
        self.assertEqual(self.option(args, "--firmware-binary"), "true")
        self.assertEqual(self.option(args, "--mirror-bootstrap"), "http://mirror.example/kali")
        self.assertEqual(self.option(args, "--mirror-binary"), "http://http.kali.org/kali")
        installer = self.config / "includes.installer"
        self.assertIn("http.kali.org", (installer / "preseed.cfg").read_text())
        self.assertNotIn("{{", (installer / "wraith-finish-install").read_text())
        self.assertTrue(os.access(installer / "usr/lib/finish-install.d/14wraith-finish-install", os.X_OK))
        self.assertTrue((self.config / "package-lists/installer.list.binary").exists())

        # A later build without --installer starts from a clean configuration
        args = self.lb_config()
        self.assertEqual(self.option(args, "--debian-installer"), "none")
        self.assertFalse((self.config / "includes.installer").exists())

    def test_architectures(self):
        self.assertEqual(self.option(self.lb_config("--arch", "i386"), "--linux-flavours"), "686-pae")
        arm = self.lb_config("--arch", "arm64")
        self.assertEqual(self.option(arm, "--bootloaders"), "grub-efi")
        self.assertEqual(self.option(arm, "--uefi-secure-boot"), "disable")

    def test_rejects_bad_options(self):
        for args in (["--tools", "huge"], ["--arch", "sparc"], ["--bogus"], ["--mirror"]):
            result = self.run_build(*args)
            self.assertNotEqual(result.returncode, 0, args)
            self.assertIn("ERROR", result.stderr, args)

    def test_repairs_windows_damage(self):
        """A kit unzipped on Windows: CRLF line endings, no executable bits,
        and the wr symlink turned into a small text file."""
        kit = self.tmp / "kit"
        shutil.copytree(helpers.REPO, kit, symlinks=True,
                        ignore=shutil.ignore_patterns(".git", ".work", "images", "__pycache__"))
        hook = kit / "variant/hooks/live/wraith-30-services.hook.chroot"
        hook.write_bytes(hook.read_bytes().replace(b"\n", b"\r\n"))
        hook.chmod(0o644)
        wr = kit / "variant/includes.chroot/usr/local/bin/wr"
        wr.unlink()
        wr.write_text("wraith-run")
        self.lb_config(kit=kit)
        built_hook = self.config / "hooks/live/wraith-30-services.hook.chroot"
        self.assertNotIn(b"\r", built_hook.read_bytes())
        self.assertTrue(os.access(built_hook, os.X_OK))
        self.assertEqual(os.readlink(self.config / "includes.chroot/usr/local/bin/wr"), "wraith-run")


if __name__ == "__main__":
    unittest.main()
