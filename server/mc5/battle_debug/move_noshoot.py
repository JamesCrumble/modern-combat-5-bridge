"""Mod `move_noshoot`: bots walk and fight as usual but never shoot (their shots are dropped)."""
from .base import DebugMode


class MoveNoShoot(DebugMode):
    name = "move_noshoot"

    def step(self, bot, opts):
        opts["shoot"] = False
