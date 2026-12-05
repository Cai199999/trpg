"""卡关引导策略：把“随手提示”升级为可枚举、可计次的五级策略。

策略只决定“提示用哪段已有内容、算第几次尝试”，不改变规则、路由或叙事：

- nudge     软引导：复用叙事末尾已经生成的提示（不新增文本）；
- standard  标准提示：节点 guidance.standard；
- story     剧情提示：节点 guidance.story；
- spotlight 聚焦提示：点名当前节点目标 + 已有提示；
- escalate  升级提示：优先 guidance.hardcore；没有则退回剧情/标准提示。

每次提示同一节点计数 +1；节点推进后清零。达到阈值后由 GameService
发出 guide.exhausted 事件，供调试快照与只读诊断使用（暂不自动重规划）。
"""

from __future__ import annotations

from typing import Any

GUIDE_STRATEGIES = ("none", "nudge", "standard", "story", "spotlight", "escalate")

GUIDE_LABELS = {
    "none": "无提示",
    "nudge": "软引导",
    "standard": "标准提示",
    "story": "剧情提示",
    "spotlight": "聚焦目标",
    "escalate": "升级提示",
}


def choose_guide_strategy(attempt: int, *, has_pending_hint: bool = False) -> str:
    """按“本节点已提示次数”选择下一级策略；attempt 从 0 开始。"""
    if has_pending_hint:
        return "nudge"
    if attempt <= 0:
        return "standard"
    if attempt == 1:
        return "story"
    if attempt == 2:
        return "spotlight"
    return "escalate"


def _guidance(node: dict[str, Any] | None) -> dict[str, Any]:
    guidance = (node or {}).get("guidance")
    return guidance if isinstance(guidance, dict) else {}


def _first_text(guidance: dict[str, Any], keys: tuple[str, ...]) -> str:
    for key in keys:
        text = str(guidance.get(key) or "").strip()
        if text:
            return text
    return ""


def hint_text_for(
    node: dict[str, Any] | None,
    strategy: str,
    *,
    pending_text: str = "",
) -> str:
    """取当前策略下可用的提示正文；全部为空时返回空串（不强行编造）。"""
    guidance = _guidance(node)
    if strategy == "nudge":
        return pending_text.strip() or _first_text(guidance, ("standard", "story"))
    if strategy == "standard":
        return _first_text(guidance, ("standard", "story", "hardcore"))
    if strategy == "story":
        return _first_text(guidance, ("story", "standard", "hardcore"))
    if strategy == "spotlight":
        base = _first_text(guidance, ("story", "standard", "hardcore"))
        title = str((node or {}).get("title") or "").strip()
        if title and base:
            return f"当前目标是「{title}」。{base}"
        return base
    if strategy == "escalate":
        return _first_text(guidance, ("hardcore", "story", "standard"))
    return ""
