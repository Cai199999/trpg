"""叙事理论控制信号：配置数据 + 确定性状态评估。

边界：
- 信号只做上下文引导与诊断，不硬锁玩家行动或结局；
- 具体弧型/转折点/冲突字段来自内容包/蓝图/配置，不写死具体故事词；
- 实时跑团中玩家偏离弧型时记录偏差，不强行驳回。
"""

from __future__ import annotations

import copy
from typing import Any

NARRATIVE_SIGNALS_SCHEMA_VERSION = "narrative_signals.v1"


def default_narrative_signals(
    *,
    element_label: str = "",
    mechanic_label: str = "",
    duration_min: int = 30,
    case_facts: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """生成式故事默认信号骨架（通用模板，不含具体故事词）。"""
    element = str(element_label or "故事核心").strip()
    mechanic = str(mechanic_label or "调查").strip()
    facts = case_facts if isinstance(case_facts, dict) else {}
    subject = str(facts.get("subject") or "").strip()
    place = str(facts.get("place") or "").strip()
    motive = str(facts.get("motive") or "").strip()
    cause = str(facts.get("cause") or "").strip()
    if subject or place or motive or cause:
        goal = (
            f"查明{subject or '失踪者'}在{place or element}附近失踪的真相并作出选择"
        )
        opposition = (
            f"掩盖「{motive}」的人" if motive else f"围绕{element}的阻力与隐瞒"
        )
        stakes = (
            f"{subject or '失踪者'}的安全或{place or '关键现场'}的秘密"
        )
        complication = f"{mechanic}会让行动产生代价" + (
            f"，{cause}" if cause else ""
        )
    else:
        goal = f"查明{element}的来由并作出选择"
        opposition = f"围绕{element}的阻力与隐瞒"
        stakes = "调查者的安全、重要之人或真相"
        complication = f"{mechanic}会让行动产生代价"
    return {
        "schema_version": NARRATIVE_SIGNALS_SCHEMA_VERSION,
        "story_arc": {
            "id": "rising",
            "label": "逐步升级",
            "description": "冲突逐步升级，在高潮处收束；允许玩家改变节奏。",
        },
        "turning_points": [
            {
                "id": "hook",
                "label": "入场钩子",
                "role": "hook",
                "position": 0.15,
            },
            {
                "id": "midpoint",
                "label": "中点反转",
                "role": "reversal",
                "position": 0.5,
            },
            {
                "id": "climax",
                "label": "高潮抉择",
                "role": "climax",
                "position": 0.85,
            },
        ],
        "conflict": {
            "goal": goal,
            "opposition": opposition,
            "stakes": stakes,
            "complication": complication,
            "resolution_options": ["正面解决", "付出代价", "暂时退场"],
        },
        "plot_functions": [],
        "target_duration_min": int(duration_min or 0),
    }


def validate_narrative_signals(signals: Any) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    if signals in (None, {}):
        return issues
    if not isinstance(signals, dict):
        return [
            {
                "code": "signals.invalid",
                "severity": "warning",
                "detail": "narrative_signals 不是对象",
                "evidence": {},
            }
        ]
    schema = signals.get("schema_version")
    if schema and schema != NARRATIVE_SIGNALS_SCHEMA_VERSION:
        issues.append(
            {
                "code": "signals.schema_version",
                "severity": "warning",
                "detail": "narrative_signals schema_version 不匹配",
                "evidence": {
                    "actual": schema,
                    "expected": NARRATIVE_SIGNALS_SCHEMA_VERSION,
                },
            }
        )
    arc = signals.get("story_arc")
    if arc is not None and not isinstance(arc, dict):
        issues.append(
            {
                "code": "signals.story_arc_invalid",
                "severity": "warning",
                "detail": "story_arc 必须是对象",
                "evidence": {},
            }
        )
    turning_points = signals.get("turning_points") or []
    if not isinstance(turning_points, list):
        issues.append(
            {
                "code": "signals.turning_points_invalid",
                "severity": "warning",
                "detail": "turning_points 必须是数组",
                "evidence": {},
            }
        )
    else:
        for index, item in enumerate(turning_points):
            if not isinstance(item, dict):
                issues.append(
                    {
                        "code": "signals.turning_point_invalid",
                        "severity": "warning",
                        "detail": f"转折点 #{index} 不是对象",
                        "evidence": {"index": index},
                    }
                )
                continue
            position = item.get("position")
            if position is not None:
                try:
                    value = float(position)
                except (TypeError, ValueError):
                    value = -1.0
                if not 0 <= value <= 1:
                    issues.append(
                        {
                            "code": "signals.turning_point_position",
                            "severity": "warning",
                            "detail": f"转折点 #{index} position 应在 0–1",
                            "evidence": {"position": position},
                        }
                    )
    conflict = signals.get("conflict")
    if conflict is not None and not isinstance(conflict, dict):
        issues.append(
            {
                "code": "signals.conflict_invalid",
                "severity": "warning",
                "detail": "conflict 必须是对象",
                "evidence": {},
            }
        )
    plot_functions = signals.get("plot_functions")
    if plot_functions is not None and not isinstance(plot_functions, list):
        issues.append(
            {
                "code": "signals.plot_functions_invalid",
                "severity": "warning",
                "detail": "plot_functions 必须是数组",
                "evidence": {},
            }
        )
    return issues


def _plot_nodes(run_sheet: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        node
        for node in (run_sheet.get("key_nodes") or [])
        if isinstance(node, dict)
        and node.get("id")
        and str(node.get("kind") or "") != "recovery"
    ]


def evaluate_narrative_signals(
    signals: dict[str, Any] | None,
    run_sheet: dict[str, Any] | None,
    state: dict[str, Any] | None,
    *,
    foreshadowing_summary: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """把静态信号和当前进度合成为上下文/诊断状态；不改变游戏状态。"""
    run_sheet = run_sheet or {}
    state = state or {}
    if not isinstance(signals, dict) or not signals:
        return {"available": False, "note": "未配置叙事信号，按隐式弧线运行。"}
    issues = validate_narrative_signals(signals)
    nodes = _plot_nodes(run_sheet)
    resolved = {str(item) for item in (state.get("resolved_nodes") or [])}
    resolved_count = sum(
        1 for node in nodes if str(node.get("id") or "") in resolved
    )
    total = max(0, len(nodes))
    ratio = round(resolved_count / total, 3) if total else 0.0
    flags = {str(item) for item in (state.get("flags") or [])}
    arc = signals.get("story_arc") if isinstance(signals.get("story_arc"), dict) else {}
    if ratio < 0.25:
        phase = "opening"
    elif ratio < 0.75:
        phase = "development"
    elif ratio < 0.99:
        phase = "climax"
    else:
        phase = "resolution"
    turning_points: list[dict[str, Any]] = []
    deviations: list[dict[str, Any]] = []
    for raw in signals.get("turning_points") or []:
        if not isinstance(raw, dict):
            continue
        tp_id = str(raw.get("id") or raw.get("label") or "turning_point")
        position = raw.get("position")
        try:
            pos = float(position) if position is not None else None
        except (TypeError, ValueError):
            pos = None
        requires_flags = [
            str(item) for item in (raw.get("requires_flags") or []) if str(item)
        ]
        target_node = str(raw.get("node_id") or raw.get("target_node_id") or "")
        if target_node and target_node in resolved:
            status = "reached"
        elif requires_flags and all(flag in flags for flag in requires_flags):
            status = "reached"
        elif total and resolved_count >= total and not requires_flags and not target_node:
            status = "reached"
        elif pos is not None:
            if ratio > pos + 0.1:
                status = "overdue"
            elif ratio >= pos:
                status = "current"
            else:
                status = "upcoming"
        else:
            status = "upcoming"
        item = {
            "id": tp_id,
            "label": str(raw.get("label") or raw.get("role") or tp_id),
            "role": str(raw.get("role") or ""),
            "position": pos,
            "status": status,
        }
        turning_points.append(item)
        if status == "overdue":
            deviations.append(
                {
                    "code": "arc.turning_point_overdue",
                    "severity": "warning",
                    "detail": f"转折点 {item['label']} 已越过目标位置但尚未兑现",
                    "evidence": {
                        "turning_point_id": tp_id,
                        "position": pos,
                        "progress_ratio": ratio,
                    },
                }
            )
    ordered = sorted(
        turning_points,
        key=lambda item: (
            item["position"] if isinstance(item["position"], (int, float)) else 2.0
        ),
    )
    next_turning_point = next(
        (item for item in ordered if item["status"] in {"current", "upcoming"}),
        None,
    )
    if next_turning_point is None:
        next_turning_point = next(
            (item for item in ordered if item["status"] == "overdue"), None
        )
    conflict = (
        signals.get("conflict") if isinstance(signals.get("conflict"), dict) else {}
    )
    conflict_view = {
        key: conflict.get(key)
        for key in (
            "goal",
            "opposition",
            "stakes",
            "complication",
            "resolution_options",
        )
        if conflict.get(key) not in (None, "", [])
    }
    plot_functions = [
        str(item.get("id") if isinstance(item, dict) else item)
        for item in (signals.get("plot_functions") or [])
        if item
    ]
    return {
        "available": True,
        "schema_version": str(
            signals.get("schema_version") or NARRATIVE_SIGNALS_SCHEMA_VERSION
        ),
        "arc": {
            "id": str(arc.get("id") or ""),
            "label": str(arc.get("label") or ""),
            "description": str(arc.get("description") or ""),
            "current_phase": phase,
        },
        "progress": {
            "resolved_nodes": resolved_count,
            "total_nodes": total,
            "ratio": ratio,
        },
        "turning_points": turning_points,
        "next_turning_point": next_turning_point,
        "conflict": conflict_view,
        "plot_functions": plot_functions,
        "open_foreshadowing": copy.deepcopy(foreshadowing_summary or {}),
        "deviations": deviations,
        "issues": issues,
        "note": "叙事信号只作引导与诊断，不硬锁玩家选择或结局；允许继续生成新情节。",
    }
