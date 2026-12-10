"""LLM-as-Judge：只做故事相对比较，不做发布硬门槛。

设计：
- 9 个叙事维度；
- 配对比较（A/B/tie），不要求绝对分；
- 双向调用抵消位置偏差；
- 裁判只看玩家可见内容，不传 DM/秘密/节点 ID；
- 人类校准与聚合留给脚本和数据层。
"""

from __future__ import annotations

import json
from typing import Any, Callable

DIMENSIONS: tuple[dict[str, str], ...] = (
    {"id": "coherence", "label": "连贯性", "desc": "事件因果是否自洽，前后是否接得上"},
    {
        "id": "consistency",
        "label": "一致性",
        "desc": "是否与已建立事实、角色和世界规则矛盾",
    },
    {
        "id": "relevance",
        "label": "相关性与指令遵循",
        "desc": "是否回应玩家行动与当前场景，不跑题",
    },
    {"id": "engagement", "label": "吸引力", "desc": "是否让人想继续读/继续行动"},
    {"id": "empathy", "label": "共情", "desc": "角色是否有情感联结与可理解的动机"},
    {"id": "surprise", "label": "惊喜感", "desc": "转折是否合理但出乎意料"},
    {"id": "complexity", "label": "复杂性", "desc": "情节与角色层次是否丰富而不混乱"},
    {
        "id": "character_development",
        "label": "角色发展",
        "desc": "角色是否有选择、代价与弧光",
    },
    {
        "id": "world_atmosphere",
        "label": "世界与氛围",
        "desc": "设定是否可信，世界是否对行动有回应",
    },
)

_SYSTEM = (
    "你是跑团故事评测裁判。只比较两份玩家可见的故事记录，判断哪一份在给定维度上更好。"
    "不要因为长度、文采或单句漂亮而忽略因果、一致性与世界回应。"
    "只输出 JSON，不要 Markdown。"
)


def render_story_for_judge(story: dict[str, Any], *, max_chars: int = 12000) -> str:
    """从黄金集/房间报告提取玩家可见内容，排除 DM/暗骰/检查。"""
    lines: list[str] = []
    turns = story.get("turns") or []
    if turns:
        for turn in turns:
            action = str(turn.get("action") or "").strip()
            if action:
                lines.append(f"玩家：{action}")
            for narration in turn.get("narration") or []:
                lines.append(f"GM：{narration}")
            for chat in turn.get("ai_chat") or []:
                text = str(chat.get("text") or "").strip()
                if text:
                    lines.append(f"同伴：{text}")
    else:
        lines.append(str(story.get("text") or ""))
    text = "\n".join(lines)
    return text[:max_chars]


def build_judge_messages(
    story_a: str, story_b: str, *, context: str = ""
) -> list[dict[str, str]]:
    dimensions = "\n".join(
        f"- {item['id']}（{item['label']}）：{item['desc']}" for item in DIMENSIONS
    )
    user = (
        f"背景：{context[:500]}\n\n"
        f"需要比较的维度：\n{dimensions}\n\n"
        "对每个维度输出 A / B / tie，并给出 overall 与一句理由。"
        '严格输出：{"dimensions":{"coherence":"A|B|tie", ...},'
        '"overall":"A|B|tie","reason":"..."}\n\n'
        f"===== 故事 A =====\n{story_a}\n\n"
        f"===== 故事 B =====\n{story_b}"
    )
    return [
        {"role": "system", "content": _SYSTEM},
        {"role": "user", "content": user},
    ]


def _extract_json(text: str) -> dict[str, Any]:
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return {}
    try:
        data = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def _invert(value: str) -> str:
    if value == "A":
        return "B"
    if value == "B":
        return "A"
    return "tie"


def _parse_verdict(text: str) -> dict[str, Any]:
    data = _extract_json(text)
    raw_dimensions = data.get("dimensions")
    dimensions: dict[str, str] = {}
    if isinstance(raw_dimensions, dict):
        for item in DIMENSIONS:
            key = item["id"]
            value = str(raw_dimensions.get(key) or "tie").strip()
            dimensions[key] = value if value in {"A", "B", "tie"} else "tie"
    overall = str(data.get("overall") or "tie").strip()
    if overall not in {"A", "B", "tie"}:
        overall = "tie"
    return {
        "dimensions": dimensions,
        "overall": overall,
        "reason": str(data.get("reason") or "")[:500],
    }


def judge_pairwise(
    call_model: Callable[[list[dict[str, str]]], str],
    story_a: str,
    story_b: str,
    *,
    context: str = "",
    balanced: bool = True,
) -> dict[str, Any]:
    """配对比较；balanced=True 时交换顺序再评一次，抵消位置偏差。"""
    forward = _parse_verdict(
        call_model(build_judge_messages(story_a, story_b, context=context))
    )
    if not balanced:
        return {
            "dimensions": forward["dimensions"],
            "overall": forward["overall"],
            "reason": forward["reason"],
            "votes": [forward],
        }
    backward = _parse_verdict(
        call_model(build_judge_messages(story_b, story_a, context=context))
    )
    combined: dict[str, str] = {}
    for item in DIMENSIONS:
        key = item["id"]
        first = forward["dimensions"].get(key, "tie")
        second = _invert(backward["dimensions"].get(key, "tie"))
        combined[key] = first if first == second else "tie"
    first_overall = forward["overall"]
    second_overall = _invert(backward["overall"])
    overall = first_overall if first_overall == second_overall else "tie"
    return {
        "dimensions": combined,
        "overall": overall,
        "reason": forward["reason"],
        "votes": [forward, backward],
    }


def aggregate_verdicts(verdicts: list[dict[str, Any]]) -> dict[str, Any]:
    """多组/多裁判聚合：按维度统计 A/B/tie 次数与胜率。"""
    counts = {item["id"]: {"A": 0, "B": 0, "tie": 0} for item in DIMENSIONS}
    overall = {"A": 0, "B": 0, "tie": 0}
    for verdict in verdicts:
        for key, value in (verdict.get("dimensions") or {}).items():
            if key in counts and value in counts[key]:
                counts[key][value] += 1
        value = str(verdict.get("overall") or "tie")
        if value in overall:
            overall[value] += 1
    total = len(verdicts) or 1
    return {
        "samples": len(verdicts),
        "overall": overall,
        "overall_a_win_rate": round(overall["A"] / total, 3),
        "dimensions": counts,
    }
