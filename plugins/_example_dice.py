"""Example VEDA plugin: rename this file to dice.py (no leading underscore) and restart VEDA to enable it."""

import random


def roll(sides: int = 6) -> str:
    return f"You rolled a {random.randint(1, max(2, int(sides)))}."


TOOLS = [{
    "name": "roll_dice",
    "description": "Roll a dice with a given number of sides.",
    "func": roll,
    "params": {"sides": (int, 6, "number of sides")},
    "triggers": [r"\broll (a |the )?(dice|die)\b"],
}]
