#!/usr/bin/env bash
# Build the live ISO on top of Kali's official live-build scripts (kali-live).
#
# Run this on Kali Linux as root, or use ./build-in-container.sh on any
# other Linux system (including WSL2). See README.md for the details.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${WORK_DIR:-$ROOT/.work}"
OUT="${OUT_DIR:-$ROOT/images}"
KALI_LIVE_URL="${KALI_LIVE_URL:-https://gitlab.com/kalilinux/build-scripts/kali-live.git}"

KALI_LIVE=""
KALI_LIVE_REF=""
UPDATE=0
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
                         large       Kali's large selection
                         everything  every tool Kali packages (very big)
  --with-defensive     add Kali Purple's defensive tool sets
                       (identify, protect, detect, respond, recover)

Image
  --installer          include Kali's text installer (Kali-branded, see README)
  --slim               drop translations and documentation (smaller ISO)
  --debrand-strict     delete Kali logo/theme images (do this before sharing ISOs)
  --arch ARCH          amd64 (default: this machine's), i386 or arm64

Kali build scripts
  --kali-live DIR      use an existing kali-live checkout
  --kali-live-ref REF  check out this branch/tag/commit of kali-live
  --update             pull the latest kali-live before building
  --mirror URL         Kali mirror to download packages from

Other
  --dry-run            prepare everything, but don't run the build
  --skip-preflight     don't check package availability first
  --verbose            show live-build's output
  -h, --help           this help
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
        --kali-live) need_value "$@"; KALI_LIVE="$2"; shift ;;
        --kali-live-ref) need_value "$@"; KALI_LIVE_REF="$2"; shift ;;
        --update) UPDATE=1 ;;
        --mirror) need_value "$@"; MIRROR="$2"; shift ;;
        --dry-run) DRY_RUN=1 ;;
        --skip-preflight) SKIP_PREFLIGHT=1 ;;
        --verbose|-v) VERBOSE=1 ;;
        -h|--help) usage; exit 0 ;;
        *) usage >&2; die "unknown option: $1" ;;
    esac
    shift
done

case "$TOOLS" in
    none|core) TOOL_PACKAGES="" ;;
    headless|default|large|everything) TOOL_PACKAGES="kali-linux-$TOOLS" ;;
    *) die "--tools must be one of: none headless default large everything" ;;
esac
if [ "$DEFENSIVE" = 1 ]; then
    TOOL_PACKAGES="$TOOL_PACKAGES kali-tools-identify kali-tools-protect kali-tools-detect kali-tools-respond kali-tools-recover"
fi

# --- Branding ---------------------------------------------------------------
command -v python3 >/dev/null || die "python3 is required"
python3 "$ROOT/tools/branding.py" "$ROOT/branding.env" >/dev/null || die "fix branding.env first"
# shellcheck source=/dev/null
. "$ROOT/branding.env"
ISO_VOLUME="$(printf '%s %s' "$OS_NAME" "$OS_VERSION" | cut -c1-32)"
BOOTAPPEND="boot=live components quiet noeject zswap.enabled=0"

# --- Host checks ----------------------------------------------------------
HOST_ARCH="$(dpkg --print-architecture 2>/dev/null || uname -m)"
ARCH="${ARCH:-$HOST_ARCH}"
if [ "$DRY_RUN" = 0 ]; then
    [ "$(id -u)" -eq 0 ] || die "run as root: sudo ./build.sh $*"
    grep -qs '^ID=kali' /usr/lib/os-release /etc/os-release ||
        warn "this is not Kali Linux. Kali's scripts need Kali's live-build; ./build-in-container.sh is the easy way."
    for cmd in git lb dpkg-query apt-cache; do
        command -v "$cmd" >/dev/null || die "missing '$cmd' (apt install git live-build cdebootstrap)"
    done
fi
command -v git >/dev/null || die "git is required"

# --- Kali's build scripts -----------------------------------------------------
if [ -z "$KALI_LIVE" ]; then
    KALI_LIVE="$WORK/kali-live"
    if [ ! -d "$KALI_LIVE/.git" ]; then
        log "Downloading Kali's build scripts (kali-live)"
        mkdir -p "$WORK"
        git clone --depth 1 "$KALI_LIVE_URL" "$KALI_LIVE"
    elif [ "$UPDATE" = 1 ]; then
        log "Updating kali-live"
        git -C "$KALI_LIVE" fetch --depth 1 origin
        git -C "$KALI_LIVE" reset --hard FETCH_HEAD
    fi
fi
if [ -n "$KALI_LIVE_REF" ]; then
    log "Checking out kali-live $KALI_LIVE_REF"
    git -C "$KALI_LIVE" fetch --depth 1 origin "$KALI_LIVE_REF"
    git -C "$KALI_LIVE" checkout --detach FETCH_HEAD
fi
[ -x "$KALI_LIVE/build.sh" ] && [ -f "$KALI_LIVE/auto/config" ] && [ -d "$KALI_LIVE/kali-config/common" ] ||
    die "$KALI_LIVE does not look like a kali-live checkout"
# Our variant relies on auto/config copying kali-config/variant-<name>
# over kali-config/common. Stop early if Kali ever changes that.
# shellcheck disable=SC2016  # the $ is literal: we look for the text "$variant"
grep -q 'kali-config/variant-\$variant' "$KALI_LIVE/auto/config" ||
    die "kali-live's layout changed (auto/config no longer copies kali-config/variant-<name>). Use --kali-live-ref to pin an older commit."
KALI_COMMIT="$(git -C "$KALI_LIVE" rev-parse --short HEAD 2>/dev/null || echo unknown)"

# --- Our variant ---------------------------------------------------------------
VARIANT_DIR="$KALI_LIVE/kali-config/variant-$OS_ID"
log "Preparing variant '$OS_ID' (tools: $TOOLS${TOOL_PACKAGES:+, $TOOL_PACKAGES})"
rm -rf "$VARIANT_DIR"
mkdir -p "$VARIANT_DIR"
cp -a "$ROOT/variant/." "$VARIANT_DIR/"

# If the kit went through Windows (zip, web upload, Git with autocrlf), it
# may have lost Linux line endings, executable bits or the `wr` symlink.
# Repair the copy that goes into the image.
while IFS= read -r -d '' file; do
    sed -i 's/\r$//' "$file"
done < <(grep -rlIZ $'\r' "$VARIANT_DIR" || true)
while IFS= read -r -d '' file; do
    [ "$(head -c 2 "$file")" = "#!" ] && chmod 755 "$file"
done < <(find "$VARIANT_DIR" -type f -print0)
wr="$VARIANT_DIR/includes.chroot/usr/local/bin/wr"
if [ ! -L "$wr" ]; then
    rm -f "$wr"
    ln -s wraith-run "$wr"
fi

{
    echo "## Tool selection, written by build.sh from --tools / --with-defensive."
    echo "## Kali's metapackages: https://www.kali.org/tools/kali-meta/"
    for pkg in $TOOL_PACKAGES; do echo "$pkg"; done
} >"$VARIANT_DIR/package-lists/wraith-tools.list.chroot"

OUR_COMMIT="$(git -C "$ROOT" rev-parse --short HEAD 2>/dev/null || echo unversioned)"
mkdir -p "$VARIANT_DIR/includes.chroot/etc/wraith"
cat >"$VARIANT_DIR/includes.chroot/etc/wraith/build.conf" <<EOF
BUILD_DATE="$(date -u +%Y-%m-%dT%H:%MZ)"
BUILD_COMMIT="$OUR_COMMIT"
BUILD_KALI_LIVE_COMMIT="$KALI_COMMIT"
BUILD_ARCH="$ARCH"
BUILD_TOOLS="$TOOLS"
BUILD_DEFENSIVE="$DEFENSIVE"
BUILD_INSTALLER="$INSTALLER"
BUILD_SLIM="$SLIM"
DEBRAND_STRICT="$DEBRAND"
EOF

python3 "$ROOT/tools/render.py" --env "$ROOT/branding.env" "$VARIANT_DIR"
python3 "$ROOT/tools/make-art.py" --env "$ROOT/branding.env" --out "$VARIANT_DIR" >/dev/null

if [ "$DRY_RUN" = 1 ]; then
    log "Dry run: the variant is ready in $VARIANT_DIR"
    echo "To build: cd $KALI_LIVE && sudo ./build.sh --variant $OS_ID --verbose -- \\"
    echo "    --iso-application '$OS_NAME' --iso-publisher '$OS_NAME' --iso-volume '$ISO_VOLUME' \\"
    echo "    --bootappend-live '$BOOTAPPEND'$([ "$INSTALLER" = 1 ] || echo " --debian-installer none")"
    exit 0
fi

if [ "$SKIP_PREFLIGHT" = 0 ]; then
    log "Checking that all packages exist"
    "$ROOT/tools/preflight.sh" --arch "$ARCH" "$VARIANT_DIR/package-lists"
fi

# --- Build ------------------------------------------------------------------------
cd "$KALI_LIVE"
if [ -n "$MIRROR" ]; then
    echo "$MIRROR" >.mirror
fi
kali_args=(--variant "$OS_ID" --arch "$ARCH")
[ "$VERBOSE" = 1 ] && kali_args+=(--verbose)
lb_args=(
    --iso-application "$OS_NAME"
    --iso-publisher "$OS_NAME"
    --iso-volume "$ISO_VOLUME"
    --bootappend-live "$BOOTAPPEND"
)
[ "$INSTALLER" = 1 ] || lb_args+=(--debian-installer none)

IMAGE="$(./build.sh "${kali_args[@]}" --get-image-path)"

# Kali's build.sh normally runs "lb clean --purge", which also throws away
# every downloaded package. Clean the build tree ourselves instead and keep
# the package cache, so rebuilds download only what changed. The base
# system (cache/bootstrap) and the generated config/ are always rebuilt.
log "Cleaning the previous build (keeping downloaded packages)"
lb clean >/dev/null 2>&1 || true
rm -rf config cache/bootstrap
kali_args+=(--no-clean)

log "Building (this takes a while: 30-90 minutes, 20-60 GB of disk, depending on --tools)"
if ! ./build.sh "${kali_args[@]}" -- "${lb_args[@]}"; then
    die "the build failed. Log: $KALI_LIVE/build.log (or images/*.log)"
fi

# --- Collect results -----------------------------------------------------------------
mkdir -p "$OUT"
NAME="$OS_ID-$OS_VERSION-live-$ARCH"
mv -f "images/$IMAGE" "$OUT/$NAME.iso"
[ -e "images/${IMAGE%.*}.log" ] && mv -f "images/${IMAGE%.*}.log" "$OUT/$NAME.log"
for report in build-report.txt branding-audit.txt; do
    if [ -e "chroot/usr/local/share/wraith/$report" ]; then
        cp "chroot/usr/local/share/wraith/$report" "$OUT/$NAME.$report"
    fi
done
(cd "$OUT" && sha256sum "$NAME.iso" >"$NAME.iso.sha256")
# Hand the results back to the user who started a container build
if [ -n "${HOST_UID:-}" ] && [ "$HOST_UID" != 0 ]; then
    chown -R "$HOST_UID:${HOST_GID:-$HOST_UID}" "$OUT"
fi

log "Done: $OUT/$NAME.iso ($(du -h "$OUT/$NAME.iso" | cut -f1))"
[ -e "$OUT/$NAME.build-report.txt" ] && echo "Build report: $OUT/$NAME.build-report.txt"
if [ -e "$OUT/$NAME.branding-audit.txt" ]; then
    left=$(grep -c '^brand ' "$OUT/$NAME.branding-audit.txt" || true)
    [ "${left:-0}" -gt 0 ] && echo "Branding: $left Kali brand image(s) left (fine for personal use; see README before sharing)."
fi
exit 0
