"""P1-2 工具权限元数据、统一 Policy Guard、幂等与处理器插件拆分。"""

from __future__ import annotations

from types import SimpleNamespace

from app.application.agent_runtime_service import AgentRuntimeService
from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.domain.rulesets.tools import ToolSpec
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session
from app.tools.plugins import PLUGIN_IDS, tool_plugin_summary
from app.tools.policy import (
    ACCESS_READ,
    ACCESS_WRITE,
    RISK_CRITICAL,
    RISK_HIGH,
    RISK_LOW,
    RISK_MEDIUM,
    TOOL_METADATA,
    VISIBILITY_GM_ONLY,
    VISIBILITY_INTERNAL,
    VISIBILITY_PUBLIC,
    ToolPolicyGuard,
    build_tool_catalog,
    visible_tool_names,
)
from app.tools.registry import ToolRegistry


def _custom_room() -> tuple[int, dict]:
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
    service.start(room_id, profile_id=profile["id"])
    return room_id, profile


def _ctx(service: GameService, room_id: int, **overrides):
    db = db_session()
    session = db.__enter__()
    room = service.repo.get_room(session, room_id)
    assert room is not None
    member = service.repo.get_member(session, room.id)
    assert member is not None
    ruleset, pack = service._resolve_room_ruleset(session, room)
    ctx = service._tool_context(session, room, member, ruleset, pack)
    for key, value in overrides.items():
        setattr(ctx, key, value)
    return ctx, db, room, session


def _execute(
    service: GameService,
    room_id: int,
    tool: str,
    args: dict,
    **ctx_overrides,
) -> tuple[dict, dict]:
    ctx, db, room, _session = _ctx(service, room_id, **ctx_overrides)
    try:
        result = service.tools.execute(ctx, tool, args)
        return result, dict(room.state_json or {})
    finally:
        db.__exit__(None, None, None)


# ----------------------------------------------------------------------
# 元数据完整性与插件化
# ----------------------------------------------------------------------
def test_every_ruleset_tool_has_policy_metadata_and_valid_catalog() -> None:
    from app.rulesets.factory import default_registry

    registry = default_registry()
    valid_access = {ACCESS_READ, ACCESS_WRITE}
    valid_risk = {RISK_LOW, RISK_MEDIUM, RISK_HIGH, RISK_CRITICAL}
    valid_visibility = {
        VISIBILITY_PUBLIC,
        VISIBILITY_GM_ONLY,
        VISIBILITY_INTERNAL,
    }
    specs_all = []
    for ruleset_id, version in (
        ("custom_d100", "1.0"),
        ("custom_d100", "2.0"),
        ("coc7e", "1.0"),
        ("dnd5e_srd", "5.1"),
    ):
        ruleset = registry.resolve(ruleset_id, version)
        specs = list(ruleset.tool_specs())
        specs_all.extend(specs)
        missing = [spec.name for spec in specs if spec.name not in TOOL_METADATA]
        assert missing == [], f"{ruleset_id}@{version} 缺少权限元数据：{missing}"
        catalog = build_tool_catalog(specs, agent_id="host_agent")
        assert {item["name"] for item in catalog} == {spec.name for spec in specs}
        for item in catalog:
            policy = item["policy"]
            assert policy["access"] in valid_access
            assert policy["risk_level"] in valid_risk
            assert policy["visibility"] in valid_visibility
            assert policy["allowed_agents"]
            assert policy["allowed_phases"]
            assert isinstance(policy["idempotent"], bool)
            assert isinstance(policy["requires_confirmation"], bool)

    for metadata in TOOL_METADATA.values():
        assert metadata.access in valid_access
        assert metadata.risk_level in valid_risk
        assert metadata.visibility in valid_visibility
        assert "host_agent" in metadata.allowed_agents

    # 不可见工具按调用 Agent 从目录中过滤（gm_only/internal 对 ai_player 不可见）。
    custom_specs = list(registry.resolve("custom_d100", "1.0").tool_specs())
    ai_names = visible_tool_names(custom_specs, agent_id="ai_player")
    assert "roll_dice" in ai_names
    assert "ask_player" in ai_names
    assert "send_gm_note" not in ai_names
    assert "resolve_node" not in ai_names
    assert "propose_story_chain" not in ai_names
    ai_catalog = build_tool_catalog(custom_specs, agent_id="ai_player")
    assert all(item["name"] in ai_names for item in ai_catalog)

    # 插件拆分：处理器来自 plugins 模块且摘要列出 handler key。
    tools = ToolRegistry(GameRepository())
    assert PLUGIN_IDS == ("items", "branching", "world")
    summary = tool_plugin_summary()
    assert {item["plugin_id"] for item in summary} == {
        "items",
        "branching",
        "world",
        "coc_combat",
        "coc_npc",
        "coc_hooks",
    }
    assert "coc_attack" in next(
        item for item in summary if item["plugin_id"] == "coc_combat"
    )["handler_keys"]
    assert "grant_item" in next(
        item for item in summary if item["plugin_id"] == "items"
    )["handler_keys"]
    assert "propose_story_chain" in next(
        item for item in summary if item["plugin_id"] == "branching"
    )["handler_keys"]
    assert getattr(tools, "_handle_coc_attack").__module__ == (
        "app.rulesets.coc7e.combat_tools"
    )
    assert getattr(tools, "_handle_grant_item").__module__ == "app.tools.plugins.items"
    assert (
        getattr(tools, "_handle_propose_story_chain").__module__
        == "app.tools.plugins.branching"
    )
    assert tools.tool_plugins() == summary


def test_tool_policy_quality_api(client) -> None:
    response = client.get("/api/v1/quality-platform/tool-policy")
    assert response.status_code == 200
    payload = response.json()
    assert payload["schema_version"] == "tool_policy.v1"
    by_name = {item["tool"]: item for item in payload["tools"]}
    assert by_name["resolve_node"]["visibility"] == "gm_only"
    assert by_name["resolve_node"]["requires_confirmation"] is True
    assert by_name["roll_dice"]["idempotent"] is True
    assert {item["plugin_id"] for item in payload["plugins"]} == {
        "items",
        "branching",
        "world",
        "coc_combat",
        "coc_npc",
        "coc_hooks",
    }


# ----------------------------------------------------------------------
# 统一 Policy Guard
# ----------------------------------------------------------------------
def test_policy_guard_denies_invisible_tool_for_ai_player() -> None:
    room_id, _profile = _custom_room()
    service = GameService()
    denied, _state = _execute(
        service,
        room_id,
        "send_gm_note",
        {"text": "不应发给 AI 玩家"},
        agent_id="ai_player",
    )
    assert denied["ok"] is False
    assert denied["code"] == "TOOL_NOT_VISIBLE"
    assert denied["policy"]["allowed"] is False
    assert denied["policy"]["visibility"] == "gm_only"
    assert denied["policy"]["agent"] == "ai_player"
    assert denied["policy"]["allowed_agents"]


def test_policy_guard_denies_tool_in_narrate_phase() -> None:
    room_id, _profile = _custom_room()
    service = GameService()
    denied, _state = _execute(
        service,
        room_id,
        "resolve_node",
        {"node_id": "kn_01", "outcome": "pending"},
        phase="narrate",
    )
    assert denied["ok"] is False
    assert denied["code"] == "TOOL_PHASE_NOT_ALLOWED"
    assert denied["policy"]["phase"] == "narrate"
    assert "narrate" not in denied["policy"]["allowed_phases"]


def test_policy_guard_requires_confirmation_and_lists_missing_metadata() -> None:
    room_id, _profile = _custom_room()
    service = GameService()
    denied, _state = _execute(
        service,
        room_id,
        "resolve_node",
        {"node_id": "kn_01", "outcome": "pending"},
        confirmation_confirmed=False,
    )
    assert denied["ok"] is False
    assert denied["code"] == "TOOL_CONFIRMATION_REQUIRED"
    assert denied["policy"]["requires_confirmation"] is True
    assert denied["policy"]["confirmed"] is False

    allowed, state = _execute(
        service,
        room_id,
        "resolve_node",
        {"node_id": "kn_01", "outcome": "pending", "confirmed": True},
        confirmation_confirmed=False,
    )
    assert allowed["ok"] is True
    assert allowed["policy"]["allowed"] is True
    assert allowed["policy"]["confirmed"] is True
    assert state.get("resolved_nodes") == ["kn_01"] or "kn_01" in (
        state.get("resolved_nodes") or []
    )

    guard = ToolPolicyGuard()
    unknown = ToolSpec(name="not_registered_tool", description="未登记元数据")
    missing = guard.evaluate(
        SimpleNamespace(
            agent_id="host_agent",
            phase="tool_loop",
            confirmation_confirmed=True,
        ),
        unknown,
        {},
    )
    assert missing.allowed is False
    assert missing.code == "TOOL_POLICY_METADATA_MISSING"


# ----------------------------------------------------------------------
# 幂等重试与执行快照/运行时 checkpoint 元数据
# ----------------------------------------------------------------------
def test_idempotent_tool_retry_reuses_result_without_duplicate_side_effects() -> None:
    room_id, _profile = _custom_room()
    service = GameService()
    ctx, db, _room, _session = _ctx(service, room_id)
    try:
        before_events = [
            event
            for event in service.get_events(room_id)
            if event["type"] == "map.token_moved"
        ]
        first = service.tools.execute(
            ctx,
            "move_token",
            {"token_id": "player", "to": "hall", "idempotency_key": "retry-1"},
        )
        second = service.tools.execute(
            ctx,
            "move_token",
            {"token_id": "player", "to": "hall", "idempotency_key": "retry-1"},
        )
        assert first["ok"] is True
        assert second["ok"] is True
        assert first.get("idempotent_replay") is not True
        assert second.get("idempotent_replay") is True
        assert first["policy"]["idempotent"] is True
        assert second["policy"]["allowed"] is True
        db.__exit__(None, None, None)
        db = None
        after_events = [
            event
            for event in service.get_events(room_id)
            if event["type"] == "map.token_moved"
        ]
        assert len(after_events) - len(before_events) == 1

        # 非幂等工具重复调用必须真实执行两次（HP 连扣两次）。
        hp_before = service.get_session(room_id).character.hp
        ctx2, db2, _room2, _session2 = _ctx(service, room_id)
        try:
            one = service.tools.execute(
                ctx2, "update_character", {"field": "hp", "delta": -1}
            )
            two = service.tools.execute(
                ctx2, "update_character", {"field": "hp", "delta": -1}
            )
            assert one["ok"] is True and two["ok"] is True
            assert one["policy"]["idempotent"] is False
            assert two.get("idempotent_replay") is not True
        finally:
            db2.__exit__(None, None, None)
        hp_after = service.get_session(room_id).character.hp
        assert hp_after == hp_before - 2
    finally:
        if db is not None:
            db.__exit__(None, None, None)


def test_action_tool_calls_carry_policy_metadata_in_trace_snapshot_and_runtime() -> None:
    room_id, profile = _custom_room()
    service = GameService()
    service.act(room_id, "我撬开地下室的铁门", profile_id=profile["id"])

    events = service.get_events(room_id)
    trace_calls = [event for event in events if event["type"] == "agent.tool_call"]
    assert trace_calls
    for event in trace_calls:
        payload = event["payload"]
        assert isinstance(payload.get("policy"), dict)
        assert payload["policy"]["allowed"] is True
        assert payload["policy"]["access"] in {"read", "write"}
        assert payload["policy"]["risk_level"]
        assert payload["policy"]["visibility"]
        assert payload["policy"]["agent"] == "host_agent"
        assert payload["policy"]["phase"] == "tool_loop"

    snapshots = service.list_turn_snapshots(room_id, profile["id"])
    action = next(
        item for item in snapshots if item["payload"].get("entry_kind") == "action"
    )
    summary_calls = action["payload"]["tool_calls"]
    assert summary_calls
    assert all(isinstance(item.get("policy"), dict) for item in summary_calls)
    assert all(item["policy"]["allowed"] is True for item in summary_calls)

    runtime = AgentRuntimeService()
    runs = runtime.list_runs(room_id=room_id, kind="action", limit=5)
    assert runs
    detail = runtime.get_run_detail(runs[0]["id"])
    assert detail is not None
    tool_loop = detail["state"]["artifacts"]["tool_loop"]
    assert tool_loop["tool_calls"]
    assert all(
        isinstance(item.get("policy"), dict) and item["policy"]["allowed"] is True
        for item in tool_loop["tool_calls"]
    )
