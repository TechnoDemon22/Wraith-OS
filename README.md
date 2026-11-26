# Wraith OS

A light, live Linux for security work. It boots from USB or a VM. It uses
Kali's tool packages with a much lighter desktop and a performance layer
built to stay responsive on small machines.

- **Kali's tools, Kali's updates.** Built from Kali Rolling's packages
  with live-build, the tool Kali makes its own ISOs with, and the same
  settings. Pick how many tools go in with `--tools`.
- **Wayland desktop instead of Xfce + Xorg.** It uses labwc (an
  Openbox-style compositor), a foot terminal server, the fuzzel launcher
  and the waybar panel. Xwayland starts only when an X11 app needs it.
- **Memory that goes further.** zram compresses swap in RAM, earlyoom
  stops the out-of-memory freeze, and boot-time tuning matches the machine
  (Lite, Balanced or Performance).
- **Honest per-app RAM.** Every app gets its own cgroup. The panel shows
  what each app really uses, and you can hibernate idle apps into zram.
- **Nothing heavy runs by default.** Databases, servers, scanners and
  daemons are installed but stopped. Start them when you need them.

> **Status: v0.1.** The ISO builds on GitHub, and every build is booted
> automatically in QEMU: BIOS and UEFI boot menus, then the live desktop
> (see [How light is it?](#how-light-is-it)). It has **not been tried on
> real hardware yet**. See [Known gaps](#known-gaps).

---

## Build the ISO

You need about **40 GB of free disk** and **30-90 minutes** (more with
`--tools large` or `everything`). The build downloads several GB of
packages from Kali's mirrors.

### Option A: Windows, with Kali on WSL2 (no Docker needed)

1. One-time setup in **PowerShell**: `wsl --install -d kali-linux`, then
   choose a user name and password in the Kali window that opens.
2. Unzip this kit, e.g. into your Downloads folder.
3. In the **Kali** window, run (replace `<you>` with your Windows user name):

   ```bash
   bash /mnt/c/Users/<you>/Downloads/wraith-os/tools/wsl-build.sh
   ```

The script installs the build tools, builds the ISO in your WSL home folder
(fast, and Linux file permissions work there), and copies the ISO to your
Windows **Downloads** folder. If VirtualBox is installed, it also creates a
VM called "Wraith OS" (4 GB RAM, 2 CPUs) with the ISO attached. Open
VirtualBox and press Start.

With no options it builds **without the tool collection**: the quickest
first test (about 30-60 minutes, ~2 GB of downloads). Then run it again with
`--tools default` for Kali's standard tools. Downloads are reused, and the VM
gets the new ISO. Other options: `--no-vm`, `--vm-memory 6144`, and any
`build.sh` option.

### Option B: any Linux (or WSL2 with Docker Desktop), using a container

1. Install **Docker Desktop** with the WSL2 backend (Windows), or Docker
   or Podman (Linux).
2. Clone this repository **inside WSL** (e.g. `~/wraith-os`, not
   `/mnt/c/...`). The build also works from a Windows drive, just slower.
3. Build:

   ```bash
   ./build-in-container.sh --tools default
   ```

The ISO, its checksum and a build report appear in `images/`. Downloads are
kept in a container volume, so rebuilds are much faster.

### Option C: on GitHub (nothing to install)

Push this repository to GitHub, then start a build in one of three ways:
open **Actions, ci, Run workflow** and pick the tool set; push a branch
named `build/<tools>`; or push a tag named `build-<tools>-<anything>`:

```bash
git push origin main:build/none       # quickest first ISO
git push origin main:build/default    # with Kali's standard tools
```

GitHub builds the ISO
(about an hour) and publishes it on the repo's **Releases** page as a
pre-release. Files bigger than 2 GB are split, and the release notes show
how to join them. Release files don't use your Actions storage quota.
In a **public** repo, releases are public downloads, so these builds
automatically use `--debrand-strict` (see
[Before you share an ISO publicly](#before-you-share-an-iso-publicly)).

### Option D: on Kali Linux

```bash
sudo apt install -y git live-build debootstrap cdebootstrap python3 curl wget
sudo ./build.sh --tools default
```

### Build options

| Option | What it does |
| --- | --- |
| `--tools none` | Kali's core system only, with no tool collection. Fastest test build. |
| `--tools headless` | Kali's command-line tools |
| `--tools default` | Kali's standard selection (what the Kali ISO ships) |
| `--tools ctf` | For CTF competitions: `default` plus Kali's forensics, reverse-engineering and crypto/stego sets, Ghidra and CyberChef. (Volatility 3 isn't in Kali right now: `pipx install volatility3`.) About 6 GB. |
| `--tools large` / `everything` | Bigger Kali selections. `everything` is very large. |
| `--with-defensive` | Adds Kali Purple's defensive sets (identify, protect, detect, respond, recover) |
| `--slim` | Drops translations and docs for a smaller ISO |
| `--installer` | Adds the Debian/Kali text installer (Kali-branded, see below) |
| `--debrand-strict` | Deletes Kali logo and theme images. Do this before sharing ISOs. |
| `--dry-run` | Prepares everything without building, to see what would go in |
| `--mirror URL` | Downloads packages from another Kali mirror |
| `--verbose` | Shows all of live-build's output (it is always saved in `images/*.log`) |

Run `./build.sh --help` for the full list.

## Try it

- **VirtualBox:**
  1. Machine > New: type Linux, version Debian (64-bit). Leave the ISO
     field empty (so VirtualBox doesn't try an unattended install), 4096 MB
     RAM, 2 CPUs, no virtual hard disk.
  2. Settings > Display: graphics controller VMSVGA, 128 MB video memory
     (3D acceleration isn't needed).
  3. Settings > Storage: click the empty optical drive and choose the ISO.
  4. Start the VM and press Enter at the boot menu.
  5. Optional: copy and paste with your computer. In the VM window, turn
     on Devices > Shared Clipboard > Bidirectional (VirtualBox 7.2.10 or
     newer works best). Shared folders marked "Auto-mount" appear under
     `/media/sf_<name>`.
- **QEMU:** `qemu-system-x86_64 -enable-kvm -m 4096 -smp 2 -cdrom images/wraith-0.1-live-amd64.iso`
- **USB:** write the ISO in DD mode (Rufus) or with `sudo dd if=… of=/dev/sdX bs=4M status=progress`.
- **Login:** the live session logs in automatically. User `wraith`,
  password `wraith`. Change these in `branding.env`.

### Keep your files between boots (persistence)

A live system starts fresh at every boot, and keeps new files in RAM.
`wraith-persist` turns a second disk into saved storage:

1. VirtualBox: shut the VM down. Settings > Storage > SATA controller >
   Add hard disk > Create: 30 GB, dynamically allocated. (On a PC: plug in
   a second USB stick; it gets erased.)
2. Start the VM and run `wraith-persist` to see the disks, then
   `sudo wraith-persist /dev/sda`.
3. Restart and choose **Live system with persistence** in the boot menu.
   From then on, files, settings and the tools you install stay, and
   downloads go to the disk instead of RAM. The plain "Live system" entry
   still starts fresh.

`--encrypt` protects the disk with a passphrase; boot with "Live system
with encrypted persistence" and type it. Persistence on the same USB stick
you booted from isn't supported yet.

### Keys

| Keys | Action |
| --- | --- |
| Super+Enter / Super+Space | Terminal / launcher |
| Super+E / Super+B | Files / browser |
| Super+M / Super+H | Memory by app / hibernate an app |
| Super+L / Super+Esc | Lock / power menu |
| Super+Q, Super+F, Super+arrows | Close, fullscreen, maximize/minimize/snap |
| Super+1..4, Super+Shift+1..4 | Switch / move to desktop |
| Print, Shift+Print | Screenshot, full or region |

Right-click the desktop for the menu. **Applications** lists Kali's tool
categories.

### Commands

| Command | What it does |
| --- | --- |
| `wraith-mem` | Memory per app (each app's cgroup), plus zram compression |
| `wraith-hibernate list / freeze / thaw APP` | Pause an idle app and compress its RAM. Waking it is instant. |
| `wr CMD` (`wraith-run`) | Run a command in its own cgroup. `--bg` lowers its CPU priority. |
| `wraith-services` | Lists heavy services. `start/stop/enable/disable NAME` controls them. |
| `wraith-tune --status` | Active profile, RAM and zram state. `sudo wraith-tune --set lite` changes the profile. |
| `wraith-persist` | Shows whether persistence is on, and sets up a disk for it (see above) |

## How light is it?

The target is **under 300 MB of RAM used at idle** on the live desktop.
Every CI build measures it (`tools/boot-test.py`: QEMU with KVM, 4 GB of
RAM, a `--tools none` build, about a minute after the desktop starts):

| Measure | Result |
| --- | --- |
| Boot, kernel start to desktop | about 9 s |
| RAM used by programs and the kernel (total minus free minus cache, as htop counts it) | about 230 MB |
| `free`'s "used" (total minus *available*) | about 590 MB |

The two RAM numbers differ because newer versions of `free` also count
memory the kernel keeps in reserve (raised a little by the reclaim tuning
below) and cache it can't drop at once. The biggest programs are the panel
(waybar, ~48 MB), the compositor (~36 MB), the desktop portals (~44 MB)
and the password-prompt agent (~24 MB). A default Kali Xfce session is
often quoted at 0.8-1 GB; it hasn't been measured the same way here yet.
To measure on your machine, boot, wait two minutes, open a terminal and
run `free -h` and `wraith-mem`.

[docs/PERFORMANCE.md](docs/PERFORMANCE.md) explains every tweak: what it
does, why, and how to check or undo it.

## Project layout

```
branding.env            name, version, live user, colours (edit this)
build.sh                builds on Kali: runs live-build with our configuration
build-in-container.sh   same, inside a Kali container (WSL2, any Linux, CI)
variant/                the live-build configuration (becomes config/)
  package-lists/        what gets installed
  hooks/live/           scripts run inside the image during the build
  includes.chroot/      files copied into the image (/etc, /usr/local)
  bootloaders/, includes.binary/   boot menus (rebranded)
installer/              extra configuration for --installer
tools/                  render.py (branding), make-art.py (splash and
                        wallpaper), preflight.sh, lint.sh, Containerfile
tests/                  unit tests (python3 -m unittest discover -s tests)
docs/                   performance notes, customizing, roadmap
```

How a build works: `build.sh` copies `variant/` (plus `installer/` with
`--installer`) to `.work/config`, fills in the branding, draws the boot
splash and checks that every package exists. Then it runs
[live-build](https://live-team.pages.debian.net/live-manual/) itself in
`.work/live`: `lb config` with the same settings as Kali's official live
images (Kali Rolling, Kali's keyring and mirrors, firmware, kernel headers)
and our name and boot options, then `lb build`. It doesn't use Kali's
wrapper scripts, so changes to those can't break the build. The full log
is saved next to the ISO.

## Before you share an ISO publicly

Kali Linux is a trademark of OffSec. Kali's EULA says a modified image must
replace every image containing the Kali trademark. Building for yourself is
fine. Before you publish an ISO:

1. Build with `--debrand-strict`.
2. Check `images/*.branding-audit.txt`. Every remaining `brand` line must
   be gone, and check the `review` lines too.
3. Don't use `--installer` until the installer is rebranded (on the roadmap).
4. Check the licences of Kali's non-free packages in your tool selection.
   Some, like Burp Suite Community, are proprietary.
5. Don't use "Kali" in your OS name or domain.

## Known gaps

- Booted only in QEMU so far (the automatic test in CI). VirtualBox,
  VMware and real hardware still need trying.
- No installer of its own yet. It's a live system with optional USB
  persistence.
- Qt apps (e.g. Wireshark) use the light Qt theme. A dark Qt theme is on the
  roadmap.
- Tools you start by hand in a terminal share that terminal's cgroup
  (tools started from the menu or launcher get their own). Use `wr` to give
  a heavy job its own cgroup.

See [docs/ROADMAP.md](docs/ROADMAP.md) for what comes next.
