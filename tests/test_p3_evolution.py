"""P3 工程化：CI 飞轮入口、Redis 阶段缓存、RAG 提示与数据资产导出。"""

from __future__ import annotations

import json
from pathlib import Path

from app.application.story_pipeline_service import (
    RedisStageCache,
    StageCache,
    build_stage_cache,
)


def test_ci_workflow_runs_flywheel_ci_and_schedule() -> None:
    workflow = Path(".github/workflows/ci.yml").read_text(encoding="utf-8")
    assert "scripts/flywheel_ci.py" in workflow
    assert "schedule:" in workflow
    assert "cron:" in workflow


def test_redis_stage_cache_roundtrip_prefix_ttl_and_degrade() -> None:
    class FakeRedis:
        def __init__(self) -> None:
            self.data: dict[str, str] = {}
            self.ttls: dict[str, int | None] = {}
            self.fail = False

        def get(self, key: str):
            if self.fail:
                raise RuntimeError("redis down")
            return self.data.get(key)

        def set(self, key: str, value: str, ex: int | None = None):
            if self.fail:
                raise RuntimeError("redis down")
            self.data[key] = value
            self.ttls[key] = ex
            return True

        def delete(self, key: str):
            if self.fail:
                raise RuntimeError("redis down")
            self.data.pop(key, None)

    client = FakeRedis()
    cache = RedisStageCache(
        "redis://unused",
        prefix="trpg-agent:test:",
        ttl_seconds=120,
        client=client,
    )
    payload = {"title": "缓存阶段", "items": [1, 2]}
    cache.put("k1", payload)
    assert "trpg-agent:test:k1" in client.data
    assert client.ttls["trpg-agent:test:k1"] == 120
    got = cache.get("k1")
    assert got == payload
    got["title"] = "changed"
    assert cache.get("k1")["title"] == "缓存阶段"

    client.data["trpg-agent:test:bad"] = "not-json"
    assert cache.get("bad") is None
    cache.delete("k1")
    assert cache.get("k1") is None

    client.fail = True
    assert cache.get("k1") is None
    cache.put("k2", {"a": 1})  # 不抛错
    assert cache.last_error
    client.fail = False
    assert cache.get("k2") is None

    assert isinstance(
        build_stage_cache(backend="redis", redis_client=client),
        RedisStageCache,
    )
    assert isinstance(build_stage_cache(backend="memory"), StageCache)
    assert isinstance(build_stage_cache(backend="file", path=""), StageCache)
    assert isinstance(
        build_stage_cache(backend="unknown", path=""), StageCache
    )


def test_retrieval_prompt_section_and_user_context_dedup() -> None:
    from app.infrastructure.llm.openai_compat import (
        _render_retrieval_evidence,
        _user_context,
        build_system_prompt,
    )

    context = {
        "phase": "narrate",
        "retrieval": {
            "items": [
                {
                    "seq": 3,
                    "text": "守塔人的笔记本缺角与旧灯塔地下室铁门对应。",
                    "source": "keyword",
                },
                {"seq": 4, "text": "阿澜曾在退潮时看见货船进入礁道。", "source": "keyword"},
            ]
        },
    }
    section = _render_retrieval_evidence(context)
    assert "过去事件证据检索" in section
    assert "守塔人的笔记本缺角" in section
    assert "阿澜曾在退潮时" in section
    prompt = build_system_prompt(context)
    assert "过去事件证据检索" in prompt
    user_context = _user_context(context)
    assert "retrieval" not in user_context
    assert _render_retrieval_evidence({"retrieval": {"items": []}}) == ""
    assert _render_retrieval_evidence({}) == ""


def test_dataset_export_is_read_only_and_contains_reason_tags() -> None:
    from app.application.dataset_export_service import DatasetExportService
    from app.application.game_service import GameService
    from app.application.profile_service import ProfileService
    from app.application.room_service import RoomCreateSpec, RoomService
    from app.infrastructure.db.models import Feedback, Room
    from app.infrastructure.db.session import db_session
    from sqlalchemy import select

    profile = next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "custom"
    )
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            module_id="lighthouse_30",
            character={"source": "pregen", "id": "reporter"},
        )
    )
    service = GameService()
    service.submit_agent_message_feedback(
        profile_id=profile["id"],
        room_id=room_id,
        agent_type="kp_agent",
        message_id="dataset-msg",
        rating="down",
        comment="时间线冲突",
        reason_tags=["factual_error", "npc_inconsistent"],
    )
    with db_session() as session:
        room_before = session.get(Room, room_id)
        state_before = json.dumps(room_before.state_json or {}, ensure_ascii=False, sort_keys=True)
        feedback_before = len(
            session.scalars(select(Feedback).where(Feedback.room_id == room_id)).all()
        )
    out_dir = Path("data/test_dataset_export_p3")
    for path in out_dir.glob("*"):
        path.unlink()
    with db_session() as session:
        summary = DatasetExportService().export(
            session, out_dir=out_dir, room_id=room_id
        )
    assert summary["read_only"] is True
    assert summary["feedback_count"] >= 1
    feedback_lines = [
        json.loads(line)
        for line in (out_dir / "feedback.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    record = next(
        item for item in feedback_lines if item["target_id"].endswith("dataset-msg")
    )
    assert record["agent_type"] == "host_agent"
    assert record["source_agent_type"] == "host_agent"
    assert record["rating"] == "down"
    assert record["reason_tags"] == ["factual_error", "npc_inconsistent"]
    assert record["note"] == "时间线冲突"
    room_lines = [
        json.loads(line)
        for line in (out_dir / "rooms.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    room_record = next(item for item in room_lines if item["room_id"] == room_id)
    assert "event_counts" in room_record
    assert room_record["event_counts"].get("room.created", 0) >= 1
    assert "collaboration" in room_record
    assert "turn_taking" in room_record["collaboration"]
    assert any(item["room_id"] == room_id for item in room_lines)
    with db_session() as session:
        room_after = session.get(Room, room_id)
        state_after = json.dumps(room_after.state_json or {}, ensure_ascii=False, sort_keys=True)
        feedback_after = len(
            session.scalars(select(Feedback).where(Feedback.room_id == room_id)).all()
        )
    assert state_after == state_before
    assert feedback_after == feedback_before
    for path in out_dir.glob("*"):
        path.unlink()
    out_dir.rmdir()


def test_gm_retrieval_skips_repeated_player_action_events() -> None:
    from app.application.retrieval_service import RetrievalService
    from app.application.room_service import RoomCreateSpec, RoomService
    from app.application.profile_service import ProfileService
    from app.infrastructure.db.repository import GameRepository
    from app.infrastructure.db.session import db_session

    profile = next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "custom"
    )
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            module_id="lighthouse_30",
            character={"source": "pregen", "id": "reporter"},
        )
    )
    repo = GameRepository()
    with db_session() as session:
        room = repo.get_room(session, room_id)
        repo.append_event(
            session,
            room,
            "action.declared",
            "table",
            "table",
            "player",
            None,
            {"text": "我检查灯塔的灯室和石门"},
        )
        repo.append_event(
            session,
            room,
            "narrative.completed",
            "table",
            "table",
            "ai",
            None,
            {"text": "灯塔灯室的石门后面藏着旧钥匙。"},
        )
        service = RetrievalService(repo)
        gm = service.retrieve(session, room, "我检查灯塔的灯室", scope="gm")
        reference = service.retrieve(
            session, room, "我刚才检查灯塔的灯室", scope="gm"
        )
    assert gm["items"]
    assert all(item.get("type") != "action.declared" for item in gm["items"])
    assert any("旧钥匙" in str(item.get("text")) for item in gm["items"])
    assert reference["is_reference"] is True


def test_rag_usage_hybrid_lexical_and_semantic_with_embedder() -> None:
    from app.application.rag_usage_service import evaluate_rag_usage

    def fake_embedder(texts: list[str]) -> list[list[float]]:
        vectors = []
        for text in texts:
            if "暗门" in text or "缺角" in text:
                vectors.append([1.0, 0.0])
            elif "钟楼" in text or "抓痕" in text:
                vectors.append([0.0, 1.0])
            else:
                vectors.append([0.0, 1.0])
        return vectors

    items = [
        {"seq": 1, "text": "钟楼门上有抓痕", "source": "keyword"},
        {"seq": 2, "text": "旧灯塔地下室暗门的缺角与笔记对应", "source": "keyword"},
        {"seq": 3, "text": "外面下起大雨", "source": "keyword"},
    ]
    narrative = "你注意到钟楼门上有抓痕。随后翻看采访本，发现缺角正好对上那扇暗门。"
    result = evaluate_rag_usage(
        items, narrative, "我查看钟楼", embedder=fake_embedder, threshold=0.6
    )
    assert [item["seq"] for item in result["used"]] == [1, 2]
    assert result["lexical_count"] == 1
    assert result["semantic_count"] == 1
    types = {entry["seq"]: entry["match_type"] for entry in result["match_types"]}
    assert types == {1: "lexical", 2: "semantic"}
    assert result["semantic_status"] == "ok"

    # 语义服务失败时保留词面命中，不抛错。
    def broken_embedder(texts: list[str]) -> list[list[float]]:
        raise RuntimeError("embedding unavailable")

    failed = evaluate_rag_usage(
        items, "你注意到钟楼门上有抓痕。", "我看看", embedder=broken_embedder
    )
    assert [item["seq"] for item in failed["used"]] == [1]
    assert failed["semantic_status"] == "failed"
    assert "embedding unavailable" in failed["semantic_error"]


def test_rag_usage_semantic_disabled_and_mock_provider(monkeypatch) -> None:
    from app.application.rag_usage_service import evaluate_rag_usage
    from app.config import settings

    items = [
        {"seq": 1, "text": "灯塔暗门与旧钥匙对应", "source": "keyword"},
        {"seq": 2, "text": "钟楼门上有抓痕", "source": "keyword"},
    ]
    monkeypatch.setattr(settings, "llm_provider", "mock")
    skipped = evaluate_rag_usage(items, "钟楼门上的抓痕清晰可见", "我看看")
    assert skipped["semantic_status"] == "skipped_mock"
    assert skipped["lexical_count"] == 1
    assert skipped["semantic_count"] == 0

    monkeypatch.setattr(settings, "rag_usage_semantic_enabled", False)
    monkeypatch.setattr(settings, "llm_provider", "openai_compatible")
    disabled = evaluate_rag_usage(items, "钟楼门上的抓痕清晰可见", "我看看")
    assert disabled["semantic_status"] == "disabled"
    assert disabled["lexical_count"] == 1


def test_deferred_semantic_rag_usage_does_not_block_record_and_backfills(
    monkeypatch,
) -> None:
    from sqlalchemy import select

    import app.application.rag_usage_service as rag_usage_module
    from app.application.debug_snapshot import (
        DebugSnapshotService,
        backfill_pending_rag_semantics,
    )
    from app.application.profile_service import ProfileService
    from app.application.room_service import RoomCreateSpec, RoomService
    from app.config import settings
    from app.infrastructure.db.models import Room, TurnSnapshot
    from app.infrastructure.db.session import db_session

    monkeypatch.setattr(settings, "llm_provider", "openai_compatible")
    monkeypatch.setattr(settings, "rag_usage_semantic_enabled", True)
    monkeypatch.setattr(settings, "rag_usage_semantic_deferred", True)
    monkeypatch.setattr(settings, "rag_usage_semantic_threshold", 0.6)
    monkeypatch.setattr(settings, "embedding_api_url", "http://unused")
    monkeypatch.setattr(settings, "embedding_model", "fake-embed")
    calls: list[list[str]] = []

    def fake_embedder(texts: list[str]) -> list[list[float]]:
        calls.append(list(texts))
        return [
            [1.0, 0.0] if ("暗门" in text or "缺角" in text) else [0.0, 1.0]
            for text in texts
        ]

    monkeypatch.setattr(rag_usage_module, "default_embedder", fake_embedder)
    profile = next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "custom"
    )
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            module_id="lighthouse_30",
            character={"source": "pregen", "id": "reporter"},
        )
    )
    with db_session() as session:
        room = session.get(Room, room_id)
        row = DebugSnapshotService().record(
            session,
            room,
            turn_id="deferred-turn",
            player_input="我查看灯塔",
            entry_kind="action",
            rag_retrieval={
                "items": [
                    {
                        "seq": 1,
                        "type": "narrative.completed",
                        "role": "GM",
                        "source": "keyword",
                        "text": "旧灯塔地下暗门的缺角与笔记对应",
                    }
                ]
            },
            final_narrative="记者翻看采访本，发现缺角正对那扇暗门。",
        )
        payload = dict(row.payload_json or {})
    # 记录当轮不调用 embedding，只标记 pending。
    assert calls == []
    assert payload["rag_semantic_status"] == "pending"
    assert payload["rag_semantic_pending"] is True
    assert payload["rag_used_count"] == 0

    with db_session() as session:
        result = backfill_pending_rag_semantics(session, room_id)
    assert result["updated"] == 1
    assert result["failed"] == 0
    assert len(calls) == 1
    with db_session() as session:
        saved = session.scalar(
            select(TurnSnapshot).where(
                TurnSnapshot.room_id == room_id,
                TurnSnapshot.turn_id == "deferred-turn",
            )
        )
        filled = dict(saved.payload_json or {})
    assert filled["rag_semantic_status"] == "ok"
    assert filled["rag_semantic_pending"] is False
    assert filled["rag_semantic_used_count"] == 1
    assert filled["rag_used_count"] == 1
    assert filled["rag_used_match_types"][0]["match_type"] == "semantic"

    # 幂等：第二次不再重复扫描/调用。
    with db_session() as session:
        again = backfill_pending_rag_semantics(session, room_id)
    assert again["pending_scanned"] == 0
    assert len(calls) == 1
