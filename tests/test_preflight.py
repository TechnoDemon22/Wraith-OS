"""tools/preflight.sh: package availability check, with a fake apt-cache."""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import helpers

# apt-cache show --no-all-versions PKG: a record for packages in $AVAILABLE,
# nothing (and exit 0) for any other name, like a name apt only knows from
# references. apt-cache showpkg PKG: $VIRTUAL holds name=provider,provider.
FAKE_APT_CACHE = r"""#!/bin/sh
if [ "$1" = showpkg ]; then
    printf 'Package: %s\nVersions: \n\nReverse Provides: \n' "$2"
    for entry in $VIRTUAL; do
        [ "${entry%%=*}" = "$2" ] || continue
        echo "${entry#*=}" | tr ',' '\n' | sed 's/$/ 1.0 (= )/'
    done
    exit 0
fi
for pkg in $AVAILABLE; do
    if [ "$pkg" = "$3" ]; then printf 'Package: %s\nVersion: 1.0\n\n' "$3"; exit 0; fi
done
exit 0
"""


class PreflightTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="wraith-preflight-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.lists = self.tmp / "package-lists"
        self.lists.mkdir()
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        helpers.write_exec(self.bin / "apt-cache", FAKE_APT_CACHE)
        helpers.write_exec(self.bin / "apt-get", "#!/bin/sh\nexit 0\n")
        apt_lists = self.tmp / "apt-lists"
        apt_lists.mkdir()
        (apt_lists / "kali_dists_kali-rolling_main_binary-amd64_Packages").write_text("")
        self.env = {**os.environ, "PATH": f"{self.bin}:{os.environ['PATH']}", "APT_LISTS": str(apt_lists)}

    def run_preflight(self, available=(), virtual=()):
        env = {**self.env, "AVAILABLE": " ".join(available), "VIRTUAL": " ".join(virtual)}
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

    def test_referenced_only_package_counts_as_missing(self):
        """apt knows the name (another package refers to it) but has no version."""
        (self.lists / "base.list.chroot").write_text("foo\nghost\n")
        result = self.run_preflight(["foo"])
        self.assertEqual(result.returncode, 1)
        self.assertIn("ghost (base.list.chroot)", result.stderr)

    def test_virtual_packages(self):
        """A virtual package installs only if exactly one package provides it."""
        (self.lists / "base.list.chroot").write_text("mail-transport-agent\nawk-ish\n")
        result = self.run_preflight(virtual=["mail-transport-agent=exim4-daemon-light", "awk-ish=gawk,mawk"])
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("mail-transport-agent", result.stderr)
        self.assertIn("awk-ish (base.list.chroot)", result.stderr)

    def test_long_records_dont_break_the_check(self):
        """apt-cache output bigger than a pipe buffer (SIGPIPE with grep -q)."""
        (self.lists / "base.list.chroot").write_text("bigpkg\n")
        helpers.write_exec(self.bin / "apt-cache",
                           "#!/bin/sh\nprintf 'Package: bigpkg\\n'\nhead -c 300000 /dev/zero | tr '\\0' x\n")
        result = self.run_preflight()
        self.assertEqual(result.returncode, 0, result.stderr)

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
