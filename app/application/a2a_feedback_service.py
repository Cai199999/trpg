"""A2A 反馈：调用方 / 人工 / 系统对一次 Agent 调用的裁决。

边界：
- 反馈只写事件，不直接改游戏状态；
- verdict 只有 accept / revise / reject；
- 反馈必须带 request_id，能追溯到具体请求；
- 模型反馈只作建议，人工反馈优先。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.domain.errors import GameError
from app.infrastructure.db.models import Room
from app.infrastructure.db.repository import GameRepository

VERDICTS = frozenset({"accept", "revise", "reject"})
SOURCES = frozenset({"caller", "human", "check_model", "system"})


class A2AFeedbackService:
    def __init__(self, repo: GameRepository | None = None) -> None:
        self.repo = repo or GameRepository()

    def record(
        self,
        session: Session,
        room: Room,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        verdict = str(payload.get("verdict") or "").strip()
        if verdict not in VERDICTS:
            raise GameError(
                "A2A_FEEDBACK_INVALID",
                f"非法反馈结论：{verdict or '空'}；只支持 accept/revise/reject",
                422,
            )
        request_id = str(payload.get("request_id") or "").strip()
        if not request_id:
            raise GameError("A2A_FEEDBACK_INVALID", "缺少 request_id", 422)

        source = str(payload.get("source") or "human").strip()
        if source not in SOURCES:
            raise GameError(
                "A2A_FEEDBACK_INVALID",
                f"非法反馈来源：{source}",
                422,
            )

        data = {
            "trace_id": str(payload.get("trace_id") or ""),
            "request_id": request_id,
            "from_agent": str(payload.get("from_agent") or ""),
            "to_agent": str(payload.get("to_agent") or ""),
            "task": str(payload.get("task") or ""),
            "verdict": verdict,
            "reason_code": str(payload.get("reason_code") or "other")[:64],
            "reason_text": str(payload.get("reason_text") or "")[:2000],
            "suggested_fix": str(payload.get("suggested_fix") or "")[:2000],
            "source": source,
        }
        event = self.repo.append_event(
            session,
            room,
            "a2a.feedback",
            "system",
            "dm",
            "system",
            None,
            data,
            canon=False,
        )
        return {"recorded": True, "feedback": data, "event_seq": event.seq}
