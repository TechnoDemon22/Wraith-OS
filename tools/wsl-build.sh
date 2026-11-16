#!/usr/bin/env bash
# Build the ISO on Windows, inside Kali Linux on WSL2, then copy it to your
# Windows Downloads folder and create a VirtualBox VM that boots it.
#
# One-time setup, in PowerShell:
#     wsl --install -d kali-linux        (then pick a user name and password)
#
# Build, in the Kali window (the kit can stay where you unzipped it):
#     bash /mnt/c/Users/<you>/Downloads/wraith-os/tools/wsl-build.sh
#
# Options (anything else is passed on to build.sh, e.g. --tools default):
#     --no-vm            don't create or update the VirtualBox VM
#     --vm-memory MB     RAM for the VM (default 4096)
#
# The first build without tools takes about 30-60 minutes and downloads
# roughly 2 GB; --tools default downloads several GB more. Later builds
# reuse the downloaded packages.
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WORK_SRC="${WRAITH_WORK_SRC:-$HOME/wraith-os}"
MAKE_VM=1
VM_MEMORY=4096
BUILD_ARGS=()

log() { printf '\033[1;31m==>\033[0m \033[1m%s\033[0m\n' "$*"; }
warn() { printf 'WARNING: %s\n' "$*" >&2; }
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

while [ $# -gt 0 ]; do
    case "$1" in
        --no-vm) MAKE_VM=0 ;;
        --vm-memory) [ $# -ge 2 ] || die "--vm-memory needs a value"; VM_MEMORY="$2"; shift ;;
        *) BUILD_ARGS+=("$1") ;;
    esac
    shift
done
case " ${BUILD_ARGS[*]-} " in
    *" --tools "*) ;;
    *)
        echo "No --tools option given: building without the tool collection (quickest first test)."
        echo "Rebuild with --tools default for Kali's standard tools."
        BUILD_ARGS+=(--tools none) ;;
esac
[[ "$VM_MEMORY" =~ ^[0-9]+$ ]] || die "--vm-memory must be a number of MB"

# --- Where are we? -------------------------------------------------------------------
grep -qiE 'microsoft|wsl' /proc/sys/kernel/osrelease 2>/dev/null ||
    die "this script is for WSL on Windows. On Kali itself run: sudo ./build.sh"
# shellcheck source=/dev/null
. /etc/os-release
[ "${ID:-}" = kali ] ||
    die "run this inside Kali Linux on WSL (PowerShell: wsl --install -d kali-linux), not ${PRETTY_NAME:-this distribution}"

# Windows paths, through WSL's interop with Windows programs
windows_downloads() {
    local path=""
    if command -v powershell.exe >/dev/null 2>&1; then
        path=$(powershell.exe -NoProfile -NonInteractive -Command \
            "(New-Object -ComObject Shell.Application).NameSpace('shell:Downloads').Self.Path" 2>/dev/null | tr -d '\r') || true
    fi
    if [ -z "$path" ] && command -v cmd.exe >/dev/null 2>&1; then
        path="$(cmd.exe /c 'echo %USERPROFILE%' 2>/dev/null | tr -d '\r')\\Downloads"
    fi
    [ -n "$path" ] && wslpath -u "$path" 2>/dev/null
}

find_vboxmanage() {
    local dir=""
    if command -v cmd.exe >/dev/null 2>&1; then
        dir=$(cmd.exe /c 'echo %VBOX_MSI_INSTALL_PATH%' 2>/dev/null | tr -d '\r')
        [[ "$dir" == *%* ]] && dir=""
    fi
    for candidate in "${dir:+$(wslpath -u "$dir" 2>/dev/null)/VBoxManage.exe}" \
        "/mnt/c/Program Files/Oracle/VirtualBox/VBoxManage.exe"; do
        if [ -n "$candidate" ] && [ -f "$candidate" ]; then
            printf '%s\n' "$candidate"
            return 0
        fi
    done
    return 1
}

# --- Copy the kit to the Linux filesystem ------------------------------------
# Building on a Windows drive (/mnt/c) is very slow and loses Linux file
# permissions, so the build runs from your WSL home folder.
if [[ "$SRC" == /mnt/* ]]; then
    log "Copying the build kit to $WORK_SRC"
    mkdir -p "$WORK_SRC"
    # Replace the kit's files, but keep earlier downloads (.work) and results
    find "$WORK_SRC" -mindepth 1 -maxdepth 1 ! -name .work ! -name images -exec rm -rf {} +
    for entry in "$SRC"/* "$SRC"/.[!.]*; do
        [ -e "$entry" ] || continue
        case "$(basename "$entry")" in .work|images) continue ;; esac
        cp -R "$entry" "$WORK_SRC/"
    done
else
    WORK_SRC="$SRC"
fi

# Undo what unzipping on Windows does to a Linux project: CRLF line endings,
# lost executable bits, and symlinks turned into small text files.
log "Checking file formats"
while IFS= read -r -d '' file; do
    sed -i 's/\r$//' "$file"
done < <(grep -rlIZ $'\r' "$WORK_SRC" --exclude-dir=.work --exclude-dir=images --exclude-dir=.git || true)
while IFS= read -r -d '' file; do
    if [ "$(head -c 2 "$file")" = "#!" ]; then chmod 755 "$file"; else chmod 644 "$file"; fi
done < <(find "$WORK_SRC" \( -name .work -o -name images -o -name .git \) -prune -o -type f -print0)
wr="$WORK_SRC/variant/includes.chroot/usr/local/bin/wr"
if [ ! -L "$wr" ]; then
    rm -f "$wr"
    ln -s wraith-run "$wr"
fi

# --- Build tools ---------------------------------------------------------------------
log "Installing the build tools (needs your Kali password)"
sudo apt-get update
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    live-build cdebootstrap debootstrap git python3 ca-certificates curl wget \
    xorriso squashfs-tools mtools dosfstools

# --- Disk space (WSL's disk lives on drive C:) ---------------------------------------
need_gb=25
case " ${BUILD_ARGS[*]} " in
    *" --tools none "*|*" --tools core "*) need_gb=15 ;;
    *" --tools large "*|*" --tools everything "*) need_gb=80 ;;
esac
free_gb=$(df -Pk /mnt/c 2>/dev/null | awk 'NR == 2 { print int($4 / 1024 / 1024) }')
if [ -n "$free_gb" ] && [ "$free_gb" -lt "$need_gb" ]; then
    warn "drive C: has ${free_gb} GB free; this build needs about ${need_gb} GB."
    read -r -p "Continue anyway? [y/N] " answer
    [[ "$answer" =~ ^[Yy] ]] || exit 1
fi

# --- Build -------------------------------------------------------------------------------
log "Building the ISO (progress shows below; a log is kept in $WORK_SRC/wsl-build.log)"
cd "$WORK_SRC"
sudo env HOST_UID="$(id -u)" HOST_GID="$(id -g)" ./build.sh "${BUILD_ARGS[@]}" 2>&1 | tee "$WORK_SRC/wsl-build.log"
iso=$(find images -maxdepth 1 -name '*.iso' -printf '%T@ %p\n' 2>/dev/null | sort -rn | head -n 1 | cut -d' ' -f2-)
[ -n "$iso" ] || die "no ISO was produced, see $WORK_SRC/wsl-build.log"

# --- Hand it to Windows ------------------------------------------------------------
downloads=$(windows_downloads || true)
if [ -n "$downloads" ] && [ -d "$downloads" ]; then
    log "Copying the ISO to $downloads"
    cp -f "$iso" "$iso.sha256" "$downloads/"
    for report in images/*.txt; do [ -e "$report" ] && cp -f "$report" "$downloads/"; done
    iso_windows="$downloads/$(basename "$iso")"
else
    warn "couldn't find your Windows Downloads folder; the ISO stays in WSL"
    iso_windows="$WORK_SRC/$iso"
fi
iso_winpath=$(wslpath -w "$iso_windows")
echo "ISO: $iso_winpath"

# --- VirtualBox VM -----------------------------------------------------------------
if [ "$MAKE_VM" = 1 ]; then
    if vbox=$(find_vboxmanage); then
        # shellcheck source=/dev/null
        . "$WORK_SRC/branding.env"
        vm="$OS_NAME"
        if "$vbox" showvminfo "$vm" >/dev/null 2>&1; then
            log "Updating the VirtualBox VM \"$vm\" to boot the new ISO"
        else
            log "Creating the VirtualBox VM \"$vm\" (${VM_MEMORY} MB RAM, 2 CPUs)"
            "$vbox" createvm --name "$vm" --ostype Debian_64 --register >/dev/null
            "$vbox" modifyvm "$vm" --memory "$VM_MEMORY" --cpus 2 --vram 128 \
                --graphicscontroller vmsvga --nic1 nat --usbohci on --mouse usbtablet \
                --boot1 dvd --boot2 none --boot3 none --boot4 none
            "$vbox" storagectl "$vm" --name SATA --add sata --controller IntelAhci --portcount 2
        fi
        if "$vbox" storageattach "$vm" --storagectl SATA --port 0 --device 0 \
            --type dvddrive --medium "$iso_winpath"; then
            echo "Open VirtualBox and start \"$vm\". The live session logs in by itself."
        else
            warn "couldn't attach the ISO (is the VM running?). Attach it by hand: $iso_winpath"
        fi
    else
        echo "VirtualBox not found: create a VM by hand (Linux / Debian 64-bit, 4 GB RAM,"
        echo "VMSVGA graphics) and boot it from $iso_winpath"
    fi
fi
log "Done"
