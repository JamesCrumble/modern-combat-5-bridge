#!/usr/bin/env python3
"""Static collision of the battle map for the server (server-data ah/collision_<map>.bin): the walls a bot must not shoot through.

  .venv/bin/python -I tools/mk_collision.py server/data/ah [map index, default 0]

The game must be running on the phone in a match on that map (tools/adb, work/ptrace_poke in the game's folder). The level is in the
client's Bullet world (libMC5.so 6.0.12a: physics *(base+0x1bc3d68), world +0x78, collision objects: count +0xc, array +0x18; object:
basis +0x08 (3 rows of 4 floats), origin +0x38, shape +0xc8): btMultimaterialTriangleMeshShape (vtable 0x1b09908, "MULTIMATERIAL
TRIANGLEMESH") -> mesh interface +0x40 (btTriangleIndexVertexArray: scaling +0x08, indexed meshes: count +0x1c, array +0x28) ->
btIndexedMesh (triangles, index base, index stride, vertices, vertex base, vertex stride, index type 2 int / 3 short, vertex type 0
float). The client casts its AI line of sight in this world (0x5ccab8 -> 0xba14c8). Coordinates: scene metres (server/mc5/rooms.py).
File: b"MC5COL1", u32 triangle count, then per triangle 9 float32 (three corners x, y, z), little endian.
"""
import os
import struct
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from mk_rooms import Mem, PKG, adb  # noqa: E402

MESH_SHAPE = 0x1b09908


def raw(m: Mem, addr: int, n: int) -> bytes:
    out = subprocess.run([os.path.join(HERE, "adb"), "exec-out", "run-as", PKG, "./ptrace_poke", m.pid, "libMC5.so", "raw",
                          "%x" % addr, "%x" % n], capture_output=True).stdout
    if len(out) != n:
        sys.exit("raw read of %x failed (%d of %d bytes)" % (addr, len(out), n))
    return out


def main():
    dst = sys.argv[1]
    mp = sys.argv[2] if len(sys.argv) > 2 else "0"
    m = Mem()
    w = m.q(m.q(m.base + 0x1bc3d68) + 0x78)
    n = struct.unpack("<i", m.read(w + 0xc, 4))[0]
    objs = [m.q(m.q(w + 0x18) + 8 * i) for i in range(n)]
    tris, seen = [], set()
    for o in objs:
        sh = m.q(o + 0xc8)
        if m.q(sh) - m.base != MESH_SHAPE:
            continue
        b = m.read(o, 0x48)
        basis = [struct.unpack_from("<3f", b, 0x08 + 16 * k) for k in range(3)]
        origin = struct.unpack_from("<3f", b, 0x38)
        mi = m.q(sh + 0x40)
        if mi in seen:
            continue
        seen.add(mi)
        scale = struct.unpack("<3f", m.read(mi + 0x08, 12))
        count = struct.unpack("<i", m.read(mi + 0x1c, 4))[0]
        arr = m.q(mi + 0x28)
        for k in range(count):
            nt, ib, istr, nv, vb, vstr, it, vt = struct.unpack("<i4xQiiQiii", m.read(arr + 0x30 * k, 0x2c))
            if vt != 0 or it not in (2, 3):
                print("skip mesh: index type %d vertex type %d" % (it, vt))
                continue
            vdata = raw(m, vb, nv * vstr)
            idata = raw(m, ib, nt * istr)
            verts = []
            for v in range(nv):
                x, y, z = struct.unpack_from("<3f", vdata, v * vstr)
                x, y, z = x * scale[0], y * scale[1], z * scale[2]
                verts.append(tuple(basis[r][0] * x + basis[r][1] * y + basis[r][2] * z + origin[r] for r in range(3)))
            fmt = "<3H" if it == 3 else "<3I"
            for t in range(nt):
                a, bb, c = struct.unpack_from(fmt, idata, t * istr)
                tris.append(verts[a] + verts[bb] + verts[c])
            print("mesh %x: %d triangles, %d vertices, origin (%.2f %.2f %.2f)" % (mi, nt, nv, *origin))
    path = os.path.join(dst, "collision_%s.bin" % mp)
    with open(path, "wb") as f:
        f.write(b"MC5COL1" + struct.pack("<I", len(tris)))
        for t in tris:
            f.write(struct.pack("<9f", *t))
    print("%s: %d triangles" % (path, len(tris)))


if __name__ == "__main__":
    main()
