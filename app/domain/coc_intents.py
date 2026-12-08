"""CoC 检定合法性：意图 → 技能候选 → 允许属性。

边界：
- 玩家只描述行动；LLM 只能提议检定参数，最终由引擎校验；
- 规则包没有声明的“技能-属性”组合直接拒绝；
- 未登记技能直接拒绝，不再回退到某个固定目标值；
- 这里只做纯校验，不掷骰、不改状态。
"""

from __future__ import annotations

import re
from typing import Any

from app.domain.coc_skills import (
    COC_SKILL_IDS,
    is_skill_removed,
    removed_skills,
)
from app.domain.intent_labels import INTENT_LABELS

CHARACTERISTIC_KEYS = {"str", "con", "siz", "dex", "app", "int", "pow", "edu"}

INTENTS: dict[str, dict[str, Any]] = {
    "decipher_occult": {
        "label": "解读神秘文本/符文",
        "skills": ("occult", "library_use"),
        "attributes": ("int", "edu"),
        "keywords": ("符文", "解读", "仪式", "咒文", "铭文", "神秘", "古书", "刻字"),
    },
    "investigate_scene": {
        "label": "调查现场",
        "skills": ("spot_hidden", "listen", "track"),
        "attributes": ("int", "dex"),
        "keywords": (
            "调查",
            "观察",
            "搜查",
            "查看",
            "痕迹",
            "抓痕",
            "线索",
            "听他们",
            "旁听",
            "倾听",
            "偷听",
            "听钟",
            "听声",
        ),
    },
    "climb": {
        "label": "攀爬",
        "skills": ("climb",),
        "attributes": ("str", "dex"),
        "keywords": ("攀", "爬", "翻越", "爬上"),
    },
    "stealth": {
        "label": "潜行",
        "skills": ("stealth",),
        "attributes": ("dex",),
        "keywords": ("潜行", "躲藏", "悄悄", "潜入"),
    },
    "social": {
        "label": "社交交涉",
        "skills": ("persuade", "fast_talk", "charm", "intimidate"),
        "attributes": ("app",),
        "keywords": ("说服", "交涉", "谈判", "恐吓", "打听", "询问"),
    },
    "fight": {
        "label": "战斗",
        "skills": ("fighting_brawl",),
        "attributes": ("str", "dex"),
        "keywords": ("攻击", "格斗", "搏斗", "拳", "打"),
    },
    "first_aid": {
        "label": "急救",
        "skills": ("first_aid", "medicine"),
        "attributes": ("int", "dex"),
        "keywords": ("急救", "治疗", "包扎", "伤口"),
    },
}


def infer_intent(text: str) -> str | None:
    """从玩家行动文本推断检定意图；只用于属性检定的合法性兜底。"""
    lowered = str(text or "")
    for intent_id, spec in INTENTS.items():
        if any(keyword in lowered for keyword in spec["keywords"]):
            return intent_id
    return None


def normalize_check_args(args: dict[str, Any]) -> dict[str, Any]:
    """把模型常见写法归一为引擎 id。

    真实模型经常把属性写成 ``DEX``/``STR``，而引擎键是 ``dex``/``str``；
    不归一不仅会被判定“未知属性”，就算放过也会按默认 50 计算。
    """
    normalized = dict(args)
    if str(normalized.get("kind") or "skill") == "characteristic":
        for key in ("skill", "target_key", "ability"):
            value = str(normalized.get(key) or "").strip()
            if value:
                normalized[key] = value.lower()
    return normalized


def _intent_for_action(action: str, target: str, field: str) -> dict[str, Any] | None:
    """按玩家行动文本推断意图；目标必须属于该意图的对应字段。"""
    inferred_id = infer_intent(action)
    spec = INTENTS.get(inferred_id) if inferred_id else None
    if spec and target in spec[field]:
        return spec
    return None


def _target(args: dict[str, Any]) -> str:
    return str(
        args.get("skill")
        or args.get("target_key")
        or args.get("attack")
        or args.get("spell")
        or args.get("ability")
        or ""
    ).strip()


def prepare_check_args(args: dict[str, Any]) -> dict[str, Any]:
    """归一参数，并在意图唯一对应一个技能时补齐缺失的 skill。

    真实模型有时只给 ``{"kind": "skill", "intent": "climb"}``；
    意图到技能是一对一时可以安全补全，多技能意图仍要求模型明确指定。
    """
    prepared = normalize_check_args(args)
    if str(prepared.get("kind") or "skill") != "skill" or _target(prepared):
        return prepared
    requested = str(prepared.get("intent") or "").strip()
    intent_id = requested if requested in INTENTS else ""
    if not intent_id and requested:
        intent_id = infer_intent(requested) or ""
    spec = INTENTS.get(intent_id) if intent_id else None
    skills = list((spec or {}).get("skills") or [])
    if len(skills) == 1:
        prepared["skill"] = skills[0]
    return prepared


def validate_coc_check(
    sheet: dict[str, Any], args: dict[str, Any], action: str = ""
) -> str | None:
    """返回拒绝原因；None 表示合法。"""
    args = prepare_check_args(args)
    kind = str(args.get("kind") or "skill")
    if kind not in {"skill", "characteristic", "opposed", "attack"}:
        return None
    target = _target(args)
    if not target:
        return "缺少检定技能/属性"

    if is_skill_removed(sheet, target):
        return f"技能已删除：{target}"

    requested_intent = str(args.get("intent") or "").strip()
    if requested_intent in INTENT_LABELS:
        # 模型可能把高层类别标签（skill/combat/...）填进检定 intent；
        # 这不是 CoC 检定意图，按“未指定意图”处理，不硬拒。
        requested_intent = ""
    intent_id = requested_intent if requested_intent in INTENTS else ""
    if requested_intent and not intent_id:
        # 模型可能把玩家行动原句直接填进 intent；先按关键词回退，
        # 只有“看起来像意图 id”的未知值才拒绝（如 mystery_intent）。
        intent_id = infer_intent(requested_intent) or ""
        if not intent_id and re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]*", requested_intent):
            return f"未知检定意图：{requested_intent}"
    if not intent_id and kind == "characteristic":
        # 属性检定继续保留旧的行动文本兜底，防止力量解读符文之类的组合。
        intent_id = infer_intent(action) or ""
    intent = INTENTS.get(intent_id) if intent_id else None

    if kind == "skill":
        custom = target in (sheet.get("skill_labels") or {}) or target in (
            sheet.get("skills") or {}
        )
        if target not in COC_SKILL_IDS and not custom:
            return f"未登记技能：{target}"
        if intent is not None and target not in intent["skills"]:
            # 模型可能把 intent 标错（如听人闲聊标成 social）；
            # 先按行动文本推断，若该技能属于推断意图则放行。
            fallback = _intent_for_action(action, target, "skills")
            if fallback is None:
                labels = "、".join(intent["skills"])
                return f"「{intent['label']}」只能使用：{labels}"
            intent = fallback
        return None

    if kind == "characteristic":
        if target not in CHARACTERISTIC_KEYS:
            return f"未知属性：{target}"
        if intent is not None and target not in intent["attributes"]:
            fallback = _intent_for_action(action, target, "attributes")
            if fallback is None:
                labels = "、".join(intent["attributes"])
                return f"「{intent['label']}」只能使用属性：{labels}"
            intent = fallback
        return None

    return None


def removed_skill_ids(sheet: dict[str, Any]) -> set[str]:
    """暴露给测试/审计的已删除技能集合。"""
    return removed_skills(sheet)
