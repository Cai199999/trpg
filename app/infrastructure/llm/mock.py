from typing import Any

from app.infrastructure.llm.base import LLMResult

_NODE_KEYWORDS = {
    "kn_01": ["门", "撬", "推", "力量", "地下"],
    "kn_02": ["日志", "调查", "线索", "找", "读"],
    "kn_03": ["灯", "控制台", "点亮", "开关"],
}


class MockLLMClient:
    """确定性 GM，用于无 API Key 的本地演示与测试。"""

    def respond(self, context: dict[str, Any]) -> LLMResult:
        run_sheet = context["run_sheet"]
        if context["mode"] == "start":
            return LLMResult(narration=run_sheet["opening"])

        action = str(context.get("action", ""))
        state = context.get("state", {})
        if not action:
            return LLMResult(narration="你们下一步做什么？")

        question_words = ("问", "询问", "打听", "在哪", "哪里")
        if "守塔人" in action and any(word in action for word in question_words):
            npc = run_sheet["npcs"][0]
            return LLMResult(narration=npc["reply"])

        current = state.get("current_node_id")
        keywords = _NODE_KEYWORDS.get(current, [])
        if any(word in action for word in keywords):
            if current == "kn_01":
                return LLMResult(
                    narration="你借着手电的光检查铁门。门轴锈死了，但门后有新鲜的抓痕。你用力把门推开，地下室的冷气涌了上来。",
                    tool_calls=[
                        {
                            "tool": "check_skill",
                            "args": {"skill": "athletics", "dc": 50},
                        },
                        {
                            "tool": "move_token",
                            "args": {"token_id": "player", "to": "basement"},
                        },
                        {
                            "tool": "resolve_node",
                            "args": {"node_id": "kn_01", "outcome": "success"},
                        },
                    ],
                )
            if current == "kn_02":
                return LLMResult(
                    narration="你翻开泡过水的日志。最后一页写着：灯不是用来照路的，是用来压住下面的东西。控制台的顺序是红、白、黑。",
                    tool_calls=[
                        {
                            "tool": "check_skill",
                            "args": {"skill": "investigation", "dc": 50},
                        },
                        {
                            "tool": "resolve_node",
                            "args": {"node_id": "kn_02", "outcome": "success"},
                        },
                    ],
                )
            if current == "kn_03":
                return LLMResult(
                    narration="你按日志的顺序拨动开关：红、白、黑。灯塔重新亮起，海底的敲击声停了。天亮时，守塔人还是没有回来。",
                    tool_calls=[
                        {"tool": "check_skill", "args": {"skill": "occult", "dc": 40}},
                        {
                            "tool": "move_token",
                            "args": {"token_id": "player", "to": "top"},
                        },
                        {
                            "tool": "resolve_node",
                            "args": {"node_id": "kn_03", "outcome": "success"},
                        },
                    ],
                )

        return LLMResult(
            narration="你环顾四周。雨声更急了。你可以继续调查、向守塔人提问，或尝试打开某扇门。"
        )
