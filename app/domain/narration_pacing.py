"""叙事节奏：由 scene_pressure 决定叙事长度与决策密度提示。

边界：
- 只读场景/节点/状态，不改规则；
- 压力档位由内容显式声明或节点类型推导；
- 引擎可选的硬截断只在句子边界发生，避免切半句。
"""

from __future__ import annotations

from typing import Any

PRESSURES = ("low", "normal", "high")

DEFAULT_CAPS = {
    "high": 100,
    "normal": 180,
    "low": 280,
}

INSTRUCTIONS = {
    "high": (
        "场景压力：高。叙事控制在 50–80 字，只写 1–2 段；"
        "只保留最必要的动作、危险与反应；不写环境铺陈、比喻或心理独白。"
    ),
    "normal": (
        "场景压力：常规。叙事控制在 90–160 字，只写 2 段；"
        "优先写线索、危险、NPC 反应与可操作信息；"
        "氛围描写最多一个感官细节，不要连续比喻或环境铺陈。"
    ),
    "low": (
        "场景压力：过渡/休整。叙事控制在 180–260 字；"
        "允许少量关系互动，但仍以可行动的信息为主，"
        "不要用大段环境描写填充长度。"
    ),
}

ENDING_INSTRUCTION = (
    "这是本局结局叙事，优先于基础提示中的问句与场景压力要求。"
    "用一段完整的收束落到具体场景、人物反应与最后一个画面，"
    "呼应本局的关键选择与代价；不要提出下一步问题，不要列选项，"
    "也不要宣布游戏结束或提示点击反馈。"
)


def _valid(value: Any) -> str | None:
    text = str(value or "").strip().lower()
    return text if text in PRESSURES else None


def scene_pressure_for(
    node: dict[str, Any] | None,
    scene: dict[str, Any] | None,
    state: dict[str, Any] | None = None,
    phase: str = "",
) -> str:
    """推导当前压力档位；内容显式声明优先，其次看节点类型。"""
    explicit = _valid((scene or {}).get("pressure"))
    if explicit:
        return explicit
    if node:
        explicit = _valid(node.get("pressure"))
        if explicit:
            return explicit
        if node.get("combat"):
            return "high"
        if str(node.get("kind") or "") == "recovery":
            return "low"
        if not (node.get("links") or []):
            # 无出口的关键节点视为终局对峙。
            return "high"
    if phase == "start":
        return "normal"
    return "normal"


def pressure_instruction(pressure: str | None) -> str:
    return INSTRUCTIONS.get(_valid(pressure) or "normal", INSTRUCTIONS["normal"])


_SENTENCE_ENDS = ("。", "！", "？", "；", "\n", ".", "!", "?")
_CLAUSE_ENDS = ("，", ",", "、", "：", ":", "—")
_CLOSING_MARKS = "”’」』）)】] \t\r\n"


def _extend_closing(content: str, end: int) -> int:
    while end < len(content) and content[end] in _CLOSING_MARKS:
        end += 1
    return end


def cap_text(text: str, cap: int) -> str:
    """按字数截断：优先切在句界，其次修饰/分句边界，句尾保持完整。"""
    content = str(text or "")
    cap = max(1, int(cap))
    if len(content) <= cap:
        return content
    window = content[: cap + 1]
    boundary = max(window.rfind(mark) for mark in _SENTENCE_ENDS)
    if boundary >= int(cap * 0.55):
        end = _extend_closing(content, boundary + 1)
        return content[:end].rstrip()
    if boundary >= max(1, int(cap * 0.3)):
        end = _extend_closing(content, boundary + 1)
        return content[:end].rstrip()
    clause = max(window.rfind(mark) for mark in _CLAUSE_ENDS)
    if clause >= max(1, int(cap * 0.3)):
        kept = content[:clause].rstrip()
        if kept:
            return kept + "。"
    kept = content[:cap].rstrip(" \t\r\n，,、：:；;—-")
    if not kept:
        kept = content[:cap]
    if kept.endswith(("。", "！", "？", "；", ".", "!", "?")):
        return kept
    return kept + "。"


def cap_narration(
    text: str,
    pressure: str | None,
    caps: dict[str, int] | None = None,
) -> str:
    """按场景压力截断；具体上限由调用方配置。"""
    cap = int((caps or DEFAULT_CAPS).get(_valid(pressure) or "normal", 220))
    return cap_text(text, cap)
