"""AI 提议采纳/跳过确认属于系统消息，不混入 AI 发言计数。"""

from __future__ import annotations

from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService


def test_ai_accept_confirmation_is_not_counted_as_ai_speech() -> None:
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
    RoomService().add_ai_member(
        room_id,
        profile["id"],
        character={"source": "pregen", "id": "ada_morrow"},
    )
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    from app.infrastructure.db.session import db_session

    with db_session() as session:
        ai_member = next(
            item for item in service.repo.list_members(session, room_id) if item.is_ai
        )
        ai_id = ai_member.id
    result = service.ai_player_action(room_id, profile["id"], member_id=ai_id)
    assert result["status"] == "proposed"
    service.accept_ai_proposal(room_id, profile["id"], result["proposal_id"])
    events = service.get_events(room_id)
    confirmations = [
        event
        for event in events
        if event["type"] == "room.chat"
        and str((event.get("payload") or {}).get("text") or "").startswith("✅ 房主采纳")
    ]
    assert confirmations
    assert confirmations[-1]["payload"].get("ai") is False
    assert confirmations[-1]["payload"].get("system") is True
