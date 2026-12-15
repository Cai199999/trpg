"""叙事鉴权：玩家频道的 GM 叙事不得直接泄露秘密原文或节点 ID。

这是最后一道代码护栏；Prompt 仍要求 Agent 只做引导，不主动推进真相。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

# 模型偶尔会用句号收尾；这里补一个开放问句，保证每轮都有行动入口。
DEFAULT_GUIDANCE_QUESTION = "接下来，你们准备怎么做？"
_CLOSING_CHARS = "\"'”’」』）)】] "
# 公开叙事用“你们”；单数“你”只留给私聊/暗线。
_SINGULAR_YOU = re.compile(r"(?<!你)你(?!们)")


@dataclass(frozen=True)
class GuardResult:
    text: str
    issues: list[str] = field(default_factory=list)


class NarrationGuard:
    @staticmethod
    def ensure_question(text: str, question: str = DEFAULT_GUIDANCE_QUESTION) -> str:
        """保证公开叙事最后一句是问句；没有则补一句开放引导。"""
        cleaned = str(text or "").rstrip()
        if not cleaned:
            return question
        tail = cleaned.rstrip(_CLOSING_CHARS)
        if tail.endswith(("？", "?")):
            return cleaned
        return f"{cleaned}\n\n{question}"

    @staticmethod
    def normalize_public_pronouns(text: str) -> str:
        """公开叙事统一用“你们”；私聊/暗线不走这里。"""
        return _SINGULAR_YOU.sub("你们", str(text or ""))

    def inspect(
        self,
        text: str,
        run_sheet: dict[str, Any] | None,
        private_terms: list[str] | None = None,
        blocked_terms: list[str] | dict[str, str] | None = None,
    ) -> GuardResult:
        run_sheet = run_sheet or {}
        sanitized = text or ""
        issues: list[str] = []

        # 角色暗线只属于该玩家、Agent 与 GM，不得进入公开叙事。
        for term in private_terms or []:
            term = str(term or "").strip()
            if term and term in sanitized:
                sanitized = sanitized.replace(term, "一段被隐去的秘密")
                issues.append("character_secret_line")
        # 失败/大失败时不得在叙事里泄露未获得线索的关键词或关键名字。
        # 支持按词指定替换文本（人名替换为“某人”，避免把句子主语变成省略号）。
        if isinstance(blocked_terms, dict):
            term_items = [
                (str(term).strip(), str(replacement or "一段听不清的话"))
                for term, replacement in blocked_terms.items()
                if str(term or "").strip()
            ]
        else:
            term_items = [
                (str(item).strip(), "一段听不清的话")
                for item in (blocked_terms or [])
                if str(item or "").strip()
            ]
        for term, replacement in sorted(
            set(term_items), key=lambda item: len(item[0]), reverse=True
        ):
            if term in sanitized:
                sanitized = sanitized.replace(term, replacement)
                issues.append("withheld_reveal")

        truth = str(run_sheet.get("gm_truth") or "").strip()
        if truth and truth in sanitized:
            sanitized = sanitized.replace(truth, "一段被隐去的真相")
            issues.append("gm_truth")

        for npc in run_sheet.get("npcs", []):
            secret = str(npc.get("secret", "") or "").strip()
            if secret and secret in sanitized:
                sanitized = sanitized.replace(secret, "某个不为人知的秘密")
                issues.append(f"npc_secret:{npc.get('id', '')}")

        for node in run_sheet.get("key_nodes", []):
            node_id = str(node.get("id", "") or "").strip()
            if node_id and node_id in sanitized:
                sanitized = sanitized.replace(node_id, "某处")
                issues.append(f"node_id:{node_id}")

        # 结局摘要只在房间结束后才允许被直接说出。
        # 代词归一放在秘密脱敏之后，避免暗线原文因“你/你们”变化而漏网。
        return GuardResult(
            text=self.normalize_public_pronouns(sanitized),
            issues=issues,
        )
