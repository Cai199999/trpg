"""暴露给 LLM 的工具描述。

ToolSpec 是工具白名单与参数 schema 的单一来源：
- prompt 里的工具目录由它生成；
- 执行前的参数校验用它；
- 规则系统只允许自己声明的工具。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any] = field(
        default_factory=lambda: {"type": "object", "properties": {}}
    )
    handler_key: str = ""
    # 紧凑目录用的短描述；为空时由 prompt 层按 description 首句截断。
    brief: str = ""
