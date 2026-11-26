# Roadmap

## v0.1: first build kit (this version)

- [x] Build with live-build from Kali Rolling, with Kali's live image settings
- [x] Container build for WSL2 / any Linux / CI
- [x] Branding from one file; rebranded boot menus, splash, wallpaper, os-release
- [x] labwc desktop: panel, launcher, terminal server, notifications, lock, screenshots
- [x] greetd + tuigreet login; live autologin
- [x] zram, earlyoom, sysctl/tmpfiles/udev tuning, adaptive profile
- [x] Per-app cgroups (`wraith-run`), `wraith-mem`, `wraith-hibernate`, `wraith-services`
- [x] Kali tool categories in the desktop menu
- [x] Kali trademark audit and strict debranding
- [x] Boot test in CI: every ISO boots in QEMU (BIOS, UEFI, live desktop)
  and reports boot time, idle RAM and failed services
- [x] `wraith-persist`: persistence on a second disk or VM disk; the boot
  test checks that a saved file survives a reboot
- [x] `--tools ctf` for CTF competitions
- [x] VirtualBox: shared folders, shared clipboard helper (clipboard still
  to be tried in a real VirtualBox)
- [ ] Persistence on the same USB stick the system boots from
- [ ] **First boot on real hardware, VirtualBox and VMware; fix what breaks**
- [ ] Measure Kali Xfce the same way and publish the comparison

## v0.2: measure and harden

- RAM budget in CI: fail the build if idle memory grows past the budget
  (the boot test already measures it)
- Trim the idle desktop: start the desktop portals only when an app needs
  them, and look at a lighter panel
- Dark Qt theme (Wireshark and other Qt tools)
- Panel indicator for hibernated apps; one-click wake
- Optional cache warming for the apps you use most (Balanced and Performance only)
- Own installer (Calamares, or a rebranded text installer), then Btrfs
  snapshots before every upgrade, with rollback

## v0.3: workflow

- Engagement workspaces: one command creates a project folder with a scope
  file, notes, screenshots and terminal logs
- Scope firewall: outgoing traffic only to targets listed in the scope file
- Report drafts from a workspace
- Tool store: browse Kali's tool categories and install or remove them
  without rebuilding

## v0.4: AI agents

- MCP server exposing OS actions (workspaces, scope checks, log
  summaries, report drafts), with confirmation before anything runs, a
  sandbox and an audit log
- Agent launcher for the official CLIs (Claude Code, Codex CLI, Gemini CLI),
  each signed in by the user in its own client; API keys and local models
  (Ollama) as alternatives

## Later

- Optional Windows app support (Wine, opt-in)
- WSL2 image, Docker image, ARM / Raspberry Pi build
