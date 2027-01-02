"""
source_reader.py — Download the official pages listed for a guide topic and
return clean text excerpts the writer must rely on.
"""

from __future__ import annotations

import re
from typing import Any

from bs4 import BeautifulSoup
import requests

USER_AGENT = "BrightLifeWireBot/2.0 (+https://brightlifewire.live/editorial-policy.html)"
TIMEOUT_SECONDS = 25
MAX_CHARS_PER_SOURCE = 9000
MIN_USEFUL_CHARS = 600


def extract_page_text(page_html: str | bytes) -> str:
    """Return the readable main text of an HTML page."""
    soup = BeautifulSoup(page_html, "html.parser")
    for tag in soup(["script", "style", "nav", "header", "footer", "aside", "form", "noscript", "svg"]):
        tag.decompose()
    root = soup.find("main") or soup.find("article") or soup.body or soup
    return re.sub(r"\s+", " ", root.get_text(" ", strip=True)).strip()


def read_sources(sources: list[dict[str, str]]) -> list[dict[str, Any]]:
    """Fetch each {"name", "url"} source; unreadable pages are logged and left out."""
    results: list[dict[str, Any]] = []
    for source in sources:
        url = str(source.get("url") or "")
        try:
            resp = requests.get(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html"}, timeout=TIMEOUT_SECONDS)
            resp.raise_for_status()
        except requests.RequestException as exc:
            print(f"[source_reader] Skipping {url}: {type(exc).__name__}")
            continue
        if "html" not in resp.headers.get("Content-Type", "").lower():
            print(f"[source_reader] Skipping {url}: not an HTML page")
            continue
        text = extract_page_text(resp.content)
        if len(text) < MIN_USEFUL_CHARS:
            print(f"[source_reader] Skipping {url}: too little readable text")
            continue
        results.append({"name": source.get("name") or url, "url": url, "text": text[:MAX_CHARS_PER_SOURCE]})
    return results
