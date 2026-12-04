from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService


def test_custom_v2_golden_flow() -> None:
    profile = next(
        profile
        for profile in ProfileService().ensure_profiles()
        if profile["slot"] == "custom"
    )
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="custom_d100",
            ruleset_version="2.0",
            content_pack_id="custom_lighthouse",
            module_id="lighthouse_30",
            character={"source": "pregen", "id": "reporter"},
        )
    )
    service = GameService()

    view = service.get_session(room_id)
    assert view.ruleset["version"] == "2.0"
    assert view.ruleset["engine_key"] == "custom_d100_v2"

    view = service.start(room_id)
    assert "暴风雨" in view.messages[0].text

    for action in [
        "我撬开地下室铁门",
        "我调查守塔人的日志",
        "我点亮灯塔控制台",
    ]:
        view = service.act(room_id, action)

    assert view.state["current_node_id"] == "kn_04"

    view = service.act(room_id, "我下到海蚀洞查看")
    assert view.state["current_node_id"] == "kn_05"

    view = service.act(room_id, "我熄灭灯塔，放走下面的东西")
    assert view.ended is True
    assert view.state["ending_id"] == "ending_break_lens"

    # 前端骰子动画依赖结构化 payload 中的点数与四态。
    dice_messages = [message for message in view.messages if message.kind == "dice"]
    assert dice_messages
    assert all({"roll", "state"} <= set(message.payload) for message in dice_messages)

    events = service.get_events(room_id)
    assert all(event["ruleset_version"] == "2.0" for event in events)
    checks = [event["payload"] for event in events if event["type"] == "check.resolved"]
    assert checks
    assert all(check.get("ruleset_version") == "2.0" for check in checks)
    assert any(check.get("tier") == 1.0 for check in checks)
