from sqlalchemy import select

from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.infrastructure.db.models import Room
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session


def test_test_phase_room_limit_keeps_newest_ten() -> None:
    profile = next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "custom"
    )
    repo = GameRepository()
    with db_session() as session:
        repo.prune_owned_rooms(session, profile["id"], keep=0)

    service = RoomService()
    created: list[int] = []
    for index in range(11):
        created.append(
            service.create_room(
                RoomCreateSpec(
                    profile_id=profile["id"],
                    ruleset_id="custom_d100",
                    content_pack_id="custom_lighthouse",
                    module_id="lighthouse_30",
                    title=f"测试房间 {index}",
                    character={"source": "pregen", "id": "reporter"},
                )
            )
        )

    with db_session() as session:
        rooms = list(
            session.scalars(
                select(Room).where(Room.host_profile_id == profile["id"])
            ).all()
        )
    room_ids = {room.id for room in rooms}
    assert len(rooms) == 10
    assert created[0] not in room_ids
    assert created[-1] in room_ids
