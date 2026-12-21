#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Leo Kuroshita (@kurogedelic), Hügelton Instruments
"""Build Felucca: the app, the update loader and an installable .fwsc package.

  tools/build.py [--release X.Y[-suffix]]

Outputs in build/: estampie.bin (app), loader/ota.bin (update loader),
estampie.fwsc (package). A release build (--release X.Y) writes estampie-X.Y.fwsc and a folder
release-X.Y/ with the package, the app, SHA256SUMS, the sample attribution and the licence files.
See BUILDING.md for the toolchain and the SDK.

The JieLi toolchain is Linux x86-64 only. JIELI_TOOLCHAIN points at it; on
macOS (or with JIELI_DOCKER=1) each tool runs in a linux/amd64 container.

ESTAMPIE: ESTAMPIE_TOOLCHAIN=open builds with the open toolchain instead, Julius Vitkauskas's pi32v2-llvm (clang,
ld.lld, llvm-objcopy, llvm-objdump), every tool in the :llvm build image (build-image-llvm in tools/toolchain.lock),
natively on x86-64 and arm64, with no network. The image carries the AC79 SDK's three package files too, so neither
JIELI_TOOLCHAIN nor the SDK is needed. llvm-objdump's text is rewritten as JieLi's objdump's (tools/open_dis.py,
Charles Vestal's) for the checks that read it.
"""
import argparse
import hashlib
import os
import platform
import re
import shutil
import struct
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

SRC = Path(__file__).resolve().parents[1]
FW = SRC / "firmware"
OUT = SRC / "build"
GEN = OUT / "gen"
LDR = OUT / "loader"
sys.path.insert(0, str(SRC / "tools"))
import fm1pkg_make  # noqa: E402
import lz4blk  # noqa: E402
from open_dis import open_dis  # noqa: E402

APP_XIP = 0x02000120                # app.bin offset 0 in the XIP map; the SPL jumps here
APP_SLOT = fm1pkg_make.APP_SLOT
SLOT_SPARE = int(os.environ.get("FELUCCA_SPARE_MIN", 16384))   # the least app-slot room a build may leave
LOADER_LOAD = 0x01C0A800
LOADER_NAME = b"usb_hid_ota.bin"    # the file name the SPL looks for
# ESTAMPIE: the JieLi tools need only glibc, libstdc++ and libgcc (ldd), so they run in an image of just those, from
# Wolfi (github.com/ocean/fm1-firmware-build-image): no shell, no package manager, and fixes within days
# (docs/SECURITY.md). Pinned by digest (a tag can be moved) in tools/toolchain.lock, beside every other pin;
# JIELI_DOCKER_IMAGE overrides it.
def locked_image(name="build-image"):
    for line in (SRC / "tools" / "toolchain.lock").read_text().splitlines():
        f = line.split()
        if f and f[0] == name:
            return f"{f[4]}@sha256:{f[3]}"
    raise SystemExit(f"build: no {name} in tools/toolchain.lock")


# ESTAMPIE: the open toolchain (ESTAMPIE_TOOLCHAIN=open), in the :llvm image, by its multi-architecture digest;
# ESTAMPIE_LLVM_IMAGE overrides it. JieLi's tool names -> the image's /opt/pi32v2-llvm/bin.
OPEN = os.environ.get("ESTAMPIE_TOOLCHAIN", "jieli") == "open"
OPEN_TOOLS = {"pi32v2/bin/clang": "clang", "pi32v2/bin/ld": "ld.lld", "common/bin/objcopy": "llvm-objcopy",
              "common/bin/objdump": "llvm-objdump"}
DOCKER_IMAGE = (os.environ.get("ESTAMPIE_LLVM_IMAGE") or locked_image("build-image-llvm") if OPEN else
                os.environ.get("JIELI_DOCKER_IMAGE") or locked_image())
CFLAGS = ["-Os", "-ffunction-sections", "-fno-builtin", "-Wall", "-Wno-unused-function"]
LINE = re.compile(r"^\s*([0-9a-f]+):\s+((?:[0-9a-f]{2} )+)\s*\t(.*)$")

# SDK files of AC79NN_SDK_V1.2.1_2023-12-13 (the tested version)
SDK_SHA256 = {
    "uboot.boot": "4e3b4c220dc96641cb5a723f41e68ce41d5261ae9434bb33fbd7f2c59976ded4",
    "cfg_tool.bin": "276579954f076886a6a7694f65dc71c034a63a2c204b76749065c0ac7b010d1b",
    "cfg/eq_cfg_hw.bin": "41167491bffed4651750719c973d2758adeb9021a5670d02d6a53c85ed80ea7d",
}

PRODUCT = "FM-1_378000"             # package identity: FM-1_378 ("EST" on a phone keypad) and the release's number, three
                                    # digits (M-VAVE's own pattern: Open V12 is FM-1_8000012); 000 for dev builds
# ESTAMPIE's releases and their numbers (the identity's last three digits): one each, never reused, so every release has
# its own identity (FM1Kit and FM-SWITCH see an update, not a reinstall). Every build of a version keeps its number until
# that version is released (tagged on GitHub); the next version's line comes after, with the next number. Its
# pre-releases (0.2-rc1) share it
RELEASES = {"0.1": 1, "0.2.0": 2, "0.3.0": 3, "0.3.1": 4, "0.3.2": 5, "0.3.3": 6, "0.3.4": 7, "0.3.5": 8, "0.3.6": 9, "0.3.7": 10, "0.3.8": 11, "0.4.0": 12}   # (0.1 was never published)
VERSION = None                      # ESTAMPIE_VERSION for release builds (default: firmware/src/core.h)
# FELUCCA_CPU2 (firmware/src/felucca.c), unset or 1, the default (1.6.1): the second core is built in, its entry and
# stacks (firmware/hal/fm1_cpu1.S) linked and its waiting loop (.c1_text) checked; MENU > SYSTEM > 2ND CORE starts it
# (OFF by default: one core, as 1.6). FELUCCA_CPU2=0: none of it is built (1.6's one-core code and RAM)
CPU2 = os.environ.get("FELUCCA_CPU2") != "0"


def toolchain():
    tc = os.environ.get("JIELI_TOOLCHAIN")
    if not tc or not (Path(tc) / "pi32v2" / "bin" / "clang").exists():
        raise SystemExit("JIELI_TOOLCHAIN must point at the JieLi Linux toolchain "
                         "(the directory with pi32v2/ and common/; see tools/get_toolchain.sh)")
    return Path(tc).resolve()


def use_docker():
    native = platform.system() == "Linux" and platform.machine() in ("x86_64", "AMD64")
    return os.environ.get("JIELI_DOCKER", "0" if native else "1") == "1"


def tc(tool, *args):
    """run a toolchain binary (pi32v2/bin/..., common/bin/...) with cwd SRC; paths relative to SRC"""
    rel = [str(Path(a).resolve().relative_to(SRC)) if isinstance(a, Path) else a for a in args]
    if tool == "cc":                # the toolchain's cc wrapper needs python3; call clang directly
        tool, rel = "pi32v2/bin/clang", ["-target", "pi32v2", *rel]
    if OPEN:                        # (as below, but natively: no --platform, no toolchain of JieLi's mounted)
        cmd = ["docker", "run", "--rm", "--network", "none", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
               "--pids-limit", "64", "--read-only", "--tmpfs", "/tmp", "--user", f"{os.getuid()}:{os.getgid()}",
               "-v", f"{SRC}:/work:ro", "-v", f"{OUT}:/work/build", "-w", "/work", DOCKER_IMAGE,
               f"/opt/pi32v2-llvm/bin/{OPEN_TOOLS[tool]}", *rel]
    elif use_docker():
        # ESTAMPIE: each tool as you, with no network, no capabilities, no privilege gain, a process limit and a
        # read-only root (a scratch /tmp). The sources and the toolchain are read-only; only build/ is writable.
        cmd = ["docker", "run", "--rm", "--platform", "linux/amd64", "--network", "none", "--cap-drop", "ALL",
               "--security-opt", "no-new-privileges", "--pids-limit", "64", "--read-only", "--tmpfs", "/tmp",
               "--user", f"{os.getuid()}:{os.getgid()}", "-v", f"{SRC}:/work:ro", "-v", f"{OUT}:/work/build",
               "-v", f"{toolchain()}:/opt/jieli:ro", "-w", "/work", DOCKER_IMAGE, f"/opt/jieli/{tool}", *rel]
    else:
        cmd = [str(toolchain() / tool), *rel]
    r = subprocess.run(cmd, cwd=SRC, capture_output=True, text=True)
    if r.returncode:
        sys.stderr.write(r.stdout + r.stderr)
        raise SystemExit(f"build: {tool} failed")
    if r.stderr.strip():
        sys.stderr.write(r.stderr)
    return r.stdout


def jump_tables(dis):
    """ESTAMPIE: the open compiler's jump tables (the data after "tbb [rN]" / "tbh [rN]"), which llvm-objdump reads as
    instructions, blanked as JieLi's objdump leaves its tables, so no check or cost reads a table's words as code
    (tests/target_budget.py saw backward "goto"s in them, so loops). A table runs until the nearest target its entries
    name (each entry: twice it, from the table's start): checked on 22 December 2026 against every table bounded by an
    "if (rN > K)" before it, 41 of 41. One whose end falls inside a misread instruction leaves the next few lines
    misread, as before."""
    lines = dis.splitlines()
    for i, ln in enumerate(lines):
        m = re.search(r"\ttb([bh]) \[r\d+\]$", ln)
        if not m:
            continue
        size = 1 if m[1] == "b" else 2
        head = LINE.match(ln)
        start = int(head[1], 16) + len(head[2].split())
        follow = [(j, LINE.match(lines[j])) for j in range(i + 1, min(i + 400, len(lines)))]
        follow = [(j, mm) for j, mm in follow if mm]
        raw = bytearray(int(b, 16) for _, mm in follow for b in mm[2].split())
        pos, end = start, None
        while end is None or pos < end:
            off = pos - start
            if off + size > len(raw):
                raise SystemExit(f"build: the jump table after {ln.strip()} runs past what follows it")
            target = start + 2 * (raw[off] if size == 1 else raw[off] | raw[off + 1] << 8)
            if target > pos:
                end = target if end is None else min(end, target)
            pos += size
        for j, mm in follow:
            if int(mm[1], 16) >= end:
                break
            lines[j] = ""
    return "\n".join(lines) + "\n"


def image_sdk():
    """ESTAMPIE: the SDK's three package files, copied out of the :llvm image into build/ac79-sdk (no shell to cat them)"""
    sdk = OUT / "ac79-sdk"
    shutil.rmtree(sdk, ignore_errors=True)
    OUT.mkdir(parents=True, exist_ok=True)
    name = f"estampie-sdk-{os.getpid()}"
    subprocess.run(["docker", "create", "--name", name, "--network", "none", DOCKER_IMAGE, "/opt/pi32v2-llvm/bin/clang"],
                   check=True, capture_output=True)
    try:
        subprocess.run(["docker", "cp", f"{name}:/opt/ac79-sdk", sdk], check=True, capture_output=True)
    finally:
        subprocess.run(["docker", "rm", name], check=True, capture_output=True)
    return sdk


def tc_all(*cmds):
    with ThreadPoolExecutor(len(cmds)) as ex:
        return list(ex.map(lambda c: tc(*c), cmds))


def generate():
    """generated headers (UI fonts, icons, keycaps, palettes, tables, samples)"""
    GEN.mkdir(parents=True, exist_ok=True)
    for old in ("felucca_font.h", "felucca_icons.h"):     # headers of the bitmap font and icon atlas
        (GEN / old).unlink(missing_ok=True)
    tools = SRC / "tools"
    cmds = [[tools / "gen_aa_font.py", GEN / "ui_fonts.h", "--preset", "estampie"],
            [tools / "gen_aa_icons.py", GEN / "ui_icons.h"],
            [tools / "gen_aa_keycaps.py", GEN / "ui_keycaps.h"],
            [tools / "gen_ui_palettes.py", GEN / "ui_palettes.h"],
            [tools / "gen_tables.py", GEN / "felucca_tables.h"],
            [tools / "gen_fm6_patches.py", GEN / "felucca_fm6.h"],
            [tools / "gen_samples.py", GEN / "felucca_samples.h"],
            [tools / "gen_estampie_art.py", GEN / "estampie_art.h"],
            [tools / "gen_words.py", SRC / "firmware/words.tsv", SRC / "web/words", GEN / "ann_words.h"]]   # the screen
                                                       # reader's words file (fm1-reader; ui_speak.c) and its link
    procs = [subprocess.Popen([sys.executable, *map(str, c)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True) for c in cmds]
    failed = []
    for c, p in zip(cmds, procs):
        sys.stdout.write(p.communicate()[0])
        if p.returncode:
            failed.append(c[0].name)
    if failed:
        raise SystemExit(f"build: {', '.join(failed)} failed")


# ---- update loader

def crc16(d, c=0):
    for b in d:
        c ^= b << 8
        for _ in range(8):
            c = ((c << 1) ^ 0x1021) if c & 0x8000 else c << 1
        c &= 0xFFFF
    return c


def ldr_head(dcrc, a, b, attr, name):
    body = struct.pack("<HIIBBH16s", dcrc, a, b, attr, 0, 0, name)
    return struct.pack("<H", crc16(body)) + body


def ldr_wrap(image):
    """ota.bin = outer JLFS head (32 B) + inner head (32 B, load address) +
    blocks [clen u32][dlen u32][LZ4 block], dlen 4096 except the last"""
    blocks = bytearray()
    for i in range(0, len(image), 4096):
        raw = image[i:i + 4096]
        c = lz4blk.compress(raw)
        if len(c) > 4096 or lz4blk.decompress(c) != raw:
            raise SystemExit(f"loader: block {i // 4096} does not compress below 4096 B")
        blocks += struct.pack("<II", len(c), len(raw)) + c
    inner = ldr_head(crc16(image), len(image), LOADER_LOAD, 0, LOADER_NAME)
    body = inner + bytes(blocks)
    return ldr_head(crc16(body), 0x20, len(body), 0x41, LOADER_NAME) + body


def build_loader():
    LDR.mkdir(parents=True, exist_ok=True)
    src = FW / "loader"
    flags = [*CFLAGS, "-Ifirmware/hal", "-Ifirmware/src"]
    tc_all(("cc", "-c", src / "crt0_ldr.S", "-o", LDR / "crt0_ldr.o"),
           ("cc", *flags, "-c", src / "loader.c", "-o", LDR / "loader.o"))
    elf = LDR / "loader.elf"
    tc("pi32v2/bin/ld", "--gc-sections", "-e", "_start", "-T", src / "loader.ld",
       LDR / "crt0_ldr.o", LDR / "loader.o", "-o", elf)
    _, dis, hdr, syms = tc_all(("common/bin/objcopy", "-O", "binary", "-j", ".text", elf, LDR / "loader.bin"),
                               ("common/bin/objdump", "-d", elf),
                               ("common/bin/objdump", "-h", elf),
                               ("common/bin/objdump", "-t", elf))
    if OPEN:
        dis = jump_tables(open_dis(dis, syms))
    (LDR / "loader.dis").write_text(dis)
    for ln in hdr.splitlines():     # the loader rewrites the flash: nothing may run from XIP
        p = ln.split()
        if len(p) > 4 and p[1].startswith(".") and int(p[3], 16) >= 0x02000000 and int(p[2], 16):
            raise SystemExit(f"loader: section {p[1]} at {p[3]} is outside RAM")
    image = (LDR / "loader.bin").read_bytes()
    if not image or len(image) > 0x14000:
        raise SystemExit("loader: image empty or too big")
    ota = ldr_wrap(image)
    (LDR / "ota.bin").write_bytes(ota)
    bss = [int(ln.split()[0], 16) for ln in syms.splitlines() if ln.rstrip().endswith("_bss_end")]
    print(f"loader: image {len(image)} B at {LOADER_LOAD:#x}" + (f", bss end {bss[0]:#x}" if bss else ""))
    print(f"loader: ota.bin {len(ota)} B")
    return ota


# ---- app

def ld_regions():
    """firmware/app.ld's MEMORY regions: name -> (origin, length)"""
    regs = {}
    for m in re.finditer(r"^\s*(\w+)\s*\([rwx]+\)\s*:\s*ORIGIN\s*=\s*(\w+),\s*LENGTH\s*=\s*(\w+)",
                         (FW / "app.ld").read_text(), re.M):
        n = m.group(3)
        regs[m.group(1)] = (int(m.group(2), 0), int(n[:-1], 0) * 1024 if n.endswith("K") else int(n, 0))
    return regs


def commit_date():
    """the commit's date as __DATE__ writes one ("Oct 20 2026", UTC), or "" outside a git checkout"""
    r = subprocess.run(["git", "-C", str(SRC), "log", "-1", "--format=%cd", "--date=format-local:%b %e %Y"],
                       capture_output=True, text=True, env={**os.environ, "TZ": "UTC"})
    return r.stdout.strip() if r.returncode == 0 else ""


def build_app():
    flags = [*CFLAGS, "-Ifirmware/hal", "-Ifirmware/src", "-Ibuild/gen"]
    for flag in ("FELUCCA_FLASH", "FELUCCA_OTA", "FELUCCA_OTA_DRYRUN", "FELUCCA_OTA_RAMONLY", "FELUCCA_CDC",
                 "FELUCCA_UART", "FELUCCA_UAC", "FELUCCA_UAC_TONE", "FELUCCA_UAC_48K", "FELUCCA_ICONS", "FELUCCA_SLICE", "FELUCCA_FM4",
                 "FELUCCA_CDC_DEFAULT", "FELUCCA_UAC_AS_FIRST", "FELUCCA_CPU2"):
        v = os.environ.get(flag)    # unset: the default in firmware/src/felucca.c
        if v in ("0", "1"):
            flags.append(f"-D{flag}={v}")
    v = os.environ.get("FELUCCA_USB_LAYOUT")   # firmware/src/usb.c: how the USB composite presents itself (#67), 0..3
    if v in ("0", "1", "2", "3"):
        flags.append(f"-DFELUCCA_USB_LAYOUT={v}")
    flags.append(f'-DFELUCCA_ID="{PRODUCT}"')
    date = commit_date()
    if date:                                     # ESTAMPIE: ABOUT's date, the commit's: reproducible (core.h)
        flags.append(f'-DESTAMPIE_DATE="{date}"')
    if VERSION:
        flags.append(f'-DESTAMPIE_VERSION="{VERSION}"')
    # felucca.c goes to LLVM IR without the optimizer, the main-loop functions (UI, stores, editor) are
    # marked minsize (tools/size_fns.py), then the IR is compiled at -Os. FELUCCA_SIZE=0: -Os everywhere
    size = os.environ.get("FELUCCA_SIZE") != "0"
    cmain = (("cc", *flags, "-S", "-emit-llvm", "-Xclang", "-disable-llvm-optzns", "-c",
              FW / "src" / "felucca.c", "-o", OUT / "estampie.ll") if size else
             ("cc", *flags, "-c", FW / "src" / "felucca.c", "-o", OUT / "estampie.o"))
    (OUT / "fm1_cpu1.o").unlink(missing_ok=True)
    tc_all(("cc", "-c", FW / "crt0.S", "-o", OUT / "crt0.o"),
           ("cc", "-c", FW / "hal" / "fm1_vec.S", "-o", OUT / "fm1_vec.o"),
           ("cc", "-c", FW / "hal" / "fm1_isr.S", "-o", OUT / "fm1_isr.o"),
           *([("cc", "-c", FW / "hal" / "fm1_cpu1.S", "-o", OUT / "fm1_cpu1.o")] if CPU2 else []),
           cmain)
    if size:
        subprocess.run([sys.executable, SRC / "tools" / "size_fns.py", OUT / "estampie.ll", OUT / "estampie_size.ll"],
                       check=True)
        tc("cc", *[f for f in flags if not f.startswith(("-I", "-D", "-W"))], "-c",
           OUT / "estampie_size.ll", "-o", OUT / "estampie.o")
    elf = OUT / "estampie.elf"
    # ESTAMPIE: JieLi's ld adds its runtime (__udivdi3 and the like) by itself; ld.lld, called directly, is given
    # compiler-rt's builtins, wherever the image's clang says they are.
    rtlib = [tc("cc", "-print-libgcc-file-name").strip()] if OPEN else []
    tc("pi32v2/bin/ld", "-T", FW / "app.ld", OUT / "crt0.o", OUT / "fm1_vec.o", OUT / "fm1_isr.o",
       *([OUT / "fm1_cpu1.o"] if CPU2 else []), OUT / "estampie.o", *rtlib, "-o", elf)
    for sect in ("text.bin", "data.bin", "ramtext.bin", "c1text.bin"):
        (OUT / sect).unlink(missing_ok=True)
    *_, syms, dis, rt = tc_all(("common/bin/objcopy", "-O", "binary", "-j", ".text", elf, OUT / "text.bin"),
                               ("common/bin/objcopy", "-O", "binary", "-j", ".data", elf, OUT / "data.bin"),
                               ("common/bin/objcopy", "-O", "binary", "-j", ".ram_text", elf, OUT / "ramtext.bin"),
                               *([("common/bin/objcopy", "-O", "binary", "-j", ".c1_text", elf, OUT / "c1text.bin")]
                                 if CPU2 else []),
                               ("common/bin/objdump", "-t", elf),
                               ("common/bin/objdump", "-d", elf),
                               ("common/bin/objdump", "-d", "-j", ".ram_text", *(("-j", ".c1_text") if CPU2 else ()),
                                elf))
    if OPEN:                        # (JieLi's objdump's text, for the checks)
        dis, rt = jump_tables(open_dis(dis, syms)), jump_tables(open_dis(rt, syms))
    (OUT / "estampie.dis").write_text(dis)

    def symv(name):
        return int(re.search(r"^([0-9a-f]+) .*\s" + name + r"$", syms, re.M).group(1), 16)
    img = bytearray((OUT / "text.bin").read_bytes())
    # .ram_text, .c1_text and .data follow .text at their load addresses; crt0 / main copy them by words
    for sect, lname in (("ramtext.bin", "_rt_load"), ("c1text.bin", "_c1_load"), ("data.bin", "_data_load")):
        load = symv(lname)
        if load % 4:
            raise SystemExit(f"{lname} {load:#x} is not word aligned")
        blob = (OUT / sect).read_bytes() if (OUT / sect).exists() else b""
        if blob:
            if load - APP_XIP < len(img):
                raise SystemExit(f"{lname} overlaps the image")
            img += b"\xff" * (load - APP_XIP - len(img))
            img += blob
    img += b"\xff" * (-len(img) % 4)
    build_app.id = stamp_build_id(img)
    (OUT / "estampie.bin").write_bytes(img)
    return bytes(img), syms, dis, rt


BUILD_MARK = b"ESTB"                # firmware/src/ota.c ota_build_id: the mark and 16 bytes this fills in


def stamp_build_id(img):
    """ESTAMPIE: the build's ID into the image (ota.c ota_build_id, after M-VAVE fm1_open's build hash): the first 16
    bytes of the image's SHA-256, taken with the ID zero, so web/fm1pkg.js buildIdOf finds it in the package and the
    installer can ask the device which build it runs. Returns it as hex (None: no OTA, no ID)"""
    blank = BUILD_MARK + bytes(16)
    n = img.count(blank)
    if n == 0 and os.environ.get("FELUCCA_OTA") == "0":
        return None
    if n != 1:
        raise SystemExit(f"build id: {n} copies of the blank ota_build_id in the image (need exactly one)")
    at = img.index(blank) + len(BUILD_MARK)
    bid = hashlib.sha256(img).digest()[:16]
    img[at:at + 16] = bid
    return bid.hex()


def check(img, syms, dis, rt):
    errors, notes = [], []
    m = re.search(r"^([0-9a-f]+) .*\s_start$", syms, re.M)
    if not m or int(m.group(1), 16) != APP_XIP:
        errors.append(f"_start is not at {APP_XIP:#x}")
    if img[:4] != bytes.fromhex("04818000"):
        errors.append(f"image starts with {img[:4].hex()}, not the entry stub")
    # RAM code runs with the flash off: no calls into XIP. The second core's waiting loop (.c1_text) calls only its
    # job, through the pointer core 0 handed it (a register: "call rN")
    sect, rt_calls, c1_calls, c1_insns, rt_insns = None, [], [], 0, 0
    for ln in rt.splitlines():
        mm = re.match(r"^Disassembly of section (\S+):", ln)
        if mm:
            sect = mm.group(1)
            continue
        if not LINE.match(ln):
            continue
        if sect == ".c1_text":
            c1_insns += 1
            if re.search(r"\bcall\b", ln) and not re.search(r"\bcall\s+r\d+\b", ln):
                c1_calls.append(ln.strip())
        else:
            rt_insns += 1
            if re.search(r"\bcall\b", ln):
                rt_calls.append(ln.strip())
    if rt_calls:
        errors.append(f".ram_text contains calls: {rt_calls[:3]}")
    else:
        notes.append(f".ram_text: {rt_insns} insns, no calls")
    c1_syms = re.findall(r"\s(fm1_c1_\w+|_c1_ustack\w*|_c1_sstack\w*)$", syms, re.M)
    if not CPU2:                    # FELUCCA_CPU2=0: nothing of the second core (no stack, waiting loop, mailbox)
        if c1_insns or c1_syms:
            errors.append(f"FELUCCA_CPU2=0 build holds second-core code or data: {sorted(set(c1_syms))[:4]}")
        else:
            notes.append("one core: no second-core code, stack or mailbox")
    elif c1_calls:
        errors.append(f".c1_text calls other than its job: {c1_calls[:3]}")
    elif not c1_insns:
        errors.append(".c1_text: the second core's waiting loop is missing (firmware/hal/fm1_cpu1.h fm1_c1_main)")
    else:
        notes.append(f".c1_text: {c1_insns} insns, only its job called")
    for ln in dis.splitlines():     # nothing may call or load an address in the chip ROM
        mm = LINE.match(ln)
        if not mm:
            continue
        for v in re.findall(r"= (-?\d+) <|call -?\d+ <[^:>]*: ([0-9a-f]+) >", mm.group(3)):
            val = (int(v[0]) & 0xFFFFFFFF) if v[0] else int(v[1], 16) & 0xFFFFFFFF
            if 0xFFC00000 <= val < 0xFFD00000:
                errors.append(f"reference to ROM address {val:#010x}")
    if len(img) > APP_SLOT:
        errors.append(f"image {len(img)} B exceeds the app slot")
    elif APP_SLOT - len(img) < SLOT_SPARE:       # GHOULBOX: room kept for fixes; a feature pays for its bytes first
        errors.append(f"app slot spare {APP_SLOT - len(img)} B < {SLOT_SPARE} B (FELUCCA_SPARE_MIN)")

    def sym(name):
        mm = re.search(r"^([0-9a-f]+) .*\s" + name + r"$", syms, re.M)
        return int(mm.group(1), 16) if mm else 0
    region = ld_regions()
    ram_org, ram_len = region["RAM"]
    pool_len = region["POOL"][1]
    bss = sym("_bss_end") - ram_org
    pool = sym("_pool_end") - sym("_pool_start")
    notes.append(f"image {len(img)} B; RAM .data+.bss {bss} B of {ram_len}; pool {pool} B of {pool_len}")
    if region["RAM"][0] + ram_len != region["POOL"][0]:
        errors.append("app.ld: POOL does not start where RAM ends")
    if ram_len - bss < 4096:                      # keep >= 4 KiB of .bss spare (state the audio side touches)
        errors.append(f"RAM headroom {ram_len - bss} B < 4096 B")
    if pool_len - pool < 8192:                    # keep >= 8 KiB of the pool spare
        errors.append(f"pool headroom {pool_len - pool} B < 8192 B")
    return errors, notes


# Every hardware register access lives in hal/. In src/, engines/src/ and loader/ (comments stripped):
#  - no volatile pointer cast, except of a C object's address (`*(volatile T *)&x`: a read-once
#    of a RAM flag shared with an ISR, e.g. usb.c ota_wire_send);
#  - no literal in a register or reserved window (core SFRs 0x10000-0x13FFF, SFC 0x40000-0x43FFF,
#    GPIO/IOMAP 0x50000-0x51FFF, CPU 0x1EE0000-0x1EEFFFF, RAM top 0x01C7F000- (boot info,
#    mailbox, vectors), XIP 0x02000000-0x020FFFFF);
#  - no inline asm, except the empty compiler barrier RING_PUBLISH() (emits no instruction);
#  - no HAL register macro (a hal/ #define that is, or expands to, a volatile access).
# Linker symbols (_bss_start[], _rt_load[], ...) are plain C objects and pass.
MMIO_LIT = re.compile(r"\b0x0*(1[0-3][0-9a-f]{3}|4[0-3][0-9a-f]{3}|5[01][0-9a-f]{3}|1ee[0-9a-f]{4}|"
                      r"1c7f[0-9a-f]{3}|20[0-9a-f]{5})u?l?\b", re.I)
MMIO_CAST = re.compile(r"\(\s*(?:const\s+)?volatile\b[^()]*\*\s*\)(?!\s*&)")
MMIO_ASM = re.compile(r"\b(?:__asm__|asm)\b(?!\s+volatile\s*\(\s*\"\"\s*:::\s*\"memory\"\s*\))")


def mmio_check():
    def strip(s):
        s = re.sub(r"/\*.*?\*/", lambda m: "\n" * m.group(0).count("\n"), s, flags=re.S)
        return re.sub(r"//[^\n]*", "", s)
    defs = {}
    for h in sorted((FW / "hal").glob("*.h")):
        for m in re.finditer(r"^#define\s+(\w+)(?:\([^)]*\))?\s+(.*)$", strip(h.read_text()), re.M):
            defs[m.group(1)] = m.group(2)
    regs = {n for n, b in defs.items() if re.search(r"\bvolatile\b", b)}
    while True:                                   # macros built on register macros (FM1_WR_LIMIT_H -> FM1_X2)
        more = {n for n, b in defs.items() if n not in regs and set(re.findall(r"\w+", b)) & regs}
        if not more:
            break
        regs |= more
    errors = []
    for f in sorted([*(FW / "src").glob("*.[ch]"), *(FW / "engines" / "src").glob("*.[ch]"),
                     *(FW / "loader").glob("*.c")]):
        for no, ln in enumerate(strip(f.read_text()).splitlines(), 1):
            where = f"{f.relative_to(FW)}:{no}"
            for rx, what in ((MMIO_LIT, "register/window address"), (MMIO_CAST, "volatile pointer cast"),
                             (MMIO_ASM, "inline asm")):
                m = rx.search(ln)
                if m:
                    errors.append(f"{where}: {what} outside hal/ ({m.group(0).strip()}); add a hal/ helper")
            used = set(re.findall(r"\b[A-Z_][A-Z0-9_]*\b", ln)) & regs
            if used:
                errors.append(f"{where}: HAL register macro {sorted(used)[0]} outside hal/; use a hal/ helper")
    return errors


def main():
    global PRODUCT, VERSION
    ap = argparse.ArgumentParser()
    ap.add_argument("--release", metavar="X.Y", help="release build: identity FM-1_378NNN (RELEASES), version string X.Y")
    ap.add_argument("--sdk", type=Path, help="JieLi AC79 SDK checkout (default: $AC79_SDK)")
    ap.add_argument("--gen-only", action="store_true",
                    help="GHOULBOX: only the generated headers (build/gen), no toolchain or SDK: the host tests (CI)")
    a = ap.parse_args()
    if a.gen_only:
        generate()
        print(f"gen      {GEN}")
        return 0
    name = "estampie.fwsc"
    if a.release:                   # its number from RELEASES (a pre-release, X.Y-suffix: X.Y's)
        m = re.fullmatch(r"(\d+(?:\.\d+){1,3})(-[A-Za-z0-9]+)?", a.release)
        if not m:
            raise SystemExit(f"--release {a.release}: use X.Y, X.Y.Z, X.Y.Z.W or X.Y-suffix")
        if m[1] not in RELEASES:
            raise SystemExit(f"--release {a.release}: add \"{m[1]}\": {max(RELEASES.values()) + 1} to RELEASES in tools/build.py "
                             "(each release its own number)")
        PRODUCT = f"FM-1_378{RELEASES[m[1]]:03d}"
        VERSION = a.release.lower()            # e.g. 0.1, 0.2-rc1
        name = f"estampie-{a.release}.fwsc"
    if not (FW / "engines" / "src" / "felucca_engine.h").exists():
        raise SystemExit("firmware/engines/ is missing: Felucca-Engines is vendored there (see firmware/engines/VENDORED.md)")
    fm1pkg_make.SDK = image_sdk() if OPEN else a.sdk
    for rel, sha in SDK_SHA256.items():          # fail early without the SDK
        if hashlib.sha256(fm1pkg_make.sdk_file(rel)).hexdigest() != sha:
            print(f"warning: SDK {rel} differs from AC79NN_SDK_V1.2.1; the package will not match the reference")
    OUT.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(2) as ex:
        gen, ldr = ex.submit(generate), ex.submit(build_loader)
        gen.result()
        ota = ldr.result()
    img, syms, dis, rt = build_app()
    errors, notes = check(img, syms, dis, rt)
    hal_err = mmio_check()
    errors += hal_err
    if not hal_err:
        notes.append("register access: hal/ only (src/, engines/src/, loader/ clean)")
    for n in notes:
        print("  ok   ", n)
    for e in errors:
        print("  FAIL ", e)
    if errors:
        raise SystemExit("build: checks failed")
    pkg = fm1pkg_make.ufw(fm1pkg_make.flash_image(img, fm1pkg_make.KEY), ota, PRODUCT)
    (OUT / name).write_bytes(pkg)
    att = SRC / "assets" / "samples-cc0" / "ATTRIBUTION.txt"
    if att.exists():
        shutil.copy(att, OUT / "ATTRIBUTION.txt")
    print(f"app      {OUT / 'estampie.bin'}  {len(img)} B")
    print(f"loader   {LDR / 'ota.bin'}  {len(ota)} B")
    print(f"package  {OUT / name}  {len(pkg)} B, identity {PRODUCT}, build {build_app.id or '-'}")
    if a.release:                   # what a release carries: the package, the app and every licence they need
        rel = OUT / f"release-{a.release}"
        shutil.rmtree(rel, ignore_errors=True)
        (rel / "LICENSES").mkdir(parents=True)
        app = f"estampie-{a.release}-app.bin"
        (rel / name).write_bytes(pkg)
        (rel / app).write_bytes(img)
        (rel / "SHA256SUMS").write_text("".join(f"{hashlib.sha256(b).hexdigest()}  {n}\n"
                                                for n, b in ((name, pkg), (app, bytes(img)))))
        for f in sorted((SRC / "LICENSES").glob("*.txt")):
            shutil.copy(f, rel / "LICENSES" / f.name)
        if not (rel / "LICENSES" / "MIT-Felucca-Engines.txt").exists():     # ANALOG LOFI TRIO WHEEL NOISE (engines/)
            raise SystemExit("release: LICENSES/MIT-Felucca-Engines.txt is missing")
        for doc in ("LICENSE", "LICENSING.md"):
            shutil.copy(SRC / doc, rel / doc)
        if att.exists():
            shutil.copy(att, rel / "ATTRIBUTION.txt")
        print(f"release  {rel}/")
    return 0


if __name__ == "__main__":
    sys.exit(main())
