"""v4 Phase D2：滚动规划（指南针+视野）、Fabula/Syuzhet 与确定性一致性检查。"""

from __future__ import annotations

import copy
from typing import Any

from app.domain.story_depth import (
    ensure_story_depth,
    story_depth_report,
    timeline_validation_issues,
)


def _txt(value: Any, default: str = "") -> str:
    text = str(value or "").strip()
    return text or default


def build_compass(story: dict[str, Any]) -> dict[str, Any]:
    """指南针：主题/世界硬事实/角色弧线终点/结局约束/伏笔总表，不随段落滚动改写。"""
    data = story if isinstance(story, dict) else {}
    facts = data.get("case_facts") if isinstance(data.get("case_facts"), dict) else {}
    characters: list[dict[str, Any]] = []
    for npc in data.get("npcs") or []:
        if not isinstance(npc, dict):
            continue
        arc = npc.get("arc") if isinstance(npc.get("arc"), dict) else {}
        characters.append(
            {
                "character_id": _txt(npc.get("id")),
                "name": _txt(npc.get("name")),
                "desire": _txt(npc.get("desire"), _txt(npc.get("goal"))),
                "fear": _txt(npc.get("fear")),
                "arc_end": _txt(arc.get("end_state")),
            }
        )
    protagonist = data.get("protagonist_profile")
    if isinstance(protagonist, dict) and protagonist:
        arc = protagonist.get("arc") if isinstance(protagonist.get("arc"), dict) else {}
        characters.append(
            {
                "character_id": "protagonist",
                "name": _txt(protagonist.get("name"), "调查者"),
                "desire": _txt(protagonist.get("desire")),
                "fear": _txt(protagonist.get("fear")),
                "arc_end": _txt(arc.get("end_state")),
            }
        )
    ending_constraints = []
    for ending in data.get("endings") or []:
        if not isinstance(ending, dict):
            continue
        ending_constraints.append(
            {
                "ending_id": _txt(ending.get("id")),
                "theme_axis": _txt(ending.get("theme_axis")),
                "condition": copy.deepcopy(ending.get("condition")),
                "guaranteed": bool(ending.get("guaranteed")),
                "default": bool(ending.get("default")),
            }
        )
    return {
        "controlling_idea": _txt(data.get("controlling_idea")),
        "dramatic_question": _txt(data.get("dramatic_question")),
        "case_anchor": {
            "subject": _txt(facts.get("subject")),
            "place": _txt(facts.get("place")),
            "time_anchor": _txt(facts.get("time_anchor")),
        },
        "world_fact_ids": [
            _txt(item.get("id"))
            for item in (data.get("world_facts") or [])
            if isinstance(item, dict) and _txt(item.get("id"))
        ],
        "characters": characters,
        "ending_constraints": ending_constraints,
        "foreshadowing_ids": [
            _txt(item.get("id"))
            for item in (data.get("foreshadowing_records") or [])
            if isinstance(item, dict) and _txt(item.get("id"))
        ],
    }


def build_rolling_plan(story: dict[str, Any], *, sequences_per_wave: int = 2) -> dict[str, Any]:
    """指南针+视野滚动规划：只展开当前视野（默认 2 个序列），完成后更新快照再展开下一波。"""
    data = story if isinstance(story, dict) else {}
    sequences = [
        copy.deepcopy(item)
        for item in (data.get("sequences") or [])
        if isinstance(item, dict) and item.get("node_ids")
    ]
    node_by_id = {
        _txt(node.get("id")): node
        for node in (data.get("key_nodes") or [])
        if isinstance(node, dict)
    }
    clue_by_node: dict[str, list[str]] = {}
    for clue in data.get("clues") or []:
        if isinstance(clue, dict) and _txt(clue.get("id")):
            clue_by_node.setdefault(_txt(clue.get("node_id")), []).append(
                _txt(clue.get("id"))
            )
    records = [
        item for item in (data.get("foreshadowing_records") or []) if isinstance(item, dict)
    ]
    waves: list[dict[str, Any]] = []
    expanded_nodes: list[str] = []
    expanded_clues: set[str] = set()
    per_wave = max(1, int(sequences_per_wave or 1))
    for wave_index, start in enumerate(range(0, len(sequences), per_wave), start=1):
        wave_sequences = sequences[start : start + per_wave]
        next_preview = sequences[start + per_wave] if start + per_wave < len(sequences) else None
        wave_node_ids = [
            node_id
            for seq in wave_sequences
            for node_id in (seq.get("node_ids") or [])
        ]
        expanded_nodes.extend(wave_node_ids)
        for node_id in wave_node_ids:
            expanded_clues.update(clue_by_node.get(node_id, []))
        planted = [
            _txt(record.get("id"))
            for record in records
            if _txt(record.get("setup_node")) in expanded_nodes
        ]
        paid = [
            _txt(record.get("id"))
            for record in records
            if _txt(record.get("expected_payoff_node")) in expanded_nodes
        ]
        waves.append(
            {
                "wave": wave_index,
                "horizon_sequence_ids": [_txt(seq.get("id")) for seq in wave_sequences],
                "expanded_node_ids": wave_node_ids,
                "next_sequence_preview": (
                    {
                        "id": _txt(next_preview.get("id")),
                        "node_ids": list(next_preview.get("node_ids") or []),
                    }
                    if next_preview
                    else None
                ),
                "ledger_snapshot": {
                    "expanded_nodes": list(expanded_nodes),
                    "clues_available": sorted(expanded_clues),
                    "foreshadowing_planted": planted,
                    "foreshadowing_payoff_planned": paid,
                },
                "node_titles": [
                    _txt(node_by_id.get(node_id, {}).get("title"), node_id)
                    for node_id in wave_node_ids
                ],
            }
        )
    return {
        "policy": {
            "mode": "compass_horizon",
            "sequences_per_wave": per_wave,
            "max_preplan_sequences": per_wave,
            "description": "只展开当前视野内序列，完成后按台账快照再展开下一波。",
        },
        "compass": build_compass(data),
        "waves": waves,
        "expanded_node_ids": expanded_nodes,
        "complete": bool(sequences) and set(expanded_nodes) >= set(node_by_id),
    }


def _knowledge_gate_for_node(node_id: str, clues: list[dict[str, Any]]) -> dict[str, Any]:
    node_clues = [
        _txt(clue.get("id"))
        for clue in clues
        if isinstance(clue, dict)
        and _txt(clue.get("node_id")) == node_id
        and _txt(clue.get("id"))
    ]
    return {
        "allowed_clue_ids": node_clues,
        "forbidden_fact_ids": ["gm_truth", "wf_cause", "wf_motive"],
        "rule": "只能知道本节点可发现线索与之前已获得线索，不得提前知道后续节点内容。",
    }


def build_fabula(story: dict[str, Any]) -> list[dict[str, Any]]:
    """Fabula：按事件因果/时间顺序模拟，每个角色只看到有限认知内的信息。"""
    data = story if isinstance(story, dict) else {}
    facts = data.get("case_facts") if isinstance(data.get("case_facts"), dict) else {}
    subject = _txt(facts.get("subject"), "失踪者")
    place = _txt(facts.get("place"), "主要现场")
    npcs = [npc for npc in (data.get("npcs") or []) if isinstance(npc, dict)]
    clues_by_node: dict[str, list[dict[str, Any]]] = {}
    for clue in data.get("clues") or []:
        if isinstance(clue, dict):
            clues_by_node.setdefault(_txt(clue.get("node_id")), []).append(clue)
    events = [
        copy.deepcopy(item)
        for item in (data.get("event_graph") or [])
        if isinstance(item, dict) and item.get("id")
    ]
    event_by_id = {_txt(item.get("id")): item for item in events}
    # 拓扑/层级排序：以因果边为优先，缺失时按原 order。
    levels: dict[str, int] = {}
    visiting: set[str] = set()

    def level_of(event_id: str) -> int:
        if event_id in levels:
            return levels[event_id]
        if event_id in visiting:
            return 0
        visiting.add(event_id)
        event = event_by_id.get(event_id, {})
        parents = [
            pid for pid in (event.get("cause_ids") or []) if _txt(pid) in event_by_id
        ]
        value = 0 if not parents else 1 + max(level_of(pid) for pid in parents)
        visiting.discard(event_id)
        levels[event_id] = value
        return value

    for event in events:
        level_of(_txt(event.get("id")))
    ordered = sorted(
        events,
        key=lambda item: (
            levels.get(_txt(item.get("id")), 0),
            int(item.get("order", 0) or 0),
            _txt(item.get("id")),
        ),
    )
    total = max(1, len(ordered))
    fabula: list[dict[str, Any]] = []
    for index, event in enumerate(ordered, start=1):
        node_id = _txt(event.get("node_id"))
        node_clues = clues_by_node.get(node_id, [])
        clue_ids = [_txt(clue.get("id")) for clue in node_clues if _txt(clue.get("id"))]
        progress = index / total
        tier_index = 0 if progress <= 1 / 3 else (1 if progress <= 2 / 3 else 2)
        actor_views: list[dict[str, Any]] = [
            {
                "actor_id": "party",
                "perception": f"在「{place}」的现场痕迹中确认：{_txt(event.get('action'))}",
                "known_fact_ids": ["wf_time", "wf_place", "wf_subject"],
                "allowed_clue_ids": clue_ids,
                "forbidden_fact_ids": ["gm_truth", "wf_cause", "wf_motive"],
            }
        ]
        for npc in npcs:
            npc_id = _txt(npc.get("id"))
            if not npc_id:
                continue
            tiers = npc.get("knowledge_tiers")
            if isinstance(tiers, list) and tiers:
                allowed = []
                for tier in tiers[: tier_index + 1]:
                    if isinstance(tier, list):
                        allowed.extend(str(item) for item in tier if str(item).strip())
                    elif str(tier).strip():
                        allowed.append(str(tier))
            else:
                knowledge = [
                    str(item) for item in (npc.get("knowledge") or []) if str(item).strip()
                ]
                allowed = knowledge[: min(3, tier_index + 1)]
            actor_views.append(
                {
                    "actor_id": npc_id,
                    "name": _txt(npc.get("name")),
                    "perception": (
                        f"作为「{_txt(npc.get('name'), npc_id)}」观察到现场变化，"
                        f"只依据自己当前信任层可知的信息行动。"
                    ),
                    "known_fact_ids": ["wf_time", "wf_place"],
                    "allowed_knowledge": allowed[:4],
                    "forbidden_fact_ids": ["gm_truth"],
                }
            )
        fabula.append(
            {
                "id": f"fab_{_txt(event.get('id'))}",
                "source_event_id": _txt(event.get("id")),
                "node_id": node_id,
                "time_order": index,
                "time": _txt(event.get("time")),
                "location": _txt(event.get("location"), place),
                "canonical_action": _txt(event.get("action")),
                "causal_event_ids": list(event.get("cause_ids") or []),
                "actor_views": actor_views,
                "knowledge_changes": [
                    {
                        "actor_id": "party",
                        "gains_clue_ids": clue_ids,
                    }
                ],
                "visibility": "public",
                "summary": f"时间线第 {index} 步：{_txt(event.get('action'))}",
            }
        )
    return fabula


def build_syuzhet(story: dict[str, Any], fabula: list[dict[str, Any]]) -> dict[str, Any]:
    """Syuzhet：把 Fabula 按节点/链接重排为玩家看到的叙事顺序，并标注知识闸门。"""
    data = story if isinstance(story, dict) else {}
    clues = [item for item in (data.get("clues") or []) if isinstance(item, dict)]
    plan_by_node: dict[str, list[dict[str, Any]]] = {}
    for item in data.get("foreshadowing_plan") or []:
        if isinstance(item, dict) and item.get("node_id"):
            plan_by_node[_txt(item.get("node_id"))] = list(item.get("ops") or [])
    fabula_by_node = {
        _txt(item.get("node_id")): _txt(item.get("id"))
        for item in fabula
        if isinstance(item, dict) and item.get("node_id")
    }
    entries: list[dict[str, Any]] = []
    discourse_index = 0
    for node in data.get("key_nodes") or []:
        if not isinstance(node, dict) or not node.get("id"):
            continue
        node_id = _txt(node.get("id"))
        discourse_index += 1
        entries.append(
            {
                "discourse_index": discourse_index,
                "node_id": node_id,
                "node_title": _txt(node.get("title"), node_id),
                "fabula_event_id": fabula_by_node.get(node_id),
                "knowledge_gate": _knowledge_gate_for_node(node_id, clues),
                "foreshadow_ops": copy.deepcopy(plan_by_node.get(node_id, [])),
                "scene_goal": _txt(
                    (node.get("scene_card") or {}).get("scene_goal")
                    if isinstance(node.get("scene_card"), dict)
                    else ""
                ),
            }
        )
    return {
        "order_basis": "key_node_links",
        "nonlinear": False,
        "entries": entries,
        "knowledge_gate_count": len(entries),
    }


def check_story_consistency(story: dict[str, Any]) -> dict[str, Any]:
    """确定性前置一致性检查：时间线/因果/信息边界/伏笔顺序/角色档案/场景计划。"""
    data = story if isinstance(story, dict) else {}
    issues: list[dict[str, Any]] = []

    def add(code: str, detail: str, *, severity: str = "error", **extra: Any) -> None:
        issues.append(
            {
                "code": code,
                "severity": severity,
                "detail": detail,
                "evidence": extra,
            }
        )

    nodes = [
        item for item in (data.get("key_nodes") or []) if isinstance(item, dict) and item.get("id")
    ]
    node_ids = [_txt(item.get("id")) for item in nodes]
    node_index = {node_id: idx for idx, node_id in enumerate(node_ids)}
    npc_ids = {
        _txt(item.get("id"))
        for item in (data.get("npcs") or [])
        if isinstance(item, dict) and item.get("id")
    }
    event_graph = [
        item for item in (data.get("event_graph") or []) if isinstance(item, dict)
    ]
    event_ids = {_txt(item.get("id")) for item in event_graph if item.get("id")}
    graph_node_ids = {_txt(item.get("node_id")) for item in event_graph if item.get("node_id")}
    for node_id in node_ids:
        if node_id not in graph_node_ids:
            add("timeline.event_missing", f"节点 {node_id} 缺少对应事件", node_id=node_id)
    for event in event_graph:
        event_id = _txt(event.get("id"))
        node_id = _txt(event.get("node_id"))
        if node_id and node_id not in node_ids:
            add("timeline.event_orphan", f"事件 {event_id} 指向不存在节点", event_id=event_id, node_id=node_id)
        for parent in event.get("cause_ids") or []:
            if _txt(parent) not in event_ids:
                add("causal.unknown_cause", f"事件 {event_id} 的 cause 不存在", event_id=event_id, ref=parent)
        for child in event.get("effect_ids") or []:
            if _txt(child) not in event_ids:
                add("causal.unknown_effect", f"事件 {event_id} 的 effect 不存在", event_id=event_id, ref=child)
    # 角色有限视角与信息边界：actor_views 不得把 gm_truth / 禁止事实放进已知。
    fabula = [item for item in (data.get("fabula") or []) if isinstance(item, dict)]
    time_orders = [int(item.get("time_order", 0) or 0) for item in fabula]
    if time_orders != sorted(time_orders) or len(time_orders) != len(set(time_orders)):
        add("timeline.order_invalid", "Fabula 时间线顺序非单调或重复")
    for step in fabula:
        for view in step.get("actor_views") or []:
            if not isinstance(view, dict):
                continue
            actor_id = _txt(view.get("actor_id"))
            if actor_id not in {"party", *npc_ids}:
                add("character.unknown_actor", f"Fabula 出现未知角色 {actor_id}", actor_id=actor_id)
            known = set(view.get("known_fact_ids") or [])
            forbidden = set(view.get("forbidden_fact_ids") or [])
            bad = sorted(known & forbidden)
            if bad:
                add(
                    "knowledge_boundary.violation",
                    f"角色 {actor_id} 的已知事实包含禁止项",
                    actor_id=actor_id,
                    forbidden_facts=bad,
                )
            if "gm_truth" in known:
                add("knowledge_boundary.truth_leak", f"角色 {actor_id} 可见 gm_truth", actor_id=actor_id)
    # Syuzhet 知识闸门：每个节点只允许知道本节点线索，不得包含未来节点线索。
    clue_by_node: dict[str, set[str]] = {}
    for clue in data.get("clues") or []:
        if isinstance(clue, dict) and clue.get("id"):
            clue_by_node.setdefault(_txt(clue.get("node_id")), set()).add(_txt(clue.get("id")))
    for entry in (data.get("syuzhet") or {}).get("entries") or []:
        if not isinstance(entry, dict):
            continue
        node_id = _txt(entry.get("node_id"))
        gate = entry.get("knowledge_gate") if isinstance(entry.get("knowledge_gate"), dict) else {}
        allowed = set(gate.get("allowed_clue_ids") or [])
        node_clues = clue_by_node.get(node_id, set())
        if allowed - node_clues:
            add(
                "knowledge_boundary.future_clue_leak",
                f"节点 {node_id} 的知识闸门包含非本节点线索",
                node_id=node_id,
                clue_ids=sorted(allowed - node_clues),
            )
        forbidden = set(gate.get("forbidden_fact_ids") or [])
        if "gm_truth" not in forbidden:
            add("knowledge_boundary.gate_missing", f"节点 {node_id} 知识闸门未禁止 gm_truth", node_id=node_id)
    # 伏笔：plant 必须在 reveal 之前，且 setup/payoff 节点存在。
    plan_ops: dict[str, list[tuple[str, str]]] = {}
    plan_positions: dict[str, list[tuple[int, int, str, str]]] = {}
    for item in data.get("foreshadowing_plan") or []:
        if not isinstance(item, dict):
            continue
        node_id = _txt(item.get("node_id"))
        if node_id and node_id not in node_index:
            add("foreshadowing.unknown_node", f"伏笔计划指向不存在节点 {node_id}", node_id=node_id)
        for op_index, op in enumerate(item.get("ops") or []):
            if isinstance(op, dict):
                op_name = _txt(op.get("op"))
                plan_ops.setdefault(_txt(op.get("foreshadow_id")), []).append(
                    (node_id, op_name)
                )
                plan_positions.setdefault(_txt(op.get("foreshadow_id")), []).append(
                    (node_index.get(node_id, -1), op_index, node_id, op_name)
                )
    for record in data.get("foreshadowing_records") or []:
        if not isinstance(record, dict):
            continue
        fid = _txt(record.get("id"))
        for key in ("setup_node", "expected_payoff_node"):
            if _txt(record.get(key)) and _txt(record.get(key)) not in node_index:
                add("foreshadowing.unknown_node", f"伏笔 {fid} 的 {key} 不存在", foreshadow_id=fid)
        setup = _txt(record.get("setup_node"))
        payoff = _txt(record.get("expected_payoff_node"))
        if setup in node_index and payoff in node_index and node_index[setup] > node_index[payoff]:
            add("foreshadowing.setup_after_payoff", f"伏笔 {fid} 埋设晚于回收", foreshadow_id=fid)
        ops = plan_ops.get(fid, [])
        plant_idx = [node_index.get(nid, -1) for nid, op in ops if op == "plant"]
        reveal_idx = [node_index.get(nid, 0) for nid, op in ops if op == "reveal"]
        if reveal_idx and (not plant_idx or min(plant_idx) > min(reveal_idx)):
            add(
                "foreshadowing.reveal_before_plant",
                f"伏笔 {fid} 在埋设前被揭开或缺少埋设操作",
                foreshadow_id=fid,
            )
        positions = plan_positions.get(fid, [])
        reveal_positions = [
            (idx, op_idx)
            for idx, op_idx, _nid, op in positions
            if op == "reveal" and idx >= 0
        ]
        for reveal_index, reveal_op_index in reveal_positions:
            prior_setup = [
                (idx, op_idx)
                for idx, op_idx, _nid, op in positions
                if op in {"plant", "advance"}
                and idx >= 0
                and (
                    idx < reveal_index
                    or (idx == reveal_index and op_idx < reveal_op_index)
                )
            ]
            if not prior_setup:
                add(
                    "foreshadowing.payoff_without_setup",
                    f"伏笔 {fid} 的 reveal 之前缺少同 id 的 plant/advance",
                    foreshadow_id=fid,
                    reveal_index=reveal_index,
                )
        if not ops:
            add(
                "foreshadowing.missing_ops",
                f"伏笔 {fid} 缺少场景计划操作",
                severity="warning",
                foreshadow_id=fid,
            )
    # 场景计划与角色简报引用检查。
    for node in nodes:
        node_id = _txt(node.get("id"))
        card = node.get("scene_card") if isinstance(node.get("scene_card"), dict) else {}
        if not _txt(card.get("scene_goal")):
            add("scene.plan_incomplete", f"节点 {node_id} 缺少 scene_goal", node_id=node_id)
        for brief in card.get("character_briefs") or []:
            if isinstance(brief, dict):
                brief_id = _txt(brief.get("npc_id"))
                if brief_id and brief_id not in npc_ids:
                    add(
                        "scene.brief_unknown_npc",
                        f"节点 {node_id} 的角色简报引用了未知 NPC {brief_id}",
                        node_id=node_id,
                        npc_id=brief_id,
                    )
    for item in timeline_validation_issues(data):
        issues.append(item)
    depth = story_depth_report(data)
    if depth.get("event_graph_orphans"):
        add(
            "timeline.event_graph_orphan",
            "事件图存在孤立边或引用",
            count=depth.get("event_graph_orphans"),
        )
    if depth.get("character_profile_complete_rate") is not None and float(
        depth["character_profile_complete_rate"]
    ) < 0.8:
        add(
            "character.profile_incomplete",
            "角色档案完整率低于 0.8",
            severity="warning",
            rate=depth["character_profile_complete_rate"],
        )
    errors = [item for item in issues if item.get("severity") == "error"]
    return {
        "ok": not errors,
        "issues": issues,
        "error_count": len(errors),
        "warning_count": len(issues) - len(errors),
        "summary": {
            "event_graph_count": len(event_graph),
            "fabula_count": len(fabula),
            "syuzhet_node_count": len(
                (data.get("syuzhet") or {}).get("entries") or []
            ),
            "knowledge_leak_violations": sum(
                1
                for item in issues
                if str(item.get("code") or "").startswith("knowledge_boundary.")
            ),
            "foreshadowing_issue_count": sum(
                1
                for item in issues
                if str(item.get("code") or "").startswith("foreshadowing.")
            ),
        },
    }


def ensure_story_planning(story: dict[str, Any]) -> dict[str, Any]:
    """补齐/刷新滚动规划、Fabula/Syuzhet 与一致性检查结果（幂等）。"""
    data = story if isinstance(story, dict) else {}
    ensure_story_depth(data)
    data["compass"] = build_compass(data)
    data["rolling_plan"] = build_rolling_plan(data)
    data["fabula"] = build_fabula(data)
    data["syuzhet"] = build_syuzhet(data, data["fabula"])
    data["consistency_check"] = check_story_consistency(data)
    return data


def story_planning_report(story: dict[str, Any] | None) -> dict[str, Any]:
    data = story if isinstance(story, dict) else {}
    rolling = data.get("rolling_plan") if isinstance(data.get("rolling_plan"), dict) else {}
    fabula = [item for item in (data.get("fabula") or []) if isinstance(item, dict)]
    syuzhet = data.get("syuzhet") if isinstance(data.get("syuzhet"), dict) else {}
    consistency = (
        data.get("consistency_check")
        if isinstance(data.get("consistency_check"), dict)
        else {}
    )
    waves = rolling.get("waves") if isinstance(rolling.get("waves"), list) else []
    actor_views = sum(
        len(item.get("actor_views") or [])
        for item in fabula
        if isinstance(item, dict)
    )
    return {
        "compass_present": bool(data.get("compass")),
        "rolling_plan_waves": len(waves),
        "rolling_plan_sequences_per_wave": (rolling.get("policy") or {}).get(
            "sequences_per_wave"
        ),
        "rolling_plan_complete": bool(rolling.get("complete")),
        "fabula_event_count": len(fabula),
        "fabula_actor_view_count": actor_views,
        "syuzhet_entry_count": len(syuzhet.get("entries") or []),
        "consistency_ok": bool(consistency.get("ok")),
        "consistency_error_count": int(consistency.get("error_count", 0) or 0),
        "consistency_warning_count": int(consistency.get("warning_count", 0) or 0),
    }
