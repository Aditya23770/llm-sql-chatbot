"""The chat page shows people their question and the answer, never internal numbers."""

from pathlib import Path

PAGE = Path(__file__).resolve().parents[2] / "public" / "index.html"


def test_page_does_not_show_timing_or_token_counts():
    html = PAGE.read_text(encoding="utf-8")
    for leak in ("r.usage", "total_ms", "first_token_ms", "input_tokens", "output_tokens", "cached_tokens"):
        assert leak not in html, f"the page reads {leak}, which would show internal numbers to users"


def test_result_headers_are_shown_as_words_not_snake_case():
    html = PAGE.read_text(encoding="utf-8")
    assert "function headerLabel" in html
    assert "headerLabel(c)" in html
