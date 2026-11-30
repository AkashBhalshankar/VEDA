"""Phase 5: web search, safe page fetch, research pipeline (all offline: fakes stand in for the internet)."""

from __future__ import annotations

import httpx
import pytest

from veda.agent.registry import Registry
from veda.agent.router import route
from veda.config import load_config
from veda.safety import Safety
from veda.web import fetch as fetchmod
from veda.web.actions import WebActions
from veda.web.fetch import FetchError, Page, extract_html, fetch_page
from veda.web.research import (
    Researcher,
    best_passages,
    check_bullets,
    extract_topic,
    extractive,
    is_startup,
    passages,
    plan_questions,
)
from veda.web.search import Result, SearchError, WebSearch, dedupe, domain_of, useful


@pytest.fixture
def cfg(tmp_path):
    c = load_config(None)
    c["paths"]["reports_dir"] = tmp_path / "reports"
    c["paths"]["db_file"] = tmp_path / "veda.db"
    c["paths"]["data_dir"] = tmp_path
    return c


# ---- search ---------------------------------------------------------------------------------------


def test_domain_and_dedupe():
    assert domain_of("https://www.news.example.co.in/a?b=1") == "example.co.in"
    assert domain_of("https://blog.python.org/x") == "python.org"
    rs = [Result("a", "https://www.x.com/p/"), Result("b", "https://x.com/p"), Result("c", "https://y.com/q")]
    assert [r.title for r in dedupe(rs)] == ["a", "c"]
    assert not useful("https://www.pinterest.com/pin/1") and not useful("ftp://x.com/a") and useful("https://a.org/x")


def test_backend_order_and_fallback(cfg):
    cfg["web"].update(searxng_url="http://s", brave_api_key="k")
    calls = []

    def bad(q, n):
        calls.append("searxng")
        raise OSError("down")

    def empty(q, n):
        calls.append("brave")
        return []

    def good(q, n):
        calls.append("ddg")
        return [Result("T", "https://a.com/1", "s", "duckduckgo")]

    ws = WebSearch(cfg, {"searxng": bad, "brave": empty, "duckduckgo": good})
    assert ws.order() == ["searxng", "brave", "duckduckgo"]
    assert [r.url for r in ws.search("q")] == ["https://a.com/1"] and calls == ["searxng", "brave", "ddg"]
    assert ws.last_backend == "duckduckgo"
    cfg["web"].update(searxng_url="", brave_api_key="")
    assert WebSearch(cfg, {"duckduckgo": good}).order() == ["duckduckgo"]
    cfg["web"]["backend"] = "brave"
    assert WebSearch(cfg, {"duckduckgo": good}).order() == []  # explicit choice that is not available


def test_all_backends_failing_raises(cfg):
    def bad(q, n):
        raise OSError("offline")

    with pytest.raises(SearchError):
        WebSearch(cfg, {"duckduckgo": bad}).search("x")


def test_searxng_and_brave_parsing(cfg, monkeypatch):
    seen = {}

    def fake_get(url, params=None, headers=None, timeout=None):
        seen["url"], seen["headers"] = url, headers
        body = ({"results": [{"title": "S", "url": "https://s.com/a", "content": "c"}]} if "search?" not in url
                and "brave" not in url else {"web": {"results": [{"title": "B", "url": "https://b.com/a",
                                                                   "description": "<b>d</b>"}]}})
        return httpx.Response(200, json=body, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx, "get", fake_get)
    cfg["web"].update(searxng_url="http://localhost:8888/", brave_api_key="KEY")
    ws = WebSearch(cfg)
    assert ws._searxng("q", 5)[0].url == "https://s.com/a" and seen["url"] == "http://localhost:8888/search"
    b = ws._brave("q", 5)[0]
    assert b.snippet == "d" and seen["headers"]["X-Subscription-Token"] == "KEY"


# ---- fetch --------------------------------------------------------------------------------------


def test_check_public_blocks_private(monkeypatch):
    for bad in ("file:///etc/passwd", "http://localhost/a", "http://127.0.0.1:8000/", "http://192.168.1.5/",
                "http://169.254.169.254/latest/meta-data", "ftp://x.com/a"):
        with pytest.raises(FetchError):
            fetchmod.check_public(bad)
    monkeypatch.setattr(fetchmod.socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", ("93.184.216.34", 443))])
    fetchmod.check_public("https://example.com/")  # no error


HTML = ("<html><head><title>Great Article</title></head><body><nav>menu menu</nav><article>"
        + "".join(f"<p>Paragraph {i}: electric scooters sales grew strongly in India with 40% growth.</p>"
                  for i in range(12)) + "</article><footer>copyright</footer></body></html>")


def _client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False)


def test_fetch_extracts_text_and_follows_checked_redirects():
    seen = []

    def handler(req):
        seen.append(str(req.url))
        if req.url.path == "/old":
            return httpx.Response(302, headers={"location": "/new"})
        return httpx.Response(200, headers={"content-type": "text/html; charset=utf-8"}, text=HTML)

    page = fetch_page("https://example.com/old", {}, _client(handler), check=lambda u: None)
    assert page.title == "Great Article" and "40% growth" in page.text and "menu menu" not in page.text
    assert page.final_url == "https://example.com/new" and len(seen) == 2


def test_fetch_refuses_redirect_to_private_and_bad_pages():
    def evil(req):
        return httpx.Response(302, headers={"location": "http://127.0.0.1/admin"})

    with pytest.raises(FetchError, match="private"):
        fetch_page("https://example.com/", {}, _client(evil),
                   check=lambda u: fetchmod.check_public(u) if "127" in u else None)
    with pytest.raises(FetchError, match="404"):
        fetch_page("https://e.com/", {}, _client(lambda r: httpx.Response(404)), check=lambda u: None)
    with pytest.raises(FetchError, match="not a readable"):
        fetch_page("https://e.com/", {}, _client(lambda r: httpx.Response(200, headers={"content-type": "image/png"},
                                                                          content=b"x")), check=lambda u: None)
    with pytest.raises(FetchError, match="no readable text"):
        fetch_page("https://e.com/", {}, _client(lambda r: httpx.Response(
            200, headers={"content-type": "text/html"}, text="<html><body><p>hi</p></body></html>")),
            check=lambda u: None)


def test_fetch_timeout_message():
    def slow(req):
        raise httpx.ReadTimeout("slow", request=req)

    with pytest.raises(FetchError, match="too long"):
        fetch_page("https://e.com/", {}, _client(slow), check=lambda u: None)


def test_extract_html_title_fallback():
    title, text = extract_html("<html><head><title> T  X </title></head><body>" + "<p>word " * 80 + "</p></body></html>")
    assert title == "T X" and "word" in text


# ---- research helpers -----------------------------------------------------------------------------


def test_topic_and_startup_detection():
    assert extract_topic("research electric scooters in India") == "electric scooters in India"
    assert extract_topic("Can you do a deep dive research on solid state batteries?") == "solid state batteries"
    assert extract_topic("do market research for tea shops") == "tea shops"
    assert is_startup("give me startup ideas for students") and not is_startup("research solar panels")


def test_question_plans():
    startup = plan_questions("startup ideas for students", True, 2026, "India")
    assert len(startup) == 7 and all("students" in q.query or "student" in q.query for q in startup[:1])
    assert any("India" in q.query for q in startup) and not any("startup ideas" in q.query for q in startup)
    general = plan_questions("solar panels", False, 2026)
    assert len(general) == 6 and general[2].query == "solar panels latest news developments 2026"
    asked = plan_questions("x", False, 2026, "", lambda cfg, s, u, num_predict: "1. query one here\n- query two here\n"
                           "query three\nquery four is fine\nquery five is fine\nshort", {"x": 1})
    assert len(asked) == 5 and asked[0].query == "query one here"
    fallback = plan_questions("x", False, 2026, "", lambda *a, **k: None, {"x": 1})
    assert len(fallback) == 6


def test_passages_and_ranking():
    long = "Sentence one is here. " * 60
    ps = passages("short\n\n" + long + "\nAnother decent paragraph " + "word " * 40)
    assert all(120 <= len(p) <= 710 for p in ps) and len(ps) >= 3
    pages = [Page("https://a.com/", "A", "Electric scooters market growth in India is 30% yearly. " * 4),
             Page("https://b.com/", "B", "Totally unrelated cooking recipe text about pasta and sauce. " * 5),
             Page("https://c.com/", "C", "Scooters market size India reached 2 billion dollars in sales. " * 4)]
    chosen = best_passages(pages, {"scooters", "market", "india"})
    assert {i for i, _ in chosen} == {1, 3}


def test_check_bullets_keeps_only_backed_claims():
    ex = {1: "The market grew 40% to 5,000 crore.", 2: "Prices fall."}
    raw = ("- Market grew 40% [1]\n- Invented claim with no source\n- Worth 900 million [2]\n"
           "- Cited a missing source [7]\n- Mixed claims here [1][9]\nNot a bullet [1]")
    bullets, used, problems = check_bullets(raw, ex)
    assert bullets[0] == "Market grew 40% [1]"
    assert bullets[1] == "Worth 900 million [2] (figure not found in the cited page)"
    assert bullets[2] == "Mixed claims here [1]" and used == {1, 2} and len(bullets) == 3 and len(problems) == 1
    assert check_bullets("NOT ENOUGH INFORMATION", ex) == ([], set(), [])
    assert check_bullets("", ex) == ([], set(), [])


def test_extractive_quotes_with_numbers():
    b, used = extractive([(2, "First sentence. Second sentence. Third sentence."), (4, "Only one sentence here.")])
    assert b[0] == "First sentence. Second sentence. [2]" and used == {2, 4}


# ---- the pipeline ---------------------------------------------------------------------------------

SITES = [f"https://site{i}.com/article" for i in range(1, 16)]
BODY = ("India college students startup ideas market is growing {n}% per year according to the report. "
        "Customers have a pain point around affordable tools. Competitors landscape includes several startups. "
        "Business model pricing is subscription based at Rs 499 per month. Funding grants and incubators exist. "
        "Risks regulations challenges and why startups fail are covered here. Validate the idea with a low cost MVP "
        "and first customers. Solar panels overview explained: how solar panels work, key facts, latest news "
        "developments, advantages, disadvantages, problems, examples, statistics and data. ")


class FakeSearch:
    last_backend = "fake"

    def __init__(self, fail=False):
        self.fail, self.queries = fail, []

    def search(self, q, n=None):
        self.queries.append(q)
        if self.fail:
            raise SearchError("offline")
        k = len(self.queries)
        return [Result(f"T{i}", SITES[(k + i) % 15], "snip") for i in range(6)] + [Result("pin", "https://pinterest.com/x")]


def fake_fetch(url, opts=None):
    if "site3." in url:
        raise FetchError("the site answered 403")
    n = int(url.split("site")[1].split(".")[0])
    return Page(url, f"Title {n}", BODY.format(n=n + 10) * 3, url)


def fake_chat(cfg, system, user, num_predict=250, post=None):
    if "search queries" in system:
        return None  # query planning: let the built-in question template be used
    if "startup analyst" in system:
        return "- Campus tutoring tool: students pay Rs 499 monthly [1][2]\n- Invented idea [99]"
    srcs = sorted({int(x) for x in __import__("re").findall(r"^\[(\d+)\]", user, __import__("re").M)})
    return f"- Growth is reported at a steady pace [{srcs[0]}]\n- Subscription pricing of Rs 499 per month [{srcs[-1]}]"


def make(cfg, **kw):
    return Researcher(cfg, kw.pop("search", FakeSearch()), kw.pop("fetch", fake_fetch), kw.pop("chat", fake_chat), **kw)


@pytest.fixture(autouse=True)
def _no_pause(monkeypatch):
    monkeypatch.setattr("veda.web.search.time.sleep", lambda s: None)


def test_startup_report_has_8_distinct_sources_and_gaps(cfg):
    r = make(cfg)
    path, summary = r.run("startup ideas for college students in India", True)
    text = path.read_text(encoding="utf-8")
    assert path.parent == cfg["paths"]["reports_dir"] and path.name.startswith("research-startup-ideas")
    sources = [ln for ln in text.split("## Sources")[1].splitlines() if ln[:1].isdigit()]
    domains = {ln.split(" - ")[-1].split(" (")[0].strip() for ln in sources}
    assert len(sources) >= 8 and len(domains) == len(sources)  # eight different sites
    assert "## Gaps and cautions" in text and "## Key takeaways" in text and "## Idea shortlist" in text
    assert "Campus tutoring tool" in text and "[99]" not in text  # the invented citation was dropped
    assert "could not be read" in text and "403" in text  # the blocked page is reported
    assert "Page dates were not verified" in text and "do not prove demand" in text
    assert "pinterest" not in text
    assert "sources" in summary and str(path) in summary


def test_without_model_quotes_pages_and_says_so(cfg):
    r = make(cfg, chat=None)
    path, _ = r.run("solar panels", False)
    text = path.read_text(encoding="utf-8")
    assert "Written without the language model" in text and "[1]" in text


def test_model_down_midway_falls_back(cfg):
    r = make(cfg, chat=lambda *a, **k: None)
    text = r.run("solar panels", False)[0].read_text(encoding="utf-8")
    assert "language model did not answer" in text and "## Overview" in text


def test_flags_thin_evidence_and_unbacked_numbers(cfg):
    def one_site_fetch(url, opts=None):
        if "site1." not in url and "site2." not in url:
            raise FetchError("blocked")
        return Page(url, "T", BODY.format(n=5) * 3, url)

    def numbers_chat(cfg, system, user, num_predict=250, post=None):
        return "- Revenue will reach 777 crore [1]"

    r = make(cfg, fetch=one_site_fetch, chat=numbers_chat)
    text = r.run("solar panels", False)[0].read_text(encoding="utf-8")
    assert "different sites could be read (target 8)" in text
    assert "figure not found in the cited page" in text and "Check the figure 777" in text
    assert "rests on a single source" in text


def test_search_offline_and_no_pages(cfg):
    path, why = make(cfg, search=FakeSearch(fail=True)).run("solar", False)
    assert path is None and "couldn't reach any search engine" in why
    path, why = make(cfg, fetch=lambda u, o=None: (_ for _ in ()).throw(FetchError("x"))).run("solar", False)
    assert path is None and "couldn't read any pages" in why


def test_background_job_progress_stop_and_notify(cfg):
    told = []
    r = make(cfg, notify=told.append)
    assert r.start("startup ideas for students", True) and not r.start("again")
    r.wait(30)
    assert not r.progress["running"] and r.progress["report"] and told and "is ready" in told[0]
    assert r.reports() and "No research is running" not in r.status_text()
    # stop
    r2 = make(cfg)
    gate = []

    def slow(url, opts=None):
        while not gate and not r2._cancel.is_set():
            pass
        return fake_fetch(url, opts)

    r2.fetch = slow
    r2.start("solar", False)
    assert r2.stop()
    r2.wait(30)
    assert r2.progress["report"] is None and "stopped" in r2.progress["message"]
    assert not r2.stop()


def test_failure_in_thread_is_reported(cfg):
    told = []

    def boom(*a, **k):
        raise RuntimeError("kaput")

    r = make(cfg, notify=told.append)
    r.search = type("S", (), {"search": boom, "last_backend": ""})()
    r.start("x topic", False)
    r.wait(10)
    assert "failed: kaput" in told[0] and not r.progress["running"]


# ---- actions, registry and router -------------------------------------------------------------------


def test_actions_search_read_research(cfg):
    ws = WebActions(cfg, search=FakeSearch(), fetch=fake_fetch, chat=fake_chat)
    text, data = ws.web_search("search the web for electric scooters online")
    assert "Top web results for 'electric scooters'" in text and "pinterest" not in text and len(data["results"]) == 5
    assert WebActions(cfg, search=FakeSearch(fail=True)).web_search("x")[0].startswith("I couldn't reach")
    text, data = ws.read_page("summarize https://site1.com/article please")
    assert "Title 1" in text and "[1]" not in text and "Source: https://site1.com/article" in text
    assert "give me the link" in ws.read_page("summarize that").__getitem__(0).lower()
    assert "403" in ws.read_page("read https://site3.com/x")[0]
    text, data = ws.research("research electric scooters")
    assert "On it" in text and data["topic"] == "electric scooters" and not data["startup"]
    assert "already running" in ws.research("research again")[0] or ws.researcher.progress["running"] is False
    ws.researcher.wait(30)
    assert "reports" in ws.research_reports()[0].lower() and ws.research_stop()[0] == "No research is running."
    cfg["web"]["enabled"] = False
    assert "switched off" in ws.web_search("x")[0] and "switched off" in ws.research("research x")[0]


def test_registry_and_router(cfg, tmp_path):
    cfg["web"]["enabled"] = True
    reg = Registry(cfg, Safety(cfg))
    for name in ("web_search", "read_page", "research", "research_status", "research_stop", "research_reports"):
        assert name in reg.tools
    assert reg.tools["research_stop"].llm is False
    for text, intent in {
        "research electric scooters in India": "research",
        "give me startup ideas in agriculture": "research",
        "startup ideas for students": "research",
        "do a deep dive on solid state batteries": "research",
        "search the web for best laptops": "web_search",
        "google python release notes": "web_search",
        "latest news on AI": "web_search",
        "summarize https://example.com/a": "read_page",
        "research status": "research_status",
        "is the research done": "research_status",
        "stop the research": "research_stop",
        "show my research reports": "research_reports",
        "find the invoice from March": "search_files",
        "find what's eating my disk": "disk_usage",
        "what can you do": "help",
    }.items():
        got = route(text)
        assert got and got.name == intent, (text, got)


def test_long_query_retried_shorter(cfg):
    seen = []

    def picky(q, n):
        seen.append(q)
        if len(q.split()) > 7:
            raise OSError("No results found.")
        return [Result("T", "https://a.com/1")]

    ws = WebSearch(cfg, {"duckduckgo": picky})
    assert ws.search("one two three four five six seven eight nine ten")[0].url == "https://a.com/1"
    assert len(seen) == 2 and seen[1] == "one two three four five six seven"
    with pytest.raises(SearchError):
        WebSearch(cfg, {"duckduckgo": lambda q, n: (_ for _ in ()).throw(OSError("x"))}).search("a b c d e f g h i")


def test_check_bullets_cleans_citation_clutter_and_template_echo():
    ex = {4: "Customer discovery interviews help validate startup ideas.", 9: "Another page."}
    raw = ("- [4][9] Customer discovery interviews help validate startup ideas. [4][9]\n"
           "- [4]\n- Name: who pays, why now, first step [4]\n- Short [4]")
    bullets, used, _ = check_bullets(raw, ex)
    assert bullets == ["Customer discovery interviews help validate startup ideas. [4][9]"] and used == {4, 9}


def test_free_engines_tried_in_turn(cfg, monkeypatch):
    import sys
    import types

    tried = []

    class FakeDDGS:
        def __init__(self, timeout=None):
            pass

        def text(self, q, max_results=8, region="", backend="auto"):
            tried.append(backend)
            if backend != "yandex":
                raise OSError("No results found.")
            return [{"title": "T", "href": "https://a.com/x", "body": "b"}]

    monkeypatch.setitem(sys.modules, "ddgs", types.SimpleNamespace(DDGS=FakeDDGS))
    ws = WebSearch(cfg)
    res = ws.search("anything here")
    assert tried == ["auto", "google", "yandex"] and res[0].source == "free:yandex"
    tried.clear()
    cfg["web"]["free_engines"] = ["bing"]
    with pytest.raises(SearchError):
        WebSearch(cfg).search("q")
