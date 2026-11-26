#!/usr/bin/env bash
# Publish a built ISO as a GitHub pre-release (used by the CI workflow).
#
# Release files don't count against the small Actions storage quota of
# private repositories, and anyone with access to the repo can download
# them from the Releases page. Files over GitHub's 2 GB per-file limit are
# split into parts, with instructions to join them.
#
# usage: publish-release.sh TAG [IMAGES_DIR]
# needs: gh (GitHub CLI) with GH_TOKEN, GITHUB_SHA set by Actions
set -euo pipefail

tag=${1:?usage: publish-release.sh TAG [IMAGES_DIR]}
dir=${2:-images}
part_size=${PART_SIZE:-1900M}          # stays under GitHub's 2 GB per file
max_bytes=${MAX_BYTES:-2000000000}

cd "$dir"
iso=$(find . -maxdepth 1 -name '*.iso' -printf '%f\n' | sort | tail -n 1)
[ -n "$iso" ] || { echo "publish: no ISO in $dir" >&2; exit 1; }
size=$(stat -c %s "$iso")
human=$(numfmt --to=iec --suffix=B "$size" 2>/dev/null || echo "$size bytes")

files=()
join_note=""
if [ "$size" -gt "$max_bytes" ]; then
    split -b "$part_size" -d -a 2 "$iso" "$iso.part"
    mapfile -t parts < <(find . -maxdepth 1 -name "$iso.part*" -printf '%f\n' | sort)
    files+=("${parts[@]}")
    windows_join=$(printf '%s + ' "${parts[@]}")
    windows_join=${windows_join% + }
    join_note=$(cat <<EOF

**The ISO is split into ${#parts[@]} parts** (GitHub allows 2 GB per file). Download all parts into one folder, then join them:

- Windows (Command Prompt): \`copy /b ${windows_join} ${iso}\`
- Linux / macOS / WSL: \`cat ${iso}.part* > ${iso}\`
EOF
)
else
    files+=("$iso")
fi
for extra in "$iso.sha256" ./*.txt ./*.png; do
    [ -e "$extra" ] && files+=("${extra#./}")
done

tools=${TOOLS:-}
notes=$(cat <<EOF
Live ISO built by GitHub Actions from commit ${GITHUB_SHA:-unknown} (${human}).
Tool set: ${tools:-see the build report} (\`--tools\`). The screenshot shows the desktop from the automatic boot test, when it passed.
${join_note}

**Try it in VirtualBox**
1. Machine > New: name "Wraith OS", type Linux, version Debian (64-bit). Leave the ISO field empty (so VirtualBox doesn't try an unattended install), 4096 MB RAM, 2 CPUs, no virtual hard disk.
2. Settings > Display: graphics controller VMSVGA, 128 MB video memory (3D acceleration not needed).
3. Settings > Storage: click the empty optical drive and choose \`${iso}\`.
4. Start the VM and press Enter at the boot menu. The desktop logs in by itself (user \`wraith\`, password \`wraith\`).
5. Copy and paste with your computer: in the VM window, Devices > Shared Clipboard > Bidirectional (VirtualBox 7.2.10 or newer works best).

**Keep your files between boots:** shut the VM down, add a virtual hard disk (Settings > Storage > SATA > Add hard disk > Create, 30 GB, dynamically allocated), start the VM and run \`sudo wraith-persist /dev/sda\`. Then choose "Live system with persistence" in the boot menu every time.
Check the download: \`sha256sum -c ${iso}.sha256\` (Linux/WSL) or \`Get-FileHash ${iso}\` (PowerShell).
EOF
)

if gh release view "$tag" >/dev/null 2>&1; then
    gh release upload "$tag" "${files[@]}" --clobber
else
    gh release create "$tag" "${files[@]}" --prerelease \
        --target "${GITHUB_SHA:-HEAD}" --title "Live ISO ${tag}${tools:+, tools: $tools}" --notes "$notes"
fi
echo "publish: released ${files[*]} as $tag"
