"""确定性 GM：按内容包里的 mock 脚本工作，用于无 API Key 的演示与测试。

两阶段：
- phase="plan"：只返回 tool_calls；
- phase="narrate"：按检定四态（大失败/失败/成功/大成功）选择不同叙事。
"""

from __future__ import annotations

from typing import Any

from app.infrastructure.llm.base import LLMResult


class MockLLMClient:
    def respond_stream(self, context: dict[str, Any], on_delta) -> LLMResult:
        result = self.respond(context)
        if result.narration:
            on_delta(result.narration)
        return result

    def respond(self, context: dict[str, Any]) -> LLMResult:
        module = context.get("module") or {}
        script = module.get("mock_script") or {}
        if not script:
            return LLMResult(narration="你们下一步做什么？")

        mode = str(context.get("mode", ""))
        action = str(context.get("action", ""))
        state = context.get("state", {}) or {}
        stages = script.get("stages", [])
        phase = str(
            context.get("phase")
            or ("start" if context.get("mode") == "start" else "narrate")
        )

        if phase == "plan":
            stage = self._find_stage(stages, mode, action, state)
            if stage is None:
                return LLMResult(narration="", tool_calls=[], meta={"stage_id": None})
            return LLMResult(
                narration="",
                tool_calls=list(stage.get("tool_calls", [])),
                meta={"stage_id": stage.get("id")},
            )

        if phase == "start":
            stage = self._find_stage(stages, mode, action, state)
            # 使用房间实例化后的 opening（含本局细节），而不是全局模板。
            opening = (context.get("run_sheet") or {}).get("opening")
            return LLMResult(
                narration=opening or self._pick_narration(stage, None, script)
            )

        if phase == "ending":
            ending = context.get("ending")
            if isinstance(ending, dict):
                text = "\n\n".join(
                    part
                    for part in (
                        str(ending.get("summary") or "").strip(),
                        str(ending.get("epilogue") or "").strip(),
                    )
                    if part
                )
                if text:
                    return LLMResult(narration=text)
            stage = self._find_stage(stages, mode, action, state)
            return LLMResult(narration=self._pick_narration(stage, None, script))

        # phase == "narrate"：优先使用规划阶段选中的 stage。
        planned_id = context.get("planned_stage_id")
        stage = next((item for item in stages if item.get("id") == planned_id), None)
        if stage is None:
            stage = self._find_stage(stages, mode, action, state)
        check_state = context.get("check_state")
        return LLMResult(narration=self._pick_narration(stage, check_state, script))

    def _find_stage(
        self,
        stages: list[dict[str, Any]],
        mode: str,
        action: str,
        state: dict[str, Any],
    ) -> dict[str, Any] | None:
        for stage in stages:
            if self._matches(stage.get("when", {}), mode, action, state):
                return stage
        return None

    def _pick_narration(
        self,
        stage: dict[str, Any] | None,
        check_state: str | None,
        script: dict[str, Any],
    ) -> str:
        if not stage:
            return str(script.get("fallback") or "你们下一步做什么？")
        mapping = stage.get("narration_by_state") or {}
        if check_state and check_state in mapping:
            return str(mapping[check_state])
        return str(
            stage.get("narration") or script.get("fallback") or "你们下一步做什么？"
        )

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
