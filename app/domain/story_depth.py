"""故事深度结构：角色档案/弧光、事件图、幕与序列、场景简报、伏笔记录。

这是 v4 演进计划的 Phase D0/D1 领域层：
- 所有内容字段从 case_facts/角色/节点数据派生，不写死具体故事名称；
- 对旧 preset 模组保持缺省兼容：缺少新字段时只补齐/报告，不改写既有事实；
- 生成后进入 StoryBlueprint 阶段产物，运行时可投影进场景关键帧；
- 提供确定性 depth_report，供 story_eval 与验收使用。
"""

from __future__ import annotations

import copy
import re
from typing import Any

DEPTH_PROFILE_FIELDS = (
    "public_identity",
    "hidden_identity",
    "traits",
    "desire",
    "fear",
    "flaw",
    "belief",
    "mask",
    "voice",
    "arc",
    "suppressed_pressure",
)


def _text(value: Any, default: str = "") -> str:
    text = str(value or "").strip()
    return text or default


def _character_trait_pool(index: int) -> list[str]:
    pools = (
        ["谨慎", "回避冲突", "重承诺"],
        ["沉默", "固执", "护短"],
        ["敏感", "控制欲", "善于观察"],
    )
    return list(pools[index % len(pools)])


# 角色深度默认文案表：按角色序号轮换，避免两名 NPC 的欲望/恐惧/弱点/口吻雷同。
_NPC_DEPTH_TEMPLATES: tuple[dict[str, str], ...] = (
    {
        "desire": "守住与「{subject}」有关的秘密，同时确认调查者是否会威胁到自己。",
        "fear": "害怕「{cause}」被公开后自己成为替罪者，也怕旧日牵连被翻出。",
        "flaw": "过度自保，习惯先试探再开口。",
        "mask": "用礼貌的回避和反问掩饰紧张。",
        "tone": "克制、试探",
        "line": "关于「{subject}」的事，先别急着下结论，我想看看你拿得出什么证据。",
        "suppressed_pressure": "知道与「{motive}」有关的隐情，却被旧日承诺压住；只能先用试探确认调查者是否可信。",
    },
    {
        "desire": "确认「{place}」的秘密不会牵连到自己，并借调查者之手摆脱牵制。",
        "fear": "害怕旧案被重新翻出，自己当年的沉默被追究。",
        "flaw": "明知关键却因羞愧而迟疑，习惯把决定推给别人。",
        "mask": "用冷淡和简短打断避开核心问题。",
        "tone": "冷淡、简短",
        "line": "有些事不是一句相信就能说清的，你得先拿出能说服我的东西。",
        "suppressed_pressure": "对「{cause}」心知肚明却不敢承认当时在场；被问及时会转移话题，只在信任足够时透露细节。",
    },
    {
        "desire": "让调查者尽快离开「{place}」，别把更多人卷进「{motive}」。",
        "fear": "害怕真相揭开后局势失控，身边人受到牵连。",
        "flaw": "控制欲强，习惯替别人做决定。",
        "mask": "用安排和提醒抢占话语权。",
        "tone": "急促、控制",
        "line": "别在这儿继续挖了，有些事知道得越多越危险。",
        "suppressed_pressure": "知道「{motive}」会害人，却相信压住消息才能保平安；因此常用催促离开来表达不安。",
    },
)

_PROTAGONIST_DEPTH_TEMPLATE: dict[str, str] = {
    "desire": "查明「{subject}」在{place}失踪的真相，并在代价与安全之间作出选择。",
    "fear": "害怕「{cause}」被说破后，自己或关系绑定之人成为下一个被追查的对象。",
    "flaw": "在关键抉择时习惯先保住身边的人，容易回避更难的冲突。",
    "mask": "用冷静和追问掩饰内心的不安。",
    "tone": "冷静、观察敏锐",
    "line": "关于「{subject}」的事，我会把每一条证据都核对清楚。",
    "suppressed_pressure": "清楚揭开「{motive}」会牵连自己重视的关系，却仍被真相与责任推着向前。",
}

# 同一场景中的常见回避句式：两名 NPC 不能都只用同一套回避话术。
NPC_EVASIVE_PHRASES: tuple[str, ...] = (
    "别急着下结论",
    "岔开话题",
    "转移话题",
    "有些事不是",
    "不方便说",
)

# 单节点信息密度上限：按故事档位与幕配置（required_facts + foreshadow_ops）。
SCENE_INFO_DENSITY_LIMITS: dict[str, dict[str, int]] = {
    "story_30": {"default": 6, "act1": 6, "act2": 6, "act3": 6},
    "story_45": {"default": 7, "act1": 7, "act2": 8, "act3": 8},
    "story_60": {"default": 9, "act1": 8, "act2": 10, "act3": 10},
    "story_long": {"default": 12, "act1": 11, "act2": 13, "act3": 14},
}

# 物品归属/获取路径的确定性动词表。
ITEM_OWNERSHIP_VERBS: tuple[str, ...] = (
    "持有",
    "持有者",
    "获得",
    "取得",
    "拾取",
    "拿到",
    "交给",
    "保管",
    "属于",
    "发放",
    "翻出",
    "找到",
    "搜出",
    "取出",
    "拾起",
    "获取",
    "拿走",
    "带走",
)

_TIME_PERIOD_RE = re.compile(
    r"(第[一二三四五六七八九十\d]+(?:夜|晚|天)|次日|黎明|清晨|上午|正午|午后|黄昏|傍晚|入夜|午夜|凌晨|退潮|涨潮|旧夜|当夜|前夜)"
)
_CLOCK_RE = re.compile(r"(?<!\d)([01]?\d|2[0-3])[:：]([0-5]\d)")
_DATE_RE = re.compile(r"(\d{1,2})月(\d{1,2})日")
_RELATIVE_TIME_RE = re.compile(
    r"(?:当日|当场)?(?:满潮|涨潮|退潮|潮水涨满|日落|午夜|黎明)(?:前|后)?(?:约)?\d+\s*分钟(?:至(?:满潮|涨潮|退潮|潮水涨满))?"
)


def _text_mentions_item(item_name: str, normalized_text: str) -> bool:
    normalized = _normalize_text(item_name)
    if not normalized or not normalized_text:
        return False
    if normalized in normalized_text:
        return True
    if len(normalized) < 3:
        return False
    for start in range(0, len(normalized) - 2):
        fragment = normalized[start : start + 3]
        if fragment and fragment in normalized_text:
            return True
    return False
_CHINESE_DIGITS = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}


def _format_template(template: str, *, subject: str, place: str, cause: str, motive: str) -> str:
    return template.format(subject=subject, place=place, cause=cause, motive=motive)


def _parse_chinese_day(text: str) -> int | None:
    match = re.search(r"第([一二三四五六七八九十\d]+)(?:夜|晚|天)", text)
    if not match:
        if "次日" in text:
            return 2
        return None
    token = match.group(1)
    if token.isdigit():
        return int(token)
    if token == "十":
        return 10
    if "十" in token:
        left, right = token.split("十", 1)
        tens = _CHINESE_DIGITS.get(left, 1) if left else 1
        ones = _CHINESE_DIGITS.get(right, 0) if right else 0
        return tens * 10 + ones
    return _CHINESE_DIGITS.get(token)


def enrich_character_profile(
    profile: dict[str, Any],
    case_facts: dict[str, Any],
    *,
    index: int = 0,
    is_protagonist: bool = False,
) -> dict[str, Any]:
    """补齐角色档案字段（缺省才补，不覆盖已有模型/人工内容）。"""
    result = copy.deepcopy(profile or {})
    facts = case_facts if isinstance(case_facts, dict) else {}
    subject = _text(facts.get("subject"), "")
    place = _text(facts.get("place"), "")
    item = _text(facts.get("item"), "")
    motive = _text(facts.get("motive"), "")
    cause = _text(facts.get("cause"), "")
    time_anchor = _text(facts.get("time_anchor"), "")
    # 判断案件事实是否仍是生成器兜底占位值；占位值不能写进角色固定文案，
    # 否则会出现“失踪者/主要现场”与具体故事设定冲突的模板污染。
    generic_subject = not subject or subject in {"失踪者", "相关者", "核心人物"}
    generic_place = (
        not place
        or place in {"主要现场", "核心现场"}
        or "中的主要现场" in place
    )
    generic_item = not item or item in {"现场遗留物", "一件现场遗留物"}
    generic_cause = not cause or cause in {"现场痕迹被人为整理过"}
    generic_motive = not motive or motive in {"有人刻意隐瞒真相", "有人隐瞒了真相"}
    specific_facts = not (
        generic_subject or generic_place or generic_item or generic_cause or generic_motive
    )
    subject = subject or "失踪者"
    place = place or "主要现场"
    item = item or "现场遗留物"
    motive = motive or "有人刻意隐瞒真相"
    cause = cause or "现场痕迹被人为整理过"
    time_anchor = time_anchor or "最近几个夜晚"
    display_subject = subject if not generic_subject else "事件相关人员"
    display_place = place if not generic_place else "核心现场"
    # 先归一模型常用别名：goal/motivation/desire 与 role/public_identity。
    goal_source = _text(result.get("goal")) or _text(result.get("motivation"))
    desire_text = _text(result.get("desire"))
    raw_goal = goal_source or desire_text
    if raw_goal:
        result["goal"] = raw_goal
        result["motivation"] = raw_goal
        # 只有 goal/motivation 本身存在且与 desire 重复时才移除 desire；
        # 若只有 desire，保留其字段，避免一致性修订写入的 desire 被模板覆盖。
        if goal_source and desire_text == raw_goal:
            result.pop("desire", None)
    if not _text(result.get("role")):
        result["role"] = (
            _text(result.get("occupation"))
            or _text(result.get("public_identity"))
            or (
                "调查者"
                if is_protagonist
                else f"了解「{display_subject}」事件内情的人"
            )
        )
    voice_raw = result.get("voice")
    if isinstance(voice_raw, str) and voice_raw.strip():
        reply_line = _text(result.get("reply"))[:80]
        result["voice"] = {
            "tone": voice_raw.strip(),
            "sample_lines": [reply_line] if reply_line else [],
        }
    name = _text(result.get("name"), "调查者" if is_protagonist else "知情者")
    result.setdefault("name", name)
    template = (
        _PROTAGONIST_DEPTH_TEMPLATE
        if is_protagonist
        else _NPC_DEPTH_TEMPLATES[index % len(_NPC_DEPTH_TEMPLATES)]
    )
    fmt = {
        "subject": display_subject,
        "place": display_place,
        "cause": cause,
        "motive": motive,
    }
    if not _text(result.get("public_identity")):
        result["public_identity"] = (
            _text(result.get("occupation"), "调查者")
            if is_protagonist
            else _text(result.get("role"), f"了解「{display_subject}」事件内情的人")
        )
    if not _text(result.get("hidden_identity")):
        result["hidden_identity"] = (
            (
                f"这位调查者的过去与「{display_subject}」在{display_place}的失踪存在未公开的联系。"
                if specific_facts
                else "这位调查者的过去与事件背后未被公开的一层关系相连。"
            )
            if is_protagonist
            else (
                f"与「{display_subject}」在{display_place}的失踪有未公开牵连的人。"
                if specific_facts
                else f"表面身份之外，还与「{display_place}」事件未被公开的一层关系有关。"
            )
        )
    if not is_protagonist and not _text(result.get("secret")):
        # 隐瞒内容是 rubric 必需字段；模型漏写时从已有隐藏身份或案件事实派生。
        result["secret"] = _text(result.get("hidden_identity")) or (
            f"知道「{motive}」的内情，却隐瞒了与「{cause}」相关的事实。"
            if specific_facts
            else (
                f"隐瞒了与「{_text(result.get('public_identity'), _text(result.get('role'), '相关者'))}」"
                "职责相关的关键内情，不愿主动说明。"
            )
        )
    if _text(result.get("hidden_identity")) == _text(result.get("secret")):
        result["hidden_identity"] = (
            f"对外以「{_text(result.get('public_identity'), _text(result.get('role'), '相关者'))}」示人，"
            + (
                f"真实牵连与「{subject}」在{place}的失踪有关。"
                if specific_facts
                else "实际还牵连着事件背后未被公开的一层关系。"
            )
        )
    if not isinstance(result.get("traits"), list) or not result["traits"]:
        result["traits"] = _character_trait_pool(index)
    if is_protagonist:
        if not _text(result.get("desire")):
            result["desire"] = _text(result.get("goal")) or _format_template(
                template["desire"], **fmt
            )
    elif not _text(result.get("desire")):
        result["desire"] = _format_template(template["desire"], **fmt)
    if not _text(result.get("fear")):
        result["fear"] = _format_template(template["fear"], **fmt)
    if not _text(result.get("flaw")):
        result["flaw"] = _format_template(template["flaw"], **fmt)
    if not _text(result.get("belief")):
        result["belief"] = "只要证据链闭合、来源可以互相印证，隐瞒就撑不住。"
    if not _text(result.get("mask")):
        result["mask"] = _text(
            result.get("attitude"),
            _format_template(template["mask"], **fmt),
        )
    voice = result.get("voice")
    if not isinstance(voice, dict) or not voice:
        result["voice"] = {
            "tone": template["tone"],
            "sample_lines": [
                _text(result.get("reply"), _format_template(template["line"], **fmt))[:80]
            ],
        }
    elif not voice.get("sample_lines") and _text(result.get("reply")):
        voice = dict(voice)
        voice["sample_lines"] = [str(result.get("reply"))[:80]]
        result["voice"] = voice
    elif not _text(voice.get("tone")):
        voice = dict(voice)
        voice["tone"] = template["tone"]
        result["voice"] = voice
    if not isinstance(result.get("arc"), dict) or not result["arc"]:
        result["arc"] = {
            "start_state": "被旧案与隐瞒牵动，只愿意透露安全的一部分。",
            "turning_point": f"当「{cause}」与另一来源证据互相印证时，被迫面对真相。",
            "end_state": "在真相与代价之间做出选择，并承担自己隐瞒的后果。",
            "acts": [
                {
                    "act_id": "act1",
                    "goal": "试探调查者是否值得信任。",
                    "misstep": "只给出半真半假的信息。",
                    "reversal": f"发现线索正逼近「{motive}」。",
                    "aftermath": "开始重新评估是否继续隐瞒。",
                },
                {
                    "act_id": "act2",
                    "goal": "把调查者引向自己希望他们看到的方向。",
                    "misstep": "回避了与真相直接相关的细节。",
                    "reversal": f"「{item}」与证词出现无法解释的矛盾。",
                    "aftermath": "秘密不再能完全守住。",
                },
                {
                    "act_id": "act3",
                    "goal": "在真相暴露前决定站在哪一边。",
                    "misstep": "仍想保留最后一点退路。",
                    "reversal": "调查者形成结论并逼近终局。",
                    "aftermath": "必须公开表态或承担沉默的代价。",
                },
            ],
        }
    if not _text(result.get("suppressed_pressure")):
        result["suppressed_pressure"] = _format_template(
            template["suppressed_pressure"], **fmt
        )
    if not _text(result.get("trust_condition")):
        if specific_facts:
            result["trust_condition"] = (
                f"当调查者出示与「{cause}」相关、可交叉印证的证据并说明来意时愿意松口；空泛追问或施压时回避。"
                if not is_protagonist
                else f"当调查者把「{cause}」与至少两条不同来源的证据对上时，愿意信任并分享所知。"
            )
        else:
            result["trust_condition"] = (
                "当调查者出示能交叉印证其说法的证据并说明来意时愿意松口；空泛追问或施压时回避。"
                if not is_protagonist
                else "当调查者把至少两条不同来源的证据对上时，愿意信任并分享所知。"
            )
    raw_knowledge = result.get("knowledge")
    knowledge: list[str] = []
    if isinstance(raw_knowledge, list):
        knowledge = [str(entry).strip() for entry in raw_knowledge if str(entry).strip()]
    if not knowledge and isinstance(result.get("knowledge_tiers"), list):
        for tier in result.get("knowledge_tiers") or []:
            entries = tier if isinstance(tier, list) else [tier]
            for entry in entries:
                text_entry = str(entry).strip()
                if text_entry and text_entry not in knowledge:
                    knowledge.append(text_entry)
    if not knowledge:
        # 知识清单是 NPC 可提供线索与知情边界的基础；缺失时优先从具体事实派生，
        # 事实本身是兜底占位时只按角色身份生成，避免写错故事设定。
        if specific_facts:
            knowledge = [
                f"{time_anchor}，在{place}附近见过与「{subject}」有关的异常情况。",
                f"知道「{item}」并非自然留下，其异常与「{cause}」有关；是否说出取决于信任。",
            ]
        else:
            role_label = _text(
                result.get("public_identity"),
                _text(result.get("role"), _text(result.get("name"), "相关者")),
            )
            knowledge = [
                f"以「{role_label}」的身份知道现场情况并非表面所见。",
                f"只有建立信任或看到可交叉印证的证据，才会说出与「{role_label}」有关的细节。",
            ]
    knowledge = list(dict.fromkeys(knowledge))
    result["knowledge"] = knowledge
    if not isinstance(result.get("knowledge_tiers"), list) or not result.get("knowledge_tiers"):
        tiers: list[list[str]] = [knowledge[:1]]
        if len(knowledge) >= 2:
            tiers.append(knowledge[1:2])
        if len(knowledge) >= 3:
            tiers.append(knowledge[2:])
        if not tiers[-1]:
            tiers[-1] = knowledge[-1:]
        result["knowledge_tiers"] = [tier for tier in tiers if tier]
    if is_protagonist:
        binding = _text(result.get("relationship_binding"))
        if not binding:
            hooks = [
                f"{label}：{_text(result.get(key))}"
                for key, label in (
                    ("important_person", "重要之人"),
                    ("meaningful_place", "意义深长之地"),
                    ("precious_item", "珍贵之物"),
                )
                if _text(result.get(key))
            ]
            binding = "；".join(hooks) or f"与「{subject}」相关的旧日关系"
            result["relationship_binding"] = binding
        if not _text(result.get("stakes")):
            result["stakes"] = (
                f"若查不出「{subject}」在{place}的真相，{name}会失去与这段旧事相连的"
                f"重要关系（{binding}），并背负未能阻止隐瞒的愧疚。"
            )
        if not _text(result.get("personal_cost")):
            result["personal_cost"] = (
                f"公开「{motive}」需要暴露自己的旧案牵连，"
                "并承担被幕后之人追查或关系破裂的代价。"
            )
    result.setdefault("truth_ref", "gm_generated_truth")
    return result


def _compact_relation_text(value: Any) -> str:
    return re.sub(r"[\s，。！？、；：,.!?;:'\"“”‘’（）()《》【】\[\]]+", "", str(value or ""))


def _shares_long_fragment(text: str, target: str, *, min_len: int = 10) -> bool:
    compact_text = _compact_relation_text(text)
    compact_target = _compact_relation_text(target)
    if len(compact_text) < min_len or len(compact_target) < min_len:
        return False
    for start in range(0, len(compact_text) - min_len + 1):
        if compact_text[start : start + min_len] in compact_target:
            return True
    return False


def _match_npc_id(source: str, npcs: list[dict[str, Any]]) -> str:
    needle = _text(source).lower()
    if not needle:
        return ""
    for npc in npcs:
        npc_id = _text(npc.get("id"))
        name = _text(npc.get("name"))
        if needle in {npc_id.lower(), name.lower()}:
            return npc_id or name
    return ""


def repair_item_custody_conflicts(sheet: dict[str, Any]) -> list[dict[str, Any]]:
    """检测同一关键道具跨节点的持有者/获取路径冲突并按初始来源节点归并。"""
    data = sheet if isinstance(sheet, dict) else {}
    repairs: list[dict[str, Any]] = []
    nodes = [
        node
        for node in (data.get("key_nodes") or [])
        if isinstance(node, dict)
    ]
    clue_ids = {
        _text(clue.get("id"))
        for clue in (data.get("clues") or [])
        if isinstance(clue, dict) and _text(clue.get("id"))
    }
    node_order = {
        _text(node.get("id")): index
        for index, node in enumerate(nodes)
        if _text(node.get("id"))
    }
    records: dict[str, list[tuple[str, dict[str, Any]]]] = {}
    for node in nodes:
        node_id = _text(node.get("id"))
        for item in node.get("key_items") or []:
            if not isinstance(item, dict):
                continue
            item_id = _text(item.get("id")) or _text(item.get("name"))
            if not item_id:
                continue
            provenance = item.get("key_item_provenance")
            if isinstance(provenance, dict):
                clue_id = _text(provenance.get("clue_id"))
                if clue_id and clue_ids and clue_id not in clue_ids:
                    provenance["clue_id"] = ""
                    repairs.append(
                        {
                            "field": "key_items.key_item_provenance.clue_id",
                            "action": "removed_dangling_clue",
                            "item_id": item_id,
                            "clue_id": clue_id,
                        }
                    )
            records.setdefault(item_id, []).append((node_id, item))
    transfer_markers = ("转移", "交给", "移交", "转交", "被带到", "移入", "移动到")
    for item_id, entries in records.items():
        if len(entries) < 2:
            continue
        canonical_node, canonical_item = min(
            entries,
            key=lambda pair: (
                node_order.get(
                    _text(
                        (pair[1].get("key_item_provenance") or {}).get("setup_node")
                        if isinstance(pair[1].get("key_item_provenance"), dict)
                        else ""
                    ),
                    node_order.get(pair[0], 9999),
                ),
                node_order.get(pair[0], 9999),
            ),
        )
        canonical_prov = (
            canonical_item.get("key_item_provenance")
            if isinstance(canonical_item.get("key_item_provenance"), dict)
            else {}
        )
        canonical_owner = _text(canonical_item.get("owner")) or _text(
            canonical_prov.get("owner")
        )
        canonical_owner_type = _text(canonical_item.get("owner_type")) or _text(
            canonical_prov.get("owner_type")
        )
        canonical_acquire = _text(canonical_item.get("acquire_path")) or _text(
            canonical_prov.get("acquire_path")
        )
        for node_id, item in entries:
            if item is canonical_item:
                continue
            provenance = (
                item.get("key_item_provenance")
                if isinstance(item.get("key_item_provenance"), dict)
                else {}
            )
            owner = _text(item.get("owner")) or _text(provenance.get("owner"))
            acquire = _text(item.get("acquire_path")) or _text(
                provenance.get("acquire_path")
            )
            if owner == canonical_owner and acquire == canonical_acquire:
                continue
            context = " ".join(
                [
                    _text(item.get("acquire_path")),
                    _text(provenance.get("acquire_path")),
                    _text(provenance.get("source_note")),
                ]
            )
            if any(marker in context for marker in transfer_markers):
                continue
            if canonical_owner:
                item["owner"] = canonical_owner
                item["owner_type"] = canonical_owner_type or item.get("owner_type") or "node"
                provenance["owner"] = canonical_owner
                provenance["owner_type"] = item["owner_type"]
            if canonical_acquire:
                item["acquire_path"] = canonical_acquire
                provenance["acquire_path"] = canonical_acquire
            if canonical_node:
                provenance["setup_node"] = canonical_node
            if isinstance(item.get("key_item_provenance"), dict):
                item["key_item_provenance"] = provenance
            repairs.append(
                {
                    "field": "key_items.custody",
                    "action": "unified_to_setup_node",
                    "item_id": item_id,
                    "node_id": node_id,
                    "setup_node": canonical_node,
                }
            )
    return repairs


def normalize_npc_consistency(sheet: dict[str, Any]) -> list[dict[str, Any]]:
    """确定性修复 NPC 知情越界、来源不匹配与秘密台词泄露，返回修复记录。"""
    data = sheet if isinstance(sheet, dict) else {}
    repairs: list[dict[str, Any]] = []
    facts = data.get("case_facts") if isinstance(data.get("case_facts"), dict) else {}
    subject = _text(facts.get("subject"), "失踪者")
    place = _text(facts.get("place"), "主要现场")
    gm_truth = str(data.get("gm_truth") or "")
    npcs = [
        item
        for item in (data.get("npcs") or [])
        if isinstance(item, dict)
    ]
    antagonist = data.get("antagonist")
    all_npcs = list(npcs)
    if isinstance(antagonist, dict) and antagonist:
        if not any(
            _text(item.get("id")) == _text(antagonist.get("id"))
            or _text(item.get("name")) == _text(antagonist.get("name"))
            for item in all_npcs
        ):
            all_npcs.append(antagonist)
    clues = [
        item
        for item in (data.get("clues") or [])
        if isinstance(item, dict)
    ]
    raw_subject = _text(facts.get("subject"))
    raw_place = _text(facts.get("place"))
    raw_cause = _text(facts.get("cause"))
    raw_motive = _text(facts.get("motive"))
    display_subject = (
        raw_subject
        if raw_subject and raw_subject not in {"失踪者", "相关者", "核心人物"}
        else "事件相关人员"
    )
    display_place = (
        raw_place
        if raw_place
        and raw_place not in {"主要现场", "核心现场"}
        and "中的主要现场" not in raw_place
        else "核心现场"
    )
    display_cause = (
        raw_cause
        if raw_cause and raw_cause not in {"现场痕迹被人为整理过"}
        else "现场异常"
    )
    display_motive = (
        raw_motive
        if raw_motive and raw_motive not in {"有人刻意隐瞒真相", "有人隐瞒了真相"}
        else "隐藏的真相"
    )
    # 2) NPC 属性去重与反派角色冲突修复。
    dedupe_fields = ("desire", "goal", "fear", "flaw", "mask")
    used_values: dict[str, set[str]] = {field: set() for field in dedupe_fields}
    for npc_index, npc in enumerate(all_npcs):
        npc_id = _text(npc.get("id"), _text(npc.get("name")))
        role_label = (
            _text(npc.get("public_identity"))
            or _text(npc.get("role"))
            or _text(npc.get("name"))
            or f"角色{npc_index + 1}"
        )
        for field in dedupe_fields:
            current = _text(npc.get(field))
            key = _compact_relation_text(current)
            if not current or (key and key in used_values[field]):
                template = _NPC_DEPTH_TEMPLATES[
                    npc_index % len(_NPC_DEPTH_TEMPLATES)
                ]
                if field in template:
                    value = template[field].format(
                        subject=display_subject,
                        place=display_place,
                        cause=display_cause,
                        motive=display_motive,
                    )
                else:
                    value = (
                        f"以「{role_label}」的身份守住与{display_subject}事件有关的立场，"
                        "避免被卷入真相后的责任。"
                    )
                if _compact_relation_text(value) in used_values[field]:
                    value = f"{value}（{role_label}的立场）"
                npc[field] = value
                repairs.append(
                    {
                        "field": f"npcs.{field}",
                        "action": "deduplicated",
                        "npc_id": npc_id,
                    }
                )
                key = _compact_relation_text(value)
            used_values[field].add(key)
    antagonist_obj = data.get("antagonist")
    if isinstance(antagonist_obj, dict) and antagonist_obj:
        antagonist_role = _text(antagonist_obj.get("role"))
        npc_roles = {
            _compact_relation_text(_text(npc.get("role")))
            for npc in npcs
            if _text(npc.get("role"))
        }
        if antagonist_role and _compact_relation_text(antagonist_role) in npc_roles:
            antagonist_obj["role"] = f"幕后主使（{antagonist_role}）"
            repairs.append(
                {
                    "field": "antagonist.role",
                    "action": "disambiguated_collision",
                }
            )
    # 3) 线索来源 NPC 对齐到角色 id/name。
    for clue in clues:
        source = _text(clue.get("source_npc"))
        if not source:
            continue
        matched = _match_npc_id(source, all_npcs)
        if matched and matched != source:
            clue["source_npc"] = matched
            repairs.append(
                {
                    "field": "clues.source_npc",
                    "action": "normalized",
                    "from": source,
                    "to": matched,
                }
            )
    # 2) 逐 NPC 清理越界知识、重复知识，并保证来源线索进入知识清单。
    for npc in all_npcs:
        npc_id = _text(npc.get("id"), _text(npc.get("name")))
        other_secrets = [
            _text(other.get("secret"))
            for other in all_npcs
            if other is not npc and _text(other.get("secret"))
        ]
        own_secret = _text(npc.get("secret"))
        raw_knowledge = npc.get("knowledge")
        knowledge = (
            [str(item).strip() for item in raw_knowledge if str(item).strip()]
            if isinstance(raw_knowledge, list)
            else []
        )
        cleaned: list[str] = []
        for entry in knowledge:
            leaks_gm_truth = _shares_long_fragment(entry, gm_truth, min_len=12)
            leaks_other_secret = any(
                _shares_long_fragment(entry, secret, min_len=10)
                for secret in other_secrets
                if secret != own_secret
            )
            if leaks_gm_truth or leaks_other_secret:
                repairs.append(
                    {
                        "field": "npcs.knowledge",
                        "action": "trimmed_overreach",
                        "npc_id": npc_id,
                        "fragment": entry[:80],
                    }
                )
                continue
            if entry not in cleaned:
                cleaned.append(entry)
        for clue in clues:
            source = _text(clue.get("source_npc"))
            if _match_npc_id(source, [npc]) != (npc_id or ""):
                continue
            clue_text = _text(clue.get("text"))
            if clue_text and not any(
                _shares_long_fragment(clue_text, entry, min_len=12)
                or _shares_long_fragment(entry, clue_text, min_len=12)
                for entry in cleaned
            ):
                cleaned.append(clue_text)
                repairs.append(
                    {
                        "field": "npcs.knowledge",
                        "action": "added_from_clue",
                        "npc_id": npc_id,
                        "clue_id": _text(clue.get("id")),
                    }
                )
        if cleaned != knowledge:
            npc["knowledge"] = cleaned
            tiers = npc.get("knowledge_tiers")
            if isinstance(tiers, list) and tiers:
                # 同步裁剪知识分层里已移除的越界条目。
                allowed = set(cleaned)
                new_tiers: list[list[str]] = []
                for tier in tiers:
                    entries = tier if isinstance(tier, list) else [tier]
                    kept = [
                        str(entry).strip()
                        for entry in entries
                        if str(entry).strip() in allowed
                    ]
                    if kept:
                        new_tiers.append(kept)
                npc["knowledge_tiers"] = new_tiers or [cleaned[:1], cleaned[1:2] or cleaned[:1]]
        # 3) 台词中不得直接说出自己的秘密或 GM 真相。
        voice = npc.get("voice") if isinstance(npc.get("voice"), dict) else {}
        sample_lines = [
            str(item).strip()
            for item in (voice.get("sample_lines") or [])
            if str(item).strip()
        ]
        safe_lines: list[str] = []
        for line in sample_lines:
            if (own_secret and _shares_long_fragment(line, own_secret, min_len=8)) or (
                gm_truth and _shares_long_fragment(line, gm_truth, min_len=12)
            ):
                repairs.append(
                    {
                        "field": "npcs.voice.sample_lines",
                        "action": "removed_secret_leak",
                        "npc_id": npc_id,
                        "fragment": line[:80],
                    }
                )
                continue
            safe_lines.append(line)
        if safe_lines != sample_lines and isinstance(npc.get("voice"), dict):
            voice = dict(voice)
            if not safe_lines:
                safe_lines = [
                    f"关于「{subject}」在{place}的事，我需要先知道你会怎样使用这些信息。"
                ]
            voice["sample_lines"] = safe_lines
            npc["voice"] = voice
    return repairs


def build_protagonist_profile(
    character: dict[str, Any] | None, case_facts: dict[str, Any]
) -> dict[str, Any]:
    base = dict(character or {})
    base.setdefault("id", "protagonist")
    base.setdefault("name", "调查者")
    base.setdefault("occupation", "调查者")
    base.setdefault(
        "public_identity",
        _text(base.get("name"), "调查者") + "（" + _text(base.get("occupation"), "调查者") + "）",
    )
    hooks = [
        f"{label}：{base.get(key)}"
        for key, label in (
            ("important_person", "重要之人"),
            ("meaningful_place", "意义深长之地"),
            ("precious_item", "珍贵之物"),
        )
        if _text(base.get(key))
    ]
    if hooks:
        base["hooks_text"] = "；".join(hooks)
        base.setdefault("relationship_binding", "；".join(hooks))
    profile = enrich_character_profile(
        base, case_facts, index=2, is_protagonist=True
    )
    return profile


def build_antagonist_profile(case_facts: dict[str, Any]) -> dict[str, Any]:
    """把幕后人物实体化为可进入场景简报的反派档案。"""
    facts = case_facts if isinstance(case_facts, dict) else {}
    subject = _text(facts.get("subject"), "失踪者")
    place = _text(facts.get("place"), "主要现场")
    motive = _text(facts.get("motive"), "有人刻意隐瞒真相")
    cause = _text(facts.get("cause"), "现场痕迹被人为整理过")
    name = _text(facts.get("antagonist"), "幕后主使")
    profile = {
        "id": "antagonist",
        "name": name,
        "role": f"推动「{subject}」失踪事件并掩盖真相的幕后人物",
        "is_antagonist": True,
        "goal": f"掩盖「{motive}」并阻止调查者接近{place}的真相。",
        "desire": (
            f"维持「{motive}」带来的掌控地位，确保{place}的秘密永远不被公开翻案。"
        ),
        "fear": (
            f"害怕「{cause}」相关的多条证据被交叉印证，导致自己的幕后关系曝光。"
        ),
        "flaw": "过度自信于自己掌握的信息差，习惯低估调查者的耐心与核查能力。",
        "mask": "用礼貌而居高临下的镇定掩饰对失控与曝光的恐惧。",
        "means": f"通过「{cause}」持续清理痕迹，并借知情者的沉默转移调查方向。",
        "voice": {
            "tone": "低沉、掌控、少见情绪波动",
            "sample_lines": [f"「{subject}」的事到此为止，别再往下查了。"],
        },
        "pressure": f"调查一旦触及「{cause}」，会加快销毁证据并施压相关知情者。",
        "secret": f"幕后主使正是「{motive}」的直接受益者，也是最早布置现场的人。",
        "truth_ref": "gm_generated_truth",
    }
    return enrich_character_profile(profile, facts, index=3)


def _normalize_text(value: Any) -> str:
    text = str(value or "").strip().lower()
    return re.sub(r"[\s，。！？、；：,.!?;:'\"“”‘’（）()《》]+", "", text)


def _voice_lines(profile: dict[str, Any]) -> list[str]:
    voice = profile.get("voice") if isinstance(profile.get("voice"), dict) else {}
    lines = [
        str(item).strip()
        for item in (voice.get("sample_lines") or [])
        if str(item).strip()
    ]
    reply = str(profile.get("reply") or "").strip()
    if reply and reply not in lines:
        lines.append(reply)
    return lines


def npc_differentiation_report(sheet: dict[str, Any]) -> dict[str, Any]:
    """检查 NPC 之间的功能/欲望/恐惧/口吻/回避句式重复度。"""
    data = sheet if isinstance(sheet, dict) else {}
    npcs = [item for item in data.get("npcs") or [] if isinstance(item, dict)]
    duplicated_fields: list[dict[str, Any]] = []
    for field in ("desire", "fear", "flaw", "goal", "suppressed_pressure"):
        buckets: dict[str, list[str]] = {}
        for npc in npcs:
            value = _normalize_text(npc.get(field))
            if len(value) >= 8:
                buckets.setdefault(value, []).append(_text(npc.get("id"), _text(npc.get("name"))))
        for ids in buckets.values():
            if len(ids) > 1:
                duplicated_fields.append({"field": field, "npc_ids": sorted(ids)})
    duplicated_voice_lines: list[dict[str, Any]] = []
    line_buckets: dict[str, list[str]] = {}
    for npc in npcs:
        npc_id = _text(npc.get("id"), _text(npc.get("name")))
        for line in _voice_lines(npc):
            normalized = _normalize_text(line)
            if len(normalized) >= 6:
                line_buckets.setdefault(normalized, []).append(npc_id)
    for ids in line_buckets.values():
        unique_ids = sorted(set(ids))
        if len(unique_ids) > 1:
            duplicated_voice_lines.append({"npc_ids": unique_ids})
    evasive_conflicts: list[dict[str, Any]] = []
    for phrase in NPC_EVASIVE_PHRASES:
        hits: list[str] = []
        for npc in npcs:
            corpus = _normalize_text(
                " ".join(
                    _voice_lines(npc)
                    + [
                        str(npc.get("reply") or ""),
                        str(npc.get("suppressed_pressure") or ""),
                        str(npc.get("mask") or ""),
                    ]
                )
            )
            if _normalize_text(phrase) in corpus:
                hits.append(_text(npc.get("id"), _text(npc.get("name"))))
        if len(set(hits)) > 1:
            evasive_conflicts.append({"phrase": phrase, "npc_ids": sorted(set(hits))})
    scene_duplicates: list[dict[str, Any]] = []
    for node in data.get("key_nodes") or []:
        if not isinstance(node, dict):
            continue
        card = node.get("scene_card") if isinstance(node.get("scene_card"), dict) else {}
        briefs = [
            brief
            for brief in card.get("character_briefs") or []
            if isinstance(brief, dict)
        ]
        if len(briefs) < 2:
            continue
        for field in ("voice_tone", "suppressed_pressure", "catchphrase"):
            counts: dict[str, list[str]] = {}
            for brief in briefs:
                value = _normalize_text(brief.get(field))
                if len(value) >= 4:
                    counts.setdefault(value, []).append(_text(brief.get("npc_id")))
            for ids in counts.values():
                if len(set(ids)) > 1:
                    scene_duplicates.append(
                        {
                            "node_id": _text(node.get("id")),
                            "field": field,
                            "npc_ids": sorted(set(ids)),
                        }
                    )
    distinct = not (
        duplicated_fields
        or duplicated_voice_lines
        or evasive_conflicts
        or scene_duplicates
    )
    return {
        "npc_count": len(npcs),
        "distinct": distinct,
        "duplicated_fields": duplicated_fields,
        "duplicated_voice_lines": duplicated_voice_lines,
        "evasive_phrase_conflicts": evasive_conflicts,
        "scene_duplicates": scene_duplicates,
    }


def antagonist_status(sheet: dict[str, Any]) -> dict[str, Any]:
    """判断幕后人物是否已实体化（独立 antagonist 或 was marked NPC）。"""
    data = sheet if isinstance(sheet, dict) else {}
    antagonist = data.get("antagonist") if isinstance(data.get("antagonist"), dict) else {}
    flagged = [
        npc
        for npc in data.get("npcs") or []
        if isinstance(npc, dict) and npc.get("is_antagonist") is True
    ]
    source = antagonist or (flagged[0] if flagged else {})
    voice = source.get("voice") if isinstance(source.get("voice"), dict) else {}
    goal = _text(source.get("goal") or source.get("desire"))
    means = _text(source.get("means") or source.get("method") or source.get("cause"))
    pressure = _text(source.get("pressure"))
    has_voice = bool(voice.get("tone") or voice.get("sample_lines"))
    present = bool(source and goal and means and pressure and has_voice)
    return {
        "present": present,
        "source": "antagonist" if antagonist else ("npc" if flagged else ""),
        "goal": bool(goal),
        "means": bool(means),
        "pressure": bool(pressure),
        "voice": has_voice,
    }


def protagonist_stakes_status(sheet: dict[str, Any]) -> dict[str, Any]:
    data = sheet if isinstance(sheet, dict) else {}
    profile = (
        data.get("protagonist_profile")
        if isinstance(data.get("protagonist_profile"), dict)
        else {}
    )
    fields = {
        key: bool(_text(profile.get(key)))
        for key in ("fear", "stakes", "personal_cost", "relationship_binding")
    }
    scene_cards_with_stakes = 0
    nodes = [node for node in data.get("key_nodes") or [] if isinstance(node, dict)]
    for node in nodes:
        card = node.get("scene_card") if isinstance(node.get("scene_card"), dict) else {}
        stakes = card.get("protagonist_stakes")
        if isinstance(stakes, dict) and _text(stakes.get("stakes")):
            scene_cards_with_stakes += 1
    return {
        "profile_present": all(fields.values()),
        "fields": fields,
        "scene_card_count": len(nodes),
        "scene_cards_with_stakes": scene_cards_with_stakes,
        "in_scene_briefs": bool(nodes) and scene_cards_with_stakes >= len(nodes),
    }


def _node_time_text(node: dict[str, Any], event: dict[str, Any]) -> str:
    parts: list[str] = [
        str(node.get("title") or ""),
        str(event.get("time") or ""),
        str(event.get("action") or ""),
    ]
    guidance = node.get("guidance") if isinstance(node.get("guidance"), dict) else {}
    parts.extend(str(value or "") for value in guidance.values())
    parts.extend(str(item or "") for item in node.get("required_facts") or [])
    case_fact = node.get("case_fact") if isinstance(node.get("case_fact"), dict) else {}
    parts.append(str(case_fact.get("when") or ""))
    card = node.get("scene_card") if isinstance(node.get("scene_card"), dict) else {}
    parts.extend(str(card.get(key) or "") for key in ("scene_goal", "conflict"))
    return " ".join(part for part in parts if part)


def _extract_time_tokens(text: str) -> dict[str, Any]:
    source = str(text or "")
    period_match = _TIME_PERIOD_RE.search(source)
    relative_match = _RELATIVE_TIME_RE.search(source)
    clock_match = _CLOCK_RE.search(source)
    date_match = _DATE_RE.search(source)
    # 相对时间（满潮前30分钟）优先于正文里顺带出现的“退潮时”等环境词。
    period_text = (
        relative_match.group(0)
        if relative_match
        else (period_match.group(1) if period_match else "")
    )
    tokens: list[str] = []
    if period_text:
        tokens.append(period_text)
    if clock_match:
        tokens.append(clock_match.group(0))
    if date_match:
        tokens.append(date_match.group(0))
    clock_minutes = (
        int(clock_match.group(1)) * 60 + int(clock_match.group(2))
        if clock_match
        else None
    )
    day_source = period_match.group(1) if period_match and not relative_match else ""
    return {
        "tokens": tokens,
        "period": period_text,
        "clock_text": clock_match.group(0) if clock_match else "",
        "clock_minutes": clock_minutes,
        "date": date_match.group(0) if date_match else "",
        "day_index": _parse_chinese_day(day_source) if day_source else None,
    }


def build_timeline_anchors(sheet: dict[str, Any]) -> list[dict[str, Any]]:
    """按节点抽取时间表达，生成区分多夜/多时段的 timeline_anchors。"""
    data = sheet if isinstance(sheet, dict) else {}
    facts = data.get("case_facts") if isinstance(data.get("case_facts"), dict) else {}
    fallback_time = _text(facts.get("time_anchor"), "当前场景")
    nodes = [node for node in data.get("key_nodes") or [] if isinstance(node, dict)]
    events_by_node = {
        _text(event.get("node_id")): event
        for event in data.get("event_graph") or []
        if isinstance(event, dict)
    }
    anchors: list[dict[str, Any]] = []
    current_day = 1
    for node in nodes:
        node_id = _text(node.get("id"))
        text = _node_time_text(node, events_by_node.get(node_id, {}))
        extracted = _extract_time_tokens(text)
        label = (
            extracted["period"]
            or extracted["date"]
            or extracted["clock_text"]
            or fallback_time
        )
        if extracted["day_index"] is not None:
            current_day = extracted["day_index"]
        elif extracted["date"] and anchors:
            current_day = max(current_day, int(anchors[-1].get("day_index") or 1))
        last = anchors[-1] if anchors else None
        if (
            last is not None
            and last.get("label") == label
            and int(last.get("day_index") or 1) == current_day
        ):
            last["node_ids"].append(node_id)
            if extracted["clock_minutes"] is not None and last.get("clock_minutes") is None:
                last["clock_minutes"] = extracted["clock_minutes"]
                last["clock_text"] = extracted["clock_text"]
            continue
        anchors.append(
            {
                "id": f"anchor_{len(anchors) + 1}",
                "label": label,
                "time_text": extracted["clock_text"] or label,
                "node_ids": [node_id] if node_id else [],
                "order": len(anchors) + 1,
                "day_index": current_day,
                "clock_text": extracted["clock_text"],
                "clock_minutes": extracted["clock_minutes"],
                "date": extracted["date"],
            }
        )
    return anchors


def timeline_validation_issues(sheet: dict[str, Any]) -> list[dict[str, Any]]:
    """确定性时间锚校验：多时段缺锚、数字时间矛盾、退潮/涨潮等时段混用。"""
    data = sheet if isinstance(sheet, dict) else {}
    nodes = [node for node in data.get("key_nodes") or [] if isinstance(node, dict)]
    if not nodes:
        return []
    node_ids = {_text(node.get("id")) for node in nodes if node.get("id")}
    events_by_node = {
        _text(event.get("node_id")): event
        for event in data.get("event_graph") or []
        if isinstance(event, dict)
    }
    node_tokens: dict[str, dict[str, Any]] = {}
    for node in nodes:
        node_id = _text(node.get("id"))
        node_tokens[node_id] = _extract_time_tokens(
            _node_time_text(node, events_by_node.get(node_id, {}))
        )
    anchors = [
        item
        for item in (data.get("timeline_anchors") or [])
        if isinstance(item, dict)
    ]
    issues: list[dict[str, Any]] = []

    def add(code: str, detail: str, *, severity: str = "warning", **evidence: Any) -> None:
        issues.append(
            {
                "code": code,
                "severity": severity,
                "detail": detail,
                "evidence": evidence,
            }
        )

    period_labels = {
        token
        for info in node_tokens.values()
        for token in info.get("tokens") or []
        if not re.fullmatch(r"\d{1,2}[:：]\d{2}", token)
    }
    multi_period = len(anchors) > 1 or len(period_labels) > 1
    if multi_period and not anchors:
        add("timeline.anchors_missing", "故事包含多个时段/夜晚，但缺少 timeline_anchors")
    anchor_by_node: dict[str, dict[str, Any]] = {}
    seen_anchor_ids: set[str] = set()
    previous_clock: int | None = None
    previous_day = 0
    for anchor in anchors:
        anchor_id = _text(anchor.get("id"))
        if anchor_id and anchor_id in seen_anchor_ids:
            add("timeline.anchor_conflict", f"时间锚 id 重复：{anchor_id}", anchor_id=anchor_id)
        seen_anchor_ids.add(anchor_id)
        day_index = int(anchor.get("day_index") or 1)
        clock_minutes = anchor.get("clock_minutes")
        if day_index < previous_day:
            add(
                "timeline.anchor_conflict",
                f"时间锚 {anchor_id} 的日期顺序倒退",
                anchor_id=anchor_id,
            )
        if isinstance(clock_minutes, int):
            if day_index == previous_day and previous_clock is not None and clock_minutes < previous_clock:
                add(
                    "timeline.anchor_conflict",
                    f"时间锚 {anchor_id} 的时刻早于前一时段",
                    anchor_id=anchor_id,
                )
            parsed = _extract_time_tokens(str(anchor.get("time_text") or anchor.get("label") or ""))
            if parsed.get("clock_minutes") is not None and parsed["clock_minutes"] != clock_minutes:
                add(
                    "timeline.anchor_numeric_mismatch",
                    f"时间锚 {anchor_id} 的数字时间与文本不一致",
                    severity="error",
                    anchor_id=anchor_id,
                    expected=parsed["clock_minutes"],
                    actual=clock_minutes,
                )
            previous_clock = clock_minutes
            previous_day = day_index
        for node_id in anchor.get("node_ids") or []:
            node_key = _text(node_id)
            if node_key not in node_ids:
                add(
                    "timeline.anchor_conflict",
                    f"时间锚 {anchor_id} 指向不存在节点 {node_key}",
                    anchor_id=anchor_id,
                    node_id=node_key,
                )
                continue
            if node_key in anchor_by_node:
                add(
                    "timeline.anchor_conflict",
                    f"节点 {node_key} 被多个时间锚覆盖",
                    node_id=node_key,
                )
            anchor_by_node[node_key] = anchor
    phase_words = ("退潮", "涨潮", "满潮", "潮水")
    for node in nodes:
        node_id = _text(node.get("id"))
        info = node_tokens.get(node_id, {})
        anchor = anchor_by_node.get(node_id)
        anchor_label = str(anchor.get("label") or "") if anchor else ""
        anchor_clock = anchor.get("clock_minutes") if anchor else None
        node_clock = info.get("clock_minutes")
        if anchor and isinstance(anchor_clock, int) and isinstance(node_clock, int) and anchor_clock != node_clock:
            add(
                "timeline.anchor_conflict",
                f"节点 {node_id} 的数字时间与所属时间锚不一致",
                node_id=node_id,
                anchor_id=anchor.get("id"),
                node_clock=node_clock,
                anchor_clock=anchor_clock,
            )
        if anchor_label and info.get("period"):
            both_phase = any(word in anchor_label for word in phase_words) or any(
                word in info["period"] for word in phase_words
            )
            if both_phase and info["period"] not in anchor_label and anchor_label not in info["period"]:
                add(
                    "timeline.tide_phase_ambiguity",
                    f"节点 {node_id} 的时段（{info['period']}）与时间锚（{anchor_label}）混用",
                    node_id=node_id,
                    period=info["period"],
                    anchor=anchor_label,
                )
        if re.fullmatch(r"(?:退潮|涨潮)", info.get("period") or "") and anchor_label and re.search(r"旧夜|前夜|夜", anchor_label):
            add(
                "timeline.tide_phase_ambiguity",
                f"节点 {node_id} 的潮汐时段与旧夜时间锚混用",
                node_id=node_id,
            )
    if not anchors and not multi_period:
        # 单时段也允许只有一个隐式锚，不额外要求。
        pass
    return issues


def scene_info_density_limit(sheet: dict[str, Any], node_id: str) -> int:
    data = sheet if isinstance(sheet, dict) else {}
    tier = _text(data.get("preset_tier"))
    if tier not in SCENE_INFO_DENSITY_LIMITS:
        duration = data.get("duration") if isinstance(data.get("duration"), dict) else {}
        try:
            minutes = int(duration.get("target_min") or 30)
        except (TypeError, ValueError):
            minutes = 30
        tier = (
            "story_30"
            if minutes <= 35
            else "story_45"
            if minutes <= 50
            else "story_60"
            if minutes <= 80
            else "story_long"
        )
    config = SCENE_INFO_DENSITY_LIMITS[tier]
    act_id = ""
    for act in data.get("acts") or []:
        if isinstance(act, dict) and node_id in (act.get("node_ids") or []):
            act_id = _text(act.get("id"))
            break
    return int(config.get(act_id, config.get("default", 6)))


def _ensure_key_item_metadata(
    nodes: list[dict[str, Any]],
    clues: list[dict[str, Any]],
    facts: dict[str, Any],
) -> None:
    node_by_id = {_text(node.get("id")): node for node in nodes if _text(node.get("id"))}
    clue_by_id = {
        _text(clue.get("id")): clue for clue in clues if isinstance(clue, dict) and clue.get("id")
    }
    for node in nodes:
        raw_items = node.get("key_items")
        if not isinstance(raw_items, list):
            continue
        node_id = _text(node.get("id"))
        node_title = _text(node.get("title"), node_id)
        normalized: list[dict[str, Any]] = []
        for raw in raw_items:
            if isinstance(raw, str):
                item: dict[str, Any] = {"name": raw.strip()}
            elif isinstance(raw, dict):
                item = copy.deepcopy(raw)
            else:
                continue
            name = _text(item.get("name"))
            if not name:
                continue
            clue_id = _text(item.get("clue_id"))
            clue = clue_by_id.get(clue_id, {})
            source_node = _text(clue.get("node_id"), node_id)
            if source_node not in node_by_id:
                source_node = node_id
            provenance = (
                dict(item.get("key_item_provenance"))
                if isinstance(item.get("key_item_provenance"), dict)
                else {}
            )
            setup_node = _text(provenance.get("setup_node"))
            if not setup_node:
                setup_node = source_node if source_node in node_by_id else node_id
            owner_type = _text(item.get("owner_type")) or _text(provenance.get("owner_type")) or "node"
            owner = _text(item.get("owner")) or _text(provenance.get("owner")) or f"节点「{node_title}」现场"
            acquire_path = _text(item.get("acquire_path")) or _text(
                provenance.get("acquire_path")
            ) or f"在「{node_title}」调查或检定后取得"
            provenance.update(
                {
                    "item_name": name,
                    "setup_node": setup_node,
                    "source_node": source_node,
                    "clue_id": clue_id,
                    "owner_type": owner_type,
                    "owner": owner,
                    "acquire_path": acquire_path,
                    "source_note": _text(provenance.get("source_note"))
                    or f"由节点「{node_title}」的现场线索或调查取得",
                }
            )
            item["key_item_provenance"] = provenance
            item.setdefault("owner_type", owner_type)
            item.setdefault("owner", owner)
            item.setdefault("acquire_path", acquire_path)
            normalized.append(item)
        required_facts = node.get("required_facts")
        if isinstance(required_facts, list) and normalized:
            for item in normalized:
                name = _text(item.get("name"))
                provenance = item.get("key_item_provenance") or {}
                current_text = " ".join(
                    str(value) for value in required_facts if str(value).strip()
                )
                current_normalized = _normalize_text(current_text)
                has_verb = any(
                    verb in current_text for verb in ITEM_OWNERSHIP_VERBS
                )
                if _text_mentions_item(name, current_normalized) and has_verb:
                    continue
                marker = f"「{name}」的持有/获取："
                if _normalize_text(marker) in current_normalized:
                    continue
                required_facts.append(
                    f"{marker}{provenance.get('acquire_path') or item.get('acquire_path')}"
                    f"（持有者：{provenance.get('owner') or item.get('owner')}）。"
                )
        node["key_items"] = normalized


def _item_quality_issues(sheet: dict[str, Any]) -> list[dict[str, Any]]:
    data = sheet if isinstance(sheet, dict) else {}
    nodes = [node for node in data.get("key_nodes") or [] if isinstance(node, dict)]
    node_index = {_text(node.get("id")): idx for idx, node in enumerate(nodes)}
    protagonist = (
        data.get("protagonist_profile")
        if isinstance(data.get("protagonist_profile"), dict)
        else {}
    )
    character_items = {
        _normalize_text(protagonist.get("precious_item")),
        _normalize_text(protagonist.get("item")),
    } - {""}
    clues = [clue for clue in data.get("clues") or [] if isinstance(clue, dict)]
    clues_by_node: dict[str, list[dict[str, Any]]] = {}
    for clue in clues:
        clues_by_node.setdefault(_text(clue.get("node_id")), []).append(clue)
    item_catalog: dict[str, dict[str, Any]] = {}
    for node in nodes:
        node_id = _text(node.get("id"))
        node_idx = node_index.get(node_id, 0)
        for raw_item in node.get("key_items") or []:
            if not isinstance(raw_item, dict):
                continue
            item_name = _text(raw_item.get("name"))
            if not item_name:
                continue
            provenance = (
                raw_item.get("key_item_provenance")
                if isinstance(raw_item.get("key_item_provenance"), dict)
                else {}
            )
            setup_node = _text(provenance.get("setup_node"))
            item_catalog.setdefault(
                _normalize_text(item_name),
                {
                    "setup_index": node_index.get(setup_node, node_idx),
                    "acquire_path": _text(
                        raw_item.get("acquire_path")
                        or provenance.get("acquire_path")
                    ),
                    "owner": _text(raw_item.get("owner") or provenance.get("owner")),
                },
            )
    issues: list[dict[str, Any]] = []
    for node in nodes:
        node_id = _text(node.get("id"))
        items = [
            item if isinstance(item, dict) else {"name": str(item)}
            for item in (node.get("key_items") or [])
            if item
        ]
        for item in items:
            name = _text(item.get("name"), "未命名道具")
            provenance = (
                item.get("key_item_provenance")
                if isinstance(item.get("key_item_provenance"), dict)
                else {}
            )
            setup_node = _text(provenance.get("setup_node"))
            if not provenance or not setup_node or setup_node not in node_index:
                issues.append(
                    {
                        "code": "item.prop_provenance_gap",
                        "severity": "warning",
                        "detail": f"节点 {node_id} 的关键道具「{name}」缺少有效来源/setup",
                        "evidence": {"node_id": node_id, "item": name, "setup_node": setup_node},
                    }
                )
            elif node_index.get(setup_node, 0) > node_index.get(node_id, 0):
                issues.append(
                    {
                        "code": "item.prop_provenance_gap",
                        "severity": "warning",
                        "detail": f"关键道具「{name}」的 setup 晚于出现节点",
                        "evidence": {"node_id": node_id, "item": name, "setup_node": setup_node},
                    }
                )
            owner_type = _text(item.get("owner_type")) or _text(provenance.get("owner_type"))
            owner = _text(item.get("owner")) or _text(provenance.get("owner"))
            acquire_path = _text(item.get("acquire_path")) or _text(
                provenance.get("acquire_path")
            )
            if not owner_type or not owner or not acquire_path:
                issues.append(
                    {
                        "code": "item.owner_unclear",
                        "severity": "warning",
                        "detail": f"节点 {node_id} 的关键道具「{name}」缺少归属或获取路径",
                        "evidence": {"node_id": node_id, "item": name},
                    }
                )
            if _normalize_text(name) in character_items and owner_type == "node":
                issues.append(
                    {
                        "code": "item.owner_unclear",
                        "severity": "warning",
                        "detail": f"道具「{name}」同时作为角色物品与节点道具出现，来源混用",
                        "evidence": {"node_id": node_id, "item": name},
                    }
                )
        required_text = " ".join(
            str(item) for item in (node.get("required_facts") or []) if str(item).strip()
        )
        required_normalized = _normalize_text(required_text)
        requires_items = [
            _text(clue.get("requires_item"))
            for clue in clues_by_node.get(node_id, [])
            if _text(clue.get("requires_item"))
        ]
        item_names = [_text(item.get("name")) for item in items if _text(item.get("name"))]
        for item_name in list(dict.fromkeys(item_names + requires_items)):
            has_owner_verb = any(verb in required_text for verb in ITEM_OWNERSHIP_VERBS)
            mentions_item = _text_mentions_item(item_name, required_normalized)
            if item_name in requires_items and not mentions_item:
                source_notes = " ".join(
                    str(clue.get("source_note") or "")
                    for clue in clues_by_node.get(node_id, [])
                    if _text(clue.get("requires_item")) == item_name
                )
                normalized_notes = _normalize_text(source_notes)
                mentions_item = mentions_item or _text_mentions_item(
                    item_name, normalized_notes
                )
                has_owner_verb = has_owner_verb or any(
                    verb in source_notes for verb in ITEM_OWNERSHIP_VERBS
                )
            if not mentions_item or not has_owner_verb:
                catalog_entry = item_catalog.get(_normalize_text(item_name))
                if (
                    item_name in requires_items
                    and catalog_entry is not None
                    and int(catalog_entry.get("setup_index", 999))
                    < node_index.get(node_id, 0)
                ):
                    # 道具在上游节点已明确取得，本节点只需引用，不重复要求来源说明。
                    continue
                issues.append(
                    {
                        "code": "item.owner_unclear",
                        "severity": "warning",
                        "detail": (
                            f"节点 {node_id} 的 required_facts 未明确「{item_name}」的持有/获得路径"
                        ),
                        "evidence": {"node_id": node_id, "item": item_name},
                    }
                )
    return issues


def story_quality_issues(sheet: dict[str, Any]) -> list[dict[str, Any]]:
    """P1 8 条真实 LLM 评审问题的确定性校验器。"""
    data = sheet if isinstance(sheet, dict) else {}
    issues: list[dict[str, Any]] = []
    differentiation = npc_differentiation_report(data)
    if not differentiation["distinct"]:
        issues.append(
            {
                "code": "character.duplicate_npc_function",
                "severity": "warning",
                "detail": "NPC 之间的功能、欲望/恐惧/口吻或回避句式重复",
                "evidence": {
                    "duplicated_fields": differentiation["duplicated_fields"],
                    "duplicated_voice_lines": differentiation["duplicated_voice_lines"],
                    "evasive_phrase_conflicts": differentiation["evasive_phrase_conflicts"],
                    "scene_duplicates": differentiation["scene_duplicates"],
                },
            }
        )
    antagonist = antagonist_status(data)
    if not antagonist["present"]:
        issues.append(
            {
                "code": "character.antagonist_absent",
                "severity": "warning",
                "detail": "幕后人物未实体化为 antagonist 或标记 NPC（缺目标/手段/声音/压力）",
                "evidence": antagonist,
            }
        )
    stakes = protagonist_stakes_status(data)
    if not stakes["profile_present"]:
        issues.append(
            {
                "code": "character.protagonist_stake_missing",
                "severity": "warning",
                "detail": "protagonist_profile 缺少恐惧、个人代价或关系绑定",
                "evidence": stakes["fields"],
            }
        )
    if not stakes["in_scene_briefs"]:
        issues.append(
            {
                "code": "scene.protagonist_stake_missing",
                "severity": "warning",
                "detail": "主角 stakes 未进入全部场景简报",
                "evidence": {
                    "scene_card_count": stakes["scene_card_count"],
                    "scene_cards_with_stakes": stakes["scene_cards_with_stakes"],
                },
            }
        )
    issues.extend(_item_quality_issues(data))
    for node in data.get("key_nodes") or []:
        if not isinstance(node, dict):
            continue
        node_id = _text(node.get("id"))
        if not node_id:
            continue
        card = node.get("scene_card") if isinstance(node.get("scene_card"), dict) else {}
        total = len(
            [item for item in (node.get("required_facts") or []) if str(item).strip()]
        ) + len(
            [op for op in (card.get("foreshadow_ops") or []) if isinstance(op, dict)]
        )
        limit = scene_info_density_limit(data, node_id)
        if total > limit:
            issues.append(
                {
                    "code": "pacing.info_overload_per_scene",
                    "severity": "warning",
                    "detail": f"节点 {node_id} 的 required_facts+foreshadow_ops 共 {total} 项，超过档位上限 {limit}",
                    "evidence": {"node_id": node_id, "total": total, "limit": limit},
                }
            )
    return issues



def build_world_facts(case_facts: dict[str, Any]) -> list[dict[str, Any]]:
    facts = case_facts if isinstance(case_facts, dict) else {}
    rows = [
        ("wf_time", "时间锚点", facts.get("time_anchor"), True),
        ("wf_subject", "核心人物", facts.get("subject"), True),
        ("wf_place", "核心地点", facts.get("place"), True),
        ("wf_item", "关键物品", facts.get("item"), True),
        ("wf_cause", "事件经过", facts.get("cause"), True),
        ("wf_motive", "幕后动因", facts.get("motive"), False),
    ]
    result: list[dict[str, Any]] = []
    for fact_id, label, value, immutable in rows:
        text = _text(value)
        if not text:
            continue
        result.append(
            {
                "id": fact_id,
                "label": label,
                "text": text,
                "immutable": immutable,
                "source": "case_facts",
            }
        )
    return result


def build_information_boundaries(
    npcs: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    boundaries: list[dict[str, Any]] = [
        {
            "actor_id": "party",
            "known_fact_ids": [],
            "forbidden_fact_ids": ["wf_cause", "wf_motive", "gm_truth"],
            "knowledge_rule": "只能依据已发现线索、已形成结论与公开叙事行动。",
        }
    ]
    for npc in npcs:
        if not isinstance(npc, dict):
            continue
        boundaries.append(
            {
                "actor_id": _text(npc.get("id")),
                "known_fact_ids": ["wf_time", "wf_place"],
                "forbidden_fact_ids": ["gm_truth"],
                "knowledge_rule": "按 trust 与 knowledge_tiers 逐层解锁，不得提前说破 secret。",
            }
        )
    return boundaries


def _node_levels(key_nodes: list[dict[str, Any]]) -> dict[str, int]:
    ids = [_text(node.get("id")) for node in key_nodes if isinstance(node, dict)]
    id_set = {item for item in ids if item}
    if not ids:
        return {}
    roots = [node_id for node_id in ids if node_id]
    incoming: dict[str, set[str]] = {node_id: set() for node_id in roots}
    for node in key_nodes:
        if not isinstance(node, dict):
            continue
        source = _text(node.get("id"))
        for link in node.get("links") or []:
            if not isinstance(link, dict):
                continue
            target = _text(link.get("to"))
            if target in incoming and source:
                incoming[target].add(source)
    roots = [node_id for node_id in incoming if not incoming[node_id]] or roots[:1]
    levels: dict[str, int] = {}
    queue = [(root, 0) for root in roots]
    while queue:
        node_id, level = queue.pop(0)
        if node_id in levels:
            continue
        levels[node_id] = level
        node = next(
            (item for item in key_nodes if _text(item.get("id")) == node_id), {}
        )
        for link in node.get("links") or []:
            if not isinstance(link, dict):
                continue
            target = _text(link.get("to"))
            if target in id_set and target not in levels:
                queue.append((target, level + 1))
    for index, node_id in enumerate(ids):
        if node_id and node_id not in levels:
            levels[node_id] = index
    return levels


def build_acts_and_sequences(
    key_nodes: list[dict[str, Any]], case_facts: dict[str, Any]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    nodes = [node for node in key_nodes if isinstance(node, dict) and node.get("id")]
    if not nodes:
        return [], []
    facts = case_facts if isinstance(case_facts, dict) else {}
    subject = _text(facts.get("subject"), "失踪者")
    levels = _node_levels(nodes)
    grouped: dict[int, list[str]] = {}
    for node in nodes:
        node_id = _text(node.get("id"))
        grouped.setdefault(levels.get(node_id, 0), []).append(node_id)
    ordered_levels = sorted(grouped)
    total = max(1, len(ordered_levels))
    sequences: list[dict[str, Any]] = []
    for seq_index, level in enumerate(ordered_levels, start=1):
        node_ids = grouped[level]
        entering = {"truth_known": round((seq_index - 1) / total, 2), "danger": seq_index}
        leaving = {"truth_known": round(seq_index / total, 2), "danger": seq_index + 1}
        sequences.append(
            {
                "id": f"seq_{seq_index}",
                "label": f"序列 {seq_index}：{_text(next((n.get('title') for n in nodes if _text(n.get('id')) == node_ids[0]), ''), '推进')}",
                "node_ids": node_ids,
                "entering_value": entering,
                "leaving_value": leaving,
            }
        )
    # 幕：把序列按 3 幕（或更少）合并；30 分钟短局至少保留 1 幕。
    act_count = 3 if len(sequences) >= 3 else 1
    act_buckets: list[list[dict[str, Any]]] = [[] for _ in range(act_count)]
    if act_count == 1:
        act_buckets[0] = sequences
    else:
        for index, seq in enumerate(sequences):
            bucket = min(act_count - 1, index * act_count // len(sequences))
            act_buckets[bucket].append(seq)
    acts: list[dict[str, Any]] = []
    for index, bucket in enumerate(act_buckets, start=1):
        if not bucket:
            continue
        node_ids = [nid for seq in bucket for nid in seq["node_ids"]]
        acts.append(
            {
                "id": f"act{index}",
                "label": f"第 {index} 幕",
                "sequence_ids": [seq["id"] for seq in bucket],
                "node_ids": node_ids,
                "entering_value": bucket[0]["entering_value"],
                "leaving_value": bucket[-1]["leaving_value"],
                "goal": (
                    f"围绕「{subject}」的失踪推进调查"
                    if index == 1
                    else (
                        "把不同来源的证据与角色隐瞒放在一起核对"
                        if index < act_count
                        else "在真相与代价之间作出终局选择"
                    )
                ),
            }
        )
    return acts, sequences


def build_event_graph(
    key_nodes: list[dict[str, Any]],
    case_facts: dict[str, Any],
    npcs: list[dict[str, Any]],
    clues: list[dict[str, Any]],
    hook_events: list[dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    nodes = [node for node in key_nodes if isinstance(node, dict) and node.get("id")]
    facts = case_facts if isinstance(case_facts, dict) else {}
    subject = _text(facts.get("subject"), "失踪者")
    place = _text(facts.get("place"), "主要现场")
    when = _text(facts.get("time_anchor"), "最近几个夜晚")
    npc_ids = [_text(npc.get("id")) for npc in npcs if isinstance(npc, dict) and npc.get("id")]
    actor_ids = ["party", *npc_ids]
    clue_by_node: dict[str, list[str]] = {}
    for clue in clues or []:
        if not isinstance(clue, dict):
            continue
        node_id = _text(clue.get("node_id"))
        clue_id = _text(clue.get("id"))
        if node_id and clue_id:
            clue_by_node.setdefault(node_id, []).append(clue_id)
    hook_by_node: dict[str, list[str]] = {}
    for hook in hook_events or []:
        if not isinstance(hook, dict):
            continue
        hook_id = _text(hook.get("id"))
        node_ids = hook.get("node_ids") or ([hook.get("node_id")] if hook.get("node_id") else [])
        for node_id in node_ids:
            if node_id and hook_id:
                hook_by_node.setdefault(str(node_id), []).append(hook_id)
    node_ids = [_text(node.get("id")) for node in nodes]
    incoming: dict[str, list[str]] = {node_id: [] for node_id in node_ids}
    outgoing: dict[str, list[str]] = {node_id: [] for node_id in node_ids}
    for node in nodes:
        source = _text(node.get("id"))
        for link in node.get("links") or []:
            if not isinstance(link, dict):
                continue
            target = _text(link.get("to"))
            if target in incoming:
                incoming[target].append(source)
                outgoing[source].append(target)
    event_graph: list[dict[str, Any]] = []
    for index, node in enumerate(nodes):
        node_id = _text(node.get("id"))
        guidance = node.get("guidance") if isinstance(node.get("guidance"), dict) else {}
        required = [
            str(item).strip()
            for item in (node.get("required_facts") or [])
            if str(item).strip()
        ]
        action = (
            required[0]
            if required
            else _text(guidance.get("story"), f"推进「{_text(node.get('title'), node_id)}」")
        )
        cause_nodes = incoming.get(node_id) or []
        event_graph.append(
            {
                "id": f"ev_{node_id}",
                "node_id": node_id,
                "order": index,
                "time": when,
                "location": place,
                "actors": actor_ids,
                "action": action,
                "cause_ids": [f"ev_{item}" for item in cause_nodes],
                "effect_ids": [f"ev_{item}" for item in outgoing.get(node_id, [])],
                "knowledge_effect": (
                    "可发现线索：" + "、".join(clue_by_node.get(node_id, []))
                    if clue_by_node.get(node_id)
                    else "推进对事件经过的判断"
                ),
                "foreshadow_refs": hook_by_node.get(node_id, []),
                "status": "planned",
            }
        )
    desire = f"查明{subject}在{place}失踪的真相，并决定如何在真相与安全之间收束。"
    conflict = _text(facts.get("motive"), "有人刻意隐瞒与失踪相关的秘密")
    desire_conflict_events = [
        {
            "event_id": event["id"],
            "node_id": event["node_id"],
            "desire": desire,
            "conflict": conflict,
            "event": event["action"],
            "stakes": f"{subject}的安全或「{place}」背后的秘密",
        }
        for event in event_graph
    ]
    return event_graph, desire_conflict_events


def build_foreshadowing_records(
    key_nodes: list[dict[str, Any]],
    case_facts: dict[str, Any],
    clues: list[dict[str, Any]],
    hook_events: list[dict[str, Any]] | None = None,
    endings: list[dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    nodes = [node for node in key_nodes if isinstance(node, dict) and node.get("id")]
    facts = case_facts if isinstance(case_facts, dict) else {}
    subject = _text(facts.get("subject"), "失踪者")
    place = _text(facts.get("place"), "主要现场")
    first_node = _text(nodes[0].get("id")) if nodes else ""
    final_node = _text(nodes[-1].get("id")) if nodes else ""
    record_list: list[dict[str, Any]] = []
    core_clue_ids = [
        _text(clue.get("id"))
        for clue in clues or []
        if isinstance(clue, dict)
        and _text(clue.get("id"))
        and _text(clue.get("truth_status"), "true") not in {"misleading", "forged"}
    ]
    record_list.append(
        {
            "id": "fs_gm_truth",
            "content": f"确认{subject}在{place}失踪的真相并作出终局选择",
            "hint_level": "核心真相",
            "tier": "strategic",
            "setup_node": first_node,
            "expected_payoff_node": final_node,
            "expected_payoff_act": "final",
            "status": "planned",
            "linked_characters": [subject],
            "linked_clues": core_clue_ids,
            "linked_conclusions": ["concl_generated_source"],
            "weight": "heavy",
            "plant_count": 0,
            "advance_count": 0,
            "payoff_count": 0,
            "operations": [],
        }
    )
    clue_ids = {_text(clue.get("id")) for clue in clues or [] if isinstance(clue, dict)}
    for hook in hook_events or []:
        if not isinstance(hook, dict):
            continue
        hook_id = _text(hook.get("id"))
        if not hook_id:
            continue
        node_ids = hook.get("node_ids") or ([hook.get("node_id")] if hook.get("node_id") else [])
        setup = _text(node_ids[0]) if node_ids else first_node
        linked_clue = _text(hook.get("clue_id"))
        record_list.append(
            {
                "id": f"fs_{hook_id}",
                "content": _text(hook.get("text"), hook_id),
                "hint_level": "背景钩子",
                "tier": "tactical",
                "setup_node": setup,
                "expected_payoff_node": final_node,
                "expected_payoff_act": "final",
                "status": "planned",
                "linked_characters": [_text(hook.get("field"))],
                "linked_clues": [linked_clue] if linked_clue in clue_ids else [],
                "linked_conclusions": [],
                "weight": "light",
                "plant_count": 0,
                "advance_count": 0,
                "payoff_count": 0,
                "operations": [],
            }
        )
    # Build per-node operation plan: plant at setup, advance at middle node, reveal at payoff.
    node_ids = [_text(node.get("id")) for node in nodes]
    plan_by_node: dict[str, list[dict[str, Any]]] = {node_id: [] for node_id in node_ids}
    for record in record_list:
        setup = record.get("setup_node")
        payoff = record.get("expected_payoff_node")
        ops: list[dict[str, Any]] = []
        if setup in plan_by_node:
            ops.append({"node_id": setup, "op": "plant"})
        middle_index = (
            node_ids.index(payoff) // 2
            if payoff in node_ids and setup in node_ids
            else len(node_ids) // 2
        )
        if node_ids:
            middle = node_ids[middle_index]
            if middle not in {setup, payoff} and setup in node_ids and payoff in node_ids:
                ops.append({"node_id": middle, "op": "advance"})
            if payoff in plan_by_node:
                ops.append({"node_id": payoff, "op": "reveal"})
        record["operations"] = ops
        for op in ops:
            plan_by_node.setdefault(op["node_id"], []).append(
                {"foreshadow_id": record["id"], "op": op["op"]}
            )
    plan = [
        {"node_id": node_id, "ops": ops}
        for node_id, ops in plan_by_node.items()
        if ops
    ]
    return record_list, plan


def compile_scene_character_briefs(
    npcs: list[dict[str, Any]], case_facts: dict[str, Any]
) -> list[dict[str, Any]]:
    facts = case_facts if isinstance(case_facts, dict) else {}
    place = _text(facts.get("place"), "主要现场")
    motive = _text(facts.get("motive"), "有人刻意隐瞒真相")
    briefs: list[dict[str, Any]] = []
    for npc in npcs[:4]:
        if not isinstance(npc, dict):
            continue
        voice = npc.get("voice") if isinstance(npc.get("voice"), dict) else {}
        sample_lines = [
            str(item).strip()
            for item in (voice.get("sample_lines") or [])
            if str(item).strip()
        ]
        knowledge = [
            str(item)
            for item in (npc.get("knowledge") or [])
            if str(item).strip()
        ]
        briefs.append(
            {
                "npc_id": _text(npc.get("id")),
                "name": _text(npc.get("name")),
                "current_goal": _text(npc.get("goal"), f"在{place}观察调查者"),
                "known_topics": knowledge[:2],
                "hidden_agenda": bool(npc.get("secret")),
                "suppressed_pressure": _text(
                    npc.get("suppressed_pressure"),
                    f"知道与「{motive}」有关的隐情，却不能说透。",
                ),
                "voice_tone": _text(voice.get("tone"), "克制"),
                "catchphrase": sample_lines[0][:60] if sample_lines else "",
            }
        )
    return briefs


def _scene_value(node: dict[str, Any], sequences: list[dict[str, Any]]) -> tuple[dict[str, Any], dict[str, Any]]:
    node_id = _text(node.get("id"))

    def _value_dict(value: Any) -> dict[str, Any]:
        return dict(value) if isinstance(value, dict) else {}

    for seq in sequences:
        if not isinstance(seq, dict):
            continue
        if node_id in (seq.get("node_ids") or []):
            entering = _value_dict(seq.get("entering_value"))
            leaving = _value_dict(seq.get("leaving_value"))
            if not entering:
                entering = {"truth_known": 0.0, "danger": 1}
            if not leaving:
                leaving = {"truth_known": 0.2, "danger": 2}
            return entering, leaving
    return {"truth_known": 0.0, "danger": 1}, {"truth_known": 0.2, "danger": 2}


def ensure_story_depth(
    sheet: dict[str, Any],
    *,
    element_label: str = "",
    mechanic_label: str = "",
    style_label: str = "",
    character: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """补齐/归一故事深度结构字段；可安全用于旧数据与分层 LLM 结果。"""
    data = sheet if isinstance(sheet, dict) else {}
    facts = data.get("case_facts") if isinstance(data.get("case_facts"), dict) else {}
    subject = _text(facts.get("subject"), "失踪者")
    place = _text(facts.get("place"), "主要现场")
    motive = _text(facts.get("motive"), "有人刻意隐瞒真相")
    cause = _text(facts.get("cause"), "现场痕迹被人为整理过")
    element = _text(element_label, _text(data.get("genre"), "故事"))
    style = _text(style_label, _text(data.get("tone"), "dark"))
    if not _text(data.get("controlling_idea")):
        data["controlling_idea"] = (
            f"在「{cause}」的阴影下，面对「{motive}」，调查者必须在真相与安全之间作出选择。"
        )
    if not _text(data.get("dramatic_question")):
        data["dramatic_question"] = (
            f"调查者能否及时确认「{subject}」在{place}失踪的真相，并承担揭开它所需的代价？"
        )
    if not isinstance(data.get("tone_constraints"), dict) or not data["tone_constraints"]:
        data["tone_constraints"] = {
            "genre": element,
            "tone": style,
            "content_rating": _text(data.get("content_rating"), "teen"),
            "style": {"mechanic": _text(mechanic_label, "")},
        }
    world_facts = data.get("world_facts")
    if not isinstance(world_facts, list) or not world_facts:
        data["world_facts"] = build_world_facts(facts)
    npcs = [
        enrich_character_profile(npc, facts, index=index)
        for index, npc in enumerate(data.get("npcs") or [])
        if isinstance(npc, dict)
    ]
    if npcs:
        data["npcs"] = npcs

    def _npc_is_antagonist(npc: dict[str, Any]) -> bool:
        if npc.get("is_antagonist") is True:
            return True
        role = str(npc.get("role") or "")
        return any(token in role for token in ("幕后", "主使", "主谋", "反派"))

    flagged_antagonist = next((npc for npc in npcs if _npc_is_antagonist(npc)), None)
    antagonist = data.get("antagonist")
    if isinstance(antagonist, dict) and antagonist:
        defaults = build_antagonist_profile(facts)
        merged = {**defaults, **antagonist}
        if not isinstance(merged.get("voice"), dict) or not merged.get("voice"):
            merged["voice"] = defaults["voice"]
        for key in ("goal", "means", "pressure", "secret", "role"):
            if not _text(merged.get(key)):
                merged[key] = defaults[key]
        merged["is_antagonist"] = True
        data["antagonist"] = enrich_character_profile(merged, facts, index=3)
    elif flagged_antagonist is not None:
        defaults = build_antagonist_profile(facts)
        voice = flagged_antagonist.get("voice")
        if not isinstance(voice, dict) or not voice:
            flagged_antagonist["voice"] = defaults["voice"]
        for key in ("means", "pressure"):
            if not _text(flagged_antagonist.get(key)):
                flagged_antagonist[key] = defaults[key]
        flagged_antagonist["is_antagonist"] = True
    else:
        data["antagonist"] = build_antagonist_profile(facts)
    protagonist = data.get("protagonist_profile")
    if not isinstance(protagonist, dict) or not protagonist:
        data["protagonist_profile"] = build_protagonist_profile(character, facts)
    elif any(
        protagonist.get(field) in (None, "", [], {})
        for field in (
            *DEPTH_PROFILE_FIELDS,
            "stakes",
            "personal_cost",
            "relationship_binding",
        )
    ):
        data["protagonist_profile"] = enrich_character_profile(
            protagonist, facts, index=2, is_protagonist=True
        )
    boundaries = data.get("information_boundaries")
    if not isinstance(boundaries, list) or not boundaries:
        data["information_boundaries"] = build_information_boundaries(npcs)
    key_nodes = [node for node in data.get("key_nodes") or [] if isinstance(node, dict)]
    acts = data.get("acts")
    sequences = data.get("sequences")
    if not isinstance(acts, list) or not acts or not isinstance(sequences, list) or not sequences:
        built_acts, built_sequences = build_acts_and_sequences(key_nodes, facts)
        if not isinstance(acts, list) or not acts:
            data["acts"] = built_acts
        if not isinstance(sequences, list) or not sequences:
            data["sequences"] = built_sequences
        sequences = data.get("sequences") or built_sequences
    else:
        sequences = list(sequences)
    if not isinstance(data.get("character_arcs"), list) or not data["character_arcs"]:
        arcs = []
        for npc in npcs:
            arcs.append(
                {
                    "character_id": _text(npc.get("id")),
                    "name": _text(npc.get("name")),
                    "arc": copy.deepcopy(npc.get("arc") or {}),
                }
            )
        if isinstance(data.get("protagonist_profile"), dict):
            arcs.append(
                {
                    "character_id": "protagonist",
                    "name": _text(data["protagonist_profile"].get("name"), "调查者"),
                    "arc": copy.deepcopy(data["protagonist_profile"].get("arc") or {}),
                }
            )
        data["character_arcs"] = arcs
    event_graph = data.get("event_graph")
    node_ids = {_text(node.get("id")) for node in key_nodes if node.get("id")}
    graph_node_ids = {
        _text(event.get("node_id"))
        for event in event_graph or []
        if isinstance(event, dict) and event.get("node_id")
    } if isinstance(event_graph, list) else set()
    if not isinstance(event_graph, list) or not event_graph or not node_ids <= graph_node_ids:
        built_graph, built_desire = build_event_graph(
            key_nodes,
            facts,
            npcs,
            data.get("clues") or [],
            data.get("hook_events") or [],
        )
        data["event_graph"] = built_graph
        data["desire_conflict_events"] = built_desire
    else:
        events = [event for event in event_graph if isinstance(event, dict)]
        desire_events = data.get("desire_conflict_events")
        event_ids = {_text(event.get("id")) for event in events}
        desire_event_ids = {
            _text(item.get("event_id"))
            for item in desire_events or []
            if isinstance(item, dict) and item.get("event_id")
        } if isinstance(desire_events, list) else set()
        if not isinstance(desire_events, list) or not event_ids <= desire_event_ids:
            desire = f"查明{subject}在{place}失踪的真相，并决定如何在真相与安全之间收束。"
            conflict = motive
            data["desire_conflict_events"] = [
                {
                    "event_id": event.get("id"),
                    "node_id": event.get("node_id"),
                    "desire": desire,
                    "conflict": conflict,
                    "event": _text(event.get("action"), "推进调查"),
                    "stakes": f"{subject}的安全或「{place}」背后的秘密",
                }
                for event in events
            ]
    records = data.get("foreshadowing_records")
    if not isinstance(records, list) or not records:
        built_records, built_plan = build_foreshadowing_records(
            key_nodes,
            facts,
            data.get("clues") or [],
            data.get("hook_events") or [],
            data.get("endings") or [],
        )
        data["foreshadowing_records"] = built_records
        data["foreshadowing_plan"] = built_plan
    if not isinstance(data.get("foreshadowing_plan"), list) or not data["foreshadowing_plan"]:
        data["foreshadowing_plan"] = [
            {
                "node_id": _text(record.get("setup_node")),
                "ops": [{"foreshadow_id": _text(record.get("id")), "op": "plant"}],
            }
            for record in data.get("foreshadowing_records") or []
            if isinstance(record, dict) and record.get("setup_node")
        ]
    plan_by_node: dict[str, list[dict[str, Any]]] = {}
    for item in data.get("foreshadowing_plan") or []:
        if not isinstance(item, dict):
            continue
        node_id = _text(item.get("node_id"))
        if node_id and isinstance(item.get("ops"), list):
            plan_by_node[node_id] = list(item["ops"])
    node_order = {
        _text(node.get("id")): index
        for index, node in enumerate(key_nodes)
        if _text(node.get("id"))
    }
    for record in data.get("foreshadowing_records") or []:
        if not isinstance(record, dict):
            continue
        fid = _text(record.get("id"))
        if not fid:
            continue
        reveal_positions: list[tuple[str, int, int]] = []
        for nid, ops in plan_by_node.items():
            nidx = node_order.get(nid, -1)
            if nidx < 0:
                continue
            for op_index, op in enumerate(ops):
                if (
                    isinstance(op, dict)
                    and _text(op.get("foreshadow_id")) == fid
                    and op.get("op") == "reveal"
                ):
                    reveal_positions.append((nid, nidx, op_index))
        for reveal_node, reveal_index, reveal_op_index in reveal_positions:
            has_prior_setup = False
            for nid, ops in plan_by_node.items():
                nidx = node_order.get(nid, -1)
                if nidx < 0:
                    continue
                for op_index, op in enumerate(ops):
                    if not isinstance(op, dict):
                        continue
                    if (
                        _text(op.get("foreshadow_id")) == fid
                        and op.get("op") in {"plant", "advance"}
                        and (
                            nidx < reveal_index
                            or (nidx == reveal_index and op_index < reveal_op_index)
                        )
                    ):
                        has_prior_setup = True
                        break
                if has_prior_setup:
                    break
            if has_prior_setup:
                continue
            setup_node = _text(record.get("setup_node"))
            if setup_node not in node_order or node_order[setup_node] >= reveal_index:
                earlier = [
                    nid for nid, index in node_order.items() if index < reveal_index
                ]
                setup_node = (
                    earlier[-1] if earlier else reveal_node
                )
            setup_ops = plan_by_node.setdefault(setup_node, [])
            if not any(
                isinstance(op, dict)
                and _text(op.get("foreshadow_id")) == fid
                and op.get("op") in {"plant", "advance"}
                for op in setup_ops
            ):
                if node_order.get(setup_node, -1) == reveal_index:
                    insert_at = next(
                        (
                            i
                            for i, op in enumerate(setup_ops)
                            if isinstance(op, dict)
                            and _text(op.get("foreshadow_id")) == fid
                            and op.get("op") == "reveal"
                        ),
                        len(setup_ops),
                    )
                    setup_ops.insert(
                        insert_at, {"foreshadow_id": fid, "op": "plant"}
                    )
                else:
                    setup_ops.append({"foreshadow_id": fid, "op": "plant"})
            record["setup_node"] = setup_node
            record_ops = (
                list(record.get("operations"))
                if isinstance(record.get("operations"), list)
                else []
            )
            if not any(
                isinstance(op, dict)
                and _text(op.get("node_id")) == setup_node
                and op.get("op") == "plant"
                for op in record_ops
            ):
                record_ops.append({"node_id": setup_node, "op": "plant"})
            record["operations"] = record_ops
    data["foreshadowing_plan"] = [
        {"node_id": nid, "ops": ops}
        for nid, ops in plan_by_node.items()
        if ops
    ]
    _ensure_key_item_metadata(key_nodes, data.get("clues") or [], facts)
    existing_anchors = (
        data.get("timeline_anchors")
        if isinstance(data.get("timeline_anchors"), list)
        else []
    )
    if not existing_anchors:
        data["timeline_anchors"] = build_timeline_anchors(data)
    else:
        rebuilt_anchors = build_timeline_anchors(data)
        covered_nodes = {
            _text(node_id)
            for anchor in existing_anchors
            if isinstance(anchor, dict)
            for node_id in anchor.get("node_ids") or []
        }
        known_node_ids = {_text(node.get("id")) for node in key_nodes if node.get("id")}
        existing_anchor_issues = timeline_validation_issues(
            {**data, "timeline_anchors": existing_anchors}
        )
        if (
            (known_node_ids - covered_nodes)
            or existing_anchor_issues
            or (len(rebuilt_anchors) > 1 and len(existing_anchors) <= 1)
        ):
            data["timeline_anchors"] = rebuilt_anchors
    protagonist_stakes = (
        {
            "stakes": _text(data["protagonist_profile"].get("stakes")),
            "personal_cost": _text(data["protagonist_profile"].get("personal_cost")),
            "relationship_binding": _text(
                data["protagonist_profile"].get("relationship_binding")
            ),
            "fear": _text(data["protagonist_profile"].get("fear")),
        }
        if isinstance(data.get("protagonist_profile"), dict)
        else {}
    )
    for node in key_nodes:
        node_id = _text(node.get("id"))
        scene_card = (
            dict(node.get("scene_card"))
            if isinstance(node.get("scene_card"), dict)
            else {}
        )
        entering, leaving = _scene_value(node, sequences)
        if not _text(scene_card.get("scene_goal")):
            guidance = node.get("guidance") if isinstance(node.get("guidance"), dict) else {}
            scene_card["scene_goal"] = _text(
                guidance.get("story"),
                _text(node.get("title"), "推进当前调查场景"),
            )
        if not _text(scene_card.get("conflict")):
            scene_card["conflict"] = f"调查推进与「{motive}」之间的对抗。"
        if not isinstance(scene_card.get("entering_value"), dict):
            scene_card["entering_value"] = entering
        if not isinstance(scene_card.get("leaving_value"), dict):
            scene_card["leaving_value"] = leaving
        if not isinstance(scene_card.get("character_briefs"), list) or not scene_card["character_briefs"]:
            scene_card["character_briefs"] = compile_scene_character_briefs(npcs, facts)
        if not isinstance(scene_card.get("foreshadow_ops"), list):
            scene_card["foreshadow_ops"] = copy.deepcopy(plan_by_node.get(node_id, []))
        else:
            scene_card.setdefault("foreshadow_ops", plan_by_node.get(node_id, []))
        if not isinstance(scene_card.get("information_allowed"), list):
            required = [
                str(item)
                for item in (node.get("required_facts") or [])
                if str(item).strip()
            ]
            scene_card["information_allowed"] = required or ["当前场景现场痕迹与公开对话"]
        if not isinstance(scene_card.get("information_forbidden"), list):
            scene_card["information_forbidden"] = [
                "gm_truth",
                "未发现线索原文",
                "其他角色 secret_line",
                "未来节点内容",
            ]
        if protagonist_stakes and not isinstance(scene_card.get("protagonist_stakes"), dict):
            scene_card["protagonist_stakes"] = copy.deepcopy(protagonist_stakes)
        node["scene_card"] = scene_card
    # Keep a copy in the canonical characters/outline stage data shape.
    data["key_nodes"] = key_nodes
    return data


def story_depth_report(sheet: dict[str, Any] | None) -> dict[str, Any]:
    """确定性深度报告：评估 v4 结构化字段覆盖与事件图/伏笔完整性。"""
    data = sheet if isinstance(sheet, dict) else {}
    npcs = [item for item in data.get("npcs") or [] if isinstance(item, dict)]
    profiles = list(npcs)
    if isinstance(data.get("protagonist_profile"), dict):
        profiles.append(data["protagonist_profile"])

    def profile_complete(profile: dict[str, Any]) -> bool:
        for field in DEPTH_PROFILE_FIELDS:
            value = profile.get(field)
            if value in (None, "", [], {}):
                return False
        return True

    complete_profiles = sum(1 for item in profiles if profile_complete(item))
    nodes = [item for item in data.get("key_nodes") or [] if isinstance(item, dict)]
    graph = [item for item in data.get("event_graph") or [] if isinstance(item, dict)]
    node_ids = {_text(node.get("id")) for node in nodes if node.get("id")}
    graph_node_ids = {_text(event.get("node_id")) for event in graph if event.get("node_id")}
    event_ids = {_text(event.get("id")) for event in graph if event.get("id")}
    orphans = 0
    for event in graph:
        refs = list(event.get("cause_ids") or []) + list(event.get("effect_ids") or [])
        if any(str(ref) not in event_ids for ref in refs):
            orphans += 1
        if _text(event.get("node_id")) and _text(event.get("node_id")) not in node_ids:
            orphans += 1
    desire_events = [item for item in data.get("desire_conflict_events") or [] if isinstance(item, dict)]
    desire_ids = {_text(item.get("event_id")) for item in desire_events if item.get("event_id")}
    desire_complete = sum(
        1
        for item in desire_events
        if _text(item.get("desire")) and _text(item.get("conflict")) and _text(item.get("event"))
    )
    scene_plans = [
        node for node in nodes
        if isinstance(node.get("scene_card"), dict)
        and _text((node.get("scene_card") or {}).get("scene_goal"))
        and _text((node.get("scene_card") or {}).get("conflict"))
        and (node.get("scene_card") or {}).get("character_briefs") is not None
        and isinstance((node.get("scene_card") or {}).get("foreshadow_ops"), list)
    ]
    records = [item for item in data.get("foreshadowing_records") or [] if isinstance(item, dict)]
    planted = sum(1 for item in records if item.get("setup_node"))
    paid = sum(1 for item in records if item.get("status") == "paid")
    arcs = [item for item in data.get("character_arcs") or [] if isinstance(item, dict)]
    key_items = [
        item
        for node in nodes
        for item in (node.get("key_items") or [])
        if isinstance(item, dict)
    ]
    item_provenance_count = sum(
        1
        for item in key_items
        if isinstance(item.get("key_item_provenance"), dict)
        and _text((item.get("key_item_provenance") or {}).get("setup_node"))
    )
    differentiation = npc_differentiation_report(data)
    antagonist = antagonist_status(data)
    stakes = protagonist_stakes_status(data)
    timeline_anchors = [
        item for item in data.get("timeline_anchors") or [] if isinstance(item, dict)
    ]
    return {
        "controlling_idea_present": bool(_text(data.get("controlling_idea"))),
        "dramatic_question_present": bool(_text(data.get("dramatic_question"))),
        "world_facts_count": len(data.get("world_facts") or []),
        "information_boundaries_count": len(data.get("information_boundaries") or []),
        "character_profile_count": len(profiles),
        "character_profile_complete_count": complete_profiles,
        "character_profile_complete_rate": round(complete_profiles / len(profiles), 3) if profiles else None,
        "character_arc_count": len(arcs),
        "acts_count": len(data.get("acts") or []),
        "sequences_count": len(data.get("sequences") or []),
        "event_graph_count": len(graph),
        "event_graph_node_coverage": round(
            len(node_ids & graph_node_ids) / len(node_ids), 3
        ) if node_ids else None,
        "event_graph_orphans": orphans,
        "desire_conflict_event_count": len(desire_events),
        "desire_conflict_coverage": round(
            len(desire_ids & event_ids) / len(event_ids), 3
        ) if event_ids else None,
        "desire_conflict_complete_rate": round(
            desire_complete / len(desire_events), 3
        ) if desire_events else None,
        "scene_plan_count": len(scene_plans),
        "scene_plan_coverage": round(len(scene_plans) / len(nodes), 3) if nodes else None,
        "foreshadowing_record_count": len(records),
        "foreshadowing_planned_count": planted,
        "foreshadowing_paid_count": paid,
        "foreshadowing_unresolved_rate": round(
            (len(records) - paid) / len(records), 3
        ) if records else None,
        "foreshadowing_plan_node_count": len(data.get("foreshadowing_plan") or []),
        "antagonist_present": antagonist["present"],
        "npc_distinct": differentiation["distinct"],
        "protagonist_stakes_present": stakes["profile_present"],
        "protagonist_stakes_in_scene_briefs": stakes["in_scene_briefs"],
        "key_item_count": len(key_items),
        "key_item_provenance_count": item_provenance_count,
        "timeline_anchor_count": len(timeline_anchors),
        "timeline_anchor_node_coverage": (
            round(
                len(
                    {
                        _text(node_id)
                        for anchor in timeline_anchors
                        for node_id in (anchor.get("node_ids") or [])
                    }
                    & node_ids
                )
                / len(node_ids),
                3,
            )
            if node_ids
            else None
        ),
    }
