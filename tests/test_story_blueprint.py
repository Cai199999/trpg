"""StoryBlueprint v1：阶段化 SSOT、投影往返与房间持久化回归。"""

from __future__ import annotations

import copy
import json
from pathlib import Path

from support import inline_character
from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.application.story_service import StoryService
from app.domain.story_blueprint import (
    STAGE_ORDER,
    STORY_BLUEPRINT_SCHEMA_VERSION,
    blueprint_summary,
    check_projection_drift,
    create_story_blueprint,
    project_blueprint_to_run_sheet,
    validate_blueprint,
)
from app.infrastructure.content.loader import ContentPackLoader
from app.infrastructure.db.models import Room
from app.infrastructure.db.session import db_session


def _module_data() -> dict:
    return copy.deepcopy(
        ContentPackLoader()
        .get("core_coc7e", "1.0.0")
        .module("the_sleepless_castle")
        .data
    )


def _profile(slot: str = "coc") -> dict:
    return next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == slot
    )


def test_blueprint_roundtrip_matches_run_sheet() -> None:
    module_data = _module_data()
    instantiated = StoryService().instantiate(module_data, seed=7)
    blueprint = create_story_blueprint(
        instantiated, source="preset", status="approved"
    )
    assert blueprint["schema_version"] == STORY_BLUEPRINT_SCHEMA_VERSION
    assert blueprint["status"] == "approved"
    assert list(blueprint["stages"]) == list(STAGE_ORDER)
    assert all(
        stage["content_hash"] for stage in blueprint["stages"].values()
    )
    assert validate_blueprint(blueprint) == []
    projected = project_blueprint_to_run_sheet(blueprint)
    assert projected == instantiated
    assert check_projection_drift(blueprint, {**instantiated, "blueprint": blueprint}) == []
    assert blueprint_summary(blueprint)["status"] == "approved"
    assert blueprint_summary(blueprint)["stages"]["outline"]["content_hash"]


def test_blueprint_validation_detects_broken_stage_and_projection_drift() -> None:
    blueprint = create_story_blueprint(
        _module_data(), source="preset", status="approved"
    )
    broken = copy.deepcopy(blueprint)
    broken["stages"]["outline"]["content"]["key_nodes"][0]["links"].append(
        {"to": "missing_node"}
    )
    issues = validate_blueprint(broken)
    assert any(item["code"] == "blueprint.unknown_links" for item in issues)
    assert any(item["code"] == "blueprint.hash_mismatch" for item in issues)

    drift = copy.deepcopy(blueprint)
    changed = _module_data()
    changed["premise"] = "被运行期偷偷改写的前提"
    issues = check_projection_drift(drift, changed)
    assert issues and issues[0]["code"] == "blueprint.projection_drift"
    assert "premise" in issues[0]["evidence"]["changed_keys"]


def test_preset_room_persists_approved_blueprint() -> None:
    profile = _profile()
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="coc7e",
            content_pack_id="core_coc7e",
            module_id="the_sleepless_castle",
            character={"source": "pregen", "id": "william_harper"},
        )
    )
    with db_session() as session:
        room = session.get(Room, room_id)
        assert room is not None
        run_sheet = dict(room.run_sheet_json or {})
    blueprint = run_sheet.get("blueprint")
    assert isinstance(blueprint, dict)
    assert blueprint["source"] == "preset"
    assert blueprint["status"] == "approved"
    assert validate_blueprint(blueprint) == []
    assert check_projection_drift(blueprint, run_sheet) == []
    assert project_blueprint_to_run_sheet(blueprint) == {
        key: value for key, value in run_sheet.items() if key != "blueprint"
    }


def test_generated_room_finalize_upgrades_blueprint_version() -> None:
    profile = _profile("custom")
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            character=inline_character(),
            tags=["urban_legend", "investigation", "dark"],
        )
    )
    with db_session() as session:
        room = session.get(Room, room_id)
        assert room is not None
        draft_blueprint = dict((room.run_sheet_json or {}).get("blueprint") or {})
    assert draft_blueprint["source"] == "generated"
    assert draft_blueprint["status"] == "draft"
    assert draft_blueprint["blueprint_version"] == 1
    assert check_projection_drift(
        draft_blueprint, {**(room.run_sheet_json or {}), "blueprint": draft_blueprint}
    ) == []

    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    with db_session() as session:
        room = session.get(Room, room_id)
        assert room is not None
        run_sheet = dict(room.run_sheet_json or {})
    final_blueprint = run_sheet.get("blueprint")
    assert isinstance(final_blueprint, dict)
    assert final_blueprint["source"] == "generated"
    assert final_blueprint["status"] == "approved"
    assert final_blueprint["blueprint_version"] == 2
    errors = [
        item
        for item in validate_blueprint(final_blueprint)
        if item["severity"] == "error"
    ]
    assert errors == []
    assert check_projection_drift(final_blueprint, run_sheet) == []
    snapshots = service.list_turn_snapshots(room_id, profile["id"])
    assert snapshots
    start = next(
        (
            item
            for item in snapshots
            if item["payload"].get("entry_kind") == "session_start"
        ),
        snapshots[0],
    )
    assert start["payload"]["story_blueprint"]["schema_version"] == (
        STORY_BLUEPRINT_SCHEMA_VERSION
    )
    assert start["payload"]["blueprint_projection_drift"] == []


def test_blueprint_stage_edit_marks_downstream_stale_and_approve_flow() -> None:
    from app.domain.story_blueprint import (
        StoryBlueprintError,
        approve_blueprint,
        approve_blueprint_stage,
        lock_blueprint,
        reject_blueprint_stage,
        update_blueprint_stage,
    )

    blueprint = create_story_blueprint(
        _module_data(), source="preset", status="approved"
    )
    theme = copy.deepcopy(blueprint["stages"]["theme"]["content"])
    theme["title"] = "新的标题"
    updated = update_blueprint_stage(
        blueprint, "theme", theme, status="reviewing", note="人工修改标题"
    )
    assert updated["status"] == "reviewing"
    assert updated["blueprint_version"] == blueprint["blueprint_version"] + 1
    assert updated["stages"]["theme"]["version"] == 2
    assert updated["stages"]["theme"]["review_note"] == "人工修改标题"
    assert updated["stages"]["outline"]["status"] == "stale"
    assert updated["stages"]["prose"]["status"] == "stale"
    assert validate_blueprint(updated) == []

    rejected = reject_blueprint_stage(
        updated, "world", note="场景设定需要重写", actor="host"
    )
    assert rejected["stages"]["world"]["status"] == "draft"
    assert rejected["stages"]["world"]["review_note"] == "场景设定需要重写"

    approved = approve_blueprint_stage(
        rejected, "theme", note="标题确认", actor="host"
    )
    assert approved["stages"]["theme"]["status"] == "approved"
    for stage in ("world", "characters", "outline", "scene_cards", "prose"):
        approved = approve_blueprint_stage(approved, stage, actor="host")
    assert approved["status"] == "approved"
    final = approve_blueprint(approved, actor="host")
    assert final["status"] == "approved"
    locked = lock_blueprint(final, actor="host")
    assert locked["status"] == "locked"
    assert all(
        artifact["status"] == "locked"
        for artifact in locked["stages"].values()
    )
    try:
        update_blueprint_stage(
            locked,
            "theme",
            {**theme, "title": "再次修改"},
        )
        assert False, "locked blueprint should reject edits"
    except StoryBlueprintError as exc:
        assert exc.code == "BLUEPRINT_LOCKED"
    # 破碎蓝图不能批准。
    broken = copy.deepcopy(updated)
    broken["stages"]["outline"]["content"]["key_nodes"][0]["links"].append(
        {"to": "missing_node"}
    )
    broken = update_blueprint_stage(
        broken, "outline", broken["stages"]["outline"]["content"]
    )
    try:
        approve_blueprint(broken)
        assert False, "broken blueprint should not approve"
    except StoryBlueprintError as exc:
        assert exc.code == "BLUEPRINT_INVALID"


def test_blueprint_service_edit_approve_reject_and_materialize() -> None:
    profile = _profile()
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="coc7e",
            content_pack_id="core_coc7e",
            module_id="the_sleepless_castle",
            character={"source": "pregen", "id": "william_harper"},
        )
    )
    service = GameService()
    view = service.blueprint_view(room_id, profile["id"])
    assert view["summary"]["status"] == "approved"
    assert view["issues"] == []
    assert view["projection_drift"] == []

    theme = copy.deepcopy(view["blueprint"]["stages"]["theme"]["content"])
    theme["premise"] = "由房主修改后的全新前提。"
    updated = service.update_blueprint_stage(
        room_id, profile["id"], "theme", theme, note="改前提"
    )
    assert updated["summary"]["status"] == "reviewing"
    assert updated["blueprint"]["stages"]["outline"]["status"] == "stale"
    assert any(
        issue["code"] == "blueprint.projection_drift"
        for issue in updated["projection_drift"]
    )
    # 批准所有受影响阶段后自动 approved 并投影回 run_sheet。
    for stage in (
        "theme",
        "world",
        "characters",
        "outline",
        "scene_cards",
        "prose",
    ):
        result = service.approve_blueprint_stage(room_id, profile["id"], stage)
    assert result["summary"]["status"] == "approved"
    assert result["projection_drift"] == []
    assert result["blueprint"]["stages"]["theme"]["content"]["premise"] == (
        "由房主修改后的全新前提。"
    )
    with db_session() as session:
        room = session.get(Room, room_id)
        assert room is not None
        assert room.run_sheet_json["premise"] == "由房主修改后的全新前提。"

    rejected = service.reject_blueprint_stage(
        room_id, profile["id"], "world", note="需要调整世界观"
    )
    assert rejected["blueprint"]["stages"]["world"]["status"] == "draft"
    assert rejected["blueprint"]["stages"]["world"]["review_note"] == "需要调整世界观"
    for stage in (
        "world",
        "characters",
        "outline",
        "scene_cards",
        "prose",
    ):
        result = service.approve_blueprint_stage(room_id, profile["id"], stage)
    assert result["summary"]["status"] == "approved"
    locked = service.approve_blueprint(room_id, profile["id"], lock=False)
    assert locked["summary"]["status"] == "approved"
    locked = service.lock_blueprint(room_id, profile["id"])
    assert locked["summary"]["status"] == "locked"
    try:
        service.update_blueprint_stage(room_id, profile["id"], "theme", theme)
        assert False, "locked blueprint should reject edit"
    except Exception as exc:
        assert getattr(exc, "code", "") in {
            "BLUEPRINT_LOCKED",
            "BLUEPRINT_STAGE_LOCKED",
        }
