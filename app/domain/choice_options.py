"""幻象选择结构化：从当前节点 eligible links 生成可达选项。

边界：
- 只生成“文本选项”，不把节点 ID 暴露给模型或玩家；
- 目标节点必须存在；
- 所有选项同目标时标记为 illusion，但仍用于过渡场景；
- 至少一个真实分支的判定由 distinct_targets 表示。
"""

from __future__ import annotations

from typing import Any

from app.domain.story_graph import link_eligible


def build_choice_options(
    run_sheet: dict[str, Any],
    node: dict[str, Any] | None,
    state: dict[str, Any],
    outcome: str,
    action: str,
) -> dict[str, Any]:
    if not node:
        return {
            "options": [],
            "count": 0,
            "distinct_targets": 0,
            "illusion": False,
        }
    nodes = {
        str(item.get("id")): item
        for item in run_sheet.get("key_nodes", [])
        if item.get("id")
    }
    options: list[dict[str, Any]] = []
    for link in node.get("links") or []:
        target = str(link.get("to") or "")
        if not target or target not in nodes:
            continue
        if not link_eligible(link, state, outcome, action):
            continue
        text = str(link.get("bridge") or "").strip()
        if not text:
            title = str(nodes[target].get("title") or "").strip()
            keywords = [str(item) for item in (link.get("keywords") or []) if str(item)]
            if title:
                text = title
            elif keywords:
                text = "前往" + "、".join(keywords)
        text = text or "继续调查"
        options.append(
            {
                "id": f"opt_{len(options) + 1}",
                "text": text[:80],
                "target": target,
            }
        )
    distinct = len({option["target"] for option in options})
    return {
        "options": options,
        "count": len(options),
        "distinct_targets": distinct,
        "illusion": bool(options and distinct == 1),
    }


def public_options(payload: dict[str, Any]) -> list[dict[str, str]]:
    """只保留 id/text，避免节点 ID 进入模型上下文。"""
    return [
        {"id": str(item.get("id") or ""), "text": str(item.get("text") or "")}
        for item in payload.get("options") or []
        if isinstance(item, dict)
    ]
