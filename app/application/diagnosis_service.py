"""只读诊断器：消费 TurnSnapshot，输出可执行的结构化结论。

第一版是确定性规则诊断，不调用 LLM，也不修改对局：
- 路由：无结算、重复行动、服务端兜底比例；
- 引导：同一节点提示次数、是否耗尽；
- RAG：该调查/社交的回合是否没有召回；
- 一致性：LLM 降级、工具失败、叙事护栏命中；
- 图结构：不可达节点、环、无结局。

后续可以在同一份快照上接入 LLM 诊断 Agent；本模块保持纯函数，便于回归。
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from app.application.intent_classifier import normalize_intent_label
from app.config import settings

_ACTION_ENTRIES = {"action", "repeated_action"}
_ENTRY_LABELS = {"session_start", "action", "repeated_action", "question_answer"}
_RAG_INTENTS = {"investigate", "social", "skill"}

_SEVERITY_ORDER = {"critical": 0, "warning": 1, "info": 2}


def _entry_kind(payload: dict[str, Any]) -> str:
    """兼容 schema v1：旧快照把入口类型写在 intent_label 里。"""
    entry = str(payload.get("entry_kind") or "")
    if entry:
        return entry
    label = str(payload.get("intent_label") or "")
    return label if label in _ENTRY_LABELS else "action"


def _finding(
    code: str,
    severity: str,
    message: str,
    *,
    turn_ids: list[str] | None = None,
    evidence: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "code": code,
        "severity": severity,
        "message": message,
        "turn_ids": list(dict.fromkeys(turn_ids or []))[:20],
        "evidence": evidence or {},
    }


def _latest_graph(payloads: list[dict[str, Any]]) -> dict[str, Any]:
    for payload in reversed(payloads):
        graph = payload.get("ending_reachability_check")
        if isinstance(graph, dict) and graph:
            return graph
    return {}


def diagnose_snapshots(
    snapshots: list[dict[str, Any]],
    *,
    room_id: int | None = None,
    ruleset_mode: str = "",
    guide_threshold: int = 3,
    events: list[dict[str, Any]] | None = None,
    room_state: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """把快照列表压成一份只读诊断报告；空列表返回 ok + 空指标。"""
    payloads = [item.get("payload") or {} for item in snapshots]
    payloads = [payload for payload in payloads if isinstance(payload, dict)]

    entry_counts: Counter[str] = Counter()
    intent_counts: Counter[str] = Counter()
    intent_sources: Counter[str] = Counter()
    intent_pre_sources: Counter[str] = Counter()
    intent_pre_used = 0
    intent_pre_latency_ms = 0.0
    intent_pre_tokens = 0
    intent_cache_sources: Counter[str] = Counter()
    intent_cache_used = 0
    intent_cache_turns = 0
    intent_tokens: Counter[str] = Counter()
    intent_tool_failures: Counter[str] = Counter()
    intent_productive: Counter[str] = Counter()
    routing_counts: Counter[str] = Counter()

    no_resolution: list[str] = []
    repeated: list[str] = []
    fallback: list[str] = []
    tool_failures: list[str] = []
    flagged: list[str] = []
    rag_empty: list[str] = []
    guide_stuck: list[str] = []
    auto_resolution = 0
    llm_resolution = 0
    replan_reasons: Counter[str] = Counter()
    replan_modes: Counter[str] = Counter()
    keeper_failure_turns = 0
    keeper_failure_costs = 0
    npc_talks = 0
    npc_refusals = 0
    npc_trust_total = 0
    npc_trust_samples = 0
    max_guide_attempt = 0
    latest_turn_id = ""
    rag_hit_turns = 0
    rag_covered_turns = 0
    rag_fallback_turns = 0
    required_fact_recalls: list[float] = []
    required_fact_missing = 0
    validation_blocked: list[str] = []
    validation_codes: Counter[str] = Counter()
    keyframe_codes: Counter[str] = Counter()
    keyframe_turns: list[str] = []
    ledger_codes: Counter[str] = Counter()
    ledger_turn_ids: dict[str, list[str]] = {}
    signal_codes: Counter[str] = Counter()
    signal_turn_ids: dict[str, list[str]] = {}
    llm_calls = 0
    prompt_tokens = 0
    completion_tokens = 0
    total_tokens = 0
    progress_counts: Counter[str] = Counter()
    productive_no_resolution = 0
    stalled_no_resolution = 0
    fallback_no_resolution = 0
    reached_ending = False

    for payload in payloads:
        entry = _entry_kind(payload)
        entry_counts[entry] += 1
        intent_label = normalize_intent_label(payload.get("intent_label"))
        intent_counts[intent_label] += 1
        intent_sources[str(payload.get("intent_source") or "unknown")] += 1
        turn_id = str(payload.get("turn_id") or "")
        latest_turn_id = turn_id or latest_turn_id
        extra = payload.get("extra") or {}
        pre = extra.get("intent_pre") or {}
        if isinstance(pre, dict) and pre:
            intent_pre_sources[str(pre.get("source") or "unknown")] += 1
            if pre.get("used"):
                intent_pre_used += 1
            intent_pre_latency_ms += float(pre.get("latency_ms") or 0.0)
            intent_pre_tokens += int(pre.get("total_tokens") or 0)
        cache = extra.get("intent_cache") or {}
        if isinstance(cache, dict) and cache:
            intent_cache_turns += 1
            intent_cache_sources[str(cache.get("source") or "unknown")] += 1
            if cache.get("used"):
                intent_cache_used += 1
        usage = extra.get("usage") or {}
        if isinstance(usage, dict):
            llm_calls += int(usage.get("calls") or 0)
            prompt_tokens += int(usage.get("prompt_tokens") or 0)
            completion_tokens += int(usage.get("completion_tokens") or 0)
            total_tokens += int(usage.get("total_tokens") or 0)
            intent_tokens[intent_label] += int(usage.get("total_tokens") or 0)
        for call in payload.get("tool_calls") or []:
            if isinstance(call, dict) and call.get("ok") is False:
                intent_tool_failures[intent_label] += 1

        # 新快照把进度写在 extra.progress；兼容旧快照的顶层字段。
        progress = payload.get("progress") or extra.get("progress") or {}
        progress_status = str(progress.get("status") or "")
        if progress_status:
            progress_counts[progress_status] += 1
            if progress_status in {"node", "ending"}:
                intent_productive[intent_label] += 1

        routing = payload.get("routing_decision") or {}
        source = str(
            routing.get("source") or payload.get("routing_reason") or "unknown"
        )
        routing_counts[source] += 1
        if source == "llm":
            llm_resolution += 1
        elif source == "auto":
            auto_resolution += 1
        # 结局可能挂在当前节点上而不改变 current_node，进度或路由任一处命中即算。
        if progress_status == "ending" or routing.get("ending_id"):
            reached_ending = True

        if entry in _ACTION_ENTRIES:
            if source == "no_resolution":
                if entry != "repeated_action":
                    no_resolution.append(turn_id)
                    if progress_status in {"clue", "npc", "check", "cost"}:
                        productive_no_resolution += 1
                    elif progress_status == "fallback":
                        fallback_no_resolution += 1
                    elif progress_status in {"flavor", "repeat"}:
                        stalled_no_resolution += 1
            if entry == "repeated_action":
                repeated.append(turn_id)
            if payload.get("replan_triggered"):
                replan_reasons[str(payload.get("replan_reason") or "unknown")] += 1
                replan_mode = str(
                    payload.get("replan_mode")
                    or routing.get("replan_mode")
                    or ((payload.get("extra") or {}).get("replan") or {}).get("mode")
                    or "legacy"
                )
                replan_modes[replan_mode] += 1

        keeper = payload.get("keeper") or {}
        if isinstance(keeper, dict) and keeper.get("contract"):
            check_state = str(
                payload.get("check_state") or extra.get("check_state") or ""
            )
            # 只有“失败且推进/结束节点”才要求失败代价；
            # 信息性失败（听不清、看不清）不推进节点，不应拉低比例。
            advanced = bool(payload.get("key_node_advanced")) or bool(
                routing.get("next") or routing.get("ending_id")
            )
            if check_state in {"failure", "critical_failure"} and advanced:
                keeper_failure_turns += 1
                if keeper.get("failure_consequence"):
                    keeper_failure_costs += 1
        if extra.get("fallback"):
            fallback.append(turn_id)
        for call in payload.get("tool_calls") or []:
            if not isinstance(call, dict):
                continue
            if call.get("ok") is False:
                tool_failures.append(
                    f"{call.get('tool') or 'unknown'}:{call.get('error') or ''}"
                )
            if call.get("tool") == "npc_talk" and call.get("ok"):
                result = call.get("result")
                if isinstance(result, dict):
                    npc_talks += 1
                    if result.get("refused"):
                        npc_refusals += 1
                    trust_after = result.get("trust_after")
                    if isinstance(trust_after, int):
                        npc_trust_total += trust_after
                        npc_trust_samples += 1
        issues = extra.get("guard_issues") or []
        if issues:
            flagged.append(turn_id)

        recall = payload.get("required_fact_recall")
        if isinstance(recall, (int, float)):
            required_fact_recalls.append(float(recall))
        missing_facts = payload.get("missing_required_facts")
        if isinstance(missing_facts, list):
            required_fact_missing += len(missing_facts)

        validation = payload.get("narration_validation") or {}
        if validation.get("blocked"):
            validation_blocked.append(turn_id)
        for issue in validation.get("issues") or []:
            if isinstance(issue, dict):
                validation_codes[str(issue.get("code") or "narration.validation")] += 1
        semantic = validation.get("semantic") or {}
        for issue in semantic.get("issues") or []:
            if isinstance(issue, dict):
                validation_codes[
                    str(issue.get("code") or "semantic.contradiction")
                ] += 1
        keyframe = payload.get("narrative_keyframe") or {}
        if isinstance(keyframe, dict):
            violations = keyframe.get("violations") or []
            if violations:
                keyframe_turns.append(turn_id)
            for issue in violations:
                if isinstance(issue, dict):
                    keyframe_codes[
                        str(issue.get("code") or "keyframe.violation")
                    ] += 1
        for issue in payload.get("ledger_audit") or []:
            if not isinstance(issue, dict):
                continue
            code = str(issue.get("code") or "ledger.audit")
            ledger_codes[code] += 1
            if turn_id:
                ledger_turn_ids.setdefault(code, []).append(turn_id)
        signal_state = payload.get("narrative_signals") or {}
        if isinstance(signal_state, dict):
            for issue in signal_state.get("deviations") or []:
                if not isinstance(issue, dict):
                    continue
                code = str(issue.get("code") or "arc.deviation")
                signal_codes[code] += 1
                if turn_id:
                    signal_turn_ids.setdefault(code, []).append(turn_id)

        guide = extra.get("guide") or {}
        attempt = int(
            payload.get("guide_attempt_count") or guide.get("attempt_count") or 0
        )
        max_guide_attempt = max(max_guide_attempt, attempt)
        if attempt >= guide_threshold or guide.get("exhausted"):
            guide_stuck.append(turn_id)

        if (
            entry in _ACTION_ENTRIES
            and str(payload.get("intent_label") or "") in _RAG_INTENTS
        ):
            rag_items = payload.get("rag_recalled_items") or []
            rag_raw = payload.get("rag_hit_count")
            if rag_raw is None:
                # 旧快照没有 raw_count：把被最近消息覆盖的项也算作命中。
                rag_raw = len(rag_items) + int(payload.get("rag_deduped") or 0)
            if int(rag_raw) > 0:
                rag_hit_turns += 1
                if int(payload.get("rag_deduped") or 0) > 0:
                    rag_covered_turns += 1
            else:
                rag_empty.append(turn_id)
        if entry in _ACTION_ENTRIES and payload.get("rag_fallback"):
            rag_fallback_turns += 1

    graph = _latest_graph(payloads)
    findings: list[dict[str, Any]] = []

    if fallback:
        findings.append(
            _finding(
                "llm.fallback",
                "warning",
                f"{len(fallback)} 个回合发生 LLM 降级，叙事由占位文本兜底。",
                turn_ids=fallback,
            )
        )
    if tool_failures:
        findings.append(
            _finding(
                "llm.tool_failure",
                "warning",
                f"{len(tool_failures)} 次工具调用失败，规则结果可能缺失。",
                evidence={"failures": tool_failures[:10]},
            )
        )
    if flagged:
        findings.append(
            _finding(
                "llm.narration_flagged",
                "warning",
                f"{len(flagged)} 个回合的叙事被护栏标记（可能泄露或越界）。",
                turn_ids=flagged,
            )
        )
    if validation_blocked:
        findings.append(
            _finding(
                "narration.validation_blocked",
                "warning",
                f"{len(validation_blocked)} 个回合的叙事与已确立状态矛盾，已被安全文本拦截。",
                turn_ids=validation_blocked,
                evidence={"codes": dict(validation_codes)},
            )
        )
    if keyframe_codes:
        findings.append(
            _finding(
                "keyframe.violation",
                "warning",
                f"{len(set(keyframe_turns))} 个回合出现关键帧约束告警，"
                "请检查字数/收尾/必需事实/视角边界。",
                turn_ids=keyframe_turns,
                evidence={"codes": dict(keyframe_codes)},
            )
        )
    for code, count in sorted(ledger_codes.items()):
        findings.append(
            _finding(
                code,
                "warning",
                f"台账审计告警 {code}：{count} 次（只读提示，不锁结局）。",
                turn_ids=ledger_turn_ids.get(code) or [],
                evidence={"code": code, "count": count},
            )
        )
    for code, count in sorted(signal_codes.items()):
        findings.append(
            _finding(
                code,
                "warning",
                f"叙事信号偏差 {code}：{count} 次（只提示，不强行拉回）。",
                turn_ids=signal_turn_ids.get(code) or [],
                evidence={"code": code, "count": count},
            )
        )

    action_total = entry_counts.get("action", 0)
    if len(no_resolution) >= 2:
        ratio = len(no_resolution) / max(1, action_total)
        # 没推进节点不等于空转：线索、NPC 信任、检定成功都是有效调查。
        unknown_no_resolution = max(
            0,
            len(no_resolution)
            - productive_no_resolution
            - stalled_no_resolution
            - fallback_no_resolution,
        )
        detail = (
            f"{len(no_resolution)}/{action_total} 个行动回合没有推进节点"
            f"（{ratio:.0%}）；其中 {productive_no_resolution} 个有线索/信任/检定收获，"
            f"{stalled_no_resolution} 个为氛围互动，"
            f"{fallback_no_resolution} 个为模型降级。"
        )
        findings.append(
            _finding(
                "routing.no_resolution",
                "warning" if ratio >= 0.5 and stalled_no_resolution >= 2 else "info",
                detail,
                turn_ids=no_resolution,
                evidence={
                    "ratio": round(ratio, 2),
                    "productive": productive_no_resolution,
                    "stalled": stalled_no_resolution,
                    "fallback": fallback_no_resolution,
                    "unknown": unknown_no_resolution,
                },
            )
        )
    if repeated:
        findings.append(
            _finding(
                "routing.repeated_action",
                "warning" if len(repeated) >= 3 else "info",
                f"{len(repeated)} 个重复行动被拦截；频繁重复通常意味着卡关。",
                turn_ids=repeated,
            )
        )
    if auto_resolution and auto_resolution > llm_resolution:
        findings.append(
            _finding(
                "routing.auto_resolution",
                "info",
                f"服务端兜底结算 {auto_resolution} 次，LLM 主动结算 "
                f"{llm_resolution} 次；Agent 可能漏调 resolve_node。",
                evidence={
                    "auto": auto_resolution,
                    "llm": llm_resolution,
                },
            )
        )

    if max_guide_attempt >= guide_threshold:
        findings.append(
            _finding(
                "guide.loop",
                "warning",
                f"同一节点最多提示 {max_guide_attempt} 次"
                f"（阈值 {guide_threshold}），引导可能已失效。",
                turn_ids=guide_stuck,
                evidence={"max_attempt": max_guide_attempt},
            )
        )

    if replan_modes.get("relaxed_edge"):
        findings.append(
            _finding(
                "guide.replan_cap_fallback",
                "info",
                f"{replan_modes['relaxed_edge']} 次重规划回退为放宽既有边"
                "（未物化 recovery 节点），通常表示达到节点上限或功能关闭。",
                evidence={"replan_modes": dict(replan_modes)},
            )
        )

    if npc_talks >= 3 and npc_refusals / npc_talks >= 0.8:
        findings.append(
            _finding(
                "coc.npc_dialogue_stuck",
                "info",
                f"{npc_refusals}/{npc_talks} 次 NPC 交涉被拒绝；"
                "检查社交技能、approach 选择或 NPC 信任推进方式。",
                evidence={
                    "talks": npc_talks,
                    "refusals": npc_refusals,
                },
            )
        )

    keeper_cost_ratio: float | None = None
    if keeper_failure_turns:
        keeper_cost_ratio = keeper_failure_costs / keeper_failure_turns
        if keeper_cost_ratio < 0.8:
            findings.append(
                _finding(
                    "coc.failure_without_cost",
                    "warning",
                    f"CoC 的 {keeper_failure_turns} 个失败回合中，"
                    f"只有 {keeper_failure_costs} 个结算了可见代价；"
                    "失败前进可能退化成零成本推进。",
                    evidence={
                        "failure_turns": keeper_failure_turns,
                        "failure_with_cost": keeper_failure_costs,
                        "ratio": round(keeper_cost_ratio, 2),
                    },
                )
            )

    if (
        len(rag_empty) >= 3
        and len(rag_empty) / max(1, entry_counts.get("action", 0)) >= 0.5
    ):
        findings.append(
            _finding(
                "rag.empty_retrieval",
                "info",
                f"{len(rag_empty)} 个调查/社交/技能回合没有任何 RAG 召回。",
                turn_ids=rag_empty,
            )
        )

    required_fact_recall_avg = (
        round(sum(required_fact_recalls) / len(required_fact_recalls), 3)
        if required_fact_recalls
        else None
    )
    if (
        required_fact_recall_avg is not None
        and len(required_fact_recalls) >= 3
        and required_fact_recall_avg < 0.8
    ):
        findings.append(
            _finding(
                "rag.required_fact_miss",
                "warning",
                f"必需事实平均召回率 {required_fact_recall_avg} 低于 0.8；"
                f"共缺失 {required_fact_missing} 条。",
                evidence={
                    "required_fact_recall_avg": required_fact_recall_avg,
                    "missing": required_fact_missing,
                    "samples": len(required_fact_recalls),
                },
            )
        )

    unreachable = list(graph.get("unreachable_nodes") or [])
    cycles = list(graph.get("cycles") or [])
    ending_count = int(graph.get("ending_count") or 0)
    semantic_reachable = list(graph.get("semantic_reachable_ending_ids") or [])
    semantic_blocked = list(graph.get("semantic_blocked_ending_ids") or [])
    semantic_unknown = list(graph.get("semantic_unknown_ending_ids") or [])
    # 已经抵达结局后，剩余节点不可达是正常收束，不应再报 warning。
    if unreachable and not reached_ending:
        findings.append(
            _finding(
                "graph.unreachable_nodes",
                "warning",
                f"{len(unreachable)} 个关键节点从当前位置不可达。",
                evidence={"nodes": unreachable[:20]},
            )
        )
    if cycles:
        findings.append(
            _finding(
                "graph.cycles",
                "info",
                f"故事图存在 {len(cycles)} 个环，检查是否会无限循环。",
                evidence={"cycles": cycles[:3]},
            )
        )
    if graph and ending_count == 0:
        findings.append(
            _finding(
                "graph.no_endings",
                "warning",
                "故事图没有登记任何结局，玩家可能无法收束。",
            )
        )
    if semantic_blocked and not semantic_reachable and not reached_ending:
        findings.append(
            _finding(
                "graph.no_reachable_ending",
                "critical",
                "按当前状态与剩余可探索节点，没有任何结局的条件可以满足。",
                evidence={
                    "blocked_endings": semantic_blocked[:20],
                    "unknown_endings": semantic_unknown[:20],
                },
            )
        )
    elif semantic_blocked and not reached_ending:
        findings.append(
            _finding(
                "graph.unreachable_endings",
                "warning",
                f"{len(semantic_blocked)} 个结局的条件在当前剩余资源下无法满足。",
                evidence={
                    "blocked_endings": semantic_blocked[:20],
                    "reachable_endings": semantic_reachable[:20],
                },
            )
        )

    event_list = list(events or [])
    invalid_events = [
        event for event in event_list if event.get("type") == "turn.invalid"
    ]
    if fallback or invalid_events:
        invalid_turn_ids = [
            str((event.get("payload") or {}).get("turn_id") or "")
            for event in invalid_events
        ] + list(fallback)
        findings.append(
            _finding(
                "turn.invalid",
                "warning",
                f"检测到 {len(set(filter(None, invalid_turn_ids)))} 个无效回合"
                "（模型不可用/叙事失败）；应确认未推进时钟与剧情时间。",
                turn_ids=[item for item in invalid_turn_ids if item],
                evidence={"invalid_events": len(invalid_events)},
            )
        )

    clock_events = [
        event
        for event in event_list
        if event.get("type") == "state.changed"
        and (event.get("payload") or {}).get("field") == "world_clock_min"
    ]
    clock_rollbacks: list[int] = []
    clock_jumps: list[int] = []
    clock_gaps: list[int] = []
    previous_after: int | None = None
    for event in sorted(clock_events, key=lambda item: int(item.get("seq") or 0)):
        payload = event.get("payload") or {}
        before = payload.get("before")
        after = payload.get("after")
        if after is None:
            continue
        after_i = int(after)
        before_i = int(before) if before is not None else None
        if before_i is not None:
            if after_i < before_i:
                clock_rollbacks.append(int(event.get("seq") or 0))
            if after_i - before_i > 5:
                clock_jumps.append(int(event.get("seq") or 0))
            if previous_after is not None and before_i != previous_after:
                clock_gaps.append(int(event.get("seq") or 0))
        previous_after = after_i
    if clock_rollbacks:
        findings.append(
            _finding(
                "clock.non_monotonic",
                "warning",
                f"世界时钟出现 {len(clock_rollbacks)} 次回退。",
                evidence={"seqs": clock_rollbacks[:20]},
            )
        )
    if clock_jumps:
        findings.append(
            _finding(
                "clock.jump",
                "warning",
                f"世界时钟出现 {len(clock_jumps)} 次跳变（单次推进超过 5 分钟）。",
                evidence={"seqs": clock_jumps[:20]},
            )
        )
    if clock_gaps:
        findings.append(
            _finding(
                "clock.discontinuity",
                "warning",
                f"世界时钟日志有 {len(clock_gaps)} 处前后值不连续。",
                evidence={"seqs": clock_gaps[:20]},
            )
        )
    if room_state is not None and room_state.get("world_clock_min") is None:
        findings.append(
            _finding(
                "clock.missing",
                "warning",
                "房间状态缺少 world_clock_min（最终值为空）。",
            )
        )

    clue_rejections = [
        event for event in event_list if event.get("type") == "clue.source_rejected"
    ]
    if clue_rejections:
        findings.append(
            _finding(
                "clue.source_mismatch",
                "warning",
                f"有 {len(clue_rejections)} 次线索来源与行动/场景不匹配被拒绝。",
                turn_ids=[
                    str((event.get("payload") or {}).get("turn_id") or "")
                    for event in clue_rejections
                ],
                evidence={
                    "clues": [
                        (event.get("payload") or {}).get("clue_id")
                        for event in clue_rejections[:20]
                    ],
                    "reasons": [
                        (event.get("payload") or {}).get("reason")
                        for event in clue_rejections[:10]
                    ],
                },
            )
        )

    findings.sort(key=lambda item: _SEVERITY_ORDER.get(item["severity"], 9))
    has_warning = any(item["severity"] == "warning" for item in findings)
    has_critical = any(item["severity"] == "critical" for item in findings)
    status = "critical" if has_critical else ("attention" if has_warning else "ok")
    estimated_cost = (
        prompt_tokens / 1_000_000 * settings.llm_input_price_per_m_tokens
        + completion_tokens / 1_000_000 * settings.llm_output_price_per_m_tokens
    )
    intent_total = sum(intent_counts.values()) or 1
    intent_stats = {
        label: {
            "calls": count,
            "share": round(count / intent_total, 3),
            "total_tokens": int(intent_tokens[label]),
            "avg_tokens": (round(intent_tokens[label] / count, 1) if count else 0.0),
            "tool_failures": int(intent_tool_failures[label]),
            "productive_turns": int(intent_productive[label]),
        }
        for label, count in sorted(
            intent_counts.items(), key=lambda item: (-item[1], item[0])
        )
    }
    unclassified_rate = round(intent_counts.get("unclassified", 0) / intent_total, 3)

    return {
        "room_id": room_id,
        "ruleset_mode": ruleset_mode,
        "generated_from": "turn_snapshot",
        "snapshot_count": len(payloads),
        "latest_turn_id": latest_turn_id,
        "status": status,
        "metrics": {
            "turns": len(payloads),
            "entry_kinds": dict(entry_counts),
            "intents": dict(intent_counts),
            "intent_stats": intent_stats,
            "intent_sources": dict(intent_sources),
            "intent_pre": {
                "used": intent_pre_used,
                "used_rate": round(intent_pre_used / intent_total, 3),
                "latency_ms_avg": round(
                    intent_pre_latency_ms / max(1, sum(intent_pre_sources.values())),
                    1,
                ),
                "total_tokens": intent_pre_tokens,
                "sources": dict(intent_pre_sources),
            },
            "intent_cache": {
                "used": intent_cache_used,
                "turns": intent_cache_turns,
                "used_rate": round(intent_cache_used / max(1, intent_cache_turns), 3),
                "sources": dict(intent_cache_sources),
            },
            "llm_intent_rate": round(intent_sources.get("llm", 0) / intent_total, 3),
            "unclassified_rate": unclassified_rate,
            "routing_sources": dict(routing_counts),
            "action_turns": action_total,
            "no_resolution_turns": len(no_resolution),
            "no_resolution_breakdown": {
                "productive": productive_no_resolution,
                "stalled": stalled_no_resolution,
                "fallback": fallback_no_resolution,
                "unknown": max(
                    0,
                    len(no_resolution)
                    - productive_no_resolution
                    - stalled_no_resolution
                    - fallback_no_resolution,
                ),
            },
            "turn_progress": dict(sorted(progress_counts.items())),
            "repeated_turns": len(repeated),
            "llm_resolution": llm_resolution,
            "auto_resolution": auto_resolution,
            "fallback_turns": len(fallback),
            "tool_failures": len(tool_failures),
            "llm": {
                "calls": llm_calls,
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": total_tokens,
                "estimated_cost_usd": round(estimated_cost, 6),
            },
            "max_guide_attempt": max_guide_attempt,
            "replan_count": sum(replan_reasons.values()),
            "replan_reasons": dict(replan_reasons),
            "replan_modes": dict(replan_modes),
            "recovery_nodes_created": replan_modes.get("recovery_node", 0),
            "relaxed_edge_replans": replan_modes.get("relaxed_edge", 0),
            "coc_keeper": {
                "failure_turns": keeper_failure_turns,
                "failure_with_cost": keeper_failure_costs,
                "failure_cost_ratio": (
                    round(keeper_cost_ratio, 3)
                    if keeper_cost_ratio is not None
                    else None
                ),
            },
            "coc_npc": {
                "talks": npc_talks,
                "refusals": npc_refusals,
                "refusal_ratio": (
                    round(npc_refusals / npc_talks, 3) if npc_talks else None
                ),
                "avg_trust": (
                    round(npc_trust_total / npc_trust_samples, 2)
                    if npc_trust_samples
                    else None
                ),
            },
            "rag_empty_turns": len(rag_empty),
            "rag_hit_turns": rag_hit_turns,
            "required_fact_recall_avg": required_fact_recall_avg,
            "required_fact_missing": required_fact_missing,
            "narration_validation_blocked": len(validation_blocked),
            "narration_validation_codes": dict(validation_codes),
            "keyframe_violation_codes": dict(keyframe_codes),
            "ledger_audit_codes": dict(ledger_codes),
            "narrative_signal_deviation_codes": dict(signal_codes),
            "rag_covered_turns": rag_covered_turns,
            "rag_fallback_turns": rag_fallback_turns,
            "ending_reachability": {
                "current_node": graph.get("current_node"),
                "unreachable_nodes": unreachable,
                "cycles": cycles,
                "ending_count": ending_count,
                "semantic_reachable_endings": semantic_reachable,
                "semantic_blocked_endings": semantic_blocked,
                "semantic_unknown_endings": semantic_unknown,
                "resources": graph.get("semantic_resources") or {},
            },
        },
        "findings": findings,
        "note": "只读诊断，不改变对局；重规划已在 resolve_node 内自动执行，语义可达性仅用于观察。",
    }
