from sqlalchemy import select

from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.infrastructure.db.models import Room, SecretThread
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session
from app.infrastructure.llm.base import LLMResult


class SecretThreadLLM:
    def respond(self, context: dict) -> LLMResult:
        if context.get("phase") == "plan":
            return LLMResult(
                narration="",
                tool_calls=[
                    {
                        "tool": "open_secret_thread",
                        "args": {
                            "reason": "你听见有人叫出了你暗线里的名字",
                            "options": ["承认", "隐瞒", "撒谎"],
                            "suggested": "隐瞒",
                            "deadline_node_id": "kn_01",
                        },
                    }
                ],
            )
        return LLMResult(narration="你听见一个不该出现的名字，周围忽然安静下来。")


def _room_with_secret() -> tuple[int, int]:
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
    with db_session() as session:
        room = session.get(Room, room_id)
        member = GameRepository().get_member_by_profile(session, room_id, profile["id"])
        room_character = GameRepository().get_room_character_for_member(
            session, room.id, member.id
        )
        sheet = dict(room_character.state_json or {})
        sheet["secret_line"] = "我其实是被派来偷灯塔的。"
        room_character.state_json = sheet
    return room_id, profile["id"]


def test_secret_thread_is_private_and_returns_compact_resolution() -> None:
    room_id, profile_id = _room_with_secret()
    service = GameService(llm=SecretThreadLLM())
    service.start(room_id, profile_id=profile_id)

    view = service.act(room_id, "我继续听", profile_id=profile_id)
    assert view.secret_thread is not None
    assert view.secret_thread["suggested"] == "隐瞒"
    assert view.secret_thread["options"] == ["承认", "隐瞒", "撒谎"]
    # 暗线原文不在公开状态/消息里。
    assert all(
        "我其实是被派来偷灯塔的" not in message.text for message in view.messages
    )

    view = service.reply_secret_thread(
        room_id, profile_id, view.secret_thread["id"], "隐瞒"
    )
    assert view.secret_thread is None

    events = service.get_events(room_id)
    resolved = [event for event in events if event["type"] == "secret.thread.resolved"]
    assert resolved
    resolution = resolved[-1]["payload"]
    assert resolution["public_safe_summary"]
    assert "我其实是被派来偷灯塔的" not in resolution["public_safe_summary"]


def test_secret_thread_uses_default_when_deadline_is_reached() -> None:
    room_id, profile_id = _room_with_secret()
    service = GameService(llm=SecretThreadLLM())
    service.start(room_id, profile_id=profile_id)
    view = service.act(room_id, "我继续听", profile_id=profile_id)
    assert view.secret_thread

    with db_session() as session:
        room = session.get(Room, room_id)
        service.tools.secret_threads.check_deadlines(
            session,
            room,
            "kn_02",
            "kn_03",
            room.run_sheet_json,
        )

    view = service.get_session(room_id, profile_id=profile_id)
    assert view.secret_thread is None
    with db_session() as session:
        thread = session.scalar(select_secret_thread(room_id))
        assert thread is not None
        assert thread.status == "defaulted"
        assert thread.resolution_json["choice"] == "隐瞒"


def select_secret_thread(room_id: int):
    return select(SecretThread).where(SecretThread.room_id == room_id)
