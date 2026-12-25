"""
write_articles.py — Turn a few pending RSS items per day into short, attributed
news briefs that state only what the feed summary states. The feed gives us one
or two sentences, so anything longer would have to be invented.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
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
    record_step_status,
    save_json,
    strip_html_text,
)
from editorial_guard import broken_names, unsupported_figures, validate_article  # noqa: E402
from fact_check import find_contradictions  # noqa: E402
from gemini_client import CALL_STATS, GeminiError, generate_json, get_gemini_key_pool  # noqa: E402

MAX_BRIEF_WORDS = 180
SKIP_TITLE_PREFIXES = ("almanac", "full transcript", "transcript", "face the nation", "how to watch")


def _parse_utc(value: Any) -> datetime:
    """Parse an ISO timestamp; unknown values sort as very old."""
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return datetime.min.replace(tzinfo=timezone.utc)


def _is_usable(item: dict[str, Any], cutoff: datetime, min_summary_words: int) -> bool:
    """Keep fresh items whose feed summary carries enough facts for a brief."""
    if _parse_utc(item.get("published_at")) < cutoff:
        return False
    if str(item.get("source_title") or "").lower().startswith(SKIP_TITLE_PREFIXES):
        return False
    return count_words(item.get("rss_summary") or "") >= min_summary_words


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


def _build_article_prompt(item: dict[str, Any]) -> str:
    """Construct the structured JSON prompt for one attributed news brief."""
    return (
        "Write a short news brief for US readers from the news item below.\n\n"
        f"Source outlet: {item.get('source_name', 'the source')}\n"
        f"Original headline: {item.get('source_title') or item.get('title')}\n"
        f"Outlet's summary: {item.get('rss_summary', '')}\n\n"
        "Requirements:\n"
        "- The headline and summary above are ALL the facts you have. Do not add names, numbers, quotes, dates, "
        "causes, reactions or background that are not in them.\n"
        "- 60-120 words in 2 short paragraphs, using only <p> tags. Shorter is fine, even one paragraph; never pad, never say that details are missing, and never add what the news may mean or lead to.\n"
        "- Name the source outlet in the first paragraph (e.g. 'according to NPR News').\n"
        "- Plain, neutral wording. Never write 'the summary notes' or 'the story says'; state the fact itself. Do not claim any reporting, testing or interviews of our own.\n"
        "- New headline in your own words, 40-100 characters. Copy names of people, companies, laws and programs "
        "exactly as written: 'Trump Accounts' is a program, never 'Trump's accounts'.\n\n"
        "Return valid JSON with exact keys:\n"
        '{"title": "string", "summary": "one sentence, max 160 chars", "body_html": "<p>...</p><p>...</p>", '
        '"tags": ["tag1", "tag2", "tag3"]}'
    )


def _legacy_briefs(articles: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    """Pick old over-long news rewrites, which added details their feed summary never had."""
    return [
        a
        for a in articles
        if a.get("status") == "published"
        and a.get("article_type") == "news"
        and a.get("rss_summary")
        and count_words(a.get("body_html") or "") > MAX_BRIEF_WORDS
        and int(a.get("rewrite_attempts") or 0) < 5
    ][:limit]


def _publish_brief(item: dict[str, Any], articles: list[dict[str, Any]]) -> bool:
    """Write one checked brief into item. A published item keeps its URL; a failed one is left as it was."""
    is_rewrite = item.get("status") == "published"
    attempts_key = "rewrite_attempts" if is_rewrite else "write_attempts"
    source_text = f"{item.get('source_title') or ''}. {item.get('rss_summary') or ''}"
    try:
        result = generate_json(
            _build_article_prompt(item),
            system_instruction="You are a careful news editor. Never state a fact that is not in the input. Output strict JSON only.",
            temperature=0.2,
            max_output_tokens=2048,
        )
        if not isinstance(result, dict):
            raise GeminiError("unexpected JSON payload type")
        candidate = {
            **item,
            "title": strip_html_text(str(result.get("title") or "")),
            "summary": strip_html_text(str(result.get("summary") or ""))[:240],
            "body_html": str(result.get("body_html") or "").strip(),
            "tags": [strip_html_text(str(t)) for t in (result.get("tags") or []) if str(t).strip()][:6],
        }
        draft_text = f"{candidate['title']}. {candidate['summary']} {strip_html_text(candidate['body_html'])}"
        _, reasons = validate_article(
            candidate, existing_articles=articles, min_words=30, max_words=MAX_BRIEF_WORDS, min_paragraphs=1
        )
        invented = unsupported_figures(draft_text, source_text)
        if invented:
            reasons.append(f"Numbers not in the source: {', '.join(invented)}")
        changed = broken_names(draft_text, source_text)
        if changed:
            reasons.append(f"Names changed from the source: {', '.join(changed)}")
        if not reasons:
            reasons = find_contradictions(draft_text, f"{item.get('source_name')}: {source_text}")
    except GeminiError as exc:
        print(f"[write_articles] Gemini error for {item.get('id')}: {exc}")
        return False

    if reasons:
        print(f"[write_articles] Rejected {item.get('id')}: {'; '.join(reasons)}")
        item[attempts_key] = int(item.get(attempts_key) or 0) + 1
        item["last_guard_reasons"] = reasons
        if not is_rewrite and item[attempts_key] >= 3:
            item["status"] = "rejected"
        return False

    item.update(candidate)
    item.pop("key_takeaways", None)
    item.pop("last_guard_reasons", None)
    item["body"] = strip_html_text(candidate["body_html"])
    if is_rewrite:
        item["revised_at"] = now_utc_iso()
        return True
    unique_seed = item.get("canonical_source_url") or item.get("source_url") or item.get("id") or candidate["title"]
    item["slug"] = build_fixed_slug(candidate["title"], str(unique_seed))
    item["url"] = f"/articles/{item['slug']}/"
    item["status"] = "published"
    item["written_at"] = now_utc_iso()
    item["needs_image"] = True
    return True


def main() -> None:
    """Publish up to the daily cap of attributed news briefs."""
    keys = get_gemini_key_pool()
    if not keys:
        print("[write_articles] No Gemini API keys configured; skipping generation.")
        return

    config = load_site_config()
    news_cfg = config.get("news_briefs") or {}
    category_order = [
        str(c.get("slug")) for c in (config.get("categories") or []) if isinstance(c, dict) and c.get("slug")
    ]
    articles: list[dict[str, Any]] = load_json(ARTICLES_PATH, [])

    now = datetime.now(timezone.utc)
    published_today = sum(
        1
        for a in articles
        if a.get("status") == "published"
        and a.get("article_type") == "news"
        and _parse_utc(a.get("written_at")) >= now - timedelta(hours=24)
    )
    limit = min(int(news_cfg.get("max_per_run", 2)), int(news_cfg.get("max_per_day", 4)) - published_today)
    cutoff = now - timedelta(hours=int(news_cfg.get("max_age_hours", 36)))
    min_summary_words = int(news_cfg.get("min_summary_words", 25))
    pending = [
        a for a in articles if a.get("status") == "pending" and _is_usable(a, cutoff, min_summary_words)
    ]
    legacy = _legacy_briefs(articles, int(news_cfg.get("rewrites_per_run", 6)))
    if (limit <= 0 or not pending) and not legacy:
        print("[write_articles] Nothing to write: daily cap reached or no usable items.")
        return

    batch = _select_balanced_pending(pending, category_order, limit)
    written = sum(_publish_brief(item, articles) for item in batch)
    rewritten = sum(_publish_brief(item, articles) for item in legacy)

    save_json(ARTICLES_PATH, articles)
    record_step_status("news_briefs", published=written, gemini_stats=CALL_STATS)
    print(f"[write_articles] Published {written} of {len(batch)} new briefs; shortened {rewritten} of {len(legacy)} old ones.")


if __name__ == "__main__":
    main()
