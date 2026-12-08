"""轻量玩家意图分类：纯规则 + 工具信号，不增加任何 LLM 调用。

设计目标只服务于调试归档与引导策略，不参与路由、检定或叙事：
- 优先看玩家原文里的动词/名词；
- 再把本回合实际调用的规则工具作为第二信号；
- 输出标签、置信度、命中的信号词与备选标签，方便诊断 Agent 复核。

标签是粗粒度的，跨规则集通用，不追求语言学上的精确：
combat / investigate / social / move / skill / item / rest / unclassified。

`unclassified` 是一等类别：想象力/无法归类的操作永远走完整工具目录，
分类结果只用于调试、工具目录裁剪与飞轮统计，不参与路由或拒绝判定。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable

# 关键词 → 权重。多字词权重高，单字只做弱信号，避免“打听/打破/打开”互相误伤。
_KEYWORDS: dict[str, dict[str, int]] = {
    "combat": {
        "攻击": 3,
        "射击": 3,
        "开枪": 3,
        "战斗": 3,
        "搏斗": 3,
        "击杀": 3,
        "制服": 2,
        "瞄准": 2,
        "闪避": 2,
        "格挡": 2,
        "投掷": 2,
        "砍": 2,
        "刺": 2,
        "揍": 2,
        "踢": 2,
        "打": 1,
    },
    "investigate": {
        "调查": 3,
        "搜查": 3,
        "搜索": 3,
        "查看": 2,
        "观察": 2,
        "检查": 2,
        "寻找": 2,
        "翻找": 2,
        "探查": 2,
        "窥视": 2,
        "偷听": 2,
        "监听": 2,
        "阅读": 2,
        "研究": 2,
        "分析": 2,
        "打听": 2,
        "查": 1,
        "看": 1,
        "听": 1,
        "找": 1,
        "翻": 1,
        "闻": 1,
    },
    "social": {
        "交谈": 3,
        "对话": 3,
        "说服": 3,
        "欺骗": 3,
        "威胁": 3,
        "恐吓": 3,
        "打招呼": 3,
        "谈判": 3,
        "询问": 2,
        "劝说": 2,
        "撒谎": 2,
        "请求": 2,
        "乞求": 2,
        "安慰": 2,
        "告诉": 2,
        "回答": 2,
        "沟通": 2,
        "问": 1,
    },
    "move": {
        "前往": 3,
        "赶往": 3,
        "撤退": 3,
        "逃跑": 3,
        "走向": 2,
        "进入": 2,
        "离开": 2,
        "上楼": 2,
        "下楼": 2,
        "出发": 2,
        "返回": 2,
        "穿过": 2,
        "进去": 2,
        "跑": 1,
        "走": 1,
        "爬": 1,
    },
    "skill": {
        "开锁": 3,
        "撬锁": 3,
        "潜行": 3,
        "躲藏": 3,
        "攀爬": 3,
        "游泳": 3,
        "驾驶": 3,
        "医疗": 3,
        "急救": 3,
        "追踪": 3,
        "侦查": 3,
        "图书馆": 3,
        "计算机": 3,
        "骑术": 3,
        "跳跃": 2,
        "修理": 2,
        "聆听": 2,
        "机械": 2,
    },
    "item": {
        "撬开": 3,
        "点燃": 3,
        "使用": 2,
        "拿出": 2,
        "掏出": 2,
        "打开": 2,
        "丢弃": 2,
        "捡起": 2,
        "装备": 2,
        "喝下": 2,
        "递给": 2,
        "翻出": 2,
        "吃": 1,
        "撬": 1,
    },
    "rest": {
        "休息": 3,
        "睡觉": 3,
        "冥想": 3,
        "喘口气": 3,
        "等待": 2,
        "停顿": 2,
        "原地": 2,
        "睡": 1,
    },
}

# 工具信号的权重。工具是“已经发生的规则行为”，比原文动词更硬。
_TOOL_WEIGHT = 2.5
_COMBAT_SKILL_MARKERS = (
    "攻击",
    "格斗",
    "斗殴",
    "近战",
    "射击",
    "步枪",
    "手枪",
    "霰弹",
    "弓",
    "枪",
    "刀",
    "剑",
    "斧",
    "闪避",
    "战斗",
)

INTENT_LABELS = (
    "combat",
    "investigate",
    "social",
    "move",
    "skill",
    "item",
    "rest",
    "unclassified",
)

UNCLASSIFIED_LABEL = "unclassified"


def normalize_intent_label(label: str) -> str:
    """历史快照的 ``other`` 与新标签 ``unclassified`` 合并统计。"""
    text = str(label or "").strip()
    return UNCLASSIFIED_LABEL if text in {"", "other"} else text


@dataclass(frozen=True)
class IntentResult:
    """一次意图判断的结构化结果，可直接写入 TurnSnapshot。"""

    label: str
    confidence: float
    signals: list[str] = field(default_factory=list)
    alternatives: list[dict[str, Any]] = field(default_factory=list)

    def to_payload(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "confidence": self.confidence,
            "signals": list(self.signals),
            "alternatives": list(self.alternatives),
        }


def _match_keywords(text: str) -> dict[str, dict[str, Any]]:
    """按标签累计关键词权重，并记录每个标签最早出现的位置用于平局。"""
    scores: dict[str, dict[str, Any]] = {}
    for label, keywords in _KEYWORDS.items():
        score = 0
        earliest = len(text) + 1
        hit: list[str] = []
        for word, weight in keywords.items():
            position = text.find(word)
            if position < 0:
                continue
            score += weight
            earliest = min(earliest, position)
            hit.append(word)
        if score:
            scores[label] = {
                "score": score,
                "earliest": earliest,
                "signals": hit,
            }
    return scores


def _tool_bucket(tool: str, args: dict[str, Any]) -> str | None:
    """把工具调用映射到粗粒度意图；未知工具不投票。"""
    if tool == "move_token":
        return "move"
    if tool == "rest":
        return "rest"
    if tool != "check":
        return None
    kind = str(args.get("kind") or "")
    target = str(
        args.get("skill")
        or args.get("attack")
        or args.get("target_key")
        or args.get("ability")
        or ""
    )
    if kind == "attack" or any(marker in target for marker in _COMBAT_SKILL_MARKERS):
        return "combat"
    return "skill"


def _tool_scores(
    planned_tools: Iterable[dict[str, Any]] | None,
    tool_results: Iterable[dict[str, Any]] | None,
) -> tuple[dict[str, float], list[str]]:
    """只统计真正执行的工具；规划了但失败的调用不算证据。"""
    ok_tools: set[str] = set()
    for item in tool_results or []:
        if item.get("ok"):
            ok_tools.add(str(item.get("tool") or ""))
    scores: dict[str, float] = {}
    signals: list[str] = []
    for call in planned_tools or []:
        tool = str(call.get("tool") or "")
        if not tool:
            continue
        # 没有 tool_results 时（如单测）允许把规划当作证据；
        # 有结果时只信成功的工具。
        if tool_results is not None and tool not in ok_tools:
            continue
        bucket = _tool_bucket(tool, call.get("args") or {})
        if bucket is None:
            continue
        scores[bucket] = scores.get(bucket, 0.0) + _TOOL_WEIGHT
        signals.append(f"tool:{tool}")
    return scores, signals


def classify_intent(
    text: str,
    *,
    input_type: str = "free_text",
    planned_tools: Iterable[dict[str, Any]] | None = None,
    tool_results: Iterable[dict[str, Any]] | None = None,
) -> IntentResult:
    """规则分类；同一个输入永远得到同一个结果，便于回归。"""
    normalized = (text or "").strip()
    if not normalized:
        return IntentResult(label=UNCLASSIFIED_LABEL, confidence=0.0)

    keyword_scores = _match_keywords(normalized)
    tool_scores, tool_signals = _tool_scores(planned_tools, tool_results)

    combined: dict[str, dict[str, Any]] = {}
    for label, info in keyword_scores.items():
        combined[label] = {
            "score": float(info["score"]),
            "earliest": int(info["earliest"]),
            "signals": list(info["signals"]),
        }
    for label, score in tool_scores.items():
        entry = combined.setdefault(
            label, {"score": 0.0, "earliest": len(normalized) + 2, "signals": []}
        )
        entry["score"] += score

    if not combined:
        return IntentResult(label=UNCLASSIFIED_LABEL, confidence=0.2)

    # 主排序看总分；同分时看关键词出现得更早的标签，再按固定顺序稳定输出。
    order = {label: index for index, label in enumerate(INTENT_LABELS)}
    ranked = sorted(
        combined.items(),
        key=lambda item: (-item[1]["score"], item[1]["earliest"], order[item[0]]),
    )
    label, best = ranked[0]
    score = float(best["score"])
    confidence = min(0.95, 0.35 + 0.12 * score)
    if (
        any(signal.startswith("tool:") for signal in tool_signals)
        and label in tool_scores
    ):
        confidence = min(0.95, confidence + 0.05)
    confidence = round(confidence, 2)

    alternatives = [
        {"label": item_label, "score": round(float(item["score"]), 2)}
        for item_label, item in ranked[1:4]
    ]
    return IntentResult(
        label=label,
        confidence=confidence,
        signals=list(best["signals"]) + tool_signals,
        alternatives=alternatives,
    )


def all_intent_labels() -> tuple[str, ...]:
    """基础标签 + 注册表里的影子/启用类别。"""
    from app.application.intent_registry import extended_intent_labels

    return extended_intent_labels(INTENT_LABELS)


def is_known_intent_label(label: str) -> bool:
    from app.application.intent_registry import (
        is_known_intent_label as _is_known_intent_label,
    )

    return _is_known_intent_label(label, INTENT_LABELS)
