"""Study coach: quiz questions on today's topic, graded answers, and a score that shows what to revise."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

Ask = Callable[[str, str], "str | None"]

QUESTION_SYSTEM = ("You are a friendly exam coach. Ask ONE short question that tests understanding of the topic, "
                   "suited to a student. Reply in exactly this format:\nQUESTION: <the question>\nANSWER: <the short "
                   "correct answer in one or two sentences>")
GRADE_SYSTEM = ("You grade a student's answer kindly. Reply with CORRECT, PARTLY or WRONG as the first word, then one "
                "short sentence explaining the right answer. Accept answers that mean the same thing.")
ON_TOPIC = re.compile(r"\b(?:quiz|test|examine|question)\s+me\s+(?:on|about)\s+(.+?)\W*$|"
                      r"\b(?:ask me|give me)\b.*?\b(?:question|quiz)\b.*?\b(?:on|about)\s+(.+?)\W*$", re.I)
ANSWER_LEAD = re.compile(r"^\W*(?:my answer is|the answer is|answer is|answer|i think (?:it'?s|it is|the answer is)|"
                         r"it'?s|it is)\W*", re.I)


def parse_topic(text: str) -> str:
    m = ON_TOPIC.search(text)
    return (next((g for g in m.groups() if g), "") if m else "").strip()


def parse_qa(raw: str) -> tuple[str, str] | None:
    q = re.search(r"QUESTION:\s*(.+?)\s*(?:ANSWER:|$)", raw, re.S | re.I)
    a = re.search(r"ANSWER:\s*(.+)", raw, re.S | re.I)
    if not q or not a:
        return None
    return q.group(1).strip(), a.group(1).strip()


class StudyCoach:
    def __init__(self, ask: Ask, path: str | Path, plan_topic: Callable[[], str] = lambda: ""):
        self.ask, self.path, self.plan_topic = ask, Path(path), plan_topic
        self.pending: dict | None = None
        self.last_topic = ""

    # ---- score file ---------------------------------------------------------------------------

    def _load(self) -> dict:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"topics": {}}

    def _record(self, topic: str, score: float) -> None:
        data = self._load()
        t = data["topics"].setdefault(topic, {"asked": 0, "points": 0.0})
        t["asked"] += 1
        t["points"] += score
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(data, indent=1), encoding="utf-8")
        except OSError:
            pass

    def _weakest(self) -> str:
        rows = [(v["points"] / v["asked"], k) for k, v in self._load()["topics"].items() if v["asked"] >= 2]
        return min(rows)[1] if rows and min(rows)[0] < 0.7 else ""

    # ---- voice entry points -------------------------------------------------------------------

    def quiz(self, text: str = "") -> tuple[str, Any]:
        topic = parse_topic(text) or self.last_topic or self._weakest() or self.plan_topic()
        if not topic:
            return "What should I quiz you on? Say 'quiz me on' and a topic, or start your study plan first.", None
        raw = self.ask(QUESTION_SYSTEM, f"Topic: {topic}" + (f"\nDon't repeat: {self.pending['question']}"
                                                              if self.pending else ""))
        qa = parse_qa(raw or "")
        if qa is None:
            return "I couldn't come up with a question just now, my language model isn't answering.", None
        self.last_topic = topic
        self.pending = {"topic": topic, "question": qa[0], "answer": qa[1]}
        return f"{topic}. {qa[0]}", {"quiz": {"topic": topic, "question": qa[0]}, "spoken": f"Question. {qa[0]}"}

    def answer(self, text: str) -> tuple[str, Any]:
        if not self.pending:
            return "There's no question waiting. Say 'quiz me' and I'll ask one.", None
        given = ANSWER_LEAD.sub("", text, count=1).strip() or text
        p = self.pending
        verdict = self.ask(GRADE_SYSTEM, f"Question: {p['question']}\nCorrect answer: {p['answer']}\n"
                                         f"Student's answer: {given}") or ""
        word = (verdict.split() or [""])[0].strip(".,:!").upper()
        score = {"CORRECT": 1.0, "PARTLY": 0.5}.get(word, 0.0)
        self._record(p["topic"], score)
        self.pending = None
        note = verdict.split(None, 1)[1] if " " in verdict else f"The answer is: {p['answer']}"
        lead = {1.0: "Correct, well done!", 0.5: "Partly right."}.get(score, "Not quite.")
        return f"{lead} {note} Say 'next question' to keep going.", {"quiz": {"score": score}}

    def reveal(self) -> tuple[str, Any]:
        if not self.pending:
            return "There's no question waiting. Say 'quiz me' and I'll ask one.", None
        p, self.pending = self.pending, None
        self._record(p["topic"], 0.0)
        return f"The answer is: {p['answer']} We'll come back to this one. Say 'next question' when you're ready.", None

    def score(self) -> tuple[str, Any]:
        topics = self._load()["topics"]
        if not topics:
            return "No quiz answers yet. Say 'quiz me' to start.", None
        asked = sum(v["asked"] for v in topics.values())
        points = sum(v["points"] for v in topics.values())
        rows = sorted(((v["points"] / v["asked"], k) for k, v in topics.items()))
        weak = f" Revise {rows[0][1]} first." if rows[0][0] < 0.7 else " Nothing weak so far."
        return f"You answered {asked} questions and got {round(100 * points / asked)}% right.{weak}", {"topics": topics}
