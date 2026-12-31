"""故事生成确定性门禁与占位残留修复。

边界：
- 只检查事实具体性、引用可解析与占位模板残留，不限制题材、风格或情节想象；
- 修复只把通用占位句改写为当前故事已有事实/节点/线索派生文本，不新增主线事实；
- 门禁错误不会静默通过：调用方记录 generation_gate，真实模型路径可显式失败重生成。
"""

from __future__ import annotations

from app.domain.story_triggers import (
    get_story_triggers,
    has_story_triggers,
    set_story_triggers,
)

import copy
import re
from typing import Any

SCHEMA_VERSION = "story_generation_gate.v1"

GENERIC_SUBJECTS = {"失踪者", "相关者", "核心人物", "事件相关人员", "主要人物"}
GENERIC_PLACES = {"主要现场", "核心现场"}
GENERIC_ITEMS = {"现场遗留物", "一件现场遗留物"}
GENERIC_MOTIVES = {"有人刻意隐瞒真相", "有人隐瞒了真相"}
GENERIC_CAUSES = {"现场痕迹被人为整理过"}
# 早期阶段使用确定性占位 case_facts 时产生的模板化文案特征。
PLACEHOLDER_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"推动「[^」]*」失踪事件并掩盖真相的幕后人物"),
    re.compile(r"表面身份之外，还与「[^」]*」事件未被公开的一层关系有关"),
    re.compile(r"以「[^」]*」的身份知道现场情况并非表面所见"),
    re.compile(r"只有建立信任或看到可交叉印证的证据，才会说出与「[^」]*」有关的细节"),
    re.compile(r"失踪者在主要现场失踪的核心异常"),
    re.compile(r"反复回避与「现场遗留物」相关的线索"),
    re.compile(r"确认「核心现场」的秘密"),
    re.compile(r"「核心现场」"),
    re.compile(r"「事件相关人员」"),
    re.compile(r"「现场遗留物」"),
    re.compile(r"确保「[^」]*」中的主要现场"),
    re.compile(r"失踪相关的核心异常"),
    re.compile(r"直接受益者，也是最早布置现场的人"),
    re.compile(r"阻止调查者接近.+?的真相"),
    re.compile(r"「[^」]*」失踪事件"),
    re.compile(r"\{\s*['\"][^}]{1,120}\}"),
)


def _txt(value: Any) -> str:
    return str(value or "").strip()


def has_placeholder_text(value: Any) -> bool:
    text = _txt(value)
    if not text:
        return False
    return any(pattern.search(text) for pattern in PLACEHOLDER_PATTERNS)


_DEFAULT_NPC_NAMES = {"幕后主使", "幕后人物", "相关者", "事件相关人员"}
_UNNAMED_ROLE_PREFIXES = (
    "熟悉",
    "掌管",
    "改写",
    "按禁忌",
    "负责",
    "借传闻",
    "主持",
    "冒用",
    "掌握",
    "旧案经办人",
    "家族",
)
_UNNAMED_ROLE_SUFFIXES = (
    "联络人",
    "代理人",
    "知情者",
    "召集人",
    "守护者",
    "医师",
    "守物人",
    "幕后主使",
    "幕后人物",
    "乘客",
    "被困者",
    "隐瞒者",
)


def is_unnamed_placeholder_npc(npc: Any) -> bool:
    """识别确定性兜底生成的无名占位 NPC（如“熟悉潮汐暗道的联络人”）。"""
    if not isinstance(npc, dict):
        return False
    name = _txt(npc.get("name")) or _txt(npc.get("id"))
    role = _txt(npc.get("role"))
    if not name or name in _DEFAULT_NPC_NAMES:
        return True
    if _txt(npc.get("id")) in {"informant", "witness"} and name in {
        "知情者",
        "沉默的见证人",
    }:
        return False
    if name == role and (
        name.startswith(_UNNAMED_ROLE_PREFIXES)
        or name.endswith(_UNNAMED_ROLE_SUFFIXES)
        or "的" in name
    ):
        return True
    if name in role and (
        name.startswith(_UNNAMED_ROLE_PREFIXES)
        or name.endswith(_UNNAMED_ROLE_SUFFIXES)
    ):
        return True
    return False


def _texts(value: Any) -> list[str]:
    if isinstance(value, list):
        return [_txt(item) for item in value if _txt(item)]
    if isinstance(value, dict):
        return [_txt(item) for item in value.values() if _txt(item)]
    text = _txt(value)
    return [text] if text else []


def case_facts_issues(case_facts: Any) -> list[dict[str, str]]:
    """检查 case_facts 是否仍是生成器兜底的泛化占位值。"""
    facts = case_facts if isinstance(case_facts, dict) else {}
    issues: list[dict[str, str]] = []
    checks = (
        ("subject", GENERIC_SUBJECTS, "主体"),
        ("place", GENERIC_PLACES, "地点"),
        ("item", GENERIC_ITEMS, "关键物品"),
        ("motive", GENERIC_MOTIVES, "动机"),
        ("cause", GENERIC_CAUSES, "原因"),
    )
    for field, generic_values, label in checks:
        value = _txt(facts.get(field))
        if not value:
            issues.append(
                {
                    "code": "case_facts.placeholder",
                    "field": f"case_facts.{field}",
                    "detail": f"case_facts.{field}（{label}）为空",
                }
            )
            continue
        if value in generic_values or "中的主要现场" in value:
            issues.append(
                {
                    "code": "case_facts.placeholder",
                    "field": f"case_facts.{field}",
                    "detail": f"case_facts.{field}（{label}）仍是通用占位值：{value}",
                }
            )
    return issues


def case_facts_is_concrete(case_facts: Any) -> bool:
    return not case_facts_issues(case_facts)


_CASE_FACT_ALIASES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("subject", ("who", "person", "victim", "missing_person", "核心人物", "主体", "人物")),
    ("time_anchor", ("when", "time", "时间")),
    ("place", ("where", "location", "site", "地点")),
    ("motive", ("why", "motive_reason", "动机")),
    ("cause", ("how", "what", "cause_detail", "经过", "原因")),
    ("item", ("key_item", "object", "artifact", "关键物品", "物品", "evidence_item")),
)


def _alias_value(raw: Any, keys: tuple[str, ...]) -> str:
    if not isinstance(raw, dict):
        return ""
    for key in keys:
        value = raw.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
        if isinstance(value, dict):
            for nested_key in ("text", "name", "value", "description", "content"):
                nested = value.get(nested_key)
                if isinstance(nested, str) and nested.strip():
                    return nested.strip()
        if isinstance(value, list):
            parts = [_txt(item) for item in value if _txt(item)]
            if parts:
                return "、".join(parts)[:160]
    return ""


def _collect_list_candidates(
    items: list[dict[str, Any]], keys: tuple[str, ...]
) -> list[str]:
    candidates: list[str] = []
    for item in items:
        value = _alias_value(item, keys)
        if value and value not in candidates:
            candidates.append(value)
    return candidates


def _choose_subject(candidates: list[str], story: dict[str, Any]) -> str:
    if not candidates:
        return ""
    context_text = " ".join(
        [
            _txt(story.get("gm_truth")),
            _txt(story.get("premise")),
            *(_texts(story.get("opening"))),
            *[
                _txt(clue.get("text"))
                for clue in (story.get("clues") or [])
                if isinstance(clue, dict)
            ],
        ]
    )
    collective = {"调查队", "调查员", "玩家", "众人", "团队", "调查小组", "人们"}
    scored: list[tuple[int, int, str]] = []
    for index, candidate in enumerate(candidates):
        # 主体字段应是短的人名/组织名，不能是整句经过描述。
        if len(candidate) > 24 or any(mark in candidate for mark in "，。；：,;"):
            continue
        score = 0
        if candidate not in collective:
            score += 4
        if candidate and candidate in context_text:
            score += 2
        if len(candidate) <= 16:
            score += 1
        scored.append((score, -index, candidate))
    if scored:
        scored.sort(reverse=True)
        return scored[0][2]
    fallback = next(
        (
            candidate
            for candidate in candidates
            if len(candidate) <= 16
            and not any(mark in candidate for mark in "，。；：,;")
        ),
        "",
    )
    return fallback


def _aggregate_case_facts_list(
    raw_items: list[Any], story: dict[str, Any] | None = None
) -> dict[str, Any]:
    items = [item for item in raw_items if isinstance(item, dict)]
    if not items:
        return {}
    story = story if isinstance(story, dict) else {}
    subject_candidates = _collect_list_candidates(items, _CASE_FACT_ALIASES[0][1])
    subject = _choose_subject(subject_candidates, story)
    place_candidates = [
        item
        for item in _collect_list_candidates(items, _CASE_FACT_ALIASES[2][1])
        if len(item) <= 32 and not any(mark in item for mark in "。；;")
    ]
    place = place_candidates[0] if place_candidates else ""
    time_anchor = _alias_value(items[0], _CASE_FACT_ALIASES[1][1]) or (
        _collect_list_candidates(items, _CASE_FACT_ALIASES[1][1])[0]
        if _collect_list_candidates(items, _CASE_FACT_ALIASES[1][1])
        else ""
    )
    motive_candidates = _collect_list_candidates(items, _CASE_FACT_ALIASES[3][1])
    cause_candidates = _collect_list_candidates(items, _CASE_FACT_ALIASES[4][1])
    item_candidates = [
        item
        for item in _collect_list_candidates(items, _CASE_FACT_ALIASES[5][1])
        if len(item) <= 24 and not any(mark in item for mark in "，。；：,;")
    ]
    return {
        "id": _txt(items[0].get("id")) or "case_generated",
        "subject": subject,
        "time_anchor": time_anchor,
        "place": place,
        "item": item_candidates[0] if item_candidates else "",
        "motive": (motive_candidates[0][:80] if motive_candidates else ""),
        "cause": (cause_candidates[0][:80] if cause_candidates else ""),
        "fact_items": copy.deepcopy(items),
    }


def _fill_case_facts_from_story(facts: dict[str, Any], story: dict[str, Any]) -> dict[str, Any]:
    """占位/缺失字段从已有故事内容派生具体值，不写回通用模板。"""
    result = copy.deepcopy(facts)
    gm_truth = _txt(story.get("gm_truth"))
    clues = [
        clue for clue in (story.get("clues") or []) if isinstance(clue, dict)
    ]
    nodes = [node for node in (story.get("key_nodes") or []) if isinstance(node, dict)]
    npcs = [npc for npc in (story.get("npcs") or []) if isinstance(npc, dict)]
    key_items = [
        _txt(item.get("name"))
        for node in nodes
        for item in (node.get("key_items") or [])
        if isinstance(item, dict) and _txt(item.get("name"))
    ]
    first_clue = next((_txt(clue.get("text")) for clue in clues if _txt(clue.get("text"))), "")
    first_node_title = ""
    for node in nodes:
        title = _txt(node.get("title"))
        if title:
            first_node_title = title.split("：")[-1].split(":")[-1].strip() or title
            break
    first_npc_name = next((_txt(npc.get("name")) for npc in npcs if _txt(npc.get("name"))), "")
    if not _txt(result.get("subject")):
        candidate = ""
        if gm_truth:
            match = re.match(
                r"^([一-龥A-Za-z0-9·（）()]{2,16}?)(?:在|是|将|把|曾|与|和|于|被|为了|借助|利用|通过)",
                gm_truth,
            )
            if match and match.group(1) not in GENERIC_SUBJECTS:
                candidate = match.group(1)
        result["subject"] = candidate or first_npc_name or "核心事件当事人"
    if not _txt(result.get("place")):
        result["place"] = first_node_title or "当前调查地点"
    if not _txt(result.get("time_anchor")):
        anchors = [
            _txt(item.get("label") or item.get("time_text"))
            for item in (story.get("timeline_anchors") or [])
            if isinstance(item, dict) and _txt(item.get("label") or item.get("time_text"))
        ]
        result["time_anchor"] = anchors[0] if anchors else "当前案发时段"
    if not _txt(result.get("item")):
        result["item"] = (
            key_items[0]
            if key_items
            else (first_clue[:24].rstrip("，。！？；：") if first_clue else "关键证物")
        )
    if not _txt(result.get("motive")):
        result["motive"] = gm_truth[:120] or (
            _txt(story.get("premise"))[:120] or "掩盖与当前事件相关的隐情"
        )
    if not _txt(result.get("cause")):
        result["cause"] = first_clue[:120] or (
            gm_truth[:120] or _txt(story.get("premise"))[:120] or "当前事件的异常经过"
        )
    return result


def normalize_case_facts(
    raw: Any, story: dict[str, Any] | None = None
) -> dict[str, Any]:
    """把模型可能返回的 dict/list/别名 case_facts 归一为单个规范对象。"""
    facts: dict[str, Any] = {}
    if isinstance(raw, list):
        facts = _aggregate_case_facts_list(raw, story)
    elif isinstance(raw, dict):
        facts = copy.deepcopy(raw)
        for canonical, keys in _CASE_FACT_ALIASES:
            current = facts.get(canonical)
            if isinstance(current, str) and current.strip():
                continue
            value = _alias_value(facts, (canonical, *keys))
            facts[canonical] = value if value else ""
    else:
        facts = {}
    if story is not None:
        facts = _fill_case_facts_from_story(facts, story)
    return facts


def _npc_placeholder_issues(npc: Any, prefix: str) -> list[dict[str, str]]:
    if not isinstance(npc, dict):
        return []
    issues: list[dict[str, str]] = []
    npc_label = _txt(npc.get("name")) or _txt(npc.get("id")) or prefix
    for field in (
        "role",
        "public_identity",
        "hidden_identity",
        "secret",
        "desire",
        "goal",
        "motivation",
        "fear",
        "flaw",
        "mask",
        "voice",
        "trust_condition",
        "knowledge",
        "knowledge_tiers",
    ):
        value = npc.get(field)
        for text in _texts(value):
            if has_placeholder_text(text):
                issues.append(
                    {
                        "code": "npc.placeholder_text",
                        "field": f"{prefix}.{npc_label}.{field}",
                        "detail": f"{npc_label}.{field} 含占位模板文案：{text[:80]}",
                    }
                )
                break
    return issues


def evaluate_story_generation_gate(story: dict[str, Any]) -> dict[str, Any]:
    """对生成故事做确定性门禁；只输出 issue 列表，不改故事。"""
    data = story if isinstance(story, dict) else {}
    issues: list[dict[str, str]] = []
    issues.extend(case_facts_issues(data.get("case_facts")))
    for index, npc in enumerate(data.get("npcs") or []):
        if is_unnamed_placeholder_npc(npc):
            issues.append(
                {
                    "code": "npc.placeholder_unnamed_actor",
                    "field": f"npcs[{index}].name",
                    "detail": f"存在未命名的占位式 NPC：{_txt((npc or {}).get('name') or (npc or {}).get('role'))}",
                }
            )
        issues.extend(_npc_placeholder_issues(npc, f"npcs[{index}]"))
    if isinstance(data.get("antagonist"), dict) and data["antagonist"]:
        if is_unnamed_placeholder_npc(data["antagonist"]):
            issues.append(
                {
                    "code": "npc.placeholder_unnamed_actor",
                    "field": "antagonist.name",
                    "detail": f"反派条目为未命名占位：{_txt(data['antagonist'].get('name') or data['antagonist'].get('role'))}",
                }
            )
        issues.extend(_npc_placeholder_issues(data["antagonist"], "antagonist"))
    if isinstance(data.get("protagonist_profile"), dict) and data["protagonist_profile"]:
        issues.extend(
            _npc_placeholder_issues(data["protagonist_profile"], "protagonist_profile")
        )
    for index, trigger in enumerate(get_story_triggers(data)):
        if not isinstance(trigger, dict):
            continue
        for field in (
            "trigger",
            "mechanism_ref",
            "failure_effect",
            "recovery_condition",
        ):
            text = _txt(trigger.get(field))
            if field == "mechanism_ref" and not text:
                issues.append(
                    {
                        "code": "san.mechanism_ref_missing",
                        "field": f"san_triggers[{index}].mechanism_ref",
                        "detail": "SAN 触发缺少机制绑定",
                    }
                )
            elif has_placeholder_text(text):
                issues.append(
                    {
                        "code": "san.placeholder_text",
                        "field": f"san_triggers[{index}].{field}",
                        "detail": f"SAN 触发 {field} 含占位模板文案：{text[:80]}",
                    }
                )
    deduped: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for issue in issues:
        key = (issue.get("code", ""), issue.get("field", ""))
        if key in seen:
            continue
        seen.add(key)
        deduped.append(issue)
    return {
        "schema_version": SCHEMA_VERSION,
        "passed": not deduped,
        "error_count": len(deduped),
        "issues": deduped,
    }


def _story_anchor(story: dict[str, Any]) -> str:
    facts = story.get("case_facts") if isinstance(story.get("case_facts"), dict) else {}
    place = _txt(facts.get("place"))
    if place and place not in GENERIC_PLACES and "中的主要现场" not in place:
        return place
    for node in story.get("key_nodes") or []:
        if isinstance(node, dict):
            title = _txt(node.get("title"))
            if title:
                return title[:24]
    for clue in story.get("clues") or []:
        if isinstance(clue, dict):
            text = _txt(clue.get("text"))
            if text:
                return text[:24]
    premise = _txt(story.get("premise"))
    if premise:
        return premise[:24]
    return _txt(story.get("title"))[:24] or "当前案件"


def _concrete_fact_text(story: dict[str, Any]) -> dict[str, str]:
    facts = story.get("case_facts") if isinstance(story.get("case_facts"), dict) else {}
    anchor = _story_anchor(story)
    return {
        "subject": (
            _txt(facts.get("subject"))
            if _txt(facts.get("subject")) not in GENERIC_SUBJECTS
            else ""
        ),
        "place": (
            _txt(facts.get("place"))
            if _txt(facts.get("place")) not in GENERIC_PLACES
            and "中的主要现场" not in _txt(facts.get("place"))
            else anchor
        ),
        "item": (
            _txt(facts.get("item"))
            if _txt(facts.get("item")) not in GENERIC_ITEMS
            else ""
        ),
        "cause": (
            _txt(facts.get("cause"))
            if _txt(facts.get("cause")) not in GENERIC_CAUSES
            else ""
        ),
        "motive": (
            _txt(facts.get("motive"))
            if _txt(facts.get("motive")) not in GENERIC_MOTIVES
            else ""
        ),
        "time_anchor": _txt(facts.get("time_anchor")),
        "anchor": anchor,
    }


def _linked_clue_texts(story: dict[str, Any], npc: dict[str, Any]) -> list[str]:
    npc_keys = {
        _txt(npc.get("id")),
        _txt(npc.get("name")),
    } - {""}
    texts: list[str] = []
    for clue in story.get("clues") or []:
        if not isinstance(clue, dict):
            continue
        source = _txt(clue.get("source_npc"))
        if source and source in npc_keys:
            text = _txt(clue.get("text"))
            if text and text not in texts:
                texts.append(text)
        if len(texts) >= 3:
            break
    return texts


def _clean_npc_fields(
    story: dict[str, Any], npc: dict[str, Any]
) -> list[dict[str, Any]]:
    repairs: list[dict[str, Any]] = []
    if not isinstance(npc, dict):
        return repairs
    facts = _concrete_fact_text(story)
    anchor = facts["anchor"]
    name = _txt(npc.get("name")) or _txt(npc.get("id")) or "相关者"
    public_identity = _txt(npc.get("public_identity"))
    if has_placeholder_text(public_identity) or not public_identity:
        raw_role = _txt(npc.get("role"))
        public_identity = (
            raw_role if raw_role and not has_placeholder_text(raw_role) else name
        )
        npc["public_identity"] = public_identity

    if has_placeholder_text(npc.get("role")):
        npc["role"] = public_identity or f"与「{anchor}」有关的知情者"
        repairs.append({"field": "npcs.role", "action": "placeholder_rewritten"})

    if has_placeholder_text(npc.get("hidden_identity")):
        secret = _txt(npc.get("secret"))
        if secret and not has_placeholder_text(secret):
            npc["hidden_identity"] = f"暗中{secret[:80]}"
        else:
            npc["hidden_identity"] = (
                f"对外以「{public_identity}」示人，实则与「{anchor}」的隐情有关。"
            )
        repairs.append(
            {"field": "npcs.hidden_identity", "action": "placeholder_rewritten"}
        )
    if has_placeholder_text(npc.get("secret")):
        hidden = _txt(npc.get("hidden_identity"))
        npc["secret"] = (
            hidden[:80]
            if hidden and not has_placeholder_text(hidden)
            else f"隐瞒了自己与「{anchor}」事件有关的内情。"
        )
        repairs.append({"field": "npcs.secret", "action": "placeholder_rewritten"})

    goal = _txt(npc.get("goal"))
    for field in ("desire", "goal", "motivation"):
        if not has_placeholder_text(npc.get(field)):
            continue
        if field == "desire" and goal and not has_placeholder_text(goal):
            replacement = (
                f"在维持「{goal[:40]}」的同时，避免被调查者借「{anchor}」追查到自身。"
            )
        elif goal and not has_placeholder_text(goal):
            replacement = goal
        elif facts["anchor"]:
            secret = _txt(npc.get("secret"))
            if secret and not has_placeholder_text(secret):
                replacement = (
                    f"守住「{secret[:40]}」不被调查者借「{anchor}」追查出来。"
                )
            else:
                replacement = f"在「{anchor}」的调查中保全自己并摆脱旧事牵连。"
        else:
            replacement = f"在调查中保全自己并避免被卷入更大麻烦。"
        npc[field] = replacement
        repairs.append({"field": f"npcs.{field}", "action": "placeholder_rewritten"})

    raw_knowledge = npc.get("knowledge")
    knowledge_items = _texts(raw_knowledge)
    if any(has_placeholder_text(item) for item in knowledge_items):
        linked = _linked_clue_texts(story, npc)
        if linked:
            replacement_knowledge = [
                f"能提供线索：{text[:100]}" for text in linked[:3]
            ]
        elif facts["subject"] and facts["item"] and facts["cause"]:
            replacement_knowledge = [
                f"{facts['time_anchor'] or '案发时段'}在{facts['place']}附近见过与"
                f"「{facts['subject']}」有关的异常情况。",
                f"知道「{facts['item']}」并非自然留下，其异常与「{facts['cause']}」有关；"
                "是否说出取决于信任。",
            ]
        else:
            secret = _txt(npc.get("secret"))
            replacement_knowledge = [
                f"掌握「{anchor}」中尚未公开的具体细节，细节只向取得信任者透露。",
            ]
            if secret and not has_placeholder_text(secret):
                replacement_knowledge.append(f"自己知道：{secret[:100]}")
        npc["knowledge"] = replacement_knowledge
        tiers = [replacement_knowledge[:1]]
        if len(replacement_knowledge) >= 2:
            tiers.append(replacement_knowledge[1:2])
        if len(replacement_knowledge) >= 3:
            tiers.append(replacement_knowledge[2:])
        npc["knowledge_tiers"] = [tier for tier in tiers if tier]
        repairs.append(
            {"field": "npcs.knowledge", "action": "placeholder_rewritten"}
        )
    if any(has_placeholder_text(item) for item in _texts(npc.get("knowledge_tiers"))):
        knowledge = _texts(npc.get("knowledge")) or [
            f"掌握「{anchor}」中尚未公开的具体细节，细节只向取得信任者透露。"
        ]
        npc["knowledge_tiers"] = [knowledge[:1], knowledge[1:]] if len(knowledge) > 1 else [knowledge]
        repairs.append(
            {"field": "npcs.knowledge_tiers", "action": "placeholder_rewritten"}
        )

    if has_placeholder_text(npc.get("trust_condition")):
        npc["trust_condition"] = (
            "当调查者出示能与「"
            + anchor
            + "」交叉印证的证据并说明来意时愿意松口；空泛追问或施压时回避。"
        )
        repairs.append(
            {"field": "npcs.trust_condition", "action": "placeholder_rewritten"}
        )
    for field in ("fear", "flaw", "mask"):
        if has_placeholder_text(npc.get(field)):
            default_map = {
                "fear": f"害怕与「{anchor}」有关的旧事被彻底翻出。",
                "flaw": "习惯先回避关键问题，低估调查者的耐心。",
                "mask": "用镇定或回避的姿态掩饰不安。",
            }
            npc[field] = default_map[field]
            repairs.append(
                {"field": f"npcs.{field}", "action": "placeholder_rewritten"}
            )
    voice = npc.get("voice")
    if has_placeholder_text(voice):
        if isinstance(voice, dict):
            tone = _txt(voice.get("tone"))
            if has_placeholder_text(tone) or not tone:
                tone = "平静克制"
            lines = [
                _txt(line)
                for line in (voice.get("sample_lines") or [])
                if _txt(line) and not has_placeholder_text(line)
            ]
            npc["voice"] = {
                "tone": tone,
                "sample_lines": lines[:3],
            }
        else:
            npc["voice"] = {"tone": "平静克制", "sample_lines": []}
        repairs.append({"field": "npcs.voice", "action": "placeholder_rewritten"})
    return repairs


def repair_story_placeholder_residues(story: dict[str, Any]) -> dict[str, Any]:
    """清除确定性占位模板残留；只改写占位字段，不改核心事实与拓扑。"""
    if not isinstance(story, dict):
        return story
    data = copy.deepcopy(story)
    repairs: list[dict[str, Any]] = []
    facts_meta = _concrete_fact_text(data)
    anchor = facts_meta["anchor"]
    raw_npcs = [npc for npc in (data.get("npcs") or []) if isinstance(npc, dict)]
    named_npcs = [npc for npc in raw_npcs if not is_unnamed_placeholder_npc(npc)]
    kept_npcs: list[dict[str, Any]] = []
    for npc in raw_npcs:
        if is_unnamed_placeholder_npc(npc) and named_npcs:
            repairs.append(
                {
                    "field": "npcs",
                    "action": "removed_unnamed_placeholder",
                    "name": _txt(npc.get("name") or npc.get("role")),
                }
            )
            continue
        repairs.extend(_clean_npc_fields(data, npc))
        kept_npcs.append(npc)
    if "npcs" in data:
        data["npcs"] = kept_npcs
    if isinstance(data.get("antagonist"), dict) and data["antagonist"]:
        if is_unnamed_placeholder_npc(data["antagonist"]):
            repairs.append(
                {
                    "field": "antagonist",
                    "action": "removed_unnamed_placeholder",
                    "name": _txt(
                        data["antagonist"].get("name")
                        or data["antagonist"].get("role")
                    ),
                }
            )
            data.pop("antagonist", None)
        else:
            repairs.extend(_clean_npc_fields(data, data["antagonist"]))
    if isinstance(data.get("protagonist_profile"), dict) and data["protagonist_profile"]:
        repairs.extend(_clean_npc_fields(data, data["protagonist_profile"]))

    node_titles = {
        _txt(node.get("id")): _txt(node.get("title")) or _txt(node.get("id"))
        for node in (data.get("key_nodes") or [])
        if isinstance(node, dict)
    }
    triggers = get_story_triggers(data)
    for trigger in triggers:
        if not isinstance(trigger, dict):
            continue
        node_title = node_titles.get(_txt(trigger.get("node_id")), anchor)
        if has_placeholder_text(trigger.get("trigger")):
            trigger["trigger"] = f"在「{node_title}」直面与「{anchor}」有关的异常。"
            repairs.append(
                {"field": "san_triggers.trigger", "action": "placeholder_rewritten"}
            )
        if not _txt(trigger.get("mechanism_ref")) or has_placeholder_text(
            trigger.get("mechanism_ref")
        ):
            if facts_meta["subject"] and facts_meta["cause"] and facts_meta["motive"]:
                trigger["mechanism_ref"] = (
                    f"{facts_meta['subject']}在{facts_meta['place']}的异常与"
                    f"「{facts_meta['cause']}」相关，背后动因是「{facts_meta['motive']}」"
                )
            else:
                trigger["mechanism_ref"] = (
                    f"「{node_title}」中的异常与已发现线索相互印证，并非自然形成。"
                )
            repairs.append(
                {
                    "field": "san_triggers.mechanism_ref",
                    "action": "placeholder_rewritten",
                }
            )
        if has_placeholder_text(trigger.get("failure_effect")) or not _txt(
            trigger.get("failure_effect")
        ):
            trigger["failure_effect"] = (
                f"理智检定失败后，对「{node_title}」相关的观察产生强烈回避或"
                "强迫复核，需同伴确认后才能继续调查。"
            )
            repairs.append(
                {
                    "field": "san_triggers.failure_effect",
                    "action": "placeholder_rewritten",
                }
            )
        if has_placeholder_text(trigger.get("recovery_condition")) or not _txt(
            trigger.get("recovery_condition")
        ):
            trigger["recovery_condition"] = (
                f"离开「{node_title}」并在安全场景与同伴核对已获得线索后恢复。"
            )
            repairs.append(
                {
                    "field": "san_triggers.recovery_condition",
                    "action": "placeholder_rewritten",
                }
            )
    if has_story_triggers(data):
        set_story_triggers(data, triggers)
    if repairs:
        existing = list(data.get("quality_repairs") or [])
        seen: set[tuple[tuple[str, Any], ...]] = set()
        merged: list[dict[str, Any]] = []
        for entry in [*existing, *repairs]:
            key = tuple(sorted((str(k), str(v)) for k, v in entry.items()))
            if key in seen:
                continue
            seen.add(key)
            merged.append(entry)
        data["quality_repairs"] = merged
    return data


class StoryGenerationGateError(ValueError):
    """故事生成未通过确定性门禁；调用方应重试或显式失败，而不是输出占位模板。"""

    def __init__(self, gate: dict[str, Any]) -> None:
        self.gate = gate
        issues = gate.get("issues") if isinstance(gate, dict) else []
        details = "；".join(
            str(item.get("detail") or item.get("code") or "")[:120]
            for item in (issues or [])[:5]
        )
        super().__init__(f"故事生成门禁未通过：{details or '未知问题'}")
