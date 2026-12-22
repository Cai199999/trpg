import copy
from sqlalchemy import select

from app.application.context_service import ContextService
from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.infrastructure.db.models import Profile, Room
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session
from app.infrastructure.llm.base import LLMResult
from support import inline_character


class SecretLLM:
    def respond(self, context: dict) -> LLMResult:
        if context.get("phase") == "plan":
            return LLMResult(
                narration="",
                tool_calls=[
                    {
                        "tool": "open_secret_thread",
                        "args": {
                            "reason": "你听见有人喊出暗线里的名字",
                            "public_summary": "队伍在灯塔地下室",
                            "options": ["承认", "隐瞒"],
                            "deadline_node_id": "kn_01",
                        },
                    }
                ],
            )
        return LLMResult(narration="灯塔里忽然安静下来，海水声更近了。")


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


def _setup() -> tuple[int, int, int]:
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
            character=inline_character(),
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
    RoomService().set_ready(room_id, second["id"], True)
    with db_session() as session:
        room = session.get(Room, room_id)
        for profile_id, secret in (
            (host["id"], "我其实是被派来偷灯塔的。"),
            (second["id"], "我认识守塔人的女儿。"),
        ):
            member = GameRepository().get_member_by_profile(
                session, room_id, profile_id
            )
            room_character = GameRepository().get_room_character_for_member(
                session, room.id, member.id
            )
            sheet = dict(room_character.state_json or {})
            sheet["secret_line"] = secret
            room_character.state_json = sheet
    return room_id, host["id"], second["id"]


def test_secret_thread_isolated_between_players_and_contexts() -> None:
    room_id, host_profile, second_profile = _setup()
    service = GameService(llm=SecretLLM())
    service.start(room_id, profile_id=host_profile)

    host_view = service.act(room_id, "我继续听", profile_id=host_profile)
    assert host_view.secret_thread is not None
    assert all(
        "我其实是被派来偷灯塔的" not in message.text for message in host_view.messages
    )

    second_view = service.get_session(room_id, profile_id=second_profile)
    assert second_view.secret_thread is None
    assert all(
        "我其实是被派来偷灯塔的" not in message.text for message in second_view.messages
    )

    # 暗线 Agent 私聊只进入 host 的 GM 频道。
    host_events = service.get_visible_events(room_id, profile_id=host_profile)
    second_events = service.get_visible_events(room_id, profile_id=second_profile)
    assert any(event["type"] == "gm.message" for event in host_events)
    assert all(event["type"] != "gm.message" for event in second_events)

    # 解析后主 GM 只拿到紧凑摘要；另一个玩家上下文没有这段。
    service.reply_secret_thread(
        room_id, host_profile, host_view.secret_thread["id"], "隐瞒"
    )
    repo = GameRepository()
    with db_session() as session:
        room = session.get(Room, room_id)
        host_context = ContextService(repo).build(
            session, room, "action", "继续", viewer_profile_id=host_profile
        )
        second_context = ContextService(repo).build(
            session, room, "action", "继续", viewer_profile_id=second_profile
        )
    assert host_context["secret"]
    assert host_context["secret"][0]["public_safe_summary"]
    assert all(
        "我其实是被派来偷灯塔的" not in summary
        for summary in str(host_context["secret"]).split()
    )
    assert second_context["secret"] == []
    # 仅传 viewer_profile_id 时也应按查看者解析自己的角色卡，不串入他人暗线。
    assert "我其实是被派来偷灯塔的" not in str(second_context)
    assert "我认识守塔人的女儿" in str(second_context["character"])
    # 主 GM 上下文不再包含暗线私聊，只保留紧凑结果。
    assert all("暗线" not in message["text"] for message in host_context["messages"])
    assert all("暗线" not in message["text"] for message in second_context["messages"])
