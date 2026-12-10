from scripts.judge_review_page import build_html


def test_review_page_contains_pair_buttons_and_suggestion() -> None:
    html = build_html(
        [
            {
                "pair_id": "pair_01",
                "context": "黑鸦堡测试",
                "story_a": "故事 A 内容",
                "story_b": "故事 B 内容",
            }
        ],
        session_name="session-01",
        rater="rater1",
    )
    assert "故事 A" in html
    assert "故事 B" in html
    assert "pair_01" in html
    assert "建议 / 理由" in html
    assert "导出评分 CSV" in html
    assert 'data-side="A"' in html
    assert 'data-side="B"' in html
    assert "suggestion" in html
    assert "/api/rating" in html
    assert "saveRating" in html
    assert "/summary.html" in html


def test_review_page_escapes_story_html() -> None:
    html = build_html(
        [
            {
                "pair_id": "pair_01",
                "context": "",
                "story_a": "<script>alert(1)</script>",
                "story_b": "正常",
            }
        ],
        session_name="session",
        rater="",
    )
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;" in html
