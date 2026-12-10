"""
backfill_clean_images.py — Replace legacy/broken/missing article images
in batches using media_engine.py and emit data/media_backfill_report.md.
"""

from __future__ import annotations

import argparse
from pathlib import Path
import sys
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from common import (  # noqa: E402
    ARTICLES_PATH,
    DATA_DIR,
    IMAGES_DIR,
    USED_MEDIA_PATH,
    load_json,
    load_site_config,
    now_utc_iso,
    save_json,
)
from media_engine import _needs_clean_image, resolve_article_image  # noqa: E402

REPORT_PATH = DATA_DIR / "media_backfill_report.md"


def write_backfill_report(rows: list[dict[str, Any]], total_candidates: int) -> None:
    """Write human-readable verification report to data/media_backfill_report.md."""
    succeeded = sum(1 for r in rows if r["status"] == "resolved")
    lines = [
        "# Clean Media Backfill Report",
        "",
        f"- Generated at: `{now_utc_iso()}`",
        f"- Candidates needing images: **{total_candidates}**",
        f"- Processed in this batch: **{len(rows)}**",
        f"- Successfully resolved: **{succeeded}**",
        "",
        "| Slug / ID | Status | Source | License | Local Image | Size (KB) |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for row in rows:
        lines.append(
            f"| `{row['slug']}` | {row['status']} | {row['source']} | "
            f"`{row['license']}` | `{row['image']}` | {row['size_kb']} |"
        )
    if not rows:
        lines.append("| _none_ | skipped | - | - | - | 0 |")
    REPORT_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    """Run batch image backfill for existing published articles."""
    parser = argparse.ArgumentParser(description="Backfill clean local images.")
    parser.add_argument("--limit", type=int, default=20, help="Max articles to process.")
    args = parser.parse_args()

    IMAGES_DIR.mkdir(parents=True, exist_ok=True)
    config = load_site_config()
    utm_source = (config.get("promo") or {}).get("utm_source") or "your-news-brand"

    articles: list[dict[str, Any]] = load_json(ARTICLES_PATH, [])
    used_urls = set(load_json(USED_MEDIA_PATH, []))

    targets = [a for a in articles if _needs_clean_image(a)]
    batch = targets[: max(0, args.limit)]

    report_rows: list[dict[str, Any]] = []
    for art in batch:
        ok = resolve_article_image(art, used_urls=used_urls, utm_source=utm_source)
        report_rows.append(
            {
                "slug": art.get("slug") or art.get("id") or "unknown",
                "status": "resolved" if ok else "failed",
                "source": art.get("image_credit_source", "-") if ok else "-",
                "license": art.get("image_license", "-") if ok else "-",
                "image": art.get("image", "-") if ok else "-",
                "size_kb": round((art.get("image_size_bytes") or 0) / 1024, 1) if ok else 0,
            }
        )

    save_json(ARTICLES_PATH, articles)
    save_json(USED_MEDIA_PATH, sorted(used_urls))
    write_backfill_report(report_rows, total_candidates=len(targets))
    print(f"[backfill_clean_images] Processed {len(batch)} articles; report written to {REPORT_PATH.name}.")


if __name__ == "__main__":
    main()
