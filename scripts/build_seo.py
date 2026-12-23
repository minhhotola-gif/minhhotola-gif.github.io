"""
build_seo.py — Render static HTML pages with fixed slug + 6-char hash,
sanitize_credit_html, max-image-preview:large, OG 1200x675, JSON-LD
NewsArticle + NewsMediaOrganization, category hubs, dashboard.html shell,
sitemap.xml, /tools/ calculators, feed.xml (RSS 2.0), robots.txt, legal pages,
and data/news.json (latest 50 items).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
import hashlib
import html
import json
from pathlib import Path
import re
import sys
from typing import Any
import xml.etree.ElementTree as ET

from bs4 import BeautifulSoup
from PIL import Image

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from build_tools import TOOLS, render_tool_body, render_tool_card, render_tools_hub  # noqa: E402
from common import (  # noqa: E402
    ARTICLES_PATH,
    NEWS_PATH,
    REPO_ROOT,
    is_indexable,
    load_json,
    load_site_config,
    now_utc_iso,
    save_json,
    strip_html_text,
)

MAX_NEWS_JSON_ITEMS = 50
MAX_FEED_ITEMS = 30
FALLBACK_IMAGE_WIDTH = 1200
FALLBACK_IMAGE_HEIGHT = 675


def build_fixed_slug(title: str, unique_seed: str) -> str:
    """Generate a deterministic SEO slug suffixed with a 6-character hash."""
    clean = re.sub(r"[^a-z0-9]+", "-", (title or "story").lower()).strip("-")[:60]
    short_hash = hashlib.sha256(unique_seed.encode("utf-8")).hexdigest()[:6]
    return f"{clean}-{short_hash}" if clean else f"story-{short_hash}"


def sanitize_credit_html(author: str, source_name: str, source_url: str = "") -> str:
    """Render safe HTML attribution link beneath local article images."""
    safe_author = html.escape(author or "Staff")
    safe_source = html.escape(source_name or "Archive")
    if source_url.startswith("https://"):
        safe_url = html.escape(source_url, quote=True)
        return (
            f'Photo: {safe_author} / '
            f'<a href="{safe_url}" rel="noopener noreferrer nofollow" target="_blank">{safe_source}</a>'
        )
    return f"Photo: {safe_author} / {safe_source}"


def _parse_iso_dt(value: str | None) -> datetime:
    """Parse ISO-8601 timestamp string into timezone-aware UTC datetime."""
    if not value:
        return datetime.now(timezone.utc)
    try:
        cleaned = value.strip().replace("Z", "+00:00")
        dt = datetime.fromisoformat(cleaned)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return datetime.now(timezone.utc)


def _format_display_date(value: str | None) -> str:
    """Format timestamp cleanly for human readers."""
    return _parse_iso_dt(value).strftime("%B %d, %Y")


def _sanitize_article_body_html(raw_html: str) -> str:
    """Allow safe editorial tags only and strip script/img/iframe tags."""
    if not raw_html:
        return ""
    soup = BeautifulSoup(raw_html, "html.parser")
    for bad in soup(["script", "style", "img", "iframe", "object", "embed"]):
        bad.decompose()
    return str(soup)


def _get_published_articles(articles: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Filter published articles and sort newest-first by published_at."""
    published = [a for a in articles if a.get("status") == "published" and a.get("slug")]
    published.sort(key=lambda a: _parse_iso_dt(a.get("published_at") or a.get("written_at")), reverse=True)
    return published


def _build_news_json_items(published: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Build exact data/news.json schema trimmed to latest 50 published items."""
    items: list[dict[str, str]] = []
    for art in published[:MAX_NEWS_JSON_ITEMS]:
        slug = str(art.get("slug") or "")
        img = str(art.get("image") or "").lstrip("/")
        items.append(
            {
                "slug": slug,
                "title": str(art.get("title") or ""),
                "summary": str(art.get("summary") or strip_html_text(art.get("body_html") or "")[:180]),
                "url": str(art.get("url") or f"/articles/{slug}/"),
                "category": str(art.get("category") or "us-daily"),
                "image": f"/{img}" if img else "",
                "published_at": str(art.get("published_at") or art.get("written_at") or now_utc_iso()),
                "source_name": str(art.get("source_name") or "Editorial Desk"),
                "article_type": str(art.get("article_type") or "news"),
            }
        )
    return items


def _render_nav(categories: list[dict[str, Any]], active_slug: str = "") -> str:
    """Render top category navigation links."""
    links = [
        f'<a class="nav-link{" is-active" if active_slug == "home" else ""}" href="/">Home</a>'
    ]
    tools_cls = "nav-link is-active" if active_slug == "tools" else "nav-link"
    links.append(f'<a class="{tools_cls}" href="/tools/">Calculators</a>')
    for cat in categories:
        slug = html.escape(cat["slug"])
        name = html.escape(cat["name"])
        cls = "nav-link is-active" if active_slug == cat["slug"] else "nav-link"
        links.append(f'<a class="{cls}" href="/category/{slug}/">{name}</a>')
    return "\n        ".join(links)


def _render_layout(
    *,
    config: dict[str, Any],
    title: str,
    description: str,
    canonical_url: str,
    body_html: str,
    body_category: str = "general",
    active_nav: str = "",
    robots: str = "index, follow, max-image-preview:large",
    og_type: str = "website",
    og_image_url: str = "",
    json_ld_blocks: list[dict[str, Any]] | None = None,
) -> str:
    """Render complete HTML5 document shell with shared CSS, JS, header, and footer."""
    site_name = config.get("site_name", "Your News Brand")
    base_url = config.get("base_url", "https://your-domain.com").rstrip("/")
    contact_email = config.get("contact_email", "contact@your-domain.com")
    categories = config.get("categories") or []

    safe_title = html.escape(title)
    safe_desc = html.escape(description[:200])
    safe_canonical = html.escape(canonical_url, quote=True)
    safe_site = html.escape(site_name)

    og_image_meta = ""
    if og_image_url:
        safe_img = html.escape(og_image_url, quote=True)
        og_image_meta = (
            f'\n  <meta property="og:image" content="{safe_img}" />'
            f'\n  <meta property="og:image:width" content="{FALLBACK_IMAGE_WIDTH}" />'
            f'\n  <meta property="og:image:height" content="{FALLBACK_IMAGE_HEIGHT}" />'
            f'\n  <meta name="twitter:card" content="summary_large_image" />'
            f'\n  <meta name="twitter:image" content="{safe_img}" />'
        )
    else:
        og_image_meta = '\n  <meta name="twitter:card" content="summary" />'

    ld_scripts = ""
    for block in json_ld_blocks or []:
        serialized = json.dumps(block, ensure_ascii=False).replace("</", "<\\/")
        ld_scripts += f'\n  <script type="application/ld+json">{serialized}</script>'

    cat_footer_links = "\n            ".join(
        f'<li><a href="/category/{html.escape(c["slug"])}/">{html.escape(c["name"])}</a></li>'
        for c in categories
    )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{safe_title}</title>
  <meta name="description" content="{safe_desc}" />
  <meta name="robots" content="{html.escape(robots)}" />
  <link rel="icon" href="/assets/favicon.svg" type="image/svg+xml" />
  <link rel="canonical" href="{safe_canonical}" />
  <link rel="alternate" type="application/rss+xml" title="{safe_site} RSS Feed" href="{base_url}/feed.xml" />
  <meta property="og:type" content="{html.escape(og_type)}" />
  <meta property="og:site_name" content="{safe_site}" />
  <meta property="og:title" content="{safe_title}" />
  <meta property="og:description" content="{safe_desc}" />
  <meta property="og:url" content="{safe_canonical}" />{og_image_meta}
  <link rel="stylesheet" href="/assets/css/style.css" />{ld_scripts}
  <script src="/assets/js/analytics.js" defer></script>
</head>
<body data-category="{html.escape(body_category)}">
  <div class="site-topbar">
    <div class="container">
      <span>Sourced Guides, Calculators &amp; Daily US Briefs</span>
      <span><a href="/feed.xml">RSS</a> &middot; <a href="/editorial-policy.html">Editorial Standards</a></span>
    </div>
  </div>
  <header class="site-header">
    <div class="container">
      <div class="header-brand-row">
        <a class="site-logo" href="/">{safe_site}</a>
        <span class="site-tagline">Practical guides built on official US sources</span>
      </div>
      <nav class="site-nav" aria-label="Primary Categories">
        {_render_nav(categories, active_nav)}
      </nav>
    </div>
  </header>

  <main class="main-content">
    <div class="container">
      {body_html}
    </div>
  </main>

  <footer class="site-footer">
    <div class="container">
      <div class="footer-grid">
        <div>
          <strong>{safe_site}</strong>
          <p>Guides and calculators for US households, drafted with AI assistance from linked official sources, plus short attributed news briefs.</p>
          <p>Newsroom contact: <a href="mailto:{html.escape(contact_email)}">{html.escape(contact_email)}</a></p>
        </div>
        <div>
          <strong>Sections</strong>
          <ul class="footer-links">
            {cat_footer_links}
          </ul>
        </div>
        <div>
          <strong>Transparency &amp; Feeds</strong>
          <ul class="footer-links">
            <li><a href="/about.html">About Us</a></li>
            <li><a href="/editorial-policy.html">Editorial Policy</a></li>
            <li><a href="/privacy.html">Privacy Policy</a></li>
            <li><a href="/dmca.html">DMCA &amp; Licensing</a></li>
            <li><a href="/feed.xml">RSS 2.0 Feed</a></li>
            <li><a href="/sitemap.xml">XML Sitemap</a></li>
          </ul>
        </div>
      </div>
      <div class="footer-bottom">
        <p>Affiliate disclosure: some links may earn {safe_site} a commission at no extra cost to you. Image credits appear under each picture.</p>
      </div>
    </div>
  </footer>

  <div data-promo-sticky="true"></div>
  <script src="/assets/js/promo.js" defer></script>
  <script src="/assets/js/newsletter.js" defer></script>
</body>
</html>
"""


def _category_name_map(config: dict[str, Any]) -> dict[str, str]:
    return {c["slug"]: c["name"] for c in (config.get("categories") or [])}


def _thumbnail_path(img_rel: str) -> str:
    """Return a 480px WebP copy of a local image for cards, creating it once; full image if that fails."""
    source = REPO_ROOT / img_rel
    thumb_rel = f"assets/images/thumbs/{Path(img_rel).stem}.webp"
    thumb = REPO_ROOT / thumb_rel
    if not thumb.exists():
        try:
            with Image.open(source) as img:
                small = img.convert("RGB")
                small.thumbnail((480, 270), Image.Resampling.LANCZOS)
                thumb.parent.mkdir(parents=True, exist_ok=True)
                small.save(thumb, format="WEBP", quality=76)
        except OSError:
            return img_rel
    return thumb_rel


def _breadcrumb_ld(base_url: str, trail: list[tuple[str, str]]) -> dict[str, Any]:
    """Build BreadcrumbList structured data from (name, path) pairs."""
    return {
        "@context": "https://schema.org",
        "@type": "BreadcrumbList",
        "itemListElement": [
            {"@type": "ListItem", "position": i, "name": name, "item": f"{base_url}{path}"}
            for i, (name, path) in enumerate(trail, start=1)
        ],
    }


def _render_article_card(art: dict[str, Any], cat_names: dict[str, str]) -> str:
    slug = html.escape(art["slug"])
    title = html.escape(art.get("title") or "Untitled")
    summary = html.escape((art.get("summary") or "")[:160])
    cat_slug = art.get("category") or "us-daily"
    cat_label = html.escape(cat_names.get(cat_slug, cat_slug))
    date_str = _format_display_date(art.get("published_at") or art.get("written_at"))
    source = html.escape(art.get("source_name") or "Editorial Desk")
    img = (art.get("image") or "").lstrip("/")
    img_html = (
        f'<a href="/articles/{slug}/"><img class="article-card-img" src="/{html.escape(_thumbnail_path(img))}" '
        f'alt="{title}" width="480" height="270" loading="lazy" /></a>'
        if img
        else ""
    )
    return f"""<article class="article-card">
  {img_html}
  <div class="article-card-body">
    <div><span class="category-pill">{cat_label}</span></div>
    <h3 class="article-card-title"><a href="/articles/{slug}/">{title}</a></h3>
    <p class="article-card-summary">{summary}</p>
    <div class="article-meta">
      <span>{date_str}</span>
      <span>&middot;</span>
      <span>{source}</span>
    </div>
  </div>
</article>"""


def _org_json_ld(config: dict[str, Any]) -> dict[str, Any]:
    base_url = config.get("base_url", "https://your-domain.com").rstrip("/")
    return {
        "@context": "https://schema.org",
        "@type": "NewsMediaOrganization",
        "name": config.get("site_name", "Your News Brand"),
        "url": base_url,
        "email": config.get("contact_email", "contact@your-domain.com"),
        "sameAs": config.get("social_same_as") or [],
        "publishingPrinciples": f"{base_url}/editorial-policy.html",
    }


def _render_homepage(config: dict[str, Any], published: list[dict[str, Any]]) -> str:
    base_url = config.get("base_url", "https://your-domain.com").rstrip("/")
    site_name = config.get("site_name", "Your News Brand")
    categories = config.get("categories") or []
    cat_names = _category_name_map(config)

    guides = [a for a in published if is_indexable(a)]
    briefs = [a for a in published if not is_indexable(a)]

    if published:
        lead = (guides or published)[0]
        lead_slug = html.escape(lead["slug"])
        lead_title = html.escape(lead.get("title") or "")
        lead_summary = html.escape(lead.get("summary") or "")
        lead_cat = cat_names.get(lead.get("category", "us-daily"), "US Daily")
        lead_img = (lead.get("image") or "").lstrip("/")
        lead_img_html = (
            f'<a href="/articles/{lead_slug}/"><img class="hero-lead-img" src="/{html.escape(lead_img)}" '
            f'alt="{lead_title}" width="1200" height="675" fetchpriority="high" /></a>'
            if lead_img
            else ""
        )
        lead_block = f"""<article class="hero-lead">
      {lead_img_html}
      <div class="hero-lead-body">
        <span class="category-pill">{html.escape(lead_cat)}</span>
        <h1><a href="/articles/{lead_slug}/">{lead_title}</a></h1>
        <p>{lead_summary}</p>
        <div class="article-meta">
          <span>{_format_display_date(lead.get("written_at") or lead.get("published_at"))}</span>
          <span>&middot;</span>
          <span>{html.escape(lead.get("source_name") or "Editorial Desk")}</span>
        </div>
      </div>
    </article>"""
        cards_html = "\n".join(_render_article_card(a, cat_names) for a in guides if a is not lead)
    else:
        lead_block = f"""<section class="hero-lead">
      <div class="hero-lead-body">
        <span class="category-pill">Newsroom Ready</span>
        <h1>{html.escape(site_name)}: US Tech, Finance, Health &amp; Home Readiness</h1>
        <p>Run the automated feed and editorial pipeline to populate verified US stories and evergreen buyer guides.</p>
      </div>
    </section>"""
        cards_html = ""

    category_blocks = ""
    for cat in categories:
        c_slug = cat["slug"]
        c_items = [a for a in briefs if a.get("category") == c_slug][:3]
        if not c_items:
            continue
        c_cards = "\n".join(_render_article_card(a, cat_names) for a in c_items)
        category_blocks += f"""
<section aria-labelledby="sec-{html.escape(c_slug)}">
  <div class="section-header">
    <h2 id="sec-{html.escape(c_slug)}">{html.escape(cat["name"])} Briefs</h2>
    <a class="section-more" href="/category/{html.escape(c_slug)}/">View All &rarr;</a>
  </div>
  <div class="card-grid">
    {c_cards}
  </div>
</section>"""

    body_html = f"""<div class="editorial-layout">
  <div>
    <div class="hero-grid">
      {lead_block}
      <aside class="hero-side-stack">
        <div data-promo-slot="true" data-promo-layout="sidebar"></div>
        <div data-newsletter-slot="true"></div>
      </aside>
    </div>

    <div class="section-header">
      <h2>Free Calculators</h2>
      <a class="section-more" href="/tools/">All calculators &rarr;</a>
    </div>
    <div class="card-grid">
      {"".join(render_tool_card(t) for t in TOOLS)}
    </div>

    <div class="section-header">
      <h2>Guides</h2>
    </div>
    <div class="card-grid">
      {cards_html or '<p>New guides are on the way.</p>'}
    </div>
    {category_blocks}
  </div>
  <aside class="article-sidebar">
    <div data-promo-slot="true" data-promo-layout="sidebar"></div>
    <div class="promo-card">
      <h3>Explore Coverage Areas</h3>
      <ul class="footer-links">
        {"".join(f'<li><a href="/category/{html.escape(c["slug"])}/">{html.escape(c["name"])}</a></li>' for c in categories)}
      </ul>
    </div>
  </aside>
</div>"""

    website_ld = {
        "@context": "https://schema.org",
        "@type": "WebSite",
        "name": site_name,
        "url": base_url,
        "inLanguage": config.get("language", "en-US"),
    }
    return _render_layout(
        config=config,
        title=f"{site_name} — Home Backup, Health & Money Guides and Calculators",
        description="Free calculators and plain-English guides for US households, built on official sources: outage backup, indoor air, savings, home security and more.",
        canonical_url=f"{base_url}/",
        body_html=body_html,
        body_category="general",
        active_nav="home",
        json_ld_blocks=[_org_json_ld(config), website_ld],
    )


def _render_category_page(
    config: dict[str, Any],
    cat: dict[str, Any],
    published: list[dict[str, Any]],
) -> str:
    base_url = config.get("base_url", "https://your-domain.com").rstrip("/")
    site_name = config.get("site_name", "Your News Brand")
    cat_names = _category_name_map(config)
    c_slug = cat["slug"]
    c_name = cat["name"]
    c_desc = cat.get("description") or f"Latest {c_name} reporting and consumer guides."

    matching = [a for a in published if a.get("category") == c_slug]
    guides = [a for a in matching if is_indexable(a)]
    briefs = [a for a in matching if not is_indexable(a)][:12]
    cards_html = "\n".join(
        [render_tool_card(t) for t in TOOLS if t["category"] == c_slug]
        + [_render_article_card(a, cat_names) for a in guides + briefs]
    )

    body_html = f"""<div class="breadcrumb"><a href="/">Home</a> &rsaquo; {html.escape(c_name)}</div>
<div class="section-header" style="margin-top: 8px;">
  <h1>{html.escape(c_name)}</h1>
</div>
<p class="article-dek">{html.escape(c_desc)}</p>
<div class="editorial-layout">
  <div>
    <div class="card-grid">
      {cards_html or f'<p>No stories published in {html.escape(c_name)} yet.</p>'}
    </div>
    <div data-newsletter-slot="true"></div>
  </div>
  <aside class="article-sidebar">
    <div data-promo-slot="true" data-promo-layout="sidebar"></div>
  </aside>
</div>"""

    return _render_layout(
        config=config,
        title=f"{c_name} | {site_name}",
        description=c_desc,
        canonical_url=f"{base_url}/category/{c_slug}/",
        body_html=body_html,
        body_category=c_slug,
        active_nav=c_slug,
        json_ld_blocks=[_org_json_ld(config)],
    )


def _render_sources_box(art: dict[str, Any], site_name: str) -> str:
    """List every source page behind a guide, or the outlet behind a news brief."""
    policy = 'See our <a href="/editorial-policy.html">Editorial Policy</a>.'
    if art.get("sources"):
        items = "".join(
            f'<li><a href="{html.escape(s["url"], quote=True)}" rel="noopener" target="_blank">{html.escape(s["name"])}</a></li>'
            for s in art["sources"]
        )
        return f"""<aside class="source-box">
      <h3>Sources</h3>
      <ul>{items}</ul>
      <p>Drafted with AI assistance from the pages above. {policy}</p>
    </aside>"""
    source_url = (art.get("source_url") or "").strip()
    if source_url.startswith(("https://", "http://")):
        link = (
            f'<a href="{html.escape(source_url, quote=True)}" rel="noopener noreferrer nofollow" '
            f'target="_blank">{html.escape(art.get("source_name") or "the original report")}</a>'
        )
        return f"""<aside class="source-box">
      <h3>Read the original report</h3>
      <p>This AI-assisted brief summarizes reporting by {link}. {policy}</p>
    </aside>"""
    return f"""<aside class="source-box">
      <h3>About this page</h3>
      <p>Drafted with AI assistance by {html.escape(site_name)}. {policy}</p>
    </aside>"""


def _render_related(art: dict[str, Any], published: list[dict[str, Any]], cat_names: dict[str, str]) -> str:
    """Link to calculators and guides, same category first."""
    category = art.get("category")
    tools = [t for t in TOOLS if t["category"] == category and t["slug"] != art.get("tool")]
    guides = [a for a in published if is_indexable(a) and a["slug"] != art["slug"]]
    guides.sort(key=lambda a: (a.get("category") != category, not a.get("sources")))
    cards = [render_tool_card(t) for t in tools] + [_render_article_card(a, cat_names) for a in guides]
    if not cards:
        return ""
    return f"""<section class="section-header"><h2>Related Guides &amp; Calculators</h2></section>
    <div class="card-grid">{"".join(cards[:6])}</div>"""


def _render_article_page(config: dict[str, Any], art: dict[str, Any], published: list[dict[str, Any]]) -> str:
    base_url = config.get("base_url", "https://your-domain.com").rstrip("/")
    site_name = config.get("site_name", "Your News Brand")
    cat_names = _category_name_map(config)

    slug = art["slug"]
    cat_slug = art.get("category") or "us-daily"
    cat_name = cat_names.get(cat_slug, cat_slug)
    title = art.get("title") or "Untitled"
    summary = art.get("summary") or ""
    published_iso = str(art.get("published_at") or art.get("written_at") or now_utc_iso())
    modified_iso = str(art.get("written_at") or published_iso)
    canonical = f"{base_url}/articles/{slug}/"

    img_rel = (art.get("image") or "").lstrip("/")
    og_image_url = f"{base_url}/{img_rel}" if img_rel else ""

    figure_html = ""
    if img_rel:
        credit_html = sanitize_credit_html(
            art.get("image_credit_author") or "Staff",
            art.get("image_credit_source") or "Archive",
            art.get("image_credit_url") or "",
        )
        figure_html = f"""<figure class="article-figure">
  <img src="/{html.escape(img_rel)}" alt="{html.escape(title)}" width="1200" height="675" fetchpriority="high" />
  <figcaption class="image-credit">{credit_html}</figcaption>
</figure>"""

    takeaways = art.get("key_takeaways") or []
    takeaways_html = ""
    if takeaways:
        li_items = "\n    ".join(f"<li>{html.escape(str(t))}</li>" for t in takeaways)
        takeaways_html = f"""<section class="takeaways-box" aria-label="Key Takeaways">
  <h3>Key Takeaways</h3>
  <ul>
    {li_items}
  </ul>
</section>"""

    updated_html = ""
    if is_indexable(art) and modified_iso[:10] > published_iso[:10]:
        updated_html = f' &middot; Updated <time datetime="{html.escape(modified_iso)}">{_format_display_date(modified_iso)}</time>'

    body_content = _sanitize_article_body_html(art.get("body_html") or "")

    article_html = f"""<div class="editorial-layout">
  <article>
    <div class="breadcrumb">
      <a href="/">Home</a> &rsaquo;
      <a href="/category/{html.escape(cat_slug)}/">{html.escape(cat_name)}</a> &rsaquo;
      <span>Article</span>
    </div>
    <header class="article-header">
      <span class="category-pill">{html.escape(cat_name)}</span>
      <h1>{html.escape(title)}</h1>
      <p class="article-dek">{html.escape(summary)}</p>
      <div class="article-byline">
        By <strong>{html.escape(site_name)} Editorial Desk</strong> &middot;
        Published <time datetime="{html.escape(published_iso)}">{_format_display_date(published_iso)}</time>{updated_html}
      </div>
    </header>
    {figure_html}
    {takeaways_html}
    <div class="article-body">
      {body_content}
    </div>
    <div data-promo-slot="true" data-promo-layout="inline"></div>
    {_render_sources_box(art, site_name)}
    {_render_related(art, published, cat_names)}
    <div data-newsletter-slot="true"></div>
  </article>
  <aside class="article-sidebar">
    <div data-promo-slot="true" data-promo-layout="sidebar"></div>
  </aside>
</div>"""

    news_article_ld: dict[str, Any] = {
        "@context": "https://schema.org",
        "@type": "Article" if is_indexable(art) else "NewsArticle",
        "headline": title[:110],
        "description": summary,
        "datePublished": published_iso,
        "dateModified": modified_iso,
        "mainEntityOfPage": {"@type": "WebPage", "@id": canonical},
        "author": {"@type": "Organization", "name": site_name},
        "publisher": {
            "@type": "NewsMediaOrganization",
            "name": site_name,
            "url": base_url,
        },
        "articleSection": cat_name,
    }
    if og_image_url:
        news_article_ld["image"] = [og_image_url]

    return _render_layout(
        config=config,
        title=f"{title} | {site_name}",
        description=summary or title,
        canonical_url=canonical,
        body_html=article_html,
        body_category=cat_slug,
        active_nav=cat_slug,
        robots="index, follow, max-image-preview:large" if is_indexable(art) else "noindex, follow",
        og_type="article",
        og_image_url=og_image_url,
        json_ld_blocks=[
            news_article_ld,
            _breadcrumb_ld(base_url, [("Home", "/"), (cat_name, f"/category/{cat_slug}/"), (title, f"/articles/{slug}/")]),
        ],
    )


def _render_legal_pages(config: dict[str, Any]) -> None:
    """Render E-E-A-T legal pages at site root using shared newsroom chrome."""
    base_url = config.get("base_url", "https://your-domain.com").rstrip("/")
    site_name = config.get("site_name", "Your News Brand")
    email = config.get("contact_email", "contact@your-domain.com")
    safe_email = html.escape(email)
    safe_site = html.escape(site_name)

    pages = {
        "about.html": (
            f"About Us | {site_name}",
            f"About {site_name}, our 5-niche US editorial mission, and newsroom contacts.",
            f"""<div class="page-prose">
  <h1>About {safe_site}</h1>
  <p>{safe_site} publishes free calculators, practical guides for US households, and short news briefs that link to the original report.</p>
  <p>It is a small, largely automated site. Guides are drafted by AI software from the official pages listed at the end of each guide. We do not run a testing lab, and we say so rather than implying hands-on reviews.</p>
  <p>Editorial &amp; Business Inquiries: <a href="mailto:{safe_email}">{safe_email}</a></p>
</div>""",
        ),
        "editorial-policy.html": (
            f"Editorial Policy | {site_name}",
            f"Verification, attribution, AI-assistance disclosure, and correction standards at {site_name}.",
            f"""<div class="page-prose">
  <h1>Editorial Policy &amp; Standards</h1>
  <p><strong>Guides</strong> are drafted with AI from official sources, such as federal agencies, that are linked on the page. Automated checks reject a draft if a dollar amount or percentage does not appear in those sources, or if it claims first-hand testing. Older guides without a source list are being rewritten to this standard.</p>
  <p><strong>News briefs</strong> are AI-written summaries of a headline and summary published by a named outlet, with a link to the original. We do not add reporting of our own, and we ask search engines not to index them.</p>
  <p><strong>Affiliate links</strong> are labelled. They do not affect which guides we publish or what the calculators show.</p>
  <p>Automated checks do not catch everything. For health, tax or financial decisions, check the linked source or ask a professional.</p>
  <p>To request a correction, email <a href="mailto:{safe_email}">{safe_email}</a>.</p>
</div>""",
        ),
        "privacy.html": (
            f"Privacy Policy | {site_name}",
            f"Reader privacy, analytics cookies, and newsletter data handling at {site_name}.",
            f"""<div class="page-prose">
  <h1>Privacy Policy</h1>
  <p>{safe_site} respects reader privacy. Newsletter email addresses submitted through our signup forms are used solely to deliver requested briefings and may be unsubscribed at any time.</p>
  <p>We use Google Analytics 4 to measure traffic. It sets cookies and sends usage data, such as pages viewed, device type and approximate location, to Google. You can block it with your browser's cookie settings or <a href="https://tools.google.com/dlpage/gaoptout" rel="noopener">Google's opt-out add-on</a>.</p>
  <p>Newsletter sign-ups are delivered to us through FormSubmit. Calculator inputs stay in your browser.</p>
  <p>Affiliate links take you to retailers such as Amazon, which may set their own cookies and pay us a commission on qualifying purchases.</p>
  <p>Privacy questions: <a href="mailto:{safe_email}">{safe_email}</a></p>
</div>""",
        ),
        "dmca.html": (
            f"DMCA & Copyright Policy | {site_name}",
            f"Copyright compliance, licensing policy, and DMCA takedown contact for {site_name}.",
            f"""<div class="page-prose">
  <h1>DMCA &amp; Copyright Policy</h1>
  <p>All visual media on {safe_site} is sourced from verified public-domain archives (NASA, DVIDS, Wikimedia PDM/CC0) or permissive commercial-safe licenses (CC BY, CC BY-SA, Unsplash, Pixabay) with visible attribution links.</p>
  <p>We do not hotlink external publisher images. If you believe any content infringes your copyright, send a notice to <a href="mailto:{safe_email}">{safe_email}</a> for prompt review and removal.</p>
</div>""",
        ),
    }

    for filename, (page_title, page_desc, prose_html) in pages.items():
        rendered = _render_layout(
            config=config,
            title=page_title,
            description=page_desc,
            canonical_url=f"{base_url}/{filename}",
            body_html=prose_html,
            body_category="general",
            json_ld_blocks=[_org_json_ld(config)],
        )
        (REPO_ROOT / filename).write_text(rendered, encoding="utf-8")


def _render_dashboard_shell(config: dict[str, Any]) -> None:
    """Render noindex 2-tab dashboard.html (Tab 1: Feed & Channels; Tab 2: Web Health & Raw JSON)."""
    base_url = config.get("base_url", "https://your-domain.com").rstrip("/")
    site_name = config.get("site_name", "Your News Brand")
    github_user = str(config.get("github_user") or "minhhotola-gif").strip()
    studio_repo = str(config.get("studio_repo") or "brightlifewire-studio").strip()
    raw_base = f"https://raw.githubusercontent.com/{github_user}/{studio_repo}/main/data"
    body_html = f"""<div class="page-prose" style="max-width: 1040px;">
  <h1>Operations &amp; Health Dashboard</h1>
  <p>Internal 2-tab monitor reading live <code>/data/news.json</code>, <code>dashboard_metrics.json</code>, and raw <code>web_health.json</code>.</p>
  <div style="display:flex;gap:0.75rem;margin:1rem 0 1.25rem;flex-wrap:wrap;">
    <button type="button" class="promo-cta" data-dash-tab="channels" style="cursor:pointer;">Tab 1: Feed &amp; Channels</button>
    <button type="button" class="promo-cta" data-dash-tab="health" style="cursor:pointer;background:#334155;">Tab 2: Web Health &amp; Raw JSON</button>
  </div>

  <section id="dash-panel-channels">
    <div id="dashboard-stats" class="takeaways-box">Loading feed metrics...</div>
    <div id="studio-channel-metrics" class="takeaways-box" style="margin-top:1rem;">Loading studio channel metrics...</div>
    <div id="dashboard-list" class="card-grid" style="margin-top:1rem;"></div>
  </section>

  <section id="dash-panel-health" hidden>
    <div id="health-summary" class="takeaways-box">Loading raw web_health.json...</div>
    <div id="health-endpoints" class="card-grid" style="margin-top:1rem;"></div>
    <h2 style="margin-top:1.5rem;">Raw <code>data/web_health.json</code> (Guardrail #4 Inspection)</h2>
    <pre id="health-raw-json" style="background:#0f172a;color:#e2e8f0;padding:1rem;border-radius:8px;overflow:auto;font-size:0.85rem;line-height:1.45;">Loading...</pre>
  </section>
</div>
<script>
(function () {{
  var RAW_BASE = "{html.escape(raw_base, quote=True)}";
  var tabButtons = document.querySelectorAll("[data-dash-tab]");
  var panelChannels = document.getElementById("dash-panel-channels");
  var panelHealth = document.getElementById("dash-panel-health");

  tabButtons.forEach(function (btn) {{
    btn.addEventListener("click", function () {{
      var target = btn.getAttribute("data-dash-tab");
      panelChannels.hidden = target !== "channels";
      panelHealth.hidden = target !== "health";
      tabButtons.forEach(function (b) {{
        b.style.background = b.getAttribute("data-dash-tab") === target ? "" : "#334155";
      }});
    }});
  }});

  fetch("/data/news.json", {{ cache: "no-store" }})
    .then(function (r) {{ return r.json(); }})
    .then(function (items) {{
      var stats = document.getElementById("dashboard-stats");
      var list = document.getElementById("dashboard-list");
      var counts = {{}};
      items.forEach(function (item) {{
        counts[item.category] = (counts[item.category] || 0) + 1;
      }});
      var summary = Object.keys(counts).map(function (k) {{ return k + ": " + counts[k]; }}).join(" | ");
      stats.textContent = "Published items in /data/news.json: " + items.length + (summary ? " (" + summary + ")" : "");
      items.slice(0, 12).forEach(function (item) {{
        var card = document.createElement("article");
        card.className = "article-card";
        var body = document.createElement("div");
        body.className = "article-card-body";
        var h3 = document.createElement("h3");
        h3.className = "article-card-title";
        var a = document.createElement("a");
        a.href = item.url;
        a.textContent = item.title;
        h3.appendChild(a);
        var meta = document.createElement("div");
        meta.className = "article-meta";
        meta.textContent = item.category + " · " + item.source_name + " · " + String(item.published_at || "").slice(0, 10);
        body.appendChild(h3);
        body.appendChild(meta);
        card.appendChild(body);
        list.appendChild(card);
      }});
    }})
    .catch(function () {{
      document.getElementById("dashboard-stats").textContent = "Could not load /data/news.json.";
    }});

  fetch(RAW_BASE + "/dashboard_metrics.json", {{ cache: "no-store" }})
    .then(function (r) {{ return r.json(); }})
    .then(function (metrics) {{
      var box = document.getElementById("studio-channel-metrics");
      if (!metrics || Object.keys(metrics).length === 0) {{
        box.textContent = "Studio Metrics: Awaiting first dashboard-3x-daily.yml run (dashboard_metrics.json is empty).";
        return;
      }}
      var ga4Status = (metrics.ga4 && metrics.ga4.status) || "unknown";
      var gcStatus = (metrics.goatcounter && metrics.goatcounter.status) || "unknown";
      var pagesCount = Array.isArray(metrics.facebook_pages) ? metrics.facebook_pages.length : 0;
      box.textContent = "Studio Metrics — Updated: " + (metrics.updated_at || "n/a") +
        " | Facebook Pages: " + pagesCount +
        " | GA4 status: " + ga4Status +
        " | GoatCounter status: " + gcStatus;
    }})
    .catch(function () {{
      document.getElementById("studio-channel-metrics").textContent = "Could not fetch studio dashboard_metrics.json.";
    }});

  fetch(RAW_BASE + "/web_health.json", {{ cache: "no-store" }})
    .then(function (r) {{ return r.json(); }})
    .then(function (health) {{
      var summary = document.getElementById("health-summary");
      var endpointsEl = document.getElementById("health-endpoints");
      var rawEl = document.getElementById("health-raw-json");
      rawEl.textContent = JSON.stringify(health, null, 2);

      var ga4State = (health.ga4 && health.ga4.status) || "unknown";
      var gcState = (health.goatcounter && health.goatcounter.status) || "unknown";
      var failures = Array.isArray(health.critical_failures) ? health.critical_failures.length : 0;
      summary.textContent = "Overall status: " + (health.status || "unknown") +
        " | Checked at: " + (health.checked_at || "n/a") +
        " | Critical failures: " + failures +
        " | GA4: " + ga4State +
        " | GoatCounter: " + gcState;

      var eps = health.endpoints || {{}};
      Object.keys(eps).forEach(function (name) {{
        var ep = eps[name] || {{}};
        var card = document.createElement("article");
        card.className = "article-card";
        var body = document.createElement("div");
        body.className = "article-card-body";
        var h3 = document.createElement("h3");
        h3.className = "article-card-title";
        h3.textContent = name + " — " + (ep.ok ? "OK" : "FAIL") + " (HTTP " + (ep.status_code || "err") + ")";
        var meta = document.createElement("div");
        meta.className = "article-meta";
        meta.textContent = "TTFB: " + (ep.ttfb_ms || "?") + " ms" + (ep.detail ? " | " + ep.detail : "");
        body.appendChild(h3);
        body.appendChild(meta);
        card.appendChild(body);
        endpointsEl.appendChild(card);
      }});
    }})
    .catch(function () {{
      document.getElementById("health-summary").textContent = "Could not fetch studio web_health.json.";
      document.getElementById("health-raw-json").textContent = "Fetch failed.";
    }});
}})();
</script>"""
    rendered = _render_layout(
        config=config,
        title=f"Dashboard | {site_name}",
        description="Internal newsroom status dashboard.",
        canonical_url=f"{base_url}/dashboard.html",
        body_html=body_html,
        robots="noindex, nofollow",
    )
    (REPO_ROOT / "dashboard.html").write_text(rendered, encoding="utf-8")


def _write_robots_txt(config: dict[str, Any]) -> None:
    base_url = config.get("base_url", "https://your-domain.com").rstrip("/")
    content = (
        "User-agent: *\n"
        "Allow: /\n"
        "Disallow: /dashboard.html\n\n"
        f"Sitemap: {base_url}/sitemap.xml\n"
    )
    (REPO_ROOT / "robots.txt").write_text(content, encoding="utf-8")


def _write_sitemap(config: dict[str, Any], published: list[dict[str, Any]]) -> None:
    """Write sitemap.xml with only the pages meant for search engines."""
    base_url = config.get("base_url", "https://your-domain.com").rstrip("/")
    categories = config.get("categories") or []
    urlset = ET.Element("urlset", xmlns="http://www.sitemaps.org/schemas/sitemap/0.9")

    def add_url(loc: str, lastmod: str = "") -> None:
        u = ET.SubElement(urlset, "url")
        ET.SubElement(u, "loc").text = loc
        if lastmod:
            ET.SubElement(u, "lastmod").text = lastmod

    guides = [a for a in published if is_indexable(a)]

    def newest(items: list[dict[str, Any]]) -> str:
        """Last real change; an always-now lastmod teaches Google to ignore the field."""
        return max((str(a.get("written_at") or a.get("published_at")) for a in items), default="")

    add_url(f"{base_url}/", newest(published))
    for legal in ("about.html", "editorial-policy.html", "privacy.html", "dmca.html"):
        add_url(f"{base_url}/{legal}")
    add_url(f"{base_url}/tools/")
    for tool in TOOLS:
        add_url(f"{base_url}/tools/{tool['slug']}/")
    for cat in categories:
        add_url(f"{base_url}/category/{cat['slug']}/", newest([a for a in published if a.get("category") == cat["slug"]]))
    for art in guides:
        add_url(f"{base_url}/articles/{art['slug']}/", newest([art]))

    ET.indent(urlset, space="  ")
    (REPO_ROOT / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(urlset, encoding="unicode") + "\n",
        encoding="utf-8",
    )


def _write_rss_feed(config: dict[str, Any], published: list[dict[str, Any]]) -> None:
    """Emit RSS 2.0 feed.xml with xmlns:media, xmlns:dc, RFC-822 pubDate, enclosure."""
    base_url = config.get("base_url", "https://your-domain.com").rstrip("/")
    site_name = config.get("site_name", "Your News Brand")
    cat_names = _category_name_map(config)

    rss = ET.Element(
        "rss",
        {
            "version": "2.0",
            "xmlns:media": "http://search.yahoo.com/mrss/",
            "xmlns:dc": "http://purl.org/dc/elements/1.1/",
            "xmlns:atom": "http://www.w3.org/2005/Atom",
        },
    )
    channel = ET.SubElement(rss, "channel")
    ET.SubElement(channel, "title").text = site_name
    ET.SubElement(channel, "link").text = f"{base_url}/"
    ET.SubElement(channel, "description").text = config.get(
        "niche", "US Tech, Personal Finance, Health, Home Energy & Daily News"
    )
    ET.SubElement(channel, "language").text = (config.get("language") or "en-US").lower()
    ET.SubElement(channel, "lastBuildDate").text = format_datetime(datetime.now(timezone.utc))
    ET.SubElement(
        channel,
        "atom:link",
        {"href": f"{base_url}/feed.xml", "rel": "self", "type": "application/rss+xml"},
    )

    for art in published[:MAX_FEED_ITEMS]:
        slug = art["slug"]
        link = f"{base_url}/articles/{slug}/"
        item = ET.SubElement(channel, "item")
        ET.SubElement(item, "title").text = str(art.get("title") or "")
        ET.SubElement(item, "link").text = link
        ET.SubElement(item, "guid", {"isPermaLink": "true"}).text = link
        ET.SubElement(item, "description").text = str(art.get("summary") or "")
        ET.SubElement(item, "pubDate").text = format_datetime(
            _parse_iso_dt(art.get("published_at") or art.get("written_at"))
        )
        ET.SubElement(item, "dc:creator").text = str(art.get("source_name") or f"{site_name} Desk")
        cat_slug = art.get("category") or "us-daily"
        ET.SubElement(item, "category").text = cat_names.get(cat_slug, cat_slug)

        img_rel = (art.get("image") or "").lstrip("/")
        if img_rel:
            img_url = f"{base_url}/{img_rel}"
            img_file = REPO_ROOT / img_rel
            img_size = str(art.get("image_size_bytes") or (img_file.stat().st_size if img_file.exists() else 0))
            ET.SubElement(
                item,
                "media:content",
                {
                    "url": img_url,
                    "medium": "image",
                    "type": "image/jpeg",
                    "width": str(FALLBACK_IMAGE_WIDTH),
                    "height": str(FALLBACK_IMAGE_HEIGHT),
                },
            )
            ET.SubElement(
                item,
                "enclosure",
                {"url": img_url, "length": img_size, "type": "image/jpeg"},
            )

    ET.indent(rss, space="  ")
    (REPO_ROOT / "feed.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(rss, encoding="unicode") + "\n",
        encoding="utf-8",
    )


def main() -> None:
    """Build full static site, category pages, articles, sitemaps, RSS feed, and data/news.json."""
    config = load_site_config()
    articles: list[dict[str, Any]] = load_json(ARTICLES_PATH, [])
    published = _get_published_articles(articles)

    # 1. Index page
    (REPO_ROOT / "index.html").write_text(_render_homepage(config, published), encoding="utf-8")

    # 2. Category hub pages
    for cat in config.get("categories") or []:
        cat_dir = REPO_ROOT / "category" / cat["slug"]
        cat_dir.mkdir(parents=True, exist_ok=True)
        (cat_dir / "index.html").write_text(
            _render_category_page(config, cat, published),
            encoding="utf-8",
        )

    # 3. Calculators
    base_url = config.get("base_url", "").rstrip("/")
    site_name = config.get("site_name", "")
    tool_pages = [("", "Free Calculators", "Free calculators for outage backup, indoor air and savings.", "general", render_tools_hub())]
    cat_names = _category_name_map(config)
    tool_pages += [
        (t["slug"], t["title"], t["description"], t["category"], render_tool_body(t, _render_related({"slug": "", "tool": t["slug"], "category": t["category"]}, published, cat_names)))
        for t in TOOLS
    ]
    for slug, title, description, category, body_html in tool_pages:
        path = f"tools/{slug}/" if slug else "tools/"
        (REPO_ROOT / path).mkdir(parents=True, exist_ok=True)
        (REPO_ROOT / path / "index.html").write_text(
            _render_layout(
                config=config,
                title=f"{title} | {site_name}",
                description=description,
                canonical_url=f"{base_url}/{path}",
                body_html=body_html,
                body_category=category,
                active_nav="tools",
                json_ld_blocks=[
                    _breadcrumb_ld(base_url, [("Home", "/"), ("Calculators", "/tools/")] + ([(title, f"/{path}")] if slug else []))
                ],
            ),
            encoding="utf-8",
        )

    # 4. Article detail pages
    for art in published:
        art_dir = REPO_ROOT / "articles" / art["slug"]
        art_dir.mkdir(parents=True, exist_ok=True)
        (art_dir / "index.html").write_text(
            _render_article_page(config, art, published),
            encoding="utf-8",
        )

    (REPO_ROOT / "404.html").write_text(
        _render_layout(
            config=config,
            title=f"Page not found | {site_name}",
            description="This page does not exist.",
            canonical_url=f"{base_url}/404.html",
            body_html=f'<h1>Page not found</h1><p>Try one of these instead.</p><div class="card-grid">{"".join(render_tool_card(t) for t in TOOLS)}</div>',
            robots="noindex, follow",
        ),
        encoding="utf-8",
    )

    # 5. E-E-A-T legal pages, dashboard shell, robots.txt, sitemaps, RSS, and data/news.json
    _render_legal_pages(config)
    _render_dashboard_shell(config)
    _write_robots_txt(config)
    _write_sitemap(config, published)
    _write_rss_feed(config, published)

    news_items = _build_news_json_items(published)
    save_json(NEWS_PATH, news_items)

    print(
        f"[build_seo] Built site: {len(published)} articles, "
        f"{len(config.get('categories') or [])} categories, "
        f"{len(news_items)} news.json items."
    )


if __name__ == "__main__":
    main()
