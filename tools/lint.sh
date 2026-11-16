#!/usr/bin/env bash
# Static checks for the build kit, run by CI and before every build you push.
#
# variant/ and installer/ are rendered into a temporary copy first, so every
# check sees the files exactly as they will go into the image.
#
# Needs: python3, shellcheck, xmllint (libxml2-utils), systemd-analyze (optional)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
failures=0

step() { printf '\n\033[1m== %s\033[0m\n' "$*"; }
fail() { printf 'FAIL: %s\n' "$*" >&2; failures=$((failures + 1)); }

step "branding.env and token rendering"
python3 "$ROOT/tools/branding.py" "$ROOT/branding.env" || fail "branding.env"
cp -a "$ROOT/variant" "$tmp/variant"
cp -a "$ROOT/installer" "$tmp/installer"
python3 "$ROOT/tools/render.py" --env "$ROOT/branding.env" "$tmp/variant" || fail "render variant"
python3 "$ROOT/tools/render.py" --env "$ROOT/branding.env" "$tmp/installer" || fail "render installer"
V="$tmp/variant"
I="$tmp/installer"
C="$V/includes.chroot"

step "shell scripts (shellcheck)"
mapfile -t shell_files < <(
    {
        find "$V" "$I" -type f -print0
        printf '%s\0' "$ROOT/build.sh" "$ROOT/build-in-container.sh" "$ROOT"/tools/*.sh
    } | xargs -0 grep -lE '^#!(/usr/bin/env (ba|da)?sh|/bin/(ba|da)?sh)' | sort
)
printf '  %s\n' "${shell_files[@]#"$tmp/"}"
shellcheck "${shell_files[@]}" || fail "shellcheck"
# labwc's autostart has no shebang; labwc runs it with sh
shellcheck -s sh "$C/etc/xdg/labwc/autostart" || fail "shellcheck autostart"
for file in "${shell_files[@]}"; do
    [ -x "$file" ] || fail "not executable: ${file#"$tmp/"}"
done

step "Python (compile + flake-style basics)"
mapfile -t py_files < <(
    { find "$V" "$ROOT/tools" "$ROOT/tests" -type f -name '*.py' -print0
      find "$V" -type f -print0 | xargs -0 grep -lE '^#!/usr/bin/(env )?python3' -Z; } |
        xargs -0 -n1 echo | sort -u
)
printf '  %s\n' "${py_files[@]#"$tmp/"}"
for file in "${py_files[@]}"; do
    python3 - "$file" <<'PY' || fail "python: $file"
import ast, sys
path = sys.argv[1]
source = open(path, encoding="utf-8").read()
tree = ast.parse(source, path)
compile(source, path, "exec")
# unused imports (simple check: imported name never used elsewhere)
imported = {}
for node in ast.walk(tree):
    if isinstance(node, ast.Import):
        for alias in node.names:
            imported[(alias.asname or alias.name).split(".")[0]] = node.lineno
    elif isinstance(node, ast.ImportFrom):
        for alias in node.names:
            imported[alias.asname or alias.name] = node.lineno
used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
used |= {n.value.id for n in ast.walk(tree) if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)}
lines = source.splitlines()
unused = [f"{name} (line {line})" for name, line in imported.items()
          if name not in used and name != "annotations" and "noqa" not in lines[line - 1]]
if unused:
    print(f"{path}: unused imports: {', '.join(unused)}")
    sys.exit(1)
PY
done

step "XML (labwc config, freedesktop menu)"
for file in "$C/etc/xdg/labwc/rc.xml" "$C/etc/xdg/labwc/menu.xml" "$C/etc/xdg/menus/wraith-applications.menu"; do
    if xmllint --noout "$file"; then echo "  ok ${file#"$C/"}"; else fail "xml: $file"; fi
done

step "JSON / INI files"
python3 - "$C" <<'PY' || fail "json/ini"
import configparser, json, pathlib, sys
root = pathlib.Path(sys.argv[1])
json.loads((root / "etc/xdg/waybar/config.jsonc").read_text())
print("  ok etc/xdg/waybar/config.jsonc")
for name in ("etc/xdg/fuzzel/fuzzel.ini", "etc/xdg/foot/foot.ini", "etc/xdg/xdg-desktop-portal/labwc-portals.conf",
             "etc/systemd/zram-generator.conf", "usr/share/wayland-sessions/wraith.desktop"):
    parser = configparser.ConfigParser(strict=True, interpolation=None, delimiters=("=",))
    parser.optionxform = str
    parser.read_string((root / name).read_text())
    print(f"  ok {name} ({len(parser.sections())} sections)")
PY

step "systemd units"
if command -v systemd-analyze >/dev/null 2>&1; then
    unit_root="$tmp/unitroot"
    mkdir -p "$unit_root"
    cp -a "$C/." "$unit_root/"
    # Base units (sysinit.target etc.) come from this machine; earlyoom
    # isn't installed here, so give its drop-in a stub unit to attach to.
    mkdir -p "$unit_root/usr/bin" "$unit_root/usr/lib/systemd/system"
    cp -a /usr/lib/systemd/system/. "$unit_root/usr/lib/systemd/system/" 2>/dev/null || true
    printf '#!/bin/sh\n' >"$unit_root/usr/bin/earlyoom"
    chmod 755 "$unit_root/usr/bin/earlyoom"
    printf '[Unit]\nDescription=stub\n[Service]\nExecStart=/usr/bin/earlyoom\n' \
        >"$unit_root/usr/lib/systemd/system/earlyoom.service"
    if out=$(systemd-analyze verify --man=no --generators=no --root="$unit_root" \
            wraith-tune.service earlyoom.service 2>&1); then
        echo "  ok wraith-tune.service, earlyoom.service (+ drop-in)"
    else
        # verify reports problems in units it pulls in from the host; only
        # fail on messages about our own files
        if grep -E 'wraith|earlyoom' <<<"$out" | grep -viE 'not found.*(multi-user|display-manager)' ; then
            fail "systemd-analyze verify"
        else
            echo "  ok (host-only warnings ignored)"
        fi
    fi
else
    echo "  systemd-analyze not found, skipped"
fi
if command -v systemd-tmpfiles >/dev/null 2>&1; then
    mkdir -p "$tmp/tmpfiles-root"
    if systemd-tmpfiles --create --root="$tmp/tmpfiles-root" "$C/etc/tmpfiles.d/wraith-mm.conf"; then
        echo "  ok tmpfiles.d/wraith-mm.conf"
    else
        fail "tmpfiles syntax"
    fi
fi

step "package lists"
python3 - "$V/package-lists" "$I/package-lists" <<'PY' || fail "package lists"
import pathlib, re, sys
seen = {}  # packages installed into the image (.list.chroot): no duplicates
count = 0
bad = False
for directory in sys.argv[1:]:
    for path in sorted(pathlib.Path(directory).glob("*.list*")):
        if not path.name.endswith((".list.chroot", ".list.binary")):
            print(f"{path.name}: live-build only reads *.list.chroot and *.list.binary"); bad = True
        for number, line in enumerate(path.read_text().splitlines(), 1):
            line = line.split(" #")[0].strip()
            if not line or line.startswith(("#", "!")):
                continue
            for pkg in line.split():
                count += 1
                if not re.fullmatch(r"[a-z0-9][a-z0-9+.-]+", pkg):
                    print(f"{path.name}:{number}: odd package name {pkg!r}"); bad = True
                if path.name.endswith(".list.chroot"):
                    if pkg in seen:
                        print(f"{path.name}:{number}: {pkg} already listed in {seen[pkg]}"); bad = True
                    seen[pkg] = path.name
print(f"  {count} packages, no duplicates" if not bad else "")
sys.exit(1 if bad else 0)
PY

step "live-build configuration that build.sh relies on"
# build.sh runs live-build with only our files (no Kali defaults behind
# them): base hooks and package lists, live user setup, boot menus.
for rel in \
    package-lists/standard.list.chroot \
    package-lists/linux-headers.list.chroot \
    package-lists/hardware-support.list.chroot \
    package-lists/virtualization.list.chroot \
    hooks/live/wraith-00-live-base.hook.chroot \
    hooks/live/wraith-85-finish.hook.chroot \
    includes.chroot/etc/live/config.conf.d/wraith.conf \
    includes.chroot/usr/lib/live/config/0031-wraith-user-setup \
    bootloaders/grub-pc/grub.cfg \
    bootloaders/grub-pc/config.cfg \
    bootloaders/grub-pc/theme.cfg \
    bootloaders/grub-pc/theme/theme.txt \
    bootloaders/syslinux_common/live.cfg.in \
    bootloaders/syslinux_common/menu.cfg \
    includes.binary/isolinux/stdmenu.cfg; do
    if [ -e "$V/$rel" ]; then echo "  ok $rel"; else fail "missing $rel"; fi
done
for rel in package-lists/installer.list.binary includes.installer/preseed.cfg; do
    if [ -e "$I/$rel" ]; then echo "  ok installer/$rel"; else fail "missing installer/$rel"; fi
done
for hook in "$V"/hooks/live/*; do
    case "$hook" in
        *.hook.chroot|*.hook.binary) ;;
        *) fail "hook names must end in .hook.chroot or .hook.binary: ${hook#"$tmp/"}" ;;
    esac
done
if grep -rIl --exclude='*.png' -e 'kali\.org/prst' -e 'Kali Linux live menu' -e 'username=kali' "$V" "$I"; then
    fail "Kali branding text left in the files above"
fi

if [ "$failures" -gt 0 ]; then
    printf '\n%d check(s) failed\n' "$failures" >&2
    exit 1
fi
printf '\nAll checks passed.\n'
