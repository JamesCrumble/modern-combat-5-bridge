"""Static collision of the battle map (server-data ah/collision_<map>.bin, tools/mk_collision.py): does a segment hit a wall.

The triangles are the level meshes of the client's Bullet world, in scene metres (server/mc5/rooms.py converts map units). A uniform
grid of CELL metres (x, y) lists the triangles whose box touches each cell; a segment is tested against the triangles of the cells it
passes (Moller-Trumbore). Used for the line of sight of the bots, together with the rooms (the client's AI does both: 0x5ccab8).
"""
import math
import struct

CELL = 2.0   # m


class Collision:
    def __init__(self, path: str):
        with open(path, "rb") as f:
            data = f.read()
        if data[:7] != b"MC5COL1":
            raise ValueError("not a collision file: %s" % path)
        n = struct.unpack_from("<I", data, 7)[0]
        self.tris = [struct.unpack_from("<9f", data, 11 + 36 * i) for i in range(n)]
        self.grid = {}
        for i, t in enumerate(self.tris):
            xs, ys = (t[0], t[3], t[6]), (t[1], t[4], t[7])
            for cx in range(int(math.floor(min(xs) / CELL)), int(math.floor(max(xs) / CELL)) + 1):
                for cy in range(int(math.floor(min(ys) / CELL)), int(math.floor(max(ys) / CELL)) + 1):
                    self.grid.setdefault((cx, cy), []).append(i)

    def _cells(self, a, b):
        """Grid cells under the segment a-b (x, y), in order (2D DDA)."""
        x, y = a[0] / CELL, a[1] / CELL
        dx, dy = (b[0] - a[0]) / CELL, (b[1] - a[1]) / CELL
        cx, cy = int(math.floor(x)), int(math.floor(y))
        ex, ey = int(math.floor(b[0] / CELL)), int(math.floor(b[1] / CELL))
        sx, sy = (1 if dx > 0 else -1), (1 if dy > 0 else -1)
        tx = ((cx + (sx > 0)) - x) / dx if dx else math.inf
        ty = ((cy + (sy > 0)) - y) / dy if dy else math.inf
        ddx, ddy = (abs(1 / dx) if dx else math.inf), (abs(1 / dy) if dy else math.inf)
        out = [(cx, cy)]
        for _ in range(4096):
            if (cx, cy) == (ex, ey):
                break
            if tx < ty:
                cx += sx
                tx += ddx
            else:
                cy += sy
                ty += ddy
            out.append((cx, cy))
        return out

    def hit(self, a, b):
        """The fraction (0..1) of a-b at the first wall, or None when the segment is clear."""
        d = (b[0] - a[0], b[1] - a[1], b[2] - a[2])
        best, seen = None, set()
        for c in self._cells(a, b):
            for i in self.grid.get(c, ()):
                if i in seen:
                    continue
                seen.add(i)
                t = self._ray_tri(a, d, self.tris[i])
                if t is not None and (best is None or t < best):
                    best = t
            if best is not None:
                return best
        return best

    @staticmethod
    def _ray_tri(o, d, t, eps=1e-7):
        e1 = (t[3] - t[0], t[4] - t[1], t[5] - t[2])
        e2 = (t[6] - t[0], t[7] - t[1], t[8] - t[2])
        p = (d[1] * e2[2] - d[2] * e2[1], d[2] * e2[0] - d[0] * e2[2], d[0] * e2[1] - d[1] * e2[0])
        det = e1[0] * p[0] + e1[1] * p[1] + e1[2] * p[2]
        if -eps < det < eps:
            return None
        inv = 1.0 / det
        s = (o[0] - t[0], o[1] - t[1], o[2] - t[2])
        u = (s[0] * p[0] + s[1] * p[1] + s[2] * p[2]) * inv
        if u < 0 or u > 1:
            return None
        q = (s[1] * e1[2] - s[2] * e1[1], s[2] * e1[0] - s[0] * e1[2], s[0] * e1[1] - s[1] * e1[0])
        v = (d[0] * q[0] + d[1] * q[1] + d[2] * q[2]) * inv
        if v < 0 or u + v > 1:
            return None
        k = (e2[0] * q[0] + e2[1] * q[1] + e2[2] * q[2]) * inv
        return k if 0 <= k <= 1 else None
