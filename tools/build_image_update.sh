#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Drew Robinson
# Move tools/toolchain.lock's build image to the newest ghcr.io/ocean/fm1-firmware-build-image:llvm, if there is one,
# and check the move, for .github/workflows/build-image-update.yml (which pushes a branch and opens a pull request):
#   1. the newest image's cosign signature and SLSA provenance, from that repository's rebuild workflow on main;
#   2. its accepted findings: that repository's images/llvm/accepted.toml, as recorded with the image, becomes
#      tools/osv-build-image.toml (the image's findings are decided there, once, for every firmware);
#   3. the firmware built in the old image and in the new (BUILD, OUTPUTS below). With the same compiler (clang
#      --version: only Wolfi's base changed) the two must be the same, byte for byte. With a new compiler (a new
#      pi32v2-llvm) they will differ: the build and the host tests (TESTS) must pass, the text gives each file's size
#      before and after, and the firmware must be tried on an FM-1 before merging;
#   4. tools/osv_scan.sh on everything, the new image included.
# Writes build/build-image-update.md, the pull request's text, and exits 0 when the move passed every check; 1 when
# one failed (the text says which); 3 when the pin is already the newest image; 4 when every check passed but the
# compiler is new, so it needs a hardware test.
#   BUILD="./build.sh" OUTPUTS="build/x.fwsc build/x.bin build/loader/ota.bin" TESTS="tests/run_tests.sh" \
#       tools/build_image_update.sh
set -u
cd "$(dirname "$0")/.."
REPO=ghcr.io/ocean/fm1-firmware-build-image
SRC=ocean/fm1-firmware-build-image
WORKFLOW="https://github.com/$SRC/.github/workflows/rebuild.yml@refs/heads/main"
: "${BUILD:?BUILD: the build command}" "${OUTPUTS:?OUTPUTS: the files that must come out the same}"
: "${TESTS:?TESTS: the host tests, for a new compiler}"
mkdir -p build
MD=build/build-image-update.md
fail=0
say() { echo "$*"; echo "$*" >> "$MD"; }
: > "$MD"

old=$(awk '$1 == "build-image" { print $4 }' tools/toolchain.lock)
new=$(docker buildx imagetools inspect "$REPO:llvm" 2>/dev/null | awk '/^Digest:/ { sub("sha256:", "", $2); print $2; exit }')
[ -n "$new" ] || { echo "build_image_update: couldn't read $REPO:llvm"; exit 1; }
if [ "$new" = "$old" ]; then
    echo "build_image_update: the pin is the newest image already ($REPO@sha256:$new)"
    exit 3
fi
say "The newest \`$REPO:llvm\`, \`sha256:$new\`, in place of \`sha256:$old\`."
say ""

# 1. Signed by the image repository's rebuild workflow on main, with its provenance.
if cosign verify --certificate-identity "$WORKFLOW" --certificate-oidc-issuer https://token.actions.githubusercontent.com \
        "$REPO@sha256:$new" >/dev/null 2>&1 &&
   gh attestation verify "oci://$REPO@sha256:$new" --repo "$SRC" --signer-workflow "$SRC/.github/workflows/rebuild.yml" \
        >/dev/null 2>&1; then
    say "- **Signed:** cosign (keyless) and SLSA provenance, both from $SRC's rebuild workflow on main."
else
    say "- **FAILED: not signed** by $SRC's rebuild workflow on main (cosign verify, gh attestation verify)."
    fail=1
fi

# 2. The pin, and the image's accepted findings as recorded with it (the commit whose images.lock names it).
python3 -I - "$new" <<'PY'
import re, sys
from pathlib import Path
p = Path("tools/toolchain.lock")
s, n = re.subn(r"^(build-image +\S+ +\S+ +)[0-9a-f]{64}", lambda m: m.group(1) + sys.argv[1], p.read_text(), flags=re.M)
if n != 1:
    sys.exit("build_image_update: no build-image line in tools/toolchain.lock")
p.write_text(s)
PY
commit=$(gh api "repos/$SRC/commits?path=images.lock&per_page=20" -q '.[].sha' 2>/dev/null | while read -r c; do
    gh api "repos/$SRC/contents/images.lock?ref=$c" -q .content 2>/dev/null | base64 -d | grep -q "sha256:$new" &&
        { echo "$c"; break; }; done)
if [ -n "$commit" ] && gh api "repos/$SRC/contents/images/llvm/accepted.toml?ref=$commit" -q .content 2>/dev/null |
        base64 -d > build/accepted.upstream.toml && [ -s build/accepted.upstream.toml ]; then
    {
        sed -n '1p' tools/osv-build-image.toml
        echo "# Known vulnerabilities accepted in the build image (tools/toolchain.lock build-image), for tools/osv_scan.sh"
        echo "# --config: $SRC's images/wolfi/accepted.toml as recorded with this image (its commit ${commit%"${commit#????????????}"}),"
        echo "# copied by tools/build_image_update.sh, so the image's findings are decided once there, for every firmware."
        echo "# Exposure: no network, no shell, no capabilities, a read-only root; pi32v2-llvm on this repository's sources."
        grep -v '^#' build/accepted.upstream.toml
    } > tools/osv-build-image.toml
    n=$(grep -c '^id = ' tools/osv-build-image.toml)
    say "- **Accepted findings:** $n, from $SRC's [accepted list](https://github.com/$SRC/blob/$commit/images/llvm/accepted.toml) as recorded with this image."
else
    say "- **FAILED: no accepted list** found for this image in $SRC (the commit whose images.lock names it)."
    fail=1
fi

# 3. The firmware in the old image and in the new. The compiler each has: its clang --version.
cc_version() { docker run --rm --network none "$REPO@sha256:$1" /opt/pi32v2-llvm/bin/clang --version 2>/dev/null | head -1; }
old_cc=$(cc_version "$old") new_cc=$(cc_version "$new")
newcc=0
[ -n "$new_cc" ] && [ "$new_cc" = "$old_cc" ] || newcc=1
mkdir -p build/old
if ESTAMPIE_BUILD_IMAGE="$REPO@sha256:$old" sh -c "$BUILD" > build/update-old.log 2>&1; then
    for f in $OUTPUTS; do mkdir -p "build/old/$(dirname "$f")"; cp "$f" "build/old/$f"; done
    if sh -c "$BUILD" > build/update-image.log 2>&1; then
        same=1
        for f in $OUTPUTS; do
            if cmp -s "build/old/$f" "$f"; then
                echo "same: $f"
            else
                echo "different: $f, $(wc -c < "build/old/$f" | tr -d ' ') B before, $(wc -c < "$f" | tr -d ' ') B now"; same=0
            fi
        done > build/update-compare.txt
        if [ $same = 1 ]; then
            say "- **Byte for byte:** the firmware built in the old image and in the new is the same ($(echo $OUTPUTS | wc -w | tr -d ' ') files)."
            newcc=0                                 # (a new compiler that changes nothing here needs no hardware test)
        elif [ $newcc = 0 ]; then
            say "- **FAILED: different bytes** with the same compiler ($new_cc):"; sed 's/^/  - /' build/update-compare.txt >> "$MD"
            fail=1
        else
            say "- **A new compiler:** \`$new_cc\`, in place of \`$old_cc\`. The firmware differs, as it will:"
            sed 's/^/  - /' build/update-compare.txt >> "$MD"
            if sh -c "$TESTS" > build/update-tests.log 2>&1; then
                say "- **Host tests:** passed with the new firmware ($TESTS)."
            else
                say "- **FAILED: the host tests** ($TESTS, build/update-tests.log)."; fail=1
                echo "--- the end of build/update-tests.log:"; tail -25 build/update-tests.log
            fi
        fi
    else
        say "- **FAILED: the build in the new image** (build/update-image.log)."; fail=1
        echo "--- the end of build/update-image.log:"; tail -25 build/update-image.log
    fi
else
    say "- **FAILED: the build in the old image** (build/update-old.log)."; fail=1
    echo "--- the end of build/update-old.log:"; tail -25 build/update-old.log
fi

# 4. Everything scanned, the new image included.
if tools/osv_scan.sh > build/update-scan.txt 2>&1; then
    say "- **Scan:** clean (tools/osv_scan.sh, the new image included)."
else
    say "- **FAILED: the scan:**"; echo '```' >> "$MD"; grep 'osv_scan' build/update-scan.txt >> "$MD"; echo '```' >> "$MD"
    fail=1
fi
say ""
if [ $fail != 0 ]; then
    say "**A check failed:** look before merging (the run's log has the detail)."
    exit 1
fi
if [ $newcc = 1 ]; then
    say "**Every check passed, but the compiler is new:** install this branch's firmware on an FM-1 and try it before merging."
    exit 4
fi
say "Every check passed: merge when you're happy."
exit 0
