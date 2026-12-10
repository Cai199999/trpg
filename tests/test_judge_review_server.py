import json
from pathlib import Path

import pytest

from scripts.judge_review_server import RatingStore


def _session(tmp_path: Path) -> Path:
    session = tmp_path / "session"
    session.mkdir()
    (session / "blind_pairs.json").write_text(
        json.dumps(
            {
                "pairs": [
                    {
                        "pair_id": "pair_01",
                        "context": "测试",
                        "story_a": "A",
                        "story_b": "B",
                    }
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return session


def test_rating_store_counts_votes_and_suggestions(tmp_path: Path) -> None:
    store = RatingStore(_session(tmp_path))
    store.put(pair_id="pair_01", rater="rater1", winner="A", suggestion="更连贯")
    store.put(pair_id="pair_01", rater="rater2", winner="B", suggestion="")
    summary = store.summary()
    assert summary["total_votes"] == 2
    pair = summary["pairs"][0]
    assert pair["counts"] == {"A": 1, "B": 1, "tie": 0}
    assert {vote["rater"] for vote in pair["votes"]} == {"rater1", "rater2"}
    assert any(vote["suggestion"] == "更连贯" for vote in pair["votes"])
    csv_text = store.export_csv()
    assert "pair_id,rater,winner,suggestion" in csv_text
    assert "pair_01,rater1,A,更连贯" in csv_text


def test_rating_store_updates_same_rater(tmp_path: Path) -> None:
    store = RatingStore(_session(tmp_path))
    store.put(pair_id="pair_01", rater="rater1", winner="A", suggestion="old")
    store.put(pair_id="pair_01", rater="rater1", winner="B", suggestion="new")
    summary = store.summary()
    assert summary["total_votes"] == 1
    vote = summary["pairs"][0]["votes"][0]
    assert vote["winner"] == "B"
    assert vote["suggestion"] == "new"


def test_rating_store_rejects_invalid_input(tmp_path: Path) -> None:
    store = RatingStore(_session(tmp_path))
    with pytest.raises(ValueError):
        store.put(pair_id="missing", rater="r", winner="A", suggestion="")
    with pytest.raises(ValueError):
        store.put(pair_id="pair_01", rater="", winner="A", suggestion="")
    with pytest.raises(ValueError):
        store.put(pair_id="pair_01", rater="r", winner="X", suggestion="")
