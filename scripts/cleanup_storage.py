"""
cleanup_storage.py — Weekly repository storage hygiene for web-repo.
Prunes orphaned assets/images/* not referenced in data/articles.json,
compacts JSON data files, and trims data/news.json to recent 50 items.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from build_seo import MAX_NEWS_JSON_ITEMS, _build_news_json_items, _get_published_articles  # noqa: E402
from common import (  # noqa: E402
    ARTICLES_PATH,
    IMAGES_DIR,
    NEWS_PATH,
    USED_MEDIA_PATH,
    load_json,
    save_json,
)

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
STALE_PENDING_DAYS = 14


def _is_stale_unwritten(article: dict[str, Any], cutoff: datetime) -> bool:
    """Return True if an article is rejected or an old stale pending wire item."""
    status = article.get("status")
    if status == "rejected":
        return True
    if status != "pending":
        return False
    fetched = article.get("fetched_at") or article.get("published_at")
    if not fetched:
        return False
    try:
        dt = datetime.fromisoformat(fetched.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt < cutoff
    except Exception:
        return False


def main() -> None:
    """Run periodic cleanup of orphaned images and oversized/stale JSON archives."""
    articles: list[dict[str, Any]] = load_json(ARTICLES_PATH, [])
    cutoff = datetime.now(timezone.utc) - timedelta(days=STALE_PENDING_DAYS)

    kept_articles = [a for a in articles if not _is_stale_unwritten(a, cutoff)]
    pruned_records = len(articles) - len(kept_articles)
    if pruned_records:
        save_json(ARTICLES_PATH, kept_articles)

    # Prune orphaned files in assets/images/ not referenced by any article
    referenced_names: set[str] = set()
    for art in kept_articles:
        img = (art.get("image") or "").strip()
        if img:
            referenced_names.add(Path(img).name)

    pruned_images = 0
    if IMAGES_DIR.exists():
        for file_path in IMAGES_DIR.iterdir():
            if not file_path.is_file() or file_path.name == ".gitkeep":
                continue
            if file_path.suffix.lower() in IMAGE_EXTENSIONS and file_path.name not in referenced_names:
                file_path.unlink()
                pruned_images += 1

    kept_stems = {Path(name).stem for name in referenced_names}
    for thumb in (IMAGES_DIR / "thumbs").glob("*.webp"):
        if thumb.stem not in kept_stems:
            thumb.unlink()

    # Trim and compact data/news.json to latest 50 published items
    published = _get_published_articles(kept_articles)
    news_items = _build_news_json_items(published[:MAX_NEWS_JSON_ITEMS])
    save_json(NEWS_PATH, news_items)

    # Deduplicate and compact data/used_media_urls.json
    used_urls = load_json(USED_MEDIA_PATH, [])
    compact_urls = sorted({str(u).strip() for u in used_urls if str(u).strip()})
    save_json(USED_MEDIA_PATH, compact_urls)

    print(
        f"[cleanup_storage] Pruned {pruned_images} orphaned images, "
        f"{pruned_records} stale/rejected records; compacted news.json ({len(news_items)}) "
        f"and used_media_urls.json ({len(compact_urls)})."
    )


if __name__ == "__main__":
    main()
