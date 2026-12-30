"""14.8A RAG 结构化检索日志、脱敏回放、统计聚合与标注评测骨架回归。"""

from __future__ import annotations

import copy
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

from sqlalchemy import select

from app.application import rag_log_service
from app.application.context_service import ContextService
from app.application.game_service import GameService
from app.application.retrieval_service import RetrievalService
from app.domain import rag_log as rag_log_domain
from app.domain.rag_log import (
    SCHEMA_VERSION,
    build_log_payload,
    evaluate_eval_set,
    replay_log_payload,
)
from app.infrastructure.db.models import RagRetrievalLog, RoomCharacter, TurnSnapshot
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session


def _fake_retrieval() -> dict:
    return {
        "query": "你刚才说门后有什么",
        "scope": "gm",
        "is_reference": True,
        "terms": ["门后", "刚才"],
        "fallback": False,
        "top_k": 4,
        "sources": {"keyword": 2, "recent": 1},
        "count": 2,
        "char_budget": 700,
        "latency_ms": 12.5,
        "reference_phrases": ["你刚才说", "刚才"],
        "filter_meta": {
            "scope": "gm",
            "event_types": ["action.declared", "narrative.completed"],
            "visibility": "gm_all",
            "exclude_seq": 12,
            "seq_before": 12,
            "time_range": "all_before_seq",
        },
        "candidates": [
            {
                "event_id": 101,
                "seq": 5,
                "type": "narrative.completed",
                "category": "narrative",
                "score": 8.5,
                "source": "keyword",
                "text_hash": "hash-5",
                "redacted": False,
                "text": "不应进入日志的候选原文",
            },
            {
                "event_id": 102,
                "seq": 7,
                "type": "narrative.completed",
                "category": "narrative",
                "score": 2.0,
                "source": "recent",
                "text_hash": "hash-7",
                "redacted": False,
            },
            {
                "event_id": 111,
                "seq": 11,
                "type": "narrative.completed",
                "category": "narrative",
                "score": 0.0,
                "source": "recent",
                "text_hash": "hash-11",
                "redacted": False,
            },
        ],
        "items": [
            {
                "seq": 5,
                "event_id": 101,
                "type": "narrative.completed",
                "role": "GM",
                "category": "narrative",
                "text": "门后传来抓挠声",
                "text_hash": "hash-5",
                "score": 8.5,
                "source": "keyword",
            },
            {
                "seq": 11,
                "event_id": 111,
                "type": "narrative.completed",
                "role": "GM",
                "category": "narrative",
                "text": "走廊灯灭了",
                "text_hash": "hash-11",
                "score": 0.0,
                "source": "recent",
            },
        ],
        "deduped": 1,
        "removed_items": [
            {
                "event_id": 102,
                "seq": 7,
                "type": "narrative.completed",
                "text_hash": "hash-7",
                "reason": "recent_message",
            }
        ],
        "embedding": {
            "enabled": True,
            "used": True,
            "tokens": 42,
            "error": "",
            "fallback": False,
            "model": "embed-test",
        },
    }


def test_build_log_payload_schema_and_redaction_never_contains_secrets() -> None:
    secret = "守塔人其实是被附身的容器"
    retrieval = _fake_retrieval()
    retrieval["query"] = f"你刚才说{secret}吗"
    retrieval["items"][0]["text"] = f"门后{secret}的声音"
    retrieval["embedding"]["error"] = f"embedding failed: {secret}"
    payload = build_log_payload(
        room_id=9,
        turn_id="t1",
        node_id="kn_01",
        chain_id="chain_root",
        branch_id="",
        trace_id="trace-1",
        phase="plan",
        scope="gm",
        query=f"你刚才说{secret}吗",
        private_terms=[secret],
        retrieval=retrieval,
        prompt_section="retrieval",
        recent_messages=6,
    )
    dumped = json.dumps(payload, ensure_ascii=False)
    assert payload["schema_version"] == SCHEMA_VERSION
    assert secret not in dumped
    assert "不应进入日志的候选原文" not in dumped
    assert "……" in payload["query"]
    assert payload["redaction"]["query_redacted_count"] >= 1
    assert payload["redaction"]["total_count"] >= 1
    assert payload["reference"]["is_reference"] is True
    assert payload["reference"]["phrases"]
    assert payload["entities"]
    assert payload["filters"]["event_types"]
    assert payload["filters"]["visibility"] == "gm_all"
    assert payload["filters"]["seq_before"] == 12
    assert payload["filters"]["node_id"] == "kn_01"
    assert payload["candidates"][0]["seq"] == 5
    assert "text" not in payload["candidates"][0]
    assert payload["dedupe"]["count"] == 1
    assert payload["dedupe"]["removed"][0]["seq"] == 7
    assert payload["dedupe"]["removed"][0]["reason"] == "recent_message"
    assert payload["injection"]["seqs"] == [5, 11]
    assert payload["injection"]["prompt_section"] == "retrieval"
    assert payload["injection"]["chars"] > 0
    assert payload["injection"]["char_budget"] == 700
    assert payload["embedding"]["tokens"] == 42
    assert payload["latency_ms"] == 12.5
    assert payload["usage"]["status"] == "pending"
    assert payload["counts"] == {
        "candidates": 3,
        "deduped": 1,
        "injected": 2,
        "used": 0,
        "lexical_used": 0,
        "semantic_used": 0,
    }
    assert payload["query_hash"] == rag_log_domain.sha256_text(
        payload["query_normalized"]
    )


def test_dedupe_records_removed_event_reason_and_stays_replayable() -> None:
    retrieval = _fake_retrieval()
    retrieval.pop("deduped", None)
    retrieval["items"] = [
        {
            "seq": 3,
            "event_id": 30,
            "type": "narrative.completed",
            "text": "走廊尽头有一扇铁门，门后有抓挠声。",
            "text_hash": "hash-3",
            "source": "keyword",
            "score": 5.0,
        },
        {
            "seq": 4,
            "event_id": 40,
            "type": "narrative.completed",
            "text": "另一段不会重复的叙事。",
            "text_hash": "hash-4",
            "source": "keyword",
            "score": 4.0,
        },
    ]
    retrieval["candidates"] = [
        {
            "event_id": 30,
            "seq": 3,
            "type": "narrative.completed",
            "category": "narrative",
            "score": 5.0,
            "source": "keyword",
            "text_hash": "hash-3",
        },
        {
            "event_id": 40,
            "seq": 4,
            "type": "narrative.completed",
            "category": "narrative",
            "score": 4.0,
            "source": "keyword",
            "text_hash": "hash-4",
        },
    ]
    recent = [SimpleNamespace(text="走廊尽头有一扇铁门，门后有抓挠声。")]
    deduped_retrieval = ContextService._dedupe_retrieval(retrieval, recent)
    assert deduped_retrieval["deduped"] == 1
    assert deduped_retrieval["removed_items"][0]["seq"] == 3
    assert deduped_retrieval["removed_items"][0]["reason"] == "recent_message"
    assert [item["seq"] for item in deduped_retrieval["items"]] == [4]
    payload = build_log_payload(
        room_id=1,
        query="铁门",
        retrieval=deduped_retrieval,
    )
    assert payload["dedupe"]["removed"][0]["seq"] == 3
    assert payload["injection"]["seqs"] == [4]
    replay = replay_log_payload(payload)
    assert replay["consistent"] is True
    assert replay["stages"]["hit"]["count"] == 2
    assert replay["stages"]["dedupe"]["removed_seqs"] == [3]
    assert replay["stages"]["injected"]["seqs"] == [4]


def test_replay_is_idempotent_and_computes_retrieval_metrics() -> None:
    retrieval = _fake_retrieval()
    retrieval["items"] = [
        {
            "seq": 5,
            "event_id": 101,
            "type": "narrative.completed",
            "text": "门后传来抓挠声",
            "text_hash": "hash-5",
            "source": "keyword",
            "score": 8.5,
        },
        {
            "seq": 3,
            "event_id": 103,
            "type": "narrative.completed",
            "text": "墙上刻着符号",
            "text_hash": "hash-3",
            "source": "keyword",
            "score": 7.0,
        },
    ]
    retrieval["candidates"] = [
        {
            "event_id": 101,
            "seq": 5,
            "type": "narrative.completed",
            "category": "narrative",
            "score": 8.5,
            "source": "keyword",
            "text_hash": "hash-5",
        },
        {
            "event_id": 103,
            "seq": 3,
            "type": "narrative.completed",
            "category": "narrative",
            "score": 7.0,
            "source": "keyword",
            "text_hash": "hash-3",
        },
        {
            "event_id": 109,
            "seq": 9,
            "type": "narrative.completed",
            "category": "narrative",
            "score": 2.0,
            "source": "keyword",
            "text_hash": "hash-9",
        },
    ]
    retrieval["deduped"] = 0
    retrieval["removed_items"] = []
    retrieval["usage"] = {
        "match_types": [
            {"seq": 3, "match_type": "lexical", "score": None},
            {"seq": 5, "match_type": "semantic", "score": 0.7},
        ],
        "lexical_count": 1,
        "semantic_count": 1,
        "semantic_status": "ok",
        "semantic_threshold": 0.6,
        "semantic_pending": False,
        "semantic_pending_count": 0,
        "semantic_error": "",
    }
    payload = build_log_payload(room_id=1, query="刚才", retrieval=retrieval, turn_id="t1")
    first = replay_log_payload(payload, expected_seqs=[3, 9], top_k=2)
    second = replay_log_payload(payload, expected_seqs=[3, 9], top_k=2)
    assert first == second
    assert first["consistent"] is True
    assert first["stages"]["hit"]["count"] == 3
    assert first["stages"]["injected"]["count"] == 2
    assert first["stages"]["used"]["count"] == 2
    assert first["metrics"]["k"] == 2
    # top_k=2 的候选是 [5,3]，expected=[3,9] 命中 1 个；首个命中排第 2。
    assert first["metrics"]["hits"] == 1
    assert first["metrics"]["recall_at_k"] == 0.5
    assert first["metrics"]["precision_at_k"] == 0.5
    assert first["metrics"]["mrr"] == 0.5
    assert first["metrics"]["injected_recall"] == 0.5
    assert first["metrics"]["used_recall"] == 0.5

    broken = copy.deepcopy(payload)
    broken["injection"]["seqs"] = [999]
    assert replay_log_payload(broken)["consistent"] is False


def test_context_build_records_logs_and_snapshot_backfills_usage() -> None:
    service = GameService()
    created = service.create_session()
    service.start(created.session_id)
    service.act(created.session_id, "我撬开地下室铁门")
    logs = rag_log_service.list_logs(room_id=created.session_id, limit=50)
    phases = {item["phase"] for item in logs}
    assert {"start", "plan", "narrate"} <= phases
    assert all(item["room_id"] == created.session_id for item in logs)
    assert all(item["trace_id"] for item in logs)

    with db_session() as session:
        snaps = list(
            session.scalars(
                select(TurnSnapshot)
                .where(TurnSnapshot.room_id == created.session_id)
                .order_by(TurnSnapshot.id.desc())
            ).all()
        )
    snapshot = next(
        (row for row in snaps if (row.payload_json or {}).get("rag_log_id")),
        None,
    )
    assert snapshot is not None
    log_id = int((snapshot.payload_json or {})["rag_log_id"])
    log = rag_log_service.get_log(log_id)
    assert log is not None
    payload = log["payload"]
    assert payload["schema_version"] == SCHEMA_VERSION
    assert payload["filters"]["event_types"]
    assert payload["injection"]["prompt_section"] == "retrieval"
    assert payload["usage"]["status"] in {"used", "unused"}
    assert "semantic_status" in payload["usage"]
    assert log["used_count"] == int(payload["usage"]["used_count"] or 0)
    replay = rag_log_service.replay_log(log_id)
    assert replay["consistent"] is True
    assert replay["stages"]["injected"]["count"] == log["injected_count"]

    # 回放与查询 API 可定位同一条日志。
    detail = rag_log_service.get_log(log_id)
    assert detail["id"] == log_id
    assert rag_log_service.replay_log(log_id) == replay


def test_context_log_redacts_secret_in_query_and_retrieval() -> None:
    service = GameService()
    created = service.create_session()
    service.start(created.session_id)
    secret = "绝密暗线甲不会进入公开日志"
    with db_session() as session:
        room = service.repo.get_room(session, created.session_id)
        assert room is not None
        character = session.scalar(
            select(RoomCharacter).where(RoomCharacter.room_id == room.id)
        )
        assert character is not None
        sheet = dict(character.state_json or {})
        sheet["secret_line"] = secret
        character.state_json = sheet
        service.repo.append_event(
            session,
            room,
            "narrative.completed",
            "table",
            "table",
            "ai",
            None,
            {"text": f"门后传来关于{secret}的低语。"},
        )
    service.recall(created.session_id, f"你刚才说{secret}吗")
    service.act(created.session_id, f"我检查{secret}相关痕迹")
    logs = rag_log_service.list_logs(
        room_id=created.session_id, limit=100, include_payload=True
    )
    assert logs
    for item in logs:
        dumped = json.dumps(item, ensure_ascii=False)
        assert secret not in dumped
    recall_logs = [item for item in logs if item["phase"] == "recall"]
    assert recall_logs
    assert recall_logs[0]["scope"] == "player"
    assert "……" in recall_logs[0]["query"]
    assert recall_logs[0]["redacted_count"] >= 1
    assert recall_logs[0]["payload"]["injection"]["prompt_section"] == "player_recall"


def test_rag_log_stats_filters_prune_and_api(client) -> None:
    service = GameService()
    created = service.create_session()
    service.start(created.session_id)
    service.act(created.session_id, "我调查地下室铁门")
    room_id = created.session_id

    listed = rag_log_service.list_logs(
        room_id=room_id, phase="plan", scope="gm", limit=20
    )
    assert listed
    assert all(item["phase"] == "plan" and item["scope"] == "gm" for item in listed)
    summary = rag_log_service.summary(window_days=30, room_id=room_id)
    assert summary["schema_version"] == SCHEMA_VERSION
    assert summary["total"] >= len(listed)
    assert summary["hit_logs"] + summary["hit_zero_count"] == summary["total"]
    assert summary["injected_logs"] + summary["injected_zero_count"] == summary["total"]
    assert summary["used_logs"] + summary["used_zero_count"] == summary["total"]
    assert summary["by_phase"]["plan"]["total"] >= 1
    assert summary["by_day"]
    assert summary["retention_days"] >= 1

    # 过旧日志覆盖文件保留字段一致性检查。
    with db_session() as session:
        old = RagRetrievalLog(
            room_id=room_id,
            phase="plan",
            scope="gm",
            query="旧日志",
            query_normalized="旧日志",
            query_hash=rag_log_domain.sha256_text("旧日志"),
            payload_json={"schema_version": SCHEMA_VERSION},
            created_at=datetime.now(timezone.utc) - timedelta(days=60),
        )
        session.add(old)
        session.flush()
    deleted = rag_log_service.prune(older_than_days=30)
    assert deleted >= 1
    assert all(
        item["query"] != "旧日志"
        for item in rag_log_service.list_logs(room_id=room_id, limit=200)
    )

    response = client.get(
        "/api/v1/quality-platform/rag-logs",
        params={"room_id": room_id, "window_days": 30, "limit": 20},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["schema_version"] == SCHEMA_VERSION
    assert body["summary"]["total"] >= 1
    assert body["items"]
    log_id = body["items"][0]["id"]
    detail = client.get(f"/api/v1/quality-platform/rag-logs/{log_id}")
    assert detail.status_code == 200
    assert detail.json()["log"]["id"] == log_id
    replay = client.post(
        f"/api/v1/quality-platform/rag-logs/{log_id}/replay", json={}
    )
    assert replay.status_code == 200
    replay_body = replay.json()
    assert replay_body["log_id"] == log_id
    assert "stages" in replay_body and "replay_signature" in replay_body
    assert replay_body == client.post(
        f"/api/v1/quality-platform/rag-logs/{log_id}/replay", json={}
    ).json()
    quality = client.get("/api/v1/quality-platform/summary")
    assert quality.status_code == 200
    assert "rag_logs" in quality.json()


def test_retrieval_log_retains_candidates_filters_and_vector_error(monkeypatch) -> None:
    class _BrokenVector:
        def __init__(self) -> None:
            self.last_error = "vector upstream 503"
            self.last_usage_tokens = 0
            self.last_fallback = False

        def search(self, session, room, query, scope, top_k):
            raise RuntimeError("vector upstream 503")

    from app.config import settings

    service = GameService()
    created = service.create_session()
    service.start(created.session_id)
    service.act(created.session_id, "我检查门后")
    repo = GameRepository()
    monkeypatch.setattr(settings, "retrieval_vector_enabled", True)
    monkeypatch.setattr(settings, "rag_usage_semantic_enabled", False)
    retriever = RetrievalService(repo, vector_retriever=_BrokenVector())
    with db_session() as session:
        room = repo.get_room(session, created.session_id)
        assert room is not None
        result = retriever.retrieve(
            session,
            room,
            "你刚才说门后有什么",
            scope="gm",
            exclude_seq=room.last_event_seq,
        )
    assert result["filter_meta"]["event_types"]
    assert result["filter_meta"]["visibility"] == "gm_all"
    assert result["reference_phrases"]
    assert "error" in result["embedding"]
    assert result["embedding"]["error"]
    assert result["latency_ms"] >= 0
    assert result["candidates"]
    assert all("text" not in item for item in result["candidates"])
    with db_session() as session:
        log_id = rag_log_service.record_rag_log(
            session,
            room=SimpleNamespace(
                id=created.session_id,
                state_json={"current_node_id": "kn_01"},
            ),
            phase="plan",
            scope="gm",
            query="你刚才说门后有什么",
            retrieval=result,
            turn_id="t-vector",
        )
    assert log_id is not None
    log = rag_log_service.get_log(log_id)
    assert log is not None
    assert log["candidate_count"] == len(result["candidates"])
    assert log["is_reference"] is True
    assert log["payload"]["embedding"]["enabled"] is True


def test_eval_set_skeleton_and_evaluation_metrics(tmp_path) -> None:
    eval_set_path = Path("data/golden/rag_eval/retrieval_eval_set.json")
    assert eval_set_path.exists()
    eval_set = json.loads(eval_set_path.read_text(encoding="utf-8"))
    assert eval_set["schema_version"] == rag_log_domain.EVAL_SET_SCHEMA_VERSION
    assert len(eval_set["cases"]) >= 5
    assert all(
        {"id", "query", "scope", "expected_seqs"} <= set(case)
        for case in eval_set["cases"]
    )
    payload = build_log_payload(
        room_id=7,
        query="你刚才说门后有什么",
        retrieval={
            **_fake_retrieval(),
            "usage": {
                "match_types": [{"seq": 5, "match_type": "lexical"}],
                "lexical_count": 1,
                "semantic_count": 0,
                "semantic_status": "disabled",
            },
        },
    )
    logs = [{"id": 1, "payload": payload}]
    synthetic = {
        "schema_version": rag_log_domain.EVAL_SET_SCHEMA_VERSION,
        "cases": [
            {
                "id": "labeled",
                "log_id": 1,
                "query": payload["query_normalized"],
                "scope": "gm",
                "expected_seqs": [7, 99],
            },
            {
                "id": "unlabeled",
                "query": "无标注",
                "scope": "gm",
                "expected_seqs": [],
            },
        ],
    }
    result = evaluate_eval_set(synthetic, logs)
    assert result["cases_total"] == 2
    assert result["labeled"] == 1
    assert result["unlabeled"] == 1
    assert result["matched_logs"] == 1
    assert result["metrics"]["recall_at_k"] == 0.5
    assert result["metrics"]["precision_at_k"] == 0.333
    assert result["metrics"]["mrr"] == 0.5
    assert result["results"][0]["status"] == "matched"
    assert result["results"][0]["replays"][0]["consistent"] is True

    service_result = rag_log_service.evaluate_eval_set(
        synthetic,
        logs=logs,
    )
    assert service_result["metrics"]["recall_at_k"] == 0.5
