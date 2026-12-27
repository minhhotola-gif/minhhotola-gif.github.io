"""
show_source.py — Print the sentences of a guide's official source pages that match
a pattern, as the bot sees them. For checking a published guide by hand when a
source cannot be opened from elsewhere. Reads only; writes nothing.

Usage: TOPIC_ID=us-daily-3 PATTERN="arrest|suspect" python scripts/show_source.py
"""

from __future__ import annotations

import os
import re
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from common import load_site_config  # noqa: E402
from source_reader import read_sources  # noqa: E402

MAX_SENTENCES = 25


def main() -> None:
    """Print matching sentences for each readable source of one topic."""
    topic_id = os.getenv("TOPIC_ID", "").strip()
    pattern = re.compile(os.getenv("PATTERN", "").strip() or r"\d", re.IGNORECASE)
    topics = (load_site_config().get("niche_seo") or {}).get("seed_topics") or []
    topic = next((t for t in topics if t.get("id") == topic_id), None)
    if not topic:
        sys.exit(f"Unknown topic id: {topic_id}. Known: {', '.join(str(t.get('id')) for t in topics)}")
    for source in read_sources(topic["sources"]):
        print(f"\n=== {source['name']} {source['url']}")
        sentences = [s for s in re.split(r"(?<=[.!?])\s+", source["text"]) if pattern.search(s)]
        for sentence in sentences[:MAX_SENTENCES]:
            print(f"- {sentence[:400]}")


if __name__ == "__main__":
    main()
