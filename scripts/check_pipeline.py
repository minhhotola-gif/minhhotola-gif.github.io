"""
check_pipeline.py — Last workflow step: exit with an error when the AI writer is
down or nothing has been published for days, so GitHub emails the owner instead
of showing green runs that publish nothing.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from common import ARTICLES_PATH, PIPELINE_STATUS_PATH, load_json  # noqa: E402

RECENT = timedelta(hours=1)
MAX_SILENCE = timedelta(days=3)


def _parse_utc(value: Any) -> datetime:
    return datetime.fromisoformat(str(value).replace("Z", "+00:00"))


def find_problems(status: dict[str, Any], articles: list[dict[str, Any]], now: datetime) -> list[str]:
    """Return human-readable problems found in this run and in the recent output."""
    problems: list[str] = []
    for step, info in status.items():
        gemini = info.get("gemini") or {}
        if now - _parse_utc(info["checked_at"]) <= RECENT and gemini.get("failed") and not gemini.get("ok"):
            problems.append(f"{step}: every Gemini call failed. Last error: {gemini.get('last_error')}")
    written = [_parse_utc(a["written_at"]) for a in articles if a.get("status") == "published" and a.get("written_at")]
    if not written or now - max(written) > MAX_SILENCE:
        problems.append(f"Nothing published for more than {MAX_SILENCE.days} days.")
    return problems


def main() -> None:
    """Print problems as GitHub error annotations and fail the job if there are any."""
    problems = find_problems(load_json(PIPELINE_STATUS_PATH, {}), load_json(ARTICLES_PATH, []), datetime.now(timezone.utc))
    for problem in problems:
        print(f"::error::{problem}")
    if problems:
        sys.exit(1)
    print("[check_pipeline] OK")


if __name__ == "__main__":
    main()
