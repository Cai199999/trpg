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
GUIDE_ACTIONS = ("info", "npc", "consequence", "deny")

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


def choose_guidance_action(
    strategy: str,
    *,
    npc_available: bool = False,
    consequence_available: bool = False,
) -> str:
    """把五级提示映射到 SENNA 的引导动作：信息 → NPC → 后果。"""
    if strategy in {"none", "nudge", "standard", "story"}:
        return "info"
    if strategy == "spotlight":
        return "npc" if npc_available else "info"
    if strategy == "escalate":
        if consequence_available:
            return "consequence"
        if npc_available:
            return "npc"
        return "info"
    return "info"


def pick_guidance_npc(
    run_sheet: dict[str, Any] | None, state: dict[str, Any] | None
) -> dict[str, Any] | None:
    """选一个当前信任最高的 NPC；没有信任记录时取第一个 NPC。"""
    npcs = [
        item
        for item in (run_sheet or {}).get("npcs", [])
        if isinstance(item, dict) and str(item.get("name") or "").strip()
    ]
    if not npcs:
        return None
    trust_map = (state or {}).get("npc_trust") or {}
    if not isinstance(trust_map, dict):
        trust_map = {}
    return max(
        npcs,
        key=lambda item: int(trust_map.get(str(item.get("id") or ""), 0)),
    )


def consequence_available(node: dict[str, Any] | None) -> bool:
    guidance = _guidance(node)
    return bool(
        guidance.get("hardcore")
        or (node or {}).get("failure_effects")
        or (node or {}).get("death_risk")
        or (node or {}).get("combat")
    )


def render_guidance_action(
    action: str,
    hint_text: str,
    *,
    node: dict[str, Any] | None = None,
    npc: dict[str, Any] | None = None,
) -> str:
    """把引导动作渲染成玩家可见文本；不新增事实，只换叙述入口。"""
    text = str(hint_text or "").strip()
    if action == "npc" and npc is not None:
        name = str(npc.get("name") or "NPC").strip()
        return f"「{name}」提醒你：{text}" if text else ""
    if action == "consequence":
        hard = str(_guidance(node).get("hardcore") or "").strip()
        return f"（世界后果）{hard or '危险正在靠近，时间不多了。'}"
    if action == "deny":
        return f"（世界阻止）{text}" if text else ""
    return f"（提示）{text}" if text else ""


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
