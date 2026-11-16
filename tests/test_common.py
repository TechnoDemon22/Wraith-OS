import tempfile
import unittest
from pathlib import Path

import helpers  # noqa: F401  (sets sys.path)
import wraith_common as wc


class FormattingTests(unittest.TestCase):
    def test_human_size(self):
        self.assertEqual(wc.human_size(None), "?")
        self.assertEqual(wc.human_size(512), "512B")
        self.assertEqual(wc.human_size(820 * 1024), "820K")
        self.assertEqual(wc.human_size(512 * 1024 ** 2), "512M")
        self.assertEqual(wc.human_size(int(1.9 * 1024 ** 3)), "1.9G")

    def test_read_int(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "value"
            path.write_text("4096\n")
            self.assertEqual(wc.read_int(path), 4096)
            path.write_text("max\n")
            self.assertIsNone(wc.read_int(path))
            self.assertIsNone(wc.read_int(Path(tmp) / "missing"))


class UnitNameTests(unittest.TestCase):
    def test_escape_roundtrip(self):
        for name in ("firefox-esr", "burp suite", "a/b", ".hidden", "ünïcode"):
            escaped = wc.systemd_escape(name)
            self.assertRegex(escaped, r"^[A-Za-z0-9:_.\\x-]+$")
            self.assertNotIn(" ", escaped)
            if "/" not in name:
                self.assertEqual(wc.systemd_unescape(escaped), name)

    def test_escape_matches_systemd_rules(self):
        self.assertEqual(wc.systemd_escape("firefox-esr"), "firefox\\x2desr")
        self.assertEqual(wc.systemd_escape(".x"), "\\x2ex")
        self.assertEqual(wc.systemd_escape("a/b"), "a-b")

    def test_unit_label(self):
        self.assertEqual(wc.unit_label("app-wraith-firefox\\x2desr-12345.scope"), "firefox-esr")
        self.assertEqual(wc.unit_label("app-wraith-firefox\\x2desr-12345.service"), "firefox-esr")
        self.assertEqual(wc.unit_label("app-wraith-burp\\x20suite-9.scope"), "burp suite")
        self.assertEqual(wc.unit_label("foot-server.service"), "foot-server")
        self.assertEqual(wc.unit_label("pipewire.service"), "pipewire")
        self.assertEqual(wc.unit_label("app-gnome-org.gnome.Foo-4242.scope"), "org.gnome.Foo")


class CgroupTests(unittest.TestCase):
    def make_tree(self, root: Path, uid: int = 1000):
        user = root / "user.slice" / f"user-{uid}.slice"
        manager = user / f"user@{uid}.service"

        def unit(path: Path, memory: int, swap: int = 0, frozen: bool = False, procs: int = 1):
            path.mkdir(parents=True)
            (path / "memory.current").write_text(f"{memory}\n")
            (path / "memory.swap.current").write_text(f"{swap}\n")
            (path / "cgroup.events").write_text(f"populated 1\nfrozen {int(frozen)}\n")
            (path / "cgroup.procs").write_text("\n".join(str(100 + i) for i in range(procs)) + "\n")

        unit(user / "session-2.scope", 300 * 2**20, procs=12)
        unit(manager / "app.slice" / "app-wraith-firefox\\x2desr-111.scope", 1200 * 2**20, swap=100 * 2**20, procs=9)
        unit(manager / "app.slice" / "app-wraith-pcmanfm-222.scope", 40 * 2**20, frozen=True)
        unit(manager / "background.slice" / "app-wraith-hashjob-333.scope", 500 * 2**20)
        unit(manager / "session.slice" / "pipewire.service", 20 * 2**20)
        unit(manager / "app.slice" / "app-gnome.slice" / "app-gnome-foo-4.scope", 10 * 2**20)
        return root

    def test_collect_groups(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self.make_tree(Path(tmp))
            groups = wc.collect_groups(1000, root)
            labels = [g.label for g in groups]
            self.assertEqual(labels[0], "firefox-esr")  # biggest first (memory + swap)
            self.assertIn("desktop session (incl. terminal tools)", labels)
            self.assertIn("pipewire", labels)
            self.assertIn("foo", labels)  # nested slice
            firefox = groups[0]
            self.assertEqual(firefox.kind, "app")
            self.assertEqual(firefox.procs, 9)
            self.assertEqual(firefox.swap, 100 * 2**20)
            kinds = {g.label: g.kind for g in groups}
            self.assertEqual(kinds["hashjob"], "background")
            self.assertEqual(kinds["pipewire"], "service")
            apps = wc.app_groups(groups)
            self.assertEqual({g.label for g in apps}, {"firefox-esr", "pcmanfm", "hashjob", "foo"})
            frozen = wc.find_group(groups, "pcmanfm")
            self.assertTrue(frozen.frozen)
            self.assertIs(wc.find_group(groups, "FIREFOX"), firefox)
            self.assertIs(wc.find_group(groups, firefox.unit), firefox)
            self.assertIsNone(wc.find_group(groups, "nope"))

    def test_missing_cgroupfs(self):
        self.assertEqual(wc.collect_groups(1000, Path("/nonexistent")), [])


class MeminfoZramTests(unittest.TestCase):
    def test_meminfo(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "meminfo"
            path.write_text("MemTotal:        8000000 kB\nMemAvailable:    2000000 kB\nHugePages_Total:       0\n")
            info = wc.meminfo(path)
            self.assertEqual(info["MemTotal"], 8000000 * 1024)
            self.assertEqual(info["HugePages_Total"], 0)

    def test_zram(self):
        with tempfile.TemporaryDirectory() as tmp:
            block = Path(tmp)
            dev = block / "zram0"
            dev.mkdir()
            (dev / "disksize").write_text(str(4 * 2**30))
            (dev / "mm_stat").write_text(f"{900 * 2**20} {300 * 2**20} {320 * 2**20} 0 {400 * 2**20} 10 0 0 0\n")
            (block / "zram1").mkdir()
            (block / "zram1" / "disksize").write_text("0")  # unconfigured device: ignored
            (block / "sda").mkdir()
            stats = wc.zram_stats(block)
            self.assertEqual(stats.devices, 1)
            self.assertAlmostEqual(stats.ratio, 3.0)
            self.assertEqual(stats.mem_used, 320 * 2**20)
            self.assertEqual(wc.zram_stats(Path(tmp) / "none").devices, 0)


class DesktopEntryTests(unittest.TestCase):
    def test_split_exec(self):
        self.assertEqual(wc.split_exec("foo --bar baz"), ["foo", "--bar", "baz"])
        self.assertEqual(wc.split_exec('sh -c "echo \\"hi\\"; exec bash"'), ["sh", "-c", 'echo "hi"; exec bash'])
        self.assertEqual(wc.split_exec('a "" b'), ["a", "", "b"])
        self.assertEqual(wc.split_exec('"/opt/my app/run" %U'), ["/opt/my app/run", "%U"])
        with self.assertRaises(wc.ExecParseError):
            wc.split_exec('broken "quote')

    def test_field_codes(self):
        entry = {"Name": "Tool", "Icon": "tool-icon"}
        args = wc.split_exec("tool %f --title=%c %i --rate 50%% --file=%k")
        expanded = wc.expand_field_codes(args, entry, Path("/a/tool.desktop"))
        self.assertEqual(
            expanded,
            ["tool", "--title=Tool", "--icon", "tool-icon", "--rate", "50%", "--file=/a/tool.desktop"],
        )

    def test_read_and_launch(self):
        with tempfile.TemporaryDirectory() as tmp:
            apps = Path(tmp) / "share" / "applications"
            (apps / "vendor").mkdir(parents=True)
            entry = apps / "vendor" / "thing.desktop"
            entry.write_text(
                "[Desktop Entry]\nName=Thing\nName[fr]=Chose\nExec=sh -c \"thing -h;exec bash\"\n"
                "Terminal=true\nPath=/tmp\n[Desktop Action new]\nExec=other\n"
            )
            data = wc.read_desktop_entry(entry)
            self.assertEqual(data["Name"], "Thing")
            self.assertEqual(data["Exec"], 'sh -c "thing -h;exec bash"')
            found = wc.find_desktop_file("vendor-thing.desktop", [Path(tmp) / "share"])
            self.assertEqual(found, entry)
            self.assertEqual(wc.find_desktop_file("vendor-thing", [Path(tmp) / "share"]), entry)
            spec = wc.desktop_launch_spec(found)
            self.assertEqual(spec.argv, ["wraith-terminal", "--standalone", "-e", "sh", "-c", "thing -h;exec bash"])
            self.assertEqual(spec.workdir, "/tmp")
            self.assertEqual(spec.name, "thing")

    def test_value_escapes(self):
        with tempfile.TemporaryDirectory() as tmp:
            entry = Path(tmp) / "x.desktop"
            entry.write_text("[Desktop Entry]\nName=A\\sB\nExec=echo a\\\\b\n")
            data = wc.read_desktop_entry(entry)
            self.assertEqual(data["Name"], "A B")
            self.assertEqual(data["Exec"], "echo a\\b")


class ProgramNameTests(unittest.TestCase):
    def test_names(self):
        cases = {
            ("firefox-esr", "--new-window"): "firefox-esr",
            ("/usr/bin/pcmanfm",): "pcmanfm",
            ("env", "FOO=1", "nice", "-n", "5", "tool", "--x"): "tool",
            ("sh", "-c", "tool -h; exec bash"): "tool",
            ("wraith-terminal", "-e", "nmtui"): "nmtui",
            ("wraith-terminal", "--standalone", "-e", "sh", "-c", "tool -h"): "tool",
            ("java", "-Xmx2g", "-jar", "/opt/app/Thing.jar"): "Thing",
            ("python3", "-m", "http.server"): "http.server",
            ("python3", "/opt/tool/tool.py", "-v"): "tool",
        }
        for argv, expected in cases.items():
            self.assertEqual(wc.program_name(list(argv)), expected, argv)
        self.assertEqual(wc.program_name([]), "app")


if __name__ == "__main__":
    unittest.main()
