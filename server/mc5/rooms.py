"""Rooms of the battle map: which room a bot is in, so the server can tell the clients (item `50`, documentation/protocol.md).

The client draws a character only when its room is seen from the camera's room through portals; a remote player's room comes only from
the server (`50 00 idx u32 room`, relayed from his own client in a real match), the client never tracks it from the positions. A bot
left in a wrong room is drawn only when that room is seen: invisible while it walks, back when the camera looks into the old room.

Data (server-data ah/rooms.json, tools/mk_rooms.py): per map the rooms with their portals (four corners in scene metres, the room on the
other side) and seeds (a position in map units and its room, from the recorded `50`). The nodes of the bot graph get a room by a walk
from the seeds along the edges: an edge whose segment goes through a portal of the current room leads to the room behind it (the test
of the client, libMC5.so 0x80aac8: the ends on different sides of the portal plane and the crossing point inside the quad).
"""
import collections

from . import bots as botlib


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


class Portal:
    def __init__(self, corners, to):
        self.c = [tuple(p) for p in corners]
        self.to = to
        self.n = _cross(_sub(self.c[1], self.c[0]), _sub(self.c[2], self.c[0]))
        self.d = -_dot(self.n, self.c[0])

    def crossed(self, a, b) -> bool:
        sa, sb = _dot(self.n, a) + self.d, _dot(self.n, b) + self.d
        if (sa > 0) == (sb > 0) or sa == sb:
            return False
        t = sa / (sa - sb)
        p = (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t)
        sign = 0
        for i in range(4):   # inside the convex quad: on the same side of all its edges
            s = _dot(self.n, _cross(_sub(self.c[(i + 1) % 4], self.c[i]), _sub(p, self.c[i])))
            if s != 0:
                if sign and (s > 0) != (sign > 0):
                    return False
                sign = s
        return True


class Rooms:
    def __init__(self, data: dict, nav):
        self.origin = data["origin"]
        self.scale = data["scale"]
        self.glob = int(data["global"], 16)
        self.portals = {int(r, 16): [Portal(p["corners"], int(p["to"], 16)) for p in ps if p["enabled"]]
                        for r, ps in data["rooms"].items()}
        self.nav = nav
        self.node_room, self.conflicts = self._label(data.get("seeds") or [])

    def metres(self, x, y, z):
        return tuple((v - o) / s for v, o, s in zip((x, y, z), self.origin, self.scale))

    def through(self, room: int, a, b) -> int:
        """The room after a move from a to b (map units) that starts in room."""
        ma, mb = self.metres(*a), self.metres(*b)
        for p in self.portals.get(room, ()):
            if p.crossed(ma, mb):
                return p.to
        return room

    def _label(self, seeds):
        nav = self.nav
        room, queue, conflicts = {}, collections.deque(), 0
        for x, y, z, r in seeds:
            n = nav.nearest(x, y, z)
            if n is not None and botlib.metres(*(nav.pos[n][k] - (x, y, z)[k] for k in range(3))) < 1.5:
                if n in room and room[n] != int(r, 16):
                    conflicts += 1
                room.setdefault(n, int(r, 16))
                queue.append(n)
        back = collections.defaultdict(set)
        for n, out in nav.edges.items():
            for m in out:
                back[m].add(n)
        while queue:
            n = queue.popleft()
            for m in set(nav.edges.get(n, ())) | back[n]:
                r = self.through(room[n], nav.pos[n], nav.pos[m])
                if m not in room:
                    room[m] = r
                    queue.append(m)
                elif room[m] != r:
                    conflicts += 1
        return room, conflicts

    def sees(self, a, b, room_a: int = None, room_b: int = None) -> bool:
        """Line of sight as the client's own AI has it (libMC5.so 0x5ccab8 -> 0x80ac08): from the room of a, the segment a-b has to
        go through portals (each crossed by the whole segment, never back to the room it came from) into the room of b. In the same
        room it is clear (the client then only casts a ray in its physics world, which holds the characters, not the walls)."""
        ra = self.at(*a) if room_a is None else room_a
        rb = self.at(*b) if room_b is None else room_b
        ma, mb = self.metres(*a), self.metres(*b)
        cur, prev = ra, None
        for _ in range(16):
            if cur == rb:
                return True
            nxt = next((p.to for p in self.portals.get(cur, ()) if p.to != prev and p.crossed(ma, mb)), None)
            if nxt is None:
                return False
            prev, cur = cur, nxt
        return False

    def at_node(self, n) -> int:
        return self.node_room.get(n, self.glob)

    def at(self, x, y, z) -> int:
        """Room of a position: the room of the nearest node of the graph."""
        n = self.nav.nearest(x, y, z)
        return self.at_node(n) if n is not None else self.glob

    def summary(self) -> str:
        c = collections.Counter(self.node_room.values())
        return "%d of %d nodes in rooms (%s), %d conflicts" % (len(self.node_room), len(self.nav.pos), ", ".join(
            "%08x: %d" % kv for kv in sorted(c.items())), self.conflicts)
