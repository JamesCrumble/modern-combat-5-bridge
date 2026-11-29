"""Mode `replay`: after the round start every bot plays a recorded player's track (bot i: track i of ah/bot_paths.json) with the recorded
state bytes as they are (position, look, pitch, byte 9, flags) at the recorded pace. A gap in the track (> 1 s without states or a jump
> 3 m near a spawn point) is that player's death and respawn: the bot dies (`32` + `39`, killer = itself: the scoreboard counts a suicide)
and respawns (`40` + `21` + `33` with the spawn point nearest to the new place), states again 0.35 s later. No shots.
Used 29.11 to tell the synthesized movement from the rest of the stream (docs: the bots disappeared as well -> rooms, item `50`)."""
import time

from .. import bots as botlib
from .base import DebugMode


class Replay(DebugMode):
    name = "replay"
    free_positions = True

    def control(self, server, now, humans) -> bool:
        from ..udpgame import BOT_WEAPON, life
        m = server.match or {}
        if not humans:
            return True
        for b in m["bots"]:
            if not hasattr(b, "rp"):
                tr = [(ms, bytes.fromhex(h)) for ms, h in (m.get("paths") or {}).get(str(b.idx), [])]
                b.rp = [(ms, st) for ms, st in tr if botlib.decode(st) != botlib.UNSPAWNED]
                b.rp_t0, b.rp_k = now, 0
                if b.rp:   # start as the recording: a respawn at the point nearest to the start of the track (no jump)
                    q = self._nearest(m, botlib.decode(b.rp[0][1]))
                    if b.alive:
                        b.hurt(1000)
                        self._send_all(server, humans, server.death(b.idx, b.idx, 3, b.entity_state()[:6], BOT_WEAPON, b.deaths, False))
                    b.rp_respawn = (q[0] if q else 0, b.rp[0][0] + 1000)
                    b.rp_t0 = now + 1.0   # the track starts 1 s later (dead meanwhile), then 0.35 s without states
                self.log("udp: replay: BOT_%d plays recorded track %d (%d states, %.0f s)" % (
                    b.idx + 1, b.idx, len(b.rp), (b.rp[-1][0] - b.rp[0][0]) / 1000 if b.rp else 0))
            if not b.rp:
                continue
            t = b.rp[0][0] + (now - b.rp_t0) * 1000
            while t >= b.rp[0][0] and b.rp_k + 1 < len(b.rp) and b.rp[b.rp_k + 1][0] <= t:
                ms0, s0 = b.rp[b.rp_k]
                ms1, s1 = b.rp[b.rp_k + 1]
                p0, p1 = botlib.decode(s0), botlib.decode(s1)
                gap = ms1 - ms0 > 1000 or botlib.metres(*(p1[k] - p0[k] for k in range(3))) > 3
                b.rp_k += 1
                q = self._nearest(m, p1)
                if gap and q is not None and botlib.metres(*(q[1 + k] - p1[k] for k in range(3))) > 1:
                    gap = False   # a lag of the recorded player, not a respawn: the recorded client saw this jump too
                if gap and b.alive:   # the recorded player died here and respawned at p1
                    b.hurt(1000)
                    self._send_all(server, humans, server.death(b.idx, b.idx, 3, s0[:6], BOT_WEAPON, b.deaths, False))
                    b.rp_respawn = (q[0] if q else 0, ms1)
                    self.log("udp: replay: BOT_%d died, respawn at point %08x (%.1f m from the recorded place)" % (
                        b.idx + 1, q[0] if q else 0, botlib.metres(*(q[1 + k] - p1[k] for k in range(3))) if q else -1))
            ms, st = b.rp[b.rp_k]
            if not b.alive and getattr(b, "rp_respawn", None) and t >= b.rp_respawn[1] - 350:
                sid, _ = b.rp_respawn
                b.rp_respawn = None
                b.alive, b.hp, b.spawned_at = True, 100, time.monotonic()
                b.spawn_id = sid
                b.life += 1
                self._send_all(server, humans, server.combat("other_40", b.idx) + server.combat("other_21", b.idx) + life(b.idx, sid, b.life))
            if b.alive:
                b.state_override = st
                b.x, b.y, b.z = botlib.decode(st)
        return True

    @staticmethod
    def _nearest(m, p):
        pts = m.get("spawns") or []
        return min(pts, key=lambda q: botlib.metres(*(q[1 + k] - p[k] for k in range(3)))) if pts else None

    @staticmethod
    def _send_all(server, humans, msg):
        for p, _ in humans:
            server.send(p, msg[0], msg[1:], reliable=True)
