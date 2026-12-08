"""CoC 7e 技能目录、基础值与职业点规则。

CoC 7e 的角色创建不是“属性点买技能”，而是两套独立预算：

- 职业技能点：由职业公式决定（记者/医生/教授/作家为 EDU×4；
  私家侦探/警探为 EDU×2+DEX×2；士兵为 EDU×2+STR×2）。
  只能加在职业列出的技能与 Credit Rating 上。
- 兴趣技能点：INT×2，可以加在任何技能上（Cthulhu Mythos 除外）。

本模块只提供规则数据和纯函数，不依赖数据库/应用层，方便角色表单、
角色 Agent、导入校验与测试共用。
"""

from __future__ import annotations

from typing import Any

# 技能 id 与项目内已有角色卡保持一致；base 为 CoC 7e 基础值。
# base=None 表示由属性动态推导（见 DYNAMIC_SKILL_BASES）。
COC_SKILL_CATALOG: tuple[dict[str, Any], ...] = (
    {"id": "accounting", "label": "会计", "base": 5},
    {"id": "anthropology", "label": "人类学", "base": 1},
    {"id": "appraise", "label": "估价", "base": 5},
    {"id": "archaeology", "label": "考古学", "base": 1},
    {"id": "art_craft", "label": "艺术/手艺", "base": 5},
    {"id": "charm", "label": "魅惑", "base": 15},
    {"id": "climb", "label": "攀爬", "base": 20},
    {"id": "credit_rating", "label": "信用评级", "base": 0},
    {"id": "cthulhu_mythos", "label": "克苏鲁神话", "base": 0},
    {"id": "disguise", "label": "乔装", "base": 5},
    {"id": "dodge", "label": "闪避", "base": None},
    {"id": "drive_auto", "label": "汽车驾驶", "base": 20},
    {"id": "electrical_repair", "label": "电气维修", "base": 10},
    {"id": "fast_talk", "label": "话术", "base": 5},
    {"id": "fighting_brawl", "label": "格斗（斗殴）", "base": 25},
    {"id": "firearms_handgun", "label": "射击（手枪）", "base": 20},
    {"id": "firearms_rifle_shotgun", "label": "射击（步枪/霰弹枪）", "base": 25},
    {"id": "first_aid", "label": "急救", "base": 30},
    {"id": "history", "label": "历史", "base": 5},
    {"id": "intimidate", "label": "恐吓", "base": 15},
    {"id": "jump", "label": "跳跃", "base": 20},
    {"id": "language_english", "label": "语言（母语）", "base": None},
    {"id": "language_other", "label": "语言（其他）", "base": 1},
    {"id": "law", "label": "法律", "base": 5},
    {"id": "library_use", "label": "图书馆使用", "base": 20},
    {"id": "listen", "label": "聆听", "base": 20},
    {"id": "locksmith", "label": "锁匠", "base": 1},
    {"id": "mechanical_repair", "label": "机械维修", "base": 10},
    {"id": "medicine", "label": "医学", "base": 1},
    {"id": "natural_world", "label": "博物学", "base": 10},
    {"id": "navigate", "label": "导航", "base": 10},
    {"id": "occult", "label": "神秘学", "base": 5},
    {"id": "operate_heavy_machinery", "label": "操作重型机械", "base": 1},
    {"id": "persuade", "label": "说服", "base": 10},
    {"id": "photography", "label": "摄影", "base": 5},
    {"id": "pilot", "label": "驾驶（飞行器）", "base": 1},
    {"id": "psychoanalysis", "label": "精神分析", "base": 1},
    {"id": "psychology", "label": "心理学", "base": 10},
    {"id": "ride", "label": "骑术", "base": 5},
    {"id": "science", "label": "科学", "base": 1},
    {"id": "sleight_of_hand", "label": "妙手", "base": 10},
    {"id": "spot_hidden", "label": "侦查", "base": 25},
    {"id": "stealth", "label": "潜行", "base": 20},
    {"id": "survival", "label": "生存", "base": 10},
    {"id": "swim", "label": "游泳", "base": 20},
    {"id": "throw", "label": "投掷", "base": 20},
    {"id": "track", "label": "追踪", "base": 10},
)

COC_SKILL_IDS: tuple[str, ...] = tuple(item["id"] for item in COC_SKILL_CATALOG)
COC_SKILL_LABELS: dict[str, str] = {
    item["id"]: item["label"] for item in COC_SKILL_CATALOG
}
COC_SKILL_STATIC_BASES: dict[str, int] = {
    item["id"]: int(item["base"])
    for item in COC_SKILL_CATALOG
    if item["base"] is not None
}
DYNAMIC_SKILL_BASES: dict[str, str] = {
    "dodge": "dex//2",
    "language_english": "edu",
}
# 创建阶段不能靠点数提升；导入/特殊奖励除外。
LOCKED_SKILLS = {"cthulhu_mythos"}

# NPC 交涉的四种方式 → CoC 社交技能。
SOCIAL_APPROACH_SKILLS: dict[str, str] = {
    "persuade": "persuade",
    "intimidate": "intimidate",
    "bargain": "fast_talk",
    "comfort": "charm",
}
SOCIAL_APPROACH_ORDER: tuple[str, ...] = (
    "persuade",
    "intimidate",
    "bargain",
    "comfort",
)


def removed_skills(character: dict[str, Any]) -> set[str]:
    """角色主动移除、不再参与检定的技能。"""
    return {
        str(item)
        for item in (character.get("removed_skills") or [])
        if str(item).strip()
    }


def is_skill_removed(character: dict[str, Any], skill_id: str) -> bool:
    return str(skill_id) in removed_skills(character)


def skill_base(character: dict[str, Any], skill_id: str) -> int:
    """返回技能的实际检定基础值。

    卡面没写不等于没有：静态技能查 CoC 7e 基础值，动态技能按属性推导；
    未知/自建技能回退 1。显式移除的技能由检定入口拒绝，不在这里静默给值。
    """
    if is_skill_removed(character, skill_id):
        return 0
    skills = character.get("skills") or {}
    if skill_id in skills:
        try:
            return int(skills[skill_id])
        except (TypeError, ValueError):
            return 0
    if skill_id == "dodge":
        derived = character.get("derived") or {}
        if "dodge" in derived:
            try:
                return int(derived["dodge"])
            except (TypeError, ValueError):
                pass
        return int((character.get("characteristics") or {}).get("dex", 50)) // 2
    if skill_id == "language_english":
        return int((character.get("characteristics") or {}).get("edu", 50))
    return COC_SKILL_STATIC_BASES.get(skill_id, 1)


def social_profile(character: dict[str, Any]) -> dict[str, Any]:
    """四种社交方式的实际目标值，以及卡面最高的推荐方式。"""
    values = {
        approach: skill_base(character, skill_id)
        for approach, skill_id in SOCIAL_APPROACH_SKILLS.items()
    }
    best = max(
        SOCIAL_APPROACH_ORDER,
        key=lambda approach: (
            values.get(approach, 0),
            -SOCIAL_APPROACH_ORDER.index(approach),
        ),
    )
    return {**values, "best": best}


def best_social_approach(character: dict[str, Any]) -> tuple[str, str, int]:
    """按角色卡选择最高的社交方式，返回 (approach, skill_id, value)。"""
    profile = social_profile(character)
    approach = str(profile["best"])
    skill_id = SOCIAL_APPROACH_SKILLS[approach]
    return approach, skill_id, int(profile.get(approach, 0))


# 职业模板。skills 为职业点可投入的技能；credit 为建议信用评级区间
# （官方允许 Keeper 放宽，因此校验只提示、不硬性拒绝）。
COC_OCCUPATIONS: dict[str, dict[str, Any]] = {
    "journalist": {
        "label": "记者",
        "aliases": ("记者", "journalist", "reporter", "news reporter"),
        "formula": "edu4",
        "skills": (
            "photography",
            "disguise",
            "fast_talk",
            "history",
            "language_other",
            "language_english",
            "library_use",
            "persuade",
            "psychology",
            "charm",
        ),
        "credit": (9, 30),
    },
    "doctor": {
        "label": "医生",
        "aliases": ("医生", "doctor", "physician", "外科医生"),
        "formula": "edu4",
        "skills": (
            "first_aid",
            "medicine",
            "psychoanalysis",
            "psychology",
            "science",
            "library_use",
            "language_other",
            "language_english",
            "persuade",
        ),
        "credit": (30, 80),
    },
    "private_investigator": {
        "label": "私家侦探",
        "aliases": ("私家侦探", "侦探", "private investigator", "detective", "pi"),
        "formula": "edu2_dex2",
        "skills": (
            "disguise",
            "law",
            "library_use",
            "psychology",
            "spot_hidden",
            "stealth",
            "firearms_handgun",
            "persuade",
        ),
        "credit": (20, 50),
    },
    "professor": {
        "label": "教授",
        "aliases": ("教授", "professor", "学者", "研究员"),
        "formula": "edu4",
        "skills": (
            "library_use",
            "language_other",
            "language_english",
            "history",
            "science",
            "psychology",
            "persuade",
        ),
        "credit": (20, 70),
    },
    "police_detective": {
        "label": "警探",
        "aliases": (
            "警探",
            "警察",
            "警员",
            "刑警",
            "police detective",
            "police officer",
            "cop",
        ),
        "formula": "edu2_dex2",
        "skills": (
            "law",
            "listen",
            "spot_hidden",
            "psychology",
            "firearms_handgun",
            "fighting_brawl",
            "persuade",
            "drive_auto",
        ),
        "credit": (20, 50),
    },
    "soldier": {
        "label": "士兵",
        "aliases": ("士兵", "军人", "soldier", "veteran", "老兵"),
        "formula": "edu2_str2",
        "skills": (
            "firearms_rifle_shotgun",
            "firearms_handgun",
            "fighting_brawl",
            "dodge",
            "first_aid",
            "stealth",
            "survival",
            "climb",
        ),
        "credit": (9, 30),
    },
    "writer": {
        "label": "作家",
        "aliases": ("作家", "writer", "author", "小说家"),
        "formula": "edu4",
        "skills": (
            "art_craft",
            "history",
            "language_english",
            "library_use",
            "psychology",
            "persuade",
            "occult",
        ),
        "credit": (9, 30),
    },
    "enforcer": {
        "label": "打手/保镖",
        "aliases": (
            "打手",
            "地下打手",
            "保镖",
            "收债人",
            "罪犯",
            "enforcer",
            "thug",
            "bodyguard",
            "criminal",
        ),
        "formula": "edu2_str2",
        "skills": (
            "fighting_brawl",
            "dodge",
            "firearms_handgun",
            "intimidate",
            "stealth",
            "spot_hidden",
            "first_aid",
            "drive_auto",
        ),
        "credit": (9, 30),
    },
    "archaeologist": {
        "label": "考古学家",
        "aliases": ("考古学家", "考古", "archaeologist"),
        "formula": "edu4",
        "skills": (
            "archaeology",
            "history",
            "library_use",
            "spot_hidden",
            "language_other",
            "navigate",
            "mechanical_repair",
            "occult",
        ),
        "credit": (10, 40),
    },
    "occultist": {
        "label": "神秘学家",
        "aliases": (
            "神秘学家",
            "神秘学学者",
            "女巫",
            "巫师",
            "巫术",
            "occultist",
            "witch",
        ),
        "formula": "edu4",
        "skills": (
            "occult",
            "library_use",
            "history",
            "language_other",
            "anthropology",
            "psychology",
            "spot_hidden",
            "charm",
        ),
        "credit": (5, 30),
    },
    "librarian": {
        "label": "图书馆员",
        "aliases": ("图书馆员", "图书管理员", "librarian"),
        "formula": "edu4",
        "skills": (
            "library_use",
            "language_other",
            "language_english",
            "history",
            "occult",
            "spot_hidden",
            "science",
            "psychology",
        ),
        "credit": (10, 30),
    },
    "lawyer": {
        "label": "律师",
        "aliases": ("律师", "lawyer", "attorney"),
        "formula": "edu4",
        "skills": (
            "law",
            "library_use",
            "persuade",
            "psychology",
            "fast_talk",
            "language_english",
            "accounting",
            "spot_hidden",
        ),
        "credit": (30, 80),
    },
    "engineer": {
        "label": "工程师",
        "aliases": ("工程师", "engineer"),
        "formula": "edu4",
        "skills": (
            "mechanical_repair",
            "electrical_repair",
            "science",
            "operate_heavy_machinery",
            "library_use",
            "spot_hidden",
            "navigate",
            "art_craft",
        ),
        "credit": (30, 70),
    },
    "scientist": {
        "label": "科学家",
        "aliases": ("科学家", "scientist"),
        "formula": "edu4",
        "skills": (
            "science",
            "library_use",
            "language_other",
            "language_english",
            "psychology",
            "spot_hidden",
            "medicine",
            "occult",
        ),
        "credit": (20, 60),
    },
    "photographer": {
        "label": "摄影师",
        "aliases": ("摄影师", "摄影", "photographer"),
        "formula": "edu4",
        "skills": (
            "photography",
            "spot_hidden",
            "stealth",
            "psychology",
            "library_use",
            "art_craft",
            "charm",
            "fast_talk",
        ),
        "credit": (10, 30),
    },
    "nurse": {
        "label": "护士",
        "aliases": ("护士", "nurse"),
        "formula": "edu4",
        "skills": (
            "first_aid",
            "medicine",
            "psychology",
            "spot_hidden",
            "listen",
            "persuade",
            "science",
            "psychoanalysis",
        ),
        "credit": (10, 30),
    },
    "artist": {
        "label": "艺术家",
        "aliases": ("艺术家", "画家", "artist"),
        "formula": "edu4",
        "skills": (
            "art_craft",
            "spot_hidden",
            "psychology",
            "charm",
            "history",
            "library_use",
            "photography",
            "language_other",
        ),
        "credit": (9, 30),
    },
    "clergy": {
        "label": "神职人员",
        "aliases": ("神职人员", "牧师", "教士", "clergy", "priest"),
        "formula": "edu4",
        "skills": (
            "library_use",
            "occult",
            "psychology",
            "persuade",
            "history",
            "language_other",
            "listen",
            "charm",
        ),
        "credit": (9, 30),
    },
    "farmer": {
        "label": "农民",
        "aliases": ("农民", "农夫", "farmer"),
        "formula": "edu2_str2",
        "skills": (
            "natural_world",
            "survival",
            "track",
            "mechanical_repair",
            "first_aid",
            "ride",
            "climb",
            "spot_hidden",
        ),
        "credit": (5, 20),
    },
    "mechanic": {
        "label": "机械师",
        "aliases": ("机械师", "技工", "mechanic"),
        "formula": "edu4",
        "skills": (
            "mechanical_repair",
            "electrical_repair",
            "drive_auto",
            "operate_heavy_machinery",
            "spot_hidden",
            "locksmith",
            "fighting_brawl",
            "first_aid",
        ),
        "credit": (9, 30),
    },
    "musician": {
        "label": "音乐家",
        "aliases": ("音乐家", "乐手", "musician"),
        "formula": "edu4",
        "skills": (
            "art_craft",
            "charm",
            "listen",
            "psychology",
            "persuade",
            "spot_hidden",
            "library_use",
            "language_other",
        ),
        "credit": (5, 30),
    },
    "spy": {
        "label": "间谍",
        "aliases": ("间谍", "特工", "spy"),
        "formula": "edu4",
        "skills": (
            "disguise",
            "stealth",
            "psychology",
            "fast_talk",
            "firearms_handgun",
            "locksmith",
            "listen",
            "language_other",
        ),
        "credit": (20, 60),
    },
    "student": {
        "label": "学生",
        "aliases": ("学生", "student"),
        "formula": "edu4",
        "skills": (
            "library_use",
            "language_other",
            "history",
            "science",
            "psychology",
            "spot_hidden",
            "listen",
            "persuade",
        ),
        "credit": (5, 20),
    },
    "undertaker": {
        "label": "殡葬师",
        "aliases": ("殡葬师", "入殓师", "undertaker"),
        "formula": "edu4",
        "skills": (
            "occult",
            "psychology",
            "medicine",
            "first_aid",
            "library_use",
            "persuade",
            "spot_hidden",
            "drive_auto",
        ),
        "credit": (9, 30),
    },
    "investigator": {
        "label": "调查员",
        "aliases": ("调查员", "investigator", "冒险者"),
        "formula": "edu4",
        # 通用调查员不是“所有技能都算职业”，否则职业点/兴趣点会混在一起。
        "skills": (
            "library_use",
            "spot_hidden",
            "psychology",
            "listen",
            "persuade",
            "stealth",
            "first_aid",
            "firearms_handgun",
        ),
        "credit": (0, 99),
    },
}


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def skill_base_values(characteristics: dict[str, Any]) -> dict[str, int]:
    """按属性计算所有技能的基础值。"""
    dex = _int(characteristics.get("dex"), 50)
    edu = _int(characteristics.get("edu"), 50)
    bases = dict(COC_SKILL_STATIC_BASES)
    for skill_id, formula in DYNAMIC_SKILL_BASES.items():
        if formula == "dex//2":
            bases[skill_id] = dex // 2
        elif formula == "edu":
            bases[skill_id] = edu
    return {skill_id: bases.get(skill_id, 0) for skill_id in COC_SKILL_IDS}


def resolve_occupation(text: str | None) -> dict[str, Any]:
    """把角色卡里的中文/英文职业映射到职业模板。

    先匹配标准职业表；未识别的职业走 freeform：保留玩家写的职业名，
    所有技能都可投入职业点，避免自定义职业被系统硬卡死。
    """
    raw = str(text or "").strip()
    lowered = raw.lower()
    if lowered:
        for key, occupation in COC_OCCUPATIONS.items():
            if lowered == key or lowered == occupation["label"].lower():
                return {"key": key, **occupation}
            if any(lowered == alias.lower() for alias in occupation["aliases"]):
                return {"key": key, **occupation}
        # “调查员（地下打手）”这类组合职业：按包含的关键词匹配，
        # 优先长别名，避免“侦探”抢在“私家侦探”前面。
        candidates = sorted(
            (
                (alias.lower(), key, occupation)
                for key, occupation in COC_OCCUPATIONS.items()
                for alias in occupation["aliases"]
                if alias.lower() in lowered
            ),
            key=lambda item: len(item[0]),
            reverse=True,
        )
        if candidates:
            _, key, occupation = candidates[0]
            return {"key": key, **occupation}
    # 未登记职业不强绑“调查员”模板：保留职业名，职业点可用于任意技能，
    # 后续检定只依赖技能/属性，不依赖职业目录。
    return {
        "key": "freeform",
        "label": raw or "调查员",
        "formula": "edu4",
        "skills": tuple(
            skill_id for skill_id in COC_SKILL_IDS if skill_id not in LOCKED_SKILLS
        ),
        "credit": (0, 0),
    }


def occupation_points(characteristics: dict[str, Any], formula: str) -> int:
    edu = _int(characteristics.get("edu"), 0)
    dex = _int(characteristics.get("dex"), 0)
    strength = _int(characteristics.get("str"), 0)
    intelligence = _int(characteristics.get("int"), 0)
    if formula == "edu2_dex2":
        return edu * 2 + dex * 2
    if formula == "edu2_str2":
        return edu * 2 + strength * 2
    if formula == "edu2_int2":
        return edu * 2 + intelligence * 2
    return edu * 4


def personal_points(characteristics: dict[str, Any]) -> int:
    return _int(characteristics.get("int"), 0) * 2


def skill_budget(
    characteristics: dict[str, Any], occupation_text: str | None
) -> dict[str, Any]:
    """返回职业/兴趣两套预算与职业模板。"""
    occupation = resolve_occupation(occupation_text)
    # Credit Rating 是每个职业都必须处理的特殊技能，始终按职业技能统计。
    occupation_skills = list(occupation["skills"])
    if "credit_rating" not in occupation_skills:
        occupation_skills.append("credit_rating")
    return {
        "occupation_key": occupation["key"],
        "occupation_label": occupation["label"],
        "occupation_skills": occupation_skills,
        "occupation_points": occupation_points(characteristics, occupation["formula"]),
        "personal_points": personal_points(characteristics),
        "formula": occupation["formula"],
        "credit_range": list(occupation["credit"]),
        "bases": skill_base_values(characteristics),
    }


def skill_spending(
    skills: dict[str, Any],
    *,
    bases: dict[str, int],
    occupation_skills: list[str] | tuple[str, ...],
) -> dict[str, Any]:
    """计算已花费的职业点/兴趣点。

    说明：CoC 允许兴趣点加到职业技能上，因此严格区分“职业点只能用于
    职业技能”需要记录每一笔分配来源。这里按最终值做保守统计：
    - occupation_spent：职业技能上高于基础值的点数（优先视为职业点）
    - interest_spent：其余技能高于基础值的点数
    校验时使用两者总和不超过职业点+兴趣点。
    """
    occupation_set = set(occupation_skills)
    occupation_spent = 0
    interest_spent = 0
    invalid: list[str] = []
    values: dict[str, int] = {}
    for skill_id, raw in (skills or {}).items():
        try:
            value = int(raw)
        except (TypeError, ValueError):
            invalid.append(f"{skill_id} 必须是整数")
            continue
        base = int(bases.get(skill_id, 0))
        if value < 0 or value > 99:
            invalid.append(f"{skill_id} 必须在 0-99 之间")
        if value < base:
            invalid.append(f"{skill_id} 不能低于基础值 {base}")
        values[skill_id] = value
        gain = max(0, value - base)
        if skill_id in occupation_set:
            occupation_spent += gain
        else:
            interest_spent += gain
    return {
        "occupation_spent": occupation_spent,
        "interest_spent": interest_spent,
        "total_spent": occupation_spent + interest_spent,
        "values": values,
        "invalid": invalid,
    }


def catalog_payload() -> dict[str, Any]:
    """给前端表单/职业下拉使用的序列化数据。"""
    return {
        "skills": [
            {
                "id": item["id"],
                "label": item["label"],
                "base": item["base"],
                "dynamic": item["id"] in DYNAMIC_SKILL_BASES,
            }
            for item in COC_SKILL_CATALOG
        ],
        "occupations": [
            {
                "key": key,
                "label": item["label"],
                "aliases": list(item["aliases"]),
                "skills": list(item["skills"]),
                "formula": item["formula"],
                "credit": list(item["credit"]),
            }
            for key, item in COC_OCCUPATIONS.items()
        ],
        "dynamic_bases": dict(DYNAMIC_SKILL_BASES),
        "locked": sorted(LOCKED_SKILLS),
    }
