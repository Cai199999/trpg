from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass
class LLMResult:
    narration: str
    tool_calls: list[dict[str, Any]] = field(default_factory=list)


class LLMClient(Protocol):
    def respond(self, context: dict[str, Any]) -> LLMResult: ...
