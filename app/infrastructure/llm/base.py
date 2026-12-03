from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass
class LLMResult:
    narration: str
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    # 规划阶段的附加信息，例如 Mock 选中的 stage_id。
    meta: dict[str, Any] = field(default_factory=dict)


class LLMClient(Protocol):
    def respond(self, context: dict[str, Any]) -> LLMResult: ...
