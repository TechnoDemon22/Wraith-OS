#!/usr/bin/env bash
# Check that every package named in our package lists exists in the build
# host's APT sources (the host must be Kali rolling, e.g. the build
# container). Catches typos and renamed packages in seconds instead of
# failing half an hour into a build.
#
# Lists named *-optional.list.chroot hold nice-to-have packages: missing
# ones are removed from the list with a warning instead of failing.
#
# usage: preflight.sh [--arch ARCH] PACKAGE_LIST_DIR
set -euo pipefail

arch=$(dpkg --print-architecture 2>/dev/null || echo amd64)
if [ "${1:-}" = "--arch" ]; then
    arch=$2
    shift 2
fi
dir=${1:?usage: preflight.sh [--arch ARCH] PACKAGE_LIST_DIR}

if [ "$(id -u)" -eq 0 ]; then
    # Kali Rolling changes daily: check against today's package lists
    apt-get update -qq || echo "preflight: apt-get update failed, using cached lists" >&2
fi
if ! compgen -G "${APT_LISTS:-/var/lib/apt/lists}/*_Packages*" >/dev/null; then
    echo "preflight: no APT package lists (run apt-get update); skipping the check" >&2
    exit 0
fi

# Can APT install PKG? It needs a package record of its own, or (for a
# virtual package) exactly one real package that provides it. A name
# other packages merely refer to passes "apt-cache show" without output.
# (Output is captured, not piped into grep -q: with pipefail, grep
# quitting early can kill apt-cache with SIGPIPE and fail the check.)
installable() {
    local record providers
    record=$(apt-cache show --no-all-versions "$1" 2>/dev/null || true)
    case "$record" in
        "Package: "*|*$'\n'"Package: "*) return 0 ;;
    esac
    providers=$(apt-cache showpkg "$1" 2>/dev/null |
        awk '/^Reverse Provides:/ { list = 1; next } list && NF { print $1 }' | sort -u | wc -l)
    [ "$providers" -eq 1 ]
}

missing=()
dropped=()
checked=0
for list in "$dir"/*.list.chroot "$dir"/*.list.binary; do
    [ -e "$list" ] || continue
    list_name=$(basename "$list")
    optional=0
    case "$list_name" in *-optional.list.*) optional=1 ;; esac
    unavailable=()
    active=1
    while IFS= read -r line || [ -n "$line" ]; do
        line="${line%%[[:space:]]#*}"
        line="${line#"${line%%[![:space:]]*}"}"
        line="${line%"${line##*[![:space:]]}"}"
        case "$line" in
            '#if ARCHITECTURES '*)
                active=0
                for a in ${line#'#if ARCHITECTURES '}; do
                    [ "$a" = "$arch" ] && active=1
                done
                continue ;;
            '#endif'*) active=1; continue ;;
            ''|'#'*|'!'*) continue ;;
        esac
        [ "$active" = 1 ] || continue
        for pkg in $line; do
            checked=$((checked + 1))
            if ! installable "$pkg"; then
                if [ "$optional" = 1 ]; then
                    unavailable+=("$pkg")
                else
                    missing+=("$pkg ($list_name)")
                fi
            fi
        done
    done <"$list"
    if [ "${#unavailable[@]}" -gt 0 ]; then
        # One package per line in optional lists: drop the missing ones
        kept=$(grep -vxF -f <(printf '%s\n' "${unavailable[@]}") "$list" || true)
        printf '%s\n' "$kept" >"$list"
        dropped+=("${unavailable[@]}")
    fi
done

if [ "${#dropped[@]}" -gt 0 ]; then
    echo "preflight: WARNING: left out optional packages Kali doesn't have for $arch: ${dropped[*]}" >&2
fi

if [ "${#missing[@]}" -gt 0 ]; then
    echo "preflight: these packages are not available for $arch:" >&2
    printf '  %s\n' "${missing[@]}" >&2
    echo "Remove or rename them in variant/package-lists/ (or installer/package-lists/), then build again." >&2
    exit 1
fi
echo "preflight: all $((checked - ${#dropped[@]})) packages are available for $arch"
