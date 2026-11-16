# Performance: what the image changes and why

Every change is a plain config file under `variant/includes.chroot/` or a
build hook under `variant/hooks/live/`. Nothing here disables a security
feature: CPU vulnerability mitigations, ASLR, AppArmor and Firefox's site
isolation all stay on.

## Smaller baseline

| What | Where | Why |
| --- | --- | --- |
| labwc (Wayland) instead of Xfce + Xorg + lightdm | `package-lists/wraith-desktop.list.chroot` | Fewer, smaller processes. On Wayland apps can't read each other's keystrokes or screen contents the way X11 allows. |
| Xwayland only on demand | `etc/xdg/labwc/rc.xml` (`xwaylandPersistence`) | The X server runs only while an X11 app (e.g. a Java GUI) is open. |
| One foot server for all terminals | `etc/xdg/labwc/autostart`, `usr/local/bin/wraith-terminal` | Each extra terminal window costs almost nothing. |
| greetd + tuigreet login | `hooks/live/wraith-20-desktop.hook.chroot` | A text-mode greeter instead of an X server just for the login screen. |
| Heavy services installed but off | `usr/local/share/wraith/heavy-services.list`, `hooks/live/wraith-30-services.hook.chroot` | Databases, servers, scanners, mDNS, printing, Bluetooth etc. cost nothing until you start them (`wraith-services`). |
| No background apt/man-db timers | same hook | No surprise disk and CPU spikes after boot. |
| Audio starts on demand | PipeWire's socket activation | The audio stack starts the first time something plays sound. |

Check: `systemctl list-units --type=service --state=running`, `wraith-mem`.

## Memory goes further

| What | Where | Why |
| --- | --- | --- |
| zram swap, zstd, up to RAM size (max 8 GiB) | `etc/systemd/zram-generator.conf` | Compressed swap in RAM. Typical data compresses 2-4x. Nothing is written to disk, which suits USB sticks and forensics. |
| `vm.swappiness` 100-180, `page-cluster 0`, watermark tuning | `etc/sysctl.d/90-wraith.conf`, `wraith-tune` | With zram, swapping is cheap, so the kernel keeps useful file cache instead. |
| Multi-generational LRU on | `etc/tmpfiles.d/wraith-mm.conf` | Better choices about what to evict under memory pressure. |
| Transparent huge pages: `madvise` | same | No hidden memory bloat from forced 2 MiB pages. |
| KSM on | same | Deduplicates identical pages of VMs. Idle when no VM runs. |
| earlyoom, with notifications | `etc/systemd/system/earlyoom.service.d/10-wraith.conf`, `usr/local/bin/wraith-oom-notify` | When memory is nearly gone, it kills the biggest offender (browser tabs and Java apps first) instead of letting the desktop freeze for minutes. The compositor, panel, terminal server and system daemons are never picked. |
| Live sessions log to RAM, capped | `wraith-tune` + `etc/systemd/journald.conf.d/` | Logs can't slowly fill the RAM-backed live overlay. |

Check: `wraith-tune --status` (zram ratio), `zramctl`, `cat /sys/kernel/mm/lru_gen/enabled`,
`journalctl -u earlyoom`.

## Responsive under load

| What | Where | Why |
| --- | --- | --- |
| Small write-back limits | `etc/sysctl.d/90-wraith.conf`, `wraith-tune` | Copying a big file to a slow USB stick doesn't stall every app. |
| BFQ on USB sticks and HDDs, `none`/`mq-deadline` on SSDs | `etc/udev/rules.d/60-wraith-iosched.rules` | Interactive I/O stays fast while a big copy runs. |
| Every app in its own cgroup | `usr/local/bin/wraith-run`, fuzzel's `launch-prefix` | Per-app RAM accounting, hibernation, and the OOM killer can pick one app. |
| Low-priority slice | `etc/systemd/user/background.slice` | `wr --bg CMD` gets 1/5 of the CPU when interactive apps are busy, and all of it otherwise. |
| No animations, no shadows | `rc.xml`, `zz_wraith.gschema.override` | Less GPU and CPU work, and the desktop feels instant. |
| CPU drawing (pixman) in virtual machines | `usr/local/bin/wraith-session` | VMs rarely have GPU acceleration. Software OpenGL (llvmpipe) made the compositor use about 100 MB more RAM and was slower; plain CPU drawing is enough for a 2D desktop. Override with `WLR_RENDERER=gles2` in `~/.config/labwc/environment`. |

## Adaptive profile (`wraith-tune`)

Runs at boot (`wraith-tune.service`) and picks a profile from MemTotal:

| | Lite (< 6 GB) | Balanced (6-14 GB) | Performance (14 GB+) |
| --- | --- | --- | --- |
| `vm.swappiness` (zram) | 180 | 150 | 100 |
| `vm.vfs_cache_pressure` | 100 | 80 | 50 |
| `vm.dirty_bytes` | 64 MiB | 128 MiB | 256 MiB |
| Firefox content processes | 2 (+1 per site) | 4 (+2 per site) | Firefox default |
| Firefox unloads tabs when memory is low | yes | yes | default |

Choose by hand: `sudo wraith-tune --set lite|balanced|performance|auto`.

## Hibernating apps (`wraith-hibernate`)

`freeze` pauses the app's cgroup (it uses no CPU), then asks the kernel to
reclaim its memory (`memory.reclaim`). On this system that compresses its
pages into zram. `thaw` resumes it, and pages come back as the app touches
them. Use it for idle GUI apps, such as a browser you aren't using right now.
Don't use it for something mid-job: a paused scan or download stops completely.

## Boot

- No graphical boot splash (`splash` is removed from the kernel command line).
- `NetworkManager-wait-online` is disabled, so boot doesn't wait for the network.
- No library-cache rebuild at every boot. systemd rebuilds caches
  (`ldconfig.service` and friends) when `/usr` looks newer than the
  `/etc/.updated` stamp, which is always the case on a live system. The
  build refreshes the caches and writes the stamps
  (`hooks/live/wraith-85-finish.hook.chroot`). In the first boot test this
  took 8 of the 15 seconds to the desktop.
- The text consoles don't log the live user in (only the desktop does).
- The **load into RAM** boot entry (`toram`) copies the whole system into
  memory: everything is fast afterwards and the USB stick can be removed.
  It needs RAM larger than the ISO plus working space (8 GB+, ideally 16 GB).

## Undoing a change

Delete or edit the file in `variant/includes.chroot/` (or on a running
system, the same path under `/`), or re-enable a service with
`sudo systemctl enable --now NAME`.
