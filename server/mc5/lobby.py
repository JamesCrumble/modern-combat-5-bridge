"""Lobby of custom rooms (Multiplayer -> Non-Ranked -> Create / Find match; documentation/protocol.md "Мультиплеер").

Recorded (`trace_full1`, stream `lobby`): Pandora `locate?service=lobby` gives `host:port`; the client opens a plain TCP connection and
speaks JSON lines, as the AH handshake does:
  s2c {"action":"create connection","success":"True","nonce"}       c2s {"access_token","action":"login","killSign","killSignColor","level","username"}
  s2c {"success":true,"action":"login"}
  c2s {"action":"create room", <room attributes _*>, "capacity", "name", "server_type", ...}  s2c {"room_id","lobby_host","lobby_port",...,"success","action"}
  c2s {"action":"get room info","room_id"}                          s2c {"room": {...attributes, members, owner, ...},"success","action"}
  c2s {"action":"launch game","room_id"} / {"action":"join room","room_id"}   s2c {"controller_host","controller_port",...,"success","action"}
  c2s {"action":"leave room","room_id"}                             s2c {"success":true,"action":"leave room"}
The rooms live in this process (`ROOMS`); the Anubis room list (`GET /rooms`) shows the open ones, and the controller is our AH server.
"""
import asyncio
import json
import random
import time
import uuid

from . import tokens

ROOMS = {}   # room id -> room (the recorded "get room info" form)


def open_rooms():
    """Rooms waiting for players, for the Anubis room list (recorded: the same objects as in "get room info")."""
    return [public(r) for r in ROOMS.values() if r.get("_game_state", "lobby") == "lobby" and r["_joinable"] == "true" and not r["full"]]


def end_room(rid: str):
    """The match of a launched room ended (its controller connection closed)."""
    ROOMS.pop(rid, None)


def public(room: dict) -> dict:
    return {k: v for k, v in room.items() if not k.startswith("__")}


class LobbyServer:
    def __init__(self, store, log, cfg: dict):
        self.store, self.log, self.cfg = store, log, cfg   # cfg: ah_host, ah_port, lobby_port (gaia.cfg)
        self.conns = 0

    async def serve(self, host: str, port: int):
        return await asyncio.start_server(self.handle, host, port)

    async def handle(self, reader, writer):
        self.conns += 1
        cid = self.conns
        c = LobbyConn(self, cid, writer)
        self.log("lobby[%d]: connection from %s" % (cid, writer.get_extra_info("peername")))
        c.send({"action": "create connection", "success": "True", "nonce": "%032x" % random.getrandbits(128)})
        try:
            while True:
                line = await reader.readline()
                if not line:
                    break
                line = line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except ValueError:
                    self.log("lobby[%d]: not JSON: %r" % (cid, line[:120]))
                    continue
                c.on_message(msg)
                await writer.drain()
        except ConnectionError as e:
            self.log("lobby[%d]: %s" % (cid, e))
        finally:
            c.close()
            self.log("lobby[%d]: closed" % cid)
            writer.close()

    def controller(self, room: dict) -> dict:
        h, p = self.cfg["ah_host"], self.cfg["ah_port"]
        return {"controller_host": h, "controller_port": p, "controller_tcp_port": p, "controller_http_port": p + 1,
                "controller_https_port": p + 2}


class LobbyConn:
    def __init__(self, srv: LobbyServer, cid: int, writer):
        self.srv, self.cid, self.w = srv, cid, writer
        self.acc = None
        self.member = None
        self.rooms = set()

    def log(self, msg):
        self.srv.log("lobby[%d]: %s" % (self.cid, msg))

    def send(self, obj):
        self.w.write((json.dumps(obj, separators=(",", ":")) + "\n").encode())

    def reply(self, action: str, **kw):
        out = dict(kw)
        out.update(success=True, action=action)
        self.send(out)

    def fail(self, action: str, why: str):
        self.log("%s refused: %s" % (action, why))
        self.send({"success": False, "action": action, "error": why})

    # ------------------------------------------------------------------ messages
    def on_message(self, msg: dict):
        action = msg.get("action", "")
        self.log("<- %s %s" % (action, json.dumps({k: v for k, v in msg.items() if k != "access_token"})[:300]))
        if action == "login":
            return self.on_login(msg)
        if self.acc is None:
            return self.fail(action, "not logged in")
        fn = getattr(self, "on_" + action.replace(" ", "_"), None)
        if fn is None:
            return self.fail(action, "unknown action")
        return fn(msg)

    def on_login(self, msg: dict):
        tok = msg.get("access_token", "")
        info = tokens.parse(tokens.decrypt(tok) or "") or tokens.parse(tok)
        acc = self.srv.store.by_fed_id(info["fed_id"]) if info else None
        if acc is None:
            return self.fail("login", "bad token")
        self.acc = acc
        self.member = {"fed_id": acc["fed_id"], "credential": acc["credential"], "client_id": info["client_id"],
                       "name": msg.get("username", ""), "killSign": str(msg.get("killSign", "0")),
                       "killSignColor": str(msg.get("killSignColor", "0")), "level": str(msg.get("level", "1"))}
        self.reply("login")

    def on_create_room(self, msg: dict):
        rid = str(uuid.uuid1())
        attrs = {k: v for k, v in msg.items() if k.startswith("_")}
        cap = int(msg.get("capacity") or 12)
        lob = {"lobby_host": self.srv.cfg["ah_host"], "lobby_port": self.srv.cfg["lobby_port"]}
        room = dict(attrs)
        room.update({"creator_datacenter": "None", "members": [self.member], "owner": self.member, "name": msg.get("name"), "id": rid,
                     "game_started": False, "full": False, "client_id": self.member["client_id"],
                     "created": time.strftime("%Y-%m-%d %H:%M:%SZ", time.gmtime()), "launch_date": None, "member_count": 1, "pid": None,
                     "server_type": msg.get("server_type", "mp_server"), "team_room": False, "lobby_host": lob["lobby_host"],
                     "lobby_port": lob["lobby_port"], "preferred_region": "default", "lobby_tcp_port": lob["lobby_port"],
                     "lobby_http_port": lob["lobby_port"], "capacity": cap, "available_slots": cap - 1})
        room.setdefault("_joinable", "true")
        ROOMS[rid] = room
        self.srv.store.add_room(rid, self.acc, "mp")   # the controller (AH) checks the room of the handshake
        self.rooms.add(rid)
        self.log("room %s created: %s map %s, %d places" % (rid, room.get("_game_mode"), room.get("_map_index"), cap))
        self.reply("create room", room_id=rid, lobby_host=lob["lobby_host"], lobby_port=lob["lobby_port"],
                   lobby_tcp_port=lob["lobby_port"], lobby_http_port=lob["lobby_port"])

    def on_get_room_info(self, msg: dict):
        room = ROOMS.get(msg.get("room_id", ""))
        if room is None:
            return self.fail("get room info", "unknown room")
        self.reply("get room info", room=public(room))

    def on_join_room(self, msg: dict):
        room = ROOMS.get(msg.get("room_id", ""))
        if room is None:
            return self.fail("join room", "unknown room")
        if all(m["fed_id"] != self.acc["fed_id"] for m in room["members"]):
            if room["full"]:
                return self.fail("join room", "room is full")
            room["members"].append(self.member)
            self.recount(room)
            self.srv.store.add_room(room["id"], self.acc, "mp")
        self.rooms.add(room["id"])
        self.reply("join room", **self.srv.controller(room))

    def on_launch_game(self, msg: dict):
        room = ROOMS.get(msg.get("room_id", ""))
        if room is None:
            return self.fail("launch game", "unknown room")
        room["__launched"] = True   # recorded: a launched custom room stays in the room list (others join it there)
        room["launch_date"] = time.strftime("%Y-%m-%d %H:%M:%SZ", time.gmtime())
        self.reply("launch game", **self.srv.controller(room))

    def on_update_room(self, msg: dict):
        """Seen on the phone after Start: {"_game_state": "ingame", "room_id"}. Room attributes change, success (the real answer is not recorded)."""
        room = ROOMS.get(msg.get("room_id", ""))
        if room is None:
            return self.fail("update room", "unknown room")
        room.update({k: v for k, v in msg.items() if k.startswith("_")})
        self.reply("update room")

    def on_leave_room(self, msg: dict):
        self.leave(msg.get("room_id", ""))
        self.reply("leave room")

    # ------------------------------------------------------------------ helpers
    def recount(self, room: dict):
        room["member_count"] = len(room["members"])
        room["available_slots"] = max(room["capacity"] - room["member_count"], 0)
        room["full"] = room["available_slots"] == 0

    def leave(self, rid: str):
        """Recorded: the client leaves the lobby room right after `launch game` / `join room` and goes to the controller,
        so a started room stays for the match; a room still in the lobby goes away with its last member."""
        self.rooms.discard(rid)
        room = ROOMS.get(rid)
        if room is None or room.get("__launched"):
            return            # the room lives as long as its match (lobby.end_room)
        room["members"] = [m for m in room["members"] if m["fed_id"] != self.acc["fed_id"]]
        if not room["members"]:
            del ROOMS[rid]
            return
        if room["owner"]["fed_id"] == self.acc["fed_id"]:
            room["owner"] = room["members"][0]
        self.recount(room)

    def close(self):
        if self.acc:
            for rid in list(self.rooms):
                self.leave(rid)
