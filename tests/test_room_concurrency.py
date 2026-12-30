"""房间 JSON 状态乐观并发、后台受控写入与开局长事务拆分回归。"""

from __future__ import annotations

import copy
import threading
import time

import pytest

from support import inline_character

from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.domain.errors import StaleRoomStateError
from app.infrastructure.db.models import Room
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session, db_session_depth


def _preset_room() -> int:
    profile = next(
        item
        for item in ProfileService().ensure_profiles()
        if item["slot"] == "custom"
    )
    return RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            module_id="lighthouse_30",
            character={"source": "pregen", "id": "reporter"},
        )
    )


def _generated_room() -> tuple[int, dict]:
    profile = next(
        item
        for item in ProfileService().ensure_profiles()
        if item["slot"] == "custom"
    )
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            story_source="generated",
            tags=["urban_legend", "investigation", "dark"],
            adventure="海边的雾夜灯塔附近连续有人失踪，调查者需要在潮水涨满前查清真相",
            character=inline_character(),
            time_target_min=30,
        )
    )
    return room_id, profile


def test_stale_state_snapshot_merges_only_its_changed_fields() -> None:
    """旧快照写入不得覆盖并发提交；不同字段按受控 patch 合并。"""
    room_id = _preset_room()
    repo = GameRepository()
    with db_session() as session_a:
        room_a = session_a.get(Room, room_id)
        assert room_a is not None
        state_a = copy.deepcopy(room_a.state_json or {})
        # writer B 在 session_a 持有旧快照期间提交了另一个字段。
        with db_session() as session_b:
            room_b = session_b.get(Room, room_id)
            assert room_b is not None
            state_b = copy.deepcopy(room_b.state_json or {})
            state_b["field_b"] = "from_b"
            repo.update_state(session_b, room_b, state_b)
        state_a["field_a"] = "from_a"
        repo.update_state(session_a, room_a, state_a)
    with db_session() as session:
        room = session.get(Room, room_id)
        assert room is not None
        state = dict(room.state_json or {})
        assert state["field_a"] == "from_a"
        assert state["field_b"] == "from_b"
        assert int(room.state_version or 0) >= 2


def test_stale_snapshot_same_field_conflict_is_rejected() -> None:
    """同一字段被并发修改时显式报冲突，不静默覆盖新值。"""
    room_id = _preset_room()
    repo = GameRepository()
    with db_session() as session_a:
        room_a = session_a.get(Room, room_id)
        assert room_a is not None
        state_a = copy.deepcopy(room_a.state_json or {})
        with db_session() as session_b:
            room_b = session_b.get(Room, room_id)
            assert room_b is not None
            state_b = copy.deepcopy(room_b.state_json or {})
            state_b["shared_field"] = "newer"
            repo.update_state(session_b, room_b, state_b)
        state_a["shared_field"] = "stale"
        with pytest.raises(StaleRoomStateError) as exc_info:
            repo.update_state(session_a, room_a, state_a)
        assert "shared_field" in exc_info.value.keys
    with db_session() as session:
        room = session.get(Room, room_id)
        assert room is not None
        assert (room.state_json or {})["shared_field"] == "newer"


def test_two_writers_patch_state_concurrently_keep_both_fields() -> None:
    """两个并发写者经行锁 patch 写不同字段，双方修改都保留且版本递增。"""
    room_id = _preset_room()
    repo = GameRepository()
    with db_session() as session:
        room = session.get(Room, room_id)
        assert room is not None
        initial_version = int(room.state_version or 0)
    barrier = threading.Barrier(2)
    errors: list[BaseException] = []

    def writer(key: str) -> None:
        try:
            barrier.wait(timeout=5)
            with db_session() as session:
                repo.patch_state(session, room_id, {key: key})
        except BaseException as exc:  # pragma: no cover - 失败时暴露给断言
            errors.append(exc)

    threads = [
        threading.Thread(target=writer, args=("writer_one",)),
        threading.Thread(target=writer, args=("writer_two",)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    assert all(not thread.is_alive() for thread in threads)
    assert errors == []
    with db_session() as session:
        room = session.get(Room, room_id)
        assert room is not None
        state = dict(room.state_json or {})
        assert state["writer_one"] == "writer_one"
        assert state["writer_two"] == "writer_two"
        assert int(room.state_version or 0) == initial_version + 2


def test_start_generation_runs_outside_transaction_and_keeps_concurrent_patch(
    monkeypatch,
) -> None:
    """开局正式故事生成不得占用数据库事务/行锁，写回时保留生成期间的并发修改。"""
    room_id, profile = _generated_room()
    service = GameService()
    original = service.story_generator.generate
    entered = threading.Event()
    release = threading.Event()
    depths: list[int] = []

    def fake_generate(**kwargs):
        depths.append(db_session_depth())
        entered.set()
        assert release.wait(5.0)
        return original(**kwargs)

    monkeypatch.setattr(service.story_generator, "generate", fake_generate)
    errors: list[BaseException] = []
    views: list[object] = []

    def run_start() -> None:
        try:
            views.append(service.start(room_id, profile_id=profile["id"]))
        except BaseException as exc:  # pragma: no cover - 失败时暴露给断言
            errors.append(exc)

    thread = threading.Thread(target=run_start)
    thread.start()
    try:
        assert entered.wait(5.0)
        # 生成 LLM 执行时开局线程没有打开任何数据库事务。
        assert depths == [0]
        # 生成期间另一写者可以立即行锁写入该房间，不被长事务阻塞。
        started = time.perf_counter()
        with db_session() as session:
            room = session.get(Room, room_id, with_for_update=True)
            assert room is not None
            state = copy.deepcopy(room.state_json or {})
            state["title_fallback"] = "并发探针"
            GameRepository().update_state(session, room, state)
        assert time.perf_counter() - started < 2.0
    finally:
        release.set()
        thread.join(timeout=15.0)
    assert not thread.is_alive()
    assert errors == []
    assert len(views) == 1
    with db_session() as session:
        room = session.get(Room, room_id)
        assert room is not None
        state = dict(room.state_json or {})
        assert room.status == "playing"
        assert state.get("story_stage") == "final"
        # 生成期间的并发受控字段写入在 finalize 写回时必须保留。
        assert state.get("title_fallback") == "并发探针"
        assert int(room.state_version or 0) >= 3
