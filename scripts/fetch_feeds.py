"""
fetch_feeds.py — Poll configured US RSS feeds, filter stub titles,
strip external hotlinked image URLs, deduplicate, and persist normalized
pending items into data/articles.json.
"""

from __future__ import annotations

from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import hashlib
from pathlib import Path
import sys
from typing import Any

import feedparser
import requests

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from common import (  # noqa: E402
    ARTICLES_PATH,
    load_json,
    load_site_config,
    normalize_url,
    now_utc_iso,
    save_json,
    strip_html_text,
)

DATA_DIR = ARTICLES_PATH.parent

STUB_PREFIXES = (
    "here's the latest.",
    "watch:",
    "live updates:",
    "photos:",
    "video:",
)

MAX_ITEMS_PER_FEED = 12
FEED_TIMEOUT_SECONDS = 20
USER_AGENT = "BrightLifeWireBot/2.0 (+https://brightlifewire.live/editorial-policy.html)"


def is_stub_title(title: str) -> bool:
    """Return True if an RSS headline is a short or stub entry to skip."""
    normalized = (title or "").strip().lower()
    if len(normalized) < 20:
        return True
    return any(normalized.startswith(prefix) for prefix in STUB_PREFIXES)


def _normalize_published_date(entry: Any) -> str:
    """Convert feed entry published/updated timestamp to ISO-8601 UTC."""
    for field in ("published", "updated"):
        raw = entry.get(field)
        if raw:
            try:
                dt = parsedate_to_datetime(raw)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
            except Exception:
                pass
    for parsed_field in ("published_parsed", "updated_parsed"):
        st = entry.get(parsed_field)
        if st:
            try:
                dt = datetime(*st[:6], tzinfo=timezone.utc)
                return dt.isoformat().replace("+00:00", "Z")
            except Exception:
                pass
    return now_utc_iso()


def _normalize_title_key(title: str) -> str:
    """Normalize headline string for duplicate detection."""
    return " ".join((title or "").lower().split())


def _extract_clean_summary(entry: Any) -> str:
    """Extract plain-text summary with all external image tags/URLs stripped."""
    raw_html = ""
    if entry.get("summary"):
        raw_html = entry["summary"]
    elif entry.get("description"):
        raw_html = entry["description"]
    elif entry.get("content") and isinstance(entry["content"], list):
        raw_html = entry["content"][0].get("value", "")
    clean = strip_html_text(raw_html)
    return clean[:600]


def fetch_feed_entries(feed_cfg: dict[str, Any]) -> list[dict[str, Any]]:
    """Fetch and parse a single RSS feed safely, returning normalized entries."""
    url = (feed_cfg.get("url") or "").strip()
    if not url:
        return []

    resp = requests.get(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": "application/rss+xml, application/xml, text/xml"},
        timeout=FEED_TIMEOUT_SECONDS,
    )
    resp.raise_for_status()
    parsed = feedparser.parse(resp.content)

    results: list[dict[str, Any]] = []
    for entry in (parsed.entries or [])[:MAX_ITEMS_PER_FEED]:
        title = strip_html_text(entry.get("title") or "")
        if is_stub_title(title):
            continue

        link = (entry.get("link") or "").strip()
        canonical_url = normalize_url(link)
        if not canonical_url:
            continue

        seed = canonical_url or entry.get("id") or title
        item_id = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:16]
        results.append(
            {
                "id": item_id,
                "title": title,
                "source_title": title,
                "source_url": link,
                "canonical_source_url": canonical_url,
                "source_name": feed_cfg.get("name", "US Wire"),
                "category": feed_cfg.get("category", "us-daily"),
                "published_at": _normalize_published_date(entry),
                "fetched_at": now_utc_iso(),
                "rss_summary": _extract_clean_summary(entry),
                "status": "pending",
                "article_type": "news",
            }
        )
    return results


def main() -> None:
    """Poll configured RSS feeds and append new deduplicated pending items."""
    config = load_site_config()
    feeds = config.get("rss_feeds") or []
    articles: list[dict[str, Any]] = load_json(ARTICLES_PATH, [])

    seen_urls = {
        normalize_url(a.get("canonical_source_url") or a.get("source_url") or "")
        for a in articles
        if a.get("source_url") or a.get("canonical_source_url")
    }
    seen_titles = {
        _normalize_title_key(a.get("source_title") or a.get("title") or "")
        for a in articles
        if a.get("title") or a.get("source_title")
    }

    added = 0
    for feed_cfg in feeds:
        feed_name = feed_cfg.get("name", feed_cfg.get("url", "unknown"))
        try:
            entries = fetch_feed_entries(feed_cfg)
        except Exception as exc:
            print(f"[fetch_feeds] Warning: failed to fetch {feed_name}: {exc}")
            continue

        for item in entries:
            title_key = _normalize_title_key(item["title"])
            if item["canonical_source_url"] in seen_urls or title_key in seen_titles:
                continue
            seen_urls.add(item["canonical_source_url"])
            seen_titles.add(title_key)
            articles.append(item)
            added += 1

    save_json(ARTICLES_PATH, articles)
    print(f"[fetch_feeds] Polled {len(feeds)} feeds; added {added} new pending items (total={len(articles)}).")


if __name__ == "__main__":
    main()
