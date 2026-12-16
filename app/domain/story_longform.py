"""长篇故事 8 环节状态机（仅准备/生成阶段使用，不进入实时回合）。

阶段：立意 → 世界观 → 人物/角色 → 全书大纲 → 卷/章纲 → 场景卡 → 正文草稿 → 审查定稿。
提供：阶段记录、单阶段批准/驳回、上游变更使下游失效、可中断恢复、进度摘要。
"""

from __future__ import annotations

import copy
import hashlib
import json
from typing import Any

STORY_LONGFORM_SCHEMA_VERSION = "story_longform.v1"
LONGFORM_STAGE_ORDER = (
    "theme",
    "world",
    "characters",
    "outline",
    "chapter_outline",
    "scene_cards",
    "prose_draft",
    "review_final",
)
LONGFORM_STAGE_LABELS = {
    "theme": "立意",
    "world": "世界观",
    "characters": "人物/角色",
    "outline": "全书大纲",
    "chapter_outline": "卷/章纲",
    "scene_cards": "场景卡",
    "prose_draft": "正文草稿",
    "review_final": "审查定稿",
}
VALID_STAGE_STATUSES = ("pending", "draft", "approved", "locked", "stale")


class StoryLongformError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _hash_content(content: Any) -> str:
    raw = json.dumps(
        content, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def create_longform_state(
    *, story_id: str = "", title: str = ""
) -> dict[str, Any]:
    stages = {
        stage: {
            "stage": stage,
            "label": LONGFORM_STAGE_LABELS[stage],
            "status": "pending",
            "version": 0,
            "content": None,
            "content_hash": "",
            "review_note": "",
            "approved_by": "",
        }
        for stage in LONGFORM_STAGE_ORDER
    }
    return {
        "schema_version": STORY_LONGFORM_SCHEMA_VERSION,
        "story_id": str(story_id or ""),
        "title": str(title or ""),
        "current_stage": LONGFORM_STAGE_ORDER[0],
        "status": "in_progress",
        "stages": stages,
        "history": [],
    }


def _stage_index(stage: str) -> int:
    try:
        return LONGFORM_STAGE_ORDER.index(stage)
    except ValueError as exc:
        raise StoryLongformError(
            "LONGFORM_STAGE_INVALID", f"未知长篇阶段：{stage}"
        ) from exc


def _invalidate_downstream(state: dict[str, Any], stage: str) -> None:
    start = _stage_index(stage) + 1
    for name in LONGFORM_STAGE_ORDER[start:]:
        artifact = state["stages"][name]
        if artifact.get("content") is not None:
            artifact["status"] = "stale"
            artifact["review_note"] = f"upstream:{stage}"
        else:
            artifact["status"] = "pending"


def record_longform_stage(
    state: dict[str, Any],
    stage: str,
    content: Any,
    *,
    actor: str = "",
) -> dict[str, Any]:
    """记录某阶段产物：要求前置阶段已批准，下游自动失效/待重跑。"""
    _stage_index(stage)
    result = copy.deepcopy(state)
    if result.get("status") == "completed":
        raise StoryLongformError("LONGFORM_COMPLETED", "长篇故事已完成定稿")
    artifact = result["stages"][stage]
    if artifact.get("status") == "locked":
        raise StoryLongformError("LONGFORM_STAGE_LOCKED", f"阶段已锁定：{stage}")
    index = LONGFORM_STAGE_ORDER.index(stage)
    if index > 0:
        previous = LONGFORM_STAGE_ORDER[index - 1]
        previous_status = str(
            (result["stages"].get(previous) or {}).get("status") or ""
        )
        if previous_status not in {"approved", "locked"}:
            raise StoryLongformError(
                "LONGFORM_PREVIOUS_NOT_APPROVED",
                f"阶段 {stage} 之前需要先批准 {previous}",
            )
    artifact["content"] = copy.deepcopy(content)
    artifact["content_hash"] = _hash_content(content)
    artifact["version"] = int(artifact.get("version") or 0) + 1
    artifact["status"] = "draft"
    artifact.pop("stale_reason", None)
    _invalidate_downstream(result, stage)
    result["current_stage"] = stage
    result["status"] = "in_progress"
    result.setdefault("history", []).append(
        {
            "stage": stage,
            "action": "recorded",
            "version": artifact["version"],
            "actor": str(actor or ""),
        }
    )
    return result


def approve_longform_stage(
    state: dict[str, Any], stage: str, *, actor: str = ""
) -> dict[str, Any]:
    _stage_index(stage)
    result = copy.deepcopy(state)
    artifact = result["stages"][stage]
    if artifact.get("status") == "pending":
        raise StoryLongformError(
            "LONGFORM_STAGE_EMPTY", f"阶段还没有产物：{stage}"
        )
    if artifact.get("status") == "locked":
        return result
    artifact["status"] = "approved"
    artifact["review_note"] = ""
    if actor:
        artifact["approved_by"] = str(actor)[:120]
    result.setdefault("history", []).append(
        {
            "stage": stage,
            "action": "approved",
            "version": artifact["version"],
            "actor": str(actor or ""),
        }
    )
    # 当前阶段推进到下一个未批准阶段；全部批准则完成。
    next_stage = None
    for name in LONGFORM_STAGE_ORDER:
        if str(result["stages"][name].get("status") or "") not in {
            "approved",
            "locked",
        }:
            next_stage = name
            break
    if next_stage is None:
        result["status"] = "completed"
        result["current_stage"] = "review_final"
    else:
        result["current_stage"] = next_stage
    return result


def reject_longform_stage(
    state: dict[str, Any], stage: str, *, note: str = "", actor: str = ""
) -> dict[str, Any]:
    _stage_index(stage)
    result = copy.deepcopy(state)
    artifact = result["stages"][stage]
    if artifact.get("status") == "locked":
        raise StoryLongformError("LONGFORM_STAGE_LOCKED", f"阶段已锁定：{stage}")
    artifact["status"] = "draft"
    artifact["review_note"] = str(note or "")[:300]
    _invalidate_downstream(result, stage)
    result["current_stage"] = stage
    result["status"] = "in_progress"
    result.setdefault("history", []).append(
        {
            "stage": stage,
            "action": "rejected",
            "version": artifact["version"],
            "note": str(note or "")[:200],
            "actor": str(actor or ""),
        }
    )
    return result


def invalidate_longform_from(
    state: dict[str, Any], stage: str
) -> dict[str, Any]:
    """上游内容变化后，显式使该阶段及全部下游失效。"""
    _stage_index(stage)
    result = copy.deepcopy(state)
    _invalidate_downstream(result, stage)
    result["stages"][stage]["status"] = (
        "draft" if result["stages"][stage].get("content") is not None else "pending"
    )
    result["current_stage"] = stage
    result["status"] = "in_progress"
    return result


def resume_longform_state(state: dict[str, Any]) -> dict[str, Any]:
    """恢复点：返回当前应处理阶段与所有待处理/过期阶段。"""
    stages = state.get("stages") or {}
    pending = [
        stage
        for stage in LONGFORM_STAGE_ORDER
        if str((stages.get(stage) or {}).get("status") or "") in {"draft", "stale"}
    ]
    next_needed = next(
        (
            stage
            for stage in LONGFORM_STAGE_ORDER
            if str((stages.get(stage) or {}).get("status") or "")
            not in {"approved", "locked"}
        ),
        None,
    )
    return {
        "current_stage": next_needed or state.get("current_stage"),
        "resume_stage": next_needed,
        "pending_or_stale": pending,
        "completed": state.get("status") == "completed",
    }


def longform_summary(state: dict[str, Any]) -> dict[str, Any]:
    stages = state.get("stages") or {}
    return {
        "schema_version": state.get("schema_version"),
        "story_id": state.get("story_id"),
        "title": state.get("title"),
        "status": state.get("status"),
        "current_stage": state.get("current_stage"),
        "stages": {
            stage: {
                "label": (stages.get(stage) or {}).get("label"),
                "status": (stages.get(stage) or {}).get("status"),
                "version": (stages.get(stage) or {}).get("version"),
                "content_hash": (stages.get(stage) or {}).get("content_hash"),
                "review_note": (stages.get(stage) or {}).get("review_note"),
            }
            for stage in LONGFORM_STAGE_ORDER
        },
    }
