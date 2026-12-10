import json

from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.application.world_change_audit import extract_world_changes
from app.infrastructure.db.models import Room
from app.infrastructure.db.session import db_session


def test_extract_world_changes_filters_empty_and_caps() -> None:
    def call_model(messages: list[dict[str, str]]) -> str:
        return json.dumps(
            {
                "changes": [
                    {"kind": "window", "description": "窗户被打开。"},
                    {"kind": "door", "description": ""},
                    {"kind": "item", "description": "钥匙被拿走。"},
                    {"kind": "light", "description": "灯被移动到走廊。"},
                    {"kind": "time", "description": "时间过了十分钟。"},
                ]
            },
            ensure_ascii=False,
        )

    changes = extract_world_changes(
        call_model,
        action="我推开窗户",
        narration="窗户被推开，风灌进来。",
    )
    assert len(changes) == 3
    assert changes[0]["description"] == "窗户被打开。"


def test_world_change_audit_is_persisted_after_narration() -> None:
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
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    service.world_change_audit.extract = lambda **kwargs: [
        {
            "kind": "window",
            "description": "走廊尽头的窗户被打开。",
            "zone_id": "tower_stairs",
            "npc_id": "",
            "persistent": True,
        }
    ]
    service.act(room_id, "我调查钟楼门上的抓痕", profile_id=profile["id"])

    events = service.get_events(room_id)
    assert any(
        event["type"] == "world.change"
        and event["payload"].get("description") == "走廊尽头的窗户被打开。"
        for event in events
    )
    with db_session() as session:
        room = session.get(Room, room_id)
        assert room is not None
        assert (room.state_json or {}).get("world_changes")
