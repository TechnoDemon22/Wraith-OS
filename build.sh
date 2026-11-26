#!/usr/bin/env bash
# Build the live ISO with live-build from Kali Rolling's packages.
#
# Run this on Kali Linux as root, or use ./build-in-container.sh on any
# other Linux system (including WSL2). See README.md for the details.
#
# build.sh drives live-build (lb config + lb build) itself, with the same
# settings as Kali's official live images, so changes to Kali's wrapper
# scripts can't break the build.
# shellcheck disable=SC2153  # OS_NAME, OS_VERSION, OS_ID come from branding.env
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# Absolute paths: the build changes directory
WORK="$(realpath -m "${WORK_DIR:-$ROOT/.work}")"
OUT="$(realpath -m "${OUT_DIR:-$ROOT/images}")"
CONFIG="$WORK/config"   # rendered configuration (variant/ + extras)
LIVE="$WORK/live"       # live-build's tree: chroot, package cache, ISO
DIST="kali-rolling"
DEFAULT_MIRROR="http://kali.download/kali"
PUBLIC_MIRROR="http://http.kali.org/kali"   # APT source inside the image

TOOLS="default"
DEFENSIVE=0
INSTALLER=0
SLIM=0
DEBRAND=0
ARCH=""
MIRROR=""
DRY_RUN=0
VERBOSE=0
SKIP_PREFLIGHT=0

usage() {
    cat <<'EOF'
Usage: ./build.sh [options]

Tools
  --tools TIER         Kali tool set to include (default: default)
                         none        only Kali's core system
                         headless    Kali's command-line tools
                         default     Kali's standard desktop selection
                         ctf         default + Kali's forensics, reverse-engineering
                                     and crypto/stego sets, plus a few analysis
                                     tools (for CTF competitions)
                         large       Kali's large selection
                         everything  every tool Kali packages (very big)
  --with-defensive     add Kali Purple's defensive tool sets
                       (identify, protect, detect, respond, recover)

Image
  --installer          include the Debian/Kali text installer (Kali-branded, see README)
  --slim               drop translations and documentation (smaller ISO)
  --debrand-strict     delete Kali logo/theme images (do this before sharing ISOs)
  --arch ARCH          amd64 (default: this machine's), i386 or arm64

Downloads
  --mirror URL         Kali mirror to download packages from
                       (default: http://kali.download/kali)

Other
  --dry-run            prepare the configuration, but don't build
  --skip-preflight     don't check package availability first
  --verbose            show all of live-build's output (it is always in the log)
  -h, --help           this help

Environment: WORK_DIR (build tree, default .work), OUT_DIR (results,
default images), HOST_UID/HOST_GID (owner of the results).
EOF
}

log() { printf '\033[1;31m==>\033[0m \033[1m%s\033[0m\n' "$*"; }
warn() { printf 'WARNING: %s\n' "$*" >&2; }
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

need_value() { [ $# -ge 2 ] && [ -n "$2" ] || die "$1 needs a value"; }

while [ $# -gt 0 ]; do
    case "$1" in
        --tools) need_value "$@"; TOOLS="$2"; shift ;;
        --with-defensive) DEFENSIVE=1 ;;
        --installer) INSTALLER=1 ;;
        --slim) SLIM=1 ;;
        --debrand-strict) DEBRAND=1 ;;
        --arch) need_value "$@"; ARCH="$2"; shift ;;
        --mirror) need_value "$@"; MIRROR="$2"; shift ;;
        --dry-run) DRY_RUN=1 ;;
        --skip-preflight) SKIP_PREFLIGHT=1 ;;
        --verbose|-v) VERBOSE=1 ;;
        -h|--help) usage; exit 0 ;;
        *) usage >&2; die "unknown option: $1" ;;
    esac
    shift
done

# OPTIONAL_PACKAGES are left out (with a warning) if Kali doesn't have them
OPTIONAL_PACKAGES=""
case "$TOOLS" in
    none|core) TOOL_PACKAGES="" ;;
    headless|default|large|everything) TOOL_PACKAGES="kali-linux-$TOOLS" ;;
    ctf)
        TOOL_PACKAGES="kali-linux-default kali-tools-forensics kali-tools-reverse-engineering kali-tools-crypto-stego"
        # Decompiler, data-decoding workbench, memory forensics, maths for
        # crypto challenges, JSON on the command line
        OPTIONAL_PACKAGES="ghidra cyberchef volatility3 python3-gmpy2 python3-sympy jq" ;;
    *) die "--tools must be one of: none headless default ctf large everything" ;;
esac
if [ "$DEFENSIVE" = 1 ]; then
    TOOL_PACKAGES="$TOOL_PACKAGES kali-tools-identify kali-tools-protect kali-tools-detect kali-tools-respond kali-tools-recover"
fi
TOOL_PACKAGES="${TOOL_PACKAGES# }"
MIRROR="${MIRROR:-$DEFAULT_MIRROR}"
MIRROR="${MIRROR%/}"

# --- Branding ---------------------------------------------------------------
command -v python3 >/dev/null || die "python3 is required"
python3 "$ROOT/tools/branding.py" "$ROOT/branding.env" >/dev/null || die "fix branding.env first"
# shellcheck source=/dev/null
. "$ROOT/branding.env"
ISO_VOLUME="$(printf '%s %s' "$OS_NAME" "$OS_VERSION" | cut -c1-32)"
BOOTAPPEND="boot=live components quiet noeject zswap.enabled=0"
BOOTAPPEND_FAILSAFE="boot=live components noeject memtest noapic noapm nodma nomce nolapic nomodeset nosmp nosplash vga=normal"

# --- Host checks ----------------------------------------------------------
HOST_ARCH="$(dpkg --print-architecture 2>/dev/null || uname -m)"
ARCH="${ARCH:-$HOST_ARCH}"
case "$ARCH" in
    amd64|i386|arm64) ;;
    *) die "--arch must be amd64, i386 or arm64 (got '$ARCH')" ;;
esac
LB_VERSION="$(dpkg-query -W -f '${Version}' live-build 2>/dev/null || true)"
if [ "$DRY_RUN" = 0 ]; then
    [ "$(id -u)" -eq 0 ] || die "run as root: sudo ./build.sh $*"
    grep -qs '^ID=kali' /usr/lib/os-release /etc/os-release ||
        warn "this is not Kali Linux. The build needs Kali's live-build; ./build-in-container.sh is the easy way."
    for cmd in lb debootstrap dpkg-query apt-cache; do
        command -v "$cmd" >/dev/null || die "missing '$cmd' (apt install live-build debootstrap)"
    done
    case "$LB_VERSION" in
        *kali*) ;;
        *) warn "live-build ${LB_VERSION:-(unknown version)} is not Kali's build of it; if the build fails, use ./build-in-container.sh" ;;
    esac
    if [ "$HOST_ARCH" != "$ARCH" ]; then
        case "$HOST_ARCH/$ARCH" in
            amd64/i386|i386/amd64) ;;
            *) die "can't build an $ARCH image on this $HOST_ARCH machine" ;;
        esac
    fi
fi

# --- Configuration ------------------------------------------------------------------
log "Preparing the configuration (tools: $TOOLS${TOOL_PACKAGES:+: $TOOL_PACKAGES})"
rm -rf "$CONFIG"
mkdir -p "$CONFIG"
cp -a "$ROOT/variant/." "$CONFIG/"
if [ "$INSTALLER" = 1 ]; then
    cp -a "$ROOT/installer/." "$CONFIG/"
fi

# If the kit went through Windows (zip, web upload, Git with autocrlf), it
# may have lost Linux line endings, executable bits or the `wr` symlink.
# Repair the copy that goes into the image.
while IFS= read -r -d '' file; do
    sed -i 's/\r$//' "$file"
done < <(grep -rlIZ $'\r' "$CONFIG" || true)
while IFS= read -r -d '' file; do
    [ "$(head -c 2 "$file")" = "#!" ] && chmod 755 "$file"
done < <(find "$CONFIG" -type f -print0)
wr="$CONFIG/includes.chroot/usr/local/bin/wr"
if [ ! -L "$wr" ]; then
    rm -f "$wr"
    ln -s wraith-run "$wr"
fi

{
    echo "## Tool selection, written by build.sh from --tools / --with-defensive."
    echo "## Kali's metapackages: https://www.kali.org/tools/kali-meta/"
    for pkg in $TOOL_PACKAGES; do echo "$pkg"; done
} >"$CONFIG/package-lists/wraith-tools.list.chroot"
if [ -n "$OPTIONAL_PACKAGES" ]; then
    {
        echo "## Extra tools for --tools $TOOLS. The preflight check leaves out any"
        echo "## that Kali doesn't have (any *-optional.list.chroot works this way)."
        for pkg in $OPTIONAL_PACKAGES; do echo "$pkg"; done
    } >"$CONFIG/package-lists/wraith-tools-optional.list.chroot"
fi

OUR_COMMIT="$(git -C "$ROOT" rev-parse --short HEAD 2>/dev/null || echo unversioned)"
mkdir -p "$CONFIG/includes.chroot/etc/wraith"
cat >"$CONFIG/includes.chroot/etc/wraith/build.conf" <<EOF
BUILD_DATE="$(date -u +%Y-%m-%dT%H:%MZ)"
BUILD_COMMIT="$OUR_COMMIT"
BUILD_LIVE_BUILD="${LB_VERSION:-unknown}"
BUILD_MIRROR="$MIRROR"
BUILD_ARCH="$ARCH"
BUILD_TOOLS="$TOOLS"
BUILD_DEFENSIVE="$DEFENSIVE"
BUILD_INSTALLER="$INSTALLER"
BUILD_SLIM="$SLIM"
DEBRAND_STRICT="$DEBRAND"
EOF

python3 "$ROOT/tools/render.py" --env "$ROOT/branding.env" "$CONFIG"
python3 "$ROOT/tools/make-art.py" --env "$ROOT/branding.env" --out "$CONFIG" >/dev/null

# live-build settings: the same as Kali's official live images, with our
# name, boot options and installer choice.
lb_config=(
    noauto
    -a "$ARCH"
    --distribution "$DIST"
    --debian-installer-distribution "$DIST"
    --archive-areas "main contrib non-free non-free-firmware"
    --debootstrap-options "--keyring=/usr/share/keyrings/kali-archive-keyring.gpg"
    --keyring-packages kali-archive-keyring
    --mirror-bootstrap "$MIRROR"
    --mirror-debian-installer "$MIRROR"
    --mirror-binary "$PUBLIC_MIRROR"
    --apt-indices false
    --updates false
    --backports false
    --security false
    --source false
    --firmware-chroot true
    --linux-packages linux-image
    --memtest memtest86+
    --win32-loader false
    --iso-application "$OS_NAME"
    --iso-publisher "$OS_NAME"
    --iso-volume "$ISO_VOLUME"
    --bootappend-live "$BOOTAPPEND"
    --bootappend-live-failsafe "$BOOTAPPEND_FAILSAFE"
)
case "$ARCH" in
    i386) lb_config+=(--linux-flavours 686-pae) ;;
    arm64) lb_config+=(--bootloaders grub-efi --uefi-secure-boot disable) ;;
esac
if [ "$INSTALLER" = 1 ]; then
    lb_config+=(--debian-installer live --debian-installer-gui false
                --firmware-binary true --bootappend-install "net.ifnames=0")
else
    lb_config+=(--debian-installer none --firmware-binary false)
fi

if [ "$DRY_RUN" = 1 ]; then
    log "Dry run: the configuration is ready in $CONFIG"
    echo "To build it by hand (as root):"
    printf '  mkdir -p %q && cd %q && rm -rf config && cp -a %q config\n' "$LIVE" "$LIVE" "$CONFIG"
    printf '  lb config'
    printf ' %q' "${lb_config[@]}"
    printf '\n  lb build\n'
    exit 0
fi

if [ "$SKIP_PREFLIGHT" = 0 ]; then
    log "Checking that all packages exist"
    "$ROOT/tools/preflight.sh" --arch "$ARCH" "$CONFIG/package-lists"
fi

# Stop early if the mirror doesn't answer
fetch() {
    if command -v curl >/dev/null 2>&1; then
        curl -fsSL --retry 3 "$1"
    elif command -v wget >/dev/null 2>&1; then
        wget -q -O- "$1"
    else
        return 2
    fi
}
release="$(fetch "$MIRROR/dists/$DIST/Release" | awk '/^Codename:/ { print $2; exit }')" || true
[ -n "$release" ] || die "can't read $MIRROR/dists/$DIST/Release. Check the internet connection, or pick another mirror with --mirror URL."
[ "$release" = "$DIST" ] || warn "$MIRROR calls $DIST '$release'"

# live-build looks up installer details by release name in debian-cd's
# data, which doesn't know Kali's: treat it like Debian unstable (as
# Kali's own build scripts do).
lb_data="${LIVE_BUILD:-/usr/share/live/build}/data/debian-cd"
if [ -d "$lb_data" ] && [ ! -e "$lb_data/$DIST" ]; then
    ln -sf sid "$lb_data/$DIST"
fi

# --- Build ------------------------------------------------------------------------
NAME="$OS_ID-$OS_VERSION-live-$ARCH"
ISO_NAME="live-image-$ARCH.hybrid.iso"
mkdir -p "$LIVE" "$OUT"
LOG="$OUT/$NAME.log"
: >"$LOG"
give_back() {
    # Hand the results back to the user who started a container build
    if [ -n "${HOST_UID:-}" ] && [ "$HOST_UID" != 0 ]; then
        chown -R "$HOST_UID:${HOST_GID:-$HOST_UID}" "$OUT" 2>/dev/null || true
    fi
}

# Run a live-build command with its output in the log. Without --verbose,
# only live-build's progress and error lines are shown.
run_lb() {
    local status
    if [ "$VERBOSE" = 1 ]; then
        "$@" 2>&1 | tee -a "$LOG"
        status=${PIPESTATUS[0]}
    else
        "$@" 2>&1 | tee -a "$LOG" | { grep --line-buffered -E '^(P|E): ' || true; }
        status=${PIPESTATUS[0]}
    fi
    return "$status"
}
failed() {
    if [ "$VERBOSE" = 0 ]; then
        echo "--- last lines of $LOG ---" >&2
        tail -n 60 "$LOG" >&2
    fi
    give_back
    die "$1 Full log: $LOG"
}

cd "$LIVE"
if [ -e .build ] || [ -d chroot ]; then
    # Like "lb clean --purge" without throwing away the downloaded
    # packages, so rebuilds only download what changed. The base system
    # (cache/bootstrap) and the configuration are always made fresh.
    log "Cleaning the previous build (keeping downloaded packages)"
    run_lb lb clean || failed "cleaning the previous build failed."
fi
rm -rf config cache/bootstrap
cp -a "$CONFIG" config
log "Configuring live-build $LB_VERSION ($DIST, $ARCH, mirror $MIRROR)"
run_lb lb config "${lb_config[@]}" || failed "lb config failed."

log "Building (this takes a while: 30-90 minutes, 15-60 GB of disk, depending on --tools)"
run_lb lb build || failed "the build failed."
[ -e "$ISO_NAME" ] || failed "live-build finished without making $ISO_NAME."

# --- Collect results -----------------------------------------------------------------
mv -f "$ISO_NAME" "$OUT/$NAME.iso"
[ -e "live-image-$ARCH.packages" ] && cp "live-image-$ARCH.packages" "$OUT/$NAME.packages.txt"
for report in build-report.txt branding-audit.txt; do
    if [ -e "chroot/usr/local/share/wraith/$report" ]; then
        cp "chroot/usr/local/share/wraith/$report" "$OUT/$NAME.$report"
    fi
done
(cd "$OUT" && sha256sum "$NAME.iso" >"$NAME.iso.sha256")

# The chroot and binary trees take many GB; the package cache stays
log "Freeing disk space (keeping downloaded packages)"
run_lb lb clean || warn "lb clean failed; the build tree is still in $LIVE"
give_back

log "Done: $OUT/$NAME.iso ($(du -h "$OUT/$NAME.iso" | cut -f1))"
[ -e "$OUT/$NAME.build-report.txt" ] && echo "Build report: $OUT/$NAME.build-report.txt"
if [ -e "$OUT/$NAME.branding-audit.txt" ]; then
    left=$(grep -c '^brand ' "$OUT/$NAME.branding-audit.txt" || true)
    [ "${left:-0}" -gt 0 ] && echo "Branding: $left Kali brand image(s) left (fine for personal use; see README before sharing)."
fi
exit 0
