"""
common.py — Shared paths, JSON persistence, URL normalization, and text helpers
for web-repo Python pipeline scripts.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import re
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup

SCRIPTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS_DIR.parent
CONFIG_PATH = REPO_ROOT / "config" / "site_config.json"
DATA_DIR = REPO_ROOT / "data"
ASSETS_DIR = REPO_ROOT / "assets"
IMAGES_DIR = ASSETS_DIR / "images"

ARTICLES_PATH = DATA_DIR / "articles.json"
NEWS_PATH = DATA_DIR / "news.json"
USED_MEDIA_PATH = DATA_DIR / "used_media_urls.json"
PROMO_PRODUCTS_PATH = DATA_DIR / "promo_products.json"
ANALYTICS_CONFIG_PATH = DATA_DIR / "analytics_config.json"
PIPELINE_STATUS_PATH = DATA_DIR / "pipeline_status.json"
NEWSLETTER_CONFIG_PATH = DATA_DIR / "newsletter_config.json"

TRACKING_QUERY_PREFIXES = ("utm_", "fbclid", "gclid", "mc_", "yclid", "ref")


def load_json(path: Path, default: Any) -> Any:
    """Read JSON from disk, returning default if missing or empty."""
    if not path.exists():
        return default
    raw = path.read_text(encoding="utf-8").strip()
    if not raw:
        return default
    return json.loads(raw)


def save_json(path: Path, data: Any) -> None:
    """Persist JSON cleanly with UTF-8 encoding and trailing newline."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    tmp_path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp_path.replace(path)


def load_site_config() -> dict[str, Any]:
    """Load config/site_config.json."""
    return load_json(CONFIG_PATH, {})


def now_utc_iso() -> str:
    """Return current UTC timestamp in ISO-8601 Z format."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def today_in_tz(tz_name: str = "America/New_York") -> str:
    """Return YYYY-MM-DD for the configured target timezone."""
    try:
        tz = ZoneInfo(tz_name)
    except Exception:
        tz = timezone.utc
    return datetime.now(tz).strftime("%Y-%m-%d")


def record_step_status(step: str, *, published: int, gemini_stats: dict[str, Any]) -> None:
    """Save one pipeline step's outcome so check_pipeline.py can flag an outage."""
    status = load_json(PIPELINE_STATUS_PATH, {})
    status[step] = {"checked_at": now_utc_iso(), "published": published, "gemini": dict(gemini_stats)}
    save_json(PIPELINE_STATUS_PATH, status)


def is_indexable(article: dict[str, Any]) -> bool:
    """Only guides that list their sources go to search engines; news briefs and unsourced guides stay on-site only."""
    return article.get("article_type") == "evergreen_seo" and bool(article.get("sources"))


def normalize_url(url: str) -> str:
    """Canonicalize URL by removing tracking params, fragment, and extra slashes."""
    raw = (url or "").strip()
    if not raw:
        return ""
    parsed = urlparse(raw)
    kept_query = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=False)
        if not any(k.lower().startswith(prefix) for prefix in TRACKING_QUERY_PREFIXES)
    ]
    clean_path = re.sub(r"/+$", "", parsed.path) or "/"
    return urlunparse(
        (
            parsed.scheme.lower(),
            parsed.netloc.lower(),
            clean_path,
            "",
            urlencode(kept_query),
            "",
        )
    )


def strip_html_text(html_content: str) -> str:
    """Strip all HTML tags (including img/script/style) into clean plain text."""
    if not html_content:
        return ""
    soup = BeautifulSoup(html_content, "html.parser")
    for tag in soup(["script", "style", "img", "picture", "figure", "iframe"]):
        tag.decompose()
    text = soup.get_text(" ", strip=True)
    return re.sub(r"\s+", " ", text).strip()


def count_words(html_or_text: str) -> int:
    """Count words after stripping HTML tags."""
    plain = strip_html_text(html_or_text)
    if not plain:
        return 0
    return len(plain.split())
