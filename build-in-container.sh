#!/usr/bin/env bash
# Build the ISO inside a Kali Rolling container, so it works on any Linux
# distribution, on WSL2 and in CI. Needs Docker or Podman.
#
# usage: ./build-in-container.sh [build.sh options...]
#   e.g. ./build-in-container.sh --tools default --verbose
#
# Environment:
#   CONTAINER=docker|podman   pick the engine (default: podman, then docker)
#   IMAGE=name                builder image tag (default: localhost/wraith-builder)
#   WORK_VOLUME=name          volume that keeps downloads between builds
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
IMAGE="${IMAGE:-localhost/wraith-builder:latest}"
WORK_VOLUME="${WORK_VOLUME:-wraith-build-work}"

die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

ENGINE="${CONTAINER:-}"
if [ -z "$ENGINE" ]; then
    if command -v podman >/dev/null 2>&1; then
        ENGINE=podman
    elif command -v docker >/dev/null 2>&1; then
        ENGINE=docker
    else
        die "install Docker or Podman first (on Windows: Docker Desktop with the WSL2 backend)"
    fi
fi
case "$ENGINE" in
    docker|podman) command -v "$ENGINE" >/dev/null 2>&1 || die "$ENGINE is not installed" ;;
    *) die "CONTAINER must be docker or podman" ;;
esac

# live-build mounts /proc, /sys and devpts inside its chroot, which does not
# work in rootless Podman: use real root for it.
if [ "$ENGINE" = podman ] && [ "$(id -u)" -ne 0 ]; then
    echo "Podman needs root for live-build; re-running with sudo"
    exec sudo --preserve-env=CONTAINER,IMAGE,WORK_VOLUME "$0" "$@"
fi

case "$ROOT" in
    /mnt/[a-z]/*)
        echo "Note: this checkout is on a Windows drive ($ROOT). That works (the" \
             "build itself runs in a container volume), but cloning the repo into" \
             "your WSL home folder is faster." ;;
esac

echo "==> Preparing the Kali build container ($ENGINE)"
"$ENGINE" build -t "$IMAGE" -f "$ROOT/tools/Containerfile" "$ROOT/tools"
"$ENGINE" volume create "$WORK_VOLUME" >/dev/null 2>&1 || true

echo "==> Building (downloads and the build tree live in the '$WORK_VOLUME' volume)"
# --privileged: live-build needs mount and chroot. The ISO lands in ./images.
tty_args=()
[ -t 0 ] && [ -t 1 ] && tty_args=(-it)
"$ENGINE" run --rm "${tty_args[@]}" --privileged \
    -v "$ROOT:/src" \
    -v "$WORK_VOLUME:/work" \
    -e WORK_DIR=/work \
    -e OUT_DIR=/src/images \
    -e HOST_UID="${SUDO_UID:-$(id -u)}" \
    -e HOST_GID="${SUDO_GID:-$(id -g)}" \
    -w /src \
    "$IMAGE" ./build.sh "$@"
