"""The login-screen config written at build time and the live autologin hook.

Both write greetd's TOML config: a mistake there means no login screen, so
run them against temp files and parse the result.
"""

import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

import helpers

DEBIAN_GREETD = """[terminal]
# The VT to run the greeter on.
vt = 7

[default_session]
command = "agreety --cmd /bin/sh"
user = "_greetd"
"""


class GreetdTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.variant = helpers.rendered_variant()

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="wraith-greetd-"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def build_hook_python(self) -> str:
        hook = (self.variant / "hooks/live/wraith-20-desktop.hook.chroot").read_text()
        code = re.search(r"python3 - <<'PY'\n(.*?)\nPY\n", hook, re.S).group(1)
        return (code.replace("/etc/greetd/config.toml", str(self.tmp / "config.toml"))
                    .replace("/tmp/wraith-greeter-user", str(self.tmp / "greeter-user")))

    def test_build_hook_keeps_vt_and_greeter_user(self):
        (self.tmp / "config.toml").write_text(DEBIAN_GREETD.replace('"_greetd"', '"greeter"').replace("vt = 7", 'vt = "next"'))
        subprocess.run([sys.executable, "-c", self.build_hook_python()], check=True)
        config = tomllib.loads((self.tmp / "config.toml").read_text())
        self.assertEqual(config["terminal"]["vt"], "next")
        self.assertEqual(config["default_session"]["user"], "greeter")
        command = config["default_session"]["command"]
        self.assertIn("tuigreet", command)
        self.assertIn("--cmd wraith-session", command)
        self.assertIn("Wraith OS", command)
        self.assertEqual((self.tmp / "greeter-user").read_text(), "greeter")

    def test_build_hook_without_existing_config(self):
        subprocess.run([sys.executable, "-c", self.build_hook_python()], check=True)
        config = tomllib.loads((self.tmp / "config.toml").read_text())
        self.assertEqual(config["terminal"]["vt"], 7)
        self.assertEqual(config["default_session"]["user"], "_greetd")

    def live_hook(self, cmdline: str) -> Path:
        script = (self.variant / "includes.chroot/usr/lib/live/config/1190-wraith-session").read_text()
        conf_d = self.tmp / "live/config.conf.d"
        conf_d.mkdir(parents=True, exist_ok=True)
        (conf_d / "wraith.conf").write_text('LIVE_USERNAME="root"\n')
        (self.tmp / "cmdline").write_text(cmdline + "\n")
        script = (script.replace("/etc/greetd/config.toml", str(self.tmp / "config.toml"))
                        .replace("/etc/live/config.conf.d/", str(conf_d) + "/")
                        .replace("/etc/live/config.conf ", str(self.tmp / "live/config.conf") + " ")
                        .replace("/proc/cmdline", str(self.tmp / "cmdline")))
        path = self.tmp / "1190-test"
        path.write_text(script)
        path.chmod(0o755)
        return path

    def test_live_autologin_appends_once(self):
        (self.tmp / "config.toml").write_text(DEBIAN_GREETD)
        script = self.live_hook("boot=live components quiet")
        subprocess.run(["sh", str(script)], check=True)
        subprocess.run(["sh", str(script)], check=True)  # second boot with persistence
        text = (self.tmp / "config.toml").read_text()
        self.assertEqual(text.count("[initial_session]"), 1)
        config = tomllib.loads(text)
        self.assertEqual(config["initial_session"], {"command": "wraith-session", "user": "root"})
        self.assertEqual(config["default_session"]["user"], "_greetd")

    def test_live_autologin_skips_unknown_user(self):
        (self.tmp / "config.toml").write_text(DEBIAN_GREETD)
        script = self.live_hook("boot=live username=no-such-user-xyz")
        subprocess.run(["sh", str(script)], check=True)
        self.assertNotIn("initial_session", (self.tmp / "config.toml").read_text())


if __name__ == "__main__":
    unittest.main()
