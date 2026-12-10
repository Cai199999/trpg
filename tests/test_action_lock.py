import pytest

from app.application.game_service import (
    GameService,
    _acquire_db_action_lock,
    _release_db_action_lock,
    _room_action_lock,
)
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


def test_db_action_lease_rejects_second_owner() -> None:
    room_id = 999999
    owner_a = "test:owner:a"
    owner_b = "test:owner:b"
    _release_db_action_lock(room_id, owner_a)
    _release_db_action_lock(room_id, owner_b)
    assert _acquire_db_action_lock(room_id, owner_a) is True
    try:
        assert _acquire_db_action_lock(room_id, owner_b) is False
        # 同一个 owner 可以重入/续租。
        assert _acquire_db_action_lock(room_id, owner_a) is True
    finally:
        _release_db_action_lock(room_id, owner_a)
    assert _acquire_db_action_lock(room_id, owner_b) is True
    _release_db_action_lock(room_id, owner_b)
