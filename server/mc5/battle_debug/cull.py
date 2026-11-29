"""Mode `cull [seconds]`: every N s (default 15) the server kills a random living bot (as killed by another bot): `32` + `39` to the
clients, respawn 5 s later. For watching many deaths and lives of the bots (respawn, rooms, killcam) without fighting."""
import random
import time

from .base import DebugMode


class Cull(DebugMode):
    name = "cull"

    def __init__(self, *a):
        super().__init__(*a)
        self.period = float(self.args[0]) if self.args else 15.0
        self.last = 0.0

    def pulse(self, server):
        from ..udpgame import BOT_WEAPON
        bots = [b for b in (server.match or {}).get("bots") or [] if b.alive]
        fighting = any(p.live and p.round >= 2 for p in server.peers.values())   # only after the round start
        if not bots or not fighting or time.time() - self.last < self.period:
            return
        self.last = time.time()
        b = random.choice(bots)
        killer = next((o.idx for o in (server.match or {}).get("bots") if o is not b), b.idx)
        b.hurt(1000)
        b.respawn_at = time.time() + 5
        msg = server.death(b.idx, killer, 3, b.entity_state()[:6], BOT_WEAPON, b.deaths, False)
        for p in server.peers.values():
            if p.live:
                server.send(p, msg[0], msg[1:], reliable=True)
        self.log("udp: cull: BOT_%d killed (life %d) at (%d, %d, %d)" % (b.idx + 1, b.life, b.x, b.y, b.z))
