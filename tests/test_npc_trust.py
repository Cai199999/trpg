from typing import Any

from app.application.game_service import GameService
from app.application.keeper_policy import knowledge_for_trust, trust_label
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.infrastructure.db.session import db_session
from app.rulesets.custom_d100.common import active_sheet


def _profile(slot: str) -> dict:
    return next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == slot
    )


def _create_room(
    *,
    slot: str,
    ruleset_id: str,
    content_pack_id: str,
    module_id: str,
    character_id: str,
) -> int:
    profile = _profile(slot)
    return RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id=ruleset_id,
            content_pack_id=content_pack_id,
            module_id=module_id,
            character={"source": "pregen", "id": character_id},
        )
    )


def _run_tool(
    service: GameService, session_id: int, tool: str, args: dict[str, Any]
) -> dict:
    with db_session() as db:
        room = service.repo.get_room(db, session_id)
        assert room is not None
        member = service.repo.get_member(db, room.id)
        assert member is not None
        ruleset, pack = service._resolve_room_ruleset(db, room)
        ctx = service._tool_context(db, room, member, ruleset, pack)
        return service.tools.execute(ctx, tool, args)


def test_knowledge_tiers_and_secret_boundary() -> None:
    npc = {
        "id": "npc",
        "knowledge": ["一层", "二层", "三层"],
        "secret": "绝不外泄",
    }
    assert knowledge_for_trust(npc, 0) == []
    assert knowledge_for_trust(npc, 1) == ["一层"]
    assert knowledge_for_trust(npc, 2) == ["一层", "二层"]
    assert knowledge_for_trust(npc, 3) == ["一层", "二层", "三层"]
    assert "绝不外泄" not in knowledge_for_trust(npc, 3)

    tiered = {
        "id": "tiered",
        "knowledge": [],
        "knowledge_tiers": [["公开"], ["私下"], ["核心"]],
    }
    assert knowledge_for_trust(tiered, 1) == ["公开"]
    assert knowledge_for_trust(tiered, 3) == ["公开", "私下", "核心"]
    assert trust_label(0) == "戒备"
    assert trust_label(3) == "基本信任"


def test_coc_context_hides_secret_and_limits_knowledge_by_trust() -> None:
    room_id = _create_room(
        slot="coc",
        ruleset_id="coc7e",
        content_pack_id="core_coc7e",
        module_id="the_thirteenth_bell",
        character_id="reporter",
    )
    service = GameService()

    with db_session() as db:
        room = service.repo.get_room(db, room_id)
        assert room is not None
        ruleset, pack = service._resolve_room_ruleset(db, room)
        context = service.context_service.build(
            db, room, "action", "", ruleset=ruleset, pack=pack
        )
        sexton = next(
            item for item in context["world"]["npcs"] if item["id"] == "sexton"
        )
        assert sexton["knowledge"] == []
        assert sexton["trust"] == 0
        assert sexton["has_secret"] is True
        assert "secret" not in sexton

        state = dict(room.state_json or {})
        state["npc_trust"] = {"sexton": 2}
        service.repo.update_state(db, room, state)

    with db_session() as db:
        room = service.repo.get_room(db, room_id)
        assert room is not None
        ruleset, pack = service._resolve_room_ruleset(db, room)
        context = service.context_service.build(
            db, room, "action", "", ruleset=ruleset, pack=pack
        )
        sexton = next(
            item for item in context["world"]["npcs"] if item["id"] == "sexton"
        )
        assert sexton["trust"] == 2
        assert sexton["knowledge"] == [
            "钟楼最后一次维修是三十年前",
            "第十三声只在没有月亮的夜里出现",
        ]
        assert "secret" not in sexton


def test_non_coc_context_keeps_existing_npc_knowledge() -> None:
    room_id = _create_room(
        slot="dnd",
        ruleset_id="dnd5e_srd",
        content_pack_id="core_dnd5e_srd",
        module_id="the_grey_stone_oath",
        character_id="ranger",
    )
    service = GameService()
    with db_session() as db:
        room = service.repo.get_room(db, room_id)
        assert room is not None
        ruleset, pack = service._resolve_room_ruleset(db, room)
        context = service.context_service.build(
            db, room, "action", "", ruleset=ruleset, pack=pack
        )
        assert context["world"]["npcs"]
        assert "knowledge" in context["world"]["npcs"][0]


def test_npc_talk_raises_trust_and_only_returns_allowed_knowledge() -> None:
    room_id = _create_room(
        slot="coc",
        ruleset_id="coc7e",
        content_pack_id="core_coc7e",
        module_id="the_thirteenth_bell",
        character_id="reporter",
    )
    service = GameService()

    # DICE_SEED=7 时 d100 掷出 42；把说服抬到 95，确保两次交涉都成功。
    with db_session() as db:
        room_character = service.repo.get_room_character(db, room_id)
        assert room_character is not None
        sheet = active_sheet(room_character)
        sheet["skills"] = dict(sheet.get("skills") or {})
        sheet["skills"]["persuade"] = 95
        service.repo.update_character(db, room_character, sheet)

    first = _run_tool(
        service, room_id, "npc_talk", {"npc_id": "sexton", "approach": "persuade"}
    )
    assert first["ok"] is True
    payload = first["result"]
    assert payload["check"]["state"] == "success"
    assert payload["trust_before"] == 0
    assert payload["trust_after"] == 1
    assert payload["refused"] is False
    assert payload["new_knowledge"] == ["钟楼最后一次维修是三十年前"]
    assert payload["has_secret"] is True
    assert "secret" not in payload

    second = _run_tool(
        service, room_id, "npc_talk", {"npc_id": "sexton", "approach": "persuade"}
    )
    assert second["ok"] is True
    assert second["result"]["trust_after"] == 2
    assert second["result"]["new_knowledge"] == ["第十三声只在没有月亮的夜里出现"]

    view = service.get_session(room_id)
    assert view.state["npc_trust"]["sexton"] == 2
    events = service.get_events(room_id)
    assert len([event for event in events if event["type"] == "npc.talk"]) == 2


def test_npc_talk_without_approach_uses_best_social_skill() -> None:
    """不指定 approach 时按角色卡最高社交技能选，不再默认 persuade。"""
    room_id = _create_room(
        slot="coc",
        ruleset_id="coc7e",
        content_pack_id="core_coc7e",
        module_id="the_thirteenth_bell",
        character_id="reporter",
    )
    service = GameService()
    result = _run_tool(service, room_id, "npc_talk", {"npc_id": "sexton"})
    assert result["ok"] is True
    payload = result["result"]
    assert payload["auto_selected"] is True
    assert payload["requested_approach"] == ""
    assert payload["approach"] == "bargain"
    assert payload["skill"] == "fast_talk"
    # 记者带 fast_talk=50，说明自动选择用的是卡面值而不是默认 30。
    assert payload["check"]["skill"] == "fast_talk"
    assert payload["check"]["target"] == 50


def test_npc_talk_is_not_exposed_to_other_rulesets() -> None:
    room_id = _create_room(
        slot="dnd",
        ruleset_id="dnd5e_srd",
        content_pack_id="core_dnd5e_srd",
        module_id="the_grey_stone_oath",
        character_id="ranger",
    )
    service = GameService()
    result = _run_tool(
        service, room_id, "npc_talk", {"npc_id": "any", "approach": "persuade"}
    )
    assert result["ok"] is False
    assert "不允许" in result["error"]


def test_trust_decay_requires_content_policy() -> None:
    room_id = _create_room(
        slot="coc",
        ruleset_id="coc7e",
        content_pack_id="core_coc7e",
        module_id="the_thirteenth_bell",
        character_id="reporter",
    )
    service = GameService()
    with db_session() as db:
        room = service.repo.get_room(db, room_id)
        state = dict(room.state_json or {})
        state["npc_trust"] = {"sexton": 2}
        state["npc_trust_last"] = {"sexton": 0}
        state["world_clock_min"] = 999
        fired = service._process_npc_trust_decay(db, room, state)
    assert fired == []
    assert state["npc_trust"]["sexton"] == 2


def test_npc_talk_on_ai_companion_returns_companion_boundary() -> None:
    room_id = _create_room(
        slot="coc",
        ruleset_id="coc7e",
        content_pack_id="core_coc7e",
        module_id="the_sleepless_castle",
        character_id="william_harper",
    )
    RoomService().add_ai_member(
        room_id,
        _profile("coc")["id"],
        character={"source": "pregen", "id": "mara_voss"},
    )
    service = GameService()
    result = _run_tool(
        service,
        room_id,
        "npc_talk",
        {"npc_id": "mara_voss", "approach": "persuade"},
    )
    assert result["ok"] is True, result
    payload = result["result"]
    assert payload["companion"] is True
    assert payload["is_ai_companion"] is True
    assert "玛拉" in payload["npc_name"]
    assert payload["check"]["kind"] == "companion"
    assert payload["check"]["state"] == "auto"
    assert payload["new_knowledge"] == []
    assert payload["allowed_knowledge"] == []
    assert payload["trust_before"] == 0
    assert payload["trust_after"] == 0
    assert "不是模组 NPC" in payload["note"]
    view = service.get_session(room_id)
    assert not (view.state.get("npc_trust") or {}).get("mara_voss")
    # 真正不存在的 NPC 仍然拒绝。
    missing = _run_tool(
        service, room_id, "npc_talk", {"npc_id": "not_exists", "approach": "persuade"}
    )
    assert missing["ok"] is False
    assert "NPC 不存在" in missing["error"]
