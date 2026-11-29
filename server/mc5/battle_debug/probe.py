"""Mode `probe`: once a second asks the client (CustomAction `GetPlayerPosition`, mpId = player index) where it has each living bot and
logs ours against the client's (`udp: probe BOT_n ours x y z client x y z`, metres on the client side)."""
import json
import re
import time

from .base import DebugMode
from .custom_action import answer, send_action


class Probe(DebugMode):
    name = "probe"

    def __init__(self, *a):
        super().__init__(*a)
        self.waiting = {}   # request id -> (bot index, our position of the bot when asked)
        self.last = 0.0

    def pulse(self, server):
        if time.time() - self.last < 1.0:
            return
        self.last = time.time()
        for peer in server.peers.values():
            if not peer.live:
                continue
            for b in (server.match or {}).get("bots") or []:
                if b.alive:
                    rid = send_action(server, peer, "GetPlayerPosition", json.dumps({"p": {"mpId": b.idx}}))   # params: object of objects
                    self.waiting[rid] = (b.idx, (int(b.x), int(b.y), int(b.z)))

    def on_message(self, server, peer, t, p) -> bool:
        a = answer(p) if t == 0x7B else None
        if a is None or a[0] not in self.waiting:
            return False
        idx, ours = self.waiting.pop(a[0])
        m = re.search(r'"x": *(-?[\d.]+), *"y" *: *(-?[\d.]+), *"z" *: *(-?[\d.]+)', a[1])
        self.log("udp: probe BOT_%d ours %d %d %d client %s" % ((idx + 1,) + ours + (" ".join(m.groups()) if m else a[1],)))
        return True
