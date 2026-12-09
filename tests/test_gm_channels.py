import copy
from sqlalchemy import select

from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.infrastructure.db.models import Profile, Room, RoomMember
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session
from app.infrastructure.llm.base import LLMResult


class GmMessageLLM:
    def respond(self, context: dict) -> LLMResult:
        if context.get("phase") == "plan":
            return LLMResult(
                narration="",
                tool_calls=[
                    {
                        "tool": "send_gm_message",
                        "args": {
                            "text": "只有你知道：地下室的门是从里面锁上的。",
                            "secret": True,
                        },
                    }
                ],
            )
        return LLMResult(narration="你把这句话压低了声音。")


def _profiles() -> dict[str, dict]:
    return {item["slot"]: item for item in ProfileService().ensure_profiles()}


def _second_profile() -> int:
    with db_session() as session:
        user = GameRepository().get_or_create_demo_user(session)
        profile = session.scalar(
            select(Profile).where(Profile.user_id == user.id, Profile.slot == "test2")
        )
        if profile is None:
            profile = Profile(
                user_id=user.id,
                slot="test2",
                family="custom",
                display_name="玩家二",
            )
            session.add(profile)
            session.flush()
        return profile.id


def _setup_room(dm_mode: bool = False) -> tuple[int, int, int]:
    profiles = _profiles()
    host = profiles["custom"]
    second = {"id": _second_profile()}
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=host["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            story_source="generated",
            tags=["urban_legend", "investigation", "dark"],
            character={"source": "pregen", "id": "reporter"},
            dm_mode=dm_mode,
        )
    )
    from app.infrastructure.content.loader import ContentPackLoader

    second_sheet = copy.deepcopy(
        ContentPackLoader().get("custom_lighthouse").pregens["reporter"].sheet
    )
    second_sheet["name"] = "第二名调查员"
    RoomService().join_room(
        room_id,
        second["id"],
        {"source": "inline", "sheet": second_sheet},
    )
    if not dm_mode:
        RoomService().set_ready(room_id, second["id"], True)
    return room_id, host["id"], second["id"]


def test_ai_gm_message_is_isolated_per_player() -> None:
    room_id, host_profile, second_profile = _setup_room(dm_mode=False)
    service = GameService(llm=GmMessageLLM())
    service.start(room_id, profile_id=host_profile)

    host_view = service.act(room_id, "我检查门锁", profile_id=host_profile)
    assert any(message.kind == "gm" for message in host_view.messages)
    assert any(
        "地下室的门是从里面锁上的" in message.text for message in host_view.messages
    )

    second_view = service.get_session(room_id, profile_id=second_profile)
    assert all(
        "地下室的门是从里面锁上的" not in message.text
        for message in second_view.messages
    )
    assert all(message.kind != "gm" for message in second_view.messages)

    trace = service.get_agent_trace(room_id, host_profile)
    assert any(
        item["type"] == "agent.tool_call"
        and item["payload"]["tool"] == "send_gm_message"
        for item in trace
    )


def test_human_gm_channel_and_player_consent_reveal() -> None:
    room_id, host_profile, second_profile = _setup_room(dm_mode=True)
    service = GameService()
    RoomService().set_room_character(
        room_id, second_profile, {"source": "pregen", "id": "reporter"}
    )
    with db_session() as session:
        member = session.scalar(select_member(room_id, second_profile))
        service.decide_member_character(room_id, host_profile, member.id, approve=True)
        RoomService().set_ready(room_id, second_profile, True)
    service.start(room_id, profile_id=host_profile)

    service.send_gm_message(
        room_id,
        host_profile,
        second_profile,
        "你的角色知道一条别人不知道的线索。",
    )
    second_view = service.get_session(room_id, profile_id=second_profile)
    assert any("别人不知道的线索" in message.text for message in second_view.messages)

    gm_items = service.list_gm_channels(room_id, host_profile)
    assert any(item["type"] == "gm.message" for item in gm_items)

    with db_session() as session:
        room = session.get(Room, room_id)
        member = session.scalar(select_member(room_id, second_profile))
        room_character = GameRepository().get_room_character_for_member(
            session, room.id, member.id
        )
        assert room_character is not None
        sheet = dict(room_character.state_json or {})
        sheet["secret_line"] = "我其实是被派来偷灯塔的。"
        room_character.state_json = sheet

    view = service.share_secret(room_id, second_profile)
    host_view = service.get_session(room_id, profile_id=host_profile)
    assert any(
        "我其实是被派来偷灯塔的" in message.text for message in host_view.messages
    )
    assert view.state


def select_member(room_id: int, profile_id: int):
    from sqlalchemy import select

    return select(RoomMember).where(
        RoomMember.room_id == room_id, RoomMember.profile_id == profile_id
    )
