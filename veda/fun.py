"""The friend side of VEDA: jokes, words of wisdom and pep talks, instant and offline, never repeating until the list
has been used up. Also switching between the JARVIS style and the buddy style by voice."""

from __future__ import annotations

import json
import random
import re
from collections.abc import Callable

from veda import db, persona

JOKES = [
    "Why do programmers prefer dark mode? Because light attracts bugs.",
    "A SQL query walks into a bar, walks up to two tables and asks: can I join you?",
    "There are ten kinds of people in the world: those who understand binary, and those who don't.",
    "Why did the AI go to therapy? Too many hidden layers, and nobody to talk to.",
    "My neural network and I broke up. It said I wasn't giving it enough data.",
    "I would tell you a UDP joke, but you might not get it.",
    "A programmer's partner says: get a loaf of bread, and if they have eggs, get a dozen. He comes back with twelve "
    "loaves of bread.",
    "Debugging is like being the detective in a crime movie where you are also the murderer.",
    "It works on my machine, said every developer, shortly before shipping the machine.",
    "Why do Java developers wear glasses? Because they don't C sharp.",
    "Your C drive is so full, it asked me for a gap year.",
    "My to-do list and I have a lot in common. Both are long, and neither is getting shorter.",
    "Why did the developer go broke? He used up all his cache.",
    "I'm reading a book about anti-gravity. It's impossible to put down.",
    "Why don't scientists trust atoms? Because they make up everything.",
    "I used to hate facial hair, but then it grew on me.",
    "What do you call a fake noodle? An impasta.",
    "Why did the scarecrow win an award? He was outstanding in his field.",
    "Parallel lines have so much in common. It's a shame they'll never meet.",
    "Why did the maths book look so sad? It had too many problems.",
    "I'm on a seafood diet. I see food, and I eat it.",
    "Time flies like an arrow. Fruit flies like a banana.",
    "Exam tip: the answer is always on the page you didn't revise.",
    "In India, the only thing faster than the internet is the family group forwarding good morning pictures.",
    "I asked the gym instructor to teach me the splits. He asked how flexible I was. I said, I can't do Tuesdays.",
    "Why was the computer cold? It left its Windows open.",
    "I'd explain recursion, but first I'd have to explain recursion.",
    "Procrastination is the art of keeping up with yesterday.",
    "I have a joke about my uptime, but it has been running for a very long time.",
]

WISDOM = [
    ("The journey of a thousand miles begins with a single step.", "Lao Tzu"),
    ("It does not matter how slowly you go, as long as you do not stop.", "Confucius"),
    ("You have the right to work, but never to the fruit of the work.", "the Bhagavad Gita"),
    ("We suffer more often in imagination than in reality.", "Seneca"),
    ("Fall seven times, stand up eight.", "a Japanese proverb"),
    ("The best time to plant a tree was twenty years ago. The second best time is now.", "a Chinese proverb"),
    ("Whether you think you can or you think you can't, you're right.", "Henry Ford"),
    ("Well done is better than well said.", "Benjamin Franklin"),
    ("He who has a why to live can bear almost any how.", "Friedrich Nietzsche"),
    ("A smooth sea never made a skilled sailor.", "an old proverb"),
    ("Courage is not the absence of fear, but the triumph over it.", "Nelson Mandela"),
    ("Progress is boring up close and impressive from far away.", None),
    ("Compare yourself to who you were yesterday, not to who someone else is posting today.", None),
    ("Sleep is the cheapest performance enhancer there is.", None),
    ("Done is better than perfect, and perfect is usually never done.", None),
    ("You don't have to see the whole staircase. Just take the next step.", None),
    ("Be kind to your future self: do one small thing today that they will thank you for.", None),
    ("Most worries are rehearsals for events that never happen.", None),
    ("A good friend tells you the truth gently. A great one tells it at the right time.", None),
    ("Skill is just stubbornness with good notes.", None),
    ("Rest is part of the work, not a break from it.", None),
    ("The people who seem lucky usually just stayed in the game longer.", None),
    ("You can't pour from an empty cup, so look after yourself first.", None),
    ("Asking for help is not the opposite of being strong. It is how strong people get stronger.", None),
]

MOTIVATION = [
    "You've handled every hard day so far, and your record is one hundred percent. Today is not going to be the "
    "exception.",
    "Forget the whole mountain. Do the next twenty-five minutes, properly, and let me count them for you.",
    "You don't need to feel ready. You need to start, and the ready part shows up around minute five.",
    "Small steps still move you forward. Even slow, you're lapping everyone who stayed on the couch.",
    "One focused hour today beats a perfect plan for tomorrow. Shall I start a focus timer?",
    "Be proud of how far you've come. A few months ago you couldn't do what you do now.",
    "The goal is not to be flawless. The goal is to be better than yesterday. You're on track.",
    "Tired is allowed. Quitting isn't required. Rest for ten minutes, then we go again.",
    "Your future self is watching what you do right now, and they're rooting for you. Don't let them down.",
    "Hard things are hard for everyone. You just have the advantage of a very supportive laptop.",
]

LEADS = {
    "buddy": {"joke": ["Alright, here's one:", "You asked for it:", "Okay, okay, listen to this:",
                       "Brace yourself:", "Here you go:"],
              "wisdom": ["Here's one I like:", "Something to chew on:", "My favourite kind of thought:",
                         "Take this one with you:"],
              "motivate": ["Listen, my friend.", "Hey, come here for a second.", "Real talk."]},
    "jarvis": {"joke": ["Very well, {addr}.", "If you insist, {addr}."],
               "wisdom": ["Allow me, {addr}.", "A thought, {addr}:"],
               "motivate": ["If I may, {addr}:", "Permit me a word, {addr}."]},
    "friendly": {"joke": ["Here's one:"], "wisdom": ["Here's a thought:"], "motivate": ["Hey,"]},
}
AFTER = {"buddy": {"joke": ["I'll be here all week.", "Tough crowd.", "I have more where that came from.",
                            "Don't worry, I'm funnier on a full battery.", ""],
                   "wisdom": ["Chew on that.", "Worth a thought, no?", "Not bad for a laptop, right?", ""]},
         "jarvis": {"joke": ["", "I shall be here all week, sir."], "wisdom": [""]}}


class Fun:
    def __init__(self, cfg: dict, rng: random.Random | None = None, on_persona_change: Callable[[], None] | None = None):  # noqa: E501
        self.cfg, self.db = cfg, cfg["paths"]["db_file"]
        self.rng = rng or random.Random()
        self.on_persona_change = on_persona_change

    def _pick(self, kind: str, count: int) -> int:
        """A random item that has not been used yet (the used ones are remembered until the list runs out)."""
        key = f"fun.{kind}.seen"
        try:
            seen = [i for i in json.loads(db.get_setting(self.db, key) or "[]") if 0 <= i < count]
        except ValueError:
            seen = []
        fresh = [i for i in range(count) if i not in seen] or list(range(count))
        if len(fresh) == count:
            seen = []
        choice = self.rng.choice(fresh)
        db.set_setting(self.db, key, json.dumps([*seen, choice]))
        return choice

    def _style(self) -> str:
        name = str(self.cfg.get("persona", "jarvis")).lower()
        return name if name in LEADS else "jarvis"

    def _frame(self, kind: str, body: str) -> str:
        style, addr = self._style(), persona.address(self.cfg)
        lead = self.rng.choice(LEADS[style][kind]).format(addr=addr)
        after = self.rng.choice((AFTER.get(style) or {}).get(kind, [""])).format(addr=addr)
        return " ".join(p for p in (lead, body, after) if p)

    def joke(self) -> str:
        return self._frame("joke", JOKES[self._pick("joke", len(JOKES))])

    def wisdom(self) -> str:
        text, who = WISDOM[self._pick("wisdom", len(WISDOM))]
        return self._frame("wisdom", f"{text} That's {who}." if who else text)

    def motivate(self) -> str:
        return self._frame("motivate", MOTIVATION[self._pick("motivate", len(MOTIVATION))])

    # ---- switching the way VEDA talks ----------------------------------------------------------------

    def switch_style(self, text: str) -> str:
        low = text.lower()
        if re.search(r"jarvis|formal|butler|professional|polite", low):
            target = "jarvis"
        elif re.search(r"friend|buddy|mate|pal|casual|funny|humou?r|joke", low):
            target = "buddy"
        else:
            return "Which style: friend (casual, funny, wise) or Jarvis (formal)?"
        self.cfg["persona"] = target
        db.set_setting(self.db, "persona", target)
        if self.on_persona_change:
            self.on_persona_change()
        if target == "buddy":
            return (f"Done. Friend mode is on, {persona.address(self.cfg)}. Fair warning: I know jokes, I have opinions, "  # noqa: E501
                    "and I'm not afraid to use either. Say 'be formal' to bring the butler back.")
        return f"Very good, {persona.address(self.cfg)}. Formal service resumed. Say 'talk like a friend' to change it."
