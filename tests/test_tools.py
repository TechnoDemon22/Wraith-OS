import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import helpers
import wraith_common as wc

run = helpers.load_script("wraith-run")
mem = helpers.load_script("wraith-mem")
services = helpers.load_script("wraith-services")


class RunTests(unittest.TestCase):
    def test_parse_args(self):
        self.assertEqual(run.parse_args(["--bg", "--name", "x", "--", "cmd", "-a"]),
                         ("background.slice", "x", "", False, ["cmd", "-a"]))
        self.assertEqual(run.parse_args(["--wait", "cmd", "--bg"]), ("app.slice", "", "", True, ["cmd", "--bg"]))
        with self.assertRaises(SystemExit):
            run.parse_args(["--unknown", "cmd"])
        with self.assertRaises(SystemExit):
            run.parse_args(["--name"])

    def test_inside_user_manager(self):
        with tempfile.TemporaryDirectory() as tmp:
            cgroup = Path(tmp) / "cgroup"
            cgroup.write_text("0::/user.slice/user-1000.slice/session-2.scope\n")
            self.assertFalse(run.inside_user_manager(str(cgroup)))
            cgroup.write_text("0::/user.slice/user-1000.slice/user@1000.service/app.slice/foo.scope\n")
            self.assertTrue(run.inside_user_manager(str(cgroup)))
            self.assertEqual(run.pick_mode(False, str(cgroup)), "scope")
            self.assertFalse(run.inside_user_manager(str(Path(tmp) / "missing")))

    def test_pick_mode_from_session(self):
        with tempfile.TemporaryDirectory() as tmp:
            cgroup = Path(tmp) / "cgroup"
            cgroup.write_text("0::/user.slice/user-1000.slice/session-2.scope\n")
            with mock.patch.object(run.sys.stdin, "isatty", return_value=False):
                self.assertEqual(run.pick_mode(False, str(cgroup)), "detached")
                self.assertEqual(run.pick_mode(True, str(cgroup)), "pipe")
            with mock.patch.object(run.sys.stdin, "isatty", return_value=True), \
                 mock.patch.object(run.sys.stdout, "isatty", return_value=True):
                self.assertEqual(run.pick_mode(False, str(cgroup)), "pty")

    def test_build_command_service(self):
        env = {"WAYLAND_DISPLAY": "wayland-1", "PWD": "/x", "BAD-NAME": "1", "MULTI": "a\nb", "QT_QPA_PLATFORM": "wayland;xcb"}
        cmd = run.build_command("app.slice", "firefox-esr", ["firefox-esr", "--private"], 4242, "detached", env)
        self.assertEqual(cmd[:4], ["systemd-run", "--user", "--quiet", "--collect"])
        self.assertNotIn("--scope", cmd)
        self.assertIn("--unit=app-wraith-firefox\\x2desr-4242.service", cmd)
        self.assertIn("--property=ExitType=cgroup", cmd)
        self.assertIn("--setenv=WAYLAND_DISPLAY", cmd)
        self.assertIn("--setenv=QT_QPA_PLATFORM", cmd)
        for skipped in ("--setenv=PWD", "--setenv=BAD-NAME", "--setenv=MULTI"):
            self.assertNotIn(skipped, cmd)
        self.assertNotIn("--wait", cmd)
        self.assertEqual(cmd[-3:], ["--", "firefox-esr", "--private"])
        unit = [a for a in cmd if a.startswith("--unit=")][0].split("=", 1)[1]
        self.assertEqual(wc.unit_label(unit), "firefox-esr")  # wraith-mem recognises it

    def test_build_command_modes(self):
        pty = run.build_command("background.slice", "job", ["job"], 7, "pty", {})
        self.assertIn("--pty", pty)
        self.assertIn("--wait", pty)
        self.assertIn("--slice=background.slice", pty)
        pipe = run.build_command("app.slice", "job", ["job"], 7, "pipe", {})
        self.assertIn("--pipe", pipe)
        scope = run.build_command("app.slice", "job", ["job"], 7, "scope", {"X": "1"})
        self.assertIn("--scope", scope)
        self.assertIn("--unit=app-wraith-job-7.scope", scope)
        self.assertFalse(any(a.startswith("--setenv") for a in scope))

    def test_main_desktop_launch(self):
        with tempfile.TemporaryDirectory() as tmp:
            apps = Path(tmp) / "applications"
            apps.mkdir()
            (apps / "tool.desktop").write_text("[Desktop Entry]\nName=Tool\nExec=tool --gui %U\n")
            env = {"XDG_DATA_DIRS": tmp, "XDG_DATA_HOME": str(Path(tmp) / "nohome"),
                   "XDG_RUNTIME_DIR": tmp, "DBUS_SESSION_BUS_ADDRESS": "unix:path=/x"}
            calls = []
            with mock.patch.dict(os.environ, env), \
                 mock.patch.object(run.os, "execvp", side_effect=lambda f, a: calls.append(a)), \
                 mock.patch.object(run.shutil, "which", return_value="/usr/bin/systemd-run"), \
                 mock.patch.object(run, "pick_mode", return_value="detached"):
                run.main(["--desktop", "tool.desktop"])
            argv = calls[0]
            self.assertEqual(argv[0], "systemd-run")
            self.assertEqual(argv[-2:], ["tool", "--gui"])
            self.assertTrue(any(a.startswith("--unit=app-wraith-tool-") for a in argv))

    def test_main_without_user_manager_runs_directly(self):
        calls = []
        with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": "/nonexistent", "DBUS_SESSION_BUS_ADDRESS": ""}), \
             mock.patch.object(run.os, "execvp", side_effect=lambda f, a: calls.append(a)):
            run.main(["echo", "hi"])
        self.assertEqual(calls[0], ["echo", "hi"])


class MemTests(unittest.TestCase):
    def groups(self):
        a = wc.Group(unit="app-wraith-firefox-1.scope", label="firefox", kind="app", path=Path("/x"),
                     memory=1200 * 2**20, swap=200 * 2**20)
        b = wc.Group(unit="session-2.scope", label="desktop session (incl. terminal tools)", kind="session",
                     path=Path("/y"), memory=300 * 2**20)
        c = wc.Group(unit="app-wraith-job-2.scope", label="job", kind="background", path=Path("/z"),
                     memory=50 * 2**20, frozen=True)
        return [a, b, c]

    def test_waybar_payload(self):
        info = {"MemTotal": 8 * 2**30, "MemAvailable": 1 * 2**30}
        payload = mem.waybar_payload(self.groups(), info, wc.ZramStats(), 8)
        self.assertEqual(payload["text"], "firefox 1.2G")
        self.assertEqual(payload["class"], "warning")
        self.assertEqual(payload["percentage"], 88)
        json.dumps(payload)
        critical = mem.waybar_payload(self.groups(), {"MemTotal": 100, "MemAvailable": 5}, wc.ZramStats(), 8)
        self.assertEqual(critical["class"], "critical")

    def test_entry_line(self):
        line = mem.entry_line(self.groups()[2])
        self.assertIn("hibernated", line)
        self.assertIn("low priority", line)
        self.assertIn("compressed", mem.entry_line(self.groups()[0]))

    def test_cli_runs_here(self):
        result = subprocess.run([sys.executable, str(helpers.BIN / "wraith-mem"), "--json"],
                                capture_output=True, text=True, check=True,
                                env={**os.environ, "PYTHONPATH": str(helpers.LIB)})
        data = json.loads(result.stdout)
        self.assertIn("groups", data)


class ServicesTests(unittest.TestCase):
    def test_list_file(self):
        entries = services.load_list(helpers.CHROOT / "usr/local/share/wraith/heavy-services.list")
        self.assertGreater(len(entries), 30)
        units = [u for u, _ in entries]
        self.assertEqual(len(units), len(set(units)), "duplicate units")
        for unit, description in entries:
            self.assertRegex(unit, r"^[A-Za-z0-9@._-]+\.(service|socket|path|timer)$")
            self.assertTrue(description, unit)
        # Things that must never be switched off by the build
        for essential in ("NetworkManager.service", "greetd.service", "dbus.service", "systemd-logind.service",
                          "earlyoom.service", "wraith-tune.service", "polkit.service"):
            self.assertNotIn(essential, units)

    def test_parse_show(self):
        text = ("Id=ssh.service\nLoadState=loaded\nActiveState=inactive\nUnitFileState=disabled\n"
                "MemoryCurrent=[not set]\n\nId=tor.service\nLoadState=not-found\nActiveState=inactive\n")
        parsed = services.parse_show(text)
        self.assertEqual(parsed["ssh.service"]["UnitFileState"], "disabled")
        self.assertEqual(parsed["tor.service"]["LoadState"], "not-found")


if __name__ == "__main__":
    unittest.main()
