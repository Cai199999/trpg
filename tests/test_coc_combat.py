from typing import Any

import pytest

from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.domain.combat import (
    advance_turn,
    current_combatant,
    mark_defeated,
    refresh_outcome,
    start_encounter,
)
from app.infrastructure.db.session import db_session
from app.rulesets.coc7e.combat import resolve_opposed_attack


class _ScriptedRng:
    """按队列返回 d100 骰面与伤害骰，避免依赖随机种子。"""

    die_values: list[int] = []
    roll_values: dict[str, list[int]] = {}

    def __init__(self, seed: int | None = None) -> None:
        self.seed = seed

    def die(self, sides: int) -> int:
        assert sides == 10
        return self.die_values.pop(0)

    def roll(self, expr: str) -> Any:
        from app.domain.rulesets.dice import DiceRoll

        values = list(self.roll_values.get(expr) or [1])
        value = values.pop(0)
        self.roll_values[expr] = values
        return DiceRoll(expr=expr, rolls=(value,), modifier=0, total=value)


def _script(
    monkeypatch: pytest.MonkeyPatch,
    die_values: list[int],
    roll_values: dict[str, list[int]] | None = None,
) -> None:
    _ScriptedRng.die_values = list(die_values)
    _ScriptedRng.roll_values = {
        key: list(value) for key, value in (roll_values or {}).items()
    }
    monkeypatch.setattr("app.tools.registry.DiceRng", _ScriptedRng)
    monkeypatch.setattr("app.application.check_service.DiceRng", _ScriptedRng)


def _coc_room() -> tuple[int, dict]:
    profile = next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "coc"
    )
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="coc7e",
            content_pack_id="core_coc7e",
            module_id="the_thirteenth_bell",
            character={"source": "pregen", "id": "reporter"},
        )
    )
    return room_id, profile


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


def _sheet(service: GameService, session_id: int) -> dict:
    with db_session() as db:
        room = service.repo.get_room(db, session_id)
        member = service.repo.get_member(db, room.id)
        character = service.repo.get_room_character_for_member(
            db, room.id, member.id
        )
        return dict(character.state_json or character.snapshot_json or {})


def _set_sheet(
    service: GameService, session_id: int, updates: dict[str, Any]
) -> None:
    with db_session() as db:
        room = service.repo.get_room(db, session_id)
        member = service.repo.get_member(db, room.id)
        character = service.repo.get_room_character_for_member(
            db, room.id, member.id
        )
        sheet = dict(character.state_json or character.snapshot_json or {})
        sheet.update(updates)
        service.repo.update_character(db, character, sheet)


def _member_id(service: GameService, session_id: int) -> int:
    with db_session() as db:
        room = service.repo.get_room(db, session_id)
        member = service.repo.get_member(db, room.id)
        assert member is not None
        return member.id


def _events(service: GameService, session_id: int) -> list[dict]:
    with db_session() as db:
        return service.repo.list_events(db, session_id)


def _room_state(service: GameService, session_id: int) -> dict:
    with db_session() as db:
        room = service.repo.get_room(db, session_id)
        return dict(room.state_json or {})


def _combat_start_payload() -> dict[str, Any]:
    return {
        "enemies": [
            {
                "id": "thug",
                "name": "持刀暴徒",
                "hp": 12,
                "dex": 40,
                "attack_skill": 40,
                "dodge": 25,
                "damage": "1d4",
            }
        ],
        "reason": "暴徒冲进大厅",
    }


def test_generic_combat_turn_order_and_outcome() -> None:
    state = start_encounter(
        [
            {
                "id": "pc:1",
                "name": "艾达",
                "side": "party",
                "initiative": 55,
                "hp": 10,
                "max_hp": 10,
            },
            {
                "id": "enemy:thug",
                "name": "暴徒",
                "side": "foe",
                "initiative": 70,
                "hp": 8,
                "max_hp": 8,
            },
        ]
    )
    assert state["order"] == ["enemy:thug", "pc:1"]
    assert current_combatant(state)["id"] == "enemy:thug"

    first = advance_turn(state)
    assert first["current"] == "pc:1"
    assert first["round"] == 1
    second = advance_turn(state)
    assert second["current"] == "enemy:thug"
    assert second["round"] == 2

    mark_defeated(state["combatants"]["enemy:thug"])
    assert refresh_outcome(state) == "party"
    assert state["active"] is False


def test_combat_start_sets_turn_and_rejects_out_of_turn_attack(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    started = _run_tool(
        service, room_id, "coc_combat_start", _combat_start_payload()
    )
    assert started["ok"] is True
    result = started["result"]
    member_id = _member_id(service, room_id)
    assert result["active"] is True
    assert result["current_id"] == f"pc:{member_id}"
    assert result["order"] == [f"pc:{member_id}", "enemy:thug"]
    assert result["round"] == 1

    out_of_turn = _run_tool(
        service,
        room_id,
        "coc_attack",
        {"actor": "enemy:thug", "target": f"pc:{member_id}"},
    )
    assert out_of_turn["ok"] is False
    assert "现在不是" in out_of_turn["error"]


def test_attack_opposed_by_dodge_applies_damage_and_auto_enemy_turn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    started = _run_tool(
        service, room_id, "coc_combat_start", _combat_start_payload()
    )
    assert started["ok"] is True
    member_id = _member_id(service, room_id)
    # 玩家攻击 20/50 成功，暴徒闪避 80/25 失败，命中造成 1d4(3)+1d6(2)=5；
    # 随后暴徒自动攻击 80/40 失败，玩家闪避 20/27 成功，未命中。
    _script(
        monkeypatch,
        [3, 1, 9, 1, 9, 1, 3, 1],
        {"1d4": [3], "1d6": [2]},
    )
    attacked = _run_tool(
        service,
        room_id,
        "coc_attack",
        {
            "skill": "fighting_brawl",
            "damage": "1d4",
            "target": "enemy:thug",
        },
    )
    assert attacked["ok"] is True
    payload = attacked["result"]
    assert payload["hit"] is True
    assert payload["success"] is True
    assert payload["damage"] == 5
    assert payload["target_hp_before"] == 12
    assert payload["target_hp_after"] == 7
    assert len(payload["auto_actions"]) == 1
    auto = payload["auto_actions"][0]
    assert auto["auto"] is True
    assert auto["hit"] is False
    assert payload["combat"]["active"] is True
    assert payload["combat"]["round"] == 2
    assert payload["combat"]["current_id"] == f"pc:{member_id}"
    assert payload["combat"]["combatants"][1]["hp"] == 7
    persisted = _room_state(service, room_id)["combat"]
    assert persisted["active"] is True
    assert persisted["round"] == 2
    assert persisted["current_id"] == f"pc:{member_id}"
    assert persisted["combatants"]["enemy:thug"]["hp"] == 7


def test_defend_action_grants_dodge_bonus_die_and_advances_round(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    _run_tool(service, room_id, "coc_combat_start", _combat_start_payload())
    # 暴徒攻击 80/40 失败；玩家防御中闪避获得奖励骰，3 次十位/个位骰取小得到 2/27 极难成功。
    _script(monkeypatch, [9, 1, 9, 1, 3])
    ended = _run_tool(
        service,
        room_id,
        "coc_combat_end_turn",
        {"defend": True, "description": "举枪警戒"},
    )
    assert ended["ok"] is True
    payload = ended["result"]
    assert payload["defend"] is True
    auto = payload["auto_actions"][0]
    assert auto["defending_bonus_die"] is True
    assert auto["hit"] is False
    assert payload["combat"]["round"] == 2
    assert payload["combat"]["current_id"].startswith("pc:")


def test_killing_last_enemy_ends_encounter(monkeypatch: pytest.MonkeyPatch) -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    payload = _combat_start_payload()
    payload["enemies"][0]["hp"] = 3
    _run_tool(service, room_id, "coc_combat_start", payload)
    # 玩家命中造成 1d4(3)+1d6(2)=5，暴徒 HP 3→0，战斗直接结束。
    _script(monkeypatch, [3, 1, 9, 1], {"1d4": [3], "1d6": [2]})
    attacked = _run_tool(
        service,
        room_id,
        "coc_attack",
        {"skill": "fighting_brawl", "damage": "1d4", "target": "持刀暴徒"},
    )
    assert attacked["ok"] is True
    result = attacked["result"]
    assert result["hit"] is True
    assert result["target_hp_after"] == 0
    assert result["auto_actions"] == []
    assert result["combat"]["active"] is False
    assert result["combat"]["outcome"] == "party"
    assert any(event["type"] == "combat.ended" for event in _events(service, room_id))
    assert _room_state(service, room_id)["combat"]["active"] is False
    assert _room_state(service, room_id)["combat"]["outcome"] == "party"


def test_combat_end_tool_persists_inactive_state() -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    _run_tool(service, room_id, "coc_combat_start", _combat_start_payload())
    ended = _run_tool(
        service,
        room_id,
        "coc_combat_end",
        {"outcome": "fled", "reason": "玩家撤离"},
    )
    assert ended["ok"] is True
    assert ended["result"]["active"] is False
    assert ended["result"]["outcome"] == "fled"
    persisted = _room_state(service, room_id)["combat"]
    assert persisted["active"] is False
    assert persisted["outcome"] == "fled"


def test_session_view_exposes_combat_summary_for_player() -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    started = _run_tool(
        service, room_id, "coc_combat_start", _combat_start_payload()
    )
    assert started["ok"] is True
    member_id = _member_id(service, room_id)
    view = service.get_session(room_id, profile_id=profile["id"])
    combat = view.state.get("combat")
    assert isinstance(combat, dict)
    assert combat["active"] is True
    assert combat["round"] == 1
    assert combat["current_id"] == f"pc:{member_id}"
    assert combat["current_name"] == "艾琳·布莱克"
    assert {item["id"] for item in combat["combatants"]} == {
        f"pc:{member_id}",
        "enemy:thug",
    }
    assert all("data" not in item for item in combat["combatants"])
    viewer = combat["viewer"]
    assert viewer["combatant_id"] == f"pc:{member_id}"
    assert viewer["is_current"] is True
    assert viewer["hp"] == 11
    assert viewer["max_hp"] == 11
    assert viewer["conditions"] == []
    assert viewer["first_aid_used"] is False
    assert view.self_status["hp"] == 11
    assert view.self_status["max_hp"] == 11
    assert view.self_status["conditions"] == []
    assert view.self_status["first_aid_used"] is False


def test_frontend_combat_hud_assets_present() -> None:
    from pathlib import Path

    script = Path("app/static/app.js").read_text(encoding="utf-8")
    style = Path("app/static/style.css").read_text(encoding="utf-8")
    html = Path("app/static/index.html").read_text(encoding="utf-8")
    assert 'id="combat-hud"' in html
    assert "renderCombatHud" in script
    assert "combat.viewer" in script
    assert "session?.self_status" in script
    assert "进行死亡豁免" in script
    assert "防御并结束回合" in script
    assert "给自己急救" in script
    assert ".combat-hud" in style
    assert ".combatant-row" in style


def test_major_wound_con_check_and_dying_conditions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    # 玩家 CON 55 掷出 80 失败 → 重伤并昏迷；再受 5 点伤害归零 → 濒死 + 昏迷。
    _script(monkeypatch, [9, 1])
    wounded = _run_tool(service, room_id, "coc_damage", {"field": "hp", "delta": -6})
    assert wounded["ok"] is True
    sheet = _sheet(service, room_id)
    assert "重伤" in sheet["conditions"]
    assert "昏迷" in sheet["conditions"]
    assert sheet["lifecycle_status"] == "unconscious"
    assert sheet["combat"]["first_aid_used"] is False

    downed = _run_tool(service, room_id, "coc_damage", {"field": "hp", "delta": -20})
    assert downed["ok"] is True
    sheet = _sheet(service, room_id)
    assert "濒死" in sheet["conditions"]
    assert "昏迷" in sheet["conditions"]
    assert sheet["combat"]["dying"] is True
    assert sheet["lifecycle_status"] == "dying"
    assert any(
        event["type"] == "combat.major_wound"
        for event in _events(service, room_id)
    )
    assert any(event["type"] == "combat.downed" for event in _events(service, room_id))


def test_first_aid_once_per_wound_and_resets_after_new_damage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    _set_sheet(
        service,
        room_id,
        {"derived": {"hp": 5, "max_hp": 11, "mp": 12, "max_mp": 12, "san": 60, "max_san": 60}},
    )
    first = _run_tool(service, room_id, "coc_first_aid", {})
    assert first["ok"] is True
    assert first["result"]["healed"] == 1
    assert first["result"]["hp"] == 6
    again = _run_tool(service, room_id, "coc_first_aid", {})
    assert again["ok"] is False
    assert "已经急救过" in again["error"]

    _run_tool(service, room_id, "coc_damage", {"field": "hp", "delta": -1})
    after_wound = _run_tool(service, room_id, "coc_first_aid", {})
    assert after_wound["ok"] is True
    assert after_wound["result"]["healed"] == 1


def test_first_aid_stabilizes_dying_ally(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sqlalchemy import select

    from app.infrastructure.db.models import Profile
    from app.infrastructure.db.repository import GameRepository

    repo = GameRepository()
    with db_session() as db:
        user = repo.get_or_create_demo_user(db)
        ally = db.scalar(
            select(Profile).where(
                Profile.user_id == user.id,
                Profile.slot == "test_combat_ally",
            )
        )
        if ally is None:
            ally = Profile(
                user_id=user.id,
                slot="test_combat_ally",
                family="coc",
                display_name="急救队友",
                preferences_json={},
                status="active",
            )
            db.add(ally)
            db.flush()
        ally_id = ally.id
    room_id, profile = _coc_room()
    RoomService().join_room(
        room_id, ally_id, {"source": "pregen", "id": "doctor"}
    )
    RoomService().set_ready(room_id, ally_id, True)
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    # 重伤 CON 检定通过，但 HP 归零进入濒死。
    _script(monkeypatch, [3, 1])
    hurt = _run_tool(service, room_id, "coc_damage", {"field": "hp", "delta": -20})
    assert hurt["ok"] is True
    sheet = _sheet(service, room_id)
    assert "濒死" in sheet["conditions"]
    assert sheet["combat"]["dying"] is True

    def ally_tool(tool: str, args: dict[str, Any]) -> dict:
        with db_session() as db:
            room = service.repo.get_room(db, room_id)
            member = service.repo.get_member_by_profile(db, room.id, ally_id)
            ruleset, pack = service._resolve_room_ruleset(db, room)
            character = service.repo.get_room_character_for_member(
                db, room.id, member.id
            )
            ctx = service._tool_context(
                db,
                room,
                member,
                ruleset,
                pack,
                room_character=character,
            )
            return service.tools.execute(ctx, tool, args)

    # 医生急救 20/60 成功，移除濒死并标记稳定。
    _script(monkeypatch, [3, 1])
    stabilized = ally_tool("coc_first_aid", {"target": "艾琳·布莱克"})
    assert stabilized["ok"] is True
    assert stabilized["result"]["dying"] is True
    assert stabilized["result"]["stabilized"] is True
    assert stabilized["result"]["healed"] == 0
    sheet = _sheet(service, room_id)
    assert "濒死" not in sheet["conditions"]
    assert "稳定" in sheet["conditions"]
    assert sheet["lifecycle_status"] == "stable"
    assert sheet["combat"]["first_aid_used"] is True

    again = ally_tool("coc_first_aid", {"target": "艾琳·布莱克"})
    assert again["ok"] is False
    assert "已经急救过" in again["error"]


def test_rule_helper_opposed_attack_success_and_miss() -> None:
    _ScriptedRng.die_values = [3, 1, 9, 1]
    _ScriptedRng.roll_values = {"1d4": [3], "1d6": [2]}
    hit = resolve_opposed_attack(
        attacker_target=50,
        defender_target=25,
        attacker_damage="1d4",
        attacker_bonus_damage="1d6",
        attacker_label="攻击者",
        defender_label="目标",
        rng=_ScriptedRng(),
    )
    assert hit["hit"] is True
    assert hit["damage"] == 5
    assert hit["attacker_degree"] == "hard"
    assert hit["defender_degree"] == "failure"
    assert "命中" in hit["detail"]

    _ScriptedRng.die_values = [9, 1, 3, 1]
    _ScriptedRng.roll_values = {}
    miss = resolve_opposed_attack(
        attacker_target=50,
        defender_target=25,
        attacker_damage="1d4",
        rng=_ScriptedRng(),
    )
    assert miss["hit"] is False
    assert miss["damage"] == 0
    assert "未命中" in miss["detail"]
