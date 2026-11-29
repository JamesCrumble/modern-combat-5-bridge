"""Mod `still_shoot`: bots stand, turn to the enemies in sight and shoot (bots.Bot.step with move=False)."""
from .base import DebugMode


class StillShoot(DebugMode):
    name = "still_shoot"

    def step(self, bot, opts):
        opts["move"] = False
