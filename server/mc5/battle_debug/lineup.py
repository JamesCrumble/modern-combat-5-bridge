"""Mode `lineup` (was `bot_test`): every bot stands still in a row ~4-8 m in front of the player, facing him, and does not shoot; 10 s
after the round start bot 1 is killed by the server, 5 s later it respawns. Screenshots then show which bots the client draws in each
phase; positions and lives go to the log once a second. The bots are moved every tick (teleports), so it says nothing about walking."""
import math

from .. import bots as botlib
from .base import DebugMode


class Lineup(DebugMode):
    name = "lineup"
    free_positions = True

    def __init__(self, *a):
        super().__init__(*a)
        self.killed = False
        self.logged = 0.0

    def control(self, server, now, humans) -> bool:
        from ..udpgame import BOT_WEAPON
        m = server.match or {}
        peer = next((p for p in server.peers.values() if p.live and p.state), None)
        if peer is None:
            return True
        px, py, pz = botlib.decode(peer.state)
        a = math.radians(peer.state[8] * 360 / 256 - botlib.YAW_OFFSET)   # the player's view direction
        for k, b in enumerate(m["bots"]):
            if not b.alive:
                if now >= getattr(b, "respawn_at", 0):
                    server.bot_respawn(b)
                    self.log("udp: lineup: BOT_%d respawned at point %08x, life %d" % (b.idx + 1, b.spawn_id, b.life))
                continue
            d, side = 1600 + 700 * k, (k - 1) * 600
            b.x = px + d * math.cos(a) - side * math.sin(a)
            b.y = py + d * math.sin(a) + side * math.cos(a)
            b.z = pz
            b.yaw = botlib.yaw_of(px - b.x, py - b.y)
            b.flags = 0
        t = now - (getattr(peer, "round_at", None) or now + 1e9)
        b0 = m["bots"][0]
        if t >= 10 and not self.killed:
            self.killed = True
            b0.hurt(1000)
            b0.respawn_at = now + 5
            msg = server.death(b0.idx, m["bots"][1].idx if len(m["bots"]) > 1 else b0.idx, 3, b0.entity_state()[:6], BOT_WEAPON, b0.deaths, False)
            for p in server.peers.values():
                if p.live:
                    server.send(p, msg[0], msg[1:], reliable=True)
            self.log("udp: lineup: BOT_1 killed by the server")
        if now - self.logged >= 1:
            self.logged = now
            self.log("udp: lineup: player (%d, %d, %d) dir %d; " % (px, py, pz, math.degrees(a) % 360) + "; ".join(
                "BOT_%d team %d life %d %s (%d, %d, %d)" % (b.idx + 1, b.team, b.life, "alive" if b.alive else "dead", b.x, b.y, b.z)
                for b in m["bots"]))
        return True
