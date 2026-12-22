"""StoryBlueprint 人工阶段审批/编辑服务（仅准备阶段房主操作）。"""

from __future__ import annotations

import copy
from typing import Any

from sqlalchemy.orm import Session

from app.application.story_gate_service import blueprint_gates
from app.domain.errors import GameError
from app.domain.story_blueprint import (
    StoryBlueprintError,
    approve_blueprint,
    approve_blueprint_stage,
    blueprint_summary,
    check_projection_drift,
    create_story_blueprint,
    lock_blueprint,
    project_blueprint_to_run_sheet,
    reject_blueprint_stage,
    update_blueprint_stage,
    validate_blueprint,
)
from app.infrastructure.db.models import Room
from app.infrastructure.db.repository import GameRepository


class StoryBlueprintService:
    def __init__(self, repo: GameRepository | None = None) -> None:
        self.repo = repo or GameRepository()

    @staticmethod
    def _blueprint_and_run_sheet(
        room: Room,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        run_sheet = copy.deepcopy(dict(room.run_sheet_json or {}))
        blueprint = run_sheet.get("blueprint")
        if not isinstance(blueprint, dict):
            source = (
                "generated"
                if str(getattr(room, "story_source", "") or "") == "generated"
                else "preset"
            )
            blueprint = create_story_blueprint(
                run_sheet,
                source=source,
                status="draft" if source == "generated" else "approved",
            )
        return blueprint, run_sheet

    @staticmethod
    def _require_host_lobby(room: Room, profile_id: int | None) -> None:
        if (
            profile_id is not None
            and room.host_profile_id is not None
            and profile_id != room.host_profile_id
        ):
            raise GameError("NOT_HOST", "只有房主可以操作故事蓝图", 403)
        if room.status != "lobby":
            raise GameError(
                "ROOM_STATE_INVALID", "只有准备阶段可以修改或审批故事蓝图", 409
            )

    @staticmethod
    def _response(
        blueprint: dict[str, Any], run_sheet: dict[str, Any]
    ) -> dict[str, Any]:
        return {
            "blueprint": blueprint,
            "summary": blueprint_summary(blueprint),
            "issues": validate_blueprint(blueprint),
            "projection_drift": check_projection_drift(blueprint, run_sheet),
            "gates": blueprint_gates(blueprint, run_sheet),
        }

    def view(
        self, room: Room, profile_id: int | None = None
    ) -> dict[str, Any]:
        if (
            profile_id is not None
            and room.host_profile_id is not None
            and profile_id != room.host_profile_id
        ):
            raise GameError("NOT_HOST", "只有房主可以查看故事蓝图", 403)
        blueprint, run_sheet = self._blueprint_and_run_sheet(room)
        return self._response(blueprint, run_sheet)

    def _persist(
        self,
        session: Session,
        room: Room,
        run_sheet: dict[str, Any],
        blueprint: dict[str, Any],
        *,
        materialize: bool = False,
    ) -> dict[str, Any]:
        if materialize:
            projected = project_blueprint_to_run_sheet(blueprint)
            projected["blueprint"] = blueprint
            run_sheet = projected
            title = str(
                (
                    (blueprint.get("stages") or {})
                    .get("theme", {})
                    .get("content", {})
                    or {}
                ).get("title")
                or ""
            ).strip()
            title_source = str(
                ((room.state_json or {}).get("title_source") if isinstance(room.state_json, dict) else "")
                or ""
            )
            if title and title_source not in {
                "title_agent",
                "title_agent_fallback",
            }:
                room.title = title
        else:
            run_sheet = copy.deepcopy(run_sheet)
            run_sheet["blueprint"] = blueprint
        self.repo.update_run_sheet(session, room, run_sheet)
        return self._response(blueprint, run_sheet)

    def update_stage(
        self,
        session: Session,
        room: Room,
        profile_id: int | None,
        stage: str,
        content: dict[str, Any],
        *,
        note: str = "",
    ) -> dict[str, Any]:
        self._require_host_lobby(room, profile_id)
        blueprint, run_sheet = self._blueprint_and_run_sheet(room)
        try:
            updated = update_blueprint_stage(
                blueprint,
                stage,
                content,
                status="reviewing",
                source="human",
                note=note,
            )
        except StoryBlueprintError as exc:
            raise GameError(exc.code, str(exc), 422) from exc
        response = self._persist(session, room, run_sheet, updated)
        self.repo.append_event(
            session,
            room,
            "story.blueprint.stage_updated",
            "dm",
            "dm",
            "system",
            profile_id,
            {
                "stage": stage,
                "blueprint_version": updated.get("blueprint_version"),
                "status": updated.get("status"),
            },
            canon=False,
        )
        return response

    def approve_stage(
        self,
        session: Session,
        room: Room,
        profile_id: int | None,
        stage: str,
        *,
        note: str = "",
    ) -> dict[str, Any]:
        self._require_host_lobby(room, profile_id)
        blueprint, run_sheet = self._blueprint_and_run_sheet(room)
        try:
            updated = approve_blueprint_stage(
                blueprint, stage, note=note, actor=str(profile_id or "")
            )
        except StoryBlueprintError as exc:
            raise GameError(exc.code, str(exc), 422) from exc
        materialize = updated.get("status") == "approved" and not any(
            issue.get("severity") == "error"
            for issue in validate_blueprint(updated)
        )
        response = self._persist(
            session, room, run_sheet, updated, materialize=materialize
        )
        self.repo.append_event(
            session,
            room,
            "story.blueprint.stage_approved",
            "dm",
            "dm",
            "system",
            profile_id,
            {
                "stage": stage,
                "blueprint_version": updated.get("blueprint_version"),
                "blueprint_status": updated.get("status"),
                "materialized": materialize,
            },
            canon=False,
        )
        return response

    def reject_stage(
        self,
        session: Session,
        room: Room,
        profile_id: int | None,
        stage: str,
        *,
        note: str = "",
    ) -> dict[str, Any]:
        self._require_host_lobby(room, profile_id)
        blueprint, run_sheet = self._blueprint_and_run_sheet(room)
        try:
            updated = reject_blueprint_stage(
                blueprint, stage, note=note, actor=str(profile_id or "")
            )
        except StoryBlueprintError as exc:
            raise GameError(exc.code, str(exc), 422) from exc
        response = self._persist(session, room, run_sheet, updated)
        self.repo.append_event(
            session,
            room,
            "story.blueprint.stage_rejected",
            "dm",
            "dm",
            "system",
            profile_id,
            {
                "stage": stage,
                "blueprint_version": updated.get("blueprint_version"),
                "note": note[:200],
            },
            canon=False,
        )
        return response

    def approve(
        self,
        session: Session,
        room: Room,
        profile_id: int | None,
        *,
        lock: bool = False,
    ) -> dict[str, Any]:
        self._require_host_lobby(room, profile_id)
        blueprint, run_sheet = self._blueprint_and_run_sheet(room)
        try:
            updated = approve_blueprint(
                blueprint, actor=str(profile_id or ""), lock=bool(lock)
            )
        except StoryBlueprintError as exc:
            code = (
                "BLUEPRINT_INVALID"
                if exc.code == "BLUEPRINT_INVALID"
                else exc.code
            )
            raise GameError(code, str(exc), 422) from exc
        response = self._persist(
            session, room, run_sheet, updated, materialize=True
        )
        self.repo.append_event(
            session,
            room,
            "story.blueprint.approved",
            "dm",
            "dm",
            "system",
            profile_id,
            {
                "blueprint_version": updated.get("blueprint_version"),
                "locked": bool(lock),
            },
        )
        return response

    def lock(
        self, session: Session, room: Room, profile_id: int | None
    ) -> dict[str, Any]:
        self._require_host_lobby(room, profile_id)
        blueprint, run_sheet = self._blueprint_and_run_sheet(room)
        try:
            updated = lock_blueprint(blueprint, actor=str(profile_id or ""))
        except StoryBlueprintError as exc:
            raise GameError(exc.code, str(exc), 422) from exc
        response = self._persist(
            session, room, run_sheet, updated, materialize=True
        )
        self.repo.append_event(
            session,
            room,
            "story.blueprint.locked",
            "dm",
            "dm",
            "system",
            profile_id,
            {"blueprint_version": updated.get("blueprint_version")},
        )
        return response
