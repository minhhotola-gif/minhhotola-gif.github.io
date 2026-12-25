"""
media_engine.py — 3-step DMCA-safe image pipeline:
1. Gemini Text JSON routes wikipedia_person / stock_photo / ai_illustration
   with is_politician_or_real_person guard and 2-3 English queries.
2. Fetches up to 4 landscape candidates (deduped via data/used_media_urls.json) from 6 clean sources:
   Wikimedia Commons/Wikipedia, Unsplash (rate-capped + download_location + UTM credit),
   Openverse (strict {cc0, pdm, by, by-sa}, rejecting nc/nd), Pixabay, DVIDS, NASA (year_start=2015).
   Never uses AI for politicians/real people. Runs Gemini Vision 2-round filter returning index or -1.
3. Pillow center-crop resize to 1200x675px, iterative JPEG compression < 200KB into
   assets/images/<hash>.jpg, and records URL in data/used_media_urls.json.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import io
import os
from pathlib import Path
import re
import sys
import time
from typing import Any

from dotenv import load_dotenv
from PIL import Image, ImageOps
import requests

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from common import (  # noqa: E402
    ARTICLES_PATH,
    IMAGES_DIR,
    USED_MEDIA_PATH,
    load_json,
    load_site_config,
    normalize_url,
    save_json,
)
from gemini_client import GeminiError, generate_json, generate_vision_json, get_gemini_key_pool  # noqa: E402

load_dotenv()

ALLOWED_LICENSES = {"cc0", "pdm", "by", "by-sa"}
DISALLOWED_LICENSE_TOKENS = ("nc", "nd")
IMAGE_WIDTH = 1200
IMAGE_HEIGHT = 675
MAX_IMAGE_BYTES = 200 * 1024
MAX_CANDIDATES = 4
HTTP_TIMEOUT = 20
USER_AGENT = "BrightLifeWireMediaBot/2.0 (https://brightlifewire.live/dmca.html)"

MAX_UNSPLASH_CALLS_PER_RUN = 15
_unsplash_calls_this_run = 0


@dataclass
class MediaCandidate:
    """Normalized candidate image from a verified clean media source."""

    source: str
    image_url: str
    page_url: str
    author: str
    license_code: str
    title: str = ""
    download_location: str = ""
    raw_bytes: bytes = b""
    width: int = 0
    height: int = 0


def normalize_wikimedia_license(raw_license: str) -> str:
    """Normalize Wikimedia LicenseShortName into Openverse-compatible license token."""
    text = (raw_license or "").strip().lower()
    if not text:
        return ""
    if "noncommercial" in text or "-nc" in text or " nc" in text:
        return "by-nc"
    if "noderivs" in text or "no-derivatives" in text or "-nd" in text or " nd" in text:
        return "by-nd"
    if "cc0" in text or "cc-zero" in text:
        return "cc0"
    if "public domain" in text or "pd-" in text or text == "pd" or "usgov" in text:
        return "pdm"
    if "cc-by-sa" in text or "cc by-sa" in text:
        return "by-sa"
    if "cc-by" in text or "cc by" in text:
        return "by"
    return text


def is_license_allowed(license_code: str) -> bool:
    """Strictly allow only commercial-safe licenses (cc0, pdm, by, by-sa)."""
    normalized = (license_code or "").strip().lower()
    if any(token in normalized for token in DISALLOWED_LICENSE_TOKENS):
        return False
    return normalized in ALLOWED_LICENSES


def _download_valid_landscape(url: str) -> tuple[bytes, int, int] | None:
    """Download image URL and validate that it is a valid landscape image."""
    if not url or not url.startswith(("https://", "http://")):
        return None
    try:
        resp = requests.get(
            url,
            headers={"User-Agent": USER_AGENT},
            timeout=HTTP_TIMEOUT,
        )
        resp.raise_for_status()
        raw = resp.content
        if len(raw) < 4096:
            return None
        with Image.open(io.BytesIO(raw)) as img:
            w, h = img.size
            if w < 600 or h < 330 or w <= h:
                return None
            return raw, w, h
    except Exception:
        return None


def _make_vision_preview(raw_bytes: bytes) -> bytes:
    """Resize candidate to compact JPEG preview for fast Gemini Vision screening."""
    with Image.open(io.BytesIO(raw_bytes)) as img:
        rgb = img.convert("RGB")
        rgb.thumbnail((640, 360), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        rgb.save(buf, format="JPEG", quality=75, optimize=True)
        return buf.getvalue()


def compress_to_local_jpeg(raw_bytes: bytes, dest_path: Path) -> int:
    """Center-crop resize to 1200x675px and iteratively compress below 200KB."""
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(io.BytesIO(raw_bytes)) as img:
        rgb = img.convert("RGB")
        fitted = ImageOps.fit(rgb, (IMAGE_WIDTH, IMAGE_HEIGHT), method=Image.Resampling.LANCZOS)

        data = b""
        for quality in (88, 82, 76, 70, 64, 58, 52, 46, 40):
            buf = io.BytesIO()
            fitted.save(buf, format="JPEG", quality=quality, optimize=True, progressive=True)
            data = buf.getvalue()
            if len(data) <= MAX_IMAGE_BYTES:
                break

        dest_path.write_bytes(data)
        return len(data)


def route_media_query(article: dict[str, Any]) -> dict[str, Any]:
    """Step 1: Route article to wikipedia_person / stock_photo / ai_illustration."""
    title = (article.get("title") or "").strip()
    summary = (article.get("summary") or article.get("rss_summary") or "").strip()
    category = (article.get("category") or "us-daily").strip()

    fallback_query = " ".join(re.findall(r"[A-Za-z0-9]+", title)[:5]) or category.replace("-", " ")
    default_plan = {
        "route": "stock_photo",
        "is_politician_or_real_person": False,
        "person_name": "",
        "queries": [fallback_query, category.replace("-", " ") + " united states"],
    }

    if not get_gemini_key_pool():
        return default_plan

    prompt = (
        "You are a photo desk editor choosing a DMCA-safe editorial image search strategy.\n"
        f"Headline: {title}\n"
        f"Category: {category}\n"
        f"Summary: {summary[:300]}\n\n"
        "Classify the best image route:\n"
        '- "wikipedia_person": story centers on a specific named politician, executive, or public figure.\n'
        '- "stock_photo": real-world technology, finance, health, energy, weather, infrastructure, or US scenes.\n'
        '- "ai_illustration": abstract conceptual topic ONLY if NO real person or politician is depicted.\n\n'
        "Return strict JSON:\n"
        "{\n"
        '  "route": "wikipedia_person | stock_photo | ai_illustration",\n'
        '  "is_politician_or_real_person": true/false,\n'
        '  "person_name": "Full Name or empty string",\n'
        '  "queries": ["concise English query 1", "concise English query 2", "concise English query 3"]\n'
        "}"
    )

    try:
        plan = generate_json(prompt, temperature=0.2, max_output_tokens=1024)
        if not isinstance(plan, dict):
            return default_plan
    except GeminiError:
        return default_plan

    is_person = bool(plan.get("is_politician_or_real_person"))
    route = str(plan.get("route") or "stock_photo").strip()
    if route not in {"wikipedia_person", "stock_photo", "ai_illustration"}:
        route = "stock_photo"
    # Guardrail: NEVER use AI to draw politicians or real people
    if is_person and route == "ai_illustration":
        route = "wikipedia_person" if plan.get("person_name") else "stock_photo"

    queries = [str(q).strip() for q in (plan.get("queries") or []) if str(q).strip()][:3]
    if not queries:
        queries = default_plan["queries"]

    return {
        "route": route,
        "is_politician_or_real_person": is_person,
        "person_name": str(plan.get("person_name") or "").strip(),
        "queries": queries,
    }


def _fetch_wikipedia_wikimedia(query: str, person_name: str = "") -> list[MediaCandidate]:
    """Fetch permissive Wikimedia Commons / Wikipedia candidates."""
    candidates: list[MediaCandidate] = []
    search_term = person_name or query
    if not search_term:
        return candidates

    # Check Wikipedia page summary thumbnail if a person is named
    if person_name:
        try:
            slug = person_name.strip().replace(" ", "_")
            resp = requests.get(
                f"https://en.wikipedia.org/api/rest_v1/page/summary/{slug}",
                headers={"User-Agent": USER_AGENT},
                timeout=HTTP_TIMEOUT,
            )
            if resp.status_code == 200:
                data = resp.json()
                orig = (data.get("originalimage") or {}).get("source")
                page_url = ((data.get("content_urls") or {}).get("desktop") or {}).get("page", "")
                if orig:
                    candidates.append(
                        MediaCandidate(
                            source="Wikimedia Commons",
                            image_url=orig,
                            page_url=page_url,
                            author="Wikimedia Contributor",
                            license_code="by-sa",
                            title=person_name,
                        )
                    )
        except Exception:
            pass

    # Query Wikimedia Commons file search with license metadata
    try:
        resp = requests.get(
            "https://commons.wikimedia.org/w/api.php",
            params={
                "action": "query",
                "format": "json",
                "generator": "search",
                "gsrsearch": f"{query} filetype:bitmap",
                "gsrnamespace": 6,
                "gsrlimit": 6,
                "prop": "imageinfo",
                "iiprop": "url|size|extmetadata",
                "iiurlwidth": 1400,
            },
            headers={"User-Agent": USER_AGENT},
            timeout=HTTP_TIMEOUT,
        )
        resp.raise_for_status()
        pages = ((resp.json().get("query") or {}).get("pages")) or {}
        for page in pages.values():
            info_list = page.get("imageinfo") or []
            if not info_list:
                continue
            info = info_list[0]
            w = int(info.get("width") or 0)
            h = int(info.get("height") or 0)
            if w <= h or w < 600:
                continue
            meta = info.get("extmetadata") or {}
            raw_lic = ((meta.get("LicenseShortName") or {}).get("value")) or ""
            lic_code = normalize_wikimedia_license(raw_lic)
            if not is_license_allowed(lic_code):
                continue
            artist_raw = ((meta.get("Artist") or {}).get("value")) or "Wikimedia Contributor"
            author = re.sub(r"<[^>]+>", "", artist_raw).strip()[:80] or "Wikimedia Contributor"
            img_url = info.get("thumburl") or info.get("url") or ""
            page_url = info.get("descriptionurl") or ""
            if img_url:
                candidates.append(
                    MediaCandidate(
                        source="Wikimedia Commons",
                        image_url=img_url,
                        page_url=page_url,
                        author=author,
                        license_code=lic_code,
                        title=page.get("title", ""),
                    )
                )
    except Exception:
        pass
    return candidates


def _fetch_openverse(query: str) -> list[MediaCandidate]:
    """Fetch Openverse candidates strictly filtered to {cc0, pdm, by, by-sa}."""
    candidates: list[MediaCandidate] = []
    try:
        resp = requests.get(
            "https://api.openverse.org/v1/images/",
            params={
                "q": query,
                "aspect_ratio": "wide",
                "license": "cc0,pdm,by,by-sa",
                "page_size": 8,
            },
            headers={"User-Agent": USER_AGENT},
            timeout=HTTP_TIMEOUT,
        )
        resp.raise_for_status()
        for item in resp.json().get("results") or []:
            lic = (item.get("license") or "").strip().lower()
            if not is_license_allowed(lic):
                continue
            img_url = item.get("url") or ""
            if not img_url:
                continue
            candidates.append(
                MediaCandidate(
                    source="Openverse",
                    image_url=img_url,
                    page_url=item.get("foreign_landing_url") or "",
                    author=item.get("creator") or "Openverse Creator",
                    license_code=lic,
                    title=item.get("title") or "",
                )
            )
    except Exception:
        pass
    return candidates


def _fetch_unsplash(query: str, utm_source: str) -> list[MediaCandidate]:
    """Fetch rate-capped landscape candidates from Unsplash API."""
    global _unsplash_calls_this_run
    access_key = os.getenv("UNSPLASH_ACCESS_KEY", "").strip()
    if not access_key or _unsplash_calls_this_run >= MAX_UNSPLASH_CALLS_PER_RUN:
        return []

    candidates: list[MediaCandidate] = []
    try:
        _unsplash_calls_this_run += 1
        time.sleep(0.2)
        resp = requests.get(
            "https://api.unsplash.com/search/photos",
            params={"query": query, "orientation": "landscape", "per_page": 6, "content_filter": "high"},
            headers={"Authorization": f"Client-ID {access_key}", "User-Agent": USER_AGENT},
            timeout=HTTP_TIMEOUT,
        )
        resp.raise_for_status()
        for item in resp.json().get("results") or []:
            user = item.get("user") or {}
            username = user.get("username") or ""
            author_name = user.get("name") or username or "Unsplash Photographer"
            profile_url = (
                f"https://unsplash.com/@{username}?utm_source={utm_source}&utm_medium=referral"
                if username
                else f"https://unsplash.com/?utm_source={utm_source}&utm_medium=referral"
            )
            urls = item.get("urls") or {}
            img_url = urls.get("regular") or urls.get("full") or ""
            dl_loc = ((item.get("links") or {}).get("download_location")) or ""
            if img_url:
                candidates.append(
                    MediaCandidate(
                        source="Unsplash",
                        image_url=img_url,
                        page_url=profile_url,
                        author=author_name,
                        license_code="unsplash",
                        title=item.get("alt_description") or "",
                        download_location=dl_loc,
                    )
                )
    except Exception:
        pass
    return candidates


def _trigger_unsplash_download(download_location: str) -> None:
    """Notify Unsplash download_location endpoint when an Unsplash photo is chosen."""
    access_key = os.getenv("UNSPLASH_ACCESS_KEY", "").strip()
    if not access_key or not download_location:
        return
    try:
        requests.get(
            download_location,
            headers={"Authorization": f"Client-ID {access_key}", "User-Agent": USER_AGENT},
            timeout=10,
        )
    except Exception:
        pass


def _fetch_pixabay(query: str) -> list[MediaCandidate]:
    """Fetch landscape photo candidates from Pixabay API."""
    api_key = os.getenv("PIXABAY_API_KEY", "").strip()
    if not api_key:
        return []
    candidates: list[MediaCandidate] = []
    try:
        resp = requests.get(
            "https://pixabay.com/api/",
            params={
                "key": api_key,
                "q": query,
                "orientation": "horizontal",
                "image_type": "photo",
                "safesearch": "true",
                "per_page": 6,
            },
            headers={"User-Agent": USER_AGENT},
            timeout=HTTP_TIMEOUT,
        )
        resp.raise_for_status()
        for hit in resp.json().get("hits") or []:
            img_url = hit.get("largeImageURL") or hit.get("webformatURL") or ""
            if img_url:
                candidates.append(
                    MediaCandidate(
                        source="Pixabay",
                        image_url=img_url,
                        page_url=hit.get("pageURL") or "",
                        author=hit.get("user") or "Pixabay Contributor",
                        license_code="pixabay",
                        title=hit.get("tags") or "",
                    )
                )
    except Exception:
        pass
    return candidates


def _fetch_dvids(query: str) -> list[MediaCandidate]:
    """Fetch public-domain US defense media candidates from DVIDS."""
    api_key = os.getenv("DVIDS_API_KEY", "").strip()
    if not api_key:
        return []
    candidates: list[MediaCandidate] = []
    try:
        resp = requests.get(
            "https://api.dvidshub.net/search",
            params={"api_key": api_key, "q": query, "type": "image", "max_results": 5},
            headers={"User-Agent": USER_AGENT},
            timeout=HTTP_TIMEOUT,
        )
        resp.raise_for_status()
        for item in resp.json().get("results") or []:
            img_url = item.get("thumbnail") or ""
            # Prefer higher-res image URL when available
            if isinstance(img_url, str) and "_thumb" in img_url:
                img_url = img_url.replace("_thumb", "")
            if img_url:
                candidates.append(
                    MediaCandidate(
                        source="DVIDS",
                        image_url=img_url,
                        page_url=item.get("url") or "https://www.dvidshub.net/",
                        author=item.get("credit") or "U.S. Department of Defense",
                        license_code="pdm",
                        title=item.get("title") or "",
                    )
                )
    except Exception:
        pass
    return candidates


def _fetch_nasa(query: str) -> list[MediaCandidate]:
    """Fetch NASA public-domain imagery from 2015 onward (year_start=2015)."""
    candidates: list[MediaCandidate] = []
    try:
        resp = requests.get(
            "https://images-api.nasa.gov/search",
            params={"q": query, "media_type": "image", "year_start": 2015},
            headers={"User-Agent": USER_AGENT},
            timeout=HTTP_TIMEOUT,
        )
        resp.raise_for_status()
        items = ((resp.json().get("collection") or {}).get("items")) or []
        for item in items[:6]:
            data_meta = (item.get("data") or [{}])[0]
            links = item.get("links") or []
            img_url = next((lnk.get("href") for lnk in links if lnk.get("href")), "")
            nasa_id = data_meta.get("nasa_id") or ""
            if img_url:
                candidates.append(
                    MediaCandidate(
                        source="NASA",
                        image_url=img_url,
                        page_url=f"https://images.nasa.gov/details/{nasa_id}" if nasa_id else "https://images.nasa.gov/",
                        author=data_meta.get("center") or "NASA",
                        license_code="pdm",
                        title=data_meta.get("title") or "",
                    )
                )
    except Exception:
        pass
    return candidates


def _generate_hf_illustration(query: str, is_person: bool) -> MediaCandidate | None:
    """Optional HuggingFace AI illustration fallback (strictly forbidden for real people)."""
    if is_person:
        return None
    hf_token = os.getenv("HF_TOKEN", "").strip()
    if not hf_token:
        return None
    try:
        resp = requests.post(
            "https://router.huggingface.co/hf-inference/models/black-forest-labs/FLUX.1-schnell",
            headers={"Authorization": f"Bearer {hf_token}", "Content-Type": "application/json"},
            json={"inputs": f"Editorial newsroom illustration, clean modern composition, no text, {query}"},
            timeout=45,
        )
        if resp.status_code != 200 or not resp.content:
            return None
        with Image.open(io.BytesIO(resp.content)) as img:
            w, h = img.size
            if w < 512 or h < 256:
                return None
            return MediaCandidate(
                source="Editorial Illustration",
                image_url=f"hf://generated/{hashlib.sha256(query.encode()).hexdigest()[:12]}",
                page_url="",
                author="AI Editorial Illustration",
                license_code="cc0",
                title=query,
                raw_bytes=resp.content,
                width=w,
                height=h,
            )
    except Exception:
        return None


def collect_candidates(
    plan: dict[str, Any],
    used_urls: set[str],
    utm_source: str,
) -> list[MediaCandidate]:
    """Collect up to MAX_CANDIDATES unique, valid landscape images across 6 clean sources."""
    route = plan["route"]
    is_person = plan["is_politician_or_real_person"]
    person_name = plan.get("person_name", "")
    queries = plan.get("queries") or []

    raw_pool: list[MediaCandidate] = []
    primary_q = queries[0] if queries else "united states news"

    if route == "wikipedia_person":
        raw_pool.extend(_fetch_wikipedia_wikimedia(primary_q, person_name=person_name))

    for q in queries[:2]:
        raw_pool.extend(_fetch_unsplash(q, utm_source))
        raw_pool.extend(_fetch_openverse(q))
        raw_pool.extend(_fetch_wikipedia_wikimedia(q))
        raw_pool.extend(_fetch_pixabay(q))
        raw_pool.extend(_fetch_nasa(q))
        raw_pool.extend(_fetch_dvids(q))

    selected: list[MediaCandidate] = []
    seen_in_batch: set[str] = set()

    for cand in raw_pool:
        if len(selected) >= MAX_CANDIDATES:
            break
        norm = normalize_url(cand.image_url) or cand.image_url
        if not norm or norm in used_urls or norm in seen_in_batch:
            continue
        seen_in_batch.add(norm)

        dl = _download_valid_landscape(cand.image_url)
        if not dl:
            continue
        cand.raw_bytes, cand.width, cand.height = dl
        selected.append(cand)

    if not selected and route == "ai_illustration" and not is_person:
        ai_cand = _generate_hf_illustration(primary_q, is_person=is_person)
        if ai_cand:
            selected.append(ai_cand)

    return selected


def select_best_with_vision(article: dict[str, Any], candidates: list[MediaCandidate]) -> int:
    """Run Gemini Vision 2-round filter across candidates; return best index or -1."""
    if not candidates:
        return -1
    if not get_gemini_key_pool():
        return 0

    previews = [(_make_vision_preview(c.raw_bytes), "image/jpeg") for c in candidates]
    title = article.get("title", "")
    summary = (article.get("summary") or article.get("rss_summary") or "")[:240]

    # Round 1: Reject unusable images (watermarks, text overlays, distorted faces, off-topic)
    r1_prompt = (
        f"Article headline: {title}\n"
        f"Summary: {summary}\n\n"
        f"Inspect these {len(candidates)} candidate images (indexed 0 to {len(candidates) - 1}).\n"
        "Reject any image with watermarks, large overlaid text/logos, blurry/distorted faces, or irrelevant content.\n"
        'Return JSON: {"approved_indices": [0, ...], "notes": "brief reason"}'
    )
    try:
        r1 = generate_vision_json(r1_prompt, previews, temperature=0.1, max_output_tokens=1024)
        approved = [
            int(i)
            for i in (r1.get("approved_indices") or [])
            if isinstance(i, int) and 0 <= i < len(candidates)
        ]
    except Exception:
        # No unchecked picture: the article keeps needs_image and the next run tries again.
        return -1

    if not approved:
        return -1
    if len(approved) == 1:
        return approved[0]

    # Round 2: Pick single best editorial match among approved candidates
    approved_previews = [previews[i] for i in approved]
    r2_prompt = (
        f"Article headline: {title}\n"
        f"Choose the single strongest, most journalistic landscape hero image among these {len(approved)} pre-approved options "
        f"(indexed 0 to {len(approved) - 1}). Return -1 if none fit well.\n"
        'Return JSON: {"best_index": 0, "reason": "short explanation"}'
    )
    try:
        r2 = generate_vision_json(r2_prompt, approved_previews, temperature=0.1, max_output_tokens=1024)
        chosen_pos = int(r2.get("best_index", -1))
        if 0 <= chosen_pos < len(approved):
            return approved[chosen_pos]
        return -1
    except Exception:
        return approved[0]


CATEGORY_FALLBACK_QUERIES: dict[str, list[str]] = {
    "tech-ai": ["modern laptop computer desk technology", "data center server hardware"],
    "money-economy": ["us currency finance banking workspace", "stock market financial chart screen"],
    "health-wellness": ["healthy food nutrition kitchen lifestyle", "hospital clinic medical research"],
    "home-energy-prep": ["residential solar panels house roof", "home electrical battery backup power"],
    "us-daily": ["united states city skyline architecture", "american highway neighborhood community"],
}


def resolve_article_image(
    article: dict[str, Any],
    used_urls: set[str],
    utm_source: str = "brightlifewire",
) -> bool:
    """Resolve, verify, and save a clean local 1200x675 (<200KB) image for an article."""
    plan = route_media_query(article)
    candidates = collect_candidates(plan, used_urls=used_urls, utm_source=utm_source)
    best_idx = select_best_with_vision(article, candidates) if candidates else -1

    # Broader category-contextual fallback if initial query yielded no approved visual
    if best_idx < 0 or best_idx >= len(candidates):
        category = str(article.get("category") or "us-daily").strip()
        fallback_queries = CATEGORY_FALLBACK_QUERIES.get(category) or CATEGORY_FALLBACK_QUERIES["us-daily"]
        fallback_plan = {
            "route": "stock_photo",
            "is_politician_or_real_person": False,
            "person_name": "",
            "queries": fallback_queries,
        }
        candidates = collect_candidates(fallback_plan, used_urls=used_urls, utm_source=utm_source)
        if not candidates:
            return False
        best_idx = select_best_with_vision(article, candidates)
        if best_idx < 0 or best_idx >= len(candidates):
            return False

    winner = candidates[best_idx]
    slug_or_id = article.get("slug") or article.get("id") or article.get("title") or "story"
    file_hash = hashlib.sha256(f"{slug_or_id}:{winner.image_url}".encode("utf-8")).hexdigest()[:12]
    rel_path = f"assets/images/{file_hash}.jpg"
    dest_path = IMAGES_DIR / f"{file_hash}.jpg"

    size_bytes = compress_to_local_jpeg(winner.raw_bytes, dest_path)

    if winner.source == "Unsplash" and winner.download_location:
        _trigger_unsplash_download(winner.download_location)

    norm_url = normalize_url(winner.image_url) or winner.image_url
    used_urls.add(norm_url)

    article["image"] = rel_path
    article["image_size_bytes"] = size_bytes
    article["image_credit_author"] = winner.author
    article["image_credit_source"] = winner.source
    article["image_credit_url"] = winner.page_url
    article["image_license"] = winner.license_code
    article["needs_image"] = False
    return True


def _needs_clean_image(article: dict[str, Any]) -> bool:
    """Return True if a published article has no valid local image file."""
    if article.get("status") != "published":
        return False
    img_rel = (article.get("image") or "").strip()
    if not img_rel or img_rel.startswith(("http://", "https://")):
        return True
    local_path = IMAGES_DIR.parent.parent / img_rel.lstrip("/")
    return not local_path.exists()


def main() -> None:
    """Resolve clean local images for published articles missing local media."""
    IMAGES_DIR.mkdir(parents=True, exist_ok=True)
    config = load_site_config()
    utm_source = (config.get("promo") or {}).get("utm_source") or "brightlifewire"
    articles: list[dict[str, Any]] = load_json(ARTICLES_PATH, [])
    used_list: list[str] = load_json(USED_MEDIA_PATH, [])
    used_urls = set(used_list)

    targets = [a for a in articles if _needs_clean_image(a)]
    resolved = 0
    for art in targets[:10]:
        if resolve_article_image(art, used_urls=used_urls, utm_source=utm_source):
            resolved += 1

    save_json(ARTICLES_PATH, articles)
    save_json(USED_MEDIA_PATH, sorted(used_urls))
    print(f"[media_engine] Checked {len(targets)} articles needing images; resolved {resolved}.")


if __name__ == "__main__":
    main()
