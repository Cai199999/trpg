import csv
import json
from pathlib import Path

from scripts.judge_calibration import export_pairs, score_ratings


def _write_pairs(tmp_path: Path) -> Path:
    left = tmp_path / "left.txt"
    right = tmp_path / "right.txt"
    left.write_text("故事一：调查员走进门厅，发现湿脚印。", encoding="utf-8")
    right.write_text("故事二：调查员直接离开古堡。", encoding="utf-8")
    pairs = tmp_path / "pairs.json"
    pairs.write_text(
        json.dumps(
            {
                "pairs": [
                    {
                        "id": "pair_01",
                        "context": "测试",
                        "a": str(left),
                        "b": str(right),
                    }
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return pairs


def _write_ratings(session: Path, votes: list[tuple[str, str]]) -> None:
    path = session / "ratings.csv"
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        fields = list(reader.fieldnames or [])
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for rater, winner in votes:
            writer.writerow({"pair_id": "pair_01", "rater": rater, "winner": winner})


def test_export_creates_blind_pairs_and_mapping(tmp_path: Path) -> None:
    pairs = _write_pairs(tmp_path)
    session = tmp_path / "session"
    result = export_pairs(str(pairs), str(session), seed=3)
    assert result["pairs"] == 1
    blind = json.loads((session / "blind_pairs.json").read_text(encoding="utf-8"))
    assert len(blind["pairs"]) == 1
    assert blind["pairs"][0]["pair_id"] == "pair_01"
    mapping = json.loads((session / "mapping.json").read_text(encoding="utf-8"))
    assert set(mapping["pair_01"]) >= {"a", "b", "source_a", "source_b"}
    assert (session / "ratings.csv").exists()


def test_score_ratings_computes_inter_rater_agreement(tmp_path: Path) -> None:
    pairs = _write_pairs(tmp_path)
    session = tmp_path / "session"
    export_pairs(str(pairs), str(session), seed=3)
    _write_ratings(session, [("rater1", "A"), ("rater2", "A")])
    report = score_ratings(str(session))
    assert report["pairs"] == 1
    assert report["human_agreement"] == 1.0
    assert report["rows"][0]["human"] == "A"

    _write_ratings(session, [("rater1", "A"), ("rater2", "B")])
    report = score_ratings(str(session))
    assert report["human_agreement"] == 0.0
    assert report["rows"][0]["human"] == "tie"


def test_score_ratings_reads_exported_files(tmp_path: Path) -> None:
    pairs = _write_pairs(tmp_path)
    session = tmp_path / "session"
    export_pairs(str(pairs), str(session), seed=3)
    (session / "ratings.csv").unlink()
    for rater, winner in (("rater1", "A"), ("rater2", "A")):
        path = session / f"ratings_{rater}.csv"
        path.write_text(
            "pair_id,rater,winner\n" f"pair_01,{rater},{winner}\n",
            encoding="utf-8",
        )
    report = score_ratings(str(session))
    assert report["pairs"] == 1
    assert report["human_votes"] == 2
    assert report["human_agreement"] == 1.0


def test_export_and_score_1to5_scores(tmp_path: Path) -> None:
    pairs = _write_pairs(tmp_path)
    session = tmp_path / "session"
    export_pairs(str(pairs), str(session), seed=3)
    assert (session / "ratings_1to5.csv").exists()
    assert (session / "rubric-1to5.md").exists()
    score_file = session / "ratings_1to5_rater1.csv"
    score_file.write_text(
        "pair_id,rater,side,overall,coherence,consistency,relevance,engagement,empathy,surprise,complexity,character_development,world_atmosphere\n"
        "pair_01,rater1,A,4,4,5,4,4,3,4,4,4,5\n"
        "pair_01,rater1,B,2,3,3,2,2,2,2,2,2,3\n",
        encoding="utf-8",
    )
    report = score_ratings(str(session))
    summary = report["score_summary"]
    assert summary["rated_rows"] == 2
    assert summary["pairs_with_scores"] == 1
    assert summary["fields"]["overall"]["A_mean"] == 4.0
    assert summary["fields"]["overall"]["B_mean"] == 2.0
