"""叙事鉴权：玩家频道的 GM 叙事不得直接泄露秘密原文或节点 ID。

这是最后一道代码护栏；Prompt 仍要求 Agent 只做引导，不主动推进真相。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class GuardResult:
    text: str
    issues: list[str] = field(default_factory=list)


class NarrationGuard:
    def inspect(
        self,
        text: str,
        run_sheet: dict[str, Any] | None,
        private_terms: list[str] | None = None,
    ) -> GuardResult:
        run_sheet = run_sheet or {}
        sanitized = text or ""
        issues: list[str] = []

        # 角色暗线只属于该玩家、Agent 与 GM，不得进入公开叙事。
        for term in private_terms or []:
            term = str(term or "").strip()
            if term and term in sanitized:
                sanitized = sanitized.replace(term, "……")
                issues.append("character_secret_line")

        for npc in run_sheet.get("npcs", []):
            secret = str(npc.get("secret", "") or "").strip()
            if secret and secret in sanitized:
                sanitized = sanitized.replace(secret, "……")
                issues.append(f"npc_secret:{npc.get('id', '')}")

        for node in run_sheet.get("key_nodes", []):
            node_id = str(node.get("id", "") or "").strip()
            if node_id and node_id in sanitized:
                sanitized = sanitized.replace(node_id, "某处")
                issues.append(f"node_id:{node_id}")

        # 结局摘要只在房间结束后才允许被直接说出。
        return GuardResult(text=sanitized, issues=issues)
