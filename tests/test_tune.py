import json
import tempfile
import unittest
from pathlib import Path

import helpers

tune = helpers.load_script("wraith-tune")
GIB = 1024 ** 3


def fake_root(tmp: Path, mem_kib: int, zram: bool = True, live: bool = False, firefox: bool = True) -> Path:
    (tmp / "proc/sys/vm").mkdir(parents=True)
    for key in ("swappiness", "vfs_cache_pressure", "dirty_background_bytes", "dirty_bytes"):
        (tmp / "proc/sys/vm" / key).write_text("0\n")
    (tmp / "proc/meminfo").write_text(f"MemTotal: {mem_kib} kB\nMemAvailable: {mem_kib // 2} kB\n")
    (tmp / "proc/cmdline").write_text(("boot=live components quiet" if live else "root=/dev/sda1 quiet") + "\n")
    (tmp / "sys/block").mkdir(parents=True)
    if zram:
        (tmp / "sys/block/zram0").mkdir()
        (tmp / "sys/block/zram0/disksize").write_text(str(4 * GIB))
        (tmp / "sys/block/zram0/mm_stat").write_text("0 0 0 0 0 0 0 0 0\n")
    if firefox:
        (tmp / "usr/lib/firefox-esr/browser/defaults/preferences").mkdir(parents=True)
    return tmp


class ProfileTests(unittest.TestCase):
    def test_choose_profile_boundaries(self):
        self.assertEqual(tune.choose_profile(int(1.9 * GIB)), "lite")
        self.assertEqual(tune.choose_profile(int(3.8 * GIB)), "lite")      # "4 GB" laptop
        self.assertEqual(tune.choose_profile(int(7.6 * GIB)), "balanced")  # "8 GB"
        self.assertEqual(tune.choose_profile(int(13.9 * GIB)), "balanced")
        self.assertEqual(tune.choose_profile(int(15.4 * GIB)), "performance")  # "16 GB"

    def test_settings(self):
        lite = tune.settings_for("lite", zram_active=True)
        perf = tune.settings_for("performance", zram_active=True)
        self.assertEqual(lite.sysctl["vm/swappiness"], "180")
        self.assertEqual(perf.sysctl["vm/swappiness"], "100")
        self.assertEqual(tune.settings_for("lite", zram_active=False).sysctl["vm/swappiness"], "60")
        self.assertLess(int(lite.sysctl["vm/dirty_bytes"]), int(perf.sysctl["vm/dirty_bytes"]))
        self.assertEqual(lite.firefox["dom.ipc.processCount"], 2)
        self.assertNotIn("dom.ipc.processCount", perf.firefox)  # Firefox defaults
        for profile in tune.PROFILES:
            settings = tune.settings_for(profile, True)
            self.assertLessEqual(int(settings.sysctl["vm/swappiness"]), 200)
            self.assertGreater(int(settings.sysctl["vm/dirty_bytes"]), int(settings.sysctl["vm/dirty_background_bytes"]))
        with self.assertRaises(ValueError):
            tune.settings_for("turbo", True)

    def test_firefox_prefs_text(self):
        text = tune.firefox_prefs_text({"a.b": 2, "c.d": True, "e.f": "x\"y"})
        self.assertIn('pref("a.b", 2);', text)
        self.assertIn('pref("c.d", true);', text)
        self.assertIn('pref("e.f", "x\\"y");', text)


class ApplyTests(unittest.TestCase):
    def test_apply_auto_installed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = fake_root(Path(tmp), mem_kib=8 * 1024 * 1024 - 400_000)
            plan = tune.make_plan(root)
            self.assertEqual(plan.configured, "auto")
            self.assertEqual(plan.settings.profile, "balanced")
            self.assertFalse(plan.live)
            errors = tune.apply(plan, root, restart_journal=False)
            self.assertEqual(errors, [])
            self.assertEqual((root / "proc/sys/vm/swappiness").read_text(), "150")
            prefs = (root / "usr/lib/firefox-esr/browser/defaults/preferences/zz-wraith-profile.js").read_text()
            self.assertIn('pref("dom.ipc.processCount", 4);', prefs)
            state = json.loads((root / "run/wraith/profile.json").read_text())
            self.assertEqual(state["profile"], "balanced")
            self.assertFalse((root / tune.LIVE_JOURNAL).exists())

    def test_apply_configured_live(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = fake_root(Path(tmp), mem_kib=32 * 1024 * 1024, live=True, zram=False, firefox=False)
            (root / "etc/wraith").mkdir(parents=True)
            (root / "etc/wraith/profile").write_text("lite\n")
            plan = tune.make_plan(root)
            self.assertEqual(plan.settings.profile, "lite")
            self.assertFalse(plan.zram_active)
            errors = tune.apply(plan, root, restart_journal=False)
            self.assertEqual(errors, [])
            self.assertEqual((root / "proc/sys/vm/swappiness").read_text(), "60")
            self.assertIn("Storage=volatile", (root / tune.LIVE_JOURNAL).read_text())
            status = tune.status(root)
            self.assertIn("Profile: lite (set by you)", status)
            self.assertIn("Live session", status)

    def test_bad_config_falls_back_to_auto(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "etc/wraith").mkdir(parents=True)
            (root / "etc/wraith/profile").write_text("ludicrous\n")
            self.assertEqual(tune.read_configured(root), "auto")

    def test_apply_reports_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = fake_root(Path(tmp), mem_kib=4 * 1024 * 1024)
            (root / "proc/sys/vm/swappiness").unlink()
            (root / "proc/sys/vm/swappiness").mkdir()  # writing will fail
            errors = tune.apply(tune.make_plan(root), root, restart_journal=False)
            self.assertTrue(any("swappiness" in e for e in errors))


if __name__ == "__main__":
    unittest.main()
