"""Mode `custom_action` (was the file `udp_cmd`): lines `<action> <json params>` of the file `udp_cmd` next to the server state go to every
client in a match as `7a` (CustomAction, found in the client: dispatcher type 0x7a -> parser 0xadafd0 -> handler 0xaffa90 -> registry
0xc1dbe8: SpawnBOT, SetBOTPosition, BOTGoToPosition, KillPlayer, SetPlayerLoadout, GetPlayerPosition, GetMyPlayerPosition, …;
documentation/protocol.md). The file is read and removed every PULSE while the mode is on. A line `tcp:<action> …` goes inside the
controller's `38` frame instead. The client answers `7b` -> log.
Also the CustomAction channel of the other modes: send_action(), answer()."""
import os

import struct

from .base import DebugMode

COMMANDS = "udp_cmd"


def action_body(rid: int, name: str, params: str) -> bytes:
    """`7a` body: u16 request id, u16 length + action name, u16 length + JSON params (a non-empty object of objects), u64 0."""
    return struct.pack(">H", rid) + struct.pack(">H", len(name)) + name.encode() \
        + struct.pack(">H", len(params.encode())) + params.encode() + struct.pack(">Q", 0)


def send_action(server, peer, name: str, params: str) -> int:
    from ..udpgame import sized
    server.cmd_id = getattr(server, "cmd_id", 0) + 1
    server.send(peer, 0x7A, sized(action_body(server.cmd_id, name, params)), reliable=True)
    return server.cmd_id


def answer(p: bytes):
    """`7b` from the client: u16 size, u16 request id, u64, u8, u16 length + text `{ "error" : "NO ERROR" "result" : "…" }` (the client's
    JSON is not valid: the result is quoted without escaping) -> (request id, text) or None."""
    try:
        rid = struct.unpack(">H", p[2:4])[0]
        n = struct.unpack(">H", p[13:15])[0]
        return rid, " ".join(p[15:15 + n].decode("utf-8", "replace").split())
    except struct.error:
        return None


class CustomAction(DebugMode):
    name = "custom_action"

    def pulse(self, server):
        from ..udpgame import sized
        path = os.path.join(self.state_dir, COMMANDS)
        try:
            lines = open(path).read().splitlines()
            os.remove(path)
        except OSError:
            return
        for line in lines:
            name, _, params = line.strip().partition(" ")
            if not name:
                continue
            server.cmd_id = getattr(server, "cmd_id", 0) + 1
            tcp = name.startswith("tcp:")
            body = action_body(server.cmd_id, name[4:] if tcp else name, params)
            conn = (server.match or {}).get("conn")
            if tcp and conn is not None:   # inside the controller's `38` frame, as `38[05]`: u16 size, type, u16 size, body
                from .. import ahproto
                n = len(body) + 3
                conn.send(ahproto.frame(ahproto.S_ROOM, struct.pack(">H", n) + b"\x7a" + struct.pack(">H", n) + body))
            else:
                for p in server.peers.values():
                    if p.live:
                        server.send(p, 0x7A, sized(body), reliable=True)
            self.log("udp: custom action #%d %s %s (%s)" % (server.cmd_id, name, params, "tcp" if tcp else "udp"))

    def on_message(self, server, peer, t, p) -> bool:
        if t != 0x7B:
            return False
        a = answer(p)
        self.log(("udp: custom action #%d answer %s" % a) if a else ("udp: `7b` %s" % p.hex()))
        return True



