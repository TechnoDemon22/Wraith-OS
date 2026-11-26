# Customizing the image

## Name, live user, colours

Edit `branding.env` and rebuild. Every `{{KEY}}` token in `variant/` is
replaced at build time. The boot splash, wallpaper, panel, terminal and
launcher colours all follow the `COLOR_*` values. The command names
(`wraith-*`) and file names keep the codename; renaming those is a
search-and-replace across `variant/`, `tools/` and `tests/`.

`python3 tools/branding.py branding.env` checks your values.

## Which tools are installed

- `--tools none|headless|default|large|everything` picks Kali's
  tool collection (`kali-linux-<tier>`). `--tools ctf` is `default` plus
  Kali's forensics, reverse-engineering and crypto/stego sets and a few
  optional extras (see `build.sh`).
- A list whose name ends in `-optional.list.chroot` holds nice-to-have
  packages: the preflight check leaves out any that Kali doesn't have,
  instead of stopping the build.
- `--with-defensive` adds Kali Purple's defensive sets.
- For individual packages, add a list file such as
  `variant/package-lists/my-extras.list.chroot`, one package per line. Lines
  starting with `#` are comments. `#if ARCHITECTURES amd64` ... `#endif`
  limits lines to some architectures.

The build checks every package name first (`tools/preflight.sh`), so a typo
fails in seconds, not after an hour.

## Adding files and settings

Anything under `variant/includes.chroot/` is copied into the image at the
same path. System-wide defaults for the desktop live in
`variant/includes.chroot/etc/xdg/`:

| File | What it controls |
| --- | --- |
| `labwc/rc.xml` | keyboard shortcuts, window behaviour, touchpad |
| `labwc/menu.xml` | right-click menu |
| `labwc/autostart` | programs started at login |
| `labwc/environment` | session environment variables |
| `labwc/themerc-override` | window colours |
| `waybar/config.jsonc`, `waybar/style.css` | panel |
| `fuzzel/fuzzel.ini` | launcher |
| `foot/foot.ini` | terminal |
| `mako/config` | notifications |

Users can override any of these by copying the file to `~/.config/<app>/`.

## Running commands during the build

Add a script to `variant/hooks/live/` with a name ending in `.hook.chroot`
and make it executable. It runs inside the image after all packages are
installed, as root, in name order: `wraith-00-live-base` first (the live
system basics), `wraith-85-finish` (rebuilds the initramfs) and
`wraith-90-report` last.

## Services kept off

`variant/includes.chroot/usr/local/share/wraith/heavy-services.list` (unit,
a tab, a description). The build disables every listed unit present in the
image, and `wraith-services` shows the same list at runtime.

## How build.sh uses live-build

`build.sh` prepares the configuration in `.work/config` and builds in
`.work/live` (in the container: a volume). It calls live-build directly,
`lb config` and then `lb build`, with the settings of Kali's official live
images. `./build.sh --dry-run` prints the exact `lb config` command. Add
live-build options there if you need them; the
[live-build manual](https://live-team.pages.debian.net/live-manual/) lists
them.

Downloaded packages stay in `.work/live/cache`, so a rebuild only downloads
what changed. The base system is rebuilt every time, so each ISO has
today's Kali Rolling packages. The full live-build output is saved as
`images/<name>.log`; `--verbose` also shows it while building.

## Checks before you push

```bash
./tools/lint.sh                          # shellcheck, XML/JSON/INI, units, lists
python3 -m unittest discover -s tests    # tool and hook tests
./build.sh --dry-run                     # prepare the configuration without building
```

CI runs the first two on every push. ISO builds run when you push a
`build/<tools>` branch (e.g. `git push origin main:build/none`) or a
`build-<tools>-*` tag, or start the workflow by hand (Actions, "ci",
"Run workflow"). The ISO is published under Releases.
