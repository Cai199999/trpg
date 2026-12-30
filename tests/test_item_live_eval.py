"""道具 Agent 在线质量评测：a2a 事件 + 道具实例硬门槛，不依赖离线产物。"""

from __future__ import annotations

import json
from pathlib import Path

from app.application.game_service import GameService
from app.application.other_eval_platform import OtherEvaluationPlatform
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.domain.feedback_experience import PLAYER_FEEDBACK_EXPERIENCE_RULES
from app.infrastructure.db.models import Event, ItemInstance, Room
from app.infrastructure.db.session import db_session


def _room() -> int:
    profile = next(
        item
        for item in ProfileService().ensure_profiles()
        if item["slot"] == "custom"
    )
    return RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            module_id="lighthouse_30",
            character={"source": "pregen", "id": "reporter"},
        )
    )


def _append_item_event(
    room_id: int,
    *,
    status: str = "ok",
    used_fallback: bool = False,
    validator_ok: bool = True,
    latency_ms: float = 120,
) -> None:
    service = GameService()
    with db_session() as session:
        room = session.get(Room, room_id)
        assert room is not None
        service.repo.append_event(
            session,
            room,
            "a2a.responded",
            "system",
            "dm",
            "system",
            None,
            {
                "request_id": "item:req",
                "from_agent": "story",
                "to_agent": "item",
                "task": "story.item.create",
                "status": status,
                "used_fallback": used_fallback,
                "validator": {"ok": validator_ok, "issues": []},
                "latency_ms": latency_ms,
                "usage": {"total_tokens": 10},
            },
        )


def _add_item(
    session,
    room_id: int,
    *,
    item_type: str = "session_item",
    name: str = "镇静剂",
    description: str = "一支过期镇静剂。",
    uses_remaining: int | None = 1,
    effects: list | None = None,
    visibility: str = "personal",
    node_id: str | None = None,
    clue_id: str | None = None,
) -> None:
    session.add(
        ItemInstance(
            room_id=room_id,
            container="public" if item_type == "key_item" else "personal",
            item_type=item_type,
            name=name,
            description=description,
            uses_remaining=uses_remaining,
            effects_json=list(effects or []),
            visibility=visibility,
            node_id=node_id,
            clue_id=clue_id,
            source_type="story_event",
            source_id="test",
        )
    )


def test_live_item_quality_passes_with_clean_events_and_items(tmp_path: Path) -> None:
    room_id = _room()
    _append_item_event(room_id, status="ok", used_fallback=False, latency_ms=80)
    with db_session() as session:
        _add_item(session, room_id, item_type="session_item")
        _add_item(
            session,
            room_id,
            item_type="key_item",
            name="黄铜钥匙",
            description="刻着灯塔编号的黄铜钥匙。",
            uses_remaining=None,
            visibility="public",
            node_id="kn_01",
        )
    payload = OtherEvaluationPlatform(eval_dir=tmp_path).summary()
    item = next(item for item in payload["items"] if item["id"] == "item_agent")
    assert item["status"] == "pass"
    assert item["source"] == "live:events[story.item.create]+item_instance"
    metrics = item["metrics"]
    assert metrics["calls"] == 1
    assert metrics["success_rate"] == 1.0
    assert metrics["fallback_rate"] == 0.0
    assert metrics["items_total"] == 2
    assert metrics["key_items"] == 1
    assert metrics["hard_gate_failure_count"] == 0
    assert metrics["quality_status"] == "pass"


def test_live_item_quality_flags_schema_binding_fallback_and_duplicates(
    tmp_path: Path,
) -> None:
    room_id = _room()
    _append_item_event(room_id, status="ok", used_fallback=True)
    _append_item_event(room_id, status="rejected", validator_ok=False)
    with db_session() as session:
        _add_item(
            session,
            room_id,
            item_type="key_item",
            name="钥匙",
            description="",
            uses_remaining=None,
            effects=[{"path": "san", "op": "add", "value": -1}],
            visibility="personal",
            node_id=None,
            clue_id=None,
        )
        _add_item(session, room_id, item_type="session_item", name="重复道具")
        _add_item(
            session,
            room_id,
            item_type="session_item",
            name="重复道具",
            uses_remaining=0,
        )
    payload = OtherEvaluationPlatform(eval_dir=tmp_path).summary()
    item = next(item for item in payload["items"] if item["id"] == "item_agent")
    assert item["status"] == "attention"
    metrics = item["metrics"]
    assert metrics["calls"] == 2
    assert metrics["ok"] == 1
    assert metrics["rejected"] == 1
    assert metrics["fallback_calls"] == 1
    assert metrics["fallback_rate"] == 1.0
    assert metrics["validator_failures"] == 1
    failures = metrics["hard_gate_failures"]
    assert failures["key_unbound"] == 1
    assert failures["key_effects"] == 1
    assert failures["key_visibility"] == 1
    assert failures["empty_text"] == 1
    assert failures["duplicate_name"] == 1
    assert failures["session_uses_invalid"] == 1

    from app.application import quality_tuning_service

    analyzed = quality_tuning_service.analyze()
    assert "item_agent" in analyzed["evidence"]["other_eval_attention"]
    assert any(
        item["id"] == "other_eval_attention:item_agent"
        for item in analyzed["proposals"]
    )


def test_golden_artifact_and_live_quality_both_reflected(tmp_path: Path) -> None:
    room_id = _room()
    _append_item_event(room_id, status="ok", used_fallback=True)
    (tmp_path / "item_agent_outputs_20261222.json").write_text(
        json.dumps(
            {
                "model": "deepseek-flash",
                "golden": {"total": 4, "passed": 4, "pass_rate": 1.0},
            }
        ),
        encoding="utf-8",
    )
    payload = OtherEvaluationPlatform(eval_dir=tmp_path).summary()
    item = next(item for item in payload["items"] if item["id"] == "item_agent")
    # 离线黄金集全过，但在线降级率超阈值 → 整体 attention。
    assert item["status"] == "attention"
    assert item["metrics"]["golden_passed"] == 4
    assert item["metrics"]["live"]["quality_status"] == "attention"
