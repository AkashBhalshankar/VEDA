"""Understand times in plain English: "in 10 minutes", "tomorrow at 9", "at 5 pm", "every Monday at 8"."""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import datetime, timedelta

_I = re.IGNORECASE
WEEKDAYS = {name.lower(): i for i, name in enumerate(calendar.day_name)}
WEEKDAYS.update({"mon": 0, "tue": 1, "tues": 1, "wed": 2, "thu": 3, "thur": 3, "thurs": 3, "fri": 4, "sat": 5,
                 "sun": 6})
MONTHS = {name.lower(): i for i, name in enumerate(calendar.month_name) if name}
MONTHS.update({name.lower(): i for i, name in enumerate(calendar.month_abbr) if name})
MONTHS["sept"] = 9
PARTS = {"morning": 9, "afternoon": 15, "evening": 18, "night": 21, "tonight": 21, "noon": 12, "midday": 12,
         "midnight": 0}
NUMBER_WORDS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
                "eight": 8, "nine": 9, "ten": 10, "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40,
                "forty-five": 45, "sixty": 60, "couple": 2, "few": 3}
UNIT_SECONDS = (("sec", 1), ("min", 60), ("hour", 3600), ("hr", 3600), ("day", 86400), ("week", 604800))

_REL = re.compile(r"\b(?:in|after)\s+(?:about\s+|around\s+)?(?P<n>\d+(?:\.\d+)?|[a-z-]+)(?:\s+of)?\s*"
                  r"(?P<u>seconds?|secs?|minutes?|mins?|hours?|hrs?|days?|weeks?)\b", _I)
_HALF = re.compile(r"\b(?:in|after)\s+(?:half an hour|half hour)\b", _I)
_CLOCK = re.compile(r"\b(?:at\s+)?(?P<h>\d{1,2})(?::(?P<m>\d{2}))?\s*(?P<ap>a\.?m\.?|p\.?m\.?)(?!\w)|"
                    r"\bat\s+(?P<h2>\d{1,2})(?::(?P<m2>\d{2}))?\b(?!\s*(?:%|percent))|"
                    r"\b(?P<h3>\d{1,2}):(?P<m3>\d{2})\b", _I)
_PART = re.compile(r"\b(?:at\s+)?(?:in the\s+)?(?P<p>morning|afternoon|evening|night|tonight|noon|midday|midnight)\b",
                   _I)
_DAY = re.compile(r"\b(?P<w>today|tomorrow|day after tomorrow)\b", _I)
_WEEKDAY = re.compile(r"\b(?:(?P<pre>next|this|on|coming)\s+)?(?P<d>monday|tuesday|wednesday|thursday|friday|"
                      r"saturday|sunday|mon|tues|tue|wed|thurs|thur|thu|fri|sat|sun)\b", _I)
WEEKDAY_WORDS = re.compile(r"\b(monday|tuesday|wednesday|thursday|friday|saturday|sunday|mon|tues?|wed|thu(rs?)?|"
                           r"fri|sat|sun)\b", _I)
_DATE1 = re.compile(r"\b(?:(?:on|by|before|until|till)\s+)?(?:the\s+)?(?P<d>\d{1,2})(?:st|nd|rd|th)?(?:\s+of)?\s+"
                    r"(?P<m>[a-z]{3,9})\b", _I)
_DATE2 = re.compile(r"\b(?:(?:on|by|before|until|till)\s+)?(?P<m>january|february|march|april|may|june|july|august|"
                    r"september|october|november|december|jan|feb|mar|apr|jun|jul|aug|sept|sep|oct|nov|dec)\s+(?P<d>\d{1,2})"
                    r"(?:st|nd|rd|th)?\b", _I)
_EVERY_DAY = re.compile(r"\bevery\s+(?P<d>monday|tuesday|wednesday|thursday|friday|saturday|sunday)s?\b", _I)
_EVERY = re.compile(r"\b(?:every\s+(?P<e>day|morning|evening|night|afternoon|week|weekdays?|month)|"
                    r"(?P<a>daily|weekly|monthly))\b", _I)
_REPEAT = {"day": "daily", "daily": "daily", "morning": "daily", "evening": "daily", "night": "daily",
           "afternoon": "daily", "week": "weekly", "weekly": "weekly", "weekday": "weekdays",
           "weekdays": "weekdays", "month": "monthly", "monthly": "monthly"}


@dataclass
class When:
    at: datetime | None
    repeat: str | None = None  # daily | weekdays | weekly | monthly
    rest: str = ""             # the text with the time phrases removed
    note: str = ""             # e.g. "assumed 9 AM"


def _cut(text: str, m: re.Match) -> str:
    return (text[:m.start()] + " " + text[m.end():]).strip()


def _tidy(text: str) -> str:
    text = re.sub(r"\s+", " ", text).strip(" ,.;:-")
    return re.sub(r"^(and|then|to|that|about)\s+", "", text, flags=_I).strip(" ,.;:-")


def _number(token: str) -> float | None:
    token = token.lower()
    if re.fullmatch(r"\d+(\.\d+)?", token):
        return float(token)
    return NUMBER_WORDS.get(token)


def _unit_seconds(unit: str) -> int:
    unit = unit.lower()
    return next(sec for prefix, sec in UNIT_SECONDS if unit.startswith(prefix))


def _midnight(day: datetime) -> datetime:
    return day.replace(hour=0, minute=0, second=0, microsecond=0)


def _take_repeat(work: str) -> tuple[str, str | None]:
    """'every day' / 'daily' / 'every Monday': returns the text with it removed (a weekday becomes 'on Monday')."""
    m = _EVERY_DAY.search(work)
    if m:
        return _cut(work, m) + f" on {m.group('d')}", "weekly"
    m = _EVERY.search(work)
    if m:
        word = (m.group("e") or m.group("a")).lower()
        rest = _cut(work, m)
        if word in PARTS:
            rest += f" in the {word}"
        return rest, _REPEAT[word]
    return work, None


def _take_day(work: str, now: datetime) -> tuple[str, datetime | None]:
    for pattern in (_DATE1, _DATE2):
        m = pattern.search(work)
        if m and m.group("m").lower() in MONTHS:
            month, dom = MONTHS[m.group("m").lower()], int(m.group("d"))
            try:
                day = datetime(now.year, month, dom)
                if day.date() < now.date():
                    day = datetime(now.year + 1, month, dom)
            except ValueError:
                continue
            return _cut(work, m), day
    m = _DAY.search(work)
    if m:
        offset = {"today": 0, "tomorrow": 1, "day after tomorrow": 2}[m.group("w").lower()]
        return _cut(work, m), _midnight(now) + timedelta(days=offset)
    m = _WEEKDAY.search(work)
    if m:
        ahead = (WEEKDAYS[m.group("d").lower()] - now.weekday()) % 7
        if ahead == 0 and (m.group("pre") or "").lower() in ("next", "coming"):
            ahead = 7
        return _cut(work, m), _midnight(now) + timedelta(days=ahead)
    return work, None


def _take_clock(work: str) -> tuple[str, tuple[int, ...] | None, int]:
    """Hours the text could mean (one if am/pm or 24h was given, else the am and pm readings) and minutes."""
    m = _CLOCK.search(work)
    if m:
        hh = int(m.group("h") or m.group("h2") or m.group("h3"))
        mm = int(m.group("m") or m.group("m2") or m.group("m3") or 0)
        ap = (m.group("ap") or "").lower().replace(".", "")
        if mm < 60:
            if ap and 1 <= hh <= 12:
                return _cut(work, m), (hh % 12 + (12 if ap.startswith("p") else 0),), mm
            if not ap and 1 <= hh <= 12:
                return _cut(work, m), (hh % 12, hh % 12 + 12), mm  # "at 5": whichever comes next
            if not ap and 0 <= hh <= 23:
                return _cut(work, m), (hh,), mm
    m = _PART.search(work)
    if m:
        return _cut(work, m), (PARTS[m.group("p").lower()],), 0
    return work, None, 0


def parse_when(text: str, now: datetime | None = None) -> When:
    """Find the time in `text`. `at` is None when no time was mentioned."""
    now = (now or datetime.now()).replace(microsecond=0)
    work, repeat = _take_repeat(text)

    m = _HALF.search(work)
    if m:
        return When(now + timedelta(minutes=30), repeat, _tidy(_cut(work, m)))
    m = _REL.search(work)
    if m and _number(m.group("n")) is not None:
        seconds = _number(m.group("n")) * _unit_seconds(m.group("u"))
        return When(now + timedelta(seconds=seconds), repeat, _tidy(_cut(work, m)))

    work, day = _take_day(work, now)
    tonight = bool(re.search(r"\btonight\b", text, _I))
    work, hours, minute = _take_clock(work)
    if day is None and hours is None:
        return When(None, repeat, _tidy(work))
    if day is None and tonight:
        day = _midnight(now)
    if hours is None:  # only a date was given
        return When((day or _midnight(now)).replace(hour=9), repeat, _tidy(work), "assumed 9 AM")
    if day is None:
        if repeat and len(hours) == 2 and 7 <= hours[0] <= 11:
            hours = (hours[0],)  # "every day at 8" means the morning
        candidates = [_midnight(now).replace(hour=h, minute=minute) + timedelta(days=extra)
                      for h in hours for extra in (0, 1)]
        return When(min(c for c in candidates if c > now), repeat, _tidy(work))
    # "tomorrow at 9" means the morning, "tomorrow at 5" the evening
    hour = hours[0] if len(hours) == 1 or 7 <= hours[0] <= 11 else hours[1]
    at = day.replace(hour=hour, minute=minute)
    if at <= now and WEEKDAY_WORDS.search(text) and not _DAY.search(text):
        at += timedelta(days=7)  # "Monday at 9" said on Monday at 10 means next Monday
    return When(at, repeat, _tidy(work))


def next_repeat(at: datetime, repeat: str) -> datetime:
    """The occurrence after `at` for a repeating reminder."""
    if repeat == "weekly":
        return at + timedelta(days=7)
    if repeat == "weekdays":
        nxt = at + timedelta(days=1)
        while nxt.weekday() >= 5:
            nxt += timedelta(days=1)
        return nxt
    if repeat == "monthly":
        month = at.month % 12 + 1
        year = at.year + (1 if at.month == 12 else 0)
        return at.replace(year=year, month=month, day=min(at.day, calendar.monthrange(year, month)[1]))
    return at + timedelta(days=1)


def describe(at: datetime, now: datetime | None = None) -> str:
    """Friendly time for replies: 'today at 5:30 PM', 'tomorrow at 9:00 AM', 'Fri 12 Dec at 8:00 AM'."""
    now = now or datetime.now()
    clock = at.strftime("%I:%M %p").lstrip("0")
    days = (at.date() - now.date()).days
    if days == 0:
        return f"today at {clock}"
    if days == 1:
        return f"tomorrow at {clock}"
    if 1 < days < 7:
        return f"{at.strftime('%A')} at {clock}"
    return f"{at.strftime('%a %d %b')} at {clock}"
