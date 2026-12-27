"""
editorial_guard.py — Quality gate that checks generated drafts against
AI cliches, HTML paragraph structure, word count, source attribution,
and near-duplicate headlines.
"""

from __future__ import annotations

from difflib import SequenceMatcher
from pathlib import Path
import re
import sys
from typing import Any

from bs4 import BeautifulSoup

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from common import count_words, strip_html_text  # noqa: E402

BANNED_AI_PHRASES = (
    "in today's fast-paced world",
    "delve into",
    "it is important to note that",
    "tapestry of",
    "in conclusion, it is clear",
    "navigating the complexities of",
    "a testament to",
    "game-changer",
    "ever-evolving landscape",
    "unlock the power of",
)

# The pipeline has no testing lab and no human reporter, so copy must never claim one.
FALSE_EXPERIENCE_RE = re.compile(
    r"\b(as an? (?:[a-z]+ ){0,3}(?:journalist|editor|reporter|expert)|"
    r"(?:i|we)(?:'ve| have)? (?:personally )?(?:tested|reviewed|interviewed|spoke|evaluated)|"
    r"in our (?:tests?|testing|lab|experience)|our (?:reporters?|experts?|testers?))\b",
    re.IGNORECASE,
)
_FIGURE_RE = re.compile(r"\$\s?\d[\d,]*(?:\.\d+)?|\d[\d,]*(?:\.\d+)?\s?(?:%|percent\b)|\d{1,3}(?:,\d{3})+", re.IGNORECASE)
_NUMBER_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")

_NAME_RE = re.compile(r"\b[A-Z][\w-]*(?: [A-Z][\w-]*)+")
_NOT_NAME_STARTS = {"a", "an", "the", "and", "but", "in", "on", "at", "for", "how", "why", "what", "when", "who", "as", "is"}
_CALENDAR_WORDS = {
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday", "january", "february", "march",
    "april", "may", "june", "july", "august", "september", "october", "november", "december",
}

NEAR_DUPLICATE_THRESHOLD = 0.82


def _number_set(text: str) -> set[str]:
    """Return every number in text, without thousands separators."""
    return {m.replace(",", "").rstrip(".") for m in _NUMBER_RE.findall(text or "")}


def unsupported_figures(body_html: str, source_text: str, *, money_and_percent_only: bool = False) -> list[str]:
    """List numbers in the copy that do not appear anywhere in the source text."""
    plain = strip_html_text(body_html)
    known = _number_set(source_text)
    pattern = _FIGURE_RE if money_and_percent_only else _NUMBER_RE
    missing = [m.strip() for m in pattern.findall(plain) if not _number_set(m) <= known]
    return sorted(set(missing))


def broken_names(draft_text: str, source_text: str) -> list[str]:
    """List multi-word source names whose words all appear in the draft, but never together.

    'Trump Accounts' in the source and "Trump Children's Accounts" in the draft is a changed name.
    """
    draft = re.sub(r"\s+", " ", re.sub(r"[^\w\s-]", " ", draft_text.lower()))
    draft_words = set(draft.split())
    broken: list[str] = []
    for match in _NAME_RE.findall(source_text):
        words = match.split()
        while words and words[0].lower() in _NOT_NAME_STARTS:
            words = words[1:]
        # "the Senate Thursday" is a name followed by a day, not one name.
        while words and words[-1].lower() in _CALENDAR_WORDS:
            words = words[:-1]
        name = " ".join(words)
        if 2 <= len(words) <= 4 and {w.lower() for w in words} <= draft_words and name.lower() not in draft:
            broken.append(name)
    return sorted(set(broken))


def _normalize_headline(title: str) -> str:
    """Normalize headline tokens for near-duplicate comparison."""
    return re.sub(r"[^a-z0-9\s]+", "", (title or "").lower()).strip()


def is_near_duplicate_title(
    title: str,
    existing_articles: list[dict[str, Any]],
    *,
    current_id: str | None = None,
    threshold: float = NEAR_DUPLICATE_THRESHOLD,
) -> tuple[bool, str | None]:
    """Return (is_dup, matched_title) if title closely matches an existing article."""
    norm_new = _normalize_headline(title)
    if not norm_new:
        return False, None

    new_tokens = set(norm_new.split())
    for other in existing_articles:
        if current_id and (other.get("id") == current_id or other.get("slug") == current_id):
            continue
        if other.get("status") == "rejected":
            continue
        other_title = (other.get("title") or "").strip()
        norm_other = _normalize_headline(other_title)
        if not norm_other:
            continue
        if norm_new == norm_other:
            return True, other_title

        seq_ratio = SequenceMatcher(None, norm_new, norm_other).ratio()
        other_tokens = set(norm_other.split())
        union = new_tokens | other_tokens
        jaccard = (len(new_tokens & other_tokens) / len(union)) if union else 0.0
        if seq_ratio >= threshold or jaccard >= threshold:
            return True, other_title

    return False, None


def validate_article(
    article: dict[str, Any],
    existing_articles: list[dict[str, Any]] | None = None,
    *,
    min_words: int | None = None,
    max_words: int | None = None,
    require_attribution: bool | None = None,
    min_paragraphs: int = 2,
) -> tuple[bool, list[str]]:
    """Validate an article payload and return (is_valid, reasons)."""
    reasons: list[str] = []
    title = (article.get("title") or "").strip()
    body_html = (article.get("body_html") or article.get("body") or "").strip()

    if len(title) < 15:
        reasons.append("Title too short (< 15 chars)")
    elif len(title) > 160:
        reasons.append("Title too long (> 160 chars)")

    effective_min = min_words if min_words is not None else int(article.get("min_words") or 150)
    effective_max = max_words if max_words is not None else article.get("max_words")

    words = count_words(body_html)
    if words < effective_min:
        reasons.append(f"Body word count ({words}) below minimum ({effective_min})")
    if effective_max is not None and words > int(effective_max):
        reasons.append(f"Body word count ({words}) exceeds maximum ({effective_max})")

    # Check HTML paragraph structure and reject hotlinked images/scripts
    soup = BeautifulSoup(body_html, "html.parser")
    if soup.find("img") is not None:
        reasons.append("Body contains forbidden <img> hotlink tag")
    if soup.find("script") is not None:
        reasons.append("Body contains forbidden <script> tag")

    paragraphs = [p for p in soup.find_all("p") if len(p.get_text(strip=True)) > 0]
    if len(paragraphs) < min_paragraphs:
        reasons.append(f"Body must contain at least {min_paragraphs} HTML <p> paragraph(s)")

    plain_lower = strip_html_text(body_html).lower()
    for phrase in BANNED_AI_PHRASES:
        if phrase in plain_lower:
            reasons.append(f"Contains banned AI phrase: {phrase}")

    claim = FALSE_EXPERIENCE_RE.search(plain_lower)
    if claim:
        reasons.append(f"Claims first-hand experience the site does not have: {claim.group(0)}")

    # Source attribution check for wire-derived news items
    is_news = (article.get("article_type") or "news") == "news"
    must_attribute = require_attribution if require_attribution is not None else (
        is_news and bool(article.get("source_name") or article.get("source_url"))
    )
    if must_attribute:
        source_name = (article.get("source_name") or "").strip()
        source_url = (article.get("source_url") or "").strip()
        has_source_mention = bool(source_name and source_name.lower() in plain_lower)
        has_source_link = bool(source_url and source_url in body_html)
        if not (has_source_mention or has_source_link):
            reasons.append(f"Missing source attribution for {source_name or 'primary source'}")

    if existing_articles:
        is_dup, matched = is_near_duplicate_title(
            title,
            existing_articles,
            current_id=article.get("id") or article.get("slug"),
        )
        if is_dup:
            reasons.append(f"Near-duplicate title matches existing article: {matched}")

    return len(reasons) == 0, reasons


if __name__ == "__main__":
    print("[editorial_guard] Ready.")
