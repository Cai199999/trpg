"""确定性 GM：按内容包里的 mock 脚本工作，用于无 API Key 的演示与测试。"""

from __future__ import annotations

from typing import Any

from app.infrastructure.llm.base import LLMResult


class MockLLMClient:
    def respond(self, context: dict[str, Any]) -> LLMResult:
        module = context.get("module") or {}
        script = module.get("mock_script") or {}
        if not script:
            return LLMResult(narration="你们下一步做什么？")

        mode = str(context.get("mode", ""))
        action = str(context.get("action", ""))
        state = context.get("state", {}) or {}

        for stage in script.get("stages", []):
            if self._matches(stage.get("when", {}), mode, action, state):
                return LLMResult(
                    narration=str(stage.get("narration", "")),
                    tool_calls=list(stage.get("tool_calls", [])),
                )

        return LLMResult(narration=str(script.get("fallback") or "你们下一步做什么？"))

    def _matches(
        self,
        when: dict[str, Any],
        mode: str,
        action: str,
        state: dict[str, Any],
    ) -> bool:
        if not when:
            return True
        expected_mode = when.get("mode")
        if expected_mode is not None and expected_mode != mode:
            return False

        expected_node = when.get("current_node_id")
        if expected_node is not None and expected_node != state.get("current_node_id"):
            return False

        keywords = when.get("keywords") or []
        if keywords and not any(keyword in action for keyword in keywords):
            return False

        # 每组至少命中一个词；用于“守塔人 + 疑问词”这类复合条件。
        groups = when.get("keyword_groups") or []
        for group in groups:
            if not any(keyword in action for keyword in group):
                return False
        return True
