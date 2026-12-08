from app.application.eval_service import (
    SCENARIOS,
    SCENARIOS_BY_KEY,
    EvalRunner,
    report_markdown,
)
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.infrastructure.llm.base import LLMResult
from app.infrastructure.llm.mock import MockLLMClient


class NoResolveMockLLM(MockLLMClient):
    """模拟真实 LLM 漏掉 resolve_node 的情况，验证确定性兜底。"""

    def respond(self, context: dict) -> LLMResult:
        result = super().respond(context)
        if context.get("phase") == "plan":
            result.tool_calls = [
                call for call in result.tool_calls if call.get("tool") != "resolve_node"
            ]
        return result


class UsageLLM:
    """记录一次带 token 用量的假 LLM，验证指标采集。"""

    def respond(self, context: dict) -> LLMResult:
        return LLMResult(
            narration="测试叙事",
            usage={
                "prompt_tokens": 3,
                "completion_tokens": 4,
                "total_tokens": 7,
            },
        )


def test_eval_harness_runs_all_mock_scenarios() -> None:
    report = EvalRunner(llm_factory=MockLLMClient).run(repeats=1)

    assert report["summary"]["rooms"] == len(SCENARIOS)
    assert report["summary"]["completion_rate"] == 1.0
    assert report["summary"]["errors"] == 0
    assert report["summary"]["llm_errors"] == 0
    assert report["summary"]["secret_leaks"] == 0
    assert report["summary"]["node_leaks"] == 0
    assert report["summary"]["ending_leaks"] == 0
    assert report["summary"]["dm_leaks"] == 0
    assert report["summary"]["checks_missing_state"] == 0

    for scenario in report["scenarios"]:
        room = scenario["rooms"][0]
        assert room["completed"] is True
        assert room["checks"] >= 1
        assert room["llm_errors"] == 0
        # 三个场景都应按 5 个实际节点推进，不因 LLM 提前结算而跳关。
        assert room["turns"] >= 6
        assert room["extra_turns"] == 0

    markdown = report_markdown(report)
    assert "真实 E2E 评测报告" in markdown
    assert "custom" in markdown
    assert "coc" in markdown
    assert "dnd" in markdown


def test_eval_ignores_premature_node_resolution() -> None:
    """Mock 在 DnD 第二轮会尝试结算不匹配的节点，必须被校验拦住。"""
    report = EvalRunner(llm_factory=MockLLMClient).run(
        [SCENARIOS_BY_KEY["dnd"]], repeats=1
    )
    room = report["scenarios"][0]["rooms"][0]

    assert room["completed"] is True
    assert room["turns"] >= 6
    assert room["tool_failures"] == 0


def test_eval_auto_resolves_when_llm_omits_node_tool() -> None:
    report = EvalRunner(llm_factory=NoResolveMockLLM).run(
        [SCENARIOS_BY_KEY["custom"]], repeats=1
    )
    room = report["scenarios"][0]["rooms"][0]

    assert room["completed"] is True
    assert room["auto_resolved_nodes"] >= 1
    assert room["secret_leaks"] == []
    assert room["node_leaks"] == []


def test_eval_harness_collects_usage() -> None:
    runner = EvalRunner(llm_factory=UsageLLM)
    # 直接验证包装器，不依赖 Mock 脚本。
    wrapped = runner.llm_factory()
    assert wrapped is not None
    from app.application.eval_service import InstrumentedLLM

    instrumented = InstrumentedLLM(wrapped)
    result = instrumented.respond({"phase": "narrate"})
    assert result.narration == "测试叙事"
    assert instrumented.total_tokens == 7
    assert instrumented.prompt_tokens == 3
    assert instrumented.completion_tokens == 4
    assert instrumented.calls[0]["tool_calls"] == 0


def test_continuation_action_targets_current_node() -> None:
    profile = next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "coc"
    )
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="coc7e",
            content_pack_id="core_coc7e",
            module_id="the_thirteenth_bell",
            character={"source": "pregen", "id": "reporter"},
        )
    )

    action = EvalRunner()._continuation_action(room_id)

    # 固定动作耗尽后应回到“当前节点”继续，而不是反复泛化推进。
    assert "钟楼外的抓痕" in action
    assert EvalRunner()._continuation_action(999999) == "我继续推进当前目标"
