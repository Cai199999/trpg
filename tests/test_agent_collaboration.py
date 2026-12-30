"""P2-1 多 Agent 协作运行时：A2A 契约/角色边界/投影/循环与并发保护。"""

from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import select

from app.application.agent_collaboration_service import (
    A2ACollaborationError,
    AgentCollaborationService,
    new_a2a_message,
)
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.domain.agent_collaboration import (
    A2A_MESSAGE_SCHEMA_VERSION,
    COLLABORATION_PROTOCOL_VERSION,
    AgentMessage,
    A2ALoopGuard,
    agent_task_priority,
    collaboration_policy_payload,
    new_message,
    project_context_for_agent,
    role_policy,
)
from app.infrastructure.db.models import Event
from app.infrastructure.db.session import db_session


def _room_id() -> int:
    profile = next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "custom"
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


def test_a2a_message_schema_v2_contract_validation_and_roundtrip() -> None:
    message = new_message(
        from_agent="host_agent",
        to_agent="kp_assist",
        task="kp.assist",
        payload={"room_id": 1, "question": "下一步？"},
        trace_id="trace-contract",
        request_id="req-contract",
        visibility="gm",
    )
    assert message.schema_version == A2A_MESSAGE_SCHEMA_VERSION
    assert message.priority == agent_task_priority("kp_assist", "kp.assist")
    assert message.read_only is True
    raw = message.to_dict()
    restored = AgentMessage.from_dict(raw)
    assert restored.to_dict() == raw
    assert restored.payload == message.payload

    # 缺少必填字段/非法可见性/schema 不支持/跳数越界必须拒绝。
    for broken, code in (
        ({**raw, "request_id": ""}, "A2A_MESSAGE_INVALID"),
        ({**raw, "visibility": "everything"}, "A2A_VISIBILITY_INVALID"),
        ({**raw, "schema_version": "a2a.message.v1"}, "A2A_SCHEMA_UNSUPPORTED"),
        ({**raw, "hop_count": 9, "max_hops": 6}, "A2A_LOOP_DETECTED"),
    ):
        with pytest.raises(A2ACollaborationError) as exc:
            AgentMessage.from_dict(broken)
        assert exc.value.code == code


def test_role_policies_single_writer_and_task_priorities() -> None:
    host = role_policy("host_agent")
    assert host.state_writer is True
    assert host.read_only is False
    assert host.can_call_tools is True
    for agent_id in ("ai_player_agent", "kp_assist", "character_agent", "item_agent"):
        policy = role_policy(agent_id)
        assert policy.state_writer is False
        assert policy.read_only is True
        assert policy.can_call_tools is False
    assert role_policy("ai_player").agent_id == "ai_player_agent"
    assert role_policy("gm.coc").agent_id == "host_agent"
    assert agent_task_priority("host_agent", "host.turn") < agent_task_priority(
        "kp_assist", "kp.assist"
    ) < agent_task_priority("ai_player_agent", "ai.player.action")
    assert agent_task_priority("unknown", "unknown.task") == 100
    payload = collaboration_policy_payload()
    assert payload["message_schema_version"] == A2A_MESSAGE_SCHEMA_VERSION
    assert payload["protocol_version"] == COLLABORATION_PROTOCOL_VERSION
    assert payload["single_writer_roles"] == ["host_agent"]
    assert payload["task_priorities"]["host.turn"] == 10


def test_context_projection_visibility_isolation_and_role_allowlists() -> None:
    context = {
        "title": "灯塔",
        "gm_truth": "真正幕后黑手是守塔人",
        "secret": "暗线秘密原文",
        "story_bible": {"premise": "失踪案", "gm_truth": "隐藏真相"},
        "character": {
            "name": "林默",
            "occupation": "调查员",
            "background": "秘密背景",
            "secret_line": "秘密暗线",
        },
        "party": [
            {"name": "林默", "secret_line": "秘密暗线", "occupation": "调查员"}
        ],
        "world": {"title": "灯塔", "hook_events": [{"value": "秘密钩子"}]},
        "state": {"clues": ["clue_01"], "hook_meta": {"x": "secret"}},
        "messages": [{"role": "assistant", "text": "雨夜。"}],
        "story_brief": {"synopsis": "公开梗概"},
        "character_form": {"fields": ["name"]},
        "draft": {"name": "林默"},
    }
    host = project_context_for_agent(
        "host_agent", context, visibility="gm", hidden_terms=["秘密背景"]
    )
    assert host["story_bible"]["gm_truth"] == "隐藏真相"
    assert host["character"]["secret_line"] == "秘密暗线"
    # 宿主可读 GM 视图但 hidden_terms 仍被清理。
    assert "秘密背景" not in json.dumps(host, ensure_ascii=False)

    kp = project_context_for_agent("kp_assist", context, visibility="gm")
    assert kp["story_bible"]["gm_truth"] == "隐藏真相"
    kp_table = project_context_for_agent("kp_assist", context, visibility="table")
    assert kp_table["title"] == "灯塔"
    # kp 只允许 gm/table；character/private 越权拒绝。
    with pytest.raises(A2ACollaborationError) as denied_vis:
        project_context_for_agent("kp_assist", context, visibility="private")
    assert denied_vis.value.code == "A2A_VISIBILITY_DENIED"

    ai = project_context_for_agent(
        "ai_player_agent", context, visibility="table"
    )
    serialized = json.dumps(ai, ensure_ascii=False)
    assert "真正幕后黑手" not in serialized
    assert "暗线秘密" not in serialized
    assert "秘密钩子" not in serialized
    assert "secret_line" not in serialized and "background" not in serialized
    assert ai["character"]["name"] == "林默"
    assert "故事" not in serialized or "gm_truth" not in serialized
    with pytest.raises(A2ACollaborationError) as denied_ai:
        project_context_for_agent(
            "ai_player_agent", context, visibility="gm"
        )
    assert denied_ai.value.code == "A2A_VISIBILITY_DENIED"

    char = project_context_for_agent(
        "character_agent", context, visibility="character"
    )
    assert "character" in char and "draft" in char
    assert "gm_truth" not in char
    assert "party" not in char
    assert "story_bible" not in char


def test_loop_guard_detects_cycle_hop_deadlock_timeout_and_allows_concurrency() -> None:
    guard = A2ALoopGuard(max_hops=3, max_depth=3, default_timeout_seconds=0.5)
    outer = new_message(
        from_agent="host_agent",
        to_agent="kp_assist",
        task="kp.assist",
        trace_id="trace-loop",
        request_id="req-outer",
    )
    call = guard.enter(outer)
    cycle = new_message(
        from_agent="kp_assist",
        to_agent="host_agent",
        task="kp.assist",
        trace_id="trace-loop",
        request_id="req-cycle",
        hop_count=1,
    )
    with pytest.raises(A2ACollaborationError) as exc:
        guard.enter(cycle)
    assert exc.value.code == "A2A_LOOP_DETECTED"

    # 同一 request_id 重入 = 死锁。
    duplicate = new_message(
        from_agent="host_agent",
        to_agent="item_agent",
        task="item.create",
        trace_id="trace-loop",
        request_id="req-outer",
        hop_count=1,
    )
    with pytest.raises(A2ACollaborationError) as dead:
        guard.enter(duplicate)
    assert dead.value.code == "A2A_DEADLOCK_DETECTED"
    guard.exit(call)

    # 跳数上限。
    too_deep = new_message(
        from_agent="host_agent",
        to_agent="item_agent",
        task="item.create",
        trace_id="trace-hop",
        request_id="req-hop",
        hop_count=3,
        max_hops=6,
    )
    with pytest.raises(A2ACollaborationError) as hop:
        guard.enter(too_deep)
    assert hop.value.code == "A2A_LOOP_DETECTED"

    # deadline 超时。
    slow = new_message(
        from_agent="host_agent",
        to_agent="item_agent",
        task="item.create",
        trace_id="trace-timeout",
        request_id="req-slow",
        deadline_ms=1,
    )
    call_slow = guard.enter(slow)
    time.sleep(0.02)
    next_call = new_message(
        from_agent="item_agent",
        to_agent="action_option_agent",
        task="action.options",
        trace_id="trace-timeout",
        request_id="req-next",
        hop_count=1,
    )
    with pytest.raises(A2ACollaborationError) as timed:
        guard.enter(next_call)
    assert timed.value.code == "A2A_TIMEOUT"
    guard.exit(call_slow)

    # 不同 trace 并发不互相阻塞。
    def concurrent_call(index: int) -> bool:
        message = new_message(
            from_agent="host_agent",
            to_agent="ai_player_agent",
            task="ai.player.action",
            trace_id=f"trace-concurrent-{index}",
            request_id=f"req-concurrent-{index}",
            visibility="table",
        )
        result, depth = guard.run(message, lambda: index)
        return result == index and depth == 1

    with ThreadPoolExecutor(max_workers=4) as pool:
        assert all(pool.map(concurrent_call, range(4)))
    assert guard.active_count() == 0


def test_collaboration_service_enforces_boundaries_projection_and_audits_events() -> None:
    room_id = _room_id()
    service = AgentCollaborationService()
    seen: list[AgentMessage] = []

    def executor(message: AgentMessage) -> dict:
        seen.append(message)
        return {"status": "ok", "reply": "只读提议", "usage": {"total_tokens": 12}}

    message = new_message(
        from_agent="host_agent",
        to_agent="ai_player_agent",
        task="ai.player.action",
        visibility="table",
        trace_id="trace-collab-1",
        request_id="req-collab-1",
        payload={
            "room_id": room_id,
            "gm_truth": "不能给 AI 玩家看",
            "character": {
                "name": "林默",
                "secret_line": "隐藏暗线",
                "background": "背景",
            },
            "world": {"title": "灯塔"},
        },
    )
    result = service.execute(message, executor, room_id=room_id)
    assert result["status"] == "ok"
    assert result["to_agent"] == "ai_player_agent"
    assert result["projection"]["read_only"] is True
    assert (
        result["projection"]["protocol_version"]
        == "agent_context_projection.v1"
    )
    assert result["protocol_version"] == "agent_collaboration.v1"
    assert len(seen) == 1
    projected = seen[0]
    assert projected.read_only is True
    assert "gm_truth" not in projected.payload
    assert "secret_line" not in projected.payload["character"]
    assert projected.payload["character"]["name"] == "林默"
    with db_session() as session:
        events = list(
            session.scalars(
                select(Event)
                .where(
                    Event.room_id == room_id,
                    Event.type.in_(["a2a.requested", "a2a.responded"]),
                )
                .order_by(Event.seq)
            ).all()
        )
    assert len(events) == 2
    requested = events[0].payload_json or {}
    responded = events[1].payload_json or {}
    assert requested["schema_version"] == A2A_MESSAGE_SCHEMA_VERSION
    assert requested["protocol_version"] == COLLABORATION_PROTOCOL_VERSION
    assert requested["trace_id"] == "trace-collab-1"
    assert requested["priority"] == 30
    assert requested["read_only"] is True
    assert requested["projection_protocol_version"] == "agent_context_projection.v1"
    assert responded["status"] == "ok"
    assert responded["latency_ms"] >= 0

    # 只读观察者尝试 mutates_state 必须被拒绝且不执行 executor。
    called: list[bool] = []
    denied = new_message(
        from_agent="host_agent",
        to_agent="kp_assist",
        task="kp.assist",
        visibility="gm",
        mutates_state=True,
        trace_id="trace-denied",
        request_id="req-denied",
    )
    with pytest.raises(A2ACollaborationError) as exc:
        service.execute(denied, lambda msg: called.append(True))
    assert exc.value.code == "A2A_PERMISSION_DENIED"
    assert called == []

    # 唯一写者 host_agent 可执行 mutates_state。
    host_ok = new_message(
        from_agent="system",
        to_agent="host_agent",
        task="host.turn",
        visibility="gm",
        mutates_state=True,
        trace_id="trace-host",
        request_id="req-host",
    )
    ok_result = service.execute(
        host_ok, lambda msg: {"ok": True}, room_id=room_id, raise_on_error=True
    )
    assert ok_result["status"] == "ok"
    assert ok_result["projection"]["state_writer"] is True

    # 越权 visibility 拒绝。
    bad_vis = new_message(
        from_agent="host_agent",
        to_agent="ai_player_agent",
        task="ai.player.action",
        visibility="gm",
        trace_id="trace-bad-vis",
        request_id="req-bad-vis",
    )
    with pytest.raises(A2ACollaborationError) as bad:
        service.execute(bad_vis, lambda msg: {})
    assert bad.value.code == "A2A_VISIBILITY_DENIED"


def test_collaboration_service_concurrent_calls_and_policy_api(client) -> None:
    room_id = _room_id()
    service = AgentCollaborationService()

    def run(index: int) -> str:
        message = new_message(
            from_agent="host_agent",
            to_agent="ai_player_agent",
            task="ai.player.action",
            visibility="table",
            trace_id=f"trace-par-{index}",
            request_id=f"req-par-{index}",
            payload={"room_id": room_id, "index": index},
        )
        result = service.execute(
            message,
            lambda msg: {"status": "ok", "index": msg.payload.get("index")},
            room_id=room_id,
        )
        return str(result["output"]["index"])

    with ThreadPoolExecutor(max_workers=3) as pool:
        assert sorted(pool.map(run, range(3))) == ["0", "1", "2"]
    assert service.guard.active_count() == 0

    with db_session() as session:
        responded = list(
            session.scalars(
                select(Event).where(
                    Event.room_id == room_id, Event.type == "a2a.responded"
                )
            ).all()
        )
    trace_ids = {
        str((row.payload_json or {}).get("trace_id") or "") for row in responded
    }
    assert {"trace-par-0", "trace-par-1", "trace-par-2"} <= trace_ids

    response = client.get("/api/v1/quality-platform/collaboration-policy")
    assert response.status_code == 200
    payload = response.json()
    assert payload["schema_version"] == "agent_collaboration_policy.v1"
    assert payload["message_schema_version"] == A2A_MESSAGE_SCHEMA_VERSION
    assert payload["protocol_version"] == COLLABORATION_PROTOCOL_VERSION
    assert payload["single_writer_roles"] == ["host_agent"]
    assert any(role["agent_id"] == "ai_player_agent" for role in payload["roles"])
    assert payload["task_priorities"]["host.turn"] == 10
