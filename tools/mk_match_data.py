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


def main():
    trace, dst = sys.argv[1], sys.argv[2]
    os.makedirs(dst, exist_ok=True)
    frames = controller_frames(trace)
    match_data = next(p for t, p in frames if t == 0x2F)
    match_state = next(p for t, p in frames if t == 0x38 and len(p) > 1000)
    own = remote = None
    combat, tracks = {}, {}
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
                if it[0] == 0x22 and ms and (r["dir"] == "s2c" or it[2] == OWN):
                    tracks.setdefault(str(it[2]), []).append((r["t"], it[3:].hex()))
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
    print("written to %s: %s" % (dst, ", ".join(sorted(os.listdir(dst)))))


if __name__ == "__main__":
    main()
