#!/usr/bin/env python3
"""Searchable index of libMC5.so (arm64, stripped) for reverse engineering: one annotated listing + SQLite cross references.

  .venv/bin/python -I tools/re_index.py [work/libs6012/lib/arm64-v8a/libMC5.so] [work/re]

Output (work/re/, not in git):
  libMC5.asm   every function from .eh_frame, disassembled; each line: address, instruction, `; ` resolved targets — strings ("…"),
               called functions (by name), GOT slots (symbol or target), globals (g_<addr>), vtable slots (vt_<addr>[n])
  funcs.tsv    address, size, name, line in libMC5.asm, callers, callees, first strings it uses
  strings.tsv  address, C string, functions that use it
  vtables.tsv  vtable address, slot, function
  re.sqlite    tables funcs, calls(src, at, dst), strrefs(func, at, addr, s), datarefs(func, at, addr, kind), vtables(vt, slot, func), names
Names: .dynsym (demangled), PLT imports (imp_<symbol>), our own names from tools/re_names.tsv (address, name, comment) — they win.
Functions without a name are sub_<addr>. Lookup helper: tools/re_query.py.
"""
import bisect
import os
import re
import sqlite3
import struct
import subprocess
import sys
import time

from capstone import CS_ARCH_ARM64, CS_MODE_ARM, Cs
from elftools.elf.elffile import ELFFile
from elftools.elf.relocation import RelocationSection
from elftools.elf.sections import SymbolTableSection

HERE = os.path.dirname(os.path.abspath(__file__))
LIB = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "..", "work/libs6012/lib/arm64-v8a/libMC5.so")
OUT = sys.argv[2] if len(sys.argv) > 2 else os.path.join(HERE, "..", "work/re")
NAMES = os.path.join(HERE, "re_names.tsv")

R_RELATIVE, R_GLOB_DAT, R_JUMP_SLOT, R_ABS64 = 1027, 1025, 1026, 257

t0 = time.time()
def log(msg):
    print("%6.1f s  %s" % (time.time() - t0, msg), flush=True)

data = open(LIB, "rb").read()
elf = ELFFile(open(LIB, "rb"))
sec = {s.name: s for s in elf.iter_sections()}
def srange(name):
    s = sec[name]
    return s["sh_addr"], s["sh_addr"] + s["sh_size"], s["sh_offset"]
TEXT = srange(".text")
RODATA = srange(".rodata")
PLT = srange(".plt")
SEGS = [(seg["p_vaddr"], seg["p_vaddr"] + seg["p_filesz"], seg["p_offset"]) for seg in elf.iter_segments() if seg["p_type"] == "PT_LOAD"]

def off_of(va):
    for lo, hi, off in SEGS:
        if lo <= va < hi:
            return off + va - lo
    return None

def cstr(va, limit=200):
    o = off_of(va)
    if o is None:
        return None
    e = data.find(b"\0", o, o + limit + 1)
    if e < 0 or e == o:
        return None
    s = data[o:e]
    if any(c < 9 or (13 < c < 32) or c == 127 for c in s):
        return None
    return s.decode("utf-8", "replace")

# ---------------------------------------------------------------- symbols and relocations
def demangle(names):
    names = list(names)
    if not names:
        return {}
    try:
        r = subprocess.run(["c++filt"], input="\n".join(names), capture_output=True, text=True, timeout=120)
        out = r.stdout.split("\n")
        return {n: (out[i] if i < len(out) and out[i] else n) for i, n in enumerate(names)}
    except Exception:
        return {n: n for n in names}

dynsym = sec[".dynsym"]
syms = list(dynsym.iter_symbols())
func_syms = {}
for s in syms:
    if s["st_value"] and s["st_info"]["type"] in ("STT_FUNC", "STT_GNU_IFUNC") and s.name:
        func_syms.setdefault(s["st_value"] & ~1, s.name)
obj_syms = {s["st_value"]: s.name for s in syms if s["st_value"] and s["st_info"]["type"] == "STT_OBJECT" and s.name}
dm = demangle(set(func_syms.values()) | set(obj_syms.values()) | {s.name for s in syms if s.name})

got = {}        # address of a pointer slot -> ("sym", name) | ("ptr", target)
for rs in elf.iter_sections():
    if not isinstance(rs, RelocationSection):
        continue
    for r in rs.iter_relocations():
        t, a = r["r_info_type"], r["r_offset"]
        if t == R_RELATIVE:
            got[a] = ("ptr", r["r_addend"])
        elif t in (R_GLOB_DAT, R_JUMP_SLOT, R_ABS64):
            nm = syms[r["r_info_sym"]].name
            v = syms[r["r_info_sym"]]["st_value"]
            got[a] = ("ptr", v + r["r_addend"]) if v and t == R_ABS64 else ("sym", dm.get(nm, nm))
log("relocations: %d pointer slots, %d exported functions" % (len(got), len(func_syms)))

# PLT stubs: adrp x16, page; ldr x17, [x16, #off]; add; br x17  -> the GOT slot names the import
plt = {}
md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
lo, hi, off = PLT
for a in range(lo + 32, hi, 16):
    w = struct.unpack_from("<II", data, off + a - lo)
    if (w[0] & 0x9f000000) == 0x90000000:
        imm = (((w[0] >> 5) & 0x7ffff) << 2) | ((w[0] >> 29) & 3)
        if imm & (1 << 20):
            imm -= 1 << 21
        slot = (a & ~0xfff) + (imm << 12) + ((w[1] >> 10) & 0xfff) * 8
        g = got.get(slot)
        if g and g[0] == "sym":
            plt[a] = "imp_" + g[1].split("(")[0]

# ---------------------------------------------------------------- functions from .eh_frame
starts = {}
for entry in elf.get_dwarf_info().EH_CFI_entries():
    if type(entry).__name__ == "FDE":
        a, n = entry.header["initial_location"], entry.header["address_range"]
        if TEXT[0] <= a < TEXT[1]:
            starts[a] = max(n, starts.get(a, 0))
for a in func_syms:
    if TEXT[0] <= a < TEXT[1] and a not in starts:
        starts[a] = 0
fl = sorted(starts)
for i, a in enumerate(fl):   # functions without a size (symbols only) run to the next start
    if not starts[a]:
        starts[a] = (fl[i + 1] if i + 1 < len(fl) else TEXT[1]) - a
log("functions: %d" % len(fl))

names = {}
for a, n in func_syms.items():
    names[a] = dm.get(n, n)
names.update(plt)
manual = {}
if os.path.exists(NAMES):
    for line in open(NAMES, encoding="utf-8"):
        if line.strip() and not line.startswith("#"):
            p = line.rstrip("\n").split("\t")
            a = int(p[0], 16)
            manual[a] = (p[1], p[2] if len(p) > 2 else "")
            names[a] = p[1]
def fname(a):
    return names.get(a) or "sub_%x" % a

# ---------------------------------------------------------------- vtables: runs of >= 3 RELATIVE pointers into .text inside data
vt_slots = {}
ptr_slots = sorted(a for a, g in got.items() if g[0] == "ptr" and TEXT[0] <= g[1] < TEXT[1])
vtables = []
i = 0
while i < len(ptr_slots):
    j = i
    while j + 1 < len(ptr_slots) and ptr_slots[j + 1] == ptr_slots[j] + 8:
        j += 1
    if j - i + 1 >= 3:
        vt = ptr_slots[i]
        for k in range(i, j + 1):
            vtables.append((vt, k - i, got[ptr_slots[k]][1]))
            vt_slots[ptr_slots[k]] = (vt, k - i)
    i = j + 1
log("vtable candidates: %d slots" % len(vtables))

# ---------------------------------------------------------------- disassembly with resolved operands
rx_adrp = re.compile(r"^(x\d+), #0x([0-9a-f]+)$")
rx_add = re.compile(r"^(x\d+), (x\d+), #0x([0-9a-f]+)$")
rx_ldst = re.compile(r"^([wxsdqb]\d+|xzr|wzr), \[(x\d+), #0x([0-9a-f]+)\]$")
rx_ldp = re.compile(r"^(\w+), (\w+), \[(x\d+), #0x([0-9a-f]+)\]$")
rx_b = re.compile(r"^#0x([0-9a-f]+)$")

os.makedirs(OUT, exist_ok=True)
db_path = os.path.join(OUT, "re.sqlite")
if os.path.exists(db_path):
    os.remove(db_path)
db = sqlite3.connect(db_path)
db.executescript("""
create table funcs(addr integer primary key, size integer, name text, line integer);
create table calls(src integer, at integer, dst integer, kind text);
create table strrefs(func integer, at integer, addr integer, s text);
create table datarefs(func integer, at integer, addr integer, kind text);
create table vtables(vt integer, slot integer, func integer);
create table names(addr integer primary key, name text, comment text);
""")
db.executemany("insert into vtables values(?,?,?)", vtables)
db.executemany("insert into names values(?,?,?)", [(a, n, c) for a, (n, c) in manual.items()])

calls, strrefs, datarefs, funcrows = [], [], [], []
callers, callees, fstrings = {}, {}, {}
asm = open(os.path.join(OUT, "libMC5.asm"), "w", encoding="utf-8")
line_no = 1
def w(s):
    global line_no
    asm.write(s + "\n")
    line_no += 1

w("; libMC5.so — generated by tools/re_index.py; functions from .eh_frame; `; ` = resolved operands")
for n_f, fa in enumerate(fl):
    size = starts[fa]
    o = off_of(fa)
    funcrows.append([fa, size, fname(fa), line_no + 1])
    w("")
    hdr = "%s:  ; %x size %x" % (fname(fa), fa, size)
    if fa in manual and manual[fa][1]:
        hdr += "  — " + manual[fa][1]
    w(hdr)
    regs = {}   # register -> page / address known from adrp(+add)
    for ins in md.disasm_lite(data[o:o + size], fa):
        a, _, mn, ops = ins
        note = ""
        m = None
        if mn == "adrp" and (m := rx_adrp.match(ops)):
            regs[m.group(1)] = int(m.group(2), 16)
        elif mn == "add" and (m := rx_add.match(ops)) and m.group(2) in regs:
            v = regs[m.group(2)] + int(m.group(3), 16)
            regs[m.group(1)] = v
            s = cstr(v) if RODATA[0] <= v < RODATA[1] else None
            if s is not None:
                note = '"%s"' % s[:120].replace("\n", "\\n").replace("\r", "\\r")
                strrefs.append((fa, a, v, s))
                fstrings.setdefault(fa, []).append(s)
            elif v in starts:
                note = "&" + fname(v)
                calls.append((fa, a, v, "addr"))
            else:
                note = "g_%x" % v
                datarefs.append((fa, a, v, "addr"))
        elif mn.startswith(("ldr", "str")) and (m := rx_ldst.match(ops)) and m.group(2) in regs:
            v = regs[m.group(2)] + int(m.group(3), 16)
            g = got.get(v)
            if mn.startswith("ldr") and g:
                if g[0] == "sym":
                    note = "got:" + g[1]
                elif g[1] in starts:
                    note = "got:&" + fname(g[1])
                else:
                    s = cstr(g[1]) if RODATA[0] <= g[1] < RODATA[1] else None
                    note = ('got:"%s"' % s[:80]) if s else "got:g_%x" % g[1]
                datarefs.append((fa, a, g[1] if g[0] == "ptr" else v, "got"))
            else:
                note = "g_%x" % v
                datarefs.append((fa, a, v, mn[:3]))
            if m.group(1) == m.group(2):
                regs.pop(m.group(1), None)
        elif mn in ("bl", "b") or mn.startswith("b."):
            if (m := rx_b.match(ops)):
                t = int(m.group(1), 16)
                if mn == "bl" or not (fa <= t < fa + size):
                    note = fname(t) if (t in starts or t in plt) else ""
                    if mn == "bl" or t in starts or t in plt:
                        calls.append((fa, a, t, mn))
                        callees.setdefault(fa, set()).add(t)
                        callers.setdefault(t, set()).add(fa)
            if mn == "bl":
                regs = {}
        elif mn in ("cbz", "cbnz", "tbz", "tbnz", "ret", "br", "blr"):
            if mn in ("blr",):
                regs = {}
        else:
            # any other write to a tracked register forgets it
            dst = ops.split(",", 1)[0]
            regs.pop(dst, None)
        w("  %x:  %-8s %s%s" % (a, mn, ops, ("  ; " + note) if note else ""))
    if n_f % 20000 == 0:
        log("disassembled %d / %d" % (n_f, len(fl)))
asm.close()
log("listing: %d lines" % line_no)

db.executemany("insert into funcs values(?,?,?,?)", funcrows)
db.executemany("insert into calls values(?,?,?,?)", calls)
db.executemany("insert into strrefs values(?,?,?,?)", strrefs)
db.executemany("insert into datarefs values(?,?,?,?)", datarefs)
db.executescript("""
create index calls_src on calls(src); create index calls_dst on calls(dst);
create index strrefs_func on strrefs(func); create index strrefs_s on strrefs(s); create index strrefs_addr on strrefs(addr);
create index datarefs_addr on datarefs(addr); create index datarefs_func on datarefs(func);
create index vtables_func on vtables(func); create index vtables_vt on vtables(vt);
""")
db.commit()

with open(os.path.join(OUT, "funcs.tsv"), "w", encoding="utf-8") as f:
    f.write("addr\tsize\tname\tline\tcallers\tcallees\tstrings\n")
    for fa, size, nm, ln in funcrows:
        ss = " | ".join(s[:40].replace("\t", " ").replace("\n", " ") for s in (fstrings.get(fa) or [])[:6])
        f.write("%x\t%x\t%s\t%d\t%d\t%d\t%s\n" % (fa, size, nm, ln, len(callers.get(fa, ())), len(callees.get(fa, ())), ss))
by_str = {}
for fa, a, v, s in strrefs:
    by_str.setdefault((v, s), set()).add(fa)
with open(os.path.join(OUT, "strings.tsv"), "w", encoding="utf-8") as f:
    for (v, s), fs in sorted(by_str.items()):
        f.write("%x\t%s\t%s\n" % (v, s.replace("\t", "\\t").replace("\n", "\\n"), " ".join(fname(x) for x in sorted(fs))))
with open(os.path.join(OUT, "vtables.tsv"), "w", encoding="utf-8") as f:
    for vt, slot, fn in vtables:
        f.write("%x\t%d\t%s\n" % (vt, slot, fname(fn)))
log("done: %d calls, %d string refs, %d data refs -> %s" % (len(calls), len(strrefs), len(datarefs), OUT))
