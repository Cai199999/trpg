"""故事深度结构：角色档案/弧光、事件图、幕与序列、场景简报、伏笔记录。

这是 v4 演进计划的 Phase D0/D1 领域层：
- 所有内容字段从 case_facts/角色/节点数据派生，不写死具体故事名称；
- 对旧 preset 模组保持缺省兼容：缺少新字段时只补齐/报告，不改写既有事实；
- 生成后进入 StoryBlueprint 阶段产物，运行时可投影进场景关键帧；
- 提供确定性 depth_report，供 story_eval 与验收使用。
"""

from __future__ import annotations

import copy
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
    subject = _text(facts.get("subject"), "失踪者")
    place = _text(facts.get("place"), "主要现场")
    item = _text(facts.get("item"), "现场遗留物")
    motive = _text(facts.get("motive"), "有人刻意隐瞒真相")
    cause = _text(facts.get("cause"), "现场痕迹被人为整理过")
    name = _text(result.get("name"), "调查者" if is_protagonist else "知情者")
    result.setdefault("name", name)
    if not _text(result.get("public_identity")):
        result["public_identity"] = (
            _text(result.get("occupation"), "调查者")
            if is_protagonist
            else _text(result.get("role"), f"了解「{subject}」事件内情的人")
        )
    if not _text(result.get("hidden_identity")):
        result["hidden_identity"] = (
            f"这位调查者的过去与「{subject}」在{place}的失踪存在未公开的联系。"
            if is_protagonist
            else f"与「{subject}」在{place}的失踪有未公开牵连的人。"
        )
    if not isinstance(result.get("traits"), list) or not result["traits"]:
        result["traits"] = _character_trait_pool(index)
    if not _text(result.get("desire")):
        result["desire"] = (
            _text(result.get("goal"))
            or f"查明「{subject}」在{place}失踪的真相，并在代价与安全之间作出选择。"
        )
    if not _text(result.get("fear")):
        result["fear"] = (
            f"害怕「{cause}」被彻底说破后，自己或重要之人成为下一个被追查的对象。"
        )
    if not _text(result.get("flaw")):
        result["flaw"] = "在关键抉择时习惯先保住自己或身边的人，容易回避更难的冲突。"
    if not _text(result.get("belief")):
        result["belief"] = "只要证据链闭合、来源可以互相印证，隐瞒就撑不住。"
    if not _text(result.get("mask")):
        result["mask"] = _text(
            result.get("attitude"), "用克制、试探或回避掩饰内心的不安。"
        )
    voice = result.get("voice")
    if not isinstance(voice, dict) or not voice:
        result["voice"] = {
            "tone": "克制而警惕" if not is_protagonist else "冷静、观察敏锐",
            "sample_lines": [
                _text(result.get("reply"), f"关于{subject}的事，别急着下结论。")[:80]
            ],
        }
    elif not voice.get("sample_lines") and _text(result.get("reply")):
        voice = dict(voice)
        voice["sample_lines"] = [str(result.get("reply"))[:80]]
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
        result["suppressed_pressure"] = (
            f"知道与「{motive}」有关的隐情，却被要求不要把话说透；"
            "只能用试探、沉默或转移话题表达不安。"
        )
    result.setdefault("truth_ref", "gm_generated_truth")
    return result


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
    profile = enrich_character_profile(
        base, case_facts, index=2, is_protagonist=True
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
        profile["hooks_text"] = "；".join(hooks)
    return profile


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
            }
        )
    return briefs


def _scene_value(node: dict[str, Any], sequences: list[dict[str, Any]]) -> tuple[dict[str, Any], dict[str, Any]]:
    node_id = _text(node.get("id"))
    for seq in sequences:
        if node_id in (seq.get("node_ids") or []):
            return (
                dict(seq.get("entering_value") or {}),
                dict(seq.get("leaving_value") or {}),
            )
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
    if not isinstance(data.get("protagonist_profile"), dict) or not data["protagonist_profile"]:
        data["protagonist_profile"] = build_protagonist_profile(character, facts)
    elif not data["protagonist_profile"].get("desire"):
        data["protagonist_profile"] = enrich_character_profile(
            data["protagonist_profile"], facts, index=2, is_protagonist=True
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
    }
