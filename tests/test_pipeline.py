"""Offline tests for the publishing pipeline. Run: python -m unittest discover tests"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import check_pipeline  # noqa: E402
import editorial_guard  # noqa: E402
import gemini_client  # noqa: E402
import publish_niche_seo  # noqa: E402
import write_articles  # noqa: E402

NOW = datetime.now(timezone.utc)


class FakeResponse:
    def __init__(self, status: int, payload: dict | None = None) -> None:
        self.status_code = status
        self._payload = payload or {}
        self.text = json.dumps(self._payload)

    def json(self) -> dict:
        return self._payload


def answer(text: str) -> FakeResponse:
    return FakeResponse(200, {"candidates": [{"content": {"parts": [{"text": text}]}}]})


@mock.patch.dict(os.environ, {"GEMINI_API_KEYS": "k1,k2", "GEMINI_API_KEY_4": "", "GEMINI_API_KEY_5": ""})
@mock.patch("gemini_client.time.sleep")
class GeminiClientTest(unittest.TestCase):
    def test_retries_without_thinking_config_after_400(self, _sleep: mock.Mock) -> None:
        sent: list[bool] = []

        def post(_url: str, **kwargs: object) -> FakeResponse:
            has_thinking = "thinkingConfig" in kwargs["json"]["generationConfig"]
            sent.append(has_thinking)
            return FakeResponse(400) if has_thinking else answer('{"a": 1}')

        with mock.patch("gemini_client.requests.post", side_effect=post):
            self.assertEqual(gemini_client.generate_json("hi"), {"a": 1})
        self.assertEqual(sent, [True, False])

    def test_falls_back_to_next_model_after_404(self, _sleep: mock.Mock) -> None:
        def post(url: str, **_kwargs: object) -> FakeResponse:
            return FakeResponse(404) if "/old:" in url else answer('{"ok": true}')

        with mock.patch("gemini_client.requests.post", side_effect=post):
            self.assertEqual(gemini_client.generate_json("hi", models=["old", "new"]), {"ok": True})

    def test_raises_when_everything_fails(self, _sleep: mock.Mock) -> None:
        with mock.patch("gemini_client.requests.post", return_value=FakeResponse(400)):
            with self.assertRaises(gemini_client.GeminiError):
                gemini_client.generate_json("hi")

    def test_bad_json_is_a_gemini_error(self, _sleep: mock.Mock) -> None:
        with mock.patch("gemini_client.requests.post", return_value=answer("{broken")):
            with self.assertRaises(gemini_client.GeminiError):
                gemini_client.generate_json("hi")


class GuardTest(unittest.TestCase):
    def test_flags_figures_missing_from_sources(self) -> None:
        body = "<p>Coverage is $250,000 and saves 20 percent.</p>"
        found = editorial_guard.unsupported_figures(body, "insured to $250,000", money_and_percent_only=True)
        self.assertEqual(found, ["20 percent"])

    def test_rejects_claimed_experience(self) -> None:
        article = {"title": "A long enough title", "body_html": "<p>As a consumer journalist I look.</p><p>More.</p>"}
        ok, reasons = editorial_guard.validate_article(article, min_words=1, require_attribution=False)
        self.assertFalse(ok)
        self.assertIn("first-hand", reasons[0])


class SelectionTest(unittest.TestCase):
    def test_brief_needs_fresh_item_with_enough_facts(self) -> None:
        cutoff = NOW - timedelta(hours=36)
        fresh = {"published_at": NOW.isoformat(), "rss_summary": "word " * 30, "source_title": "Fed holds rates"}
        self.assertTrue(write_articles._is_usable(fresh, cutoff, 25))
        self.assertFalse(write_articles._is_usable({**fresh, "rss_summary": "too short"}, cutoff, 25))
        self.assertFalse(write_articles._is_usable({**fresh, "published_at": "2026-01-01T00:00:00Z"}, cutoff, 25))
        self.assertFalse(write_articles._is_usable({**fresh, "source_title": "Almanac: December 20"}, cutoff, 25))

    def test_guides_rewrite_first_and_never_repeat(self) -> None:
        sources = [{"name": "a", "url": "a"}, {"name": "b", "url": "b"}]
        topics = [{"id": i, "sources": sources} for i in ("new", "old", "done")]
        topics.append({"id": "unsourced", "sources": []})
        base = {"article_type": "evergreen_seo", "status": "published"}
        articles = [{**base, "seed_topic_id": "old"}, {**base, "seed_topic_id": "done", "sources": sources}]
        queue = publish_niche_seo._topics_to_write(topics, articles)
        self.assertEqual([t["id"] for t, _ in queue], ["old", "new"])


class CheckPipelineTest(unittest.TestCase):
    def test_reports_outage_and_silence(self) -> None:
        status = {"guides": {"checked_at": NOW.isoformat(), "gemini": {"ok": 0, "failed": 2, "last_error": "HTTP 400"}}}
        old = [{"status": "published", "written_at": (NOW - timedelta(days=4)).isoformat()}]
        self.assertEqual(len(check_pipeline.find_problems(status, old, NOW)), 2)

    def test_quiet_when_healthy(self) -> None:
        status = {"guides": {"checked_at": NOW.isoformat(), "gemini": {"ok": 2, "failed": 1}}}
        recent = [{"status": "published", "written_at": NOW.isoformat()}]
        self.assertEqual(check_pipeline.find_problems(status, recent, NOW), [])


if __name__ == "__main__":
    unittest.main()
