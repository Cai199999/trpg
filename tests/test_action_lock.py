import pytest

from app.application.game_service import GameService, _room_action_lock
from app.domain.errors import GameError


def test_same_room_action_is_rejected_while_previous_is_running() -> None:
    service = GameService()
    created = service.create_session()
    service.start(created.session_id)

    lock = _room_action_lock(created.session_id)
    lock.acquire()
    try:
        with pytest.raises(GameError) as exc:
            service.act(created.session_id, "我调查房间")
        assert exc.value.code == "ACTION_IN_PROGRESS"
        assert exc.value.status_code == 409
    finally:
        lock.release()

    # 锁释放后，同一房间仍可正常行动。
    view = service.act(created.session_id, "我调查房间")
    assert view is not None
