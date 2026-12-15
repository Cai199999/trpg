from fastapi.testclient import TestClient

from app.application.story_generator_service import StoryGeneratorService
from app.infrastructure.content.loader import ContentPackLoader


def _coc_profile(client: TestClient) -> dict:
    return next(
        item
        for item in client.get("/api/v1/me/profiles").json()["items"]
        if item["slot"] == "coc"
    )


def test_coc_room_character_form_has_story_hooks(client: TestClient) -> None:
    profile = _coc_profile(client)
    created = client.post(
        "/api/v1/rooms",
        json={
            "profile_id": profile["id"],
            "ruleset_id": "coc7e",
            "content_pack_id": "core_coc7e",
            "module_id": "the_sleepless_castle",
            "character": {"source": "pregen", "id": "william_harper"},
        },
    ).json()
    form = client.get(
        f"/api/v1/rooms/{created['session_id']}/character-form",
        params={"profile_id": profile["id"]},
    ).json()
    paths = {
        field["path"]
        for section in form["form"]["sections"]
        for field in section["fields"]
    }
    assert {
        "key_connections",
        "important_person",
        "meaningful_place",
        "precious_item",
    } <= paths


def test_presets_have_story_hooks() -> None:
    pack = ContentPackLoader().get("core_coc7e", "1.0.0")
    for pregen_id in ("william_harper", "ada_morrow", "lucas_fenn", "mara_voss"):
        sheet = pack.pregens[pregen_id].sheet
        assert sheet.get("important_person")
        assert sheet.get("meaningful_place")
        assert sheet.get("precious_item")


def test_generated_story_premise_includes_character_hooks() -> None:
    generated = StoryGeneratorService().generate(
        ruleset_id="coc7e",
        ruleset_version="1.0",
        character_schema_version="1.0",
        tags=["cosmic_horror", "dark", "investigation"],
        difficulty="standard",
        duration_min=30,
        character={
            "name": "测试调查员",
            "important_person": "失踪的妹妹",
            "meaningful_place": "旧灯塔",
            "precious_item": "父亲的怀表",
        },
        seed=5,
    )
    premise = generated["premise"]
    assert "失踪的妹妹" in premise
    assert "旧灯塔" in premise
    assert "父亲的怀表" in premise
    person_hook = next(
        item
        for item in generated["hook_events"]
        if item["field"] == "important_person"
    )
    assert person_hook["san_loss"] == "1"
    assert person_hook["npc_id"] == "informant"
    assert any(ending["id"] == "ending_bond" for ending in generated["endings"])


def test_character_panel_shows_story_hooks(client: TestClient) -> None:
    profile = _coc_profile(client)
    created = client.post(
        "/api/v1/rooms",
        json={
            "profile_id": profile["id"],
            "ruleset_id": "coc7e",
            "content_pack_id": "core_coc7e",
            "module_id": "the_sleepless_castle",
            "character": {"source": "pregen", "id": "william_harper"},
        },
    ).json()
    panel = client.get(
        f"/api/v1/rooms/{created['session_id']}",
        params={"profile_id": profile["id"]},
    ).json()["character_panel"]
    section_ids = [section["id"] for section in panel["sections"]]
    assert "character_hooks" in section_ids


def _preset_ctx():
    from app.application.game_service import GameService
    from app.application.profile_service import ProfileService
    from app.application.room_service import RoomCreateSpec, RoomService
    from app.infrastructure.db.session import db_session

    profile = next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "coc"
    )
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="coc7e",
            content_pack_id="core_coc7e",
            module_id="the_sleepless_castle",
            character={"source": "pregen", "id": "william_harper"},
        )
    )
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    db = db_session()
    session = db.__enter__()
    room = service.repo.get_room(session, room_id)
    member = service.repo.get_member(session, room.id)
    ruleset, pack = service._resolve_room_ruleset(session, room)
    ctx = service._tool_context(session, room, member, ruleset, pack)
    return service, ctx, db


def test_node_resolution_triggers_character_hook_event() -> None:
    service, ctx, db = _preset_ctx()
    try:
        state = dict(ctx.room.state_json or {})
        hooks = service.tools._trigger_hook_events(ctx, "kn_04", state)
    finally:
        db.__exit__(None, None, None)
    assert any(item["field"] == "important_person" for item in hooks)
    assert any(item["field"] == "precious_item" for item in hooks)


def test_hook_event_applies_sanity_consequence() -> None:
    service, ctx, db = _preset_ctx()
    try:
        before = int(
            (ctx.room_character.state_json or {}).get("derived", {}).get("san", 0)
        )
        state = dict(ctx.room.state_json or {})
        hooks = service.tools._trigger_hook_events(ctx, "kn_04", state)
        after = int(
            (ctx.room_character.state_json or {}).get("derived", {}).get("san", 0)
        )
    finally:
        db.__exit__(None, None, None)
    san_events = [
        item["consequences"]["san"]
        for item in hooks
        if item.get("consequences", {}).get("san")
    ]
    assert san_events
    assert sum(item["loss"] for item in san_events) == before - after


def test_hook_event_can_shift_npc_trust() -> None:
    service, ctx, db = _preset_ctx()
    try:
        state = dict(ctx.room.state_json or {})
        hooks = service.tools._trigger_hook_events(ctx, "kn_05", state)
    finally:
        db.__exit__(None, None, None)
    trust = state.get("npc_trust") or {}
    assert trust.get("mrs_vale") == 1
    assert any(
        item["consequences"].get("npc_trust", {}).get("npc_id") == "mrs_vale"
        for item in hooks
    )


def test_hook_sanity_loss_can_trigger_bout() -> None:
    import copy

    service, ctx, db = _preset_ctx()
    try:
        ctx.run_sheet = copy.deepcopy(ctx.run_sheet)
        ctx.run_sheet["hook_events"] = [
            {
                "id": "test_hook_bout",
                "node_id": "kn_04",
                "field": "important_person",
                "san_loss": "5",
            }
        ]
        state = dict(ctx.room.state_json or {})
        hooks = service.tools._trigger_hook_events(ctx, "kn_04", state)
    finally:
        db.__exit__(None, None, None)
    assert "temporary_insanity" in (state.get("flags") or [])
    assert hooks[0]["consequences"]["madness"].get("temporary")


def test_condition_matches_npc_trust() -> None:
    from app.domain.story_graph import condition_matches

    state = {"npc_trust": {"mrs_vale": 2}}
    assert condition_matches("trust:mrs_vale>=2", state)
    assert condition_matches("trust:mrs_vale", state)
    assert not condition_matches("trust:mrs_vale>2", state)
    assert not condition_matches("trust:mrs_vale<2", state)
    assert not condition_matches("trust:mrs_vale", {})


def test_hook_uses_trust_specific_text() -> None:
    service, ctx, db = _preset_ctx()
    try:
        state = dict(ctx.room.state_json or {})
        state["npc_trust"] = {"mrs_vale": 1}
        hooks = service.tools._trigger_hook_events(ctx, "kn_05", state)
    finally:
        db.__exit__(None, None, None)
    bonds = next(item for item in hooks if item["id"] == "hook_bonds")
    # 钩子自身 +1 后达到 2，应选择更高信任层文本。
    assert "没有再看钟楼" in bonds["text"]
    assert "{value}" not in bonds["text"]


def test_trust_can_unlock_preset_ending() -> None:
    from app.domain.story_graph import select_ending

    pack = ContentPackLoader().get("core_coc7e", "1.0.0")
    run_sheet = pack.module("the_sleepless_castle").data
    ending = select_ending(
        run_sheet,
        {
            "flags": ["knows_william_source"],
            "npc_trust": {"mrs_vale": 2},
            "resolved_nodes": [],
            "failed_nodes": [],
            "clues": [],
            "node_outcomes": {},
        },
        "success",
        "请维尔太太和我们一起合作",
    )
    assert ending and ending["id"] == "ending_vale"


def test_trust_can_unlock_generated_ally_ending() -> None:
    from app.domain.story_graph import select_ending

    generated = StoryGeneratorService().generate(
        ruleset_id="coc7e",
        ruleset_version="1.0",
        character_schema_version="1.0",
        tags=["cosmic_horror", "dark", "investigation"],
        difficulty="standard",
        duration_min=30,
        seed=7,
    )
    ending = select_ending(
        generated,
        {
            "flags": [],
            "npc_trust": {"informant": 2},
            "resolved_nodes": [],
            "failed_nodes": [],
            "clues": [],
            "node_outcomes": {},
        },
        "success",
        "我们一起合作",
    )
    assert ending and ending["id"] == "ending_ally"


def test_hook_event_schedules_followup() -> None:
    service, ctx, db = _preset_ctx()
    try:
        state = dict(ctx.room.state_json or {})
        service.tools._trigger_hook_events(ctx, "kn_04", state)
    finally:
        db.__exit__(None, None, None)
    pending = {item["event_id"]: item for item in state.get("hook_pending") or []}
    assert "hook_ada_recording" in pending
    assert pending["hook_ada_recording"]["due_turn"] >= 3
    assert pending["hook_ada_recording"]["flags"] == ["hook_person_in_danger"]


def test_trust_revision_breaks_world_clock_tie() -> None:
    from app.application.game_service import GameService

    service = GameService()
    scene = {
        "npc_trust": {"mrs_vale": 2},
        "npc_trust_last": {"mrs_vale": 20},
        "npc_trust_rev": {"mrs_vale": 5},
        "flags": [],
    }
    shared = {
        "npc_trust": {"mrs_vale": 1},
        "npc_trust_last": {"mrs_vale": 20},
        "npc_trust_rev": {"mrs_vale": 4},
        "flags": [],
    }
    assert service._sync_shared_npc_trust(scene, shared) is False
    shared["npc_trust_rev"]["mrs_vale"] = 6
    assert service._sync_shared_npc_trust(scene, shared) is True
    assert scene["npc_trust"]["mrs_vale"] == 1
    assert scene["npc_trust_rev"]["mrs_vale"] == 6


def test_trust_revision_breaks_world_clock_tie_in_merge() -> None:
    from app.application.game_service import GameService

    service = GameService()
    shared = {
        "npc_trust": {"mrs_vale": 1},
        "npc_trust_last": {"mrs_vale": 20},
        "npc_trust_rev": {"mrs_vale": 4},
        "flags": [],
        "scene_states": {
            "solo:1": {
                "state": {
                    "npc_trust": {"mrs_vale": 2},
                    "npc_trust_last": {"mrs_vale": 20},
                    "npc_trust_rev": {"mrs_vale": 5},
                    "flags": [],
                }
            }
        },
        "scene_membership": {"1": "solo:1"},
    }
    merged = service._merge_solo_scene(shared, 1)
    assert merged["npc_trust"]["mrs_vale"] == 2
    assert merged["npc_trust_rev"]["mrs_vale"] == 5


def test_critical_failure_can_trigger_betrayal(monkeypatch) -> None:
    service, ctx, db = _preset_ctx()
    try:
        state = dict(ctx.room.state_json or {})
        state["npc_trust"] = {"mrs_vale": 2}
        ctx.state = state
        monkeypatch.setattr(
            service.tools,
            "_handle_check",
            lambda ctx, args: {"state": "critical_failure"},
        )
        payload = service.tools._handle_npc_talk(
            ctx, {"npc_id": "mrs_vale", "approach": "intimidate"}
        )
        state = dict(ctx.room.state_json or {})
    finally:
        db.__exit__(None, None, None)
    assert payload["betrayal_triggered"] is True
    assert payload["trust_after"] == 0
    assert "npc_betrayed:mrs_vale" in (state.get("flags") or [])


def test_trust_zero_can_trigger_betrayal() -> None:
    import copy

    service, ctx, db = _preset_ctx()
    try:
        run_sheet = copy.deepcopy(ctx.room.run_sheet_json)
        run_sheet["npc_trust_policy"]["betrayal"]["on_trust_zero"] = True
        ctx.room.run_sheet_json = run_sheet
        state = dict(ctx.room.state_json or {})
        state["npc_trust"] = {"mrs_vale": 1}
        state["npc_trust_last"] = {"mrs_vale": 0}
        state["world_clock_min"] = 20
        service._process_npc_trust_decay(ctx.session, ctx.room, state)
    finally:
        db.__exit__(None, None, None)
    assert "npc_betrayed:mrs_vale" in (state.get("flags") or [])


def test_npc_repair_apologize_clears_betrayal() -> None:
    service, ctx, db = _preset_ctx()
    try:
        state = dict(ctx.room.state_json or {})
        state["npc_trust"] = {"mrs_vale": 1}
        state["flags"] = ["npc_betrayed:mrs_vale"]
        ctx.state = state
        payload = service.tools._handle_npc_repair(
            ctx, {"npc_id": "mrs_vale", "approach": "apologize"}
        )
        state = dict(ctx.room.state_json or {})
    finally:
        db.__exit__(None, None, None)
    assert payload["trust_after"] == 2
    assert payload["repaired"] is True
    assert "npc_betrayed:mrs_vale" not in (state.get("flags") or [])


def test_npc_repair_compensate_consumes_item() -> None:
    service, ctx, db = _preset_ctx()
    try:
        granted = service.tools._handle_grant_item(
            ctx,
            {
                "item_type": "session_item",
                "target_container": "personal",
                "recipient_profile_id": ctx.member.profile_id,
                "name": "赔礼",
                "uses": 1,
            },
        )
        item_id = granted["item"]["id"]
        state = dict(ctx.room.state_json or {})
        state["npc_trust"] = {"mrs_vale": 1}
        state["flags"] = ["npc_betrayed:mrs_vale"]
        ctx.state = state
        payload = service.tools._handle_npc_repair(
            ctx,
            {
                "npc_id": "mrs_vale",
                "approach": "compensate",
                "item_id": item_id,
            },
        )
        item = service.repo.get_item(ctx.session, ctx.room.id, item_id)
    finally:
        db.__exit__(None, None, None)
    assert payload["trust_after"] == 3
    assert item.status == "consumed"


def test_high_trust_grants_bonus_die(monkeypatch) -> None:
    service, ctx, db = _preset_ctx()
    captured: dict = {}

    def fake_check(ctx, args):
        captured.update(args)
        return {"state": "success"}

    try:
        state = dict(ctx.room.state_json or {})
        state["npc_trust"] = {"mrs_vale": 3}
        ctx.state = state
        monkeypatch.setattr(service.tools, "_handle_check", fake_check)
        payload = service.tools._handle_npc_talk(
            ctx, {"npc_id": "mrs_vale", "approach": "persuade"}
        )
    finally:
        db.__exit__(None, None, None)
    assert captured.get("bonus_dice") == 1
    assert payload["check_modifier"] == {"bonus_dice": 1}


def test_low_trust_applies_penalty_die(monkeypatch) -> None:
    service, ctx, db = _preset_ctx()
    captured: dict = {}

    def fake_check(ctx, args):
        captured.update(args)
        return {"state": "failure"}

    try:
        state = dict(ctx.room.state_json or {})
        state["npc_trust"] = {"mrs_vale": 0}
        ctx.state = state
        monkeypatch.setattr(service.tools, "_handle_check", fake_check)
        service.tools._handle_npc_talk(
            ctx, {"npc_id": "mrs_vale", "approach": "persuade"}
        )
    finally:
        db.__exit__(None, None, None)
    assert captured.get("penalty_dice") == 1


def test_behavior_flags_include_npc_id_and_clear_on_change() -> None:
    service, ctx, db = _preset_ctx()
    try:
        npc = next(
            item
            for item in ctx.run_sheet.get("npcs") or []
            if item.get("id") == "mrs_vale"
        )
        state = dict(ctx.room.state_json or {})
        service.tools._apply_npc_behavior(
            ctx, npc, 3, scene_state=state
        )
        assert "npc_ally" in state["flags"]
        assert "npc_ally:mrs_vale" in state["flags"]
        service.tools._apply_npc_behavior(
            ctx, npc, 0, scene_state=state
        )
    finally:
        db.__exit__(None, None, None)
    assert "npc_ally:mrs_vale" not in state["flags"]
    assert "npc_hostile:mrs_vale" in state["flags"]


def test_behavior_flag_can_unlock_preset_ending() -> None:
    from app.domain.story_graph import select_ending

    pack = ContentPackLoader().get("core_coc7e", "1.0.0")
    run_sheet = pack.module("the_sleepless_castle").data
    ending = select_ending(
        run_sheet,
        {
            "flags": ["knows_william_source", "npc_ally:mrs_vale"],
            "resolved_nodes": [],
            "failed_nodes": [],
            "clues": [],
            "node_outcomes": {},
        },
        "success",
        "我们和维尔太太并肩完成仪式",
    )
    assert ending and ending["id"] == "ending_vale_ally"


def test_npc_event_fires_by_world_clock_and_trust() -> None:
    service, ctx, db = _preset_ctx()
    try:
        state = dict(ctx.room.state_json or {})
        state["world_clock_min"] = 10
        state["npc_trust"] = {"mrs_vale": 3}
        fired = service._process_npc_events(ctx.session, ctx.room, state)
        again = service._process_npc_events(ctx.session, ctx.room, state)
    finally:
        db.__exit__(None, None, None)
    assert [item["id"] for item in fired] == ["vale_ally_warning"]
    assert again == []
    assert "vale_helped" in (state.get("flags") or [])


def test_npc_event_moves_npc_without_duplicate_tower_key() -> None:
    service, ctx, db = _preset_ctx()
    try:
        state = dict(ctx.room.state_json or {})
        state["world_clock_min"] = 10
        state["npc_trust"] = {"mrs_vale": 3}
        fired = service._process_npc_events(
            ctx.session,
            ctx.room,
            state,
            member=ctx.member,
            actor_character=ctx.room_character,
        )
    finally:
        db.__exit__(None, None, None)
    event = fired[0]
    assert event["npc_position"] == "tower_room"
    assert "tower_room" in state["visible_zones"]
    # 钥匙由维尔太太自己保管；玛拉只是偶尔巡夜的仆人，不持有钥匙串。
    assert event["granted_item"] is None
    assert "维尔太太" in event["text"] and "钥匙" in event["text"]
    assert "玛拉" in event["text"]


def test_npc_event_requires_trust_threshold() -> None:
    service, ctx, db = _preset_ctx()
    try:
        state = dict(ctx.room.state_json or {})
        state["world_clock_min"] = 10
        state["npc_trust"] = {"mrs_vale": 2}
        fired = service._process_npc_events(ctx.session, ctx.room, state)
    finally:
        db.__exit__(None, None, None)
    assert fired == []


def test_map_renders_npc_token_in_revealed_zone() -> None:
    service, ctx, db = _preset_ctx()
    try:
        state = dict(ctx.room.state_json or {})
        state["npc_positions"] = {"mrs_vale": "tower_room"}
        state["visible_zones"] = ["tower_room"]
        ctx.room.state_json = state
        view = service._build_view(
            ctx.session, ctx.room, profile_id=ctx.member.profile_id
        )
        npc_tokens = [token for token in view.map.tokens if token.kind == "npc"]
        zone = next(item for item in view.map.zones if item.id == "tower_room")
    finally:
        db.__exit__(None, None, None)
    assert [token.name for token in npc_tokens] == ["维尔太太"]
    assert npc_tokens[0].position == "tower_room"
    assert npc_tokens[0].avatar_url == "/static/images/avatar-housekeeper.svg"
    player_tokens = [token for token in view.map.tokens if token.kind == "player"]
    assert player_tokens[0].avatar_url == "/static/images/avatar-detective.svg"
    assert zone.visible is True


def test_map_shows_all_player_avatars() -> None:
    service, ctx, db = _preset_ctx()
    try:
        members = [
            {
                "member_id": 1,
                "profile_id": 101,
                "display_name": "甲",
                "character_name": "威廉·哈珀",
                "character_avatar": "/static/images/avatar-detective.svg",
                "is_gm": False,
            },
            {
                "member_id": 2,
                "profile_id": 102,
                "display_name": "乙",
                "character_name": "艾达·莫罗",
                "character_avatar": "/static/images/avatar-medic.svg",
                "is_gm": False,
            },
        ]
        view = service.repo.build_view(
            ctx.session,
            ctx.room,
            actor_character=ctx.room_character,
            members=members,
            viewer_profile_id=101,
        )
        players = [token for token in view.map.tokens if token.kind == "player"]
    finally:
        db.__exit__(None, None, None)
    assert [token.name for token in players] == ["威廉·哈珀", "艾达·莫罗"]
    assert players[1].avatar_url == "/static/images/avatar-medic.svg"


def test_map_fog_is_per_player() -> None:
    service, ctx, db = _preset_ctx()
    try:
        state = dict(ctx.room.state_json or {})
        state["player_visible_zones"] = {
            "101": ["cellar"],
            "102": ["mirror_gallery"],
        }
        ctx.room.state_json = state
        members = [
            {
                "member_id": 1,
                "profile_id": 101,
                "display_name": "甲",
                "character_name": "威廉·哈珀",
                "character_avatar": "/static/images/avatar-detective.svg",
                "is_gm": False,
            },
            {
                "member_id": 2,
                "profile_id": 102,
                "display_name": "乙",
                "character_name": "艾达·莫罗",
                "character_avatar": "/static/images/avatar-medic.svg",
                "is_gm": False,
            },
        ]
        first = service.repo.build_view(
            ctx.session,
            ctx.room,
            actor_character=ctx.room_character,
            members=members,
            viewer_profile_id=101,
        )
        second = service.repo.build_view(
            ctx.session,
            ctx.room,
            actor_character=ctx.room_character,
            members=members,
            viewer_profile_id=102,
        )
        first_zones = {zone.id: zone.visible for zone in first.map.zones}
        second_zones = {zone.id: zone.visible for zone in second.map.zones}
    finally:
        db.__exit__(None, None, None)
    assert first_zones["cellar"] is True
    assert first_zones["mirror_gallery"] is False
    assert second_zones["mirror_gallery"] is True
    assert second_zones["cellar"] is False


def test_refresh_room_content_views_backfills_npc_avatar() -> None:
    from app.application.game_service import refresh_room_content_views
    from app.infrastructure.db.session import db_session

    service, ctx, db = _preset_ctx()
    try:
        run_sheet = dict(ctx.room.run_sheet_json or {})
        run_sheet["npcs"] = [
            {key: value for key, value in npc.items() if key != "avatar"}
            if isinstance(npc, dict)
            else npc
            for npc in run_sheet.get("npcs") or []
        ]
        ctx.room.run_sheet_json = run_sheet
        room_id = ctx.room.id
    finally:
        db.__exit__(None, None, None)
    refresh_room_content_views()
    with db_session() as session:
        room = service.repo.get_room(session, room_id)
        npc = next(
            item
            for item in (room.run_sheet_json or {}).get("npcs") or []
            if item.get("id") == "mrs_vale"
        )
    assert npc["avatar"] == "/static/images/avatar-housekeeper.svg"


def test_hp_damage_sets_major_wound_and_downed() -> None:
    from app.rulesets.custom_d100.common import active_sheet

    service, ctx, db = _preset_ctx()
    try:
        service.tools._handle_effect(ctx, {"field": "hp", "delta": -20})
        sheet = active_sheet(ctx.room_character)
    finally:
        db.__exit__(None, None, None)
    assert "重伤" in sheet["conditions"]
    assert "濒死" in sheet["conditions"]


def test_death_save_stabilizes_and_fails(monkeypatch) -> None:
    from app.rulesets.custom_d100.common import active_sheet

    service, ctx, db = _preset_ctx()
    try:
        service.tools._handle_effect(ctx, {"field": "hp", "delta": -20})
        monkeypatch.setattr(
            service.tools, "_handle_check", lambda ctx, args: {"state": "success"}
        )
        stable = service.tools._handle_coc_death_save(ctx, {})
        monkeypatch.setattr(
            service.tools,
            "_handle_check",
            lambda ctx, args: {"state": "failure"},
        )
        # 重新进入濒死再测失败分支。
        sheet = active_sheet(ctx.room_character)
        sheet["conditions"] = [item for item in sheet["conditions"] if item != "濒死"]
        sheet["conditions"].append("濒死")
        service.repo.update_character(ctx.session, ctx.room_character, sheet)
        dead = service.tools._handle_coc_death_save(ctx, {})
    finally:
        db.__exit__(None, None, None)
    assert stable["success"] is True
    assert stable["lifecycle_status"] == "stable"
    assert dead["success"] is False
    assert dead["lifecycle_status"] == "dead"
    assert "死亡" in dead["conditions"]


def test_npc_context_exposes_behavior() -> None:
    from app.application.context_service import ContextService
    from app.infrastructure.db.repository import GameRepository

    pack = ContentPackLoader().get("core_coc7e", "1.0.0")
    run_sheet = pack.module("the_sleepless_castle").data
    npcs = ContextService(GameRepository())._npcs_for_context(
        run_sheet, {"mrs_vale": 3}, "coc7e"
    )
    assert npcs[0]["behavior"] == "ally"
    assert "维尔太太" in npcs[0]["behavior_text"]


def test_solo_talk_writes_trust_through_to_main(monkeypatch) -> None:
    service, ctx, db = _preset_ctx()
    try:
        shared = dict(ctx.room.state_json or {})
        scene = {"npc_trust": {"mrs_vale": 0}, "npc_trust_last": {}, "flags": []}
        ctx.scene_id = "solo:test"
        ctx.state = scene
        ctx.shared_state = shared
        monkeypatch.setattr(
            service.tools, "_handle_check", lambda ctx, args: {"state": "success"}
        )
        payload = service.tools._handle_npc_talk(ctx, {"npc_id": "mrs_vale"})
        main = dict(ctx.room.state_json or {})
    finally:
        db.__exit__(None, None, None)
    assert payload["trust_after"] == 1
    assert main["npc_trust"]["mrs_vale"] == 1
    assert main["npc_trust_last"]["mrs_vale"] == 0


def test_solo_abandon_writes_betrayal_through_to_main() -> None:
    service, ctx, db = _preset_ctx()
    try:
        shared = dict(ctx.room.state_json or {})
        shared["npc_trust"] = {"mrs_vale": 2}
        scene = {
            "npc_trust": {"mrs_vale": 2},
            "npc_trust_last": {"mrs_vale": 0},
            "flags": [],
        }
        ctx.scene_id = "solo:test"
        ctx.state = scene
        ctx.shared_state = shared
        service.tools._handle_hook_action(
            ctx, {"event_id": "hook_bonds", "approach": "abandon"}
        )
        main = dict(ctx.room.state_json or {})
    finally:
        db.__exit__(None, None, None)
    assert main["npc_trust"]["mrs_vale"] == 0
    assert "npc_betrayed:mrs_vale" in (main.get("flags") or [])


def test_solo_repair_clears_betrayal_in_main(monkeypatch) -> None:
    service, ctx, db = _preset_ctx()
    try:
        shared = dict(ctx.room.state_json or {})
        shared["npc_trust"] = {"mrs_vale": 1}
        shared["flags"] = ["npc_betrayed:mrs_vale"]
        scene = {
            "npc_trust": {"mrs_vale": 1},
            "npc_trust_last": {"mrs_vale": 0},
            "flags": ["npc_betrayed:mrs_vale"],
        }
        ctx.scene_id = "solo:test"
        ctx.state = scene
        ctx.shared_state = shared
        monkeypatch.setattr(
            service.tools, "_handle_check", lambda ctx, args: {"state": "success"}
        )
        payload = service.tools._handle_npc_talk(ctx, {"npc_id": "mrs_vale"})
        main = dict(ctx.room.state_json or {})
    finally:
        db.__exit__(None, None, None)
    assert payload["repaired"] is True
    assert "npc_betrayed:mrs_vale" not in (main.get("flags") or [])


def test_solo_merge_keeps_newer_npc_trust() -> None:
    from app.application.game_service import GameService

    service = GameService()
    shared = {
        "npc_trust": {"mrs_vale": 0},
        "npc_trust_last": {"mrs_vale": 0},
        "flags": ["npc_betrayed:mrs_vale"],
        "scene_states": {
            "solo:1": {
                "state": {
                    "npc_trust": {"mrs_vale": 2},
                    "npc_trust_last": {"mrs_vale": 10},
                    "flags": [],
                }
            }
        },
        "scene_membership": {"1": "solo:1"},
    }
    merged = service._merge_solo_scene(shared, 1)
    assert merged["npc_trust"]["mrs_vale"] == 2
    assert merged["npc_trust_last"]["mrs_vale"] == 10
    assert "npc_betrayed:mrs_vale" not in (merged.get("flags") or [])


def test_solo_merge_does_not_overwrite_newer_shared_trust() -> None:
    from app.application.game_service import GameService

    service = GameService()
    shared = {
        "npc_trust": {"mrs_vale": 3},
        "npc_trust_last": {"mrs_vale": 20},
        "flags": [],
        "scene_states": {
            "solo:1": {
                "state": {
                    "npc_trust": {"mrs_vale": 1},
                    "npc_trust_last": {"mrs_vale": 10},
                    "flags": [],
                }
            }
        },
        "scene_membership": {"1": "solo:1"},
    }
    merged = service._merge_solo_scene(shared, 1)
    assert merged["npc_trust"]["mrs_vale"] == 3


def test_solo_view_syncs_shared_trust_decay() -> None:
    from app.application.game_service import GameService

    service = GameService()
    scene = {
        "npc_trust": {"mrs_vale": 2},
        "npc_trust_last": {"mrs_vale": 0},
        "flags": ["npc_betrayed:mrs_vale"],
    }
    shared = {
        "npc_trust": {"mrs_vale": 1},
        "npc_trust_last": {"mrs_vale": 20},
        "flags": [],
    }
    assert service._sync_shared_npc_trust(scene, shared) is True
    assert scene["npc_trust"]["mrs_vale"] == 1
    assert scene["npc_trust_last"]["mrs_vale"] == 20
    assert "npc_betrayed:mrs_vale" not in scene["flags"]


def test_solo_view_keeps_newer_scene_trust() -> None:
    from app.application.game_service import GameService

    service = GameService()
    scene = {
        "npc_trust": {"mrs_vale": 2},
        "npc_trust_last": {"mrs_vale": 20},
        "flags": [],
    }
    shared = {
        "npc_trust": {"mrs_vale": 3},
        "npc_trust_last": {"mrs_vale": 10},
        "flags": [],
    }
    assert service._sync_shared_npc_trust(scene, shared) is False
    assert scene["npc_trust"]["mrs_vale"] == 2


def test_npc_trust_decays_by_world_clock() -> None:
    service, ctx, db = _preset_ctx()
    try:
        state = dict(ctx.room.state_json or {})
        state["npc_trust"] = {"mrs_vale": 2}
        state["npc_trust_last"] = {"mrs_vale": 0}
        state["world_clock_min"] = 20
        fired = service._process_npc_trust_decay(ctx.session, ctx.room, state)
    finally:
        db.__exit__(None, None, None)
    assert fired and fired[0]["trust_after"] == 1
    assert state["npc_trust"]["mrs_vale"] == 1


def test_abandoning_npc_hook_betrays_trust() -> None:
    service, ctx, db = _preset_ctx()
    try:
        state = dict(ctx.room.state_json or {})
        state["npc_trust"] = {"mrs_vale": 2}
        ctx.state = state
        payload = service.tools._handle_hook_action(
            ctx, {"event_id": "hook_bonds", "approach": "abandon"}
        )
        state = dict(ctx.room.state_json or {})
    finally:
        db.__exit__(None, None, None)
    assert payload["status"] == "abandoned"
    assert state["npc_trust"]["mrs_vale"] == 0
    assert "npc_betrayed:mrs_vale" in (state.get("flags") or [])


def test_betrayed_npc_withholds_knowledge_until_repaired(monkeypatch) -> None:
    service, ctx, db = _preset_ctx()
    try:
        state = dict(ctx.room.state_json or {})
        state["flags"] = ["npc_betrayed:mrs_vale"]
        state["npc_trust"] = {"mrs_vale": 0}
        ctx.state = state
        monkeypatch.setattr(
            service.tools, "_handle_check", lambda ctx, args: {"state": "success"}
        )
        payload = service.tools._handle_npc_talk(ctx, {"npc_id": "mrs_vale"})
    finally:
        db.__exit__(None, None, None)
    assert payload["betrayed"] is True
    assert payload["withheld"] is True
    assert payload["refused"] is True
    assert payload["allowed_knowledge"] == []


def test_npc_talk_repairs_betrayal_at_threshold(monkeypatch) -> None:
    service, ctx, db = _preset_ctx()
    try:
        state = dict(ctx.room.state_json or {})
        state["flags"] = ["npc_betrayed:mrs_vale"]
        state["npc_trust"] = {"mrs_vale": 1}
        ctx.state = state
        monkeypatch.setattr(
            service.tools, "_handle_check", lambda ctx, args: {"state": "success"}
        )
        payload = service.tools._handle_npc_talk(ctx, {"npc_id": "mrs_vale"})
        state = dict(ctx.room.state_json or {})
    finally:
        db.__exit__(None, None, None)
    assert payload["repaired"] is True
    assert payload["withheld"] is False
    assert payload["allowed_knowledge"]
    assert "npc_betrayed:mrs_vale" not in (state.get("flags") or [])


def test_context_exposes_only_triggered_hooks() -> None:
    from app.application.context_service import ContextService

    service, ctx, db = _preset_ctx()
    try:
        state = dict(ctx.room.state_json or {})
        assert (
            ContextService._triggered_hooks_for_context(
                ctx.run_sheet, ctx.room_character, state
            )
            == []
        )
        service.tools._trigger_hook_events(ctx, "kn_04", state)
        hooks = ContextService._triggered_hooks_for_context(
            ctx.run_sheet, ctx.room_character, state
        )
    finally:
        db.__exit__(None, None, None)
    ids = {item["id"] for item in hooks}
    assert ids == {"hook_ada_recording", "hook_watch"}


def test_hook_followup_due_by_world_clock() -> None:
    service, ctx, db = _preset_ctx()
    try:
        state = dict(ctx.room.state_json or {})
        state["world_clock_min"] = 0
        service.tools._trigger_hook_events(ctx, "kn_04", state)
        watch = next(
            item
            for item in state.get("hook_pending") or []
            if item["event_id"] == "hook_watch"
        )
        assert watch["due_world_clock_min"] == 2
        assert watch["due_turn"] is None

        state["world_clock_min"] = 1
        fired = service._process_hook_followups(
            ctx.session,
            ctx.room,
            ctx.member,
            ctx.room_character,
            state,
            scene_id="main",
            visibility="table",
            turn_id="test-world-1",
        )
        assert fired == []
        assert any(
            item["event_id"] == "hook_watch"
            for item in state.get("hook_pending") or []
        )

        state["world_clock_min"] = 2
        fired = service._process_hook_followups(
            ctx.session,
            ctx.room,
            ctx.member,
            ctx.room_character,
            state,
            scene_id="main",
            visibility="table",
            turn_id="test-world-2",
        )
    finally:
        db.__exit__(None, None, None)
    assert [item["event_id"] for item in fired] == ["hook_watch"]
    assert (
        state.get("hook_status", {}).get("hook_watch") == "escalated"
    )


def test_character_panel_shows_hook_status() -> None:
    from app.rulesets.custom_d100.common import active_sheet

    service, ctx, db = _preset_ctx()
    try:
        state = dict(ctx.room.state_json or {})
        service.tools._trigger_hook_events(ctx, "kn_04", state)
        panel = ctx.ruleset.build_panel(
            active_sheet(ctx.room_character), state=state, viewer="player"
        )
        section = next(
            item for item in panel.sections if item.id == "character_hook_status"
        )
        values = [field.value for field in section.fields]
    finally:
        db.__exit__(None, None, None)
    assert any("艾达·莫罗" in value and "已触发" in value for value in values)


def test_hook_action_records_rescue() -> None:
    service, ctx, db = _preset_ctx()
    try:
        payload = service.tools._handle_hook_action(
            ctx,
            {"event_id": "hook_ada_recording", "approach": "rescue"},
        )
        state = dict(ctx.room.state_json or {})
    finally:
        db.__exit__(None, None, None)
    assert payload["status"] == "rescued"
    assert "hook_rescued:important_person" in (state.get("flags") or [])
    assert state["hook_status"]["hook_ada_recording"] == "rescued"


def test_hook_followup_fires_after_turns() -> None:
    service, ctx, db = _preset_ctx()
    try:
        state = dict(ctx.room.state_json or {})
        service.tools._trigger_hook_events(ctx, "kn_04", state)
        before = int(
            (ctx.room_character.state_json or {}).get("derived", {}).get("san", 0)
        )
        state["turn_count"] = max(
            int(item.get("due_turn") or 0)
            for item in state.get("hook_pending") or []
        )
        fired = service._process_hook_followups(
            ctx.session,
            ctx.room,
            ctx.member,
            ctx.room_character,
            state,
            scene_id="main",
            visibility="table",
            turn_id="test-followup",
        )
        after = int(
            (ctx.room_character.state_json or {}).get("derived", {}).get("san", 0)
        )
    finally:
        db.__exit__(None, None, None)
    assert fired
    assert after < before
    assert "hook_person_in_danger" in (state.get("flags") or [])
    pending = state.get("hook_pending") or []
    assert all(item["event_id"] != "hook_ada_recording" for item in pending)
    # 怀表钩子改为按世界时钟到期，不在回合制结算里触发。
    assert any(item["event_id"] == "hook_watch" for item in pending)


def test_hook_flag_can_gate_preset_ending() -> None:
    from app.domain.story_graph import select_ending

    pack = ContentPackLoader().get("core_coc7e", "1.0.0")
    run_sheet = pack.module("the_sleepless_castle").data
    ending = select_ending(
        run_sheet,
        {
            "flags": [
                "hook_person_endangered",
                "hook_rescued:important_person",
                "knows_william_source",
            ],
            "resolved_nodes": [],
            "failed_nodes": [],
            "clues": [],
            "node_outcomes": {},
        },
        "success",
        "先救她，再回钟楼",
    )
    assert ending and ending["id"] == "ending_bond"
