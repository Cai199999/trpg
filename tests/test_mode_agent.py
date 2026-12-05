from sqlalchemy import select

from app.application.agent_job_service import AgentJobWorker, enqueue
from app.application.game_service import GameService
from app.application.mode_agent import MODE_AGENT_CONFIGS, agent_config_for_ruleset
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.infrastructure.db.models import AgentJob
from app.infrastructure.db.session import db_session

SCENARIOS = {
    "custom": ("custom_d100", "custom_lighthouse", "lighthouse_30", "reporter"),
    "coc": ("coc7e", "core_coc7e", "the_thirteenth_bell", "reporter"),
    "dnd": ("dnd5e_srd", "core_dnd5e_srd", "the_grey_stone_oath", "ranger"),
}


def _profile(slot: str) -> dict:
    return next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == slot
    )


def _room(slot: str) -> tuple[int, dict]:
    ruleset, pack, module, pregen = SCENARIOS[slot]
    profile = _profile(slot)
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id=ruleset,
            content_pack_id=pack,
            module_id=module,
            character={"source": "pregen", "id": pregen},
        )
    )
    return room_id, profile


def test_three_modes_have_explicit_agent_configs() -> None:
    assert set(MODE_AGENT_CONFIGS) == {"coc", "dnd", "custom"}
    for mode, config in MODE_AGENT_CONFIGS.items():
        assert config.mode == mode
        assert config.ruleset_id
        assert config.prompt_background
        assert config.debug_enabled is True
    assert (
        len({config.prompt_background for config in MODE_AGENT_CONFIGS.values()}) == 3
    )
    # 旧规则 id 仍归到自定义游戏。
    assert agent_config_for_ruleset("d100_core").mode == "custom"


def test_room_agent_config_exposes_prompt_and_tool_catalog() -> None:
    room_id, profile = _room("custom")
    data = GameService().agent_config(room_id, profile["id"])

    assert data["mode"] == "custom"
    assert data["ruleset_id"] == "custom_d100"
    assert data["content_pack_id"] == "custom_lighthouse"
    assert data["module_id"] == "lighthouse_30"
    assert data["prompt_background"]
    tool_names = {item["name"] for item in data["tool_catalog"]}
    assert {"resolve_node", "ask_player", "check_skill"} <= tool_names


def test_agent_trace_filters_by_mode_and_turn() -> None:
    room_id, profile = _room("custom")
    service = GameService()
    service.start(room_id)
    service.act(
        room_id,
        "我撬开地下室的铁门",
        profile_id=profile["id"],
        client_elapsed_ms=1000,
        edit_count=2,
    )

    items = service.get_agent_trace(room_id, profile["id"])
    assert any(
        item["kind"] == "interaction" and item["input_type"] == "node_enter"
        for item in items
    )
    assert any(
        item["kind"] == "interaction" and item["input_type"] == "session_start"
        for item in items
    )

    # 房间属于 custom；请求 coc 说明调试目标不匹配。
    assert service.get_agent_trace(room_id, profile["id"], ruleset_mode="coc") == []

    custom_items = service.get_agent_trace(
        room_id, profile["id"], ruleset_mode="custom"
    )
    interaction_modes = {
        item.get("ruleset_mode")
        for item in custom_items
        if item["kind"] == "interaction"
    }
    assert interaction_modes == {"custom"}

    action_row = next(
        item
        for item in custom_items
        if item["kind"] == "interaction" and item["input_type"] == "free_text"
    )
    turn_items = service.get_agent_trace(
        room_id, profile["id"], turn_id=action_row["turn_id"]
    )
    assert turn_items
    assert all(
        item.get("turn_id") == action_row["turn_id"]
        for item in turn_items
        if item["kind"] == "interaction"
    )
    assert all(
        (item.get("payload") or {}).get("turn_id") == action_row["turn_id"]
        for item in turn_items
        if item["kind"] == "event"
    )

    tool_calls = service.get_agent_trace(
        room_id,
        profile["id"],
        event_type="agent.tool_call",
        include_interactions=False,
    )
    assert tool_calls
    assert all(item["type"] == "agent.tool_call" for item in tool_calls)


def test_worker_can_be_scoped_to_one_ruleset_mode() -> None:
    custom_room, _ = _room("custom")
    dnd_room, _ = _room("dnd")
    with db_session() as session:
        custom_job = enqueue(
            session,
            custom_room,
            "secret_reply",
            {"thread_id": "missing-custom-mode", "answer": "a"},
        )
        dnd_job = enqueue(
            session,
            dnd_room,
            "secret_reply",
            {"thread_id": "missing-dnd-mode", "answer": "b"},
        )
        custom_job_id = custom_job.id
        dnd_job_id = dnd_job.id

    custom_worker = AgentJobWorker(ruleset_mode="custom")
    for _ in range(20):
        if not custom_worker.run_once():
            break

    with db_session() as session:
        custom_job = session.get(AgentJob, custom_job_id)
        dnd_job = session.get(AgentJob, dnd_job_id)
        assert custom_job is not None and custom_job.status == "done"
        assert dnd_job is not None and dnd_job.status == "pending"

    dnd_worker = AgentJobWorker(ruleset_mode="dnd")
    for _ in range(20):
        if not dnd_worker.run_once():
            break
    with db_session() as session:
        dnd_job = session.get(AgentJob, dnd_job_id)
        assert dnd_job is not None and dnd_job.status == "done"
