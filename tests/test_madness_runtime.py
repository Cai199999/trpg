from typing import Any

import pytest

from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.infrastructure.db.session import db_session
from app.rulesets.custom_d100.common import active_sheet


class _ScriptedRng:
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
            module_id="the_sleepless_castle",
            character={"source": "pregen", "id": "william_harper"},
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


def _set_world_clock(service: GameService, session_id: int, clock: int) -> None:
    with db_session() as db:
        room = service.repo.get_room(db, session_id)
        state = dict(room.state_json or {})
        state["world_clock_min"] = int(clock)
        service.repo.update_state(db, room, state)


def _events(service: GameService, session_id: int) -> list[dict]:
    with db_session() as db:
        return service.repo.list_events(db, session_id)


def test_temporary_bout_expires_with_world_clock() -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    checked = _run_tool(
        service,
        room_id,
        "coc_sanity_check",
        {"kind": "sanity", "success_loss": 6, "failure_loss": 6},
    )
    assert checked["ok"] is True
    temporary = checked["result"]["madness"]["temporary"]
    assert temporary["expires_world_clock_min"] == temporary["duration_min"]
    sheet = _sheet(service, room_id)
    assert any("临时疯狂" in item for item in sheet["conditions"])
    assert "temporary_insanity" in (
        service.get_session(room_id, profile_id=profile["id"]).state.get("flags")
        or []
    )

    _set_world_clock(service, room_id, int(temporary["expires_world_clock_min"]) - 1)
    service.get_session(room_id, profile_id=profile["id"])
    sheet = _sheet(service, room_id)
    assert "temporary" in (sheet.get("madness") or {})
    assert any("临时疯狂" in item for item in sheet["conditions"])

    _set_world_clock(service, room_id, int(temporary["expires_world_clock_min"]))
    view = service.get_session(room_id, profile_id=profile["id"])
    sheet = _sheet(service, room_id)
    assert "temporary" not in (sheet.get("madness") or {})
    assert not any("临时疯狂" in item for item in sheet["conditions"])
    flags = view.state.get("flags") or []
    assert "temporary_insanity" not in flags
    assert not any(str(item).startswith("bout:") for item in flags)
    ended = [event for event in _events(service, room_id) if event["type"] == "sanity.bout_ended"]
    assert ended
    assert ended[-1]["payload"]["bout"]["id"] == temporary["id"]
    history = (sheet.get("madness") or {}).get("history") or []
    assert history[-1]["kind"] == "temporary"


def test_psychoanalysis_recovers_long_term_and_san_with_cooldown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    # 两次各损失 6 点 SAN：累计 12 超过初始 45 的 20%（9），触发长期疯狂。
    first = _run_tool(
        service,
        room_id,
        "coc_sanity_check",
        {"kind": "sanity", "success_loss": 6, "failure_loss": 6},
    )
    second = _run_tool(
        service,
        room_id,
        "coc_sanity_check",
        {"kind": "sanity", "success_loss": 6, "failure_loss": 6},
    )
    assert first["ok"] and second["ok"]
    sheet = _sheet(service, room_id)
    long_term = (sheet.get("madness") or {}).get("indefinite")
    assert long_term
    assert any("长期疯狂" in item for item in sheet["conditions"])
    san_before = int((sheet.get("derived") or {}).get("san", 0) or 0)
    assert san_before == 33

    # 精神分析 20/20 成功；SAN 恢复掷出 2。
    _script(monkeypatch, [3, 1], {"1d3": [2]})
    treated = _run_tool(service, room_id, "coc_psychoanalysis", {})
    assert treated["ok"] is True
    result = treated["result"]
    assert result["success"] is True
    assert result["recovered_long_term"] is True
    assert result["long_term"]["id"] == long_term["id"]
    assert result["san_before"] == san_before
    assert result["san_gain"] == 2
    assert result["san_after"] == san_before + 2
    sheet = _sheet(service, room_id)
    assert "indefinite" not in (sheet.get("madness") or {})
    assert not any("长期疯狂" in item for item in sheet["conditions"])
    assert int((sheet.get("derived") or {}).get("san", 0)) == san_before + 2
    assert "indefinite_insanity" not in (
        service.get_session(room_id, profile_id=profile["id"]).state.get("flags")
        or []
    )
    assert any(event["type"] == "sanity.therapy" for event in _events(service, room_id))

    # 同一世界日不能重复精神分析。
    again = _run_tool(service, room_id, "coc_psychoanalysis", {})
    assert again["ok"] is False
    assert "间隔" in again["error"]

    # 世界时钟推进 1440 分钟后，即使没有长期疯狂也可用于恢复 SAN。
    _set_world_clock(service, room_id, 1440)
    _script(monkeypatch, [3, 1], {"1d3": [1]})
    followup = _run_tool(service, room_id, "coc_psychoanalysis", {})
    assert followup["ok"] is True
    assert followup["result"]["recovered_long_term"] is False
    assert followup["result"]["san_gain"] == 1


def test_psychoanalysis_rejects_permanent_madness() -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    with db_session() as db:
        room = service.repo.get_room(db, room_id)
        member = service.repo.get_member(db, room.id)
        character = service.repo.get_room_character_for_member(
            db, room.id, member.id
        )
        sheet = active_sheet(character)
        sheet["madness"] = {**(sheet.get("madness") or {}), "permanent": True}
        sheet["conditions"] = list(sheet.get("conditions") or []) + ["永久疯狂"]
        service.repo.update_character(db, character, sheet)
    rejected = _run_tool(service, room_id, "coc_psychoanalysis", {})
    assert rejected["ok"] is False
    assert "永久疯狂" in rejected["error"]
