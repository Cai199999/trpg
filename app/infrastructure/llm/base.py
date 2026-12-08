from dataclasses import dataclass, field
from typing import Any, Protocol

from app.config import settings


@dataclass
class LLMResult:
    narration: str
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    # 规划阶段的附加信息，例如 Mock 选中的 stage_id。
    meta: dict[str, Any] = field(default_factory=dict)
    # 真实模型的 token 用量（Mock 为 None）。
    usage: dict[str, Any] | None = None


class LLMClient(Protocol):
    def respond(self, context: dict[str, Any]) -> LLMResult: ...


def reasoning_effort_param(phase: str = "") -> dict[str, str]:
    """返回 v4 推理模型的 ``reasoning_effort`` 参数。

    ``phase`` 为 GM 阶段（plan/narrate）时可被专用配置覆盖；
    空值表示使用服务端默认。仅接受模型文档声明的 low/high/max，
    其他值直接忽略，避免把配置错误变成 400。
    """
    stage_effort = (
        str(
            {
                "plan": settings.llm_plan_reasoning_effort,
                "narrate": settings.llm_narrate_reasoning_effort,
            }.get(phase)
            or ""
        )
        .strip()
        .lower()
    )
    if stage_effort in {"low", "high", "max"}:
        return {"reasoning_effort": stage_effort}
    effort = str(settings.llm_reasoning_effort or "").strip().lower()
    if effort in {"low", "high", "max"}:
        return {"reasoning_effort": effort}
    return {}
