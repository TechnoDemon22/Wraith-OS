"""Run the build hook that switches services off, against a fake systemctl."""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import helpers

FAKE_SYSTEMCTL = """#!/bin/sh
echo "$*" >>"$LOG"
case "$1" in
    list-unit-files)
        for arg in "$@"; do last=$arg; done
        if grep -qx "$last" "$INSTALLED"; then echo "$last enabled enabled"; fi ;;
    disable) exit 0 ;;
esac
exit 0
"""


class ServicesHookTests(unittest.TestCase):
    def test_disables_only_installed_units(self):
        tmp = Path(tempfile.mkdtemp(prefix="wraith-hook-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        variant = helpers.rendered_variant()
        bin_dir = tmp / "bin"
        bin_dir.mkdir()
        (bin_dir / "systemctl").write_text(FAKE_SYSTEMCTL)
        (bin_dir / "systemctl").chmod(0o755)
        installed = tmp / "installed"
        installed.write_text("ssh.service\npostgresql.service\napt-daily.timer\nsystemd-oomd.service\nNetworkManager.service\n")
        services_list = variant / "includes.chroot/usr/local/share/wraith/heavy-services.list"
        hook = (variant / "hooks/live/wraith-30-services.hook.chroot").read_text()
        hook = hook.replace("/usr/local/share/wraith/heavy-services.list", str(services_list))
        (tmp / "hook").write_text(hook)
        log = tmp / "log"
        result = subprocess.run(
            ["sh", str(tmp / "hook")], capture_output=True, text=True, check=True,
            env={**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "LOG": str(log), "INSTALLED": str(installed)},
        )
        disabled = sorted(line.split()[1] for line in log.read_text().splitlines() if line.startswith("disable"))
        self.assertEqual(disabled, ["apt-daily.timer", "postgresql.service", "ssh.service", "systemd-oomd.service"])
        self.assertIn("services: disabled ssh.service", result.stdout)
        self.assertNotIn("NetworkManager.service", " ".join(disabled))


if __name__ == "__main__":
    unittest.main()
