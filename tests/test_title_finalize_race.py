"""标题 Agent 与开局 finalize 并发：不得用旧 draft 覆盖正式故事。"""

from __future__ import annotations

import json
import threading
import time

from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.application.title_agent_service import TitleAgentService
from app.infrastructure.db.models import Room
from app.infrastructure.db.session import SessionLocal, db_session


def _room() -> int:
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


def test_title_agent_cannot_overwrite_finalized_story_with_stale_draft(
    monkeypatch,
) -> None:
    room_id = _room()
    with db_session() as session:
        room = session.get(Room, room_id)
        assert room is not None
        run_sheet = dict(room.run_sheet_json or {})
        run_sheet["race_marker"] = "draft"
        room.run_sheet_json = run_sheet
        state = dict(room.state_json or {})
        state.update(
            {
                "title_status": "pending",
                "title_source": "title_agent",
                "title_fallback": "回退标题",
                "story_stage": "draft",
            }
        )
        room.state_json = state

    TitleAgentService.clear()
    entered = threading.Event()
    release = threading.Event()
    errors: list[BaseException] = []

    def fake_title(outline: dict) -> str:
        entered.set()
        assert release.wait(5.0)
        return json.dumps({"title": "潮声终幕"}, ensure_ascii=False)

    monkeypatch.setattr(
        TitleAgentService, "_default_call", staticmethod(fake_title)
    )
    result: list[str] = []

    def run_title() -> None:
        try:
            result.append(TitleAgentService._run(room_id))
        except BaseException as exc:  # pragma: no cover - 失败时暴露给断言
            errors.append(exc)

    thread = threading.Thread(target=run_title)
    thread.start()
    assert entered.wait(5.0)

    # 模拟开局 finalize：未提交事务持有房间行锁并写入正式故事。
    locker = SessionLocal()
    try:
        room = locker.get(Room, room_id)
        assert room is not None
        run_sheet = dict(room.run_sheet_json or {})
        run_sheet["race_marker"] = "final"
        room.run_sheet_json = run_sheet
        state = dict(room.state_json or {})
        state["story_stage"] = "final"
        room.state_json = state
        locker.flush()
        release.set()
        time.sleep(0.4)
        locker.commit()
    finally:
        locker.close()

    thread.join(timeout=10.0)
    try:
        assert not thread.is_alive()
        assert errors == []
        assert result == ["潮声终幕"]
        with db_session() as session:
            room = session.get(Room, room_id)
            assert room is not None
            assert room.title == "潮声终幕"
            assert room.run_sheet_json.get("race_marker") == "final"
            assert room.run_sheet_json.get("title") == "潮声终幕"
            assert room.state_json.get("story_stage") == "final"
            assert room.state_json.get("title_status") == "generated"
    finally:
        TitleAgentService.clear()
