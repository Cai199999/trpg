"""自定义平台声明式最小版：属性 + 骰子表达式 + 检定公式 + 状态效果配置化 E2E。"""

from __future__ import annotations

import copy

from app.domain.rulesets.dice import DiceRng
from app.domain.rulesets.models import CheckRequest, Effect
from app.rulesets.custom_d100.declarative import DeclarativeRuleSet


def _alternate_config() -> dict:
    return {
        "display_name": "测试声明式 d20",
        "version": "3.0",
        "character_schema_version": "3.0",
        "check": {
            "dice": "1d20",
            "default_skill": "probe",
            "default_skill_target": 10,
            "default_dc": 10,
            "difficulty_tiers": {"regular": 1.0, "hard": 0.5},
            "target_formula": "10 + bonus",
            "success_formula": "roll >= target",
            "critical_formula": "roll == 20",
            "fumble_formula": "roll == 1",
            "detail_template": "声明式 d20：{roll} vs {target}，{outcome}",
        },
        "attributes": [
            {"id": "str", "label": "STR 力量", "default": 8},
            {"id": "dex", "label": "DEX 敏捷", "default": 12},
        ],
        "resources": [
            {
                "id": "hp",
                "label": "HP",
                "max_field": "max_hp",
                "initial": 10,
                "max_initial": 10,
                "minimum": 0,
            }
        ],
        "effects": {
            "field_aliases": {"hit_points": "hp"},
            "delta_formula": "current + delta * 2",
            "set_formula": "set_value",
        },
    }


def test_declarative_engine_behavior_comes_from_config() -> None:
    engine = DeclarativeRuleSet(_alternate_config())
    actor = engine.initial_character()
    assert actor["attributes"] == {"str": 8, "dex": 12}
    assert actor["hp"] == 10 and actor["max_hp"] == 10

    validation = engine.validate_character(actor)
    assert validation.ok is True

    expected_roll = DiceRng(7).roll("1d20").total
    result = engine.resolve_check(
        CheckRequest(
            kind="skill",
            target_key="probe",
            extra={"bonus": 2},
        ),
        actor,
        DiceRng(7),
    )
    assert result.payload["roll"] == expected_roll
    assert result.payload["target"] == 12
    assert result.success is (expected_roll >= 12)
    assert result.detail.startswith("声明式 d20：")
    if expected_roll == 20:
        assert result.degree == "critical"
    elif expected_roll == 1:
        assert result.degree == "fumble"
    else:
        assert result.degree == ("success" if result.success else "failure")

    applied = engine.apply_effects(
        actor,
        [Effect(kind="delta", target="hit_points", value=-2)],
    )
    assert not applied.rejected
    # delta_formula = current + delta * 2：10 + (-2)*2 = 6
    assert applied.actor["hp"] == 6
    assert applied.applied[0].meta == {"before": 10, "after": 6}

    panel = engine.build_panel(applied.actor, state={})
    assert panel.template == "custom_d100.declarative.v1"
    assert [field.id for field in panel.sections[0].fields] == ["hp"]
    assert {field.id for field in panel.sections[1].fields} == {"str", "dex"}
    resource_tool = next(
        spec for spec in engine.tool_specs() if spec.name == "update_character"
    )
    assert resource_tool.parameters["properties"]["field"]["enum"] == ["hp"]


def test_declarative_ruleset_v3_room_e2e_check_and_effect() -> None:
    from app.application.game_service import GameService
    from app.application.profile_service import ProfileService
    from app.application.room_service import RoomCreateSpec, RoomService
    from app.infrastructure.db.session import db_session

    profile = next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "custom"
    )
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="custom_d100",
            ruleset_version="3.0",
            content_pack_id="custom_lighthouse",
            module_id="lighthouse_30",
            character={"source": "pregen", "id": "reporter"},
        )
    )
    service = GameService()
    view = service.start(room_id, profile_id=profile["id"])
    assert view.ruleset["version"] == "3.0"
    assert view.ruleset["engine_key"] == "custom_d100_declarative"
    assert view.character_panel["template"] == "custom_d100.declarative.v1"
    hp_before = int(view.character.hp)

    def run_tool(tool: str, args: dict) -> dict:
        with db_session() as db:
            room = service.repo.get_room(db, room_id)
            assert room is not None
            member = service.repo.get_member(db, room.id)
            assert member is not None
            ruleset, pack = service._resolve_room_ruleset(db, room)
            ctx = service._tool_context(db, room, member, ruleset, pack)
            return service.tools.execute(ctx, tool, args)

    check = run_tool(
        "check_skill",
        {"skill": "investigation", "dc": 50},
    )
    assert check["ok"] is True
    result = check["result"]
    assert result["ruleset_version"] == "3.0"
    assert result["roll"] >= 1
    assert result["success"] is (result["roll"] <= result["target"] and result["roll"] <= result["dc"])
    assert any(
        event["type"] == "check.resolved"
        and (event.get("payload") or {}).get("ruleset_version") == "3.0"
        for event in service.get_events(room_id)
    )

    effect = run_tool(
        "update_character",
        {"field": "hp", "delta": -3},
    )
    assert effect["ok"] is True
    after = service.get_session(room_id)
    assert int(after.character.hp) == hp_before - 3
    assert any(
        event["type"] == "state.changed"
        and (event.get("payload") or {}).get("field") == "hp"
        and int((event.get("payload") or {}).get("after", -1)) == hp_before - 3
        for event in service.get_events(room_id)
    )

    # 回合推进：同一 resolve_node SPI 推进节点并写回 resolved_nodes。
    node_id = str(after.state.get("current_node_id") or "")
    resolved = run_tool(
        "resolve_node", {"node_id": node_id, "outcome": "success"}
    )
    assert resolved["ok"] is True
    advanced = service.get_session(room_id)
    assert str(advanced.state.get("current_node_id") or "") != node_id
    assert node_id in [
        str(item) for item in (advanced.state.get("resolved_nodes") or [])
    ]
