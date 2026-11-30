"""Fetch a web page and clean it to readable text. Safe by design: public http(s) only, size and time limits."""

from __future__ import annotations

import io
import ipaddress
import logging
import re
import socket
from dataclasses import dataclass
from urllib.parse import urljoin, urlparse

import httpx

log = logging.getLogger("veda.web")
MAX_REDIRECTS = 4


class FetchError(Exception):
    """The page could not be read; the message says why in plain words."""


@dataclass
class Page:
    url: str
    title: str
    text: str
    final_url: str = ""


def check_public(url: str) -> None:
    """Refuse anything that is not a public http(s) address (no localhost, LAN, file:, cloud metadata)."""
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        raise FetchError("only http and https links can be read")
    try:
        addrs = {ai[4][0] for ai in socket.getaddrinfo(p.hostname, p.port or 443, proto=socket.IPPROTO_TCP)}
    except OSError as exc:
        raise FetchError(f"could not find {p.hostname}") from exc
    for a in addrs:
        ip = ipaddress.ip_address(a.split("%")[0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            raise FetchError("that address is on a private network, so I won't open it")


def _pdf_text(data: bytes, pages: int = 15) -> str:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    return "\n\n".join((pg.extract_text() or "") for pg in reader.pages[:pages])


def extract_html(html: str, url: str = "") -> tuple[str, str]:
    """(title, main text) of an HTML page, boilerplate removed."""
    import trafilatura

    text = trafilatura.extract(html, url=url or None, include_comments=False, include_tables=True,
                               favor_recall=True) or ""
    meta = trafilatura.extract_metadata(html)
    title = (getattr(meta, "title", None) or "").strip()
    if not title and (m := re.search(r"<title[^>]*>(.*?)</title>", html, re.I | re.S)):
        title = re.sub(r"\s+", " ", m.group(1)).strip()
    return title, text.strip()


def fetch_page(url: str, opts: dict | None = None, client: httpx.Client | None = None,
               check=check_public) -> Page:
    opts = opts or {}
    limit = int(float(opts.get("max_download_mb", 3)) * 1024 * 1024)
    ua = opts.get("user_agent") or "Mozilla/5.0 (Windows NT 10.0; Win64; x64) VEDA/1.0 research"
    own = client is None
    client = client or httpx.Client(timeout=float(opts.get("timeout_sec", 12)), follow_redirects=False,
                                    headers={"User-Agent": ua, "Accept-Language": "en"})
    try:
        current = url
        for _ in range(MAX_REDIRECTS + 1):
            check(current)
            with client.stream("GET", current) as r:
                if r.is_redirect and r.headers.get("location"):
                    current = urljoin(current, r.headers["location"])
                    continue
                if r.status_code >= 400:
                    raise FetchError(f"the site answered {r.status_code}")
                kind = r.headers.get("content-type", "").lower()
                data = b""
                for chunk in r.iter_bytes():
                    data += chunk
                    if len(data) > limit:
                        break  # keep what we have; a truncated page is still readable
                enc = r.encoding or "utf-8"
            break
        else:
            raise FetchError("too many redirects")
        if "pdf" in kind or current.lower().split("?")[0].endswith(".pdf"):
            try:
                return Page(url, "", _pdf_text(data), current)
            except Exception as exc:
                raise FetchError("could not read that PDF") from exc
        if kind and not any(k in kind for k in ("html", "text", "xml")):
            raise FetchError(f"not a readable page ({kind.split(';')[0]})")
        html = data.decode(enc, errors="replace")
        title, text = extract_html(html, current)
        if len(text) < 200:
            raise FetchError("the page has no readable text (it may need JavaScript or a login)")
        return Page(url, title, text, current)
    except httpx.TimeoutException as exc:
        raise FetchError("the site took too long") from exc
    except httpx.HTTPError as exc:
        raise FetchError(f"could not connect ({type(exc).__name__})") from exc
    finally:
        if own:
            client.close()
