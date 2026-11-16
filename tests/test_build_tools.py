import os
import stat
import struct
import tempfile
import unittest
import zlib
from pathlib import Path

import helpers

branding = helpers.load_tool("branding.py")
render = helpers.load_tool("render.py")
art = helpers.load_tool("make-art.py")


def read_png(path: Path):
    data = path.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n", "not a PNG"
    pos, chunks = 8, {}
    while pos < len(data):
        length = struct.unpack(">I", data[pos:pos + 4])[0]
        kind = data[pos + 4:pos + 8]
        body = data[pos + 8:pos + 8 + length]
        crc = struct.unpack(">I", data[pos + 8 + length:pos + 12 + length])[0]
        assert crc == zlib.crc32(kind + body) & 0xFFFFFFFF, f"bad CRC in {kind}"
        chunks.setdefault(kind, b"")
        chunks[kind] += body
        pos += 12 + length
    width, height, depth, color_type = struct.unpack(">IIBB", chunks[b"IHDR"][:10])
    raw = zlib.decompress(chunks[b"IDAT"])
    channels = 4 if color_type == 6 else 3
    assert len(raw) == height * (1 + width * channels)
    return width, height, color_type


class BrandingTests(unittest.TestCase):
    def test_repo_branding_is_valid(self):
        values = branding.load(helpers.REPO / "branding.env")
        self.assertEqual(values["COLOR_ACCENT_RAW"], values["COLOR_ACCENT"].lstrip("#").lower())
        self.assertLessEqual(len(values["ISO_VOLUME"]), 32)

    def test_validation_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = Path(tmp) / "branding.env"
            text = (helpers.REPO / "branding.env").read_text()
            env.write_text(text.replace('LIVE_PASSWORD="wraith"', 'LIVE_PASSWORD="has space"'))
            with self.assertRaises(branding.BrandingError):
                branding.load(env)
            env.write_text(text.replace('OS_ID="wraith"', 'OS_ID="Bad_ID"'))
            with self.assertRaisesRegex(branding.BrandingError, "OS_ID"):
                branding.load(env)
            env.write_text(text + "\nBROKEN LINE\n")
            with self.assertRaises(branding.BrandingError):
                branding.load(env)


class RenderTests(unittest.TestCase):
    def test_render_text(self):
        text, missing = render.render_text("a {{X}} b {{Y}} {single} {{lower}}", {"X": "1"})
        self.assertEqual(text, "a 1 b {{Y}} {single} {{lower}}")
        self.assertEqual(missing, {"Y"})

    def test_render_tree_keeps_modes_and_skips_binary(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            script = root / "bin/tool"
            script.parent.mkdir()
            script.write_text("#!/bin/sh\necho {{NAME}}\n")
            script.chmod(0o755)
            (root / "image.png").write_bytes(b"\x89PNG{{NAME}}\0")
            (root / "link").symlink_to("bin/tool")
            problems = render.render_tree(root, {"NAME": "Wraith"})
            self.assertEqual(problems, [])
            self.assertEqual(script.read_text(), "#!/bin/sh\necho Wraith\n")
            self.assertTrue(script.stat().st_mode & stat.S_IXUSR)
            self.assertIn(b"{{NAME}}", (root / "image.png").read_bytes())
            (root / "bad.txt").write_text("{{MISSING}}")
            self.assertEqual(render.render_tree(root, {"NAME": "x"}), ["bad.txt: {{MISSING}}"])

    def test_whole_variant_renders(self):
        variant = helpers.rendered_variant()
        leftovers = []
        for path in variant.rglob("*"):
            if path.is_file() and not path.is_symlink() and render.is_text(path):
                if render.TOKEN.search(path.read_text()):
                    leftovers.append(str(path))
        self.assertEqual(leftovers, [])
        # Executables stay executable after rendering
        self.assertTrue(os.access(variant / "includes.chroot/usr/local/bin/wraith-tune", os.X_OK))
        self.assertTrue(os.access(variant / "hooks/live/wraith-20-desktop.hook.chroot", os.X_OK))


class ArtTests(unittest.TestCase):
    def test_generate(self):
        values = branding.load(helpers.REPO / "branding.env")
        with tempfile.TemporaryDirectory() as tmp:
            paths = art.generate(values, Path(tmp))
            sizes = {str(p.relative_to(tmp)): read_png(p)[:2] for p in paths}
            self.assertEqual(sizes["bootloaders/grub-pc/theme/select_c.png"], (8, 36))
            self.assertEqual(sizes["bootloaders/grub-pc/theme/select_e.png"], (5, 36))
            self.assertEqual(sizes["bootloaders/grub-pc/splash.png"], (1024, 768))
            self.assertEqual(sizes["includes.binary/isolinux/splash.png"], (640, 480))
            self.assertEqual(sizes["includes.chroot/usr/local/share/wraith/wallpaper.png"], (1920, 1080))
            self.assertEqual(read_png(Path(tmp) / "bootloaders/grub-pc/theme/select_c.png")[2], 6)  # RGBA

    def test_text_fits(self):
        self.assertEqual(art.text_width("AB", 1), 11)
        long_name = "A VERY LONG OPERATING SYSTEM NAME"
        scale = art.fit_scale(long_name, 600, 10)
        self.assertLessEqual(art.text_width(long_name, scale), 600)
        self.assertEqual(art.glyph("z"), art.glyph("Z"))
        self.assertEqual(art.glyph("~"), art.glyph("?"))


if __name__ == "__main__":
    unittest.main()
