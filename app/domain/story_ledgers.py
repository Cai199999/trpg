"""四本台账（人物 / 事实 / 世界观 / 伏笔）与一致性审计。

边界：
- 只从 run_sheet / state / 事件投影读取，不写游戏状态；
- 区分 confirmed（已发生）/ planned（未落实）/ 角色已知，不把计划当事实注入；
- 未发现线索、未来节点事实、未触发世界事件的原文不进入上下文台账；
- 审计只产出台账/诊断告警，不锁结局、不阻断合法行动。
"""

from __future__ import annotations

from typing import Any

STORY_LEDGERS_SCHEMA_VERSION = "story_ledgers.v1"


def _known_by_from_participants(
    state: dict[str, Any],
    clue_id: str,
    names_by_pid: dict[int, str],
    all_names: list[str],
) -> list[str]:
    participants = state.get("clue_participants") or {}
    pids = [
        int(item)
        for item in (participants.get(clue_id) or [])
        if isinstance(item, (int, str)) and str(item).isdigit()
    ]
    known_by = [names_by_pid[pid] for pid in pids if pid in names_by_pid]
    return known_by or all_names



def normalize_world_change_zone(
    run_sheet: dict[str, Any] | None, zone_id: str | None
) -> str:
    """把模型误填的关键节点 id 归一化为节点所在场景区 id。

    节点 id 属于内部结构标识，不应进入玩家可见事件 payload；
    若 zone_id 不在 key_nodes 中则原样保留。
    """
    value = str(zone_id or "").strip()
    if not value or not isinstance(run_sheet, dict):
        return value
    for node in run_sheet.get("key_nodes") or []:
        if not isinstance(node, dict):
            continue
        if str(node.get("id") or "") == value:
            scene_id = str(node.get("scene_id") or "").strip()
            return scene_id or value
    return value

def build_story_ledgers(
    *,
    run_sheet: dict[str, Any],
    state: dict[str, Any],
    discovered_clues: list[dict[str, Any]],
    hook_events: list[dict[str, Any]],
    node_ids: list[str],
    resolved: list[str],
    members: list[dict[str, Any]],
    npcs: list[dict[str, Any]],
    scene_json: dict[str, Any],
    worldbook: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """把运行态投影为四本台账 + 兼容旧 knowledge_ledger。"""
    all_names = [str(item.get("name") or "角色") for item in members]
    names_by_pid = {
        int(item["profile_id"]): str(item.get("name") or "角色")
        for item in members
        if item.get("profile_id") is not None
    }
    participants = state.get("clue_participants") or {}
    discovered_ids = {str(item.get("id") or "") for item in discovered_clues}
    conclusions_state = state.get("conclusions") or {}
    if not isinstance(conclusions_state, dict):
        conclusions_state = {}

    # ---- 事实台账：confirmed（已发生） ----
    confirmed: list[dict[str, Any]] = []
    public_facts: list[dict[str, Any]] = []
    for clue in discovered_clues:
        clue_id = str(clue.get("id") or "")
        known_by = _known_by_from_participants(
            state, clue_id, names_by_pid, all_names
        )
        entry = {
            "id": clue_id,
            "kind": "clue",
            "status": "confirmed",
            "text": str(clue.get("text") or ""),
            "source_group": str(clue.get("source_group") or ""),
            "source": {
                "node_id": str(clue.get("node_id") or ""),
                "clue_id": clue_id,
            },
            "known_by": known_by,
            "visibility": (
                "public" if set(known_by) >= set(all_names) else "limited"
            ),
        }
        confirmed.append(entry)
        public_facts.append(
            {
                "id": clue_id,
                "kind": "clue",
                "text": entry["text"],
                "source_group": entry["source_group"],
                "known_by": known_by,
            }
        )
    for conclusion in run_sheet.get("conclusions") or []:
        if not isinstance(conclusion, dict):
            continue
        cid = str(conclusion.get("id") or "")
        if not cid or cid not in conclusions_state:
            continue
        formed = conclusions_state.get(cid) or {}
        evidence = (
            list(formed.get("evidence") or [])
            if isinstance(formed, dict)
            else []
        )
        entry = {
            "id": cid,
            "kind": "conclusion",
            "status": "confirmed",
            "text": str(conclusion.get("text") or ""),
            "source_group": "conclusion",
            "source": {"evidence": evidence, "conclusion_id": cid},
            "known_by": list(all_names),
            "visibility": "public",
        }
        confirmed.append(entry)
        public_facts.append(
            {
                "id": cid,
                "kind": "conclusion",
                "text": entry["text"],
                "source_group": "conclusion",
                "known_by": list(all_names),
            }
        )
    for index, change in enumerate(state.get("world_changes") or []):
        if not isinstance(change, dict):
            continue
        description = str(change.get("description") or "").strip()
        if not description:
            continue
        confirmed.append(
            {
                "id": f"world_change:{change.get('turn_id') or index}:{index}",
                "kind": "world_change",
                "status": "confirmed",
                "text": description,
                "source_group": str(change.get("kind") or "world"),
                "source": {
                    "turn_id": str(change.get("turn_id") or ""),
                    "zone_id": str(change.get("zone_id") or ""),
                },
                "known_by": list(all_names),
                "visibility": "public",
            }
        )

    # ---- 事实台账：planned（未落实计划，只给元数据不给原文） ----
    planned: list[dict[str, Any]] = []
    resolved_set = set(resolved)
    current_node_id = str(state.get("current_node_id") or "")
    for node in run_sheet.get("key_nodes") or []:
        if not isinstance(node, dict):
            continue
        node_id = str(node.get("id") or "")
        if not node_id or node_id in resolved_set or node_id == current_node_id:
            continue
        facts = [str(item) for item in (node.get("required_facts") or []) if str(item)]
        for index, _fact in enumerate(facts):
            planned.append(
                {
                    "id": f"planned:{node_id}:fact:{index}",
                    "kind": "planned_fact",
                    "status": "planned",
                    "node_id": node_id,
                    "text_visible": False,
                }
            )
    for clue in run_sheet.get("clues") or []:
        if not isinstance(clue, dict):
            continue
        clue_id = str(clue.get("id") or "")
        if not clue_id or clue_id in discovered_ids:
            continue
        planned.append(
            {
                "id": f"planned:{clue_id}",
                "kind": "planned_clue",
                "status": "planned",
                "clue_id": clue_id,
                "node_id": str(clue.get("node_id") or ""),
                "tier": str(clue.get("tier") or "core"),
                "text_visible": False,
            }
        )
    fired_world = {str(item) for item in (state.get("world_events_fired") or [])}
    for event in run_sheet.get("world_events") or []:
        if not isinstance(event, dict):
            continue
        event_id = str(event.get("id") or "")
        if not event_id or event_id in fired_world:
            continue
        planned.append(
            {
                "id": f"planned:{event_id}",
                "kind": "planned_world_event",
                "status": "planned",
                "world_event_id": event_id,
                "at_min": event.get("at_min"),
                "text_visible": False,
            }
        )
    fact_ledger = {
        "schema_version": STORY_LEDGERS_SCHEMA_VERSION,
        "confirmed": confirmed,
        "planned": planned,
        "counts": {"confirmed": len(confirmed), "planned": len(planned)},
    }

    # ---- 人物台账 ----
    character_members = []
    for member in members:
        name = str(member.get("name") or "角色")
        known_ids = sorted(
            fact["id"]
            for fact in confirmed
            if name in (fact.get("known_by") or [])
        )
        character_members.append(
            {
                "profile_id": member.get("profile_id"),
                "member_id": member.get("member_id"),
                "name": name,
                "occupation": str(member.get("occupation") or ""),
                "is_ai": bool(member.get("is_ai")),
                "conditions": list(member.get("conditions") or []),
                "items": list(member.get("items") or []),
                "known_fact_ids": known_ids,
            }
        )
    sanitized_npcs = [
        {
            "id": npc.get("id"),
            "name": npc.get("name"),
            "role": npc.get("role"),
            "goal": npc.get("goal", ""),
            "attitude": npc.get("attitude", ""),
            "trust": npc.get("trust"),
            "trust_label": npc.get("trust_label"),
            "position": npc.get("position"),
            "items": list(npc.get("items") or []),
            "reluctance": list(npc.get("reluctance") or []),
            "has_secret": bool(npc.get("has_secret") or npc.get("secret")),
        }
        for npc in (npcs or [])
        if isinstance(npc, dict)
    ]
    character_ledger = {
        "schema_version": STORY_LEDGERS_SCHEMA_VERSION,
        "members": character_members,
        "npcs": sanitized_npcs,
    }

    # ---- 世界观台账 ----
    visible_zones = set(str(item) for item in (state.get("visible_zones") or []))
    current_scene_id = ""
    for node in run_sheet.get("key_nodes") or []:
        if isinstance(node, dict) and str(node.get("id") or "") == current_node_id:
            current_scene_id = str(node.get("scene_id") or "")
            break
    if current_scene_id:
        visible_zones.add(current_scene_id)
    locations = []
    for zone in scene_json.get("zones") or []:
        if not isinstance(zone, dict):
            continue
        zone_id = str(zone.get("id") or "")
        if not zone_id:
            continue
        if not (
            zone.get("visible")
            or zone_id in visible_zones
            or zone_id == current_scene_id
        ):
            continue
        locations.append(
            {
                "id": zone_id,
                "name": str(zone.get("name") or ""),
                "kind": str(zone.get("kind") or ""),
                "visible": bool(zone.get("visible") or zone_id in visible_zones),
            }
        )
    world_events = []
    for event in run_sheet.get("world_events") or []:
        if not isinstance(event, dict):
            continue
        event_id = str(event.get("id") or "")
        fired = event_id in fired_world
        world_events.append(
            {
                "id": event_id,
                "at_min": event.get("at_min"),
                "status": "confirmed" if fired else "planned",
                "text": str(event.get("text") or "") if fired else "",
                "text_visible": fired,
            }
        )
    world_changes = []
    for change in (state.get("world_changes") or [])[-20:]:
        if not isinstance(change, dict):
            continue
        world_changes.append(
            {
                "kind": str(change.get("kind") or ""),
                "zone_id": str(change.get("zone_id") or ""),
                "description": str(change.get("description") or ""),
                "turn_id": str(change.get("turn_id") or ""),
                "world_clock_min": change.get("world_clock_min"),
            }
        )
    world_ledger = {
        "schema_version": STORY_LEDGERS_SCHEMA_VERSION,
        "locations": locations,
        "world_events": world_events,
        "world_changes": world_changes,
        "npc_positions": dict(state.get("npc_positions") or {}),
        "lore": [
            {
                "id": str(entry.get("id") or ""),
                "text": str(entry.get("text") or ""),
            }
            for entry in (worldbook or [])
            if isinstance(entry, dict) and entry.get("text")
        ],
        "clock": {
            "clock_min": int(state.get("clock_min", 0) or 0),
            "world_clock_min": int(state.get("world_clock_min", 0) or 0),
        },
    }

    # ---- 伏笔台账 ----
    open_clues = [
        {
            "id": str(clue.get("id") or ""),
            "node_id": str(clue.get("node_id") or ""),
            "tier": str(clue.get("tier") or "core"),
            "source_group": str(clue.get("source_group") or ""),
            "discovered": str(clue.get("id") or "") in discovered_ids,
            "status": (
                "paid_off"
                if str(clue.get("id") or "") in discovered_ids
                else "planned"
            ),
        }
        for clue in run_sheet.get("clues") or []
        if isinstance(clue, dict)
    ]
    pending_conclusions = [
        {
            "id": str(item.get("id") or ""),
            "text": str(item.get("text") or ""),
            "formed": str(item.get("id") or "") in conclusions_state,
            "status": (
                "paid_off"
                if str(item.get("id") or "") in conclusions_state
                else "planned"
            ),
        }
        for item in run_sheet.get("conclusions") or []
        if isinstance(item, dict)
    ]
    open_hooks = [
        {
            "id": str(item.get("id") or ""),
            "field": str(item.get("field") or ""),
            "status": str(item.get("status") or "active"),
            "resolved": bool(item.get("resolved")),
        }
        for item in hook_events
        if not item.get("resolved")
    ]
    node_titles = {
        str(node.get("id") or ""): str(node.get("title") or "")
        for node in run_sheet.get("key_nodes") or []
        if isinstance(node, dict)
    }
    remaining_beats = [
        node_titles[node_id]
        for node_id in node_ids
        if node_id in node_titles and node_id not in resolved_set
    ]
    fired_hooks = {str(item) for item in (state.get("hook_events_fired") or [])}
    fired_followups = {
        str(item) for item in (state.get("hook_followups_fired") or [])
    }
    hook_resolutions = state.get("hook_resolutions") or {}
    hook_status_map = state.get("hook_status") or {}
    hook_items = []
    for event in run_sheet.get("hook_events") or []:
        if not isinstance(event, dict):
            continue
        event_id = str(event.get("id") or "")
        if not event_id:
            continue
        resolution = hook_resolutions.get(event_id) or {}
        resolution_status = str(
            (resolution.get("status") if isinstance(resolution, dict) else "") or ""
        )
        reinforced = (
            f"{event_id}:followup" in fired_followups
            or event_id in fired_followups
            or str(hook_status_map.get(event_id) or "") == "escalated"
        )
        if event_id not in fired_hooks:
            status = "planned"
        elif resolution_status in {"rescued", "protected", "investigated"}:
            status = "paid_off"
        elif resolution_status == "abandoned":
            status = "expired"
        elif reinforced:
            status = "reinforced"
        else:
            status = "planted"
        hook_items.append(
            {
                "id": event_id,
                "field": str(event.get("field") or ""),
                "node_id": str(event.get("node_id") or ""),
                "status": status,
                "resolution": resolution_status,
                "reinforced": reinforced,
            }
        )
    pending_followups = [
        {
            "id": str(item.get("id") or ""),
            "event_id": str(item.get("event_id") or ""),
            "field": str(item.get("field") or ""),
            "due_turn": item.get("due_turn"),
            "due_world_clock_min": item.get("due_world_clock_min"),
            "status": "planned",
        }
        for item in (state.get("hook_pending") or [])
        if isinstance(item, dict)
    ]
    lifecycle_counts: dict[str, int] = {}
    for item in hook_items:
        lifecycle_counts[item["status"]] = lifecycle_counts.get(item["status"], 0) + 1
    turn_count = int(state.get("turn_count", 0) or 0)
    world_clock = int(state.get("world_clock_min", 0) or 0)
    overdue_open = 0
    for item in state.get("hook_pending") or []:
        if not isinstance(item, dict):
            continue
        due_turn = item.get("due_turn")
        due_world = item.get("due_world_clock_min")
        if (due_turn is not None and turn_count >= int(due_turn)) or (
            due_world is not None and world_clock >= int(due_world)
        ):
            overdue_open += 1
    unfired_resolutions = sum(
        1
        for event_id in hook_resolutions
        if str(event_id) not in fired_hooks
    )
    evidence_missing_conclusions = 0
    for conclusion in run_sheet.get("conclusions") or []:
        if not isinstance(conclusion, dict):
            continue
        cid = str(conclusion.get("id") or "")
        if cid not in conclusions_state:
            continue
        formed = conclusions_state.get(cid) or {}
        evidence = (
            list(formed.get("evidence") or [])
            if isinstance(formed, dict)
            else []
        )
        if any(str(item) not in discovered_ids for item in evidence):
            evidence_missing_conclusions += 1
    total_hooks = len(hook_items)
    paid_off_count = lifecycle_counts.get("paid_off", 0)
    metrics = {
        "foreshadowing_payoff_rate": (
            round(paid_off_count / total_hooks, 3) if total_hooks else None
        ),
        "premature_payoff_count": unfired_resolutions
        + evidence_missing_conclusions,
        "overdue_open_count": overdue_open,
        "hooks_total": total_hooks,
        "hooks_planned": lifecycle_counts.get("planned", 0),
        "hooks_planted": lifecycle_counts.get("planted", 0),
        "hooks_reinforced": lifecycle_counts.get("reinforced", 0),
        "hooks_paid_off": paid_off_count,
        "hooks_expired": lifecycle_counts.get("expired", 0),
    }
    foreshadowing = {
        "schema_version": STORY_LEDGERS_SCHEMA_VERSION,
        "open_clues": open_clues,
        "conclusions": pending_conclusions,
        "open_hooks": open_hooks,
        "remaining_beats": remaining_beats,
        "items": hook_items,
        "pending_followups": pending_followups,
        "summary": {
            "clues_open": sum(1 for item in open_clues if not item["discovered"]),
            "clues_paid_off": sum(
                1 for item in open_clues if item["discovered"]
            ),
            "conclusions_open": sum(
                1 for item in pending_conclusions if not item["formed"]
            ),
            "hooks": lifecycle_counts,
            "remaining_beats": len(remaining_beats),
        },
        "metrics": metrics,
    }

    # ---- 兼容旧 knowledge_ledger ----
    shared_ids = [str(item.get("id") or "") for item in public_facts]
    character_known = [
        {
            "profile_id": member.get("profile_id"),
            "name": str(member.get("name") or "角色"),
            "shared_fact_ids": list(shared_ids),
            "known_fact_ids": sorted(
                fact["id"]
                for fact in confirmed
                if str(member.get("name") or "角色")
                in (fact.get("known_by") or [])
            ),
        }
        for member in members
    ]
    knowledge = {
        "public_facts": public_facts,
        "character_known": character_known,
        "boundaries": [
            "只有 public_facts 与当前角色自己的 secret_line 可被该角色当作已知。",
            "未发现线索、gm_truth、其他角色的暗线不得作为已知事实。",
            "需要分享秘密时通过私密频道或玩家明确行动。",
        ],
    }
    return {
        "knowledge": knowledge,
        "characters": character_ledger,
        "facts": fact_ledger,
        "world": world_ledger,
        "foreshadowing": foreshadowing,
    }


def audit_story_ledgers(
    ledgers: dict[str, Any],
    *,
    run_sheet: dict[str, Any] | None = None,
    state: dict[str, Any] | None = None,
    narrative: str = "",
    viewer_profile_id: int | None = None,
    ending: bool = False,
) -> list[dict[str, Any]]:
    """一致性/伏笔审计：只读告警，不修改状态、不锁结局。"""
    issues: list[dict[str, Any]] = []
    run_sheet = run_sheet or {}
    state = state or {}
    facts = ledgers.get("facts") or {}
    confirmed = list(facts.get("confirmed") or [])
    planned = list(facts.get("planned") or [])
    if isinstance(planned, list) and isinstance(confirmed, list):
        confirmed_ids = {str(item.get("id") or "") for item in confirmed}
        overlap = sorted(
            str(item.get("id") or "")
            for item in planned
            if str(item.get("id") or "") in confirmed_ids
        )
        if overlap:
            issues.append(
                {
                    "code": "ledger.fact_status_conflict",
                    "severity": "warning",
                    "detail": f"{len(overlap)} 条事实同时标记为 confirmed 与 planned",
                    "evidence": {"ids": overlap[:10]},
                }
            )
    # 结论已形成但证据线索未发现：伏笔未埋设即回收。
    discovered_ids = {str(item.get("id") or "") for item in confirmed if item.get("kind") == "clue"}
    for conclusion in confirmed:
        if conclusion.get("kind") != "conclusion":
            continue
        evidence = (conclusion.get("source") or {}).get("evidence") or []
        missing = [str(item) for item in evidence if str(item) not in discovered_ids]
        if missing:
            issues.append(
                {
                    "code": "foreshadowing.unplanted_evidence",
                    "severity": "warning",
                    "detail": f"结论 {conclusion.get('id')} 引用了未发现的证据线索",
                    "evidence": {
                        "conclusion_id": conclusion.get("id"),
                        "missing": missing[:10],
                    },
                }
            )
    hook_resolutions = state.get("hook_resolutions") or {}
    fired_hooks = {str(item) for item in (state.get("hook_events_fired") or [])}
    hook_ids = {
        str(item.get("id") or "")
        for item in (run_sheet.get("hook_events") or [])
        if isinstance(item, dict)
    }
    for event_id in hook_resolutions:
        if str(event_id) not in hook_ids:
            issues.append(
                {
                    "code": "foreshadowing.orphan_resolution",
                    "severity": "warning",
                    "detail": f"钩子处理记录引用了不存在的钩子：{event_id}",
                    "evidence": {"event_id": event_id},
                }
            )
        elif str(event_id) not in fired_hooks:
            issues.append(
                {
                    "code": "foreshadowing.unplanted_payoff",
                    "severity": "warning",
                    "detail": f"钩子 {event_id} 未触发却被处理",
                    "evidence": {"event_id": event_id},
                }
            )
    turn_count = int(state.get("turn_count", 0) or 0)
    world_clock = int(state.get("world_clock_min", 0) or 0)
    for item in state.get("hook_pending") or []:
        if not isinstance(item, dict):
            continue
        due_turn = item.get("due_turn")
        due_world = item.get("due_world_clock_min")
        if (due_turn is not None and turn_count >= int(due_turn)) or (
            due_world is not None and world_clock >= int(due_world)
        ):
            issues.append(
                {
                    "code": "foreshadowing.overdue",
                    "severity": "warning",
                    "detail": f"延迟钩子后果已到期仍未结算：{item.get('id')}",
                    "evidence": {
                        "id": item.get("id"),
                        "due_turn": due_turn,
                        "due_world_clock_min": due_world,
                        "turn_count": turn_count,
                        "world_clock_min": world_clock,
                    },
                }
            )

    text = str(narrative or "").strip()
    if text and not ending:
        resolved = {str(item) for item in (state.get("resolved_nodes") or [])}
        current_node = str(state.get("current_node_id") or "")
        # 未来节点/未来线索/未触发世界事件的原文不得提前出现在叙事里。
        for node in run_sheet.get("key_nodes") or []:
            if not isinstance(node, dict):
                continue
            node_id = str(node.get("id") or "")
            if not node_id or node_id in resolved or node_id == current_node:
                continue
            for fact in node.get("required_facts") or []:
                fact_text = str(fact or "").strip()
                if len(fact_text) >= 4 and fact_text in text:
                    issues.append(
                        {
                            "code": "ledger.planned_as_fact",
                            "severity": "warning",
                            "detail": f"叙事提前写出了未落实节点 {node_id} 的必需事实",
                            "evidence": {
                                "node_id": node_id,
                                "node_current": current_node,
                            },
                        }
                    )
        for clue in run_sheet.get("clues") or []:
            if not isinstance(clue, dict):
                continue
            clue_id = str(clue.get("id") or "")
            if not clue_id or clue_id in discovered_ids:
                continue
            clue_text = str(clue.get("text") or "").strip()
            if len(clue_text) >= 6 and clue_text in text:
                issues.append(
                    {
                        "code": "ledger.future_clue_leak",
                        "severity": "warning",
                        "detail": f"叙事出现未发现线索原文：{clue_id}",
                        "evidence": {"clue_id": clue_id},
                    }
                )
        fired_world = {str(item) for item in (state.get("world_events_fired") or [])}
        for event in run_sheet.get("world_events") or []:
            if not isinstance(event, dict):
                continue
            event_id = str(event.get("id") or "")
            if not event_id or event_id in fired_world:
                continue
            event_text = str(event.get("text") or "").strip()
            if len(event_text) >= 4 and event_text in text:
                issues.append(
                    {
                        "code": "ledger.planned_world_event_used",
                        "severity": "warning",
                        "detail": f"叙事提前写出未触发世界事件：{event_id}",
                        "evidence": {"world_event_id": event_id},
                    }
                )
    if text and viewer_profile_id is not None:
        characters = ledgers.get("characters") or {}
        viewer_name = next(
            (
                str(member.get("name") or "")
                for member in characters.get("members") or []
                if member.get("profile_id") == viewer_profile_id
            ),
            "",
        )
        if viewer_name:
            for fact in confirmed:
                known_by = [str(item) for item in (fact.get("known_by") or [])]
                fact_text = str(fact.get("text") or "").strip()
                if (
                    known_by
                    and viewer_name not in known_by
                    and len(fact_text) >= 4
                    and fact_text in text
                ):
                    issues.append(
                        {
                            "code": "ledger.fact_not_known_by_viewer",
                            "severity": "warning",
                            "detail": f"叙事写出了玩家未知的事实：{fact.get('id')}",
                            "evidence": {
                                "fact_id": fact.get("id"),
                                "viewer": viewer_name,
                            },
                        }
                    )
    return issues
