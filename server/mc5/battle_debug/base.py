"""Base class of a debug mode of the battle server (server/mc5/battle_debug/__init__.py)."""


class DebugMode:
    name = ""
    free_positions = False   # the mod puts the bots off the navigation graph (their room is taken from the position, not the node)

    def __init__(self, state_dir: str, args, log):
        self.state_dir, self.args, self.log = state_dir, args, log

    def control(self, server, now, humans) -> bool:
        """True: the mod has driven the bots this tick (the server skips its own bot logic)."""
        return False

    def step(self, bot, opts: dict):
        """Change how a bot steps this tick: opts["skip"] (no step at all), opts["move"], opts["shoot"]."""

    def pulse(self, server):
        """Called every PULSE (server/mc5/udpgame.py)."""

    def on_message(self, server, peer, t: int, p: bytes) -> bool:
        """A client item; True when the mod has handled it."""
        return False
