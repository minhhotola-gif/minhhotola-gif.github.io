"""
publish_niche_seo.py — Generate 1 deep evergreen SEO article per day
(800-1,050 words, structured <h2> headings + actionable reader checklist)
from seed_topics in config/site_config.json.
"""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
import sys
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from build_seo import build_fixed_slug  # noqa: E402
from common import (  # noqa: E402
    ARTICLES_PATH,
    count_words,
    load_json,
    load_site_config,
    now_utc_iso,
    save_json,
    strip_html_text,
    today_in_tz,
)
from editorial_guard import validate_article  # noqa: E402
from gemini_client import GeminiError, generate_json, get_gemini_key_pool  # noqa: E402

MIN_WORDS = 800
MAX_WORDS = 1050


def _already_published_today(articles: list[dict[str, Any]], tz_name: str) -> bool:
    """Check whether an evergreen_seo article was already published today."""
    today = today_in_tz(tz_name)
    for art in articles:
        if art.get("article_type") != "evergreen_seo" or art.get("status") != "published":
            continue
        pub_date = (art.get("published_at") or art.get("written_at") or "")[:10]
        if pub_date == today:
            return True
    return False


def _select_next_topic(seed_topics: list[dict[str, Any]], articles: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Pick the next seed topic that has not yet been published."""
    if not seed_topics:
        return None
    used_ids = {
        a.get("seed_topic_id")
        for a in articles
        if a.get("article_type") == "evergreen_seo" and a.get("status") == "published" and a.get("seed_topic_id")
    }
    for topic in seed_topics:
        if topic.get("id") not in used_ids:
            return topic
    # All topics covered once — cycle deterministically by published count
    seo_count = sum(1 for a in articles if a.get("article_type") == "evergreen_seo")
    return seed_topics[seo_count % len(seed_topics)]


def _build_seo_prompt(topic: dict[str, Any], site_name: str, min_words: int, max_words: int) -> str:
    """Build prompt for an 800-1,050 word evergreen US affiliate SEO guide."""
    keywords = ", ".join(topic.get("target_keywords") or [])
    return (
        f"You are an expert consumer-research editor at {site_name}.\n"
        f"Write a comprehensive, evergreen US reader guide on:\n"
        f"Topic: {topic.get('title')}\n"
        f"Category: {topic.get('category', 'us-daily')}\n"
        f"Target SEO keywords (use naturally): {keywords}\n\n"
        "Strict requirements:\n"
        f"- Word count MUST be strictly between {min_words} and {max_words} words (target 920-980 words — do NOT stop below {min_words}).\n"
        "- Format body_html cleanly using <h2>, <p>, <ul>, <li> tags only (no <img>, no <script>, no markdown).\n"
        "- Include 4-5 clear <h2> sections covering practical evaluation criteria, US buyer trade-offs, cost/savings math, and setup mistakes to avoid.\n"
        "- Include a dedicated <h2>Actionable Buyer & Setup Checklist</h2> section with a <ul> of 6-8 concrete steps.\n"
        "- Neutral, authoritative consumer journalism tone. Avoid AI clichés like 'delve into', 'tapestry of', 'in today's fast-paced world', or 'game-changer'.\n\n"
        "Return valid JSON with exact keys:\n"
        '{\n'
        '  "title": "compelling SEO headline",\n'
        '  "summary": "1-2 sentence meta description (130-165 chars)",\n'
        '  "body_html": "<p>...</p><h2>...</h2>...",\n'
        '  "key_takeaways": ["takeaway 1", "takeaway 2", "takeaway 3"],\n'
        '  "tags": ["tag1", "tag2", "tag3", "tag4"]\n'
        '}'
    )


def main() -> None:
    """Entry point for daily evergreen niche SEO article publishing."""
    parser = argparse.ArgumentParser(description="Publish 1 daily evergreen niche SEO guide.")
    parser.add_argument("--force", action="store_true", help="Publish even if today's SEO quota is already met.")
    args = parser.parse_args()

    keys = get_gemini_key_pool()
    if not keys:
        print("[publish_niche_seo] No Gemini API keys configured; skipping.")
        return

    config = load_site_config()
    seo_cfg = config.get("niche_seo") or {}
    daily_count = int(seo_cfg.get("daily_count", 1))
    min_words = int(seo_cfg.get("min_words", MIN_WORDS))
    max_words = int(seo_cfg.get("max_words", MAX_WORDS))
    seed_topics = seo_cfg.get("seed_topics") or []
    tz_name = config.get("target_timezone", "America/New_York")
    site_name = config.get("site_name", "Your News Brand")

    if daily_count <= 0 or not seed_topics:
        print("[publish_niche_seo] Niche SEO disabled or no seed_topics configured.")
        return

    articles: list[dict[str, Any]] = load_json(ARTICLES_PATH, [])
    if not args.force and _already_published_today(articles, tz_name):
        print("[publish_niche_seo] Daily evergreen SEO guide already published today.")
        return

    topic = _select_next_topic(seed_topics, articles)
    if not topic:
        print("[publish_niche_seo] No seed topic available.")
        return

    prompt = _build_seo_prompt(topic, site_name, min_words, max_words)
    try:
        result = generate_json(
            prompt,
            system_instruction="You are a senior US consumer affairs journalist. Output strict JSON only.",
            temperature=0.45,
            max_output_tokens=4096,
        )
    except GeminiError as exc:
        print(f"[publish_niche_seo] Gemini error: {exc}")
        return

    if not isinstance(result, dict):
        print("[publish_niche_seo] Unexpected non-dict JSON from Gemini.")
        return

    title = strip_html_text(str(result.get("title") or topic.get("title") or ""))
    body_html = str(result.get("body_html") or "").strip()
    words = count_words(body_html)

    # Up to 2 targeted length adjustment passes if Gemini missed the 800-1,050 window
    target_mid = (min_words + max_words) // 2
    for attempt in range(2):
        if min_words <= words <= max_words:
            break
        if words < min_words:
            gap = target_mid - words
            delta_instruction = (
                f"Expand the article by roughly {gap} words (strictly targeting {target_mid} words, "
                f"never under {min_words} or over {max_words}) by adding concrete US household cost numbers, "
                f"specific feature comparisons, and practical step explanations."
            )
        else:
            excess = words - target_mid
            delta_instruction = (
                f"Trim roughly {excess} redundant words so the prose stays strictly between "
                f"{min_words} and {max_words} words (target ~{target_mid} words)."
            )
        adjust_prompt = (
            f"Revise the following HTML article (currently {words} words). {delta_instruction} "
            f"Preserve all <h2> sections, the actionable <ul> checklist, and neutral US consumer journalism tone.\n\n"
            f"Return JSON {{\"body_html\": \"...\"}}.\n\n{body_html}"
        )
        try:
            adjusted = generate_json(adjust_prompt, temperature=0.35, max_output_tokens=4096)
            if isinstance(adjusted, dict) and adjusted.get("body_html"):
                body_html = str(adjusted["body_html"]).strip()
                words = count_words(body_html)
        except GeminiError:
            break

    now_iso = now_utc_iso()
    seed_id = str(topic.get("id") or title)
    unique_seed = f"seo:{seed_id}:{now_iso[:10]}"
    slug = build_fixed_slug(title, unique_seed)
    item_id = hashlib.sha256(unique_seed.encode("utf-8")).hexdigest()[:16]

    article = {
        "id": item_id,
        "seed_topic_id": seed_id,
        "slug": slug,
        "url": f"/articles/{slug}/",
        "title": title,
        "summary": strip_html_text(str(result.get("summary") or ""))[:240],
        "body_html": body_html,
        "body": strip_html_text(body_html),
        "key_takeaways": [
            strip_html_text(str(t)) for t in (result.get("key_takeaways") or []) if str(t).strip()
        ][:5],
        "tags": [strip_html_text(str(t)) for t in (result.get("tags") or []) if str(t).strip()][:6],
        "category": topic.get("category", "us-daily"),
        "source_name": f"{site_name} Consumer Desk",
        "source_url": "",
        "editorial_style": "practical_checklist",
        "article_type": "evergreen_seo",
        "published_at": now_iso,
        "written_at": now_iso,
        "status": "published",
        "needs_image": True,
    }

    is_valid, reasons = validate_article(
        article,
        existing_articles=articles,
        min_words=min_words,
        max_words=max_words,
        require_attribution=False,
    )
    if not is_valid:
        print(f"[publish_niche_seo] Guard rejected SEO draft: {'; '.join(reasons)}")
        return

    articles.append(article)
    save_json(ARTICLES_PATH, articles)
    print(f"[publish_niche_seo] Published evergreen SEO article '{title}' ({count_words(body_html)} words) -> /articles/{slug}/")


if __name__ == "__main__":
    main()
