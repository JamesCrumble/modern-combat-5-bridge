#!/usr/bin/env python3
"""Rooms and portals of the battle map for the server (server-data ah/rooms.json): the client draws a character only when its room is
seen from the camera's room through portals, and it learns a remote player's room only from the server (item `50`), so the server has
to know which room each bot is in (documentation/protocol.md, item `50`).

  .venv/bin/python -I tools/mk_rooms.py work/real/trace_full1 server/data/ah [map index, default 0]

The game must be running on the phone (tools/adb, debuggable build, work/ptrace_poke in its folder) and be in a match on that map:
the rooms are read from its memory (libMC5.so 6.0.12a: room manager *(base+0x1bbed98), rooms vector +0x30; room: id +0x240, portals
vector +0x350; portal: enabled +0xc, corners +0x10/+0x1c/+0x28/+0x34 (float x, y, z in metres of the scene), rooms +0x50/+0x58).
Seeds come from the recording: after every item `50` (player idx enters room id) the position of that player 0.5 s later.
Scene metres = (map units - ORIGIN) / SCALE (checked: the recorded `50 … 35d34` of player 3 comes at x -28.9 m, the portal is at -29.06).
"""
import json
import os
import struct
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "server"))
from udp_decode import split  # noqa: E402
from mc5.udpgame import items  # noqa: E402

PKG = "com.gameloft.android.ANMP.GloftM5HM"
UDP = "udp:55926"
ORIGIN = (32112, 22600, 8517)      # map units of the scene origin (= the "not in the map" state 7d6f 5848 2144)
SCALE = (375.0, 626.2, 806.1)      # map units per metre (Streets)
GLOBAL = 0x34FD0FD0                # the room every player has in the recorded `1c` (no portals)


def adb(*a):
    return subprocess.run([os.path.join(HERE, "adb")] + list(a), capture_output=True, text=True).stdout.replace("\r", "")


class Mem:
    def __init__(self):
        self.pid = adb("shell", "pidof", PKG).strip()
        if not self.pid:
            sys.exit("the game is not running")
        out = adb("shell", "run-as", PKG, "./ptrace_poke", self.pid, "libMC5.so", "1b9add8")
        self.base = int(out.split()[1].rstrip(":"), 16) - 0x1b9add8

    def read(self, addr, n):
        out = adb("shell", "run-as", PKG, "./ptrace_poke", self.pid, "libMC5.so", "%x" % ((addr - self.base) & (2 ** 64 - 1)), "r%x" % n)
        b = bytearray()
        for line in out.splitlines():
            if len(line) > 5 and line[4] == ":":
                b += bytes(int(x, 16) for x in line[5:].split())
        if len(b) != n:
            sys.exit("read %x failed: %s" % (addr, out))
        return bytes(b)

    def q(self, addr):
        return struct.unpack("<Q", self.read(addr, 8))[0]


def dump_rooms():
    m = Mem()
    mgr = m.q(m.base + 0x1bbed98)
    b, e = m.q(mgr + 0x30), m.q(mgr + 0x38)
    rooms = [m.q(b + 8 * i) for i in range((e - b) // 8)]
    ids = {r: struct.unpack("<I", m.read(r + 0x240, 4))[0] for r in rooms}
    out = {}
    for r in rooms:
        pb, pe = m.q(r + 0x350), m.q(r + 0x358)
        portals = []
        for k in range((pe - pb) // 8):
            d = m.read(m.q(pb + 8 * k), 0x60)
            a, c = struct.unpack_from("<QQ", d, 0x50)
            other = c if a == r else a
            portals.append({"enabled": d[0xc], "to": "%08x" % ids.get(other, 0),
                            "corners": [[round(v, 4) for v in struct.unpack_from("<3f", d, o)] for o in (0x10, 0x1c, 0x28, 0x34)]})
        out["%08x" % ids[r]] = portals
    return out


def seeds(trace):
    """[x, y, z (map units), room] for every recorded `50`: the player's position 0.5 s after it."""
    events, states = [], {}
    with open(os.path.join(trace, "tcp.jsonl"), encoding="latin1") as f:
        for line in f:
            r = json.loads(line)
            if r["kind"] != UDP or r.get("event"):
                continue
            for h, t, p in split(bytes.fromhex(r["hex"])):
                for it in items(bytes([t]) + p):
                    if it[0] == 0x50 and len(it) >= 7:
                        events.append((r["t"], int.from_bytes(it[1:3], "big"), int.from_bytes(it[3:7], "big")))
                    if it[0] == 0x22 and len(it) >= 9 and it[3:9] != bytes.fromhex("7d6f58482144"):
                        states.setdefault(it[2], []).append((r["t"], [int.from_bytes(it[3 + i:5 + i], "big") for i in (0, 2, 4)]))
    out = []
    for t, idx, room in events:
        later = [s for ts, s in states.get(idx, []) if ts >= t + 0.5]
        if later:
            out.append(later[0] + ["%08x" % room])
    return out


def main():
    trace, dst = sys.argv[1], sys.argv[2]
    mp = sys.argv[3] if len(sys.argv) > 3 else "0"
    path = os.path.join(dst, "rooms.json")
    data = json.load(open(path)) if os.path.exists(path) else {}
    data[mp] = {"origin": ORIGIN, "scale": SCALE, "global": "%08x" % GLOBAL, "rooms": dump_rooms(), "seeds": seeds(trace)}
    with open(path, "w") as f:
        json.dump(data, f, indent=1)
    d = data[mp]
    print("%s: map %s, %d rooms, %d portals, %d seeds" % (path, mp, len(d["rooms"]), sum(len(p) for p in d["rooms"].values()), len(d["seeds"])))


if __name__ == "__main__":
    main()
