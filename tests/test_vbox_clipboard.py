"""wraith-vbox-clipboard: picks VirtualBox's Wayland or X11 clipboard helper."""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import helpers

SCRIPT = helpers.BIN / "wraith-vbox-clipboard"


class VboxClipboardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="wraith-vbox-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.log = self.tmp / "calls.log"
        # Real sh, grep and env; fake systemd-detect-virt and VBoxClient
        for tool in ("sh", "grep", "env", "cat"):
            os.symlink(shutil.which(tool), self.bin / tool)

    def fake(self, virt, help_text):
        helpers.write_exec(self.bin / "systemd-detect-virt", f"#!/bin/sh\necho {virt}\n")
        helpers.write_exec(self.bin / "VBoxClient", f"""#!/bin/sh
if [ "$1" = --help ]; then printf '%s\\n' '{help_text}'; exit 0; fi
echo "VBoxClient $* WAYLAND_DISPLAY=${{WAYLAND_DISPLAY:-}} XDG_SESSION_TYPE=${{XDG_SESSION_TYPE:-}}" >>"{self.log}"
""")

    def run_script(self):
        env = {"PATH": str(self.bin), "WAYLAND_DISPLAY": "wayland-0", "XDG_SESSION_TYPE": "wayland"}
        result = subprocess.run([str(self.bin / "sh"), str(SCRIPT)], env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        return self.log.read_text().strip() if self.log.exists() else ""

    def test_does_nothing_outside_virtualbox(self):
        self.fake("kvm", "--wayland")
        self.assertEqual(self.run_script(), "")

    def test_wayland_helper_when_available(self):
        self.fake("oracle", "  --clipboard  --wayland   start the Wayland helper")
        self.assertEqual(self.run_script(), "VBoxClient --wayland WAYLAND_DISPLAY=wayland-0 XDG_SESSION_TYPE=wayland")

    def test_x11_clipboard_through_xwayland_otherwise(self):
        self.fake("oracle", "  --clipboard  --draganddrop")
        self.assertEqual(self.run_script(), "VBoxClient --clipboard WAYLAND_DISPLAY= XDG_SESSION_TYPE=x11")


if __name__ == "__main__":
    unittest.main()
