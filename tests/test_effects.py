from typing import Any

from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.domain.effects import EffectChange, display_after
from app.infrastructure.db.session import db_session
from app.infrastructure.llm.base import LLMResult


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


def _san(service: GameService, room_id: int) -> int:
    with db_session() as db:
        room_character = service.repo.get_room_character(db, room_id)
        assert room_character is not None
        return int((room_character.state_json or {})["derived"]["san"])


def test_effect_display_uses_definition_form() -> None:
    assert (
        EffectChange(path="derived.san", op="add", value_expr="1d3").display() == "+1d3"
    )
    assert EffectChange(path="skills.spot_hidden", op="add", value=5).display() == "+5"
    assert EffectChange(path="derived.san", op="set", value=0).display() == "设为 0"
    assert "掷出 2" in display_after("san", 5, 7, rolls=[2], total=2)
    assert "实际 +0" in display_after("san", 9, 9, rolls=[3], total=3)


def test_propose_effect_applies_and_records_ledger() -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    before = _san(service, room_id)

    result = _run_tool(
        service,
        room_id,
        "propose_effect",
        {
            "source_type": "item_use",
            "source_id": "sedative",
            "idempotency_key": "sedative:first",
            "changes": [
                {
                    "path": "derived.san",
                    "op": "add",
                    "value_expr": "1d3",
                    "reason": "镇静剂",
                }
            ],
        },
    )

    assert result["ok"] is True
    payload = result["result"]
    assert payload["verdict"]["status"] == "accepted"
    assert payload["applied"]
    applied = payload["applied"][0]
    assert applied["display_before"] == "+1d3"
    assert applied["field"] == "san"
    assert applied["before"] == before
    assert applied["after"] >= before
    assert applied["after"] == before + applied["total"]

    after = _san(service, room_id)
    assert after == applied["after"]

    events = service.get_events(room_id)
    types = [event["type"] for event in events]
    assert "effect.proposed" in types
    assert "effect.applied" in types
    assert "state.changed" in types

    # 幂等：同一 key 再调用不重复应用。
    again = _run_tool(
        service,
        room_id,
        "propose_effect",
        {
            "idempotency_key": "sedative:first",
            "changes": [{"path": "san", "op": "add", "value": 5}],
        },
    )
    assert again["ok"] is True
    assert again["result"]["verdict"].get("idempotent") is True
    assert _san(service, room_id) == after


def test_ai_narrative_is_marked_non_canon() -> None:
    service = GameService()
    created = service.create_session()
    service.start(created.session_id)
    service.act(created.session_id, "我四处看看")

    events = service.get_events(created.session_id)
    narratives = [event for event in events if event["type"] == "narrative.completed"]
    assert narratives
    assert narratives[-1]["canon"] is False
    assert narratives[-1]["payload"].get("proposed") is True


class EffectLLM:
    def respond(self, context: dict) -> LLMResult:
        if context.get("phase") == "start":
            return LLMResult(narration="钟楼的门虚掩着。")
        if context.get("phase") == "plan":
            return LLMResult(
                narration="",
                tool_calls=[
                    {
                        "tool": "propose_effect",
                        "args": {
                            "source_type": "item_use",
                            "source_id": "sedative",
                            "changes": [
                                {
                                    "path": "derived.san",
                                    "op": "add",
                                    "value_expr": "1d3",
                                }
                            ],
                        },
                    }
                ],
            )
        return LLMResult(narration="凉意沿着喉咙滑下去，你的呼吸慢了下来。")


def test_action_snapshot_archives_effect_chain() -> None:
    room_id, profile = _coc_room()
    service = GameService(llm=EffectLLM())
    service.start(room_id, profile_id=profile["id"])
    service.act(room_id, "我使用镇静剂", profile_id=profile["id"])

    snapshots = service.list_turn_snapshots(room_id, profile["id"])
    action = next(
        item for item in snapshots if item["payload"].get("entry_kind") == "action"
    )
    chain = action["payload"]["effect_chain"]
    assert chain
    assert chain[0]["tool"] == "propose_effect"
    assert chain[0]["proposal"]["changes"][0]["display"] == "+1d3"
    assert chain[0]["verdict"]["status"] in {"accepted", "rejected"}
