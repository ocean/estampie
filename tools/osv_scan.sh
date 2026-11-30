#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-only
# ESTAMPIE: check everything the build runs against the OSV vulnerability database (osv.dev), with osv-scanner.
#   python       uv.lock (the generators, the installer tools)
#   node         whether a newer release of the pinned Node line is a security release (OSV doesn't cover Node)
#   hw-emu       the Rust hardware emulator's Cargo.lock (when tools/setup_toolchain.sh --hw fetched it)
#   build-image  the pinned container the JieLi tools run in (needs Docker and apko); accepted findings, each with a
#                reason and an expiry, are in tools/osv-build-image.toml. The image Wolfi's newest packages would make
#                is built and scanned too: once it fixes an accepted finding and is six days old, the scan fails, so
#                the pin moves before the expiry
#   espeak       the screen reader's voice (fm1-reader's web/espeak/, in the emulator page): eSpeak NG at the commit it
#                was built from, asked of osv.dev by commit (osv-scanner scans no prebuilt WebAssembly); accepted findings,
#                one a line with an expiry and a reason, in tools/osv-espeak-accepted.txt
# Zig has no package dependencies to scan (its wasi-libc is built from the source it ships); its pin is a signed
# release. Parts whose tools aren't fetched are skipped (CI has only uv.lock). Reports (JSON) in build/osv/. Exits 1 on any finding.
#   tools/osv_scan.sh [part ...]       (default: every part)
set -u
cd "$(dirname "$0")/.."
OSV=.toolchain/bin/osv-scanner
[ -x "$OSV" ] || OSV=$(command -v osv-scanner) || { echo "osv_scan: no osv-scanner (tools/setup_toolchain.sh)"; exit 1; }
mkdir -p build/osv
PARTS=${*:-python node hw-emu build-image espeak}
fail=0

# Scan with the given arguments; the report goes to build/osv/NAME.json, a summary to the terminal. A scan that sees
# no packages at all fails too: it would otherwise pass without checking anything.
scan() {
    name=$1; shift
    "$OSV" scan "$@" --format json --all-packages > "build/osv/$name.json" 2> "build/osv/$name.log"
    python3 -I - "build/osv/$name.json" "$name" <<'PY' || fail=1
import json, sys
path, name = sys.argv[1], sys.argv[2]
try:
    results = json.load(open(path)).get("results") or []
except ValueError:
    sys.exit(f"osv_scan: {name}: no report (build/osv/{name}.log)")
packages = [p for r in results for p in r["packages"]]
found = [(v["id"], p["package"]["name"], p["package"].get("version", "?")) for p in packages for v in p.get("vulnerabilities", [])]
if not packages:
    sys.exit(f"osv_scan: {name}: FAILED, no packages seen (build/osv/{name}.log)")
if found:
    print(f"osv_scan: {name}: {len(found)} FINDINGS in {len(packages)} packages (build/osv/{name}.json):")
    for f in sorted(set(found)):
        print("    %s  %s %s" % f)
    sys.exit(1)
print(f"osv_scan: {name}: {len(packages)} packages, no known vulnerabilities")
PY
}
skip() { echo "osv_scan: $1: skipped ($2)"; }

for part in $PARTS; do
    case $part in
    python)
        scan python source --lockfile uv.lock ;;
    node)
        # The Node pinned in the lock, not whatever node is on the PATH (a CI runner's own is not ours).
        have=$(awk '$1 == "node" { print "v" $3; exit }' tools/toolchain.lock)
        if [ -n "$have" ]; then
            newer=$(curl --proto '=https' -fsSL https://nodejs.org/dist/index.json | python3 -I -c '
import json, sys
have = sys.argv[1].lstrip("v").split(".")
rel = [r for r in json.load(sys.stdin) if r["version"].lstrip("v").split(".")[0] == have[0]]
newer = [r for r in rel if [int(x) for x in r["version"].lstrip("v").split(".")] > [int(x) for x in have]]
print(" ".join(r["version"] for r in newer if r["security"]))' "$have") || newer="?"
            case $newer in
                "") echo "osv_scan: node: $have, no newer security release in its line" ;;
                "?") echo "osv_scan: node: couldn't read nodejs.org/dist/index.json"; fail=1 ;;
                *) echo "osv_scan: node: $have; security releases since: $newer (update tools/toolchain.lock)"; fail=1 ;;
            esac
        else skip node "no node in tools/toolchain.lock"; fi ;;
    hw-emu)
        EMU=.toolchain/emulators/m-wave-fm1-browser-emulator
        if [ -d $EMU ]; then
            scan hw-emu source --no-ignore --recursive $EMU
        else skip hw-emu "not fetched (tools/setup_toolchain.sh --hw)"; fi ;;
    build-image)
        if command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then
            IMG=$(awk '$1 == "build-image" { print $5 "@sha256:" $4 }' tools/toolchain.lock)
            docker pull -q --platform linux/amd64 "$IMG" >/dev/null &&
                docker save --platform linux/amd64 -o build/osv/build-image.tar "$IMG" &&
                scan build-image image --config tools/osv-build-image.toml --archive build/osv/build-image.tar &&
                "$OSV" scan image --archive build/osv/build-image.tar --format json --all-packages \
                    > build/osv/build-image-all.json 2> /dev/null
            rm -f build/osv/build-image.tar
            # The newer image: ours is built by apko from Wolfi's packages (tools/build_image.sh), so a newer one is
            # what Wolfi's newest packages make. Build it from a lock re-resolved here (the repository's is left
            # alone), scan it without the accepted list, and fail once it fixes an accepted finding and is six days
            # old (apko dates an image by its newest package): .github/workflows/build-image.yml rebuilds every five
            # days, so this fails only when that has stopped. One that fixes none is only reported.
            APKO=.toolchain/bin/apko
            if [ ! -x $APKO ]; then
                echo "osv_scan: build-image: FAILED, no apko to check for newer packages (tools/setup_toolchain.sh --only apko)"
                fail=1
            elif ! env -u SOURCE_DATE_EPOCH $APKO lock tools/build-image/apko.yaml \
                    --output build/osv/apko.lock.newer.json >/dev/null 2>&1; then
                echo "osv_scan: build-image: FAILED, couldn't re-resolve Wolfi's packages (apko lock)"; fail=1
            elif ! cmp -s build/osv/apko.lock.newer.json tools/build-image/apko.lock.json; then
                env -u SOURCE_DATE_EPOCH $APKO build --lockfile build/osv/apko.lock.newer.json --sbom=false \
                    tools/build-image/apko.yaml fm-1-firmware-build-image:newer build/osv/build-image-newer.tar \
                    >/dev/null 2>&1 &&
                    "$OSV" scan image --archive build/osv/build-image-newer.tar --format json --all-packages \
                        > build/osv/build-image-newer.json 2> /dev/null
                created=$(tar -xOf build/osv/build-image-newer.tar index.json 2>/dev/null | python3 -I -c 'import json, sys
print(json.load(sys.stdin)["annotations"]["org.opencontainers.image.created"])' 2>/dev/null)
                rm -f build/osv/build-image-newer.tar
                python3 -I - "$created" tools/osv-build-image.toml build/osv/build-image-all.json \
                    build/osv/build-image-newer.json <<'PY' || fail=1
import json, re, sys
from datetime import datetime, timezone
created, accepted_file, cur_file, newer_file = sys.argv[1:]
def ids(path):
    try:
        results = json.load(open(path)).get("results") or []
    except (OSError, ValueError):
        return None
    return {v["id"] for r in results for p in r["packages"] for v in p.get("vulnerabilities", [])}
accepted = set(re.findall(r'^id = "([^"]+)"', open(accepted_file).read(), re.M))
cur, newer = ids(cur_file), ids(newer_file)
print("osv_scan: build-image: Wolfi has newer packages (tools/build_image.sh --update --publish takes them)")
if cur is None or newer is None or not created:
    sys.exit("osv_scan: build-image: FAILED, the newer image could not be built or scanned (build/osv/build-image-newer.json)")
fixed = sorted(accepted & cur - newer)
if not fixed:
    print("osv_scan: build-image: the newer packages fix none of the accepted findings")
    sys.exit(0)
age = (datetime.now(timezone.utc) - datetime.fromisoformat(created.replace("Z", "+00:00"))).total_seconds() / 86400
print(f"osv_scan: build-image: the newer packages fix {len(fixed)} accepted: {' '.join(fixed)}")
if age < 6:
    print(f"osv_scan: build-image: the newest is {age:.1f} days old; it fails this scan from 6 days")
    sys.exit(0)
sys.exit(f"osv_scan: build-image: FAILED, the fixes are {age:.0f} days old and the scheduled rebuild hasn't taken them: "
         f"run tools/build_image.sh --update --publish, check the build is byte-identical, and remove the fixed ids "
         f"from {accepted_file}")
PY
            fi
            # Accepted ids the pinned image no longer has: reported, and with OSV_PRUNE_ACCEPTED=1 (the build image
            # job) removed from the list.
            python3 -I - tools/osv-build-image.toml build/osv/build-image-all.json "${OSV_PRUNE_ACCEPTED:-0}" <<'PY' || fail=1
import json, re, sys
path, report, prune = sys.argv[1], sys.argv[2], sys.argv[3] == "1"
text = open(path).read()
accepted = re.findall(r'^id = "([^"]+)"', text, re.M)
try:
    results = json.load(open(report)).get("results") or []
except (OSError, ValueError):
    sys.exit(0)                                       # (no report: the scan above has already failed)
if not any(r["packages"] for r in results):
    sys.exit(0)                                       # (nothing scanned: nothing can be called fixed)
have = {v["id"] for r in results for p in r["packages"] for v in p.get("vulnerabilities", [])}
gone = [i for i in accepted if i not in have]
if not gone:
    sys.exit(0)
if not prune:
    print(f"osv_scan: build-image: {len(gone)} accepted ids no longer found, can go from {path}: {' '.join(gone)}")
    sys.exit(0)
for i in gone:
    text, n = re.subn(r'\[\[IgnoredVulns\]\]\nid = "' + re.escape(i) + r'"\n(?:[a-zA-Z]+ = .*\n)*\n?', "", text)
    if n != 1:
        sys.exit(f"osv_scan: build-image: FAILED, couldn't remove {i} from {path}")
open(path, "w").write(text.rstrip("\n") + "\n")
print(f"osv_scan: build-image: {len(gone)} accepted ids no longer found, removed from {path}: {' '.join(gone)}")
PY
        else skip build-image "no Docker"; fi ;;
    espeak)
        R="${FM1_READER:-../fm1-reader}"               # (no checkout next to it: the pinned one, setup_toolchain.sh)
        [ -n "${FM1_READER:-}" ] || [ -f "$R/web/words.js" ] || R=.toolchain/fm1-reader
        C=$(sed -n 's/.*espeak-ng commit `\([0-9a-f]\{40\}\)`.*/\1/p' "$R/web/espeak/README.md" 2>/dev/null)
        if [ -n "$C" ]; then
            curl --proto '=https' -fsS -X POST https://api.osv.dev/v1/query -d "{\"commit\":\"$C\"}" > build/osv/espeak.json &&
            python3 -I - build/osv/espeak.json tools/osv-espeak-accepted.txt "$C" <<'PY' || fail=1
import json, sys
import datetime
found = [v["id"] for v in json.load(open(sys.argv[1])).get("vulns", [])]
try:                                                  # id, expiry (YYYY-MM-DD), reason: an expired one counts again
    rows = [l.split(None, 2) for l in open(sys.argv[2]) if l.strip() and not l.startswith("#")]
except OSError:
    rows = []
today = datetime.date.today().isoformat()
ok = {r[0] for r in rows if len(r) == 3 and r[1] >= today}
expired = sorted(r[0] for r in rows if len(r) == 3 and r[1] < today and r[0] in found)
if expired:
    print(f"osv_scan: espeak: accepted until a date now past: {' '.join(expired)} (re-check them in {sys.argv[2]})")
new = sorted(set(found) - ok)
if new:
    print(f"osv_scan: espeak: espeak-ng {sys.argv[3][:12]}: {len(new)} FINDINGS not accepted (build/osv/espeak.json): {' '.join(new)}")
    sys.exit(1)
print(f"osv_scan: espeak: espeak-ng {sys.argv[3][:12]}: {len(found)} known, all accepted in {sys.argv[2]}")
PY
        else skip espeak "no fm1-reader (FM1_READER)"; fi ;;
    *) echo "osv_scan: no part $part"; exit 2 ;;
    esac
done
[ $fail = 0 ] && echo "osv_scan: clean" || echo "osv_scan: FAILED"
exit $fail
