"""长篇 8 环节状态机：阶段推进、上游失效、恢复与摘要。"""

from __future__ import annotations

from app.domain.story_longform import (
    LONGFORM_STAGE_ORDER,
    StoryLongformError,
    approve_longform_stage,
    create_longform_state,
    invalidate_longform_from,
    longform_summary,
    record_longform_stage,
    reject_longform_stage,
    resume_longform_state,
)


def test_longform_happy_path_completes_all_eight_stages() -> None:
    state = create_longform_state(story_id="s1", title="长篇样本")
    assert len(LONGFORM_STAGE_ORDER) == 8
    assert state["current_stage"] == "theme"
    for index, stage in enumerate(LONGFORM_STAGE_ORDER):
        content = {"stage": stage, "index": index, "text": f"内容-{index}"}
        state = record_longform_stage(state, stage, content, actor="gm")
        assert state["stages"][stage]["content_hash"]
        state = approve_longform_stage(state, stage, actor="gm")
    assert state["status"] == "completed"
    assert state["current_stage"] == "review_final"
    assert resume_longform_state(state)["completed"] is True
    summary = longform_summary(state)
    assert all(
        item["status"] == "approved" for item in summary["stages"].values()
    )
    try:
        record_longform_stage(state, "theme", {"x": 1})
        assert False, "completed story should reject edits"
    except StoryLongformError as exc:
        assert exc.code == "LONGFORM_COMPLETED"


def test_longform_requires_previous_stage_and_invalidates_downstream() -> None:
    state = create_longform_state(story_id="s2")
    state = record_longform_stage(state, "theme", {"p": "立意"})
    try:
        record_longform_stage(state, "world", {"w": "世界观"})
        assert False, "world should require theme approved"
    except StoryLongformError as exc:
        assert exc.code == "LONGFORM_PREVIOUS_NOT_APPROVED"
    state = approve_longform_stage(state, "theme")
    state = record_longform_stage(state, "world", {"w": "世界观"})
    state = approve_longform_stage(state, "world")
    state = record_longform_stage(state, "characters", {"c": "人物"})
    state = approve_longform_stage(state, "characters")
    state = record_longform_stage(state, "outline", {"o": "大纲"})
    assert state["stages"]["outline"]["status"] == "draft"

    rejected = reject_longform_stage(state, "world", note="重写世界观", actor="gm")
    assert rejected["stages"]["world"]["status"] == "draft"
    assert rejected["stages"]["world"]["review_note"] == "重写世界观"
    assert rejected["stages"]["characters"]["status"] == "stale"
    assert rejected["stages"]["outline"]["status"] == "stale"
    assert rejected["current_stage"] == "world"
    resume = resume_longform_state(rejected)
    assert resume["current_stage"] == "world"
    assert "world" in resume["pending_or_stale"]
    assert "outline" in resume["pending_or_stale"]

    invalidated = invalidate_longform_from(rejected, "outline")
    assert invalidated["current_stage"] == "outline"
    assert invalidated["stages"]["outline"]["status"] == "draft"
    assert invalidated["stages"]["scene_cards"]["status"] == "pending"


def test_longform_reject_pending_or_locked_stage_errors() -> None:
    state = create_longform_state(story_id="s3")
    try:
        approve_longform_stage(state, "theme")
        assert False, "pending stage cannot approve"
    except StoryLongformError as exc:
        assert exc.code == "LONGFORM_STAGE_EMPTY"
    state = record_longform_stage(state, "theme", {"p": "立意"})
    state["stages"]["theme"]["status"] = "locked"
    try:
        record_longform_stage(state, "theme", {"p": "新立意"})
        assert False, "locked stage cannot edit"
    except StoryLongformError as exc:
        assert exc.code == "LONGFORM_STAGE_LOCKED"
    try:
        reject_longform_stage(state, "theme")
        assert False, "locked stage cannot reject"
    except StoryLongformError as exc:
        assert exc.code == "LONGFORM_STAGE_LOCKED"


def _preset_room() -> tuple[int, dict]:
    from app.application.profile_service import ProfileService
    from app.application.room_service import RoomCreateSpec, RoomService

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
    return room_id, profile


def test_longform_service_persists_in_blueprint_and_checks_permissions() -> None:
    from app.application.game_service import GameService
    from app.domain.errors import GameError

    room_id, profile = _preset_room()
    service = GameService()
    view = service.longform_view(room_id, profile["id"])
    assert view["available"] is False
    started = service.start_longform(
        room_id, profile["id"], title="长篇状态机样本"
    )
    assert started["available"] is True
    assert started["summary"]["current_stage"] == "theme"
    assert started["longform_state"]["title"] == "长篇状态机样本"
    # 幂等：重复 start 不重置进度。
    again = service.start_longform(room_id, profile["id"])
    assert again["longform_state"]["current_stage"] == "theme"

    recorded = service.record_longform_stage(
        room_id, profile["id"], "theme", {"premise": "一个总体立意"}
    )
    assert recorded["summary"]["stages"]["theme"]["status"] == "draft"
    assert recorded["summary"]["stages"]["theme"]["version"] == 1
    try:
        service.record_longform_stage(
            room_id, profile["id"], "world", {"world": "世界观"}
        )
        assert False, "world requires approved theme"
    except GameError as exc:
        assert exc.code == "LONGFORM_PREVIOUS_NOT_APPROVED"
    approved = service.approve_longform_stage(
        room_id, profile["id"], "theme", note="确认立意"
    )
    assert approved["summary"]["stages"]["theme"]["status"] == "approved"
    assert approved["summary"]["current_stage"] == "world"
    assert approved["resume"]["resume_stage"] == "world"

    updated = service.record_longform_stage(
        room_id, profile["id"], "world", {"world": "世界观草案"}
    )
    world_approved = service.approve_longform_stage(room_id, profile["id"], "world")
    assert world_approved["summary"]["current_stage"] == "characters"
    rejected = service.reject_longform_stage(
        room_id, profile["id"], "theme", note="重新考虑立意"
    )
    assert rejected["summary"]["stages"]["theme"]["status"] == "draft"
    assert rejected["summary"]["stages"]["world"]["status"] == "stale"
    assert "world" in rejected["resume"]["pending_or_stale"]

    blueprint_view = service.blueprint_view(room_id, profile["id"])
    assert blueprint_view["summary"]["longform"]["current_stage"] == "theme"
    assert blueprint_view["projection_drift"] == []
    try:
        service.longform_view(room_id, profile["id"] + 99999)
        assert False, "non-host should be rejected"
    except GameError as exc:
        assert exc.code == "NOT_HOST"
