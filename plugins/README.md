# VEDA plugins

Drop a `.py` file here to add a skill, then restart VEDA. Files starting with `_` are ignored.
Plugins are your own code and run with your rights: only add files you wrote or have read.

```python
import random

def roll(sides: int = 6) -> str:
    return f"You rolled a {random.randint(1, int(sides))}."

TOOLS = [{
    "name": "roll_dice",                       # lowercase letters, digits, underscores
    "description": "Roll a dice.",             # the language model reads this
    "func": roll,                              # returns text, or (text, data)
    "params": {"sides": (int, 6, "number of sides")},   # (type, default or ... if required, help text)
    "triggers": [r"\broll (a )?(dice|die)\b"], # optional: runs instantly without the language model
}]
```

Say "list plugins" to see what loaded and what was skipped (and why).
See `_example_dice.py` for a working copy (rename it to `dice.py` to enable it).
