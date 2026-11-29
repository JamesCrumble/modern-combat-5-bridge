"""Battle UDP server (documentation/protocol.md "Мультиплеер"; step M1 of documentation/roadmap.md): the transport only.

What the recording (`trace_full1`, `udp:55926`) shows and this server repeats as behaviour:
- a datagram is a chain of messages: u32 BE length (counts itself) + 9 header bytes + u8 type + payload;
- header: h0 = 1 for a reliable message (resent until acknowledged), h1 = its sequence number (an unreliable message carries the
  next number instead), h2..h3 = u16 last reliable number received from the peer, h4..h5 = u16 mask of the received ones
  (bit i = number ack - i), h6..h8 = 0;
- handshake: the client sends `01` (4 bytes, always 0a c2 52 78) until the server answers `02` (match settings, echo of those 4 bytes,
  version 03 21, server host name in 36 bytes); then the client sends `03` (reliable: name, credential, fed_id);
- the server pulses `15` (empty) about 5 times a second and every ~3 s pings with `13` (u32 number, u32 last round trip ms) plus `14`;
  the client echoes `13` with the same number.
Then the match: start `17`, clock sync, entities `1e`, snapshots `29` at 15 Hz, round start, hits, deaths and respawns
(documentation/protocol.md "Мультиплеер"); the bots are server/mc5/bots.py. Every message except `15` and the server's `29` is logged
to `udp_frames.jsonl` next to the state, as the AH frames are.
"""
import asyncio
import json
import os
import random
import struct

from . import bots as botlib
from . import rooms as roomlib
from . import collision as collib
from . import battle_debug
import time

SNAPSHOT = 0.066     # `29` period in a match (recorded 15 Hz)
PULSE = 0.2          # `15` period (recorded ~0.2-0.23 s)
PING = 3.0           # `13` + `14` period (recorded ~3 s)
RESEND = 1.2         # reliable resend period (recorded ~1.2 s)
IDLE = 30.0          # forget a client after this long without a datagram

T_HELLO, T_WELCOME, T_JOIN, T_PING, T_PING_INFO, T_PULSE = 0x01, 0x02, 0x03, 0x13, 0x14, 0x15
# match start (recorded): owner Start `06` (or a joiner's ready `07`) -> reliable `17` (match parameters: the client loads the map)
# -> client reliable `18` (loaded) -> 16 rounds `0c n` / `0d n + u32 client ms` -> reliable `0e` (u32, i32 clock offset) + `19` -> client `1b` -> `1e` ...
T_START, T_READY, T_LOAD, T_LOADED, T_SYNC, T_SYNC_ANS, T_CLOCK, T_19, T_GO = 0x06, 0x07, 0x17, 0x18, 0x0C, 0x0D, 0x0E, 0x19, 0x1B
T_ENTITY, T_SNAPSHOT, T_SPAWN = 0x1E, 0x29, 0x20
SYNC_ROUNDS = 16
BOT_WEAPON = bytes.fromhex("c9e03920")   # weapon id of a recorded player (Pili), used for the bots' shots
ROUND_START_MS = 0x6166   # the countdown in the long `1e` template (`1f 02 00006166 ffffffff`) ends at this match ms
EYE, CHEST = 1.6, 1.2   # m above the feet: where a bot looks from and aims at (line of sight through the rooms of the map)
VERSION = b"\x03\x21"
# Match settings block of `02` as recorded (custom Team Battle). Its fields are not decoded yet: the same block opens the room
# state frame `38` of the controller, and part of it (`00 06 68 a0 00 00 00 32 01 01 01 01 01 01`) is in the client's `0e`.
# `settings()` builds it from the client's `0e`; this is the recorded one, used when no `0e` came.
SETTINGS = bytes.fromhex("01010010000668a0000000320101010101010100ff07ff001f000000000100000000")


def settings(m: bytes) -> bytes:
    """Settings block of `02` / `38` from the client's `0e`. `0e`: u8 mode, u8 max players, 00 00, u8 map, u32 time limit, u32 score limit,
    flags (Team Battle on the phone: 01 10 00 00 0c 00 06 68 a0 00 00 00 32 01 01 01 01 01 01 …). Block: 01, mode, map, max players, time, score
    (recorded custom Team Battle: 01 01 00 10 00 06 68 a0 00 00 00 32); its 22-byte tail is not decoded and stays as recorded."""
    if len(m) < 13:
        return SETTINGS
    return bytes([1, m[0], m[4], m[1]]) + m[5:13] + SETTINGS[12:]


MODES = {"teambattle": 1, "duel": 7}   # `0e` mode byte of the quick matches seen on the phone (Team Battle, Duel)


def settings_from_room(room: dict):
    """Settings block for a lobby room (its `0e` is of another form: recorded custom `0e` = 00 00 00 00 47 …). Known modes only;
    time and score limit as in the recording (7 min, 50). None = use the `0e`."""
    mode = MODES.get(str(room.get("_game_mode", "")).lower())
    if mode is None:
        return None
    m = bytes([mode, min(int(room.get("capacity") or 12), 255), 0, 0, int(room.get("_map_index") or 0) & 0xFF])
    return settings(m + SETTINGS[4:12])


def bots(block: bytes):
    """Bots of a match: duel — one opponent, other modes — three (2 against 2, as the 4 players of the recording).
    MC5_BOTS=<n> overrides. They are room members like players: the client waits for an opponent before it says ready (`07`)."""
    n = int(os.environ.get("MC5_BOTS", "-1"))
    if n < 0:
        n = 1 if block[1:2] == bytes([MODES["duel"]]) else 3
    return [{"name": "BOT_%d" % (i + 1), "credential": bot_identity(i + 1)[0], "fed_id": bot_identity(i + 1)[1], "team": 2 if i % 2 == 0 else 1,
             "killsign": 0, "killsign_color": 0xFFFFFF, "owner": False, "bot": True} for i in range(n)]


def entity(place: int, name: str, credential: str, fed_id: str) -> bytes:
    """`1e` (313 B, reliable): a player of the match. u16 size, 01, place (as in `38`), 01, 00, index (place - 1), ff, name (20 B; the
    client's own record has it empty), 00 00 01 19, 00 00 00 00 ff ff 00 00 00 01, zeros up to 173, u8 length + credential, 00,
    u8 length + "fed_id:<id>", 12 zeros (recorded for us and for STELIOS08; the 601-byte form with a uuid comes later, not decoded)."""
    cred = credential.encode("latin1")
    fed = ("fed_id:" + fed_id).encode("latin1")
    head = bytes([1, place, 1, 0, place - 1, 0xFF]) + name.encode("utf-8")[:19].ljust(20, b"\0") + bytes.fromhex("00000119" "00000000ffff000000010000")
    head = head.ljust(171, b"\0")
    body = head + bytes([len(cred)]) + cred + b"\0" + bytes([len(fed)]) + fed + b"\0" * 12
    return sized(body)


def bot_identity(i: int):
    """Credential and fed_id of bot i, of the same lengths as a player's (the recorded `38[1c]` template has fixed-size fields)."""
    return "anonymous:" + ("Qk9U%02d" % i).ljust(72, "A"), "00000000-0000-1000-8000-%012x" % i


def match_state(template: bytes, players) -> bytes:
    """`38` [`1c`] (recorded 2398 B when joining a running match): u16 size, 1c, 04, …, per player a record: 01, place, 01, 00, index,
    name 20 B, ff ff ff ff, 00 00 01 19 …, u8 length + credential, 00, u8 length + fed_id, state; then the mode block and 0x47 slots.
    For now the recorded one with its three records rewritten (places 1, 2 and 4 = BOT_1, BOT_2 and the player)."""
    import re
    b = bytearray(template)
    creds = [m.start() - 1 for m in re.finditer(rb"anonymous:", template)]
    feds = [m.start() + 7 for m in re.finditer(rb"fed_id:[0-9a-f-]{36}", template)]
    who = [players[0], players[1], players[-1]] if len(players) >= 3 else players
    for (c, f, pl) in zip(creds, feds, who):
        cred = pl["credential"].encode("latin1")
        if len(cred) != b[c] or len(pl.get("fed_id", "")) != 36:
            continue
        b[c + 1:c + 1 + len(cred)] = cred
        b[f:f + 36] = pl["fed_id"].encode("latin1")
        b[c - 171:c - 151] = pl["name"].encode("utf-8")[:19].ljust(20, b"\0")   # the player's own too (empty: the scoreboard showed ",false")
    return bytes(b)


def spawned(template: bytes, req: bytes, credential: str, fed_id: str, ks: bytes) -> bytes:
    """Long `1e` (recorded 595 B, ~0.16 s after the client's `20` = deploy with its loadout): the player's record with the loadout.
    For now the recorded one with credential, fed_id, kill sign + colour (8 B), loadout uuid and the embedded copy of `20` replaced."""
    import re
    b = bytearray(template)
    m = re.search(rb"anonymous:", template)
    c = m.start() - 1
    cred = credential.encode("latin1")
    if len(cred) == b[c]:
        b[c + 1:c + 1 + len(cred)] = cred
    f = re.search(rb"fed_id:[0-9a-f-]{36}", template).start() + 7
    if len(fed_id) == 36:
        b[f:f + 36] = fed_id.encode("latin1")
    old_uuid = re.search(rb"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", template).group(0)
    new_uuid = re.search(rb"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", req)
    out = bytes(b)
    if new_uuid:
        out = out.replace(old_uuid, new_uuid.group(0))
    if len(ks) == 8:
        out = out.replace(bytes.fromhex("14f49bb600c2212b"), ks)
    i = out.find(b"\x20\x00\xd3\x00")   # embedded copy of the request: type 20 + its payload
    if i >= 0 and len(req) == 210:
        out = out[:i + 1] + req + out[i + 1 + 210:]
    return out


FIXED = {0x22: 14, 0x29: 5, 0xB0: 4, 0xB1: 4, 0xC3: 5, 0xC4: 5, 0x37: 4, 0x36: 12, 0x50: 7, 0x30: 5, 0x3A: 2, 0x0C: 2, 0x0D: 6, 0x13: 9,
         0x78: 4, 0x15: 1, 0x01: 5, 0x17: 17, 0x0E: 9, 0x19: 9, 0x18: 1, 0x1B: 1, 0x11: 1, 0x07: 2, 0x64: 5, 0x12: 4, 0x5C: 7, 0x70: 11,
         0x48: 20, 0xCB: 5, 0xBB: 5, 0x2F: 10, 0x1F: 10, 0x33: 9}
SIZED = {0x2B, 0x40, 0x2E, 0x32, 0x1E, 0x02, 0x03, 0x20, 0x68, 0x2C, 0x45, 0x5B, 0xB2, 0x34, 0x14, 0x21, 0x39}


def items(b: bytes):
    """A message is a stream of items (type + body); the length counts the type byte: fixed per type, or u16 BE after the type
    (checked on all 5631 recorded messages)."""
    o, out = 0, []
    while o < len(b):
        t = b[o]
        n = FIXED.get(t) or (int.from_bytes(b[o + 1:o + 3], "big") if t in SIZED else 0)
        if n <= 0 or o + n > len(b):
            raise ValueError("item %02x at %d" % (t, o))
        out.append(b[o:o + n])
        o += n
    return out


def spawned_as(long_1e: bytes, place: int, name: str, team: int = None) -> bytes:
    """The long `1e` of another player: items 1e (header 01, place, 01, 00, index, ff, name 20 B), 21 (u16 index at 3), 20 (copy of the
    deploy request, u16 index at 3), bb, 33 (u16 index at 1, life number), 1f (match phase). The template's index 3 becomes the bot's."""
    idx = place - 1
    out = b""
    for it in items(b"\x1e" + long_1e):
        it = bytearray(it)
        if it[0] == 0x1E:
            it[3:9] = bytes([1, place, 1, 0, idx, 0xFF])
            it[9:29] = name.encode("utf-8")[:19].ljust(20, b"\0")
            if team is not None:
                it[41] = team         # team: byte 12 after the name (recorded 02/02/01 for Pili/STELIOS08/L a a a g)
        elif it[0] in (0x21, 0x20):
            it[3:5] = idx.to_bytes(2, "big")
            if it[0] == 0x20 and team is not None:
                it[11] = team         # the same team byte in the deploy copy
        elif it[0] == 0x33:
            it[1:3] = idx.to_bytes(2, "big")
        out += bytes(it)
    return out[1:]


def with_spawn(long_1e: bytes, spawn_id: int) -> bytes:
    """The spawn point of a long `1e`: u32 at 15 of its `20` copy (the client sends zeros there, the server fills it in) and u32 at 3 of
    its `33`; recorded: the same id in both (`0008dad1` for us, `0008da5a` for Pili), and the client puts the player at that point."""
    out = b""
    for it in items(b"\x1e" + long_1e):
        it = bytearray(it)
        if it[0] == 0x20 and len(it) >= 19:
            it[15:19] = spawn_id.to_bytes(4, "big")
        elif it[0] == 0x33:
            it[3:7] = spawn_id.to_bytes(4, "big")
        out += bytes(it)
    return out[1:]


def life(idx: int, spawn_id: int, n: int) -> bytes:
    """`33`: u16 index, u32 spawn point id, u16 life number (recorded: one id gives one place for any player, docs/18)."""
    return bytes([0x33]) + idx.to_bytes(2, "big") + (spawn_id & 0xFFFFFFFF).to_bytes(4, "big") + n.to_bytes(2, "big")


def room_state(version: int, block: bytes, players) -> bytes:
    """Payload of controller frame `38` (recorded, 504 B with 4 players): u16 size of the rest, 05, u16 same size, u32 room version, 21,
    settings block (first 33 B), u8 count, then per player: name (20 B, zero padded), u8 length + credential, u8 team, u8 place (from 1),
    u32 kill sign, u32 kill sign colour (as in the Anubis room list), u8 owner, u8 01."""
    body = b""
    for i, pl in enumerate(players):
        cred = pl["credential"].encode("latin1")
        body += pl["name"].encode("utf-8")[:19].ljust(20, b"\0") + bytes([len(cred)]) + cred
        body += bytes([pl.get("team", 0), i + 1]) + struct.pack(">II", pl.get("killsign", 0), pl.get("killsign_color", 0))
        body += bytes([1 if pl.get("owner") else 0, 1])
    rest = struct.pack(">I", version) + b"\x21" + block[:33] + bytes([len(players)]) + body   # `38` carries 33 bytes of the block, `02` 34
    n = len(rest) + 3
    return struct.pack(">H", n) + b"\x05" + struct.pack(">H", n) + rest


def split(data: bytes):
    """[(header9, type, payload)] of one datagram; ValueError when the chain does not close exactly (tools/udp_decode.py)."""
    out, o = [], 0
    while o < len(data):
        n = int.from_bytes(data[o:o + 4], "big")
        if n < 14 or o + n > len(data):
            raise ValueError("bad length %d at %d of %d" % (n, o, len(data)))
        body = data[o + 4:o + n]
        out.append((body[:9], body[9], body[10:]))
        o += n
    return out


def message(header: bytes, t: int, payload: bytes = b"") -> bytes:
    return struct.pack(">I", 4 + 9 + 1 + len(payload)) + header + bytes([t]) + payload


def sized(body: bytes) -> bytes:
    """Most server messages open with u16 = 1 + payload length (the type byte counted): `02` 00 4f, `14` 00 04, `1e` 01 3a."""
    return struct.pack(">H", len(body) + 3) + body


class Peer:
    """One client of the battle server, by address."""

    def __init__(self, addr):
        self.addr = addr
        self.seen = time.time()
        self.hello = None            # 4 bytes of `01` (constant 0a c2 52 78), echoed in `02`
        self.player = None           # parsed `03`
        self.next_seq = 0            # our next reliable number
        self.unacked = {}            # our reliable number -> [datagram, last sent]
        self.got = set()             # reliable numbers received from the client
        self.top = -1                # highest of them
        self.ping_seq = 0x39         # recorded first ping number
        self.ping_sent = {}          # number -> time
        self.rtt = 0
        self.last_ping = 0.0
        self.started = False        # `17` sent
        self.answered = set()
        self.state = None
        self.acks = []              # [item bytes, snapshots left]: answers to the client's `c3`/`b0` items (c4/b1, 3 snapshots)
        self.clock0 = None          # match clock zero (end of the clock sync)
        self.live = False           # `1b` came: entities sent, snapshots run
        self.live_at = None
        self.round = 1              # life number; 2 after the round start
        self.hp = 100               # health of the player (the server keeps it: `2e` damage, `30` health)
        self.alive = True
        self.hurt_at = 0.0
        self.shots = []             # `2b` items of the bots for the next snapshot
        self.rooms_sent = {}        # bot index -> (room, life, quiet) last told by `50` (server/mc5/rooms.py)
        self.sync_ms = []           # client clocks of the `0d` answers

    # header fields we send: what we received from the client
    def ack_fields(self) -> bytes:
        if self.top < 0:
            return b"\0\0\0\0"
        mask = 0
        for i in range(32):
            if ((self.top - i) & 0xFFFF) in self.got:
                mask |= 1 << i
        return struct.pack("<HI", self.top & 0xFFFF, mask)

    def header(self, reliable: bool, seq: int = 0) -> bytes:
        """h0 reliable flag, h1..h2 u16 LE own number (unreliable: the next one), h3..h4 u16 LE last reliable number received,
        h5..h8 u32 LE mask (bit i = number ack - i received). Checked on all 5631 recorded messages."""
        if self.top < 0:
            return bytes([1 if reliable else 0]) + struct.pack("<H", (seq if reliable else self.next_seq) & 0xFFFF) + b"\0" * 6
        return bytes([1 if reliable else 0]) + struct.pack("<H", (seq if reliable else self.next_seq) & 0xFFFF) + self.ack_fields()


class BattleServer(asyncio.DatagramProtocol):
    def __init__(self, state_path: str, log):
        self.log = log
        self.frames_path = os.path.join(os.path.dirname(state_path), "udp_frames.jsonl")
        self.state_dir = os.path.dirname(state_path)
        self.debug = battle_debug.DebugModes()   # debug modes of the match (file `battle_debug`, server/mc5/battle_debug); none by default
        self.peers = {}
        self.transport = None
        self.match = None            # settings of the last `0e` our controller received (one local match at a time)
        self.task = None

    # ------------------------------------------------------------------ setup
    async def serve(self, host: str, port: int):
        loop = asyncio.get_event_loop()
        await loop.create_datagram_endpoint(lambda: self, local_addr=(host, port))
        self.port = port
        self.task = asyncio.ensure_future(self.tick())
        self.snap_task = asyncio.ensure_future(self.snapshots())
        return self

    def connection_made(self, transport):
        self.transport = transport

    def expect(self, fed_id: str, m: bytes, conn=None, block: bytes = None, spawn_tpl: bytes = None, paths=None, remote_tpl: bytes = None,
               combat=None, spawns=None, rooms=None):
        """Called by the controller on `0e`: the client is about to come here; `conn` gets the room state when he joins.
        spawns: {map index: [[id, x, y, z, yaw], …]} (server-data ah/spawns.json); the match uses those of its map.
        rooms: {map index: rooms, portals, seeds} (server-data ah/rooms.json, server/mc5/rooms.py): the room of each bot for item `50`."""
        block = block or settings(m)
        self.match = {"fed_id": fed_id, "0e": m, "block": block, "spawn_tpl": spawn_tpl, "remote_tpl": remote_tpl, "combat": combat or {},
                      "paths": paths or {}, "spawns": (spawns or {}).get(str(block[2]), []), "conn": conn, "t": time.time(),
                      "rooms": (rooms or {}).get(str(block[2]))}
        self.debug = battle_debug.load(self.state_dir, self.log)
        self.log("udp: match expected for %s, 0e %s" % (fed_id, m.hex()))

    # ------------------------------------------------------------------ io
    def record(self, peer, d: str, header: bytes, t: int, payload: bytes):
        with open(self.frames_path, "a") as f:
            f.write(json.dumps({"t": round(time.time(), 3), "peer": "%s:%d" % peer.addr[:2], "dir": d, "h": header.hex(),
                                "type": "%02x" % t, "len": len(payload), "hex": payload.hex()}) + "\n")

    def send(self, peer: Peer, t: int, payload: bytes = b"", reliable: bool = False):
        seq = 0
        if reliable:
            seq = peer.next_seq
            peer.next_seq = (peer.next_seq + 1) & 0xFFFF
        h = peer.header(reliable, seq)
        dg = message(h, t, payload)
        if reliable:
            peer.unacked[seq] = [dg, time.time()]
        if t not in (T_PULSE, T_SNAPSHOT):
            self.record(peer, "s2c", h, t, payload)
        self.transport.sendto(dg, peer.addr)

    def datagram_received(self, data: bytes, addr):
        peer = self.peers.get(addr)
        if peer is None:
            peer = self.peers[addr] = Peer(addr)
            self.log("udp: new client %s:%d" % addr[:2])
        peer.seen = time.time()
        try:
            msgs = split(data)
        except ValueError as e:
            self.log("udp: %s:%d bad datagram (%s): %s" % (addr[0], addr[1], e, data[:64].hex()))
            return
        for h, t, p in msgs:
            self.acked_by_client(peer, h)
            if h[0] == 1:
                seq = h[1] | h[2] << 8
                fresh = seq not in peer.got
                peer.got.add(seq)
                if peer.top < 0 or ((seq - peer.top) & 0xFFFF) < 0x8000:
                    peer.top = seq
                    peer.got = {g for g in peer.got if ((peer.top - g) & 0xFFFF) < 64}
                if not fresh:
                    continue          # a resend of what we already handled
            self.record(peer, "c2s", h, t, p)
            self.on_message(peer, t, p)

    def acked_by_client(self, peer: Peer, h: bytes):
        """h3..h4 u16 LE = the last of our reliable numbers the client got, h5..h8 u32 LE = mask below it."""
        if not peer.unacked:
            return
        top, mask = struct.unpack("<HI", h[3:9])
        for i in range(32):
            if mask & (1 << i):
                peer.unacked.pop((top - i) & 0xFFFF, None)

    # ------------------------------------------------------------------ messages
    def on_message(self, peer: Peer, t: int, p: bytes):
        if t == T_HELLO:
            peer.hello = p[:4]
            return self.welcome(peer)
        if t == T_JOIN:
            peer.player = parse_join(p)
            peer.last_ping = time.time()   # recorded: the first ping ~3 s after the join
            conn = (self.match or {}).get("conn")
            if conn is not None and self.match.get("fed_id") == peer.player.get("fed_id"):
                self.match["players"] = conn.on_udp_join(peer.player, self.match["block"])   # recorded: `38` ~0.5 s after the UDP start
            return self.log("udp: %s:%d joined: %s" % (peer.addr[0], peer.addr[1], json.dumps(peer.player)))
        if t == T_PING:
            n = struct.unpack(">I", p[:4])[0] if len(p) >= 4 else -1
            sent = peer.ping_sent.pop(n, None)
            if sent:
                peer.rtt = int((time.time() - sent) * 1000)
            return
        if t == T_PULSE:
            return
        if t == T_SNAPSHOT:
            return self.client_snapshot(peer, p)
        if t in (T_START, T_READY):
            return self.start(peer, t)
        if t == T_LOADED:
            self.log("udp: %s:%d map loaded, clock sync" % peer.addr[:2])
            peer.sync_ms = []
            return self.send(peer, T_SYNC, b"\x00")
        if t == T_SYNC_ANS and len(p) >= 5:
            return self.sync(peer, p[0], struct.unpack(">I", p[1:5])[0])
        if t == T_GO:
            return self.go(peer)
        if t == T_SPAWN:
            return self.spawn(peer, p)
        if t == 0x68 and peer.live:
            return self.on_hit(peer, p)
        if t == 0x64 and peer.live:
            return self.on_respawn(peer)
        if t == 0xB2 and peer.live:
            return self.states(peer)
        if self.debug and self.debug.on_message(self, peer, t, p):
            return
        if t == 0x50 and len(p) >= 6:
            return self.on_room(peer, p)
        if t == 0x47 and len(p) >= 19:
            return self.on_support(peer, p)
        self.log("udp: %s:%d <- %02x len %d %s" % (peer.addr[0], peer.addr[1], t, len(p), p[:48].hex()))

    def start(self, peer: Peer, t: int):
        """`17`: 00 00 03, max players, mode, map, u32 time, u32 score limit, 00 00 (recorded: 00 00 03 10 01 00 00 06 68 a0 00 00 00 32 00 00)."""
        if peer.started:
            return
        peer.started = True
        b = (self.match or {}).get("block") or SETTINGS
        self.log("udp: %s:%d start (%02x): `17`" % (peer.addr[0], peer.addr[1], t))
        self.send(peer, T_LOAD, b"\x00\x00\x03" + bytes([b[3], b[1], b[2]]) + b[4:12] + b"\x00\x00", reliable=True)

    def sync(self, peer: Peer, n: int, client_ms: int):
        """Clock sync rounds; after the last: `0e` (u32 half round trip?, i32 server ms - client ms; recorded 00 00 00 b3 ff fe b0 72) and
        `19` (recorded 00 00 06 70 0c 77 95 47: not decoded — u32 ms of the match and u32 seed are guesses)."""
        peer.sync_ms.append(client_ms)
        if n + 1 < SYNC_ROUNDS:
            return self.send(peer, T_SYNC, bytes([n + 1]))
        peer.clock0 = time.time() - 0.1   # recorded: the match clock is ~100 ms at the end of the sync
        now = self.clock(peer)
        offset = now - client_ms
        self.log("udp: %s:%d clock sync done, offset %d ms" % (peer.addr[0], peer.addr[1], offset))
        self.send(peer, T_CLOCK, struct.pack(">Ii", max(peer.rtt // 2, 0), offset), reliable=True)
        self.send(peer, T_19, struct.pack(">II", now & 0xFFFFFFFF, random.getrandbits(32)), reliable=True)

    def clock(self, peer: Peer) -> int:
        return int((time.time() - (peer.clock0 or time.time())) * 1000)

    def go(self, peer: Peer):
        """`1b`: the client is in the map. Recorded: its own `1e` (empty name), then the others' as they come, and snapshots `29`."""
        if peer.live:
            return
        peer.live = True
        peer.live_at = time.time()
        if not (self.match or {}).get("bots"):
            self.make_bots()
        players = (self.match or {}).get("players") or []
        conn = (self.match or {}).get("conn")
        if conn is not None:
            conn.send_match_state(players)   # recorded: `38[1c]` on the controller together with the UDP `1e`
        self.log("udp: %s:%d ready to fight: `1e` for %d players, snapshots on" % (peer.addr[0], peer.addr[1], len(players)))
        for i, pl in enumerate(players):
            own = not pl.get("bot")
            if own:   # recorded: the own short `1e` here; the others (already in the match) in the long form
                self.send(peer, T_ENTITY, entity(i + 1, "", pl["credential"], pl.get("fed_id") or ""), reliable=True)
        tpl = (self.match or {}).get("spawn_tpl")
        remote = (self.match or {}).get("remote_tpl") or tpl   # another player's long `1e` (model, gear) — recorded Pili
        if remote is not None:
            for i, pl in enumerate(players):
                if pl.get("bot"):   # bots as players already in the match: long `1e` (template: recorded, with the bot's identity)
                    long_1e = spawned(remote, b"", pl["credential"], pl["fed_id"], b"\0" * 8)
                    bot = self.bot(i)
                    long_1e = spawned_as(long_1e, i + 1, pl["name"], pl.get("team", 2))
                    self.send(peer, T_ENTITY, with_spawn(long_1e, bot.spawn_id if bot else 0), reliable=True)

    def spawn(self, peer: Peer, req: bytes):
        tpl = (self.match or {}).get("spawn_tpl")
        if tpl is None or peer.player is None:
            return self.log("udp: deploy request, no ah/entity_spawn.bin")
        tail = bytes.fromhex(peer.player.get("raw_tail") or "")
        sid = self.spawn_point(peer)
        self.log("udp: %s:%d deploy (`20`): long `1e`, spawn point %08x" % (peer.addr[0], peer.addr[1], sid))
        out = spawned(tpl, req, peer.player["credential"], peer.player["fed_id"], tail[1:9])
        self.send(peer, T_ENTITY, with_spawn(out, sid), reliable=True)

    def states(self, peer: Peer):
        """`b2` from the client (00 06 01 03 03, every ~10 s) -> recorded answer: u16 size, u8 count, per player index + 03."""
        players = (self.match or {}).get("players") or []
        body = bytes([len(players)]) + b"".join(bytes([i, 3]) for i in range(len(players)))
        self.send(peer, 0xB2, sized(body), reliable=True)

    def round_start(self, peer: Peer):
        """Recorded at the end of the countdown: one reliable message `1f 03 00006166 ffffffff` (phase 3 = fight) + `33 00 idx u32 00 02`
        for every player (life 2: everybody respawns)."""
        peer.round = 2
        peer.round_at = time.time()
        players = (self.match or {}).get("players") or []
        for b in (self.match or {}).get("bots") or []:
            b.spawn(self.pick_spawn(b.idx))
            b.life = 2
            self.log("udp: BOT_%d life 2 at point %08x (%d, %d, %d)" % (b.idx + 1, b.spawn_id, b.x, b.y, b.z))
        me = self.own_index(peer)
        out = bytes.fromhex("1f0300006166ffffffff")
        for i in range(len(players)):
            b = self.bot(i)
            out += life(i, b.spawn_id if b else (self.spawn_point(peer) if i == me else 0), 2)
        self.send(peer, out[0], out[1:], reliable=True)
        self.log("udp: %s:%d round start (phase 3, lives 2)" % peer.addr[:2])

    def think(self, dt: float):
        m = self.match or {}
        if not m.get("bots"):
            return
        now = time.time()
        humans = [(p, decode_team(m, p)) for p in self.peers.values() if p.live and p.state and p.round >= 2]
        if self.debug and self.debug.control(self, now, humans):   # a debug mode drives the bots (replay, lineup)
            return
        for b in m["bots"]:
            if not b.alive and now >= getattr(b, "respawn_at", 0):
                self.bot_respawn(b)
            opts = self.debug.step(b) if self.debug else None   # debug modes: still, still_shoot, move_noshoot
            if opts and opts["skip"]:
                continue
            enemies = [(self.own_index(p),) + botlib.decode(p.state) for p, team in humans if team != b.team and p.alive]
            try:
                events = b.step(dt, enemies, move=not opts or opts["move"]) if humans else []
                if opts and not opts["shoot"]:
                    events = []
            except Exception as e:   # a bot must never stop the snapshots
                self.log("udp: bot %d: %r" % (b.idx, e))
                continue
            for kind, target, damage in events:
                for p, _ in humans:
                    p.shots.append(bytes([0x2B]) + (15).to_bytes(2, "big") + b.idx.to_bytes(2, "big") + BOT_WEAPON + b"\0\0"
                                   + struct.pack(">I", self.clock(p) & 0xFFFFFFFF))
                    if target is not None and target == self.own_index(p):
                        self.hurt_player(p, b, damage)
        for p, _ in humans:   # health comes back after 4 s without damage (recorded `30 idx 00 hp`, +2..3 every 264 ms)
            if p.alive and p.hp < 100 and now - p.hurt_at > 4 and now - getattr(p, "regen_at", 0) > 0.264:
                p.regen_at = now
                p.hp = min(100, p.hp + 3)
                self.send(p, 0x30, self.own_index(p).to_bytes(2, "big") + bytes([0, p.hp]), reliable=True)

    def own_index(self, peer: Peer) -> int:
        players = (self.match or {}).get("players") or []
        fed = (peer.player or {}).get("fed_id")
        for i, pl in enumerate(players):
            if not pl.get("bot") and pl.get("fed_id") == fed:
                return i
        return len(players) - 1

    def combat(self, key: str, idx: int) -> bytes:
        """Recorded item (server-data ah/combat.json: other_/self_ 40, 21, 39) with the player index replaced (u16 at 3)."""
        it = bytearray(bytes.fromhex(((self.match or {}).get("combat") or {}).get(key, "")))
        if len(it) >= 5:
            it[3:5] = idx.to_bytes(2, "big")
        return bytes(it)

    def death(self, victim: int, killer: int, zone: int, pos: bytes, weapon: bytes, deaths: int, own: bool) -> bytes:
        """`32 0015 victim killer 01 02 00 zone pos(6) weapon(4)` + `39 0026 victim deaths <victim's gear> ff…` (recorded)."""
        d32 = bytes([0x32]) + (0x15).to_bytes(2, "big") + victim.to_bytes(2, "big") + killer.to_bytes(2, "big") + b"\x01\x02"
        d32 += zone.to_bytes(2, "big") + pos[:6].ljust(6, b"\0") + weapon[:4]
        d39 = bytearray(self.combat("self_39" if own else "other_39", victim))
        if len(d39) > 5:
            d39[5] = deaths & 0xFF
        return d32 + bytes(d39)

    def on_hit(self, peer: Peer, p: bytes):
        """Client `68` (40 B): u16 size, shooter, target, shooter pos (6), target pos (6), weapon (4), ffffffff, u32 ms, zone, 00 00,
        float 1.0, 0. The server answers `2e` (damage) to the shooter ~170 ms later; a kill: `32` + `39`."""
        if len(p) < 31:
            return
        shooter, target = int.from_bytes(p[2:4], "big"), int.from_bytes(p[4:6], "big")
        tpos, weapon, zone = p[12:18], p[18:22], p[30]
        bot = next((b for b in (self.match or {}).get("bots") or [] if b.idx == target), None)
        if bot is None or not bot.alive:
            return
        damage = 45 if zone == 1 else 25
        dmg = bytes([0x2E]) + (0x16).to_bytes(2, "big") + shooter.to_bytes(2, "big") + target.to_bytes(2, "big") + damage.to_bytes(2, "big")
        dmg += b"\x02" + zone.to_bytes(2, "big") + tpos + weapon
        if bot.hurt(damage):
            bot.respawn_at = time.time() + 5
            self.log("udp: BOT_%d killed by %d" % (bot.idx + 1, shooter))
            msg = dmg + self.death(target, shooter, zone, tpos, weapon, bot.deaths, False)
        else:
            msg = dmg
        self.send(peer, msg[0], msg[1:], reliable=True)

    def hurt_player(self, peer: Peer, bot, damage: int):
        if not peer.alive:
            return
        me = self.own_index(peer)
        peer.hp -= damage
        peer.hurt_at = time.time()
        pos = (peer.state or b"")[:6]
        msg = bytes([0x2E]) + (0x16).to_bytes(2, "big") + bot.idx.to_bytes(2, "big") + me.to_bytes(2, "big") + damage.to_bytes(2, "big")
        msg += b"\x02\x00\x03" + pos.ljust(6, b"\0") + BOT_WEAPON
        if peer.hp <= 0:
            peer.alive = False
            peer.deaths = getattr(peer, "deaths", 0) + 1
            self.log("udp: player killed by BOT_%d" % (bot.idx + 1))
            msg += self.death(me, bot.idx, 3, pos, BOT_WEAPON, peer.deaths, True)
        self.send(peer, msg[0], msg[1:], reliable=True)

    def on_respawn(self, peer: Peer):
        """Client `64 00 idx 00 00` (the dead player asks to respawn) -> `40` (gear) + `21` + `33` (next life) ~170 ms later (recorded)."""
        me = self.own_index(peer)
        peer.round += 1
        peer.hp, peer.alive = 100, True
        sid = self.spawn_point(peer)
        msg = self.combat("self_40", me) + self.combat("self_21", me) + life(me, sid, peer.round)
        self.send(peer, msg[0], msg[1:], reliable=True)
        self.log("udp: player respawned (life %d, spawn point %08x)" % (peer.round, sid))

    def bot_sees(self, bot, target) -> bool:
        """Line of sight from a bot's eyes to an enemy's chest, as the client's AI has it (libMC5.so 0x5ccab8): through the rooms of the
        map (portals, server/mc5/rooms.py) and no wall on the way (the level meshes of its physics world, server/mc5/collision.py).
        Kept 0.25 s per bot and target place (the client re-checks every 0.2-0.6 s)."""
        rooms = getattr(self, "rooms", None)
        if rooms is None:
            return True
        now = time.monotonic()
        key = (bot.idx, int(target[0]) // 150, int(target[1]) // 250, int(target[2]) // 300, bot.node)
        cache = self.__dict__.setdefault("sight", {})
        if key in cache and now - cache[key][0] < 0.25:
            return cache[key][1]
        z = botlib.SCALE[2]
        a, b = (bot.x, bot.y, bot.z + EYE * z), (target[0], target[1], target[2] + CHEST * z)
        seen = rooms.sees(a, b, rooms.at_node(bot.node), rooms.at(*target))
        col = getattr(self, "collision", None)
        if seen and col is not None:
            seen = col.hit(rooms.metres(*a), rooms.metres(*b)) is None
        if len(cache) > 4096:
            cache.clear()
        cache[key] = (now, seen)
        return seen

    def sync_rooms(self):
        """`50 00 idx u32 room` to every client in the match whenever a bot is in another room than the client was told (and after
        every spawn of the bot: its `33`). The client draws a character only when its room is seen from the camera through portals and
        never works a remote player's room out itself (libMC5.so: dispatcher case 0x50 -> SetRoom 0x6538c8); in a real match each client
        sends `50` for its own player when he goes through a portal and the server relays it (recorded). Rooms: server/mc5/rooms.py."""
        rooms = getattr(self, "rooms", None)
        if rooms is None:
            return
        free = self.debug.free_positions   # a debug mode keeps the bots off the graph (replay, lineup): room by position
        for b in (self.match or {}).get("bots") or []:
            if not b.alive:
                continue
            room = rooms.at(b.x, b.y, b.z) if free else rooms.at_node(b.node)
            if room != getattr(b, "room", None):
                self.log("udp: BOT_%d room %08x" % (b.idx + 1, room))
                b.room = room
            for p in self.peers.values():
                key = (room, b.life, b.quiet())   # again when the spawn pause ends: the client puts the character at its point then
                if p.live and p.rooms_sent.get(b.idx) != key:
                    p.rooms_sent[b.idx] = key
                    self.send(p, 0x50, b.idx.to_bytes(2, "big") + room.to_bytes(4, "big"), reliable=True)

    def on_support(self, peer, p: bytes):
        """Client `47 00 idx type pos(6) pos(6) u32` (19 B after the type): the player calls in a support earned by kills (killstreak:
        type 07 without a place, 04 with a place and the room). The host checks it and sends `48` with the same body to everyone, the
        caller included: only then the client starts it (libMC5.so dispatcher case 0x48 -> 0x767b28, counter "military_support_used";
        case 0x47 is the host side). Recorded: `48 0002 07 7d6f58482143 7fff7fff7fff ffffffff` for another player."""
        self.log("udp: %s:%d player %d calls support %02x: %s" % (peer.addr[0], peer.addr[1], int.from_bytes(p[0:2], "big"), p[2], p[:19].hex()))
        for o in self.peers.values():
            if o.live:
                self.send(o, 0x48, p[:19], reliable=True)

    def on_room(self, peer, p: bytes):
        """Client `50 00 idx u32 room`: its player went into another room -> relayed to the other clients (recorded)."""
        self.log("udp: %s:%d player %d room %s" % (peer.addr[0], peer.addr[1], int.from_bytes(p[0:2], "big"), p[2:6].hex()))
        for o in self.peers.values():
            if o is not peer and o.live:
                self.send(o, 0x50, p[:6], reliable=True)

    def bot_respawn(self, b):
        b.spawn(self.pick_spawn(b.idx))
        b.life += 1
        self.log("udp: BOT_%d life %d at point %08x (%d, %d, %d)" % (b.idx + 1, b.life, b.spawn_id, b.x, b.y, b.z))
        msg = self.combat("other_40", b.idx) + self.combat("other_21", b.idx) + life(b.idx, b.spawn_id, b.life)
        for p in self.peers.values():
            if p.live:
                self.send(p, msg[0], msg[1:], reliable=True)

    def make_bots(self):
        """Waypoint bots on the navigation graph of the map (built once from the known tracks, server/mc5/bots.py)."""
        m = self.match or {}
        tracks = list((m.get("paths") or {}).values())
        if not tracks:
            return
        if getattr(self, "nav", None) is None:
            self.nav = botlib.NavGraph(tracks)
            self.log("udp: navigation graph: %d nodes, %d spawn points" % (len(self.nav.nodes), len(self.nav.spawns)))
        if m.get("rooms") and getattr(self, "rooms", None) is None:
            self.rooms = roomlib.Rooms(m["rooms"], self.nav)
            self.log("udp: rooms: " + self.rooms.summary())
        if (m.get("rooms") or {}).get("collision") and getattr(self, "collision", None) is None:
            self.collision = collib.Collision(m["rooms"]["collision"])
            self.log("udp: collision: %d triangles" % len(self.collision.tris))
        rnd = self.rnd = random.Random()
        # spawn points of the bots: those next to the graph (a bot must not jump from its point to the graph through a wall)
        m["bot_spawns"] = [q for q in m.get("spawns") or [] if botlib.metres(*(q[1 + k] - self.nav.pos[self.nav.nearest(*q[1:4])][k] for k in range(3))) <= botlib.SPAWN_NEAR]
        self.log("udp: %d of %d spawn points usable by bots" % (len(m["bot_spawns"]), len(m.get("spawns") or [])))
        m["bots"] = []
        for i, pl in enumerate(m.get("players") or []):
            if pl.get("bot"):
                m["bots"].append(botlib.Bot(i, pl.get("team", 2), self.nav, rnd, self.pick_spawn(i)))
                m["bots"][-1].sees = self.bot_sees

    def bot(self, idx: int):
        return next((b for b in (self.match or {}).get("bots") or [] if b.idx == idx), None)

    def pick_spawn(self, idx: int):
        """A spawn point of the match map for player idx, away from the others of the match (bots and players; no team split yet)."""
        m = self.match or {}
        others = [(b.x, b.y, b.z) for b in m.get("bots") or [] if b.idx != idx and b.alive]
        others += [botlib.decode(p.state) for p in self.peers.values() if p.live and p.state and self.own_index(p) != idx]
        points = m.get("spawns") or []
        if any(pl.get("bot") and i == idx for i, pl in enumerate(m.get("players") or [])):   # a bot: points next to the graph
            points = m.get("bot_spawns") or []
        return botlib.pick_spawn(points, others, getattr(self, "rnd", None) or random.Random())

    def spawn_point(self, peer: Peer) -> int:
        """Id of a spawn point for the player's next life (0 when the map has no table)."""
        q = self.pick_spawn(self.own_index(peer))
        return q[0] if q else 0

    def ping_table(self, peer: Peer) -> bytes:
        """`14`: before the match 00 04 00 (empty); in the match (recorded) u16 size, u8 count, per player u8 place + u32 ping ms."""
        players = (self.match or {}).get("players") or []
        if not peer.live or not players:
            return b"\x00\x04\x00"
        body = bytes([len(players)])
        for i, pl in enumerate(players):
            body += bytes([i + 1]) + struct.pack(">I", 40 + 10 * i if pl.get("bot") else max(peer.rtt, 1))
        return sized(body)

    def snapshot(self, peer: Peer):
        """`29` (recorded ~15 Hz): u32 match ms, then 14 bytes per other entity: 22 00 <index> + 11 bytes of state. The first recorded
        snapshots carry 7d 6f 58 48 21 44 ff 03 00 00 00 for players not in the map yet (the map origin, looking level). State layout:
        server/mc5/bots.py, documentation/protocol.md (item `22`). Dead bots and bots just spawned are left out, as in the recording."""
        shots, peer.shots = peer.shots[:4], peer.shots[4:]   # recorded: up to 4 `2b` before the `29`
        items = b"".join(a[0] for a in peer.acks) + b"".join(shots) + bytes([T_SNAPSHOT]) + struct.pack(">I", self.clock(peer) & 0xFFFFFFFF)
        for a in peer.acks:
            a[1] -= 1
        peer.acks = [a for a in peer.acks if a[1] > 0]
        for b in (self.match or {}).get("bots") or []:
            if not b.alive or b.quiet():   # recorded: no state from a death (`32`) to ~0.33 s after the respawn (`40` + `21` + `33`)
                continue
            items += bytes([0x22, 0, b.idx]) + b.entity_state()
        self.send(peer, items[0], items[1:])   # a message is a stream of items; the first item's type is the message type

    def client_snapshot(self, peer: Peer, p: bytes):
        """Client `29`: u32 ms, then items: `b0 00 idx N` (4 B), `c3 00 idx a b` (5 B), `22 00 idx` + 11 B state. The client repeats
        `c3`/`b0` until the server answers them with `c4`/`b1` (same body) in 3 snapshots in a row (recorded)."""
        o, sizes = 4, {0x22: 14, 0xB0: 4, 0xC3: 5}
        while o < len(p) and p[o] in sizes:
            it = p[o:o + sizes[p[o]]]
            if it[0] in (0xB0, 0xC3):
                ans = bytes([it[0] + 1]) + it[1:]
                if all(a[0] != ans for a in peer.acks) and ans not in peer.answered:
                    peer.acks.append([ans, 3])
                    peer.answered.add(ans)
                    self.log("udp: %s:%d item %s -> %s" % (peer.addr[0], peer.addr[1], it.hex(), ans.hex()))
            elif it[0] == 0x22:
                peer.state = it[3:]
            o += len(it)

    def welcome(self, peer: Peer):
        """`02`: echo of the client's 4 bytes, version, match settings (34 bytes), our host name (36 bytes, zero padded)."""
        name = (self.transport.get_extra_info("sockname") or ("127.0.0.1",))[0].encode()[:35]
        body = peer.hello + VERSION + ((self.match or {}).get("block") or SETTINGS) + name.ljust(36, b"\0")
        self.send(peer, T_WELCOME, sized(body))

    # ------------------------------------------------------------------ timers
    async def snapshots(self):
        """`29` every 66 ms (recorded 15 Hz, never more than 135 ms apart) to every client in a match; the bots think at the same rate."""
        last = time.time()
        while True:
            await asyncio.sleep(SNAPSHOT)
            now = time.time()
            self.think(min(now - last, 0.2))
            self.sync_rooms()
            last = now
            for peer in list(self.peers.values()):
                if peer.live and peer.round == 1 and self.clock(peer) >= ROUND_START_MS:
                    self.round_start(peer)
                if peer.live:
                    self.snapshot(peer)

    async def tick(self):
        while True:
            await asyncio.sleep(PULSE)
            now = time.time()
            if self.debug:
                self.debug.pulse(self)   # debug modes: cull, probe, custom_action
            for addr, peer in list(self.peers.items()):
                if now - peer.seen > IDLE:
                    self.log("udp: %s:%d gone (%d s silent)" % (addr[0], addr[1], int(IDLE)))
                    del self.peers[addr]
                    continue
                if peer.player is None:
                    continue          # the handshake is driven by the client's `01`
                for seq, item in list(peer.unacked.items()):
                    if now - item[1] >= RESEND:
                        item[1] = now
                        self.transport.sendto(item[0], peer.addr)
                if now - peer.last_ping >= PING:
                    peer.last_ping = now
                    peer.ping_sent[peer.ping_seq] = now
                    self.send(peer, T_PING, struct.pack(">II", peer.ping_seq, peer.rtt))
                    self.send(peer, T_PING_INFO, self.ping_table(peer))
                    peer.ping_seq += 1
                elif not peer.live:
                    self.send(peer, T_PULSE)


def parse_join(p: bytes) -> dict:
    """`03`: u16 size, name (20 bytes, zero padded), u8 length + credential, u8 length + "+fed_id:<id>", 13 bytes not decoded."""
    out = {"raw_tail": ""}
    try:
        name = p[2:22].split(b"\0", 1)[0].decode("utf-8", "replace")
        n = p[22]
        cred = p[23:23 + n].decode("latin1")
        o = 23 + n
        m = p[o]
        fed = p[o + 1:o + 1 + m].decode("latin1").partition("fed_id:")[2]
        out.update(name=name, credential=cred, fed_id=fed, raw_tail=p[o + 1 + m:].hex())
    except (IndexError, UnicodeDecodeError):
        out["raw"] = p.hex()
    return out


def decode_team(match: dict, peer) -> int:
    """Team of a human player of the match (room state `38`): the room has him with his team (1 for the creator)."""
    fed = (peer.player or {}).get("fed_id")
    for pl in match.get("players") or []:
        if not pl.get("bot") and pl.get("fed_id") == fed:
            return pl.get("team", 1)
    return 1
