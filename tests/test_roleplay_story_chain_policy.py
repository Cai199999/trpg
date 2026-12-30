"""14.10 饰演模式持久新链策略关闭、临时发散边界与钩子一致性门禁回归。"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from support import inline_character

from app.application.dynamic_branch_service import DynamicBranchService
from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.application.story_chain_quality_service import (
    build_character_hook_ledger,
    evaluate_chain_generation_candidate,
    evaluate_hook_consistency,
)
from app.domain.dynamic_branch import active_branch
from app.domain.errors import GameError
from app.domain.story_chain import (
    ROLEPLAY_NEW_CHAIN_DISABLED_MESSAGE,
    STORY_CHAIN_DISABLED_FOR_PLAY_MODE_CODE,
    TEMPORARY_BRANCH_SETTING_KEY,
    get_chain,
    list_chains,
    root_chain,
    story_chain_policy,
    temporary_branch_enabled,
)
from app.infrastructure.db.models import Room, RoomCharacter
from app.infrastructure.db.session import db_session
from app.infrastructure.llm.base import LLMResult


class _QuietLLM:
    def respond(self, context: dict) -> LLMResult:
        if context.get("phase") == "start":
            return LLMResult(narration="雨夜里的灯塔亮着微光。你下一步做什么？")
        if context.get("phase") == "ending":
            return LLMResult(narration="潮声退去，故事在灯塔下收束。")
        return LLMResult(narration="风从走廊尽头吹来。你下一步做什么？")


def _profile(slot: str = "custom") -> dict:
    return next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == slot
    )


def _generated_room(*, play_mode: str = "roleplay") -> tuple[int, dict]:
    profile = _profile()
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            story_source="generated",
            tags=["ocean", "investigation", "dark"],
            play_mode=play_mode,
            character=inline_character(),
        )
    )
    return room_id, profile


def _preset_room() -> tuple[int, dict]:
    profile = _profile("coc")
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="coc7e",
            content_pack_id="core_coc7e",
            module_id="the_ebbtide_station",
            character={"source": "pregen", "id": "su_he"},
        )
    )
    return room_id, profile


def _ctx(service: GameService, room_id: int, profile_id: int):
    db = db_session()
    session = db.__enter__()
    room = service.repo.get_room(session, room_id)
    member = service.repo.get_member_by_profile(session, room_id, profile_id)
    ruleset, pack = service._resolve_room_ruleset(session, room)
    ctx = service._tool_context(session, room, member, ruleset, pack)
    return ctx, room, db


def _enable_branch_agent(monkeypatch) -> None:
    from app.config import settings

    monkeypatch.setattr(settings, "llm_provider", "openai_compatible")
    monkeypatch.setattr(settings, "deepseek_api_key", "test-key")
    monkeypatch.setattr(settings, "story_dynamic_branch_enabled", True)
    monkeypatch.setattr(settings, "story_chain_quality_llm_enabled", False)
    monkeypatch.setattr(settings, "title_agent_llm_enabled", False)


def _ready_current_node(service: GameService, room_id: int, profile_id: int) -> tuple[str, str]:
    with db_session() as session:
        room = session.get(Room, room_id)
        assert room is not None
        sheet = copy.deepcopy(room.run_sheet_json or {})
        node = sheet["key_nodes"][0]
        node_id = str(node["id"])
        original_target = str((node.get("links") or [{}])[0].get("to") or "")
        state = dict(room.state_json or {})
        state["current_node_id"] = node_id
        state["node_beats"] = {node_id: max(1, int(node.get("beats_required") or 1))}
        service.repo.update_state(session, room, state)
    return node_id, original_target


def test_play_mode_policy_defaults_settings_and_views(monkeypatch) -> None:
    from app.config import settings

    monkeypatch.setattr(settings, "story_dynamic_branch_enabled", True)
    monkeypatch.setattr(settings, "story_chain_roleplay_experiment_enabled", False)

    investigation = story_chain_policy(
        {"story_source": "generated", "play_mode": "investigation"}
    )
    assert investigation["story_chain_enabled"] is True
    assert investigation["story_chain_can_enable"] is True
    assert investigation["temporary_branch_enabled"] is True

    roleplay = story_chain_policy(
        {"story_source": "generated", "play_mode": "roleplay"}
    )
    assert roleplay["story_chain_enabled"] is False
    assert roleplay["story_chain_can_enable"] is False
    assert roleplay["story_chain_disabled_code"] == STORY_CHAIN_DISABLED_FOR_PLAY_MODE_CODE
    assert roleplay["story_chain_disabled_reason"] == ROLEPLAY_NEW_CHAIN_DISABLED_MESSAGE
    assert roleplay["temporary_branch_enabled"] is True
    assert roleplay["temporary_branch_allowed"] is True

    assert story_chain_policy({"story_source": "preset"})["story_chain_enabled"] is False
    assert (
        story_chain_policy(
            {"story_source": "preset", "settings": {"story_chain_enabled": True}}
        )["story_chain_enabled"]
        is True
    )
    assert (
        temporary_branch_enabled(
            {
                "story_source": "generated",
                "play_mode": "roleplay",
                "settings": {TEMPORARY_BRANCH_SETTING_KEY: False},
            }
        )
        is False
    )

    # 服务/view/settings 暴露策略字段与禁用原因。
    room_id, profile = _generated_room(play_mode="roleplay")
    service = GameService(llm=_QuietLLM())
    settings_view = service.room_settings(room_id, profile["id"])
    assert settings_view["play_mode"] == "roleplay"
    assert settings_view["story_chain_enabled"] is False
    assert settings_view["story_chain_can_enable"] is False
    assert settings_view["story_chain_disabled_code"] == STORY_CHAIN_DISABLED_FOR_PLAY_MODE_CODE
    assert settings_view["temporary_branch_enabled"] is True
    assert settings_view["temporary_branch_allowed"] is True
    with pytest.raises(GameError) as exc_info:
        service.update_room_settings(
            room_id, profile["id"], {"story_chain_enabled": True}
        )
    assert exc_info.value.code == STORY_CHAIN_DISABLED_FOR_PLAY_MODE_CODE
    updated = service.update_room_settings(
        room_id, profile["id"], {"temporary_branch_enabled": False}
    )
    assert updated["temporary_branch_enabled"] is False
    service.start(room_id, profile_id=profile["id"])
    view_state = service.get_session(room_id, profile_id=profile["id"]).state
    assert view_state["story_chain_enabled"] is False
    assert view_state["story_chain_can_enable"] is False
    assert view_state["story_chain_disabled_reason"] == ROLEPLAY_NEW_CHAIN_DISABLED_MESSAGE
    assert view_state["temporary_branch_enabled"] is False

    # 调查模式可正常开关；预设保持显式开关兼容。
    inv_room, inv_profile = _generated_room(play_mode="investigation")
    inv_service = GameService(llm=_QuietLLM())
    assert inv_service.room_settings(inv_room, inv_profile["id"])["story_chain_enabled"] is True
    assert (
        inv_service.update_room_settings(
            inv_room, inv_profile["id"], {"story_chain_enabled": False}
        )["story_chain_enabled"]
        is False
    )
    preset_room, preset_profile = _preset_room()
    assert service.room_settings(preset_room, preset_profile["id"])["story_chain_enabled"] is False
    preset_updated = service.update_room_settings(
        preset_room, preset_profile["id"], {"story_chain_enabled": True}
    )
    assert preset_updated["story_chain_enabled"] is True
    assert preset_updated["story_chain_can_enable"] is True

    monkeypatch.setattr(settings, "story_dynamic_branch_enabled", False)
    disabled_policy = story_chain_policy(
        {"story_source": "generated", "play_mode": "roleplay"}
    )
    assert disabled_policy["temporary_branch_allowed"] is False


def test_roleplay_blocks_persistent_fork_chain_endpoints_and_tools(monkeypatch) -> None:
    _enable_branch_agent(monkeypatch)
    room_id, profile = _generated_room(play_mode="roleplay")
    service = GameService(llm=_QuietLLM())
    service.start(room_id, profile_id=profile["id"])
    node_id, _target = _ready_current_node(service, room_id, profile["id"])

    ctx, room, db = _ctx(service, room_id, profile["id"])
    try:
        blocked = service.tools.execute(
            ctx, "propose_story_chain", {"action": "饰演模式不应触发新链", "reason": "测试"}
        )
    finally:
        db.__exit__(None, None, None)
    assert blocked["ok"] is False
    assert STORY_CHAIN_DISABLED_FOR_PLAY_MODE_CODE in str(blocked.get("error"))
    assert "饰演模式" in str(blocked.get("error"))

    with pytest.raises(GameError) as fork_exc:
        service.start_fork_branch(room_id, "不应开启持久新走向", profile_id=profile["id"])
    assert fork_exc.value.code == STORY_CHAIN_DISABLED_FOR_PLAY_MODE_CODE

    with pytest.raises(GameError) as job_exc:
        service.generate_story_chain_job(
            room_id, "chain_missing", "不应生成新链", profile["id"]
        )
    assert job_exc.value.code == STORY_CHAIN_DISABLED_FOR_PLAY_MODE_CODE

    with pytest.raises(GameError) as end_exc:
        service.end_fork_branch(room_id, "不应收束新走向", profile_id=profile["id"])
    assert end_exc.value.code == STORY_CHAIN_DISABLED_FOR_PLAY_MODE_CODE

    # 调查模式仍可开启持久新走向。
    inv_room, inv_profile = _generated_room(play_mode="investigation")
    inv_service = GameService(llm=_QuietLLM())
    inv_service.start(inv_room, profile_id=inv_profile["id"])
    inv_node_id, _ = _ready_current_node(inv_service, inv_room, inv_profile["id"])
    monkeypatch.setattr(
        DynamicBranchService,
        "plan_branch",
        lambda self, **kwargs: {
            "nodes": [
                {
                    "title": "港口暗线",
                    "summary": "你们转向码头调查新的方向。",
                    "guidance": "沿新方向调查。",
                }
            ],
            "new_clues": [],
            "source": "branch_agent",
            "model": "fake-branch",
            "usage": {},
        },
    )
    inv_service.start_fork_branch(
        inv_room, "调查模式开启新走向", profile_id=inv_profile["id"]
    )
    with db_session() as session:
        saved = session.get(Room, inv_room)
        state = dict(saved.state_json or {})
    assert any(item.get("chain_id") != "chain_root" for item in list_chains(state))


def test_roleplay_temporary_return_allowed_and_restores_mainline_state(monkeypatch) -> None:
    _enable_branch_agent(monkeypatch)
    room_id, profile = _generated_room(play_mode="roleplay")
    service = GameService(llm=_QuietLLM())
    service.start(room_id, profile_id=profile["id"])
    node_id, original_target = _ready_current_node(service, room_id, profile["id"])

    with db_session() as session:
        room = session.get(Room, room_id)
        assert room is not None
        sheet_before = copy.deepcopy(room.run_sheet_json or {})
        state = copy.deepcopy(room.state_json or {})
        state["clues"] = ["clue_01"]
        state["flags"] = ["canon_flag", "hook_rescued:important_person"]
        state["hook_status"] = {"hook_generated_person": "rescued"}
        state["hook_resolutions"] = {
            "hook_generated_person": {"status": "rescued", "approach": "rescue"}
        }
        state["conclusions"] = {"concl_canon": {"text": "主线结论"}}
        state["resolved_nodes"] = []
        service.repo.update_state(session, room, state)
        char = (
            session.query(RoomCharacter).filter_by(room_id=room_id).first()
        )
        assert char is not None
        char_sheet = dict(char.state_json or {})
        char_sheet["secret_line"] = "角色暗线不可被临时分支改写"
        char.state_json = char_sheet
        service.repo.append_event(
            session,
            room,
            "narrative.completed",
            "table",
            "table",
            "ai",
            None,
            {"text": "临时分支前的公开叙事"},
        )
    with db_session() as session:
        room = session.get(Room, room_id)
        assert room is not None
        state_before = copy.deepcopy(room.state_json or {})
        protected_keys = (
            "clues",
            "conclusions",
            "flags",
            "hook_status",
            "hook_resolutions",
            "hook_events_fired",
            "hook_pending",
            "hook_meta",
            "ending_id",
            "ending",
            "ending_epilogue",
            "resolved_nodes",
            "node_beats",
            "failed_nodes",
            "node_outcomes",
            "world_clock_min",
            "clock_min",
            "case_facts",
        )
        before_values = {
            key: copy.deepcopy(state_before.get(key))
            for key in protected_keys
            if key in state_before
        }

    monkeypatch.setattr(
        DynamicBranchService,
        "plan_branch",
        lambda self, **kwargs: {
            "nodes": [
                {
                    "title": "临时岔路",
                    "summary": "你们暂时离开主线查看一扇侧门。",
                    "guidance": "看完侧门后回到原主线。",
                }
            ],
            "source": "branch_agent",
            "model": "fake-branch",
            "usage": {},
        },
    )
    ctx, room, db = _ctx(service, room_id, profile["id"])
    try:
        entered = service.tools.execute(
            ctx,
            "resolve_node",
            {
                "node_id": node_id,
                "outcome": "success",
                "dynamic_node": {
                    "title": "临时岔路",
                    "summary": "暂时离开主线查看侧门。",
                    "guidance": "看完回到原主线。",
                },
            },
        )
    finally:
        db.__exit__(None, None, None)
    assert entered["ok"] is True, entered
    temp_node_id = entered["result"]["next"]
    with db_session() as session:
        room = session.get(Room, room_id)
        branch = active_branch(dict(room.state_json or {}))
        assert branch is not None
        assert branch["mode"] == "return"
        assert branch["return_to"] == original_target
        # 分支内尝试修改正史状态与钩子：钩子工具被拦截。
        state = copy.deepcopy(room.state_json or {})
        state["clues"] = [*list(state.get("clues") or []), "clue_temp"]
        state["flags"] = [*list(state.get("flags") or []), "temp_flag"]
        state["hook_status"] = {
            **dict(state.get("hook_status") or {}),
            "hook_temp": "abandoned",
        }
        state["conclusions"] = {
            **dict(state.get("conclusions") or {}),
            "concl_temp": {"text": "临时结论"},
        }
        state["ending_id"] = "ending_temp"
        service.repo.update_state(session, room, state)

    ctx_hook, room_hook, db_hook = _ctx(service, room_id, profile["id"])
    try:
        with pytest.raises(ValueError) as hook_exc:
            service.tools._handle_hook_action(
                ctx_hook,
                {"event_id": "hook_generated_person", "approach": "abandon"},
            )
        assert "TEMPORARY_BRANCH_HOOK_BLOCKED" in str(hook_exc.value)
    finally:
        db_hook.__exit__(None, None, None)

    ctx2, room2, db2 = _ctx(service, room_id, profile["id"])
    try:
        exited = service.tools.execute(
            ctx2, "resolve_node", {"node_id": temp_node_id, "outcome": "success"}
        )
    finally:
        db2.__exit__(None, None, None)
    assert exited["ok"] is True, exited
    assert exited["result"]["next"] == original_target
    with db_session() as session:
        room = session.get(Room, room_id)
        assert room is not None
        final_state = dict(room.state_json or {})
        assert active_branch(final_state) is None
        assert final_state["current_node_id"] == original_target
        for key, value in before_values.items():
            assert final_state.get(key) == value, key
        assert "ending_id" not in final_state
        overlay = final_state.get("session_overlay") or {}
        assert not any(
            isinstance(item, dict) and item.get("id") == temp_node_id
            for item in (overlay.get("dynamic_nodes") or [])
        )
        assert final_state["dynamic_branch"]["history"]
        summary = final_state["dynamic_branch"]["history"][-1].get("summary") or ""
        assert "临时岔路" in summary
        # 正史 run_sheet 与角色 secret_line 保持不变。
        assert room.run_sheet_json == sheet_before
        char = session.query(RoomCharacter).filter_by(room_id=room_id).first()
        assert char is not None
        assert (char.state_json or {})["secret_line"] == "角色暗线不可被临时分支改写"
    event_types = [event["type"] for event in service.get_events(room_id)]
    assert "story.branch.entered" in event_types
    assert "story.branch.exited" in event_types


def test_temporary_branch_disabled_blocks_return(monkeypatch) -> None:
    _enable_branch_agent(monkeypatch)
    room_id, profile = _generated_room(play_mode="investigation")
    service = GameService(llm=_QuietLLM())
    service.update_room_settings(
        room_id, profile["id"], {"temporary_branch_enabled": False}
    )
    service.start(room_id, profile_id=profile["id"])
    node_id, _target = _ready_current_node(service, room_id, profile["id"])
    monkeypatch.setattr(
        DynamicBranchService,
        "plan_branch",
        lambda self, **kwargs: {"nodes": [], "new_clues": [], "usage": {}},
    )
    ctx, room, db = _ctx(service, room_id, profile["id"])
    try:
        result = service.tools.execute(
            ctx,
            "resolve_node",
            {
                "node_id": node_id,
                "outcome": "success",
                "dynamic_node": {
                    "title": "临时岔路",
                    "summary": "暂时离开主线。",
                    "guidance": "看完回主线。",
                },
            },
        )
    finally:
        db.__exit__(None, None, None)
    assert result["ok"] is False
    assert "TEMPORARY_BRANCH_DISABLED" in str(result.get("error"))


def test_hook_ledger_and_consistency_gate() -> None:
    run_sheet = {
        "hook_events": [
            {
                "id": "hook_person",
                "field": "important_person",
                "node_id": "kn_01",
                "text": "与重要之人有关的痕迹。",
            },
            {
                "id": "hook_item",
                "field": "precious_item",
                "node_id": "kn_03",
                "text": "信物被动过。",
            },
        ],
        "npcs": [{"id": "npc1", "secret": "不可泄露的NPC秘密原文"}],
    }
    state = {
        "hook_status": {"hook_item": "rescued"},
        "hook_resolutions": {
            "hook_item": {"status": "rescued", "approach": "rescue"}
        },
    }
    ledger = build_character_hook_ledger(
        run_sheet, state, character_sheets=[{"secret_line": "角色暗线秘密原文"}]
    )
    assert ledger["unresolved_hook_ids"] == ["hook_person"]
    assert ledger["resolved_hook_ids"] == ["hook_item"]
    assert "角色暗线秘密原文" in ledger["secret_lines"]

    missing = evaluate_hook_consistency(
        ledger,
        nodes=[{"title": "新线", "summary": "继续调查。"}],
        ending=None,
    )
    assert missing["passed"] is False
    assert "story_chain.hook_undeclared" in missing["failed_codes"]

    valid = evaluate_hook_consistency(
        ledger,
        nodes=[
            {
                "title": "新线",
                "summary": "继续调查。",
                "hook_declarations": {"hook_person": "preserve"},
            }
        ],
        ending={"title": "新结局", "summary": "收束。", "hook_declarations": {}},
    )
    assert valid["passed"] is True

    invalid = evaluate_hook_consistency(
        ledger,
        nodes=[
            {
                "title": "新线",
                "summary": "继续调查。",
                "hook_declarations": {"hook_person": "rewrite_secret"},
            }
        ],
    )
    assert "story_chain.hook_invalid_declaration" in invalid["failed_codes"]

    changed_resolved = evaluate_hook_consistency(
        ledger,
        nodes=[
            {
                "title": "新线",
                "summary": "继续调查。",
                "hook_declarations": {
                    "hook_person": "preserve",
                    "hook_item": "abandoned",
                },
            }
        ],
    )
    assert "story_chain.hook_flag_change" in changed_resolved["failed_codes"]

    forbidden = evaluate_hook_consistency(
        ledger,
        nodes=[
            {
                "title": "新线",
                "summary": "继续调查。",
                "hook_declarations": {"hook_person": "preserve"},
                "secret_line": "尝试改写",
            }
        ],
    )
    assert "story_chain.secret_line_modification" in forbidden["failed_codes"]

    leaked = evaluate_hook_consistency(
        ledger,
        nodes=[
            {
                "title": "新线",
                "summary": "角色暗线秘密原文出现在这里。",
                "hook_declarations": {"hook_person": "preserve"},
            }
        ],
    )
    assert "story_chain.hook_secret_leak" in leaked["failed_codes"]

    candidate_fail = evaluate_chain_generation_candidate(
        play_mode="roleplay",
        run_sheet=run_sheet,
        state=state,
        nodes=[{"title": "新线", "summary": "继续调查。"}],
        hook_ledger=ledger,
        require_hook_contract=True,
    )
    assert candidate_fail["passed"] is False
    assert "story_chain.hook_undeclared" in candidate_fail["failed_codes"]
    candidate_ok = evaluate_chain_generation_candidate(
        play_mode="roleplay",
        run_sheet=run_sheet,
        state=state,
        nodes=[{"title": "新线", "summary": "继续调查。"}],
        hook_declarations={"hook_person": "preserve"},
        hook_ledger=ledger,
        require_hook_contract=True,
    )
    assert candidate_ok["passed"] is True
    assert candidate_ok["hook_consistency"]["passed"] is True


def test_roleplay_experiment_switch_requires_hook_contract(monkeypatch) -> None:
    from app.config import settings

    _enable_branch_agent(monkeypatch)
    monkeypatch.setattr(settings, "story_chain_roleplay_experiment_enabled", False)
    room_id, profile = _generated_room(play_mode="roleplay")
    service = GameService(llm=_QuietLLM())
    with pytest.raises(GameError) as blocked:
        service.update_room_settings(
            room_id, profile["id"], {"story_chain_enabled": True}
        )
    assert blocked.value.code == STORY_CHAIN_DISABLED_FOR_PLAY_MODE_CODE

    monkeypatch.setattr(settings, "story_chain_roleplay_experiment_enabled", True)
    experiment_policy = story_chain_policy(
        {"story_source": "generated", "play_mode": "roleplay"}
    )
    assert experiment_policy["story_chain_can_enable"] is True
    assert experiment_policy["story_chain_enabled"] is False
    assert experiment_policy["roleplay_experiment_warning"]
    enabled = service.update_room_settings(
        room_id, profile["id"], {"story_chain_enabled": True}
    )
    assert enabled["story_chain_enabled"] is True
    assert enabled["roleplay_experiment_enabled"] is True
    service.start(room_id, profile_id=profile["id"])
    _ready_current_node(service, room_id, profile["id"])
    with db_session() as session:
        room = session.get(Room, room_id)
        assert room is not None
        state = dict(room.state_json or {})
        sheet = dict(room.run_sheet_json or {})
        ledger = build_character_hook_ledger(sheet, state)
    assert ledger["unresolved_hook_ids"]

    monkeypatch.setattr(
        DynamicBranchService,
        "plan_branch",
        lambda self, **kwargs: {
            "nodes": [
                {
                    "title": "实验新线",
                    "summary": "实验新链方向。",
                    "guidance": "继续调查。",
                }
            ],
            "new_clues": [],
            "source": "branch_agent",
            "model": "fake-branch",
            "usage": {},
        },
    )
    with pytest.raises(GameError) as no_hook:
        service.start_fork_branch(
            room_id, "实验新线未声明钩子", profile_id=profile["id"]
        )
    assert no_hook.value.code == "BRANCH_FORK_FAILED"
    assert "hook_undeclared" in str(no_hook.value.message)

    declarations = {hook_id: "preserve" for hook_id in ledger["unresolved_hook_ids"]}
    monkeypatch.setattr(
        DynamicBranchService,
        "plan_branch",
        lambda self, **kwargs: {
            "nodes": [
                {
                    "title": "实验新线",
                    "summary": "实验新链方向。",
                    "guidance": "继续调查。",
                }
            ],
            "new_clues": [],
            "hook_declarations": declarations,
            "source": "branch_agent",
            "model": "fake-branch",
            "usage": {},
        },
    )
    service.start_fork_branch(
        room_id, "实验新线声明全部钩子", profile_id=profile["id"]
    )
    with db_session() as session:
        room = session.get(Room, room_id)
        assert room is not None
        state = dict(room.state_json or {})
        active = active_branch(state)
        assert active is not None
        assert active["mode"] == "fork"


def test_dual_frontend_story_chain_policy_contract() -> None:
    legacy_js = Path("app/static/app.js").read_text(encoding="utf-8")
    legacy_html = Path("app/static/index.html").read_text(encoding="utf-8")
    react = Path("web/src/components/GameStage.tsx").read_text(encoding="utf-8")
    api_types = Path("web/src/api/game.ts").read_text(encoding="utf-8")
    assert "setting-temporary-branch" in legacy_html
    assert "settingTemporaryBranch" in legacy_js
    assert "story_chain_disabled_reason" in legacy_js
    assert "session.state?.story_chain_enabled === true" in legacy_js
    assert "temporary_branch_enabled" in react
    assert "story_chain_can_enable" in react
    assert "story_chain_disabled_reason" in react
    assert "story_chain_disabled_reason" in api_types
    assert "temporary_branch_enabled" in api_types
