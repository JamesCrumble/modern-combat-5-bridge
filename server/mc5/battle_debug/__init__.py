"""Debug modes of the battle server: experiments and tools for testing the bots and the battle, off unless asked for.

Switch: the file `battle_debug` next to the server state (on the phone `files/serverdata/battle_debug`), one mode per line `<name> [argument]`,
`#` starts a comment. It is read once, when the controller announces a match (BattleServer.expect): changes count from the next match.
Without the file (or with no names in it) no mode is loaded and the server runs none of their code.

| name           | what it does                                                                                     |
|----------------|--------------------------------------------------------------------------------------------------|
| still          | bots stand at their spawn points, do not shoot                                                   |
| still_shoot    | bots stand, turn to enemies and shoot                                                            |
| move_noshoot   | bots walk as usual, never shoot                                                                  |
| replay         | every bot plays a recorded player's track byte for byte (deaths and respawns as recorded)        |
| lineup         | bots stand in a row in front of the player; bot 1 is killed 10 s after the round start           |
| cull [seconds] | the server kills a random bot every N s (default 15), respawn 5 s later                          |
| probe          | once a second asks the client where it has each bot (CustomAction GetPlayerPosition) -> log      |
| custom_action  | lines of the file `udp_cmd` (next to the state) go to the client as CustomAction `7a`, answers -> log |

Hooks (server/mc5/udpgame.py calls them only through DebugModes): control (a mod drives the bots this tick), step (how a bot steps: move,
shoot, skip), pulse (every PULSE), on_message (client items, e.g. `7b`), free_positions (bots are off the navigation graph).
Docs: documentation/development.md, "Отладочные режимы боя".
"""
import os

from .base import DebugMode  # noqa: F401 -- the base class of a new mode
from .still import Still
from .still_shoot import StillShoot
from .move_noshoot import MoveNoShoot
from .replay import Replay
from .lineup import Lineup
from .cull import Cull
from .probe import Probe
from .custom_action import CustomAction

__all__ = ["DebugMode", "DebugModes", "REGISTRY", "load"]
REGISTRY = {m.name: m for m in (Still, StillShoot, MoveNoShoot, Replay, Lineup, Cull, Probe, CustomAction)}
FILE = "battle_debug"


class DebugModes:
    """The debug modes of one match (empty: every hook is a no-op)."""

    def __init__(self, mods=()):
        self.mods = list(mods)

    def __bool__(self):
        return bool(self.mods)

    def names(self):
        return [m.name for m in self.mods]

    def get(self, name):
        return next((m for m in self.mods if m.name == name), None)

    @property
    def free_positions(self) -> bool:
        return any(m.free_positions for m in self.mods)

    def control(self, server, now, humans) -> bool:
        return any(m.control(server, now, humans) for m in self.mods)

    def step(self, bot) -> dict:
        opts = {"skip": False, "move": True, "shoot": True}
        for m in self.mods:
            m.step(bot, opts)
        return opts

    def pulse(self, server):
        for m in self.mods:
            m.pulse(server)

    def on_message(self, server, peer, t, p) -> bool:
        return any(m.on_message(server, peer, t, p) for m in self.mods)


def load(state_dir: str, log) -> DebugModes:
    """The modes named in `<state_dir>/battle_debug` (none when the file is missing)."""
    path = os.path.join(state_dir, FILE)
    try:
        lines = open(path).read().splitlines()
    except OSError:
        return DebugModes()
    mods = []
    for line in lines:
        words = line.split("#", 1)[0].split()
        if not words:
            continue
        cls = REGISTRY.get(words[0])
        if cls is None:
            log("udp: battle_debug: unknown mode %r (known: %s)" % (words[0], ", ".join(sorted(REGISTRY))))
            continue
        mods.append(cls(state_dir, words[1:], log))
    if mods:
        log("udp: battle_debug on: %s" % ", ".join(m.name for m in mods))
    return DebugModes(mods)
