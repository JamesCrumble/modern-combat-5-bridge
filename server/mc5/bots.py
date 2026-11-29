"""Bots of a battle: waypoint bots, the classic scheme of shooter bots.

- Navigation graph. The map geometry is not available, so walkable space is learned from where players walked (the recorded match on
  the same map; later also players of our matches). The client loses the model of a remote player that moves through geometry or
  jumps (its parts are culled with stale data: head, weapon or the whole body vanish, the name plate stays), so a bot may only move
  where a player really moved:
  * nodes are real positions of players (thinned to ~0.4 m along each track);
  * an edge is a piece of a track: two consecutive kept positions of one player, taken < 0.25 s apart at a speed a player can run
    (lags and respawns cut the track). It goes the way the player went; the way back only where the climb is gentle (stairs, slopes):
    a drop a player jumped down is not climbed back (bots on roofs);
  * joints between tracks: positions of two tracks closer than ~0.3 m on the same height (both ways);
  * the core is the largest strongly connected part: a bot can always come back from any of its nodes; also kept are the entries,
    places a player only came down from (upper floors with spawn points): a bot spawned there walks down into the core the way the
    players did and never goes back. Patrol targets are core nodes.
- Path finding: A* over the graph. A bot walks only along edges: a new route starts at the node it is walking to, after a respawn it
  first walks from its spawn point to the nearest node of the graph.
- Brain: a finite state machine per bot: PATROL (walk to a random standing node) -> ENGAGE (an enemy is near: turn to him, close in to
  the fight distance, fire bursts; the hit chance falls with the distance); dead -> respawn at a spawn point (udpgame).
- Spawn points: the map's own points, by id (server-data ah/spawns.json: [id, x, y, z, yaw]). The id goes to the client in the item `33`
  (and in the `20` copy of a long `1e`) and the client puts the player there: a bot must stand where its point is. `pick_spawn` takes the
  point farthest from the enemies out of a few random ones. Without a table: the places where recorded players appeared, id 0.
Entity state (11 bytes after `22 00 idx`, decoded from the recording): x, y, z u16 BE — each axis spans the map's box, so its scale is
its own (Streets: 375, 626 and 806 units per metre, origin 32112, 22600, 8517 = the placeholder state of a player not in the map;
fitted against the client's own GetPlayerPosition), then 24 bits little-endian (bytes 6-8; the client's parser 0xad0b60 and 0xac4360):
yaw = top 13 bits * 360 / 8191 degrees (= direction in metres + 268: it points at the target of every recorded hit), pitch = low 11 bits
* 120 / 2047 - 60 degrees (level = 1023: `ff x3` in bytes 6-7, as players send right after a spawn), then u8 (byte 9), u8 flags.
Directions and speeds are taken in metres (in raw units they are skewed by the axis scales). The flags must agree with the movement, as a
player's do (recorded): 0x02 sprint — only forward (looking the way he runs), 6.0 m/s; 0x00 walk — any way while looking elsewhere
(strafe), 3.4-3.9 m/s; 0x04 crouch, 1.25 m/s; 0x08 aiming, 2.2 m/s; 0x01 in the air (falls from upper floors). A remote model is animated and moved by the client from
the look and the flags (assumed, checking): with a "sprint" sideways (looking at an enemy) the model was drawn off the real place (the
shadow and name plate right, the model and its shots elsewhere, through walls). So a bot sprints only on patrol, looking ahead, and walks
in a fight.
"""
import heapq
import math
import random
import time

UNSPAWNED = (32111, 22600, 8516)   # position of a player not in the map yet (recorded placeholder 7d6f 5848 2144)
STEP = 0.4            # m between kept positions of a track
GAP_MS = 250          # positions further apart in time are not joined (lag)
MAX_SPEED = 12.0      # m/s a player can move (sprint 6, falls faster); faster = respawn / teleport
CLIMB = 0.05, 0.8     # the way back of an edge exists when its rise <= 0.05 m + 0.8 * horizontal length (stairs, slopes)
JOIN = 0.3            # m: positions of different tracks this close (and on the same height) are joined
JOIN_DZ = 0.05        # m
LEVEL_DZ = 0.04       # m: a "standing" node: its track was level here (not in the air of a jump)
LEVEL = 800           # z band of a floor (an enemy on about the same floor)
SCALE = (375.0, 626.2, 806.1)   # map units per metre along x, y, z (Streets)
RUN = 6.0             # sprint, m/s (recorded flag 02: median 6.0)
WALK = 3.5            # walk / strafe in a fight, m/s (recorded flag 00: median 3.4, p75 3.9)
ENGAGE = 20.0         # m: an enemy closer than this (and on about the same floor) is engaged
FIGHT = 9.0           # m: keep about this distance in a fight
REPLAN = 0.5          # s between route updates towards a moving enemy
SPAWN_NEAR = 0.75     # m: a bot uses only the spawn points this close to the graph
SPAWN_QUIET = 0.35    # s after its `33` a bot sends no state (recorded: a player's first state ~0.33 s after; the client puts him at the point ~0.36 s)
SPAWN_HOLD = 1.0      # s a bot stands at its spawn point before it moves (the client has put the character there by then)
YAW_OFFSET = 270.0   # recorded hits: the yaw is 1-3 degrees right of the target direction + 268


def metres(dx: float, dy: float, dz: float = 0.0) -> float:
    return math.sqrt((dx / SCALE[0]) ** 2 + (dy / SCALE[1]) ** 2 + (dz / SCALE[2]) ** 2)


def yaw_of(dx: float, dy: float) -> float:
    """Look direction (degrees, as the client has it) from a move / aim in map units (the angle is taken in metres)."""
    return (math.degrees(math.atan2(dy / SCALE[1], dx / SCALE[0])) + YAW_OFFSET) % 360


def yaw_byte(dx: float, dy: float) -> int:
    return int(yaw_of(dx, dy) * 256 / 360) & 0xFF


def look(yaw: float, pitch: float = 0.0) -> bytes:
    """Bytes 6-8 of a state: 24 bits little-endian = yaw (13 bits, 0..360) << 11 | pitch (11 bits, -60..60)."""
    y13 = int(round((yaw % 360) / 360 * 8191)) & 0x1FFF
    p11 = max(0, min(2047, int(round((pitch + 60) / 120 * 2047 - 0.5))))   # level: 1023, as recorded (ff x3)
    return ((y13 << 11) | p11).to_bytes(3, "little")


def decode(state: bytes):
    return int.from_bytes(state[0:2], "big"), int.from_bytes(state[2:4], "big"), int.from_bytes(state[4:6], "big")


class NavGraph:
    def __init__(self, tracks):
        """tracks: lists of [ms, state hex] (one list per player)."""
        self.pos, out, level, spawns, air = [], {}, [], [], []

        def add(p, lv, in_air):
            self.pos.append(p)
            level.append(lv and not in_air)
            air.append(in_air)
            out[len(self.pos) - 1] = set()
            return len(self.pos) - 1

        def edge(a, b):
            out[a].add(b)
            pa, pb = self.pos[a], self.pos[b]
            if (pa[2] - pb[2]) / SCALE[2] <= CLIMB[0] + CLIMB[1] * metres(pa[0] - pb[0], pa[1] - pb[1]):
                out[b].add(a)

        for track in tracks:
            for seg, seg_air in self._segments(track):
                kept = [0]
                for i in range(1, len(seg)):
                    a, b = seg[kept[-1]], seg[i]
                    if metres(b[0] - a[0], b[1] - a[1], b[2] - a[2]) >= STEP or i == len(seg) - 1:
                        kept.append(i)
                ids = []
                for k, i in enumerate(kept):
                    lo, hi = seg[kept[max(k - 1, 0)]], seg[kept[min(k + 1, len(kept) - 1)]]
                    lv = abs(seg[i][2] - lo[2]) <= LEVEL_DZ * SCALE[2] and abs(seg[i][2] - hi[2]) <= LEVEL_DZ * SCALE[2]
                    ids.append(add(seg[i], lv, seg_air[i]))
                spawns.append(ids[0])
                for a, b in zip(ids, ids[1:]):
                    edge(a, b)
        # joints between tracks (grid of JOIN-sized cells)
        grid, gx, gy = {}, JOIN * SCALE[0], JOIN * SCALE[1]
        for n, p in enumerate(self.pos):
            grid.setdefault((int(p[0] // gx), int(p[1] // gy)), []).append(n)
        for (cx, cy), ns in grid.items():
            near = [m for dx in (-1, 0, 1) for dy in (-1, 0, 1) for m in grid.get((cx + dx, cy + dy), ())]
            for a in ns:
                pa = self.pos[a]
                for b in near:
                    if b > a and b not in out[a]:
                        pb = self.pos[b]
                        if abs(pa[2] - pb[2]) <= JOIN_DZ * SCALE[2] and metres(pa[0] - pb[0], pa[1] - pb[1]) <= JOIN:
                            out[a].add(b)
                            out[b].add(a)
        core = self._largest_scc(out)
        keep = self._reaching(out, core)
        self.edges = {n: {m for m in out[n] if m in keep} for n in keep}
        self.nodes = sorted(keep)
        self.standing = [n for n in sorted(core) if level[n]] or sorted(core)   # patrol targets: standing core nodes
        self.standing_set = set(self.standing)
        self.air = {n for n in keep if air[n]}   # recorded in the air here (flag 0x01: falls from upper floors)
        self.spawns = [n for n in spawns if n in core and level[n]] or self.standing[:1]
        sgrid = {}
        cgrid = {}
        for n in self.nodes:   # places to start from: every kept standing node (core and entries); goals: core ones
            if not level[n]:
                continue
            p = self.pos[n]
            sgrid.setdefault((p[0] // 1000, p[1] // 1000), []).append(n)
            if n in core:
                cgrid.setdefault((p[0] // 1000, p[1] // 1000), []).append(n)
        self._grid, self._core_grid = sgrid, cgrid

    @staticmethod
    def _segments(track):
        """Pieces of a track without lags and teleports: [([(x, y, z), …], [in the air (flag 0x01), …]), …]."""
        segs, cur, cur_air, prev = [], [], [], None
        for ms, h in track:
            st = bytes.fromhex(h)
            p = decode(st)
            if p == UNSPAWNED:
                continue
            if prev is not None:
                dt = ms - prev[0]
                q = prev[1]
                if dt <= 0 or dt > GAP_MS or metres(p[0] - q[0], p[1] - q[1], p[2] - q[2]) > MAX_SPEED * dt / 1000 + 0.1:
                    if len(cur) > 1:
                        segs.append((cur, cur_air))
                    cur, cur_air = [], []
            if not cur or cur[-1] != p:
                cur.append(p)
                cur_air.append(bool(st[10] & 0x01))
            prev = (ms, p)
        if len(cur) > 1:
            segs.append((cur, cur_air))
        return segs

    @staticmethod
    def _reaching(out, core):
        """core and every node from which the core can be reached (reverse search)."""
        back = {}
        for a, ns in out.items():
            for b in ns:
                back.setdefault(b, []).append(a)
        seen, stack = set(core), list(core)
        while stack:
            for a in back.get(stack.pop(), ()):
                if a not in seen:
                    seen.add(a)
                    stack.append(a)
        return seen

    @staticmethod
    def _largest_scc(out):
        """Largest strongly connected component (iterative Tarjan)."""
        index, low, on, stack, best, counter = {}, {}, set(), [], set(), [0]
        for root in out:
            if root in index:
                continue
            work = [(root, iter(out[root]))]
            index[root] = low[root] = counter[0]
            counter[0] += 1
            stack.append(root)
            on.add(root)
            while work:
                v, it = work[-1]
                for w in it:
                    if w not in index:
                        index[w] = low[w] = counter[0]
                        counter[0] += 1
                        stack.append(w)
                        on.add(w)
                        work.append((w, iter(out[w])))
                        break
                    if w in on:
                        low[v] = min(low[v], index[w])
                else:
                    work.pop()
                    if work:
                        low[work[-1][0]] = min(low[work[-1][0]], low[v])
                    if low[v] == index[v]:
                        comp = set()
                        while True:
                            w = stack.pop()
                            on.discard(w)
                            comp.add(w)
                            if w == v:
                                break
                        if len(comp) > len(best):
                            best = comp
        return best

    def nearest(self, x, y, z, core: bool = False):
        """The standing node nearest to a place, same floor first: any (a place to start from) or a core one (a goal: reachable)."""
        grid = self._core_grid if core else self._grid
        cx, cy = int(x) // 1000, int(y) // 1000
        for r in (1, 3, 8, 64):
            cand = [n for dx in range(-r, r + 1) for dy in range(-r, r + 1) for n in grid.get((cx + dx, cy + dy), ())]
            if cand:
                return min(cand, key=lambda n: metres(self.pos[n][0] - x, self.pos[n][1] - y, (self.pos[n][2] - z) * 4))
        return self.standing[0]

    def dist(self, a, b):
        pa, pb = self.pos[a], self.pos[b]
        return metres(pa[0] - pb[0], pa[1] - pb[1], pa[2] - pb[2])

    def route(self, a, b):
        """A*: list of nodes from a (exclusive) to b along the edges."""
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


def pick_spawn(points, enemies, rnd: random.Random, sample: int = 4):
    """A spawn point [id, x, y, z, yaw] out of `sample` random ones: the farthest from the enemies [(x, y, z)]; None without points."""
    if not points:
        return None
    cand = rnd.sample(points, min(sample, len(points)))
    if not enemies:
        return cand[0]
    return max(cand, key=lambda q: min(metres(q[1] - e[0], q[2] - e[1]) for e in enemies))


class Bot:
    def __init__(self, idx: int, team: int, nav: NavGraph, rnd: random.Random, point=None):
        self.idx, self.team, self.nav, self.rnd = idx, team, nav, rnd
        self.state = "PATROL"
        self.path = []
        self.hp = 100
        self.flags = 0x00
        self.yaw = 0.0
        self.pitch = 0.0
        self.cooldown = 0.0
        self.burst = 0
        self.deaths = 0
        self.life = 1
        self.goal = None
        self.planned = 0.0
        self.sees = None   # (bot, (x, y, z) of an enemy) -> line of sight (server/mc5/rooms.py); None: no check
        self.spawn(point)

    def spawn(self, point=None):
        """At a spawn point [id, x, y, z, yaw] of the map, or (no table) where a recorded player appeared, id 0. The bot first walks
        to the nearest node of the graph (a spawn point is a recorded position, so it is close)."""
        if point is not None:
            self.spawn_id = point[0]
            self.x, self.y, self.z = point[1:4]
            self.yaw = point[4] * 360 / 256
            self.node = self.nav.nearest(self.x, self.y, self.z)
            self.path = [self.node]
        else:
            n = self.rnd.choice(self.nav.spawns)
            self.spawn_id = 0
            self.x, self.y, self.z = self.nav.pos[n]
            self.node = n
            self.path = []
        self.goal = None
        self.state = "PATROL"
        self.hp = 100
        self.alive = True
        self.spawned_at = time.monotonic()

    def _plan(self, goal):
        """A new route to goal that starts where the bot is going now (it never leaves an edge in the middle)."""
        start = self.path[0] if self.path else self.node
        route = self.nav.route(start, goal)
        self.path = ([start] if self.path else []) + route
        self.goal = goal

    def step(self, dt: float, enemies, move: bool = True):
        """enemies: [(index, x, y, z)] of the living opposing players. Returns events: [("shot", target index or None, damage)].
        move=False (experiment): the bot does not walk, only turns to an enemy, aims and fires."""
        events = []
        if not self.alive:
            return events
        if time.monotonic() - self.spawned_at < SPAWN_HOLD:   # stand at the spawn point until the client has put the character there
            self.flags = 0x00
            return events
        if not move:
            self.cooldown -= dt
            target = self._enemy(enemies)
            self.flags = 0x08 if target else 0x00
            if target is not None:
                tidx, tx, ty, tz = target
                d = metres(tx - self.x, ty - self.y)
                self.yaw = yaw_of(tx - self.x, ty - self.y)
                self.pitch = math.degrees(math.atan2((tz - self.z) / SCALE[2], max(d, 0.1)))
                if self.cooldown <= 0:
                    events.append(self._fire(tidx, d))
            return events
        self.cooldown -= dt
        self.planned -= dt
        target = self._enemy(enemies)
        if target is not None:
            self.state = "ENGAGE"
            tidx, tx, ty, tz = target
            d = metres(tx - self.x, ty - self.y)
            if d > FIGHT:
                if self.planned <= 0:
                    self.planned = REPLAN
                    goal = self.nav.nearest(tx, ty, tz, core=True)
                    if goal != self.goal or not self.path:
                        self._plan(goal)
            else:   # fight: finish the edge, stop on the first standing node
                self._stop_at_standing()
            moved = self._walk(dt, WALK, face=False)
            self.yaw = yaw_of(tx - self.x, ty - self.y)
            self.pitch = math.degrees(math.atan2((tz - self.z) / SCALE[2], max(d, 0.1)))   # at the enemy's feet + same eye height
            self.flags = (0x00 if moved else 0x08) | self._in_air()   # walking (strafing) with the gun up / standing and aiming
            if d < ENGAGE and self.cooldown <= 0:
                events.append(self._fire(tidx, d))
            return events
        if self.state == "ENGAGE":
            self.state = "PATROL"
            self._stop_at_standing()
        if not self.path:
            self._plan(self.rnd.choice(self.nav.standing))
        self.pitch = 0.0
        self.flags = (0x02 if self._walk(dt, RUN, face=True) else 0x00) | self._in_air()   # sprint, looking the way it runs
        return events

    def _in_air(self) -> int:
        """0x01 between nodes where the recorded player was in the air (a fall from an upper floor), as players send it."""
        return 0x01 if self.path and (self.path[0] in self.nav.air or self.node in self.nav.air) else 0x00

    def _stop_at_standing(self):
        for i, n in enumerate(self.path):
            if n in self.nav.standing_set:
                self.path = self.path[:i + 1]
                self.goal = None
                return
        # no standing node ahead: keep the route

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
            self.flags = 0x00
            self.path = []
            return True
        return False

    def _enemy(self, enemies):
        """The nearest enemy in range on about the same floor that the bot can see (no shots, no chase through walls)."""
        best, bd = None, ENGAGE
        for e in enemies:
            d = metres(e[1] - self.x, e[2] - self.y)
            if d < bd and abs(e[3] - self.z) < LEVEL * 2 and (self.sees is None or self.sees(self, e[1:4])):
                best, bd = e, d
        return best

    def _walk(self, dt: float, speed: float, face: bool) -> bool:
        """Along the path; True when the bot moved."""
        left = speed * dt   # metres
        moved = bool(self.path)
        while self.path and left > 0:
            nx, ny, nz = self.nav.pos[self.path[0]]
            dx, dy, dz = nx - self.x, ny - self.y, nz - self.z
            d = metres(dx, dy, dz)
            if face and math.hypot(dx, dy) > 1:
                self.yaw = yaw_of(dx, dy)
            if d <= left:
                self.x, self.y, self.z = nx, ny, nz
                self.node = self.path.pop(0)
                left -= d
            else:
                self.x += dx / d * left
                self.y += dy / d * left
                self.z += dz / d * left
                left = 0
        return moved

    def quiet(self) -> bool:
        """No state yet after a spawn (as players: the first one ~0.33 s after the `33`)."""
        return time.monotonic() - self.spawned_at < SPAWN_QUIET

    def entity_state(self) -> bytes:
        if getattr(self, "state_override", None) is not None:   # a debug mode (battle_debug: replay) sends these state bytes as they are
            return self.state_override
        clamp = lambda v: max(0, min(0xFFFF, int(round(v))))
        return (clamp(self.x).to_bytes(2, "big") + clamp(self.y).to_bytes(2, "big") + clamp(self.z).to_bytes(2, "big")
                + look(self.yaw, self.pitch) + bytes([0, self.flags]))
