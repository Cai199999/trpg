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
    "high": 120,
    "normal": 220,
    "low": 360,
}

INSTRUCTIONS = {
    "high": (
        "场景压力：高。叙事控制在 50–100 字，只写 1–2 段；"
        "只保留最必要的动作、危险与反应，不铺陈环境。"
    ),
    "normal": (
        "场景压力：常规。叙事控制在 100–200 字，只写 2–3 段；"
        "完成一个决策循环即可，不要每轮都展开环境与心理。"
    ),
    "low": (
        "场景压力：过渡/休整。叙事控制在 200–320 字；"
        "允许少量沉浸式描写与关系互动，但仍以一个需要回应的情境收束。"
    ),
}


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


def cap_narration(
    text: str,
    pressure: str | None,
    caps: dict[str, int] | None = None,
) -> str:
    """可选硬截断：优先切在句子边界，避免截断半个句子。"""
    content = str(text or "")
    cap = int((caps or DEFAULT_CAPS).get(_valid(pressure) or "normal", 220))
    if len(content) <= cap:
        return content
    window = content[: cap + 1]
    boundary = max(
        window.rfind(mark) for mark in ("。", "！", "？", "；", "\n", ".", "!", "?")
    )
    if boundary >= int(cap * 0.55):
        return content[: boundary + 1].rstrip()
    return content[:cap].rstrip() + "……"
