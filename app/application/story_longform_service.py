"""长篇 8 环节状态机应用服务（仅准备/生成阶段，房主操作）。"""

from __future__ import annotations

import copy
from typing import Any

from sqlalchemy.orm import Session

from app.application.story_blueprint_service import StoryBlueprintService
from app.domain.errors import GameError
from app.domain.story_blueprint import (
    blueprint_summary,
    set_blueprint_longform_state,
)
from app.domain.story_longform import (
    StoryLongformError,
    approve_longform_stage,
    create_longform_state,
    longform_summary,
    record_longform_stage,
    reject_longform_stage,
    resume_longform_state,
)
from app.infrastructure.db.models import Room
from app.infrastructure.db.repository import GameRepository


class StoryLongformService:
    def __init__(self, repo: GameRepository | None = None) -> None:
        self.repo = repo or GameRepository()

    @staticmethod
    def _require_host_lobby(room: Room, profile_id: int | None) -> None:
        if (
            profile_id is not None
            and room.host_profile_id is not None
            and profile_id != room.host_profile_id
        ):
            raise GameError("NOT_HOST", "只有房主可以操作长篇状态机", 403)
        if room.status != "lobby":
            raise GameError(
                "ROOM_STATE_INVALID", "只有准备阶段可以操作长篇状态机", 409
            )

    @staticmethod
    def _response(blueprint: dict[str, Any]) -> dict[str, Any]:
        state = (
            blueprint.get("longform_state")
            if isinstance(blueprint.get("longform_state"), dict)
            else {}
        )
        return {
            "available": bool(state),
            "blueprint_version": blueprint.get("blueprint_version"),
            "blueprint_summary": blueprint_summary(blueprint),
            "longform_state": state,
            "summary": longform_summary(state) if state else {},
            "resume": resume_longform_state(state) if state else {},
        }

    def view(self, room: Room, profile_id: int | None = None) -> dict[str, Any]:
        self._require_host_lobby(room, profile_id)
        blueprint, _run_sheet = StoryBlueprintService._blueprint_and_run_sheet(room)
        return self._response(blueprint)

    def _persist(
        self,
        session: Session,
        room: Room,
        run_sheet: dict[str, Any],
        blueprint: dict[str, Any],
        state: dict[str, Any],
    ) -> dict[str, Any]:
        try:
            updated_blueprint = set_blueprint_longform_state(
                blueprint, state, bump_version=True
            )
        except Exception as exc:
            raise GameError(
                getattr(exc, "code", "BLUEPRINT_INVALID"), str(exc), 422
            ) from exc
        new_run_sheet = copy.deepcopy(run_sheet)
        new_run_sheet["blueprint"] = updated_blueprint
        self.repo.update_run_sheet(session, room, new_run_sheet)
        return self._response(updated_blueprint)

    def start(
        self,
        session: Session,
        room: Room,
        profile_id: int | None,
        *,
        title: str = "",
    ) -> dict[str, Any]:
        self._require_host_lobby(room, profile_id)
        blueprint, run_sheet = StoryBlueprintService._blueprint_and_run_sheet(room)
        if isinstance(blueprint.get("longform_state"), dict):
            return self._response(blueprint)
        state = create_longform_state(
            story_id=str(blueprint.get("id") or room.id),
            title=str(title or blueprint.get("title") or room.title or ""),
        )
        response = self._persist(session, room, run_sheet, blueprint, state)
        self.repo.append_event(
            session,
            room,
            "story.longform.started",
            "dm",
            "dm",
            "system",
            profile_id,
            {"story_id": state["story_id"]},
            canon=False,
        )
        return response

    def record_stage(
        self,
        session: Session,
        room: Room,
        profile_id: int | None,
        stage: str,
        content: Any,
    ) -> dict[str, Any]:
        self._require_host_lobby(room, profile_id)
        blueprint, run_sheet = StoryBlueprintService._blueprint_and_run_sheet(room)
        state = blueprint.get("longform_state")
        if not isinstance(state, dict):
            raise GameError("LONGFORM_NOT_STARTED", "长篇状态机尚未开始", 409)
        try:
            updated = record_longform_stage(
                state, stage, content, actor=str(profile_id or "")
            )
        except StoryLongformError as exc:
            raise GameError(exc.code, str(exc), 422) from exc
        response = self._persist(session, room, run_sheet, blueprint, updated)
        self.repo.append_event(
            session,
            room,
            "story.longform.stage_recorded",
            "dm",
            "dm",
            "system",
            profile_id,
            {
                "stage": stage,
                "version": updated["stages"][stage]["version"],
                "content_hash": updated["stages"][stage]["content_hash"],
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
        blueprint, run_sheet = StoryBlueprintService._blueprint_and_run_sheet(room)
        state = blueprint.get("longform_state")
        if not isinstance(state, dict):
            raise GameError("LONGFORM_NOT_STARTED", "长篇状态机尚未开始", 409)
        try:
            updated = approve_longform_stage(
                state, stage, actor=str(profile_id or "")
            )
        except StoryLongformError as exc:
            raise GameError(exc.code, str(exc), 422) from exc
        if note:
            updated["stages"][stage]["review_note"] = str(note)[:300]
        response = self._persist(session, room, run_sheet, blueprint, updated)
        self.repo.append_event(
            session,
            room,
            "story.longform.stage_approved",
            "dm",
            "dm",
            "system",
            profile_id,
            {"stage": stage, "note": str(note or "")[:200]},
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
        blueprint, run_sheet = StoryBlueprintService._blueprint_and_run_sheet(room)
        state = blueprint.get("longform_state")
        if not isinstance(state, dict):
            raise GameError("LONGFORM_NOT_STARTED", "长篇状态机尚未开始", 409)
        try:
            updated = reject_longform_stage(
                state, stage, note=note, actor=str(profile_id or "")
            )
        except StoryLongformError as exc:
            raise GameError(exc.code, str(exc), 422) from exc
        response = self._persist(session, room, run_sheet, blueprint, updated)
        self.repo.append_event(
            session,
            room,
            "story.longform.stage_rejected",
            "dm",
            "dm",
            "system",
            profile_id,
            {"stage": stage, "note": str(note or "")[:200]},
            canon=False,
        )
        return response
