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
    COC_SKILL_LABELS,
    is_skill_removed,
    removed_skills,
    skill_base,
)
from app.domain.intent_labels import INTENT_LABELS

CHARACTERISTIC_KEYS = {"str", "con", "siz", "dex", "app", "int", "pow", "edu"}

INTENTS: dict[str, dict[str, Any]] = {
    "sense_motive": {
        "label": "察言观色/判断隐瞒",
        "skills": ("psychology",),
        "attributes": ("pow", "int"),
        "keywords": (
            "隐瞒",
            "说谎",
            "撒谎",
            "情绪",
            "心理",
            "动机",
            "察言观色",
            "是否在",
            "判断他",
            "判断她",
            "态度",
            "反应",
        ),
    },
    "listen_eavesdrop": {
        "label": "聆听/偷听",
        "skills": ("listen",),
        "attributes": ("pow", "int"),
        "keywords": (
            "聆听",
            "倾听",
            "偷听",
            "旁听",
            "听他们",
            "听声",
            "听钟",
            "动静",
            "声音",
        ),
    },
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


# 技能召回用的语义提示：只用于“把行动文本映射到候选技能”，
# 不决定成功/失败；真正的检定仍由 CheckService 与骰子层执行。
SKILL_KEYWORDS: dict[str, tuple[str, ...]] = {
    "psychology": ("心理", "隐瞒", "说谎", "撒谎", "情绪", "动机", "态度", "察言观色"),
    "spot_hidden": ("观察", "查看", "搜查", "调查", "痕迹", "线索", "侦查"),
    "listen": ("聆听", "倾听", "听声", "动静", "声音"),
    "track": ("追踪", "脚印", "足迹"),
    "persuade": ("说服", "劝说", "交涉", "谈判", "沟通"),
    "fast_talk": ("话术", "套话", "糊弄", "骗过"),
    "charm": ("魅惑", "讨好", "友善", "安慰"),
    "intimidate": ("恐吓", "威胁", "逼问"),
    "stealth": ("潜行", "躲藏", "悄悄"),
    "climb": ("攀爬", "翻越", "爬上"),
    "first_aid": ("急救", "包扎", "止血"),
    "medicine": ("医学", "诊断", "治疗"),
    "occult": ("神秘学", "仪式", "符文", "咒文"),
    "library_use": ("图书馆", "查资料", "档案", "文献"),
    "locksmith": ("开锁", "锁匠", "撬锁"),
    "drive_auto": ("开车", "驾驶汽车"),
    "electrical_repair": ("电气", "电路"),
    "mechanical_repair": ("机械", "维修"),
    "navigate": ("导航", "辨向"),
    "swim": ("游泳",),
    "jump": ("跳跃", "跳过"),
    "dodge": ("闪避", "躲开"),
    "fighting_brawl": ("格斗", "搏斗", "拳", "打斗"),
    "firearms_handgun": ("手枪", "开枪"),
    "firearms_rifle_shotgun": ("步枪", "霰弹枪"),
    "accounting": ("查账", "账本", "财务", "会计"),
    "appraise": ("估价", "鉴定", "值多少"),
    "law": ("法律", "条文"),
    "history": ("历史", "史料"),
    "natural_world": ("博物", "动植物"),
    "science": ("科学", "实验", "分析"),
    "photography": ("拍照", "摄影"),
    "disguise": ("伪装", "乔装"),
    "sleight_of_hand": ("妙手", "扒窃", "偷东西"),
    "ride": ("骑马", "骑术"),
    "pilot": ("驾驶飞机", "飞行器"),
    "operate_heavy_machinery": ("重型机械", "起重机"),
    "anthropology": ("人类学", "民俗"),
    "archaeology": ("考古", "遗迹"),
    "art_craft": ("艺术", "手艺", "绘画"),
    "credit_rating": ("信用", "人脉"),
    "language_other": ("外语", "方言"),
}

CHARACTERISTIC_ORDER: tuple[str, ...] = (
    "str",
    "con",
    "siz",
    "dex",
    "app",
    "int",
    "pow",
    "edu",
)


def _known_skill(sheet: dict[str, Any], skill_id: str) -> bool:
    if not skill_id:
        return False
    if skill_id in COC_SKILL_IDS:
        return True
    return skill_id in (sheet.get("skills") or {}) or skill_id in (
        sheet.get("skill_labels") or {}
    )


def _skill_label(sheet: dict[str, Any], skill_id: str) -> str:
    labels = sheet.get("skill_labels") or {}
    return str(labels.get(skill_id) or COC_SKILL_LABELS.get(skill_id) or skill_id)


def _attribute_value(sheet: dict[str, Any], key: str) -> int:
    values = sheet.get("characteristics") or sheet.get("attributes") or {}
    try:
        return int(values.get(key, 50) or 50)
    except (TypeError, ValueError):
        return 50


def _intent_id_for(args: dict[str, Any], action: str) -> str | None:
    # 行动原文优先：模型偶尔会把 intent 标错（如把“听人闲聊”标成 social），
    # 行动文本的语义更接近玩家真实意图。
    action_intent = infer_intent(action)
    if action_intent:
        return action_intent
    requested = str(args.get("intent") or "").strip()
    if requested in INTENT_LABELS:
        requested = ""
    if requested in INTENTS:
        return requested
    if requested:
        inferred = infer_intent(requested)
        if inferred:
            return inferred
    return None


def _candidate_skills(
    sheet: dict[str, Any],
    action: str,
    intent_id: str | None,
    requested: str,
) -> list[str]:
    """召回本次行动可能对应的技能，返回按“最容易过”排序前的候选。"""
    intent = INTENTS.get(intent_id) if intent_id else None
    candidates: list[str] = []
    seen: set[str] = set()

    def add(skill_id: str) -> None:
        if not skill_id or skill_id in seen:
            return
        if not _known_skill(sheet, skill_id):
            return
        if is_skill_removed(sheet, skill_id):
            return
        if skill_base(sheet, skill_id) <= 0:
            return
        seen.add(skill_id)
        candidates.append(skill_id)

    if intent:
        for skill_id in intent["skills"]:
            add(skill_id)
        # 意图已给出语义边界时，只在意图技能内选最高值；
        # 不把“观察”这类泛词扩成所有侦查技能，避免心理学被侦查顶掉。
        if candidates:
            if (
                requested
                and requested not in COC_SKILL_IDS
                and _known_skill(sheet, requested)
            ):
                add(requested)
            elif requested and requested not in intent["skills"]:
                # 模型显式点了意图外的技能，只有该技能确实与行动文本
                # 语义匹配时才纳入；否则保留“不能用格斗解读符文”的边界。
                label = _skill_label(sheet, requested)
                words = SKILL_KEYWORDS.get(requested, ())
                text = str(action or "")
                if (label and label in text) or any(word in text for word in words):
                    add(requested)
            return candidates
    # 显式技能只有在“没有意图”或“属于该意图”时才参与竞争；
    # 否则保留规则边界：不能用格斗去解读符文。
    if requested and (not intent or requested in intent["skills"]):
        add(requested)
    # 自建技能目录外没有语义标签，模型显式给出时信任模型。
    if requested and requested not in COC_SKILL_IDS and _known_skill(sheet, requested):
        add(requested)

    text = str(action or "")
    if text:
        custom_ids = [
            skill_id
            for skill_id in (sheet.get("skills") or {})
            if skill_id not in COC_SKILL_IDS
        ]
        for skill_id in (*COC_SKILL_IDS, *custom_ids):
            label = _skill_label(sheet, skill_id)
            if label and label in text:
                add(skill_id)
            keywords = SKILL_KEYWORDS.get(skill_id, ())
            if any(word in text for word in keywords):
                add(skill_id)
    return candidates


def resolve_coc_check(
    sheet: dict[str, Any], args: dict[str, Any], action: str = ""
) -> tuple[dict[str, Any], dict[str, Any]]:
    """把检定额度归一为“可执行且最容易过”的参数。

    真实模型只负责提出“想做什么”，这里负责在角色卡内召回语义相关技能，
    并选目标值最高的那个；找不到技能时回退到属性。任何语义不匹配都不再
    以失败返回，避免把内部校验错误暴露给玩家。
    """
    prepared = prepare_check_args(dict(args))
    kind = str(prepared.get("kind") or "skill")
    if kind not in {"skill", "characteristic"}:
        return prepared, {}
    requested = _target(prepared)
    intent_id = _intent_id_for(prepared, action)
    intent = INTENTS.get(intent_id) if intent_id else None

    if kind == "skill":
        candidates = _candidate_skills(sheet, action, intent_id, requested)
        if candidates:
            best = max(
                candidates,
                key=lambda item: (
                    skill_base(sheet, item),
                    -candidates.index(item),
                ),
            )
            prepared["kind"] = "skill"
            prepared["skill"] = best
            for key in ("target_key", "ability", "attack", "spell"):
                prepared.pop(key, None)
            return prepared, {
                "resolved": True,
                "requested": requested,
                "skill": best,
                "intent": intent_id or "",
                "candidates": candidates,
            }
        # 没有可用技能：退到属性检定，而不是抛错。
        kind = "characteristic"

    allowed = [
        key
        for key in ((intent or {}).get("attributes") or CHARACTERISTIC_ORDER)
        if key in CHARACTERISTIC_ORDER
    ]
    if not allowed:
        allowed = list(CHARACTERISTIC_ORDER)
    if not intent and requested in CHARACTERISTIC_ORDER:
        best_attr = requested
    else:
        best_attr = max(
            allowed,
            key=lambda item: (
                _attribute_value(sheet, item),
                -CHARACTERISTIC_ORDER.index(item),
            ),
        )
    prepared["kind"] = "characteristic"
    prepared["skill"] = best_attr
    for key in ("target_key", "ability", "attack", "spell"):
        prepared.pop(key, None)
    return prepared, {
        "resolved": True,
        "requested": requested,
        "attribute": best_attr,
        "intent": intent_id or "",
    }


def removed_skill_ids(sheet: dict[str, Any]) -> set[str]:
    """暴露给测试/审计的已删除技能集合。"""
    return removed_skills(sheet)
