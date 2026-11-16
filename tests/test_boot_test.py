"""tools/boot-test.py helpers (the QEMU boots themselves only run in CI)."""

import socket
import tempfile
import unittest
import zlib
from pathlib import Path

import helpers
from test_build_tools import read_png

boot = helpers.load_tool("boot-test.py")


class BootTestHelperTests(unittest.TestCase):
    def test_ppm_to_png(self):
        ppm = b"P6\n2 2\n255\n" + bytes([255, 0, 0, 0, 255, 0, 0, 0, 255, 9, 9, 9])
        png = boot.ppm_to_png(ppm)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "shot.png"
            path.write_bytes(png)
            self.assertEqual(read_png(path), (2, 2, 2))
        idat = png[png.index(b"IDAT") + 4:png.index(b"IEND") - 8]
        self.assertEqual(zlib.decompress(idat), b"\0" + ppm[11:17] + b"\0" + ppm[17:23])
        with self.assertRaises(ValueError):
            boot.ppm_to_png(b"P3\n1 1\n255\n0 0 0\n")

    def test_branding_values(self):
        values = boot.branding()
        self.assertTrue(values["LIVE_USER"])
        self.assertTrue(values["LIVE_PASSWORD"])
        self.assertNotIn('"', values["OS_NAME"])

    def test_serial_expect(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "serial.sock"
            server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            server.bind(str(path))
            server.listen(1)
            serial = boot.Serial(path, Path(tmp) / "serial.log")
            conn, _ = server.accept()
            try:
                conn.sendall(b"[ OK ] Started things.\r\nwraith login: ")
                self.assertIsNotNone(serial.expect(r"\S+ login: ", 5))
                conn.sendall(b"output line\r\nDONE7-2\r\n")
                start = serial.pos
                match = serial.expect(r"DONE7-2", 5)
                self.assertIsNotNone(match)
                self.assertIn("output line", serial.text[start:match.start()])
                self.assertNotIn("\r", serial.text)
                self.assertIsNone(serial.expect(r"never", 1))
            finally:
                conn.close()
                server.close()
                serial.sock.close()
                serial.log.close()
            self.assertIn("output line", (Path(tmp) / "serial.log").read_text())


if __name__ == "__main__":
    unittest.main()
