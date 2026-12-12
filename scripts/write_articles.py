"""
write_articles.py — Rewrite up to 5 pending RSS items per run into original
reporting across 5 rotating editorial styles via gemini_client.generate_json,
validated by editorial_guard.py and assigned deterministic slugs.
"""

from __future__ import annotations

from pathlib import Path
import sys
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from build_seo import build_fixed_slug  # noqa: E402
from common import (  # noqa: E402
    ARTICLES_PATH,
    load_json,
    load_site_config,
    now_utc_iso,
    save_json,
    strip_html_text,
)
from editorial_guard import validate_article  # noqa: E402
from gemini_client import THINKING_CONFIG, GeminiError, generate_json, get_gemini_key_pool  # noqa: E402

MAX_ITEMS_PER_RUN = 5

STYLE_GUIDANCE = {
    "investigative_brief": "Write a crisp investigative brief highlighting key facts, timeline, and open questions.",
    "consumer_impact": "Focus on how this development affects US households, budgets, privacy, or daily decisions.",
    "policy_breakdown": "Explain the regulatory, legal, or institutional mechanics clearly for general readers.",
    "practical_checklist": "Summarize the story and include a short practical reader action checklist using <ul><li>.",
    "trend_analysis": "Place the event in a broader US industry or economic trend without hype or speculation.",
}


def _choose_style(styles: list[str], index: int) -> str:
    """Rotate deterministically across the 5 configured editorial styles."""
    if not styles:
        return "consumer_impact"
    return styles[index % len(styles)]


def _select_balanced_pending(
    pending: list[dict[str, Any]],
    category_order: list[str],
    limit: int,
) -> list[dict[str, Any]]:
    """Select pending articles round-robin across categories (newest first per niche)."""
    if not pending or limit <= 0:
        return []

    buckets: dict[str, list[dict[str, Any]]] = {}
    for item in pending:
        cat = str(item.get("category") or "us-daily").strip() or "us-daily"
        buckets.setdefault(cat, []).append(item)

    for cat in buckets:
        buckets[cat].sort(key=lambda a: str(a.get("published_at") or a.get("fetched_at") or ""), reverse=True)

    ordered_cats = [c for c in category_order if c in buckets]
    for cat in buckets:
        if cat not in ordered_cats:
            ordered_cats.append(cat)

    selected: list[dict[str, Any]] = []
    while len(selected) < limit and any(buckets.values()):
        progressed = False
        for cat in ordered_cats:
            if len(selected) >= limit:
                break
            queue = buckets.get(cat)
            if queue:
                selected.append(queue.pop(0))
                progressed = True
        if not progressed:
            break
    return selected


def _build_article_prompt(item: dict[str, Any], style: str, site_name: str) -> str:
    """Construct the structured JSON prompt for rewriting an RSS item."""
    guidance = STYLE_GUIDANCE.get(style, "Write clear, accurate, original US news analysis.")
    return (
        f"You are a senior US newsroom editor at {site_name}.\n"
        f"Editorial style: {style} — {guidance}\n\n"
        f"Source outlet: {item.get('source_name', 'US Wire')}\n"
        f"Source URL: {item.get('source_url', '')}\n"
        f"Category: {item.get('category', 'us-daily')}\n"
        f"Original headline: {item.get('source_title') or item.get('title')}\n"
        f"Wire summary: {item.get('rss_summary', '')}\n\n"
        "Requirements:\n"
        "- Write an original, engaging US-English headline (50-110 chars), NOT copied verbatim from the source.\n"
        "- Write 320-520 words of original reporting formatted as clean HTML using only <p>, <h2>, <ul>, <li> tags.\n"
        "- NEVER include <img>, <script>, markdown syntax, or unverified facts beyond the wire summary.\n"
        "- Explicitly attribute the reporting to the source outlet name inside the article body (e.g., 'according to NPR News').\n"
        "- Avoid AI clichés like 'delve into', 'tapestry of', 'in today's fast-paced world', or 'game-changer'.\n\n"
        "Return valid JSON with exact keys:\n"
        '{\n'
        '  "title": "string",\n'
        '  "summary": "1-2 sentence meta description (120-165 chars)",\n'
        '  "body_html": "<p>...</p><h2>...</h2><p>...</p>",\n'
        '  "key_takeaways": ["bullet 1", "bullet 2", "bullet 3"],\n'
        '  "tags": ["tag1", "tag2", "tag3"]\n'
        '}'
    )


def main() -> None:
    """Process up to 5 pending RSS items into published editorial articles."""
    keys = get_gemini_key_pool()
    if not keys:
        print("[write_articles] No Gemini API keys configured; skipping generation.")
        return

    config = load_site_config()
    styles = config.get("editorial_styles") or list(STYLE_GUIDANCE.keys())
    category_order = [
        str(c.get("slug")) for c in (config.get("categories") or []) if isinstance(c, dict) and c.get("slug")
    ]
    site_name = config.get("site_name", "BrightLife Wire")
    articles: list[dict[str, Any]] = load_json(ARTICLES_PATH, [])

    pending = [a for a in articles if a.get("status") == "pending"]
    if not pending:
        print("[write_articles] No pending articles to process.")
        return

    batch = _select_balanced_pending(pending, category_order, MAX_ITEMS_PER_RUN)
    published_count = sum(1 for a in articles if a.get("status") == "published")
    written = 0

    for item in batch:
        style = _choose_style(styles, published_count + written)
        prompt = _build_article_prompt(item, style, site_name)

        try:
            result = generate_json(
                prompt,
                system_instruction="You are an authoritative US digital news editor. Output strict JSON only.",
                temperature=0.45,
                max_output_tokens=2048,
            )
        except GeminiError as exc:
            print(f"[write_articles] Gemini error for {item.get('id')}: {exc}")
            item["write_attempts"] = int(item.get("write_attempts") or 0) + 1
            continue

        if not isinstance(result, dict):
            print(f"[write_articles] Unexpected JSON payload type for {item.get('id')}.")
            continue

        candidate = {
            **item,
            "title": strip_html_text(str(result.get("title") or item.get("title") or "")),
            "summary": strip_html_text(str(result.get("summary") or ""))[:240],
            "body_html": str(result.get("body_html") or "").strip(),
            "key_takeaways": [
                strip_html_text(str(t)) for t in (result.get("key_takeaways") or []) if str(t).strip()
            ][:5],
            "tags": [strip_html_text(str(t)) for t in (result.get("tags") or []) if str(t).strip()][:6],
            "editorial_style": style,
        }

        is_valid, reasons = validate_article(candidate, existing_articles=articles, min_words=180)
        if not is_valid:
            print(f"[write_articles] Guard rejected {item.get('id')}: {'; '.join(reasons)}")
            item["write_attempts"] = int(item.get("write_attempts") or 0) + 1
            item["last_guard_reasons"] = reasons
            if item["write_attempts"] >= 3:
                item["status"] = "rejected"
            continue

        unique_seed = item.get("canonical_source_url") or item.get("source_url") or item.get("id") or candidate["title"]
        slug = build_fixed_slug(candidate["title"], str(unique_seed))

        item.update(candidate)
        item["slug"] = slug
        item["url"] = f"/articles/{slug}/"
        item["body"] = strip_html_text(candidate["body_html"])
        item["status"] = "published"
        item["written_at"] = now_utc_iso()
        item["needs_image"] = True
        written += 1

    save_json(ARTICLES_PATH, articles)
    print(f"[write_articles] Processed {len(batch)} balanced pending items; published {written}.")


if __name__ == "__main__":
    main()
