"""故事硬门槛：蓝图结构/投影一致性 + 快照关键帧/台账硬约束。"""

from __future__ import annotations

import copy

from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.application.story_gate_service import (
    aggregate_gates,
    blueprint_gates,
    snapshot_gates,
)
from app.domain.story_blueprint import (
    approve_blueprint_stage,
    create_story_blueprint,
    project_blueprint_to_run_sheet,
    reject_blueprint_stage,
    update_blueprint_stage,
)
from app.infrastructure.content.loader import ContentPackLoader


def _module_data() -> dict:
    return copy.deepcopy(
        ContentPackLoader()
        .get("core_coc7e", "1.0.0")
        .module("the_sleepless_castle")
        .data
    )


def test_blueprint_gates_pass_and_fail_after_edit_or_drift() -> None:
    run_sheet = _module_data()
    blueprint = create_story_blueprint(
        run_sheet, source="preset", status="approved"
    )
    report = blueprint_gates(blueprint, {**run_sheet, "blueprint": blueprint})
    assert report["status"] == "pass"
    assert report["failed_gates"] == []

    theme = copy.deepcopy(blueprint["stages"]["theme"]["content"])
    theme["title"] = "新的标题"
    updated = update_blueprint_stage(blueprint, "theme", theme)
    failed = blueprint_gates(updated, {**run_sheet, "blueprint": updated})
    assert failed["status"] == "fail"
    assert "blueprint_stages_approved" in failed["failed_gates"]
    assert "blueprint_no_stale_stages" in failed["failed_gates"]

    # 修正各阶段后恢复 pass。
    approved = approve_blueprint_stage(updated, "theme")
    for stage in ("world", "characters", "outline", "scene_cards", "prose"):
        approved = approve_blueprint_stage(approved, stage)
    projected_sheet = project_blueprint_to_run_sheet(approved)
    repaired = blueprint_gates(
        approved, {**projected_sheet, "blueprint": approved}
    )
    assert repaired["status"] == "pass"

    rejected = reject_blueprint_stage(approved, "outline", note="重写大纲")
    assert "blueprint_no_stale_stages" in blueprint_gates(
        rejected, {**run_sheet, "blueprint": rejected}
    )["failed_gates"]

    drifted_sheet = copy.deepcopy(run_sheet)
    drifted_sheet["premise"] = "被运行期修改的前提"
    drift_report = blueprint_gates(
        blueprint, {**drifted_sheet, "blueprint": blueprint}
    )
    assert "blueprint_projection_in_sync" in drift_report["failed_gates"]


def test_snapshot_gates_detect_hard_violations_and_blocked_narration() -> None:
    clean = [
        {
            "payload": {
                "turn_id": "t1",
                "entry_kind": "action",
                "narrative_keyframe": {"violations": []},
                "ledger_audit": [],
                "narration_validation": {"blocked": False},
            }
        }
    ]
    assert snapshot_gates(clean)["status"] == "pass"
    bad_payload = {
        "turn_id": "t2",
        "entry_kind": "action",
        "narrative_keyframe": {
            "violations": [
                {"code": "keyframe.schema_incomplete", "detail": "缺字段"}
            ]
        },
        "ledger_audit": [
            {"code": "ledger.fact_status_conflict", "detail": "状态冲突"}
        ],
        "narration_validation": {"blocked": True},
    }
    bad = snapshot_gates(clean + [{"payload": bad_payload}])
    assert bad["status"] == "fail"
    assert set(bad["failed_gates"]) == {
        "narration_not_blocked",
        "keyframe_hard_constraints",
        "ledger_hard_constraints",
    }
    # 只含软告警（如字数/开放问句）不触发硬门槛。
    soft = snapshot_gates(
        [
            {
                "payload": {
                    "turn_id": "t3",
                    "narrative_keyframe": {
                        "violations": [
                            {"code": "keyframe.length_exceeded", "detail": "略长"}
                        ]
                    },
                    "narration_validation": {"blocked": False},
                }
            }
        ]
    )
    assert soft["status"] == "pass"


def test_blueprint_view_and_room_diagnosis_include_hard_gates() -> None:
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
    service = GameService()
    view = service.blueprint_view(room_id, profile["id"])
    assert view["gates"]["status"] == "pass"
    service.start(room_id, profile_id=profile["id"])
    service.act(
        room_id,
        "我观察门厅地毯上的湿脚印，看看有没有回程。",
        profile_id=profile["id"],
    )
    diagnosis = service.diagnose_room(room_id, profile["id"])
    assert diagnosis["hard_gates"]["status"] == "pass"
    kinds = {item["kind"] for item in diagnosis["hard_gates"]["reports"]}
    assert kinds == {"blueprint", "snapshots"}
    merged = aggregate_gates(
        blueprint=view["blueprint"], run_sheet={"blueprint": view["blueprint"], **view["blueprint"]["stages"]["theme"]["content"]}
    )
    assert merged["status"] in {"pass", "fail"}


def test_story_gates_cli_helpers_report_room_and_blueprint(tmp_path) -> None:
    import importlib.util
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location(
        "story_gates_cli", root / "scripts" / "story_gates.py"
    )
    assert spec is not None and spec.loader is not None
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)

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
    room_report = cli.build_room_gate_report(room_id)
    assert room_report["status"] == "pass"
    kinds = {item["kind"] for item in room_report["reports"]}
    assert kinds == {"blueprint", "snapshots"}

    from app.infrastructure.db.models import Room
    from app.infrastructure.db.session import db_session

    with db_session() as session:
        room = session.get(Room, room_id)
        assert room is not None
        run_sheet = dict(room.run_sheet_json or {})
    path = tmp_path / "blueprint.json"
    import json

    path.write_text(json.dumps(run_sheet, ensure_ascii=False), encoding="utf-8")
    blueprint_report = cli.build_blueprint_gate_report(str(path))
    assert blueprint_report["status"] == "pass"
    assert blueprint_report["kind"] == "blueprint"
