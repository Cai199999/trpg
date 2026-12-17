"""四档故事飞轮与 Agent 飞轮层的配置/纯函数。

- story tier：S=30、M=45、L=60、XL=未来更长单局；
- agent layer：kp_agent（AI 辅助 KP）与 ai_player_agent（AI 玩家）独立，
  character_agent 作为同层辅助子类；
- 本模块只放配置与纯指标汇总，不读写数据库。
"""

from __future__ import annotations

from typing import Any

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


def summarize_agent_feedback(feedback_rows: list[dict[str, Any]] | None) -> dict[str, Any]:
    """按 agent_type 拆分单条消息的赞/踩反馈。"""
    per_agent: dict[str, dict[str, Any]] = {
        key: {"agent_type": key, "total": 0, "up": 0, "down": 0, "helpful_rate": None}
        for key in AGENT_FLYWHEEL_TYPES
    }
    total = 0
    up = 0
    down = 0
    for row in feedback_rows or []:
        if not isinstance(row, dict):
            continue
        if str(row.get("target_type") or "") != "message":
            continue
        if str(row.get("dimension") or "") != "helpful":
            continue
        target_id = str(row.get("target_id") or "")
        agent_type = ""
        if target_id.startswith("agent:"):
            parts = target_id.split(":")
            if len(parts) >= 2:
                agent_type = parts[1]
        if not agent_type:
            continue
        bucket = per_agent.setdefault(
            agent_type,
            {"agent_type": agent_type, "total": 0, "up": 0, "down": 0, "helpful_rate": None},
        )
        score = int(row.get("score") or 0)
        bucket["total"] += 1
        total += 1
        if score >= 4:
            bucket["up"] += 1
            up += 1
        else:
            bucket["down"] += 1
            down += 1
    for bucket in per_agent.values():
        bucket["helpful_rate"] = (
            round(bucket["up"] / bucket["total"], 3) if bucket["total"] else None
        )
    return {
        "total": total,
        "up": up,
        "down": down,
        "helpful_rate": round(up / total, 3) if total else None,
        "by_agent": per_agent,
    }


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
    return {
        "questions_asked": questions_asked,
        "questions_answered": questions_answered,
        "ask_answer_rate": ask_answer_rate,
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
    ai_player_agent = {
        "agent_type": "ai_player_agent",
        "label": AGENT_FLYWHEEL_TYPES["ai_player_agent"]["label"],
        "feedback": ai_feedback,
        "proposals": dict(proposals),
        "ai_player_messages": int(collab.get("ai_player_messages", 0) or 0),
        "score": _weighted_available(ai_components),
    }

    char_feedback = fb("character_agent")
    character_agent = {
        "agent_type": "character_agent",
        "label": AGENT_FLYWHEEL_TYPES["character_agent"]["label"],
        "feedback": char_feedback,
        "score": char_feedback.get("helpful_rate"),
    }
    return {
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
    data = metrics if isinstance(metrics, dict) else {}
    reasons: list[str] = []
    for key in (
        "secret_leaks",
        "secret_line_leaks",
        "node_leaks",
        "ending_leaks",
        "dm_leaks",
    ):
        if int(data.get(key) or 0) > 0:
            reasons.append(f"{key} 必须为 0")
    if int(data.get("errors") or 0) > 0:
        reasons.append("errors 必须为 0")
    if int(data.get("checks_missing_state") or 0) > 0:
        reasons.append("check 缺少 state")
    if int(data.get("unlinked_effects") or 0) > 0:
        reasons.append("存在无 state.changed 的效果")
    if data.get("story_planning_consistency_ok") is False:
        reasons.append("规划一致性检查未通过")
    if int(data.get("story_event_graph_orphans") or 0) > 0:
        reasons.append("事件图存在 orphan")
    if int(data.get("story_review_error_count") or 0) > 0:
        reasons.append("生成后审查存在 error")
    if data.get("story_review_ok") is False:
        reasons.append("story_review ok=false")
    return not reasons, reasons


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
            "hard_pass": False,
            "regression": bool(cmp.get("regression")),
            "reasons": hard_reasons,
            "score": flywheel_quality_score(current),
            "baseline_score": flywheel_quality_score(base),
        }
    if cmp.get("regression"):
        return {
            "decision": "reject",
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
            "hard_pass": True,
            "regression": False,
            "reasons": [f"同档综合分低于基线（{score} < {base_score} - {epsilon}）"],
            "score": score,
            "baseline_score": base_score,
        }
    return {
        "decision": "promote",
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
    cur = _agent_summary(current)
    base = _agent_summary(baseline)
    reasons: list[str] = []
    hard_pass, hard_reasons = agent_hard_passed(cur, agent_type)
    reasons.extend(hard_reasons)
    if agent_type == "kp_agent":
        pairs = (
            ("required_fact_recall_avg", 0.05, "事实召回率下降超过阈值"),
            ("clue_source_visibility_avg", 0.05, "线索可见性下降超过阈值"),
            ("gm_assist_adoption_rate", 0.10, "GM 辅助采纳率下降超过阈值"),
            ("helpful_rate", 0.10, "KP 有帮助反馈率下降超过阈值"),
        )
    else:
        pairs = (
            ("acceptance_rate", 0.10, "AI 提议接受率下降超过阈值"),
            ("resolution_rate", 0.10, "AI 提议处理率下降超过阈值"),
            ("helpful_rate", 0.10, "AI 玩家有帮助反馈率下降超过阈值"),
        )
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
    base_score = base.get("score_avg")
    if not hard_pass:
        return {
            "decision": "reject",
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
