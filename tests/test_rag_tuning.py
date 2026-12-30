"""14.8C RAG 日志分析/检索调优 profile/离线比较回归。"""

from __future__ import annotations

import json
from types import SimpleNamespace

from app.application import rag_log_service
from app.application.game_service import GameService
from app.application.retrieval_service import RetrievalService
from app.domain import rag_log as rag_log_domain
from app.domain.rag_log import build_log_payload
from app.domain.rag_tuning import (
    BASELINE_PROFILE,
    TUNING_PROFILES,
    analyze_logs,
    apply_profile_to_candidates,
    compare_profiles,
    resolve_tuning_profile,
)
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session


def _payload(
    *,
    seqs_scores: list[tuple[int, str, float, str]],
    injected: list[int] | None = None,
    used: list[int] | None = None,
    deduped: list[int] | None = None,
    query: str = "你刚才说门后有什么",
    room_id: int = 1,
    reference: bool = True,
    private_terms: list[str] | None = None,
) -> dict:
    candidates = [
        {
            "event_id": seq * 10,
            "seq": seq,
            "type": event_type,
            "category": "narrative" if event_type == "narrative.completed" else "action",
            "score": score,
            "source": source,
            "text_hash": f"h{seq}",
        }
        for seq, event_type, score, source in seqs_scores
    ]
    injected_seqs = (
        list(injected)
        if injected is not None
        else [seq for seq, _, _, _ in seqs_scores]
    )
    items = [
        {
            "seq": seq,
            "event_id": seq * 10,
            "type": event_type,
            "text": f"事件 {seq} 的公开文本",
            "text_hash": f"h{seq}",
            "source": source,
        }
        for seq, event_type, _, source in seqs_scores
        if seq in set(injected_seqs)
    ]
    removed = [
        {
            "event_id": seq * 10,
            "seq": seq,
            "type": "narrative.completed",
            "text_hash": f"h{seq}",
            "reason": "recent_message",
        }
        for seq in (deduped or [])
    ]
    retrieval = {
        "terms": ["门后"],
        "is_reference": reference,
        "top_k": len(candidates),
        "char_budget": 700,
        "candidates": candidates,
        "items": items,
        "deduped": len(removed),
        "removed_items": removed,
        "reference_phrases": ["你刚才说"] if reference else [],
        "filter_meta": {
            "scope": "gm",
            "event_types": ["narrative.completed", "action.declared"],
            "visibility": "gm_all",
        },
        "usage": {
            "match_types": [
                {"seq": seq, "match_type": "lexical", "score": None}
                for seq in (used or [])
            ],
            "lexical_count": len(used or []),
            "semantic_count": 0,
            "semantic_status": "disabled",
        },
    }
    return build_log_payload(
        room_id=room_id,
        query=query,
        retrieval=retrieval,
        turn_id="t1",
        private_terms=private_terms,
    )


def test_profiles_resolve_and_rerank_deterministically() -> None:
    baseline = resolve_tuning_profile("baseline")
    assert baseline["name"] == BASELINE_PROFILE
    assert baseline["event_type_weights"] == {}
    assert baseline["source_weights"] == {}
    boosted = resolve_tuning_profile("narrative_clue_boost")
    assert boosted["event_type_weights"]["narrative.completed"] == 1.25
    unknown = resolve_tuning_profile("not_exist")
    assert unknown["name"] == BASELINE_PROFILE
    assert set(TUNING_PROFILES) >= {BASELINE_PROFILE, "narrative_clue_boost"}

    candidates = [
        {
            "seq": 1,
            "type": "action.declared",
            "score": 10.0,
            "source": "keyword",
            "rank": 1,
        },
        {
            "seq": 2,
            "type": "narrative.completed",
            "score": 9.0,
            "source": "keyword",
            "rank": 2,
        },
    ]
    baseline_ranked = apply_profile_to_candidates(candidates, "baseline")
    assert [item["seq"] for item in baseline_ranked] == [1, 2]
    boosted_ranked = apply_profile_to_candidates(candidates, "narrative_clue_boost")
    assert [item["seq"] for item in boosted_ranked] == [2, 1]
    assert boosted_ranked[0]["rank"] == 1
    assert boosted_ranked[0]["original_score"] == 9.0
    assert candidates[0]["score"] == 10.0  # 输入不被修改
    again = apply_profile_to_candidates(candidates, "narrative_clue_boost")
    assert again == boosted_ranked


def test_analyze_logs_identifies_low_recall_and_keeps_redaction() -> None:
    secret = "绝密暗线丙"
    logs = [
        {
            "id": 1,
            "payload": _payload(
                seqs_scores=[],
                injected=[],
                query=f"你刚才说{secret}在哪里",
                private_terms=[secret],
                reference=True,
            ),
        },
        {
            "id": 2,
            "payload": _payload(
                seqs_scores=[(1, "narrative.completed", 5.0, "keyword")],
                injected=[],
                deduped=[1],
                query="你刚才说什么",
            ),
        },
        {
            "id": 3,
            "payload": _payload(
                seqs_scores=[
                    (3, "narrative.completed", 6.0, "keyword"),
                    (4, "clue.discovered", 4.0, "vector"),
                ],
                injected=[3, 4],
                used=[],
                reference=False,
                query="灯塔的线索",
            ),
        },
        {
            "id": 4,
            "payload": _payload(
                seqs_scores=[(5, "narrative.completed", 6.0, "keyword")],
                injected=[5],
                used=[5],
                reference=False,
                query="钟楼",
            ),
        },
    ]
    analysis = analyze_logs(logs)
    dumped = json.dumps(analysis, ensure_ascii=False)
    assert secret not in dumped
    assert analysis["total"] == 4
    assert analysis["hit_zero_count"] == 1
    assert analysis["injected_zero_count"] == 2
    assert analysis["dedupe_saturated_count"] == 1
    assert analysis["used_zero_count"] == 1
    assert analysis["reference"]["total"] == 2
    assert analysis["reference"]["low_recall"] == 2
    reasons = {item["reason"] for item in analysis["low_recall_queries"]}
    assert {"hit_miss", "dedupe_saturated", "used_zero"} <= reasons
    assert analysis["by_source"]["keyword"] >= 3
    assert analysis["by_event_type"]["narrative.completed"] >= 3


def test_compare_profiles_reproducible_and_recommends_improvement() -> None:
    logs = [
        {
            "id": 1,
            "payload": _payload(
                seqs_scores=[
                    (1, "action.declared", 10.0, "keyword"),
                    (2, "narrative.completed", 9.0, "keyword"),
                    (3, "clue.discovered", 8.0, "keyword"),
                ],
                injected=[1, 2, 3],
                used=[1],
                query="刚才门后有什么",
            ),
        },
        {
            "id": 2,
            "payload": _payload(
                seqs_scores=[
                    (4, "action.declared", 10.0, "keyword"),
                    (5, "narrative.completed", 9.5, "keyword"),
                ],
                injected=[4, 5],
                used=[4],
                query="刚才发生了什么",
            ),
        },
    ]
    eval_set = {
        "schema_version": rag_log_domain.EVAL_SET_SCHEMA_VERSION,
        "cases": [
            {
                "id": "c1",
                "log_id": 1,
                "query": "刚才门后有什么",
                "scope": "gm",
                "expected_seqs": [2, 3],
            },
            {
                "id": "c2",
                "log_id": 2,
                "query": "刚才发生了什么",
                "scope": "gm",
                "expected_seqs": [5],
            },
        ],
    }
    first = compare_profiles(
        logs,
        eval_set,
        profiles=["baseline", "narrative_clue_boost", "reference_recent_focus"],
        default_top_k=10,
    )
    second = compare_profiles(
        logs,
        eval_set,
        profiles=["baseline", "narrative_clue_boost", "reference_recent_focus"],
        default_top_k=10,
    )
    assert first == second
    assert first["labeled"] is True
    by_name = {item["name"]: item for item in first["profiles"]}
    baseline = by_name["baseline"]
    boost = by_name["narrative_clue_boost"]
    assert baseline["metrics"]["mrr"] == 0.5
    assert boost["metrics"]["mrr"] > baseline["metrics"]["mrr"]
    assert boost["no_regression"] is True
    assert boost["improved"] is True
    assert first["gate_ok"] is True
    assert first["recommended_profile"] in {
        "narrative_clue_boost",
        "reference_recent_focus",
    }
    assert first["default_profile_unchanged"] is True

    unlabeled = compare_profiles(
        logs,
        {"schema_version": rag_log_domain.EVAL_SET_SCHEMA_VERSION, "cases": []},
        profiles=["baseline", "narrative_clue_boost"],
    )
    assert unlabeled["labeled"] is False
    assert unlabeled["gate_ok"] is False
    assert unlabeled["recommended_profile"] == "baseline"


def test_retrieval_toggle_and_profile_changes_ranking(monkeypatch) -> None:
    service = GameService()
    created = service.create_session()
    repo = GameRepository()
    with db_session() as session:
        room = repo.get_room(session, created.session_id)
        assert room is not None
        narrative = repo.append_event(
            session,
            room,
            "narrative.completed",
            "table",
            "table",
            "ai",
            None,
            {"text": "钟楼黑影压下来"},
        )
        action = repo.append_event(
            session,
            room,
            "action.declared",
            "table",
            "table",
            "player",
            None,
            {"text": "钟楼黑影压下来"},
        )
        baseline = RetrievalService(repo, top_k=2, profile="baseline").retrieve(
            session, room, "你刚才说钟楼黑影", scope="gm"
        )
        boosted = RetrievalService(
            repo, top_k=2, profile="narrative_clue_boost"
        ).retrieve(session, room, "你刚才说钟楼黑影", scope="gm")
        assert baseline["tuning_profile"] == "baseline"
        assert boosted["tuning_profile"] == "narrative_clue_boost"
        assert baseline["candidates"][0]["seq"] == action.seq
        assert boosted["candidates"][0]["seq"] == narrative.seq
        assert {item["seq"] for item in boosted["items"]} == {
            narrative.seq,
            action.seq,
        }
        assert boosted["candidates"][0]["type"] == "narrative.completed"
        monkeypatch.setattr(
            __import__("app.config", fromlist=["settings"]).settings,
            "retrieval_enabled",
            False,
        )
        disabled = RetrievalService(repo, top_k=2).retrieve(
            session, room, "你刚才说钟楼黑影", scope="gm"
        )
        assert disabled["disabled"] is True
        assert disabled["count"] == 0
        assert disabled["candidates"] == []


def test_rag_tune_cli_offline_analyze_and_compare(tmp_path, capsys) -> None:
    from scripts.rag_tune import main as rag_tune_main

    logs = [
        {
            "id": 1,
            "payload": _payload(
                seqs_scores=[
                    (1, "action.declared", 10.0, "keyword"),
                    (2, "narrative.completed", 9.0, "keyword"),
                ],
                injected=[1, 2],
                used=[1],
                query="刚才门后有什么",
            )
        }
    ]
    eval_set = {
        "schema_version": rag_log_domain.EVAL_SET_SCHEMA_VERSION,
        "cases": [
            {
                "id": "c1",
                "log_id": 1,
                "query": "刚才门后有什么",
                "scope": "gm",
                "expected_seqs": [2],
            }
        ],
    }
    logs_path = tmp_path / "logs.json"
    eval_path = tmp_path / "eval.json"
    out_path = tmp_path / "out.json"
    logs_path.write_text(json.dumps(logs, ensure_ascii=False), encoding="utf-8")
    eval_path.write_text(json.dumps(eval_set, ensure_ascii=False), encoding="utf-8")
    code = rag_tune_main(
        [
            "--analyze",
            "--compare",
            "--logs-file",
            str(logs_path),
            "--eval-set",
            str(eval_path),
            "--profiles",
            "baseline,narrative_clue_boost",
            "--json-out",
            str(out_path),
        ]
    )
    assert code == 0
    output = json.loads(out_path.read_text(encoding="utf-8"))
    assert output["analysis"]["total"] == 1
    assert output["comparison"]["recommended_profile"] == "narrative_clue_boost"
    assert capsys.readouterr().out
