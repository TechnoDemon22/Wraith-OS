"""tools/preflight.sh: package availability check, with a fake apt-cache."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import helpers

FAKE_APT_CACHE = """#!/bin/sh
# apt-cache show --no-all-versions PKG: succeed for packages in $AVAILABLE
for pkg in $AVAILABLE; do [ "$pkg" = "$3" ] && exit 0; done
exit 100
"""


class PreflightTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="wraith-preflight-"))
        self.lists = self.tmp / "package-lists"
        self.lists.mkdir()
        bin_dir = self.tmp / "bin"
        bin_dir.mkdir()
        helpers.write_exec(bin_dir / "apt-cache", FAKE_APT_CACHE)
        helpers.write_exec(bin_dir / "apt-get", "#!/bin/sh\nexit 0\n")
        apt_lists = self.tmp / "apt-lists"
        apt_lists.mkdir()
        (apt_lists / "kali_dists_kali-rolling_main_binary-amd64_Packages").write_text("")
        self.env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "APT_LISTS": str(apt_lists)}

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_preflight(self, available):
        env = {**self.env, "AVAILABLE": " ".join(available)}
        return subprocess.run(["bash", str(helpers.REPO / "tools/preflight.sh"), "--arch", "amd64", str(self.lists)],
                              env=env, capture_output=True, text=True, timeout=60)

    def test_everything_available(self):
        (self.lists / "base.list.chroot").write_text("## comment\nfoo bar\n! Packages Priority standard\n")
        result = self.run_preflight(["foo", "bar"])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("all 2 packages are available", result.stdout)

    def test_missing_package_fails(self):
        (self.lists / "base.list.chroot").write_text("foo\ntypo-package  # a comment\n")
        result = self.run_preflight(["foo"])
        self.assertEqual(result.returncode, 1)
        self.assertIn("typo-package (base.list.chroot)", result.stderr)

    def test_architecture_blocks(self):
        (self.lists / "hw.list.chroot").write_text("#if ARCHITECTURES arm64\narm-only\n#endif\nfoo\n")
        result = self.run_preflight(["foo"])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("all 1 packages", result.stdout)

    def test_optional_list_drops_missing_packages(self):
        (self.lists / "base.list.chroot").write_text("foo\n")
        optional = self.lists / "wraith-tools-optional.list.chroot"
        optional.write_text("## extras\nnice-to-have\nfoo-extra\nnot-in-kali\n")
        result = self.run_preflight(["foo", "nice-to-have", "foo-extra"])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("left out optional packages", result.stderr)
        self.assertIn("not-in-kali", result.stderr)
        self.assertEqual(optional.read_text(), "## extras\nnice-to-have\nfoo-extra\n")
        self.assertIn("all 3 packages", result.stdout)


if __name__ == "__main__":
    unittest.main()
