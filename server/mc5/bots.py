"""Bots of a battle: waypoint bots, the classic scheme of shooter bots.

- Navigation graph: the map geometry is not available, so walkable space is learned from where players walked: positions (from the
  recorded match on the same map and, later, from players of our matches) are clustered into cells of ~1.5 m (nodes); consecutive
  positions of one player that fall into different cells give an edge. Jumps of more than ~10 m are respawns: their targets are the
  spawn points. Only the largest connected part is kept. The positions are a map of walkable places, the bots do not replay them.
- Path finding: A* over the graph.
- Brain: a finite state machine per bot: PATROL (walk to a random node) -> ENGAGE (an enemy is near: turn to him, close in to the fight
  distance, fire bursts; the hit chance falls with the distance) ; dead -> respawn at a spawn point (udpgame).
Entity state (11 bytes after `22 00 idx`, decoded from the recording): x, y, z u16 BE (map units, ~2.5 mm), u16 pitch (13 bits) + 3,
u8 yaw (yaw degrees = movement direction + 266, 256 steps), u8 0, u8 flags (0x02 running, 0x04 crouching, 0x08 standing / aiming).
"""
import heapq
import math
import random

CELL = 600            # ~1.5 m
LEVEL = 800           # z band of a floor
TELEPORT = 4000       # a jump larger than this between close samples is a respawn
EDGE = 1200           # ~3 m: longer steps between samples are not edges (lag, jumps)
EDGE_DZ = 400         # nor steps with a big height change
RUN = 3000.0          # map units per second when running (recorded 2800-3900)
WALK = 1100.0
ENGAGE = 8000         # ~20 m: an enemy closer than this (and on about the same floor) is engaged
FIGHT = 3500          # keep about this distance in a fight
YAW_OFFSET = 266.0
PITCH_LEVEL = 0x0003


def yaw_byte(dx: float, dy: float) -> int:
    return int(((math.degrees(math.atan2(dy, dx)) + YAW_OFFSET) % 360) * 256 / 360) & 0xFF


def decode(state: bytes):
    return int.from_bytes(state[0:2], "big"), int.from_bytes(state[2:4], "big"), int.from_bytes(state[4:6], "big")


class NavGraph:
    def __init__(self, tracks):
        """tracks: lists of [ms, state hex] (one list per player)."""
        cells, edges, spawns, samples = {}, {}, [], {}
        for track in tracks:
            prev = None
            for i, (ms, h) in enumerate(track):
                x, y, z = decode(bytes.fromhex(h))
                c = (x // CELL, y // CELL, z // LEVEL)
                acc = cells.setdefault(c, [0, 0, 0, 0])
                acc[0] += x; acc[1] += y; acc[2] += z; acc[3] += 1
                if prev is None:
                    spawns.append(c)
                else:
                    pms, px, py, pc, pz = prev
                    if math.hypot(x - px, y - py) > TELEPORT:
                        spawns.append(c)          # a respawn
                    elif pc != c and math.hypot(x - px, y - py) < EDGE and abs(z - pz) < EDGE_DZ:
                        edges.setdefault(pc, set()).add(c)
                        edges.setdefault(c, set()).add(pc)
                prev = (ms, x, y, c, z)
                samples.setdefault(c, []).append((x, y, z))
        # a node is a real place where a player stood: the sample nearest to the mean of its cell (a mean can fall into a wall)
        self.pos = {}
        for c, a in cells.items():
            mx, my, mz = a[0] / a[3], a[1] / a[3], a[2] / a[3]
            self.pos[c] = min(samples[c], key=lambda q: (q[0] - mx) ** 2 + (q[1] - my) ** 2 + (q[2] - mz) ** 2)
        keep = self._largest(edges)
        self.edges = {c: {n for n in ns if n in keep} for c, ns in edges.items() if c in keep}
        self.nodes = sorted(keep)
        self.spawns = [c for c in spawns if c in keep] or self.nodes[:1]

    @staticmethod
    def _largest(edges):
        seen, best = set(), set()
        for start in edges:
            if start in seen:
                continue
            comp, stack = set(), [start]
            while stack:
                c = stack.pop()
                if c in comp:
                    continue
                comp.add(c)
                stack.extend(edges.get(c, ()))
            seen |= comp
            if len(comp) > len(best):
                best = comp
        return best

    def nearest(self, x, y, z):
        return min(self.nodes, key=lambda c: (self.pos[c][0] - x) ** 2 + (self.pos[c][1] - y) ** 2 + ((self.pos[c][2] - z) * 2) ** 2)

    def dist(self, a, b):
        pa, pb = self.pos[a], self.pos[b]
        return math.hypot(pa[0] - pb[0], pa[1] - pb[1]) + abs(pa[2] - pb[2])

    def route(self, a, b):
        """A*: list of nodes from a (exclusive) to b."""
        if a == b:
            return []
        frontier, came, cost = [(0.0, a)], {a: None}, {a: 0.0}
        while frontier:
            _, c = heapq.heappop(frontier)
            if c == b:
                break
            for n in self.edges.get(c, ()):
                g = cost[c] + self.dist(c, n)
                if g < cost.get(n, 1e18):
                    cost[n], came[n] = g, c
                    heapq.heappush(frontier, (g + self.dist(n, b), n))
        if b not in came:
            return []
        out, c = [], b
        while c != a:
            out.append(c)
            c = came[c]
        return out[::-1]


class Bot:
    def __init__(self, idx: int, team: int, nav: NavGraph, rnd: random.Random):
        self.idx, self.team, self.nav, self.rnd = idx, team, nav, rnd
        self.state = "PATROL"
        self.path = []
        self.hp = 100
        self.flags = 0x08
        self.yaw = 0
        self.cooldown = 0.0
        self.burst = 0
        self.deaths = 0
        self.life = 1
        self.spawn()

    def spawn(self):
        c = self.rnd.choice(self.nav.spawns)
        self.x, self.y, self.z = self.nav.pos[c]
        self.node = c
        self.path = []
        self.state = "PATROL"
        self.hp = 100
        self.alive = True

    def step(self, dt: float, enemies):
        """enemies: [(index, x, y, z)] of the living opposing players. Returns events: [("shot", target index or None, damage)]."""
        events = []
        if not self.alive:
            return events
        self.cooldown -= dt
        target = self._enemy(enemies)
        if target is not None:
            self.state = "ENGAGE"
            tidx, tx, ty, tz = target
            d = math.hypot(tx - self.x, ty - self.y)
            self.yaw = yaw_byte(tx - self.x, ty - self.y)
            if d > FIGHT:
                goal = self.nav.nearest(tx, ty, tz)
                if not self.path or self.path[-1] != goal:
                    self.path = self.nav.route(self.node, goal)
                self._walk(dt, RUN, face=False)
            else:
                self.path = []
                self.flags = 0x08
            if d < ENGAGE and self.cooldown <= 0:
                events.append(self._fire(tidx, d))
            return events
        self.state = "PATROL"
        if not self.path:
            self.path = self.nav.route(self.node, self.rnd.choice(self.nav.nodes))
        self._walk(dt, RUN, face=True)
        return events

    def _fire(self, tidx, d):
        """Bursts of 4 shots 0.12 s apart, then a pause; the hit chance falls with the distance."""
        self.burst += 1
        self.cooldown = 0.12 if self.burst % 4 else 0.9 + self.rnd.random() * 0.6
        hit = self.rnd.random() < max(0.08, 0.45 - d / ENGAGE * 0.35)
        return ("shot", tidx if hit else None, self.rnd.randint(9, 16))

    def hurt(self, damage: int) -> bool:
        """True when this damage kills the bot."""
        if not self.alive:
            return False
        self.hp -= damage
        if self.hp <= 0:
            self.alive = False
            self.deaths += 1
            self.flags = 0x08
            self.path = []
            return True
        return False

    def _enemy(self, enemies):
        best, bd = None, ENGAGE
        for e in enemies:
            d = math.hypot(e[1] - self.x, e[2] - self.y)
            if d < bd and abs(e[3] - self.z) < LEVEL * 2:
                best, bd = e, d
        return best

    def _walk(self, dt: float, speed: float, face: bool):
        left = speed * dt
        while self.path and left > 0:
            nx, ny, nz = self.nav.pos[self.path[0]]
            dx, dy = nx - self.x, ny - self.y
            d = math.hypot(dx, dy)
            if face and d > 1:
                self.yaw = yaw_byte(dx, dy)
            if d <= left:
                self.x, self.y, self.z = nx, ny, nz
                self.node = self.path.pop(0)
                left -= d
            else:
                self.x += dx / d * left
                self.y += dy / d * left
                self.z += (nz - self.z) * (left / d)
                left = 0
        self.flags = 0x02 if self.path else 0x08

    def entity_state(self) -> bytes:
        clamp = lambda v: max(0, min(0xFFFF, int(v)))
        return (clamp(self.x).to_bytes(2, "big") + clamp(self.y).to_bytes(2, "big") + clamp(self.z).to_bytes(2, "big")
                + PITCH_LEVEL.to_bytes(2, "big") + bytes([self.yaw, 0, self.flags]))
