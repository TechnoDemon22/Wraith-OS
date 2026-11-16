"""wraith-menu against a fake freedesktop menu with Kali-style categories."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

import helpers

try:
    import xdg.Menu  # noqa: F401
    HAVE_PYXDG = True
except ImportError:
    HAVE_PYXDG = False

KALI_MERGE = """<!DOCTYPE Menu PUBLIC "-//freedesktop//DTD Menu 1.0//EN"
 "http://www.freedesktop.org/standards/menu-spec/1.0/menu.dtd">
<Menu>
  <Name>Applications</Name>
  <Menu>
    <Name>01-info-gathering</Name>
    <Directory>kali-info-gathering.directory</Directory>
    <Include><Category>01-info-gathering</Category></Include>
  </Menu>
  <Menu>
    <Name>11-forensics</Name>
    <Directory>kali-forensics.directory</Directory>
    <Include><Category>11-forensics</Category></Include>
  </Menu>
</Menu>
"""


def desktop(path: Path, name: str, exec_line: str, categories: str, extra: str = "") -> None:
    path.write_text(f"[Desktop Entry]\nType=Application\nName={name}\nExec={exec_line}\n"
                    f"Categories={categories}\n{extra}")


@unittest.skipUnless(HAVE_PYXDG, "python3-xdg (pyxdg) not installed")
class MenuTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="wraith-menu-"))
        variant = helpers.rendered_variant()
        menus = self.tmp / "etc/xdg/menus"
        (menus / "applications-merged").mkdir(parents=True)
        shutil.copy(variant / "includes.chroot/etc/xdg/menus/wraith-applications.menu", menus)
        (menus / "applications-merged/kali-applications.menu").write_text(KALI_MERGE)
        share = self.tmp / "share"
        apps = share / "applications"
        apps.mkdir(parents=True)
        dirs = share / "desktop-directories"
        dirs.mkdir()
        (dirs / "kali-info-gathering.directory").write_text("[Desktop Entry]\nType=Directory\nName=01 - Information Gathering\n")
        (dirs / "kali-forensics.directory").write_text("[Desktop Entry]\nType=Directory\nName=11 - Forensics\n")
        desktop(apps / "kali-scanner.desktop", "scanner & co", 'sh -c "scanner -h;${SHELL:-bash}"', "01-info-gathering;", "Terminal=true\n")
        desktop(apps / "kali-disk.desktop", "disk tool", "disktool", "11-forensics;")
        desktop(apps / "browser.desktop", "Web <Browser>", "browser %u", "Network;WebBrowser;")
        desktop(apps / "odd.desktop", "Odd one", "odd", "Unknown;")
        desktop(apps / "hidden.desktop", "Hidden", "hidden", "Network;", "NoDisplay=true\n")
        self.menu_file = menus / "wraith-applications.menu"
        self.env = {
            **os.environ,
            "XDG_CONFIG_DIRS": str(self.tmp / "etc/xdg"),
            "XDG_DATA_DIRS": str(share),
            "XDG_CONFIG_HOME": str(self.tmp / "home/.config"),
            "XDG_DATA_HOME": str(self.tmp / "home/.local/share"),
            "XDG_CACHE_HOME": str(self.tmp / "home/.cache"),
            "HOME": str(self.tmp / "home"),
        }

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_menu(self, *extra):
        result = subprocess.run(
            [sys.executable, str(helpers.BIN / "wraith-menu"), "--menu-file", str(self.menu_file), *extra],
            env=self.env, capture_output=True, text=True, check=True,
        )
        return result.stdout

    def test_generates_labwc_pipe_menu(self):
        output = self.run_menu("--no-cache")
        root = ET.fromstring(output)  # well-formed XML, special characters escaped
        self.assertEqual(root.tag, "openbox_pipe_menu")
        menus = {m.get("label"): m for m in root.iter("menu")}
        self.assertIn("01 - Information Gathering", menus)
        self.assertIn("11 - Forensics", menus)
        self.assertIn("Internet", menus)
        self.assertIn("Other", menus)
        ids = [m.get("id") for m in root.iter("menu")]
        self.assertEqual(len(ids), len(set(ids)), "menu ids must be unique")
        items = {i.get("label"): i.find("action").get("command") for i in root.iter("item")}
        self.assertEqual(items["scanner & co"], "wraith-run --desktop kali-scanner.desktop")
        self.assertEqual(items["Web <Browser>"], "wraith-run --desktop browser.desktop")
        self.assertIn("Odd one", [i.get("label") for i in menus["Other"].iter("item")])
        self.assertNotIn("Hidden", items)
        self.assertNotIn("Development", menus)  # empty menus are hidden

    def test_cache(self):
        first = self.run_menu()
        cache = list((self.tmp / "home/.cache/wraith").glob("menu-*.xml"))
        self.assertEqual(len(cache), 1)
        self.assertEqual(self.run_menu(), first)
        # A new application changes the key, so the menu is rebuilt
        desktop(self.tmp / "share/applications/new.desktop", "Brand new", "new", "Graphics;")
        os.utime(self.tmp / "share/applications", None)
        self.assertIn("Brand new", self.run_menu())

    def test_missing_menu_file(self):
        self.menu_file = self.tmp / "nope.menu"
        output = self.run_menu("--no-cache")
        self.assertIn("Missing", ET.fromstring(output).find("item").get("label"))


if __name__ == "__main__":
    unittest.main()
