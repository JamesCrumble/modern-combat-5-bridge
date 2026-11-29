"""Mod `still`: bots stand at their spawn points and do not shoot (they still die and respawn)."""
from .base import DebugMode


class Still(DebugMode):
    name = "still"

    def step(self, bot, opts):
        bot.flags = 0
        opts["skip"] = True
