#!/usr/bin/env python3
"""Lookups in the libMC5.so index (tools/re_index.py -> work/re/). Addresses in hex.

  re_query.py f <addr|name>        the function containing addr (or named so): its listing (+ decompiled C if work/re/decomp has it)
  re_query.py callers <addr|name>  who calls it (function, call site)
  re_query.py callees <addr|name>  what it calls
  re_query.py str <regex>          strings matching, with the functions using them
  re_query.py xref <addr>          code that takes the address of / loads from a global or a string
  re_query.py vt <addr|name>       vtables that contain the function (vtable, slot); or the slots of a vtable address
  re_query.py name <regex>         functions whose name matches (ours from tools/re_names.tsv, exports, imports)
"""
import bisect
import os
import re
import sqlite3
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
RE = os.path.join(HERE, "..", "work", "re")
db = sqlite3.connect(os.path.join(RE, "re.sqlite"))
funcs = db.execute("select addr, size, name, line from funcs order by addr").fetchall()
starts = [f[0] for f in funcs]

def func_of(a):
    i = bisect.bisect_right(starts, a) - 1
    if i >= 0 and funcs[i][0] <= a < funcs[i][0] + funcs[i][1]:
        return funcs[i]
    return None

def resolve(x):
    try:
        a = int(x, 16)
        f = func_of(a)
        return f, a
    except ValueError:
        r = db.execute("select addr, size, name, line from funcs where name = ?", (x,)).fetchone()
        if not r:
            sys.exit("no function named %s" % x)
        return r, r[0]

def name(a):
    f = func_of(a)
    return ("%s+%x" % (f[2], a - f[0]) if a != f[0] else f[2]) if f else "%x" % a

def listing(f):
    with open(os.path.join(RE, "libMC5.asm"), encoding="utf-8", newline="\n") as fh:
        for i, line in enumerate(fh, 1):
            if i >= f[3] - 1:
                if i > f[3] and not line.startswith("  "):
                    break
                sys.stdout.write(line)
    c = os.path.join(RE, "decomp", "%x.c" % f[0])
    if os.path.exists(c):
        print("\n// ---- decompiled (Ghidra) ----")
        sys.stdout.write(open(c, encoding="utf-8").read())

cmd, arg = sys.argv[1], sys.argv[2]
if cmd == "f":
    f, _ = resolve(arg)
    listing(f) if f else sys.exit("not inside a function")
elif cmd == "callers":
    f, _ = resolve(arg)
    for src, at, kind in db.execute("select src, at, kind from calls where dst = ? order by src", (f[0],)):
        print("%-50s %x  %s" % (name(src), at, kind))
elif cmd == "callees":
    f, _ = resolve(arg)
    for at, dst, kind in db.execute("select at, dst, kind from calls where src = ? order by at", (f[0],)):
        print("%x  %-4s %s" % (at, kind, name(dst)))
elif cmd == "str":
    rx = re.compile(arg)
    for a, s in db.execute("select distinct addr, s from strrefs order by addr"):
        if rx.search(s):
            fs = sorted({r[0] for r in db.execute("select func from strrefs where addr = ?", (a,))})
            print("%x  %-60s %s" % (a, s[:60], " ".join(name(x) for x in fs)))
elif cmd == "xref":
    a = int(arg, 16)
    for fn, at, kind in db.execute("select func, at, kind from datarefs where addr = ? union select func, at, 'str' from strrefs where addr = ? order by 1", (a, a)):
        print("%-50s %x  %s" % (name(fn), at, kind))
elif cmd == "vt":
    try:
        a = int(arg, 16)
        rows = db.execute("select vt, slot, func from vtables where vt = ? order by slot", (a,)).fetchall()
    except ValueError:
        rows = []
    if rows:
        for vt, slot, fn in rows:
            print("%x [%d] +%x  %s" % (vt, slot, slot * 8, name(fn)))
    else:
        f, _ = resolve(arg)
        for vt, slot in db.execute("select vt, slot from vtables where func = ?", (f[0],)):
            print("vtable %x slot %d (+%x)" % (vt, slot, slot * 8))
elif cmd == "name":
    rx = re.compile(arg)
    for a, s, n, l in funcs:
        if rx.search(n):
            print("%x  %s" % (a, n))
else:
    sys.exit(__doc__)
