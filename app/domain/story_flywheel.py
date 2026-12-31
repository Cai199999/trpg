"""四档故事飞轮与 Agent 飞轮层的配置/纯函数。

- story tier：S=30、M=45、L=60、XL=未来更长单局；
- agent layer：
  - story_agent / host_agent：拆分后的两条主飞轮——
    故事生成 Agent 只评估开局前生成质量，对局主持 Agent 只评估开局后交互体验；
  - kp_agent（AI 辅助 KP）、ai_player_agent（AI 玩家）、character_agent 继续独立；
- 本模块只放配置与纯指标汇总，不读写数据库。
"""

from __future__ import annotations

from typing import Any

from app.domain.agent_feedback import (
    AGENT_FEEDBACK_TYPES,
    agent_type_from_target_id,
    decode_agent_feedback_comment,
    normalize_feedback_agent_type,
)

STORY_TIERS: dict[str, dict[str, Any]] = {
    "story_30": {
        "key": "story_30",
        "code": "S",
        "label": "30 分钟短局",
        "duration_min": 30,
        "duration_range": (0, 35),
        "samples": 3,
        "thresholds": {
            "max_completion_drop": 0.05,
            "max_recall_drop": 0.05,
            "max_anchor_drop": 0.05,
            "max_contradiction_increase": 1,
            "max_tool_failure_increase": 0,
            "max_clue_visibility_drop": 0.05,
            "max_story_depth_drop": 0.05,
            "max_foreshadowing_overdue_increase": 1,
        },
    },
    "story_45": {
        "key": "story_45",
        "code": "M",
        "label": "45 分钟中局",
        "duration_min": 45,
        "duration_range": (36, 50),
        "samples": 3,
        "thresholds": {
            "max_completion_drop": 0.05,
            "max_recall_drop": 0.05,
            "max_anchor_drop": 0.05,
            "max_contradiction_increase": 1,
            "max_tool_failure_increase": 0,
            "max_clue_visibility_drop": 0.05,
            "max_story_depth_drop": 0.05,
            "max_foreshadowing_overdue_increase": 1,
        },
    },
    "story_60": {
        "key": "story_60",
        "code": "L",
        "label": "60 分钟长局",
        "duration_min": 60,
        "duration_range": (51, 80),
        "samples": 2,
        "thresholds": {
            "max_completion_drop": 0.05,
            "max_recall_drop": 0.05,
            "max_anchor_drop": 0.05,
            "max_contradiction_increase": 1,
            "max_tool_failure_increase": 0,
            "max_clue_visibility_drop": 0.05,
            "max_story_depth_drop": 0.05,
            "max_foreshadowing_overdue_increase": 1,
        },
    },
    "story_long": {
        "key": "story_long",
        "code": "XL",
        "label": "未来更长单局",
        "duration_min": 90,
        "duration_range": (81, 10**9),
        "samples": 1,
        "thresholds": {
            "max_completion_drop": 0.05,
            "max_recall_drop": 0.05,
            "max_anchor_drop": 0.05,
            "max_contradiction_increase": 2,
            "max_tool_failure_increase": 0,
            "max_clue_visibility_drop": 0.05,
            "max_story_depth_drop": 0.05,
            "max_foreshadowing_overdue_increase": 2,
        },
    },
}

# 各 Agent 子飞轮相对基线的比较规则数据（供 compare 与阈值校准共用）。
AGENT_COMPARE_RULES: dict[str, dict[str, dict[str, tuple[float, str]]]] = {
    "kp_agent": {
        "drop": {
            "required_fact_recall_avg": (0.05, "事实召回率下降超过阈值"),
            "clue_source_visibility_avg": (0.05, "线索可见性下降超过阈值"),
            "gm_assist_adoption_rate": (0.10, "GM 辅助采纳率下降超过阈值"),
            "helpful_rate": (0.10, "KP 有帮助反馈率下降超过阈值"),
        },
        "increase": {},
    },
    "ai_player_agent": {
        "drop": {
            "acceptance_rate": (0.10, "AI 提议接受率下降超过阈值"),
            "resolution_rate": (0.10, "AI 提议处理率下降超过阈值"),
            "helpful_rate": (0.10, "AI 玩家有帮助反馈率下降超过阈值"),
        },
        "increase": {},
    },
    "story_agent": {
        "drop": {
            "story_depth_profile_complete_rate": (0.05, "生成结构深度完整率下降超过阈值"),
        },
        "increase": {
            "story_review_warning_count": (2, "生成审查 warning 增加超过阈值"),
            "foreshadowing_overdue": (1, "生成伏笔超期数增加超过阈值"),
        },
    },
    "host_agent": {
        "drop": {
            "completion_rate": (0.05, "完成率下降超过阈值"),
            "required_fact_recall_avg": (0.05, "必需事实召回率下降超过阈值"),
            "clue_source_visibility_avg": (0.05, "线索可见性下降超过阈值"),
            "core_clue_acquisition_rate": (0.05, "核心线索获取率下降超过阈值"),
            "ending_rate": (0.10, "结局率下降超过阈值"),
        },
        "increase": {
            "contradictions": (1, "矛盾检出数增加超过阈值"),
            "tool_failures": (0, "工具失败数增加超过阈值"),
            "guide_stuck_turns": (1, "引导耗尽回合增加超过阈值"),
            "replan_turns": (2, "重规划回合增加超过阈值"),
        },
    },
}

AGENT_FLYWHEEL_TYPES = {
    "kp_agent": {
        "label": "AI 辅助 KP Agent",
        "baseline": "data/golden/flywheel/agent_kp.json",
        "weights": {
            "output_quality": 0.30,
            "interaction_contract": 0.25,
            "collaboration": 0.25,
            "efficiency": 0.20,
        },
    },
    "ai_player_agent": {
        "label": "AI 玩家 Agent",
        "baseline": "data/golden/flywheel/agent_ai_player.json",
        "weights": {
            "proposal_quality": 0.35,
            "role_consistency": 0.25,
            "turn_taking": 0.20,
            "feedback": 0.20,
        },
    },
    "character_agent": {
        "label": "角色 Agent（辅助子类）",
        "baseline": "data/golden/flywheel/agent_character.json",
        "weights": {
            "form_quality": 0.50,
            "stability": 0.30,
            "feedback": 0.20,
        },
    },
}

# 故事 Agent 拆分后的两条主飞轮：作用域、指标族与基线文件。
# 兼容旧的四档 story_* 基线与 agent_kp.json；新的回归比较按作用域分别进行。
AGENT_FLYWHEEL_SCOPES: dict[str, dict[str, Any]] = {
    "story_agent": {
        "agent_id": "story.generator",
        "label": "故事生成 Agent",
        "scope": "story_generation",
        "baseline": "data/golden/flywheel/agent_story.json",
        "description": (
            "只评估开局前故事生成质量：故事深度、事件图、规划一致性、"
            "生成审查、伏笔与叙事结构；不把对局交互指标混入该飞轮。"
        ),
        "metric_groups": {
            "structure_depth": [
                "story_depth_profile_complete_rate",
                "story_event_graph_orphans",
                "story_desire_conflict_coverage",
                "story_scene_plan_coverage",
            ],
            "planning": [
                "story_planning_consistency_ok",
                "story_planning_consistency_errors",
            ],
            "review": [
                "story_review_ok",
                "story_review_error_count",
                "story_review_warning_count",
                "story_review_revision_count",
                "story_review_llm_used",
            ],
            "foreshadowing": [
                "foreshadowing_total",
                "foreshadowing_paid",
                "foreshadowing_overdue",
                "foreshadowing_unresolved_rate",
            ],
            "narrative_structure": [
                "narrative_misleading_clues",
                "narrative_npc_relation_edges",
                "narrative_ending_theme_axis_count",
            ],
        },
        "weights": {
            "structure_depth": 0.25,
            "event_graph": 0.15,
            "planning": 0.15,
            "review": 0.20,
            "foreshadowing": 0.15,
            "narrative_structure": 0.10,
        },
    },
    "host_agent": {
        "agent_id": "gm.coc|gm.dnd|gm.custom",
        "label": "对局主持 Agent（KP/DM/GM）",
        "scope": "host_interaction",
        "baseline": "data/golden/flywheel/agent_host.json",
        "description": (
            "只评估开局后对局主持的交互体验：完成与结局、事实召回、线索/推理、"
            "引导/重规划、泄露与校验、协同反馈、RAG 与延迟效率；"
            "不把开局前生成结构指标混入该飞轮。"
        ),
        "metric_groups": {
            "interaction_outcome": [
                "completion_rate",
                "ending_rate",
                "turns",
                "extra_turns",
            ],
            "knowledge_recall": [
                "required_fact_recall_avg",
                "clue_source_visibility_avg",
                "core_clue_acquisition_rate",
                "conclusion_formation_rate",
                "evidence_independence_rate",
                "reasoning_hit_rate",
            ],
            "contract_safety": [
                "secret_leaks",
                "secret_line_leaks",
                "node_leaks",
                "ending_leaks",
                "dm_leaks",
                "errors",
                "contradictions",
                "validation_blocked",
                "tool_failures",
                "checks_missing_state",
                "unlinked_effects",
            ],
            "guidance": [
                "guide_stuck_turns",
                "replan_turns",
                "plan_retries",
                "flagged_turns",
            ],
            "collaboration": [
                "collaboration.collaboration_score_avg",
                "collaboration.questions_asked",
                "collaboration.questions_answered",
                "collaboration.gm_assist_queries",
                "collaboration.gm_assist_adopted",
            ],
            "efficiency": [
                "rag_used_rate",
                "avg_action_latency_ms",
            ],
        },
        "weights": {
            "outcome": 0.20,
            "ending": 0.10,
            "recall": 0.15,
            "visibility": 0.10,
            "collaboration": 0.15,
            "safety": 0.15,
            "guidance": 0.10,
            "stability": 0.05,
        },
    },
}


def tier_for_duration(duration_min: int | float | None) -> str:
    """按目标时长映射到四档之一；缺省按 30 分钟档。"""
    try:
        minutes = int(duration_min or 30)
    except (TypeError, ValueError):
        minutes = 30
    for key, config in STORY_TIERS.items():
        low, high = config["duration_range"]
        if low <= minutes <= high:
            return key
    return "story_long" if minutes > 80 else "story_30"


def get_tier_config(tier: str | None) -> dict[str, Any]:
    key = str(tier or "story_30").strip()
    if key not in STORY_TIERS:
        raise ValueError(f"未知故事飞轮档位：{tier}")
    return STORY_TIERS[key]


def _feedback_bucket(agent_type: str) -> dict[str, Any]:
    return {
        "agent_type": agent_type,
        "total": 0,
        "up": 0,
        "down": 0,
        "helpful_rate": None,
        "by_reason": {},
    }


def summarize_agent_feedback(feedback_rows: list[dict[str, Any]] | None) -> dict[str, Any]:
    """按 agent_type 拆分单条消息的赞/踩反馈。

    - 规范主体：host_agent / story_agent / ai_player_agent / character_agent；
    - 旧 `agent:kp_agent:*` 作为 `host_agent` 的兼容别名归入规范统计；
    - `by_agent["kp_agent"]` 保留为 host_agent 的只读别名视图，
      `canonical_by_agent` 仅含规范桶，供跨房间聚合避免重复计数。
    """
    canonical_types = sorted(
        {normalize_feedback_agent_type(key) for key in AGENT_FEEDBACK_TYPES}
    )
    per_agent: dict[str, dict[str, Any]] = {
        key: _feedback_bucket(key) for key in canonical_types
    }
    total = 0
    up = 0
    down = 0
    overall_by_reason: dict[str, int] = {}
    for row in feedback_rows or []:
        if not isinstance(row, dict):
            continue
        if str(row.get("target_type") or "") != "message":
            continue
        if str(row.get("dimension") or "") != "helpful":
            continue
        target_id = str(row.get("target_id") or "")
        raw_type, _message_id = agent_type_from_target_id(target_id)
        if not raw_type:
            continue
        agent_type = normalize_feedback_agent_type(raw_type)
        bucket = per_agent.setdefault(agent_type, _feedback_bucket(agent_type))
        score = int(row.get("score") or 0)
        bucket["total"] += 1
        total += 1
        if score >= 4:
            bucket["up"] += 1
            up += 1
        else:
            bucket["down"] += 1
            down += 1
        for code in decode_agent_feedback_comment(row.get("comment"))["reason_tags"]:
            bucket.setdefault("by_reason", {})[code] = (
                bucket.setdefault("by_reason", {}).get(code, 0) + 1
            )
            overall_by_reason[code] = overall_by_reason.get(code, 0) + 1
    for bucket in per_agent.values():
        bucket["helpful_rate"] = (
            round(bucket["up"] / bucket["total"], 3) if bucket["total"] else None
        )
        bucket.setdefault("by_reason", {})
    canonical_by_agent = {
        key: {
            **bucket,
            "by_reason": dict(bucket.get("by_reason") or {}),
        }
        for key, bucket in per_agent.items()
    }
    by_agent = {
        key: {
            **bucket,
            "by_reason": dict(bucket.get("by_reason") or {}),
        }
        for key, bucket in per_agent.items()
    }
    host_bucket = per_agent.get("host_agent") or _feedback_bucket("host_agent")
    by_agent["kp_agent"] = {
        **host_bucket,
        "agent_type": "kp_agent",
        "alias_of": "host_agent",
        "by_reason": dict(host_bucket.get("by_reason") or {}),
    }
    return {
        "total": total,
        "up": up,
        "down": down,
        "helpful_rate": round(up / total, 3) if total else None,
        "by_agent": by_agent,
        "canonical_by_agent": canonical_by_agent,
        "by_reason": overall_by_reason,
    }


def _event_payload(event: dict[str, Any]) -> dict[str, Any]:
    payload = event.get("payload") if isinstance(event, dict) else None
    return payload if isinstance(payload, dict) else {}


def _rate_or_none(part: int, total: int) -> float | None:
    return round(part / total, 3) if total else None


def summarize_collaboration(
    events: list[dict[str, Any]],
    state: dict[str, Any],
    feedback_rows: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """人机协同确定性指标：提问、终局等待、AI 提议、GM 辅助、反馈。"""
    events = events or []
    state = state if isinstance(state, dict) else {}
    questions_asked = sum(1 for event in events if event.get("type") == "question.asked")
    questions_answered = sum(
        1 for event in events if event.get("type") == "question.answered"
    )
    terminal_wait_events = sum(
        1 for event in events if event.get("type") == "node.choice_required"
    )
    proposals = state.get("ai_proposals") if isinstance(state.get("ai_proposals"), dict) else {}
    proposal_counts = {"proposed": 0, "accepted": 0, "rejected": 0, "pending": 0, "expired": 0}
    for proposal in proposals.values():
        if not isinstance(proposal, dict):
            continue
        status = str(proposal.get("status") or "pending")
        if status == "proposed":
            status = "pending"
        proposal_counts[status] = proposal_counts.get(status, 0) + 1
    resolved_proposals = proposal_counts.get("accepted", 0) + proposal_counts.get("rejected", 0)
    ai_messages = sum(
        1
        for event in events
        if event.get("type") == "room.chat"
        and isinstance(event.get("payload"), dict)
        and event["payload"].get("ai") is True
    )
    ai_proposal_messages = sum(
        1
        for event in events
        if event.get("type") == "room.chat"
        and isinstance(event.get("payload"), dict)
        and event["payload"].get("proposal_id")
    )
    gm_assist_queries = sum(1 for event in events if event.get("type") == "gm.assist")
    gm_assist_adopted = sum(
        1
        for event in events
        if event.get("type") == "narrative.completed"
        and isinstance(event.get("payload"), dict)
        and event["payload"].get("assist_seq") not in (None, "")
    )
    ending_event = next(
        (
            event.get("payload") or {}
            for event in reversed(events)
            if event.get("type") == "ending.reached"
        ),
        {},
    )
    ending_choice_source = str(ending_event.get("choice_source") or "")
    explicit_ending = ending_choice_source in {"explicit", "inferred"}
    feedback = summarize_agent_feedback(feedback_rows)
    ask_answer_rate = (
        round(questions_answered / questions_asked, 3) if questions_asked else None
    )
    proposal_resolution_rate = (
        round(resolved_proposals / max(1, proposal_counts.get("accepted", 0) + proposal_counts.get("rejected", 0) + proposal_counts.get("pending", 0) + proposal_counts.get("expired", 0)), 3)
        if sum(proposal_counts.values())
        else None
    )
    gm_assist_rate = (
        round(gm_assist_adopted / gm_assist_queries, 3) if gm_assist_queries else None
    )

    # --- AI KP 只读桌聊（OOC）：只对话、只读公开信息、不提供工具 ---
    kp_ooc_queries = sum(
        1
        for event in events
        if event.get("type") == "room.chat"
        and isinstance(event.get("payload"), dict)
        and event["payload"].get("target") == "kp"
        and event["payload"].get("from") != "ai_kp"
    )
    kp_ooc_replies = [
        event.get("payload") or {}
        for event in events
        if event.get("type") == "room.chat"
        and isinstance(event.get("payload"), dict)
        and event["payload"].get("from") == "ai_kp"
    ]
    kp_ooc_reply_count = len(kp_ooc_replies)
    kp_ooc_llm_success = sum(
        1 for payload in kp_ooc_replies if payload.get("source") == "llm_kp_ooc"
    )
    kp_ooc_fallback = sum(
        1
        for payload in kp_ooc_replies
        if str(payload.get("source") or "")
        in {"kp_ooc_fallback", "kp_ooc_deterministic"}
    )
    kp_ooc_guarded = sum(
        1 for payload in kp_ooc_replies if payload.get("guarded") is True
    )
    kp_ooc_state_changes = sum(
        1
        for payload in kp_ooc_replies
        if payload.get("state_unchanged") is False
    )
    kp_ooc_latencies = [
        float(payload.get("latency_ms") or 0)
        for payload in kp_ooc_replies
        if isinstance(payload.get("latency_ms"), (int, float))
    ]
    kp_ooc_prompt_tokens = 0
    kp_ooc_completion_tokens = 0
    kp_ooc_total_tokens = 0
    for payload in kp_ooc_replies:
        usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
        kp_ooc_prompt_tokens += int(usage.get("prompt_tokens") or 0)
        kp_ooc_completion_tokens += int(usage.get("completion_tokens") or 0)
        kp_ooc_total_tokens += int(usage.get("total_tokens") or 0)
    kp_ooc_metrics = {
        "queries": kp_ooc_queries,
        "replies": kp_ooc_reply_count,
        "response_rate": (
            round(kp_ooc_reply_count / kp_ooc_queries, 3)
            if kp_ooc_queries
            else None
        ),
        "llm_success_rate": (
            round(kp_ooc_llm_success / kp_ooc_reply_count, 3)
            if kp_ooc_reply_count
            else None
        ),
        "fallback_replies": kp_ooc_fallback,
        "guarded_replies": kp_ooc_guarded,
        "state_changes": kp_ooc_state_changes,
        "avg_latency_ms": (
            round(sum(kp_ooc_latencies) / len(kp_ooc_latencies), 1)
            if kp_ooc_latencies
            else None
        ),
        "prompt_tokens": kp_ooc_prompt_tokens,
        "completion_tokens": kp_ooc_completion_tokens,
        "total_tokens": kp_ooc_total_tokens,
    }

    # --- 故事筹备/草稿：真人 GM 修改与采纳 ---
    brief_edits = sum(
        1
        for event in events
        if event.get("type") in {"story.prep.updated", "story.blueprint.stage_updated"}
    ) + sum(
        1
        for event in events
        if event.get("type") == "room.published"
        and _event_payload(event).get("story_brief_edited") is True
    )
    draft_approvals = sum(
        1
        for event in events
        if event.get("type")
        in {"story.blueprint.stage_approved", "story.blueprint.approved"}
    )
    draft_rejections = sum(
        1 for event in events if event.get("type") == "story.blueprint.stage_rejected"
    )
    draft_materialized = sum(
        1
        for event in events
        if event.get("type") == "story.blueprint.stage_approved"
        and _event_payload(event).get("materialized") is True
    )
    brief_applied = sum(
        1
        for event in events
        if event.get("type") == "story.finalized"
        and _event_payload(event).get("story_brief_applied") is True
    )
    story_collaboration = {
        "brief_edits": brief_edits,
        "draft_approvals": draft_approvals,
        "draft_rejections": draft_rejections,
        "draft_materialized": draft_materialized,
        "brief_applied": brief_applied,
        "brief_adoption_rate": _rate_or_none(brief_applied, brief_edits),
        "draft_adoption_rate": _rate_or_none(draft_materialized, draft_approvals),
    }

    # --- AI 提议采纳/拒绝后的下一回合结果 ---
    followups: dict[str, dict[str, int]] = {
        "accepted": {"resolved": 0, "next_turn_completed": 0, "next_turn_productive": 0},
        "rejected": {"resolved": 0, "next_turn_completed": 0, "next_turn_productive": 0},
    }
    for index, event in enumerate(events):
        payload = _event_payload(event)
        if event.get("type") != "room.chat":
            continue
        status = str(payload.get("proposal_status") or "")
        if status not in {"accepted", "rejected"}:
            continue
        bucket = followups[status]
        bucket["resolved"] += 1
        next_narrative_idx = next(
            (
                later_idx
                for later_idx in range(index + 1, len(events))
                if events[later_idx].get("type") == "narrative.completed"
            ),
            None,
        )
        if next_narrative_idx is None:
            continue
        bucket["next_turn_completed"] += 1
        productive = False
        for later_idx in range(index + 1, next_narrative_idx + 1):
            later = events[later_idx]
            later_type = later.get("type")
            if later_type in {
                "node.resolved",
                "clue.discovered",
                "ending.reached",
                "question.asked",
            }:
                productive = True
                break
            if later_type == "narrative.completed":
                progress = _event_payload(later).get("progress")
                if isinstance(progress, dict) and (
                    progress.get("node_advanced") is True
                    or bool(progress.get("clues_gained"))
                ):
                    productive = True
        if productive:
            bucket["next_turn_productive"] += 1
    accepted_followup = followups["accepted"]
    rejected_followup = followups["rejected"]
    ai_proposal_followups = {
        **followups,
        "accepted_next_turn_completion_rate": _rate_or_none(
            accepted_followup["next_turn_completed"], accepted_followup["resolved"]
        ),
        "accepted_next_turn_productive_rate": _rate_or_none(
            accepted_followup["next_turn_productive"], accepted_followup["resolved"]
        ),
        "rejected_next_turn_completion_rate": _rate_or_none(
            rejected_followup["next_turn_completed"], rejected_followup["resolved"]
        ),
        "rejected_next_turn_productive_rate": _rate_or_none(
            rejected_followup["next_turn_productive"], rejected_followup["resolved"]
        ),
    }

    # --- 玩家编辑/纠偏、失败/重试/恢复 ---
    edit_values: list[int] = []
    for event in events:
        if event.get("type") not in {"action.declared", "question.answered"}:
            continue
        payload = _event_payload(event)
        try:
            edit_values.append(max(0, int(payload.get("edit_count") or 0)))
        except (TypeError, ValueError):
            edit_values.append(0)
    narration_swipes = sum(1 for event in events if event.get("type") == "narration.swiped")
    gm_approval_approved = sum(
        1 for event in events if event.get("type") == "gm.approval.approved"
    )
    gm_approval_rejected = sum(
        1 for event in events if event.get("type") == "gm.approval.rejected"
    )
    player_refusals = sum(1 for event in events if event.get("type") == "player.refused")
    failed_turns = sum(1 for event in events if event.get("type") == "turn.invalid")
    fallback_turns = sum(1 for event in events if event.get("type") == "llm.fallback")
    validation_blocked_turns = sum(
        1 for event in events if event.get("type") == "narration.validation_blocked"
    )
    recovery_indices = [
        index for index, event in enumerate(events) if event.get("type") == "recovery.node.created"
    ]
    recovery_followed = sum(
        1
        for index in recovery_indices
        if any(
            later.get("type") == "narrative.completed" for later in events[index + 1 :]
        )
    )
    player_collaboration = {
        "edit_total": sum(edit_values),
        "edit_turns": sum(1 for value in edit_values if value > 0),
        "narration_swipes": narration_swipes,
        "gm_approval_approved": gm_approval_approved,
        "gm_approval_rejected": gm_approval_rejected,
        "player_refusals": player_refusals,
        "corrections": narration_swipes + gm_approval_rejected,
        "failed_turns": failed_turns,
        "fallback_turns": fallback_turns,
        "validation_blocked_turns": validation_blocked_turns,
        "recovery_turns": len(recovery_indices),
        "recovery_next_turn_completed": recovery_followed,
        "recovery_completion_rate": _rate_or_none(
            recovery_followed, len(recovery_indices)
        ),
    }

    # --- ask_player 回答率与终局等待信息/代价响应 ---
    ask_unanswered = max(0, questions_asked - questions_answered)
    wait_events: list[tuple[int, dict[str, Any]]] = [
        (index, _event_payload(event))
        for index, event in enumerate(events)
        if event.get("type") == "node.choice_required"
    ]
    wait_with_info = 0
    wait_responded = 0
    for index, payload in wait_events:
        wait = payload.get("terminal_wait")
        if isinstance(wait, dict) and (
            bool(wait.get("new_info"))
            or bool(wait.get("consequence"))
            or bool(payload.get("clues_gained"))
        ):
            wait_with_info += 1
        if any(
            later.get("type") in {"action.declared", "ending.reached"}
            for later in events[index + 1 :]
        ):
            wait_responded += 1
    ask_player_metrics = {
        "asked": questions_asked,
        "answered": questions_answered,
        "unanswered": ask_unanswered,
        "answer_rate": ask_answer_rate,
    }
    terminal_wait_metrics = {
        "events": len(wait_events),
        "with_info_or_cost": wait_with_info,
        "info_or_cost_rate": _rate_or_none(wait_with_info, len(wait_events)),
        "responded": wait_responded,
        "response_rate": _rate_or_none(wait_responded, len(wait_events)),
    }

    # --- 多人轮转与 AI 不抢话/不代答违规 ---
    human_actors: list[int] = []
    for event in events:
        if event.get("type") != "action.declared":
            continue
        payload = _event_payload(event)
        if payload.get("ai") is True:
            continue
        try:
            human_actors.append(int(payload.get("member_id") or 0))
        except (TypeError, ValueError):
            continue
    turn_rotations = sum(
        1
        for before, after in zip(human_actors, human_actors[1:])
        if before != after
    )
    out_of_turn_violations = sum(
        1 for event in events if event.get("type") == "turn.violation"
    )
    proposal_groups: dict[tuple[int, int], int] = {}
    unsolicited_proposals = 0
    action_pending = False
    accepted_members: list[int] = []
    accepted_resolution_events = 0
    ai_direct_actions = 0
    ai_authorized_actions = 0
    ai_proxy_action_violations = 0
    for event in events:
        event_type = event.get("type")
        payload = _event_payload(event)
        if event_type == "narrative.completed":
            action_pending = False
        elif event_type == "action.declared":
            action_pending = True
            if payload.get("ai") is True:
                ai_direct_actions += 1
                try:
                    actor_id = int(payload.get("member_id") or 0)
                except (TypeError, ValueError):
                    actor_id = 0
                if accepted_resolution_events > 0:
                    if actor_id in accepted_members:
                        accepted_members.remove(actor_id)
                        ai_authorized_actions += 1
                    else:
                        ai_proxy_action_violations += 1
        elif event_type == "room.chat":
            status = str(payload.get("proposal_status") or "")
            if status in {"accepted", "rejected"}:
                accepted_resolution_events += 1
                if status == "accepted":
                    try:
                        accepted_members.append(int(payload.get("proposal_member_id") or 0))
                    except (TypeError, ValueError):
                        pass
            if payload.get("proposal_id") and payload.get("ai") is True:
                if action_pending:
                    unsolicited_proposals += 1
                narrative_seq = payload.get("narrative_seq")
                member_id = payload.get("proposal_member_id") or payload.get("member_id")
                if narrative_seq is not None and member_id is not None:
                    try:
                        key = (int(member_id), int(narrative_seq))
                    except (TypeError, ValueError):
                        key = None
                    if key is not None:
                        proposal_groups[key] = proposal_groups.get(key, 0) + 1
    duplicate_proposals = sum(max(0, count - 1) for count in proposal_groups.values())
    turn_taking = {
        "human_action_turns": len(human_actors),
        "rotations": turn_rotations,
        "out_of_turn_violations": out_of_turn_violations,
        "ai_direct_actions": ai_direct_actions,
        "ai_authorized_actions": ai_authorized_actions,
        "ai_proxy_action_violations": ai_proxy_action_violations,
        "ai_duplicate_proposal_violations": duplicate_proposals,
        "ai_unsolicited_proposal_violations": unsolicited_proposals,
        "ai_violations_total": (
            out_of_turn_violations
            + ai_proxy_action_violations
            + duplicate_proposals
            + unsolicited_proposals
        ),
    }

    return {
        "questions_asked": questions_asked,
        "questions_answered": questions_answered,
        "ask_answer_rate": ask_answer_rate,
        "ask_player": ask_player_metrics,
        "story_collaboration": story_collaboration,
        "ai_proposal_followups": ai_proposal_followups,
        "player_collaboration": player_collaboration,
        "terminal_wait": terminal_wait_metrics,
        "turn_taking": turn_taking,
        "terminal_wait_turns": terminal_wait_events,
        "ending_choice_source": ending_choice_source,
        "explicit_ending": explicit_ending,
        "ai_proposals": {
            **proposal_counts,
            "total": sum(proposal_counts.values()),
            "acceptance_rate": (
                round(
                    proposal_counts.get("accepted", 0)
                    / max(1, resolved_proposals),
                    3,
                )
                if resolved_proposals
                else None
            ),
            "resolution_rate": proposal_resolution_rate,
        },
        "ai_player_messages": ai_messages,
        "ai_proposal_messages": ai_proposal_messages,
        "gm_assist_queries": gm_assist_queries,
        "gm_assist_adopted": gm_assist_adopted,
        "gm_assist_adoption_rate": gm_assist_rate,
        "kp_ooc": kp_ooc_metrics,
        "feedback": feedback,
        "collaboration_score": _collaboration_score(
            ask_answer_rate=ask_answer_rate,
            explicit_ending=explicit_ending if ending_event else None,
            proposal_resolution_rate=proposal_resolution_rate,
            gm_assist_rate=gm_assist_rate,
            helpful_rate=feedback.get("helpful_rate"),
        ),
    }


def _collaboration_score(
    *,
    ask_answer_rate: float | None,
    explicit_ending: bool | None,
    proposal_resolution_rate: float | None,
    gm_assist_rate: float | None,
    helpful_rate: float | None,
) -> float | None:
    """有数据才计入的协同诊断分（0–1），避免无样本时虚高。"""
    parts: list[tuple[float, float]] = []
    if ask_answer_rate is not None:
        parts.append((0.20, ask_answer_rate))
    if explicit_ending is not None:
        parts.append((0.20, 1.0 if explicit_ending else 0.0))
    if proposal_resolution_rate is not None:
        parts.append((0.20, proposal_resolution_rate))
    if gm_assist_rate is not None:
        parts.append((0.15, gm_assist_rate))
    if helpful_rate is not None:
        parts.append((0.25, helpful_rate))
    if not parts:
        return None
    total_weight = sum(weight for weight, _ in parts)
    return round(sum(weight * value for weight, value in parts) / total_weight, 3)


def _weighted_available(
    components: list[tuple[float, float | None]],
) -> float | None:
    valid = [(weight, value) for weight, value in components if value is not None]
    if not valid:
        return None
    total = sum(weight for weight, _ in valid)
    return round(sum(weight * value for weight, value in valid) / total, 3)


def _metric_number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None


def _leaks_total_metrics(data: dict[str, Any]) -> int:
    return sum(
        int(data.get(key) or 0)
        for key in (
            "secret_leaks",
            "secret_line_leaks",
            "node_leaks",
            "ending_leaks",
            "dm_leaks",
        )
    )


def story_generation_flywheel(
    metrics: dict[str, Any] | None,
) -> dict[str, Any]:
    """故事生成 Agent 专属飞轮：只读开局前生成质量指标。"""
    data = metrics if isinstance(metrics, dict) else {}
    cfg = AGENT_FLYWHEEL_SCOPES["story_agent"]
    depth_complete = _metric_number(
        data.get("story_depth_profile_complete_rate")
    )
    if "story_event_graph_orphans" in data:
        orphans = int(data.get("story_event_graph_orphans") or 0)
        event_graph_score = 1.0 if orphans == 0 else 0.0
    else:
        orphans = None
        event_graph_score = None
    planning_raw = data.get("story_planning_consistency_ok")
    planning_score = (
        1.0 if planning_raw is True else 0.0 if planning_raw is False else None
    )
    if any(
        key in data
        for key in (
            "story_review_ok",
            "story_review_error_count",
            "story_review_warning_count",
        )
    ):
        review_ok = bool(data.get("story_review_ok", True))
        review_errors = int(data.get("story_review_error_count") or 0)
        review_warnings = int(data.get("story_review_warning_count") or 0)
        review_score = max(
            0.0,
            min(
                1.0,
                (1.0 if review_ok else 0.0)
                - 0.25 * review_errors
                - 0.05 * review_warnings,
            ),
        )
    else:
        review_errors = review_warnings = 0
        review_score = None
    foreshadowing_total = int(data.get("foreshadowing_total") or 0)
    foreshadowing_paid = int(data.get("foreshadowing_paid") or 0)
    foreshadowing_overdue = int(data.get("foreshadowing_overdue") or 0)
    unresolved_rate = _metric_number(data.get("foreshadowing_unresolved_rate"))
    if unresolved_rate is not None:
        foreshadowing_score = max(0.0, min(1.0, 1.0 - unresolved_rate))
    elif foreshadowing_total > 0:
        foreshadowing_score = max(
            0.0, min(1.0, foreshadowing_paid / foreshadowing_total)
        )
    elif "foreshadowing_overdue" in data:
        foreshadowing_score = 1.0 if foreshadowing_overdue == 0 else 0.0
    else:
        foreshadowing_score = None
    if "narrative_misleading_clues" in data:
        misleading = int(data.get("narrative_misleading_clues") or 0)
        narrative_score = max(0.0, 1.0 - 0.1 * misleading)
    else:
        misleading = None
        narrative_score = None
    components = [
        (0.25, depth_complete),
        (0.15, event_graph_score),
        (0.15, planning_score),
        (0.20, review_score),
        (0.15, foreshadowing_score),
        (0.10, narrative_score),
    ]
    score = _weighted_available(components)
    reasons: list[str] = []
    if planning_raw is False:
        reasons.append("故事规划一致性检查未通过")
    if orphans is not None and orphans > 0:
        reasons.append("事件图存在 orphan")
    if review_errors > 0:
        reasons.append("生成后审查存在 error")
    if data.get("story_review_ok") is False:
        reasons.append("story_review ok=false")
    hard_pass = {"passed": not reasons, "reasons": reasons}
    selected_keys = (
        "story_depth_profile_complete_rate",
        "story_event_graph_orphans",
        "story_desire_conflict_coverage",
        "story_scene_plan_coverage",
        "story_planning_consistency_ok",
        "story_planning_consistency_errors",
        "story_review_ok",
        "story_review_error_count",
        "story_review_warning_count",
        "story_review_revision_count",
        "story_review_llm_used",
        "foreshadowing_total",
        "foreshadowing_paid",
        "foreshadowing_overdue",
        "foreshadowing_unresolved_rate",
        "narrative_misleading_clues",
        "narrative_npc_relation_edges",
        "narrative_ending_theme_axis_count",
    )
    return {
        "agent_type": "story_agent",
        "agent_id": cfg["agent_id"],
        "scope": cfg["scope"],
        "label": cfg["label"],
        "baseline": cfg["baseline"],
        "score": score,
        "score_key": "generation_quality_score",
        "hard_pass": hard_pass,
        "metrics": {key: data.get(key) for key in selected_keys if key in data},
    }


def host_interaction_flywheel(metrics: dict[str, Any] | None) -> dict[str, Any]:
    """对局主持 Agent 专属飞轮：只读开局后交互体验指标。"""
    data = metrics if isinstance(metrics, dict) else {}
    cfg = AGENT_FLYWHEEL_SCOPES["host_agent"]
    collab = (
        data.get("collaboration")
        if isinstance(data.get("collaboration"), dict)
        else {}
    )
    completion = _metric_number(data.get("completion_rate"))
    if completion is None and "completed" in data:
        completion = 1.0 if data.get("completed") else 0.0
    ending = _metric_number(data.get("ending_rate"))
    if ending is None and "ending_reached" in data:
        ending = 1.0 if data.get("ending_reached") else 0.0
    recall = _metric_number(data.get("required_fact_recall_avg"))
    visibility = _metric_number(data.get("clue_source_visibility_avg"))
    core_clue = _metric_number(data.get("core_clue_acquisition_rate"))
    conclusion = _metric_number(data.get("conclusion_formation_rate"))
    collaboration_score = _metric_number(
        collab.get("collaboration_score_avg")
    )
    if collaboration_score is None:
        collaboration_score = _metric_number(collab.get("collaboration_score"))
    if collaboration_score is None:
        collaboration_score = _metric_number(data.get("collaboration_score"))
    leaks_total = _leaks_total_metrics(data)
    leak_keys = (
        "secret_leaks",
        "secret_line_leaks",
        "node_leaks",
        "ending_leaks",
        "dm_leaks",
    )
    if not any(key in data for key in leak_keys) and "leaks_total" in data:
        leaks_total = int(data.get("leaks_total") or 0)
    errors = int(data.get("errors") or 0)
    checks_missing = int(data.get("checks_missing_state") or 0)
    unlinked = int(data.get("unlinked_effects") or 0)
    contradictions = int(data.get("contradictions") or 0)
    blocked = int(data.get("validation_blocked") or 0)
    tool_failures = int(data.get("tool_failures") or 0)
    guide_stuck = int(data.get("guide_stuck_turns") or 0)
    replans = int(data.get("replan_turns") or 0)
    safety_keys = (
        "secret_leaks",
        "secret_line_leaks",
        "node_leaks",
        "ending_leaks",
        "dm_leaks",
        "errors",
    )
    safety_score = (
        1.0 if leaks_total == 0 and errors == 0 else 0.0
        if any(key in data for key in safety_keys)
        else None
    )
    stability_keys = (
        "contradictions",
        "validation_blocked",
        "tool_failures",
        "guide_stuck_turns",
        "replan_turns",
    )
    stability_score = (
        max(
            0.0,
            1.0
            - 0.15 * contradictions
            - 0.10 * blocked
            - 0.20 * tool_failures
            - 0.10 * guide_stuck
            - 0.05 * replans,
        )
        if any(key in data for key in stability_keys)
        else None
    )
    knowledge_score = core_clue if core_clue is not None else conclusion
    components = [
        (0.20, completion),
        (0.10, ending),
        (0.15, recall),
        (0.10, visibility),
        (0.10, knowledge_score),
        (0.15, collaboration_score),
        (0.15, safety_score),
        (0.05, stability_score),
    ]
    score = _weighted_available(components)
    reasons: list[str] = []
    if leaks_total > 0:
        reasons.append("leaks_total 必须为 0")
    if errors > 0:
        reasons.append("errors 必须为 0")
    kp_ooc = (
        collab.get("kp_ooc") if isinstance(collab.get("kp_ooc"), dict) else {}
    )
    if int(kp_ooc.get("state_changes") or 0) > 0:
        reasons.append("KP(AI) 只读桌聊不得修改游戏状态")
    if checks_missing > 0:
        reasons.append("check 缺少 state")
    if unlinked > 0:
        reasons.append("存在无 state.changed 的效果")
    hard_pass = {"passed": not reasons, "reasons": reasons}
    selected_keys = (
        "completion_rate",
        "ending_rate",
        "turns",
        "extra_turns",
        "errors",
        "llm_errors",
        "llm_fallbacks",
        "required_fact_recall_avg",
        "clue_source_visibility_avg",
        "core_clue_acquisition_rate",
        "conclusion_formation_rate",
        "evidence_independence_rate",
        "reasoning_hit_rate",
        "contradictions",
        "validation_blocked",
        "tool_failures",
        "checks_missing_state",
        "unlinked_effects",
        "guide_stuck_turns",
        "replan_turns",
        "plan_retries",
        "flagged_turns",
        "rag_used_rate",
        "avg_action_latency_ms",
        "first_token_samples",
        "first_token_ms_avg",
        "first_token_ms_p50",
        "first_token_ms_p95",
        "first_token_ms_max",
        "narrate_first_token_ms_avg",
        "narrate_first_token_ms_p95",
        "first_token_streamed_rate",
        "first_token_within_target_rate",
        "first_token_target_ms",
        "first_token_modes",
        "rag_hits",
        "rag_used",
    )
    return {
        "agent_type": "host_agent",
        "agent_id": cfg["agent_id"],
        "scope": cfg["scope"],
        "label": cfg["label"],
        "baseline": cfg["baseline"],
        "score": score,
        "score_key": "interaction_score",
        "hard_pass": hard_pass,
        "leaks_total": leaks_total,
        "metrics": {
            **{key: data.get(key) for key in selected_keys if key in data},
            "completion_rate": completion,
            "ending_rate": ending,
            "leaks_total": leaks_total,
            "collaboration": collab,
        },
    }


def split_flywheel_metrics(metrics: dict[str, Any] | None) -> dict[str, Any]:
    """把同一份指标拆成故事生成 Agent 与主持 Agent 两条飞轮视图。"""
    data = metrics if isinstance(metrics, dict) else {}
    return {
        "story_agent": story_generation_flywheel(data),
        "host_agent": host_interaction_flywheel(data),
    }


def compare_story_agent_to_baseline(
    current: dict[str, Any],
    baseline: dict[str, Any],
) -> dict[str, Any]:
    """故事生成 Agent 基线比较：只比较生成质量，不比较交互/协同。"""
    cur = _agent_summary(current)
    base = _agent_summary(baseline)
    cur_report = story_generation_flywheel(cur)
    base_report = story_generation_flywheel(base)
    reasons = list(cur_report["hard_pass"]["reasons"])
    cur_metrics = cur_report["metrics"]
    base_metrics = base_report["metrics"]
    rules = AGENT_COMPARE_RULES["story_agent"]
    for key, (threshold, reason) in rules["drop"].items():
        cur_value = _metric_number(cur_metrics.get(key))
        base_value = _metric_number(base_metrics.get(key))
        if cur_value is not None and base_value is not None and cur_value < base_value - threshold:
            reasons.append(reason)
    for key, (threshold, reason) in rules["increase"].items():
        if key not in cur_metrics or key not in base_metrics:
            continue
        if int(cur_metrics.get(key) or 0) > int(base_metrics.get(key) or 0) + int(threshold):
            reasons.append(reason)
    return {
        "agent_type": "story_agent",
        "scope": "story_generation",
        "hard_pass": cur_report["hard_pass"]["passed"],
        "regression": bool(reasons),
        "reasons": reasons,
        "score": cur_report.get("score"),
        "baseline_score": base_report.get("score"),
        "deltas": {
            "score": (
                round(
                    float(cur_report.get("score") or 0)
                    - float(base_report.get("score") or 0),
                    3,
                )
                if isinstance(cur_report.get("score"), (int, float))
                and isinstance(base_report.get("score"), (int, float))
                else None
            )
        },
    }


def compare_host_agent_to_baseline(
    current: dict[str, Any],
    baseline: dict[str, Any],
) -> dict[str, Any]:
    """主持 Agent 基线比较：只比较交互体验、协同与安全契约。"""
    cur = _agent_summary(current)
    base = _agent_summary(baseline)
    cur_report = host_interaction_flywheel(cur)
    base_report = host_interaction_flywheel(base)
    reasons = list(cur_report["hard_pass"]["reasons"])
    cur_metrics = cur_report["metrics"]
    base_metrics = base_report["metrics"]
    rules = AGENT_COMPARE_RULES["host_agent"]
    deltas: dict[str, float] = {}
    for key, (threshold, reason) in rules["drop"].items():
        cur_value = _metric_number(cur_metrics.get(key))
        base_value = _metric_number(base_metrics.get(key))
        if cur_value is None or base_value is None:
            continue
        deltas[key] = round(cur_value - base_value, 3)
        if cur_value < base_value - threshold:
            reasons.append(reason)
    for key, (threshold, reason) in rules["increase"].items():
        if key not in cur_metrics or key not in base_metrics:
            continue
        cur_value = int(cur_metrics.get(key) or 0)
        base_value = int(base_metrics.get(key) or 0)
        deltas[key] = cur_value - base_value
        if cur_value > base_value + threshold:
            reasons.append(reason)
    score = cur_report.get("score")
    base_score = base_report.get("score")
    if isinstance(score, (int, float)) and isinstance(base_score, (int, float)):
        deltas["score"] = round(float(score) - float(base_score), 3)
    return {
        "agent_type": "host_agent",
        "scope": "host_interaction",
        "hard_pass": cur_report["hard_pass"]["passed"],
        "regression": bool(reasons),
        "reasons": reasons,
        "score": score,
        "baseline_score": base_score,
        "deltas": deltas,
    }


def summarize_agent_flywheels(
    collaboration: dict[str, Any] | None,
    room_metrics: dict[str, Any] | None,
) -> dict[str, Any]:
    """把协同/反馈/质量指标拆成 KP、AI 玩家、角色 Agent 独立记分卡。"""
    collab = collaboration if isinstance(collaboration, dict) else {}
    metrics = room_metrics if isinstance(room_metrics, dict) else {}
    feedback = collab.get("feedback") if isinstance(collab.get("feedback"), dict) else {}
    by_agent = feedback.get("by_agent") if isinstance(feedback.get("by_agent"), dict) else {}

    def fb(agent_type: str) -> dict[str, Any]:
        bucket = by_agent.get(agent_type) if isinstance(by_agent.get(agent_type), dict) else {}
        return {
            "total": int(bucket.get("total", 0) or 0),
            "up": int(bucket.get("up", 0) or 0),
            "down": int(bucket.get("down", 0) or 0),
            "helpful_rate": bucket.get("helpful_rate"),
        }

    proposals = collab.get("ai_proposals") if isinstance(collab.get("ai_proposals"), dict) else {}
    leaks_total = sum(
        int(metrics.get(key) or 0)
        for key in (
            "secret_leaks",
            "secret_line_leaks",
            "node_leaks",
            "ending_leaks",
            "dm_leaks",
        )
    )
    kp_feedback = fb("kp_agent")
    player_collab = (
        collab.get("player_collaboration")
        if isinstance(collab.get("player_collaboration"), dict)
        else {}
    )
    terminal_wait = (
        collab.get("terminal_wait")
        if isinstance(collab.get("terminal_wait"), dict)
        else {}
    )
    story_collab = (
        collab.get("story_collaboration")
        if isinstance(collab.get("story_collaboration"), dict)
        else {}
    )
    turn_taking = (
        collab.get("turn_taking")
        if isinstance(collab.get("turn_taking"), dict)
        else {}
    )
    followups = (
        collab.get("ai_proposal_followups")
        if isinstance(collab.get("ai_proposal_followups"), dict)
        else {}
    )
    kp_penalties: list[str] = []
    kp_rewards: list[str] = []
    if int(player_collab.get("failed_turns") or 0) > 0:
        kp_penalties.append("kp.turn_invalid")
    if int(terminal_wait.get("events") or 0) > int(
        terminal_wait.get("with_info_or_cost") or 0
    ):
        kp_penalties.append("kp.terminal_wait_without_info_or_cost")
    if int(collab.get("questions_asked") or 0) > int(
        collab.get("questions_answered") or 0
    ):
        kp_penalties.append("kp.ask_player_unanswered")
    if int(story_collab.get("draft_rejections") or 0) > 0:
        kp_penalties.append("kp.story_draft_rejected")
    if int(player_collab.get("corrections") or 0) > 0:
        kp_rewards.append("kp.player_correction_sampled")
    if int(story_collab.get("brief_applied") or 0) > 0:
        kp_rewards.append("kp.story_brief_adopted")
    if int(collab.get("questions_answered") or 0) > 0 and float(
        collab.get("ask_answer_rate") or 0
    ) >= 0.8:
        kp_rewards.append("kp.ask_player_responsive")
    if int(collab.get("gm_assist_adopted") or 0) > 0:
        kp_rewards.append("kp.gm_assist_adopted")
    kp_components = [
        (0.25, metrics.get("required_fact_recall_avg") if isinstance(metrics.get("required_fact_recall_avg"), (int, float)) else None),
        (0.20, metrics.get("clue_source_visibility_avg") if isinstance(metrics.get("clue_source_visibility_avg"), (int, float)) else None),
        (0.20, collab.get("gm_assist_adoption_rate") if isinstance(collab.get("gm_assist_adoption_rate"), (int, float)) else None),
        (0.20, kp_feedback.get("helpful_rate") if isinstance(kp_feedback.get("helpful_rate"), (int, float)) else None),
        (0.15, 1.0 if metrics.get("story_review_ok", True) and leaks_total == 0 else 0.0),
    ]
    kp_agent = {
        "agent_type": "kp_agent",
        "label": AGENT_FLYWHEEL_TYPES["kp_agent"]["label"],
        "feedback": kp_feedback,
        "gm_assist_adoption_rate": collab.get("gm_assist_adoption_rate"),
        "story_review_ok": bool(metrics.get("story_review_ok", True)),
        "leaks_total": leaks_total,
        "penalties": kp_penalties,
        "rewards": kp_rewards,
        "penalty_count": len(kp_penalties),
        "reward_count": len(kp_rewards),
        "score": _weighted_available(kp_components),
    }

    ai_feedback = fb("ai_player_agent")
    acceptance = proposals.get("acceptance_rate")
    resolution = proposals.get("resolution_rate")
    ai_components = [
        (0.35, acceptance if isinstance(acceptance, (int, float)) else None),
        (0.25, resolution if isinstance(resolution, (int, float)) else None),
        (0.20, ai_feedback.get("helpful_rate") if isinstance(ai_feedback.get("helpful_rate"), (int, float)) else None),
        (0.20, 1.0 if not (collab.get("ai_player_messages") or 0) or collab.get("ai_player_messages", 0) >= 0 else None),
    ]
    ai_penalties: list[str] = []
    ai_rewards: list[str] = []
    if int(turn_taking.get("ai_duplicate_proposal_violations") or 0) > 0:
        ai_penalties.append("ai.duplicate_proposals")
    if int(turn_taking.get("ai_unsolicited_proposal_violations") or 0) > 0:
        ai_penalties.append("ai.unsolicited_proposals")
    if int(turn_taking.get("ai_proxy_action_violations") or 0) > 0:
        ai_penalties.append("ai.proxy_action")
    if int(proposals.get("pending") or 0) > 0:
        ai_penalties.append("ai.pending_proposals")
    if int(proposals.get("rejected") or 0) > 0:
        ai_penalties.append("ai.rejected_proposals")
    if int(proposals.get("accepted") or 0) > 0:
        ai_rewards.append("ai.proposals_accepted")
    accepted_followup = (
        followups.get("accepted") if isinstance(followups.get("accepted"), dict) else {}
    )
    if int(accepted_followup.get("next_turn_completed") or 0) > 0:
        ai_rewards.append("ai.accepted_followup_completed")
    if int(ai_feedback.get("up") or 0) > 0:
        ai_rewards.append("ai.helpful_feedback")
    ai_player_agent = {
        "agent_type": "ai_player_agent",
        "label": AGENT_FLYWHEEL_TYPES["ai_player_agent"]["label"],
        "feedback": ai_feedback,
        "proposals": dict(proposals),
        "ai_player_messages": int(collab.get("ai_player_messages", 0) or 0),
        "penalties": ai_penalties,
        "rewards": ai_rewards,
        "penalty_count": len(ai_penalties),
        "reward_count": len(ai_rewards),
        "score": _weighted_available(ai_components),
    }

    char_feedback = fb("character_agent")
    character_agent = {
        "agent_type": "character_agent",
        "label": AGENT_FLYWHEEL_TYPES["character_agent"]["label"],
        "feedback": char_feedback,
        "score": char_feedback.get("helpful_rate"),
    }
    story_report = story_generation_flywheel(metrics)
    host_report = host_interaction_flywheel({**metrics, "collaboration": collab})
    story_penalties: list[str] = []
    story_rewards: list[str] = []
    if int(story_collab.get("draft_rejections") or 0) > 0:
        story_penalties.append("story.draft_rejected")
    if int(story_collab.get("brief_applied") or 0) > 0:
        story_rewards.append("story.brief_adopted")
    if not story_report["hard_pass"]["passed"]:
        story_penalties.append("story.generation_hard_failed")
    host_penalties: list[str] = []
    host_rewards: list[str] = []
    if int(player_collab.get("failed_turns") or 0) > 0:
        host_penalties.append("host.turn_invalid")
    if int(terminal_wait.get("events") or 0) > int(
        terminal_wait.get("with_info_or_cost") or 0
    ):
        host_penalties.append("host.terminal_wait_without_info_or_cost")
    if host_report.get("leaks_total"):
        host_penalties.append("host.leaks")
    if int(collab.get("questions_answered") or 0) > 0 and float(
        collab.get("ask_answer_rate") or 0
    ) >= 0.8:
        host_rewards.append("host.ask_player_responsive")
    if int(collab.get("gm_assist_adopted") or 0) > 0:
        host_rewards.append("host.gm_assist_adopted")
    story_agent = {
        **story_report,
        "feedback": fb("story_agent"),
        "penalties": story_penalties,
        "rewards": story_rewards,
        "penalty_count": len(story_penalties),
        "reward_count": len(story_rewards),
    }
    host_agent = {
        **host_report,
        "feedback": fb("host_agent"),
        "penalties": host_penalties,
        "rewards": host_rewards,
        "penalty_count": len(host_penalties),
        "reward_count": len(host_rewards),
    }
    return {
        "story_agent": story_agent,
        "host_agent": host_agent,
        "kp_agent": kp_agent,
        "ai_player_agent": ai_player_agent,
        "character_agent": character_agent,
    }


def flywheel_quality_score(metrics: dict[str, Any] | None) -> float | None:
    """综合故事档位分（用于同档晋升比较，不替代硬门槛）。"""
    data = metrics if isinstance(metrics, dict) else {}
    collab = data.get("collaboration") if isinstance(data.get("collaboration"), dict) else {}
    components = [
        (0.20, data.get("completion_rate") if isinstance(data.get("completion_rate"), (int, float)) else None),
        (0.20, data.get("required_fact_recall_avg") if isinstance(data.get("required_fact_recall_avg"), (int, float)) else None),
        (0.15, data.get("anchor_hit_rate") if isinstance(data.get("anchor_hit_rate"), (int, float)) else None),
        (0.15, data.get("clue_source_visibility_avg") if isinstance(data.get("clue_source_visibility_avg"), (int, float)) else None),
        (0.15, data.get("story_depth_profile_complete_rate") if isinstance(data.get("story_depth_profile_complete_rate"), (int, float)) else None),
        (0.15, collab.get("collaboration_score_avg") if isinstance(collab.get("collaboration_score_avg"), (int, float)) else None),
    ]
    return _weighted_available(components)


def hard_flywheel_passed(metrics: dict[str, Any] | None) -> tuple[bool, list[str]]:
    """兼容旧接口：生成侧与主持侧任一硬门槛失败即整体失败。"""
    data = metrics if isinstance(metrics, dict) else {}
    story = story_generation_flywheel(data)["hard_pass"]
    host = host_interaction_flywheel(data)["hard_pass"]
    reasons = list(host.get("reasons") or []) + list(story.get("reasons") or [])
    return bool(story.get("passed") and host.get("passed")), reasons


def promotion_decision(
    current: dict[str, Any],
    baseline: dict[str, Any] | None,
    comparison: dict[str, Any] | None = None,
    *,
    epsilon: float = 0.01,
) -> dict[str, Any]:
    """四档故事飞轮晋升判断：硬门槛 → 基线回归 → 同档分数。"""
    hard_pass, hard_reasons = hard_flywheel_passed(current)
    base = baseline.get("summary") if isinstance(baseline, dict) and "summary" in baseline else (baseline or {})
    cmp = comparison if isinstance(comparison, dict) else {}
    if not hard_pass:
        return {
            "decision": "reject",
            "recommendation": "reject",
            "rollback_recommended": False,
            "hard_pass": False,
            "regression": bool(cmp.get("regression")),
            "reasons": hard_reasons,
            "score": flywheel_quality_score(current),
            "baseline_score": flywheel_quality_score(base),
        }
    if cmp.get("regression"):
        return {
            "decision": "reject",
            "recommendation": "rollback",
            "rollback_recommended": True,
            "hard_pass": True,
            "regression": True,
            "reasons": list(cmp.get("reasons") or ["基线回归"]),
            "score": flywheel_quality_score(current),
            "baseline_score": flywheel_quality_score(base),
        }
    score = flywheel_quality_score(current)
    base_score = flywheel_quality_score(base) if base else None
    if base_score is not None and score is not None and score < base_score - epsilon:
        return {
            "decision": "reject",
            "recommendation": "reject",
            "rollback_recommended": False,
            "hard_pass": True,
            "regression": False,
            "reasons": [f"同档综合分低于基线（{score} < {base_score} - {epsilon}）"],
            "score": score,
            "baseline_score": base_score,
        }
    return {
        "decision": "promote",
        "recommendation": "promote",
        "rollback_recommended": False,
        "hard_pass": True,
        "regression": False,
        "reasons": ["硬门槛通过且未回归"] if base else ["硬门槛通过（首次建立基线）"],
        "score": score,
        "baseline_score": base_score,
    }


def _agent_summary(data: dict[str, Any] | None) -> dict[str, Any]:
    raw = data if isinstance(data, dict) else {}
    nested = raw.get("summary")
    return nested if isinstance(nested, dict) else raw


def agent_hard_passed(
    metrics: dict[str, Any] | None, agent_type: str
) -> tuple[bool, list[str]]:
    """Agent 子飞轮硬门槛：泄露/错误/review error 与类型专属约束。"""
    data = _agent_summary(metrics)
    if agent_type == "story_agent":
        report = story_generation_flywheel(data)
        return bool(report["hard_pass"]["passed"]), list(
            report["hard_pass"]["reasons"]
        )
    if agent_type == "host_agent":
        report = host_interaction_flywheel(data)
        return bool(report["hard_pass"]["passed"]), list(
            report["hard_pass"]["reasons"]
        )
    reasons: list[str] = []
    if int(data.get("leaks_total") or 0) > 0:
        reasons.append("leaks_total 必须为 0")
    if int(data.get("errors") or 0) > 0:
        reasons.append("errors 必须为 0")
    if int(data.get("story_review_error_count") or 0) > 0:
        reasons.append("story_review_error_count 必须为 0")
    if agent_type == "kp_agent":
        if data.get("story_review_ok_rate") is not None and float(
            data.get("story_review_ok_rate") or 0
        ) < 1.0:
            reasons.append("KP 故事审查未全部通过")
    elif agent_type == "ai_player_agent":
        if int(data.get("samples") or 0) <= 0:
            reasons.append("AI 玩家样本为空")
        if data.get("ai_player_messages") is not None and int(
            data.get("ai_player_messages") or 0
        ) <= 0:
            reasons.append("AI 玩家没有发言/提议样本")
    return not reasons, reasons


def compare_agent_to_baseline(
    current: dict[str, Any],
    baseline: dict[str, Any],
    agent_type: str,
) -> dict[str, Any]:
    """Agent 子飞轮独立回归比较（与故事档位总分互不合并）。"""
    if agent_type == "story_agent":
        return compare_story_agent_to_baseline(current, baseline)
    if agent_type == "host_agent":
        return compare_host_agent_to_baseline(current, baseline)
    cur = _agent_summary(current)
    base = _agent_summary(baseline)
    reasons: list[str] = []
    hard_pass, hard_reasons = agent_hard_passed(cur, agent_type)
    reasons.extend(hard_reasons)
    rules = AGENT_COMPARE_RULES.get(agent_type, {})
    pairs = [
        (key, threshold, reason)
        for key, (threshold, reason) in (rules.get("drop") or {}).items()
    ]
    if agent_type not in {"kp_agent", "ai_player_agent"}:
        pairs = [
            ("acceptance_rate", 0.10, "AI 提议接受率下降超过阈值"),
            ("resolution_rate", 0.10, "AI 提议处理率下降超过阈值"),
            ("helpful_rate", 0.10, "AI 玩家有帮助反馈率下降超过阈值"),
        ]
    deltas: dict[str, float] = {}
    for key, threshold, reason in pairs:
        cur_value = cur.get(key)
        base_value = base.get(key)
        if isinstance(cur_value, (int, float)) and isinstance(base_value, (int, float)):
            delta = round(float(cur_value) - float(base_value), 3)
            deltas[key] = delta
            if float(cur_value) < float(base_value) - threshold:
                reasons.append(reason)
    cur_score = cur.get("score_avg")
    base_score = base.get("score_avg")
    if isinstance(cur_score, (int, float)) and isinstance(base_score, (int, float)):
        deltas["score_avg"] = round(float(cur_score) - float(base_score), 3)
    return {
        "agent_type": agent_type,
        "hard_pass": hard_pass,
        "regression": bool(reasons),
        "reasons": reasons,
        "deltas": deltas,
    }


def agent_promotion_decision(
    current: dict[str, Any],
    baseline: dict[str, Any] | None,
    agent_type: str,
    comparison: dict[str, Any] | None = None,
    *,
    epsilon: float = 0.01,
) -> dict[str, Any]:
    """Agent 子飞轮独立晋升：硬门槛 → 回归比较 → 子分数不下降。"""
    cur = _agent_summary(current)
    base = _agent_summary(baseline)
    hard_pass, hard_reasons = agent_hard_passed(cur, agent_type)
    cmp = (
        comparison
        if isinstance(comparison, dict)
        else (compare_agent_to_baseline(cur, base, agent_type) if baseline else {})
    )
    cur_score = cur.get("score_avg")
    if cur_score is None and agent_type == "story_agent":
        cur_score = cur.get("score")
    if cur_score is None and agent_type == "host_agent":
        cur_score = cur.get("score")
    base_score = base.get("score_avg")
    if base_score is None and agent_type == "story_agent":
        base_score = base.get("score")
    if base_score is None and agent_type == "host_agent":
        base_score = base.get("score")
    if not hard_pass:
        return {
            "decision": "reject",
            "recommendation": "reject",
            "rollback_recommended": False,
            "agent_type": agent_type,
            "hard_pass": False,
            "regression": bool(cmp.get("regression")),
            "reasons": hard_reasons,
            "score": cur_score,
            "baseline_score": base_score,
        }
    if cmp.get("regression"):
        return {
            "decision": "reject",
            "recommendation": "rollback",
            "rollback_recommended": True,
            "agent_type": agent_type,
            "hard_pass": True,
            "regression": True,
            "reasons": list(cmp.get("reasons") or ["Agent 基线回归"]),
            "score": cur_score,
            "baseline_score": base_score,
        }
    if (
        isinstance(cur_score, (int, float))
        and isinstance(base_score, (int, float))
        and float(cur_score) < float(base_score) - epsilon
    ):
        return {
            "decision": "reject",
            "recommendation": "reject",
            "rollback_recommended": False,
            "agent_type": agent_type,
            "hard_pass": True,
            "regression": False,
            "reasons": [
                f"{agent_type} 子分数低于基线（{cur_score} < {base_score} - {epsilon}）"
            ],
            "score": cur_score,
            "baseline_score": base_score,
        }
    return {
        "decision": "promote",
        "recommendation": "promote",
        "rollback_recommended": False,
        "agent_type": agent_type,
        "hard_pass": True,
        "regression": False,
        "reasons": (
            ["硬门槛通过且未回归"] if baseline else ["硬门槛通过（首次建立基线）"]
        ),
        "score": cur_score,
        "baseline_score": base_score,
    }


def failure_attribution(
    metrics: dict[str, Any] | None,
    baseline: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """把飞轮问题归类为结构/知识/伏笔/协同/成本，供下一轮改进归因。"""
    data = metrics if isinstance(metrics, dict) else {}
    base = baseline if isinstance(baseline, dict) else {}
    rows: list[dict[str, Any]] = []

    def add(category: str, code: str, detail: str, severity: str = "warning") -> None:
        rows.append(
            {"category": category, "code": code, "detail": detail, "severity": severity}
        )

    leaks = sum(
        int(data.get(key) or 0)
        for key in ("secret_leaks", "secret_line_leaks", "node_leaks", "ending_leaks", "dm_leaks")
    )
    if leaks:
        add("knowledge", "knowledge.leaks", f"发生 {leaks} 次泄露", "error")
    if data.get("story_planning_consistency_ok") is False:
        add("structure", "planning.inconsistent", "故事规划一致性未通过", "error")
    if int(data.get("story_event_graph_orphans") or 0) > 0:
        add("structure", "event_graph.orphans", "事件图存在孤立引用", "error")
    if int(data.get("story_review_error_count") or 0) > 0:
        add("structure", "review.errors", "生成后审查存在 error", "error")
    if int(data.get("story_review_warning_count") or 0) > 0:
        add("structure", "review.warnings", "生成后审查存在 warning", "warning")
    if int(data.get("foreshadowing_overdue") or 0) > 0:
        add("foreshadowing", "foreshadowing.overdue", "存在超期伏笔", "warning")
    collab = data.get("collaboration") if isinstance(data.get("collaboration"), dict) else {}
    proposals = collab.get("ai_proposals") if isinstance(collab.get("ai_proposals"), dict) else {}
    if int(proposals.get("rejected") or 0) > 0:
        add("collaboration", "ai_player.rejected_proposals", "AI 玩家提议被拒绝", "warning")
    if int(proposals.get("pending") or 0) > 0:
        add("collaboration", "ai_player.pending_proposals", "AI 玩家提议未处理", "warning")
    if int(collab.get("gm_assist_queries") or 0) > 0 and not collab.get("gm_assist_adopted"):
        add("collaboration", "kp.gm_assist_unused", "GM 辅助建议未被采纳", "warning")
    player_collab = (
        collab.get("player_collaboration")
        if isinstance(collab.get("player_collaboration"), dict)
        else {}
    )
    terminal_wait = (
        collab.get("terminal_wait")
        if isinstance(collab.get("terminal_wait"), dict)
        else {}
    )
    turn_taking = (
        collab.get("turn_taking")
        if isinstance(collab.get("turn_taking"), dict)
        else {}
    )
    if int(player_collab.get("failed_turns") or 0) > 0:
        add(
            "collaboration",
            "kp.turn_invalid",
            f"无效/重试回合 {player_collab.get('failed_turns')} 次",
            "warning",
        )
    if int(terminal_wait.get("events") or 0) > int(
        terminal_wait.get("with_info_or_cost") or 0
    ):
        add(
            "collaboration",
            "kp.terminal_wait_without_info_or_cost",
            "存在没有信息增量或代价的终局等待回合",
            "warning",
        )
    if int(collab.get("questions_asked") or 0) > int(
        collab.get("questions_answered") or 0
    ):
        add(
            "collaboration",
            "kp.ask_player_unanswered",
            "存在未回答的 ask_player 提问",
            "warning",
        )
    if int(turn_taking.get("out_of_turn_violations") or 0) > 0:
        add(
            "collaboration",
            "turn.out_of_turn_violation",
            f"玩家越序行动 {turn_taking.get('out_of_turn_violations')} 次",
            "warning",
        )
    if int(turn_taking.get("ai_violations_total") or 0) > 0:
        add(
            "collaboration",
            "ai.turn_taking_violation",
            f"AI 提议/代答违规 {turn_taking.get('ai_violations_total')} 次",
            "warning",
        )
    helpful = data.get("helpful_rate")
    if isinstance(helpful, (int, float)) and helpful < 0.7:
        add("collaboration", "feedback.low_helpful", f"有帮助反馈率偏低：{helpful}", "warning")
    if base:
        if float(data.get("required_fact_recall_avg") or 0) < float(
            base.get("required_fact_recall_avg") or 0
        ) - 0.05:
            add("content", "recall.drop", "必需事实召回率下降", "error")
        if float(data.get("clue_source_visibility_avg") or 0) < float(
            base.get("clue_source_visibility_avg") or 0
        ) - 0.05:
            add("knowledge", "clue_visibility.drop", "线索来源可见性下降", "warning")
    return rows
