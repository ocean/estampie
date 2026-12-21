# SPDX-License-Identifier: MPL-2.0
# Copyright (C) 2026 Charles Vestal
# ESTAMPIE: fm1-base's open_dis (github.com/charlesvestal/fm1-base, tools/build.py, commit 290bd39), copied unchanged
# but for this header, under the MPL-2.0 (this file only; the rest of ESTAMPIE is GPL-3.0). tools/build.py runs it on
# pi32v2-llvm's llvm-objdump output with ESTAMPIE_TOOLCHAIN=open, so the checks that read JieLi's objdump text
# (build.py's check, tests/target_budget.py) read the open toolchain's the same way.
import re


def open_dis(text, syms):
    """llvm-objdump -d's text as JieLi's objdump prints it, for the checks that read it (ramcode.py, romref.py,
    stack_depth.py, boot_pack.py, mul64_near_loads): a function's label "name:" alone on its line (llvm-objdump:
    "02000120 <name>:"), the address without leading zeros, and the annotations JieLi's gives:
      - a branch "call N <name+0x4 : 2000124 >" (llvm-objdump: "<name+0x4>"; the target is the instruction's address +
        its length + N, as JieLi's: checked against every branch to a symbol of one name in LOOM-8, 23,078 of them);
      - a constant loaded by a long form (4 or 6 bytes) "r1 = 29392640 <name+0x2418 : 1c07f00 >": the nearest symbol at
        or below it (llvm-objdump gives none; romref.py reads a load by its "<").
    The compiler's local labels inside a function (.LBB*: a jump table's targets, .Ljta*: the table, ".L0 ": an if
    block's) are no function's start: their label lines go, and a branch to one is named by the function it is in (as
    JieLi's text: "<fn+0x5e8 : ...>"); a table's words then read as stack_depth.py reads them (word_table_end)"""
    import bisect
    tab = sorted({(int(m[1], 16), m[2]) for m in re.finditer(r"^([0-9a-f]+) [^\n]*?\t[0-9a-f]+ ([^\s]+)$", syms, re.M)
                  if not m[2].startswith(".L")})
    at = [a for a, _ in tab]
    fns = sorted((int(m[1], 16), int(m[2], 16)) for m in re.finditer(r"^([0-9a-f]+) .{6}F \S+\t([0-9a-f]+) ", syms, re.M))
    fn_at = [a for a, _ in fns]

    def inside(a):                               # (strictly inside a function: not its start)
        i = bisect.bisect_right(fn_at, a) - 1
        return i >= 0 and fns[i][0] < a < fns[i][0] + fns[i][1]

    def near(v):
        i = bisect.bisect_right(at, v) - 1
        if i < 0:
            return f"0 : {v:x}"
        return f"{tab[i][1]}+{v - tab[i][0]:#X} : {v:x}".replace("0X", "0x").replace("+0x0 :", " :")
    out = []
    label = re.compile(r"^([0-9a-f]+) <([^>]+)>:$")
    line = re.compile(r"^\s*([0-9a-f]+):\s((?:[0-9a-f]{2} )+)\s*\t+(.*)$")
    branch = re.compile(r"\b(?:call|goto) (-?\d+) <([^<>]+)>$")
    load = re.compile(r"^(\w+) = (-?\d+)$")
    for ln in text.splitlines():
        m = label.match(ln)
        if m:
            if not (m[2].startswith(".L") and inside(int(m[1], 16))):
                out += ["", f"{m[2]}:"]
            continue
        m = line.match(ln)
        if not m:
            out.append(ln)
            continue
        addr, raw, ins = int(m[1], 16), m[2], m[3]
        size = len(raw.split())
        b, ld = branch.search(ins), load.match(ins)
        if b:
            to = (addr + size + int(b[1])) & 0xFFFFFFFF
            ins = ins[:b.start(2) - 1] + f"<{near(to)} >"
        elif ld and size >= 4:
            ins += f" <{near(int(ld[2]) & 0xFFFFFFFF)} >"
        out.append(f" {addr:x}:    {raw:<18}\t{ins}")
    return "\n".join(out) + "\n"
