from typing import Any

import pytest

from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.infrastructure.db.session import db_session
from app.rulesets.coc7e.checks import luck_spend_quote, pushable_check
from app.rulesets.coc7e.ruleset import CoC7eRuleSet, normalize_character


class _ScriptedRng:
    """按队列返回 d100 的十位/个位骰面，绕开随机种子。"""

    values: list[int] = []

    def __init__(self, seed: int | None = None) -> None:
        self.seed = seed

    def die(self, sides: int) -> int:
        assert sides == 10
        return self.values.pop(0)


def _script(monkeypatch: pytest.MonkeyPatch, die_values: list[int]) -> None:
    _ScriptedRng.values = list(die_values)
    monkeypatch.setattr(
        "app.application.check_service.DiceRng", _ScriptedRng
    )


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


def _prepare_sheet(
    service: GameService,
    session_id: int,
    *,
    skill: int = 40,
    luck: int = 60,
) -> None:
    with db_session() as db:
        room = service.repo.get_room(db, session_id)
        member = service.repo.get_member(db, room.id)
        character = service.repo.get_room_character_for_member(
            db, room.id, member.id
        )
        sheet = dict(character.state_json or character.snapshot_json or {})
        skills = dict(sheet.get("skills") or {})
        skills["spot_hidden"] = skill
        sheet["skills"] = skills
        sheet["luck"] = luck
        service.repo.update_character(db, character, sheet)


def _events(service: GameService, session_id: int) -> list[dict]:
    with db_session() as db:
        return service.repo.list_events(db, session_id)


def test_luck_spend_and_push_eligibility_helpers() -> None:
    quote = luck_spend_quote(
        kind="skill", roll=80, target=40, degree="failure", luck_available=60
    )
    assert quote == {
        "eligible": True,
        "cost": 40,
        "roll": 80,
        "target": 40,
        "result_degree": "regular",
        "luck_available": 60,
        "affordable": True,
    }
    assert (
        luck_spend_quote(
            kind="skill", roll=96, target=40, degree="fumble", luck_available=99
        )
        is None
    )
    assert (
        luck_spend_quote(
            kind="sanity", roll=80, target=40, degree="failure", luck_available=99
        )
        is None
    )
    assert pushable_check(kind="skill", degree="failure") is True
    assert pushable_check(kind="skill", degree="fumble") is False
    assert pushable_check(kind="characteristic", degree="failure") is False


def test_ruleset_exposes_luck_quote_and_pushable_payload() -> None:
    engine = CoC7eRuleSet()
    character = normalize_character(
        {
            "characteristics": {key: 50 for key in "str con siz dex app int pow edu".split()},
            "luck": 60,
            "skills": {"spot_hidden": 40},
            "derived": {"hp": 10, "max_hp": 10, "mp": 10, "max_mp": 10, "san": 50, "max_san": 99},
        }
    )

    class _SeqRng:
        def __init__(self) -> None:
            self.calls = 0

        def die(self, sides: int) -> int:
            value = 9 if self.calls % 2 == 0 else 1
            self.calls += 1
            return value

    from app.domain.rulesets.models import CheckRequest

    result = engine.resolve_check(
        CheckRequest(kind="skill", target_key="spot_hidden"),
        character,
        _SeqRng(),
    )
    assert result.degree == "failure"
    assert result.payload["luck_spend"]["cost"] == 40
    assert result.payload["pushable"] is True


def test_spend_luck_converts_failure_and_blocks_duplicate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    _prepare_sheet(service, room_id, skill=40, luck=60)
    # 80 = 十位 8（骰面 9）+ 个位 0（骰面 1）
    _script(monkeypatch, [9, 1])

    first = _run_tool(
        service, room_id, "coc_check", {"kind": "skill", "skill": "spot_hidden"}
    )
    assert first["ok"] is True
    assert first["result"]["success"] is False
    assert first["result"]["luck_spend"]["cost"] == 40
    assert first["result"]["pushable"] is True

    spent = _run_tool(
        service, room_id, "coc_spend_luck", {"skill": "spot_hidden"}
    )
    assert spent["ok"] is True
    assert spent["result"]["spent"] == 40
    assert spent["result"]["roll"] == 40
    assert spent["result"]["target"] == 40
    assert spent["result"]["success"] is True
    assert spent["result"]["luck_before"] == 60
    assert spent["result"]["luck_after"] == 20
    assert _sheet(service, room_id)["luck"] == 20

    again = _run_tool(
        service, room_id, "coc_spend_luck", {"skill": "spot_hidden"}
    )
    assert again["ok"] is False
    assert "已经花过幸运或推过骰" in again["error"]

    pushes = [
        event for event in _events(service, room_id) if event["type"] == "check.luck_spent"
    ]
    assert len(pushes) == 1
    assert pushes[0]["payload"]["spent"] == 40


def test_spend_luck_rejects_fumble_and_insufficient_luck(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    _prepare_sheet(service, room_id, skill=40, luck=99)
    # 100 = 十位 0（骰面 1）+ 个位 0（骰面 1）
    _script(monkeypatch, [1, 1])
    fumble = _run_tool(
        service, room_id, "coc_check", {"kind": "skill", "skill": "spot_hidden"}
    )
    assert fumble["ok"] is True
    assert fumble["result"]["degree"] == "fumble"
    assert fumble["result"]["luck_spend"] is None
    assert fumble["result"]["pushable"] is False
    rejected = _run_tool(
        service, room_id, "coc_spend_luck", {"skill": "spot_hidden"}
    )
    assert rejected["ok"] is False

    _prepare_sheet(service, room_id, skill=40, luck=10)
    _script(monkeypatch, [9, 1])
    _run_tool(
        service, room_id, "coc_check", {"kind": "skill", "skill": "spot_hidden"}
    )
    poor = _run_tool(
        service, room_id, "coc_spend_luck", {"skill": "spot_hidden"}
    )
    assert poor["ok"] is False
    assert "幸运不足" in poor["error"]


def test_push_check_rerolls_once_and_flags_severe_consequence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    _prepare_sheet(service, room_id, skill=40, luck=60)
    # 首次失败 80，推骰重掷失败 70
    _script(monkeypatch, [9, 1, 8, 1])
    failed = _run_tool(
        service, room_id, "coc_check", {"kind": "skill", "skill": "spot_hidden"}
    )
    assert failed["ok"] is True
    assert failed["result"]["pushable"] is True

    pushed = _run_tool(
        service,
        room_id,
        "coc_push_check",
        {"skill": "spot_hidden", "approach": "改从书架背面检查夹层"},
    )
    assert pushed["ok"] is True
    assert pushed["result"]["pushed"] is True
    assert pushed["result"]["success"] is False
    assert pushed["result"]["roll"] == 70
    assert pushed["result"]["consequence_required"] is True
    assert "更严重" in pushed["result"]["consequence_note"]

    again = _run_tool(
        service,
        room_id,
        "coc_push_check",
        {"skill": "spot_hidden", "approach": "再换个方法"},
    )
    assert again["ok"] is False

    # 花过幸运的检查也不能再推骰。
    _script(monkeypatch, [9, 1])
    _run_tool(
        service, room_id, "coc_check", {"kind": "skill", "skill": "spot_hidden"}
    )
    _run_tool(service, room_id, "coc_spend_luck", {"skill": "spot_hidden"})
    pushed_stale = _run_tool(
        service,
        room_id,
        "coc_push_check",
        {"skill": "spot_hidden", "approach": "继续推骰"},
    )
    assert pushed_stale["ok"] is False


def test_context_exposes_recent_failed_check_for_planning(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.application.context_service import ContextService
    from app.infrastructure.llm.openai_compat import _phase_instruction

    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    _prepare_sheet(service, room_id, skill=40, luck=60)
    _script(monkeypatch, [9, 1])
    _run_tool(
        service, room_id, "coc_check", {"kind": "skill", "skill": "spot_hidden"}
    )
    with db_session() as db:
        room = service.repo.get_room(db, room_id)
        ruleset, pack = service._resolve_room_ruleset(db, room)
        context = ContextService(service.repo).build(
            db,
            room,
            "action",
            "我决定花幸运，把刚才失败的检定改成功。",
            ruleset=ruleset,
            pack=pack,
            phase="plan",
            viewer_profile_id=profile["id"],
        )
    recent = context["recent_check"]
    assert recent["skill"] == "spot_hidden"
    assert recent["luck_spend"]["eligible"] is True
    assert recent["luck_spend"]["affordable"] is True
    assert recent["pushable"] is True
    instruction = _phase_instruction(context)
    assert "coc_spend_luck" in instruction
    assert "coc_push_check" in instruction

    _run_tool(service, room_id, "coc_spend_luck", {"skill": "spot_hidden"})
    with db_session() as db:
        room = service.repo.get_room(db, room_id)
        ruleset, pack = service._resolve_room_ruleset(db, room)
        context = ContextService(service.repo).build(
            db,
            room,
            "action",
            "下一步",
            ruleset=ruleset,
            pack=pack,
            phase="plan",
            viewer_profile_id=profile["id"],
        )
    assert context["recent_check"] == {}


def test_push_check_success_and_requires_approach(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    _prepare_sheet(service, room_id, skill=40, luck=60)
    # 首次失败 80，推骰成功 20
    _script(monkeypatch, [9, 1, 3, 1])
    _run_tool(
        service, room_id, "coc_check", {"kind": "skill", "skill": "spot_hidden"}
    )
    no_approach = _run_tool(
        service, room_id, "coc_push_check", {"skill": "spot_hidden"}
    )
    assert no_approach["ok"] is False
    pushed = _run_tool(
        service,
        room_id,
        "coc_push_check",
        {"skill": "spot_hidden", "approach": "俯身查看地板缝隙"},
    )
    assert pushed["ok"] is True
    assert pushed["result"]["success"] is True
    assert pushed["result"]["roll"] == 20
    assert pushed["result"]["consequence_required"] is False
    assert pushed["result"]["consequence_note"] == ""
