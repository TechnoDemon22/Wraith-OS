#!/usr/bin/env python3
"""Boot a built ISO in QEMU and record what happens (CI runs this).

1. BIOS boot, like a VirtualBox VM: screenshot of the boot menu, then
   Enter, then a screenshot of the desktop.
2. UEFI boot (if OVMF is installed): screenshot of the GRUB menu.
3. Live boot with a serial console: logs in as the live user and prints
   the system state (failed units, desktop processes, memory, warnings),
   then takes a screenshot of the desktop.

Screenshots are saved as PNG files in OUTDIR and also printed to stdout,
base64-encoded between "=====BEGIN name=====" and "=====END name=====" lines,
so they can be read back from a CI log.

usage: boot-test.py ISO OUTDIR
Exit status: 0 if the live desktop (labwc and waybar) came up, 1 if not.
Needs qemu-system-x86_64 and xorriso; uses KVM when /dev/kvm is usable.
"""

import base64
import os
import re
import socket
import struct
import subprocess
import sys
import time
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def branding():
    values = {}
    for line in (ROOT / "branding.env").read_text().splitlines():
        match = re.match(r'([A-Z_]+)="?(.*?)"?\s*$', line.strip())
        if match and not line.lstrip().startswith("#"):
            values[match[1]] = match[2]
    return values


def ppm_to_png(ppm: bytes) -> bytes:
    match = re.match(rb"P6\s+(\d+)\s+(\d+)\s+(\d+)\s", ppm)
    if not match:
        raise ValueError("not a binary PPM")
    width, height = int(match[1]), int(match[2])
    pixels = ppm[match.end():match.end() + width * height * 3]
    stride = width * 3
    raw = b"".join(b"\0" + pixels[y * stride:(y + 1) * stride] for y in range(height))

    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def say(text):
    print(f"[boot-test] {text}", flush=True)


def connect(path: Path, timeout=30):
    deadline = time.time() + timeout
    while True:
        try:
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            sock.connect(str(path))
            return sock
        except OSError:
            if time.time() > deadline:
                raise
            time.sleep(0.2)


class Qemu:
    def __init__(self, name, outdir: Path, args, serial=False):
        self.name, self.outdir = name, outdir
        self.monitor_path = outdir / f"{name}.monitor"
        self.serial_path = outdir / f"{name}.serial"
        for path in (self.monitor_path, self.serial_path):
            path.unlink(missing_ok=True)
        accel = ["-enable-kvm", "-cpu", "host"] if os.access("/dev/kvm", os.W_OK) else ["-accel", "tcg"]
        command = ["qemu-system-x86_64", *accel, "-m", "4096", "-smp", "2", "-display", "none",
                   "-vga", "std", "-nic", "none",
                   "-monitor", f"unix:{self.monitor_path},server=on,wait=off"]
        if serial:
            command += ["-serial", f"unix:{self.serial_path},server=on,wait=off"]
        command += args
        say(f"{name}: {' '.join(command)}")
        self.log = open(outdir / f"{name}.qemu.log", "wb")
        self.proc = subprocess.Popen(command, stdout=self.log, stderr=subprocess.STDOUT)
        self.monitor = connect(self.monitor_path)
        self.monitor.settimeout(30)
        self._read_prompt()

    def _read_prompt(self):
        data = b""
        while not data.endswith(b"(qemu) "):
            chunk = self.monitor.recv(4096)
            if not chunk:
                raise RuntimeError("QEMU monitor closed")
            data += chunk
        return data

    def hmp(self, command):
        self.monitor.sendall(command.encode() + b"\n")
        return self._read_prompt()

    def screenshot(self, label):
        ppm = self.outdir / f"{label}.ppm"
        ppm.unlink(missing_ok=True)
        self.hmp(f"screendump {ppm}")
        for _ in range(50):
            if ppm.exists() and ppm.stat().st_size > 0:
                break
            time.sleep(0.1)
        time.sleep(0.3)
        png = self.outdir / f"{label}.png"
        png.write_bytes(ppm_to_png(ppm.read_bytes()))
        ppm.unlink()
        say(f"screenshot {png.name} ({png.stat().st_size // 1024} KB)")
        return png

    def stop(self):
        try:
            self.hmp("quit")
        except (OSError, RuntimeError):
            pass
        try:
            self.proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        self.log.close()


class Serial:
    """Minimal expect() over QEMU's serial port."""

    def __init__(self, path: Path, logfile: Path):
        self.sock = connect(path)
        self.sock.settimeout(0.5)
        self.text = ""
        self.pos = 0
        self.log = open(logfile, "w", encoding="utf-8")

    def pump(self):
        try:
            data = self.sock.recv(65536)
        except socket.timeout:
            return
        if data:
            chunk = data.decode("utf-8", "replace").replace("\r", "")
            self.text += chunk
            self.log.write(chunk)
            self.log.flush()

    def expect(self, pattern, timeout):
        regex = re.compile(pattern, re.M)
        deadline = time.time() + timeout
        while time.time() < deadline:
            match = regex.search(self.text, self.pos)
            if match:
                self.pos = match.end()
                return match
            self.pump()
        return None

    def wait(self, seconds):
        deadline = time.time() + seconds
        while time.time() < deadline:
            self.pump()

    def send(self, text):
        self.sock.sendall(text.encode())


def extract_kernel(iso: Path, outdir: Path):
    """Copy the live kernel and initrd out of the ISO (/live/vmlinuz*, /live/initrd*)."""
    listing = subprocess.run(["xorriso", "-indev", str(iso), "-ls", "/live/*"], check=True,
                             capture_output=True, text=True).stdout
    names = [Path(name).name for name in re.findall(r"'([^']+)'", listing)]
    kernel = next(name for name in sorted(names) if name.startswith("vmlinuz"))
    initrd = next(name for name in sorted(names) if name.startswith("initrd"))
    subprocess.run(["xorriso", "-osirrox", "on", "-indev", str(iso),
                    "-extract", f"/live/{kernel}", str(outdir / "vmlinuz"),
                    "-extract", f"/live/{initrd}", str(outdir / "initrd.img")],
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    say(f"kernel /live/{kernel}, initrd /live/{initrd}")


def find_ovmf():
    for code, variables in (("/usr/share/OVMF/OVMF_CODE_4M.fd", "/usr/share/OVMF/OVMF_VARS_4M.fd"),
                            ("/usr/share/OVMF/OVMF_CODE.fd", "/usr/share/OVMF/OVMF_VARS.fd")):
        if Path(code).exists() and Path(variables).exists():
            return Path(code), Path(variables)
    return None


def print_png(png: Path):
    print(f"=====BEGIN {png.name}=====")
    encoded = base64.b64encode(png.read_bytes()).decode()
    for start in range(0, len(encoded), 120):
        print(encoded[start:start + 120])
    print(f"=====END {png.name}=====", flush=True)


def bios_boot(iso, outdir, shots, _brand):
    vm = Qemu("bios", outdir, ["-cdrom", str(iso), "-boot", "d"])
    try:
        time.sleep(12)
        shots.append(vm.screenshot("1-bios-boot-menu"))
        vm.hmp("sendkey ret")
        time.sleep(100)
        shots.append(vm.screenshot("2-bios-desktop"))
    finally:
        vm.stop()


def uefi_boot(iso, outdir, shots, _brand):
    ovmf = find_ovmf()
    if not ovmf:
        say("OVMF not installed, skipping the UEFI boot menu")
        return
    variables = outdir / "ovmf-vars.fd"
    variables.write_bytes(ovmf[1].read_bytes())
    vm = Qemu("uefi", outdir, ["-machine", "q35",
                               "-drive", f"if=pflash,format=raw,readonly=on,file={ovmf[0]}",
                               "-drive", f"if=pflash,format=raw,file={variables}",
                               "-cdrom", str(iso)])
    try:
        time.sleep(20)
        shots.append(vm.screenshot("3-uefi-boot-menu"))
    finally:
        vm.stop()


def live_session(iso, outdir, shots, brand):
    extract_kernel(iso, outdir)
    append = ("boot=live components noeject zswap.enabled=0 "
              "console=tty0 console=ttyS0,115200")
    vm = Qemu("live", outdir, ["-cdrom", str(iso), "-kernel", str(outdir / "vmlinuz"),
                               "-initrd", str(outdir / "initrd.img"), "-append", append], serial=True)
    serial = Serial(vm.serial_path, outdir / "serial.log")
    desktop_ok = False
    try:
        if not serial.expect(r"\S+ login: ", 400):
            say("no login prompt on the serial console; last output:")
            print(serial.text[-6000:])
            shots.append(vm.screenshot("4-live-no-login"))
            return False
        serial.send(brand.get("LIVE_USER", "wraith") + "\r")
        serial.expect(r"[Pp]assword: ", 30)
        serial.send(brand.get("LIVE_PASSWORD", "wraith") + "\r")
        serial.wait(8)
        if "(q)" in serial.text[serial.pos:]:
            serial.send("q\r")  # zsh's first-run menu
            serial.wait(2)
        serial.send("exec bash --norc --noprofile\r")
        serial.wait(2)
        serial.send("stty -echo; export PS1='' TERM=dumb SYSTEMD_PAGER= PAGER=cat COLUMNS=160; echo READY-$((40+2))\r")
        if not serial.expect(r"READY-42", 60):
            say("could not get a shell on the serial console; last output:")
            print(serial.text[-4000:])
            return False

        def run(title, command, timeout=200):
            marker = f"DONE{int(time.time() * 1000) % 100000}"
            start = serial.pos
            serial.send(f"{command} 2>&1; echo {marker}-$((1+1))\r")
            match = serial.expect(re.escape(marker) + r"-2", timeout)
            output = serial.text[start:match.start() if match else len(serial.text)].strip("\n")
            print(f"\n----- {title} -----\n{output}", flush=True)
            return output

        run("boot finished", "timeout 180 systemctl is-system-running --wait")
        serial.wait(30)  # let the desktop settle before measuring
        run("system", "uname -r; grep PRETTY_NAME /etc/os-release; ls -l /etc/os-release /usr/lib/os-release; "
                      "dpkg -S /etc/os-release /usr/lib/os-release; systemd-detect-virt; locale | head -n 3")
        run("failed units", "systemctl --failed --no-legend --plain")
        run("sessions", "loginctl list-sessions --no-legend")
        procs = run("desktop processes", "pgrep -a -u \"$(id -u)\" 'labwc|waybar|swaybg|mako|foot|swayidle|Xwayland'")
        run("memory", "free -m; echo; cat /proc/swaps; echo; zramctl; echo; "
                      "grep -E '^(MemTotal|MemAvailable|AnonPages|Shmem|Slab|SUnreclaim|KernelStack|PageTables|"
                      "VmallocUsed|Percpu|Mapped|Cached):' /proc/meminfo")
        run("largest processes (RSS KB)", "ps -eo rss,user,comm --sort=-rss | head -n 25")
        run("wraith-mem", "wraith-mem")
        run("wraith-tune", "wraith-tune --status")
        run("boot time", "systemd-analyze; systemd-analyze blame | head -n 15")
        run("renderer", "tr '\\0' '\\n' </proc/$(pgrep -x -u \"$(id -u)\" labwc)/environ | grep -E '^(WLR_|LANG)'")
        run("labwc log", "journalctl -b -t labwc --no-pager | tail -n 60")
        run("greetd log", "journalctl -b -u greetd --no-pager | tail -n 30")
        run("warnings and errors", "journalctl -b -p warning --no-pager -o short-monotonic | tail -n 120")
        desktop_ok = bool(re.search(r"\blabwc\b", procs) and re.search(r"\bwaybar\b", procs))
        shots.append(vm.screenshot("4-live-desktop"))
    finally:
        vm.stop()
    return desktop_ok


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    iso, outdir = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
    outdir.mkdir(parents=True, exist_ok=True)
    say(f"KVM: {'yes' if os.access('/dev/kvm', os.W_OK) else 'no (slow software emulation)'}")
    brand = branding()
    shots = []
    ok = False
    for step in (bios_boot, uefi_boot, live_session):
        try:
            result = step(iso, outdir, shots, brand)
        except Exception as err:  # keep going: the other boots still tell us something
            say(f"{step.__name__} failed: {err!r}")
            for log in sorted(outdir.glob("*.qemu.log")):
                print(f"--- {log.name} ---\n{log.read_text(errors='replace')[-3000:]}")
            continue
        if step is live_session:
            ok = result
    for png in shots:
        print_png(png)
    say("desktop came up" if ok else "desktop did NOT come up")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
