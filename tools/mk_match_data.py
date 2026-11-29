#!/usr/bin/env python3
"""Battle reference data for the server (server-data/ah) from the recorded match (documentation/protocol.md "Мультиплеер").

  .venv/bin/python -I tools/mk_match_data.py work/real/trace_full1 server/data/ah

From the match controller stream (TCP) and the battle UDP stream of the recording:
  match_data.bin    `2f` — combat table (weapons, classes, gear), sent as is
  match_state.bin   `38[1c]` — match state, template (players are rewritten by udpgame.match_state)
  entity_spawn.bin  the player's own long `1e` (answer to his deploy `20`), template
  entity_remote.bin another player's long `1e` (with model and gear) — template of the bots
  combat.json       items 40/21/39 (respawn, death) of another player and of the own one, templates
  bot_paths.json    positions of the recorded players over time — source of the navigation graph of the map (server/mc5/bots.py)
  spawns.json       spawn points of the map: {map index: [[id, x, y, z, yaw], …]}. The u32 of an item `33` (and of the `20` copy in a long
                    `1e`) names the spawn point the client puts that player at: the same id gives the same place for different players. Its
                    place is the first state of that player after the `33` that is far from where he was (a remote player's state lags)
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "server"))
from udp_decode import split  # noqa: E402
from mc5.udpgame import items  # noqa: E402

CONTROLLER = "tcp:ip-54-152-242-228-ext:41899"
UDP = "udp:55926"
OWN = 3          # index of the recording player in the match
REMOTE = b"Pili"  # another player whose long `1e` serves as the bots' template
MAP = 0          # Streets
UNSPAWNED = bytes.fromhex("7d6f58482144")   # state of a player not yet in the map (first snapshots)
JUMP = 3000      # a respawn moves a player farther than this (map units, ~7.5 m)


def rows(trace):
    with open(os.path.join(trace, "tcp.jsonl"), encoding="latin1") as f:
        for line in f:
            yield json.loads(line)


def controller_frames(trace):
    buf = b""
    for r in rows(trace):
        if r["kind"] == CONTROLLER and r["dir"] == "s2c" and not r.get("event"):
            buf += bytes.fromhex(r["hex"])
    while buf[:1] == b"{":
        buf = buf[buf.index(b"\n") + 1:]
    out = []
    while len(buf) >= 3:
        n = int.from_bytes(buf[1:3], "big")
        out.append((buf[0], buf[3:n]))
        buf = buf[n:]
    return out


def spawn_points(placed, states):
    """id -> [x, y, z, yaw]: the first state of the player from 0.1 s before his `33` on (the new state may come in the same datagram,
    just before it) that is far from where he was before. The own client's state is exact; a relayed one may be a little late."""
    out = {}
    for t, idx, sid in placed:
        st = states.get(idx, [])
        before = [s for s in st if s[0] < t - 0.1]
        before = before[-1][1] if before else None
        for k, (ts, s) in enumerate(st):
            if ts >= t - 0.1 and (before is None or abs(s[0] - before[0]) + abs(s[1] - before[1]) > JUMP):
                # the height of the floor: a player appears a little in the air and lands within a second at the same place; the client
                # puts the player straight on the floor (checked: our own client lands at these x, y with the lowest z)
                z = min(q[2] for tq, q in st[k:] if tq <= ts + 1.0 and abs(q[0] - s[0]) + abs(q[1] - s[1]) < 150)
                if sid not in out or idx == OWN:
                    out[sid] = [s[0], s[1], z, s[3]]
                break
    return out


def main():
    trace, dst = sys.argv[1], sys.argv[2]
    os.makedirs(dst, exist_ok=True)
    frames = controller_frames(trace)
    match_data = next(p for t, p in frames if t == 0x2F)
    match_state = next(p for t, p in frames if t == 0x38 and len(p) > 1000)
    own = remote = None
    combat, tracks = {}, {}
    placed, states = [], {}   # [(time, index, spawn id)] of the `33` items; index -> [(time, [x, y, z, yaw])]
    for r in rows(trace):
        if r["kind"] != UDP or r.get("event"):
            continue
        for h, t, p in split(bytes.fromhex(r["hex"])):
            its = items(bytes([t]) + p)
            if r["dir"] == "s2c" and t == 0x1E and len(p) > 500:
                if p[6] == OWN and own is None:
                    own = p
                if REMOTE in p[:40] and remote is None:
                    remote = p
            ms = None
            for it in its:
                if r["dir"] == "s2c" and it[0] in (0x40, 0x21, 0x39):
                    idx = int.from_bytes(it[3:5], "big")
                    if idx in (0, OWN):
                        combat.setdefault(("other" if idx == 0 else "self") + "_%02x" % it[0], it.hex())
                if it[0] == 0x29:
                    ms = True
                if r["dir"] == "s2c" and it[0] == 0x33:
                    placed.append((r["t"], int.from_bytes(it[1:3], "big"), int.from_bytes(it[3:7], "big")))
                if it[0] == 0x22 and ms and ((r["dir"] == "s2c") != (it[2] == OWN)) and it[3:9] != UNSPAWNED:
                    st = it[3:]
                    states.setdefault(it[2], []).append((r["t"], [int.from_bytes(st[i:i + 2], "big") for i in (0, 2, 4)] + [st[8]]))
                if it[0] == 0x22 and ms and (r["dir"] == "s2c" or it[2] == OWN):
                    tracks.setdefault(str(it[2]), []).append((r["t"], it[3:].hex()))
    spawns = spawn_points(placed, states)
    paths = {}
    for k, v in tracks.items():
        t0, pts = v[0][0], []
        for t, st in v:
            if not pts or pts[-1][1] != st:
                pts.append([int((t - t0) * 1000), st])
        paths[k] = pts
    for name, blob in (("match_data.bin", match_data), ("match_state.bin", match_state), ("entity_spawn.bin", own), ("entity_remote.bin", remote)):
        with open(os.path.join(dst, name), "wb") as f:
            f.write(blob)
    with open(os.path.join(dst, "combat.json"), "w") as f:
        json.dump(combat, f, indent=1)
    with open(os.path.join(dst, "bot_paths.json"), "w") as f:
        json.dump(paths, f, separators=(",", ":"))
    with open(os.path.join(dst, "spawns.json"), "w") as f:
        json.dump({str(MAP): [[k] + v for k, v in sorted(spawns.items())]}, f)
    print("written to %s: %s" % (dst, ", ".join(sorted(os.listdir(dst)))))


if __name__ == "__main__":
    main()
