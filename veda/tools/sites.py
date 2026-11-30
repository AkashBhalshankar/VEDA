"""Websites VEDA can open for you ("search YouTube for lo-fi", "directions to the airport") and the weather.

Only links built from this fixed list are ever opened, in your normal browser. Weather: wttr.in (free, no key).
"""

from __future__ import annotations

import re
import webbrowser
from collections.abc import Callable
from urllib.parse import quote_plus

# name -> (home page, search template or None, spoken name)
SITES: dict[str, tuple[str, str | None, str]] = {
    "youtube": ("https://www.youtube.com", "https://www.youtube.com/results?search_query={q}", "YouTube"),
    "google": ("https://www.google.com", "https://www.google.com/search?q={q}", "Google"),
    "maps": ("https://www.google.com/maps", "https://www.google.com/maps/search/{q}", "Google Maps"),
    "wikipedia": ("https://en.wikipedia.org", "https://en.wikipedia.org/wiki/Special:Search?search={q}", "Wikipedia"),
    "gmail": ("https://mail.google.com", None, "Gmail"),
    "calendar": ("https://calendar.google.com", None, "Google Calendar"),
    "google drive": ("https://drive.google.com", None, "Google Drive"),
    "google docs": ("https://docs.google.com", None, "Google Docs"),
    "translate": ("https://translate.google.com", "https://translate.google.com/?sl=auto&tl=en&text={q}", "Google Translate"),  # noqa: E501
    "news": ("https://news.google.com", "https://news.google.com/search?q={q}", "Google News"),
    "github": ("https://github.com", "https://github.com/search?q={q}", "GitHub"),
    "stack overflow": ("https://stackoverflow.com", "https://stackoverflow.com/search?q={q}", "Stack Overflow"),
    "leetcode": ("https://leetcode.com", "https://leetcode.com/problemset/?search={q}", "LeetCode"),
    "geeksforgeeks": ("https://www.geeksforgeeks.org", "https://www.geeksforgeeks.org/?s={q}", "GeeksforGeeks"),
    "kaggle": ("https://www.kaggle.com", "https://www.kaggle.com/search?q={q}", "Kaggle"),
    "hugging face": ("https://huggingface.co", "https://huggingface.co/models?search={q}", "Hugging Face"),
    "linkedin": ("https://www.linkedin.com", "https://www.linkedin.com/search/results/all/?keywords={q}", "LinkedIn"),
    "naukri": ("https://www.naukri.com", None, "Naukri"),
    "coursera": ("https://www.coursera.org", "https://www.coursera.org/search?query={q}", "Coursera"),
    "udemy": ("https://www.udemy.com", "https://www.udemy.com/courses/search/?q={q}", "Udemy"),
    "spotify": ("https://open.spotify.com", "https://open.spotify.com/search/{q}", "Spotify"),
    "amazon": ("https://www.amazon.in", "https://www.amazon.in/s?k={q}", "Amazon"),
    "flipkart": ("https://www.flipkart.com", "https://www.flipkart.com/search?q={q}", "Flipkart"),
    "whatsapp": ("https://web.whatsapp.com", None, "WhatsApp Web"),
    "netflix": ("https://www.netflix.com", None, "Netflix"),
    "chatgpt": ("https://chatgpt.com", None, "ChatGPT"),
    "claude": ("https://claude.ai", None, "Claude"),
    "notion": ("https://www.notion.so", None, "Notion"),
}
ALIASES = {"you tube": "youtube", "yt": "youtube", "google maps": "maps", "gmaps": "maps",
           "wiki": "wikipedia", "google news": "news", "gmail inbox": "gmail", "google calendar": "calendar",
           "stackoverflow": "stack overflow",
           "huggingface": "hugging face", "git hub": "github", "geeks for geeks": "geeksforgeeks",
           "google translate": "translate", "whatsapp web": "whatsapp", "chat gpt": "chatgpt"}

_NAMES = sorted(set(SITES) | set(ALIASES), key=len, reverse=True)
SITE_RE = r"\b(" + "|".join(re.escape(n) for n in _NAMES) + r")\b"
_FILLER = re.compile(
    r"\b(please|can you|could you|would you|hey|veda|open|launch|go to|visit|show me|show|play|search|look up|look for|"
    r"find|for|on|in|at|the|a|an|me|to|and|then|directions|navigate|route|how|from)\b", re.I)


def find_site(text: str) -> str | None:
    m = re.search(SITE_RE, (text or "").lower())
    if not m:
        return None
    name = m.group(1)
    return ALIASES.get(name, name)


def query_for(text: str, site: str) -> str:
    """'search youtube for lo-fi beats' -> 'lo-fi beats'."""
    low = (text or "").lower()
    low = re.sub(SITE_RE, " ", low)
    low = _FILLER.sub(" ", low)
    return re.sub(r"\s+", " ", low).strip(" .,?!")


def url_for(site: str, query: str = "") -> str:
    home, template, _ = SITES[site]
    return template.format(q=quote_plus(query)) if (query and template) else home


def open_site(text: str, opener: Callable[[str], object] = webbrowser.open) -> tuple[str, dict | None]:
    """Open a website (or a search on it) in the default browser."""
    low = (text or "").lower()
    site = find_site(low)
    if site is None and re.search(r"\b(directions?|navigate|route) to\b", low):
        site = "maps"
    if site is None:
        names = ", ".join(SITES[n][2] for n in list(SITES)[:8])
        return f"Which website? I can open {names} and more.", None
    query = query_for(low, site)
    if re.search(r"\b(directions?|navigate|route)\b", low) and site == "maps" and query:
        query = query  # maps search handles "directions to X" well enough with the place name
    url = url_for(site, query)
    opener(url)
    name = SITES[site][2]
    said = f"Okay, searching {name} for {query}." if query and SITES[site][1] else f"Opening {name}."
    return said, {"site": site, "name": name, "url": url, "query": query}


# ---- weather ---------------------------------------------------------------------------------------------------

def weather(text: str, city: str = "", get: Callable[[str], dict] | None = None) -> tuple[str, dict | None]:
    """Current weather and today's outlook for a place ("weather in Hyderabad"); no place = where you are."""
    m = re.search(r"\b(?:in|at|for|of)\s+([A-Za-z][A-Za-z .'-]{1,40}?)(?:\s+(?:today|tomorrow|now|right now|tonight)|[?.!,]|$)",  # noqa: E501
                  text or "", re.I)
    place = (m.group(1).strip() if m else "") or city
    fetch = get or _wttr
    tomorrow = bool(re.search(r"\btomorrow\b", text or "", re.I))
    try:
        j = fetch(place)
        cur = j["current_condition"][0]
        today = j["weather"][1 if tomorrow else 0]
    except Exception:
        return "I couldn't get the weather right now. It needs the internet.", None
    area = (j.get("nearest_area") or [{}])[0]
    name = (area.get("areaName") or [{"value": place or "your area"}])[0]["value"]
    desc = (cur.get("weatherDesc") or [{"value": ""}])[0]["value"].strip().lower()
    chance = max((int(h.get("chanceofrain", 0)) for h in today.get("hourly", [])), default=0)
    data = {"city": name, "temp_c": int(cur["temp_C"]), "feels_c": int(cur["FeelsLikeC"]), "desc": desc,
            "humidity": int(cur["humidity"]), "wind_kmph": int(cur["windspeedKmph"]),
            "hi_c": int(today["maxtempC"]), "lo_c": int(today["mintempC"]), "rain_chance": chance}
    rain = f", with about a {chance} percent chance of rain." if chance >= 30 else "."
    if tomorrow:  # the forecast for the next day: midday conditions and the day's range
        noon = (today.get("hourly") or [{}] * 5)[min(4, len(today.get("hourly") or []) - 1)]
        data.update(temp_c=data["hi_c"], feels_c=data["hi_c"], tomorrow=True,
                    desc=(noon.get("weatherDesc") or [{"value": desc}])[0]["value"].strip().lower(),
                    humidity=int(noon.get("humidity", data["humidity"])), wind_kmph=int(noon.get("windspeedKmph", data["wind_kmph"])))  # noqa: E501
        said = f"Tomorrow in {name}: {data['desc']}, between {data['lo_c']} and {data['hi_c']} degrees{rain}"
        return said, data
    said = f"It's {data['temp_c']} degrees and {desc} in {name}, feels like {data['feels_c']}. Today ranges from {data['lo_c']} to {data['hi_c']}{rain}"  # noqa: E501
    return said, data


def _wttr(place: str) -> dict:
    import httpx

    r = httpx.get(f"https://wttr.in/{quote_plus(place)}", params={"format": "j1"}, timeout=8,
                  headers={"User-Agent": "curl/8"})
    r.raise_for_status()
    return r.json()
