"""分层故事记忆（14.8B）：阶段划分、确定性摘要、预算选择与语义摘要校验。

边界：
- 阶段完全由 run_sheet 的 key_nodes/links/acts/节点 kind 与 state 的
  resolved_nodes/current_node_id 推导，不写死节点名或规则集专属逻辑；
- 摘要只是记忆视图：state_json、线索、事实账本、NPC 秘密与伏笔账本仍是权威真相源；
- 所有文本经过全局秘密/不可见角色词脱敏与长度裁剪，不保存/注入秘密原文；
- 离线纯函数，便于测试阶段划分、预算与一致性校验。
"""

from __future__ import annotations

import json
import re
from typing import Any

from app.domain.play_mode import character_hidden_terms, character_visibility_policy
from app.domain.rag_log import redact_text

STORY_MEMORY_SCHEMA_VERSION = "story_memory.v1"
LEVEL_TURN = "turn"
LEVEL_SMALL = "small"
LEVEL_BIG = "big"
LEVEL_GLOBAL = "global"

_MASK = "……"
_STATUS_LABELS = {
    "resolved": "已完成",
    "current": "当前",
    "pending": "未到达",
}


def _txt(value: Any) -> str:
    return str(value or "").strip()


def _clip(text: Any, limit: int) -> str:
    value = str(text or "")
    limit = max(0, int(limit or 0))
    if limit and len(value) > limit:
        return value[:limit] + "…"
    return value


def _clean_text(
    text: Any,
    private_terms: list[str] | None,
    hidden_terms: list[str] | None,
    *,
    limit: int = 0,
) -> tuple[str, int]:
    value, private_hits = redact_text(text, private_terms)
    value, hidden_hits = redact_text(value, hidden_terms)
    if limit:
        value = _clip(value, limit)
    return value, private_hits + hidden_hits


def active_scope(state: dict[str, Any] | None) -> dict[str, str]:
    """当前记忆作用域：活动故事链 + 活动动态分支（无分支为空串）。"""
    data = state if isinstance(state, dict) else {}
    chain_id = ""
    branch_id = ""
    try:
        from app.domain.story_chain import active_chain

        chain = active_chain(data) or {}
        chain_id = _txt(chain.get("chain_id"))
    except Exception:  # noqa: BLE001
        chain_id = ""
    try:
        from app.domain.dynamic_branch import active_branch

        branch = active_branch(data) or {}
        branch_id = _txt(branch.get("branch_id"))
    except Exception:  # noqa: BLE001
        branch_id = ""
    return {"chain_id": chain_id, "branch_id": branch_id}


def scope_key(chain_id: str, branch_id: str) -> str:
    return f"{chain_id or '-'}::{branch_id or '-'}"


def _node_kind(node: dict[str, Any]) -> str:
    kind = _txt(node.get("kind"))
    if kind:
        return kind[:24]
    dynamic = node.get("dynamic")
    if isinstance(dynamic, dict) and dynamic:
        return "dynamic"
    return "key"


def _act_plan(
    run_sheet: dict[str, Any], nodes: list[dict[str, Any]], *, big_stage_span: int
) -> list[dict[str, Any]]:
    raw_acts = run_sheet.get("acts")
    if not isinstance(raw_acts, list) or not raw_acts:
        duration = run_sheet.get("duration")
        if isinstance(duration, dict):
            raw_acts = duration.get("acts")
    acts = [item for item in (raw_acts or []) if isinstance(item, dict)]
    if not nodes:
        return []
    if acts:
        act_count = len(acts)
    else:
        span = max(1, int(big_stage_span or 3))
        act_count = max(1, (len(nodes) + span - 1) // span)
    act_count = max(1, min(act_count, len(nodes)))
    groups: list[list[dict[str, Any]]] = []
    for index in range(act_count):
        start = index * len(nodes) // act_count
        end = (index + 1) * len(nodes) // act_count
        group = nodes[start:end]
        if not group and index == act_count - 1:
            group = nodes[-1:]
        groups.append(group)
    result: list[dict[str, Any]] = []
    for index, group in enumerate(groups):
        act_raw = acts[index] if index < len(acts) else {}
        act_id = _txt(act_raw.get("id")) or f"act_{index + 1}"
        title = _txt(act_raw.get("title")) or act_id
        node_ids = [_txt(node.get("id")) for node in group if _txt(node.get("id"))]
        result.append(
            {
                "stage_id": f"big:{act_id}",
                "level": LEVEL_BIG,
                "act_id": act_id,
                "title": title,
                "node_ids": node_ids,
                "order": index,
            }
        )
    return result


def derive_stage_plan(
    run_sheet: dict[str, Any] | None,
    state: dict[str, Any] | None,
    *,
    big_stage_span: int = 3,
) -> dict[str, Any]:
    """按故事结构推导小阶段（节点）与大阶段（幕）及当前作用域。"""
    sheet = run_sheet if isinstance(run_sheet, dict) else {}
    data = state if isinstance(state, dict) else {}
    nodes = [
        node
        for node in (sheet.get("key_nodes") or [])
        if isinstance(node, dict) and _txt(node.get("id"))
    ]
    resolved = {_txt(item) for item in (data.get("resolved_nodes") or []) if _txt(item)}
    current = _txt(data.get("current_node_id"))
    acts = _act_plan(sheet, nodes, big_stage_span=big_stage_span)
    node_to_act: dict[str, str] = {}
    for act in acts:
        for node_id in act.get("node_ids") or []:
            node_to_act[str(node_id)] = str(act.get("act_id") or "")
    small_stages: list[dict[str, Any]] = []
    all_small_stages: list[dict[str, Any]] = []
    future_node_titles: list[str] = []
    future_node_ids: list[str] = []
    for index, node in enumerate(nodes):
        node_id = _txt(node.get("id"))
        status = "pending"
        if node_id == current:
            status = "current"
        elif node_id in resolved:
            status = "resolved"
        stage = {
            "stage_id": f"small:{node_id}",
            "level": LEVEL_SMALL,
            "node_id": node_id,
            "title": _txt(node.get("title")) or node_id,
            "node_kind": _node_kind(node),
            "act_id": node_to_act.get(node_id, ""),
            "order": index,
            "status": status,
        }
        all_small_stages.append(stage)
        if status in {"resolved", "current"}:
            small_stages.append(stage)
        else:
            future_node_ids.append(node_id)
            future_node_titles.append(stage["title"])
    big_stages: list[dict[str, Any]] = []
    for act in acts:
        node_ids = list(act.get("node_ids") or [])
        statuses = {
            stage["status"]
            for stage in all_small_stages
            if stage["node_id"] in set(node_ids)
        }
        if "current" in statuses:
            status = "current"
        elif statuses and statuses == {"resolved"}:
            status = "resolved"
        else:
            status = "pending"
        if status == "pending":
            continue
        big_stages.append(
            {
                **act,
                "status": status,
                "node_stage_ids": [
                    f"small:{node_id}" for node_id in node_ids
                ],
            }
        )
    return {
        "schema_version": STORY_MEMORY_SCHEMA_VERSION,
        "scope": active_scope(data),
        "current_node_id": current,
        "resolved_nodes": sorted(resolved),
        "small_stages": small_stages,
        "all_small_stages": all_small_stages,
        "big_stages": big_stages,
        "future_node_ids": future_node_ids,
        "future_node_titles": future_node_titles,
    }


def render_small_stage_summary(
    stage: dict[str, Any],
    *,
    objective: str = "",
    snippets: list[dict[str, Any]] | None = None,
    clue_items: list[dict[str, Any]] | None = None,
    scope: dict[str, str] | None = None,
    private_terms: list[str] | None = None,
    hidden_terms: list[str] | None = None,
    turn_from: int | None = None,
    turn_to: int | None = None,
    max_chars: int = 420,
) -> dict[str, Any]:
    """确定性小阶段摘要：仅基于当前节点公开事件/已发现线索/目标。"""
    title = _txt(stage.get("title")) or _txt(stage.get("node_id"))
    status = _txt(stage.get("status")) or "pending"
    status_label = _STATUS_LABELS.get(status, status)
    lines = [f"【小阶段】{title}（{status_label}）"]
    objective_text, _ = _clean_text(objective, private_terms, hidden_terms, limit=120)
    if objective_text:
        lines.append(f"目标：{objective_text}")
    event_ids: list[int] = []
    event_seqs: list[int] = []
    turn_ids: list[str] = []
    snippet_lines: list[str] = []
    for item in snippets or []:
        if not isinstance(item, dict):
            continue
        text, _ = _clean_text(
            item.get("text"), private_terms, hidden_terms, limit=60
        )
        if not text:
            continue
        if item.get("event_id") is not None:
            event_ids.append(item["event_id"])
        if item.get("seq") is not None:
            event_seqs.append(item["seq"])
        if _txt(item.get("turn_id")):
            turn_ids.append(_txt(item.get("turn_id")))
        snippet_lines.append(text)
        if len(snippet_lines) >= 3:
            break
    if snippet_lines:
        lines.append("经过：" + "；".join(snippet_lines))
    clue_ids: list[str] = []
    clue_lines: list[str] = []
    for clue in clue_items or []:
        if not isinstance(clue, dict):
            continue
        clue_id = _txt(clue.get("id"))
        text, _ = _clean_text(
            clue.get("text"), private_terms, hidden_terms, limit=48
        )
        if clue_id:
            clue_ids.append(clue_id)
        if text:
            clue_lines.append(text)
        if len(clue_lines) >= 3:
            break
    if clue_lines:
        lines.append("线索：" + "；".join(clue_lines))
    raw_text = "\n".join(lines)
    text, redacted = _clean_text(
        raw_text, private_terms, hidden_terms, limit=max_chars
    )
    return {
        "schema_version": STORY_MEMORY_SCHEMA_VERSION,
        "level": LEVEL_SMALL,
        "stage_id": _txt(stage.get("stage_id")),
        "node_id": _txt(stage.get("node_id")),
        "node_kind": _txt(stage.get("node_kind")),
        "act_id": _txt(stage.get("act_id")),
        "title": title,
        "status": status,
        "order": int(stage.get("order") or 0),
        "scope": dict(scope or {}),
        "text": text,
        "source": "deterministic",
        "deterministic": True,
        "redacted_count": redacted,
        "evidence": {
            "node_id": _txt(stage.get("node_id")),
            "stage_id": _txt(stage.get("stage_id")),
            "event_ids": event_ids[:20],
            "event_seqs": event_seqs[:20],
            "turn_ids": turn_ids[:10],
            "turn_from": turn_from,
            "turn_to": turn_to,
            "clue_ids": clue_ids[:20],
        },
    }


def render_big_stage_summary(
    big_stage: dict[str, Any],
    small_summaries: list[dict[str, Any]],
    *,
    scope: dict[str, str] | None = None,
    private_terms: list[str] | None = None,
    hidden_terms: list[str] | None = None,
    max_chars: int = 360,
) -> dict[str, Any]:
    """确定性大阶段摘要：聚合所属小阶段摘要及证据索引。"""
    title = _txt(big_stage.get("title")) or _txt(big_stage.get("act_id"))
    status = _txt(big_stage.get("status")) or "pending"
    status_label = _STATUS_LABELS.get(status, status)
    lines = [f"【大阶段】{title}（{status_label}）"]
    stage_ids: list[str] = []
    node_ids: list[str] = []
    event_ids: list[int] = []
    clue_ids: list[str] = []
    turn_ids: list[str] = []
    for summary in small_summaries or []:
        if not isinstance(summary, dict):
            continue
        text = _txt(summary.get("text"))
        if not text:
            continue
        brief = "；".join(
            line for line in text.splitlines() if line and not line.startswith("【")
        )
        lines.append(f"- {_txt(summary.get('title'))}: {brief[:110]}")
        stage_ids.append(_txt(summary.get("stage_id")))
        evidence = (
            summary.get("evidence")
            if isinstance(summary.get("evidence"), dict)
            else {}
        )
        if _txt(evidence.get("node_id")):
            node_ids.append(_txt(evidence.get("node_id")))
        event_ids.extend(
            int(item)
            for item in (evidence.get("event_ids") or [])
            if isinstance(item, (int, float)) or str(item).isdigit()
        )
        clue_ids.extend(
            _txt(item) for item in (evidence.get("clue_ids") or []) if _txt(item)
        )
        turn_ids.extend(
            _txt(item) for item in (evidence.get("turn_ids") or []) if _txt(item)
        )
    raw_text = "\n".join(lines)
    text, redacted = _clean_text(
        raw_text, private_terms, hidden_terms, limit=max_chars
    )
    return {
        "schema_version": STORY_MEMORY_SCHEMA_VERSION,
        "level": LEVEL_BIG,
        "stage_id": _txt(big_stage.get("stage_id")),
        "act_id": _txt(big_stage.get("act_id")),
        "title": title,
        "status": status,
        "order": int(big_stage.get("order") or 0),
        "scope": dict(scope or {}),
        "text": text,
        "source": "deterministic",
        "deterministic": True,
        "redacted_count": redacted,
        "evidence": {
            "stage_ids": [item for item in stage_ids if item],
            "node_ids": list(dict.fromkeys(item for item in node_ids if item)),
            "event_ids": list(dict.fromkeys(event_ids))[:30],
            "clue_ids": list(dict.fromkeys(item for item in clue_ids)),
            "turn_ids": list(dict.fromkeys(item for item in turn_ids))[:10],
        },
    }


def render_global_summary(
    *,
    run_sheet: dict[str, Any] | None,
    objective: str = "",
    resolved_titles: list[str] | None = None,
    remaining_titles: list[str] | None = None,
    discovered_clues: list[dict[str, Any]] | None = None,
    known_conclusions: list[dict[str, Any]] | None = None,
    open_foreshadowing: list[dict[str, Any]] | None = None,
    relationships: list[dict[str, Any]] | None = None,
    ending_ids: list[str] | None = None,
    world_facts: list[str] | None = None,
    node_ids: list[str] | None = None,
    scope: dict[str, str] | None = None,
    private_terms: list[str] | None = None,
    hidden_terms: list[str] | None = None,
    max_chars: int = 400,
    turn_from: int | None = None,
    turn_to: int | None = None,
) -> dict[str, Any]:
    """确定性全局层：主线/当前目标/已推进/线索/事实/伏笔/关系/结局约束。"""
    sheet = run_sheet if isinstance(run_sheet, dict) else {}
    premise, _ = _clean_text(
        sheet.get("premise"), private_terms, hidden_terms, limit=100
    )
    objective_text, _ = _clean_text(
        objective, private_terms, hidden_terms, limit=140
    )
    lines = [f"当前目标：{objective_text or '（无）'}"]
    if premise:
        lines.append(f"故事主线：{premise}")
    resolved_clean = [
        text
        for text in (
            _clean_text(item, private_terms, hidden_terms, limit=40)[0]
            for item in (resolved_titles or [])
        )
        if text
    ]
    if resolved_clean:
        lines.append("已推进：" + "、".join(resolved_clean[:8]))
    remaining_clean = [
        text
        for text in (
            _clean_text(item, private_terms, hidden_terms, limit=40)[0]
            for item in (remaining_titles or [])
        )
        if text
    ]
    if remaining_clean:
        lines.append("待推进：" + "、".join(remaining_clean[:8]))
    clue_lines: list[str] = []
    clue_ids: list[str] = []
    for clue in discovered_clues or []:
        if not isinstance(clue, dict):
            continue
        clue_id = _txt(clue.get("id"))
        if clue_id:
            clue_ids.append(clue_id)
        text, _ = _clean_text(
            clue.get("text"), private_terms, hidden_terms, limit=44
        )
        if text:
            clue_lines.append(text)
        if len(clue_lines) >= 6:
            break
    if clue_lines:
        lines.append("已发现线索：" + "；".join(clue_lines))
    fact_lines = [
        text
        for text in (
            _clean_text(item, private_terms, hidden_terms, limit=52)[0]
            for item in (world_facts or [])[:3]
        )
        if text
    ]
    if fact_lines:
        lines.append("核心事实：" + "；".join(fact_lines))
    foreshadow_lines: list[str] = []
    foreshadow_ids: list[str] = []
    for item in open_foreshadowing or []:
        if not isinstance(item, dict):
            continue
        fid = _txt(item.get("id"))
        if fid:
            foreshadow_ids.append(fid)
        text, _ = _clean_text(
            item.get("content"), private_terms, hidden_terms, limit=48
        )
        if text:
            foreshadow_lines.append(text)
        if len(foreshadow_lines) >= 4:
            break
    if foreshadow_lines:
        lines.append("未解决伏笔：" + "；".join(foreshadow_lines))
    relation_lines = []
    for item in (relationships or [])[:5]:
        if not isinstance(item, dict):
            continue
        name, _ = _clean_text(
            item.get("name"), private_terms, hidden_terms, limit=24
        )
        if not name:
            continue
        label = _txt(item.get("trust_label") or item.get("role"))
        relation_lines.append(f"{name}({label})" if label else name)
    if relation_lines:
        lines.append("关键关系：" + "、".join(relation_lines))
    ending_clean = [
        text
        for text in (
            _clean_text(item, private_terms, hidden_terms, limit=32)[0]
            for item in (ending_ids or [])
        )
        if text
    ]
    if ending_clean:
        lines.append("结局约束：" + "、".join(ending_clean[:8]))
    conclusion_lines = []
    for item in known_conclusions or []:
        if not isinstance(item, dict):
            continue
        text, _ = _clean_text(
            item.get("text"), private_terms, hidden_terms, limit=44
        )
        if text:
            conclusion_lines.append(text)
        if len(conclusion_lines) >= 4:
            break
    if conclusion_lines:
        lines.append("已形成结论：" + "；".join(conclusion_lines))
    raw_text = "\n".join(lines)
    text, redacted = _clean_text(
        raw_text, private_terms, hidden_terms, limit=max_chars
    )
    return {
        "schema_version": STORY_MEMORY_SCHEMA_VERSION,
        "level": LEVEL_GLOBAL,
        "stage_id": "global",
        "title": "全局记忆",
        "scope": dict(scope or {}),
        "text": text,
        "source": "deterministic",
        "deterministic": True,
        "redacted_count": redacted,
        "evidence": {
            "node_ids": list(dict.fromkeys(node_ids or [])),
            "clue_ids": list(dict.fromkeys(clue_ids)),
            "foreshadow_ids": list(dict.fromkeys(foreshadow_ids)),
            "ending_ids": list(ending_ids or []),
            "turn_from": turn_from,
            "turn_to": turn_to,
        },
    }


def select_memory_layers(
    *,
    global_summary: dict[str, Any] | None,
    big_summaries: list[dict[str, Any]] | None,
    small_summaries: list[dict[str, Any]] | None,
    small_budget: int = 320,
    big_budget: int = 220,
    global_budget: int = 300,
    scope: dict[str, str] | None = None,
) -> dict[str, Any]:
    """按层级预算挑选取最新记忆（至少保留最新一条），并输出来源/字符观测。"""
    def _select(
        items: list[dict[str, Any]], budget: int
    ) -> tuple[list[dict[str, Any]], int]:
        ordered = [item for item in (items or []) if isinstance(item, dict)]
        ordered.sort(key=lambda item: int(item.get("order") or 0))
        chosen: list[dict[str, Any]] = []
        used = 0
        trimmed = 0
        limit = max(0, int(budget))
        for item in reversed(ordered):
            text = str(item.get("text") or "")
            size = len(text)
            if chosen and used + size > limit:
                trimmed += 1
                continue
            if not chosen and size > limit:
                clipped = text[: max(0, limit - 1)] + "…" if limit else ""
                item = {**item, "text": clipped}
                size = len(clipped)
            chosen.append(item)
            used += size
        chosen.reverse()
        return chosen, trimmed

    small_kept, small_trimmed = _select(
        list(small_summaries or []), int(small_budget)
    )
    big_kept, big_trimmed = _select(list(big_summaries or []), int(big_budget))
    global_kept: dict[str, Any] | None = None
    global_chars = 0
    if isinstance(global_summary, dict):
        text = str(global_summary.get("text") or "")
        if len(text) > max(0, int(global_budget)):
            text = text[: max(0, int(global_budget)) - 1] + "…"
        global_kept = {**global_summary, "text": text}
        global_chars = len(text)
    small_chars = sum(len(str(item.get("text") or "")) for item in small_kept)
    big_chars = sum(len(str(item.get("text") or "")) for item in big_kept)
    summary_items: list[dict[str, Any]] = []
    for item in [*small_kept, *big_kept]:
        summary_items.append(
            {
                "seq": 0,
                "kind": item.get("level"),
                "stage_id": item.get("stage_id"),
                "title": item.get("title"),
                "text": item.get("text"),
                "source": item.get("source") or "deterministic",
                "version": item.get("version", 1),
            }
        )
    if global_kept is not None:
        summary_items.append(
            {
                "seq": 0,
                "kind": LEVEL_GLOBAL,
                "stage_id": "global",
                "title": global_kept.get("title") or "全局记忆",
                "text": global_kept.get("text"),
                "source": global_kept.get("source") or "deterministic",
                "version": global_kept.get("version", 1),
            }
        )
    return {
        "schema_version": STORY_MEMORY_SCHEMA_VERSION,
        "global": global_kept,
        "big_stages": big_kept,
        "small_stages": small_kept,
        "summary_items": summary_items,
        "meta": {
            "scope": dict(scope or {}),
            "budgets": {
                "small": int(small_budget),
                "big": int(big_budget),
                "global": int(global_budget),
            },
            "chars": {
                "small": small_chars,
                "big": big_chars,
                "global": global_chars,
                "total": small_chars + big_chars + global_chars,
            },
            "trimmed": {"small": small_trimmed, "big": big_trimmed},
            "sources": {
                "small": [
                    str(item.get("source") or "deterministic")
                    for item in small_kept
                ],
                "big": [
                    str(item.get("source") or "deterministic")
                    for item in big_kept
                ],
                "global": str(
                    (global_kept or {}).get("source") or "deterministic"
                ),
            },
        },
    }


def _extract_json_object(raw: Any) -> tuple[str, list[str]]:
    text = str(raw or "").strip()
    if not text:
        return "", []
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        try:
            parsed = json.loads(text[start : end + 1])
        except Exception:  # noqa: BLE001
            parsed = None
        if isinstance(parsed, dict):
            summary_text = _txt(parsed.get("summary") or parsed.get("text"))
            clue_refs = [
                str(item)
                for item in (parsed.get("clue_ids") or [])
                if str(item).strip()
            ]
            if summary_text:
                return summary_text, clue_refs
    return text, []


def validate_llm_summary(
    raw: Any,
    *,
    deterministic_text: str = "",
    private_terms: list[str] | None = None,
    hidden_terms: list[str] | None = None,
    future_node_titles: list[str] | None = None,
    future_node_ids: list[str] | None = None,
    known_node_ids: list[str] | None = None,
    known_clue_ids: list[str] | None = None,
    min_chars: int = 12,
    max_chars: int = 500,
) -> dict[str, Any]:
    """LLM 语义摘要一致性/安全校验；不通过则回退确定性摘要。"""
    text, clue_refs = _extract_json_object(raw)
    reasons: list[str] = []
    if not text:
        reasons.append("empty")
    if text and len(text) < max(1, int(min_chars)):
        reasons.append("too_short")
    if text and len(text) > max(1, int(max_chars)):
        reasons.append("too_long")
    for term in private_terms or []:
        if str(term).strip() and str(term) in text:
            reasons.append("private_term_leak")
            break
    for term in hidden_terms or []:
        if str(term).strip() and str(term) in text:
            reasons.append("hidden_character_leak")
            break
    future_titles = [
        str(item).strip()
        for item in (future_node_titles or [])
        if len(str(item).strip()) >= 2
    ]
    for title in future_titles:
        if title and title in text:
            reasons.append("future_node_title_leak")
            break
    future_ids = {str(item) for item in (future_node_ids or []) if str(item)}
    known_nodes = {str(item) for item in (known_node_ids or []) if str(item)}
    known_clues = {str(item) for item in (known_clue_ids or []) if str(item)}
    node_tokens = set(re.findall(r"\bkn_[A-Za-z0-9_]+\b", text))
    clue_tokens = set(re.findall(r"\bclue_[A-Za-z0-9_]+\b", text))
    if node_tokens & future_ids:
        reasons.append("future_node_id_leak")
    if known_nodes and (node_tokens - known_nodes):
        reasons.append("unknown_node_id")
    if known_clues and (clue_tokens - known_clues):
        reasons.append("unknown_clue_id")
    if clue_refs:
        if known_clues and (set(clue_refs) - known_clues):
            reasons.append("unknown_clue_ref")
        if any(item in future_ids for item in clue_refs):
            reasons.append("future_node_id_leak")
    if reasons:
        return {
            "ok": False,
            "reasons": sorted(set(reasons)),
            "text": "",
            "clue_ids": [],
            "deterministic_text": deterministic_text,
        }
    return {
        "ok": True,
        "reasons": [],
        "text": _clip(text, max_chars),
        "clue_ids": sorted(set(clue_refs)),
    }


def privacy_terms_for_room(
    sheets: list[dict[str, Any]] | None,
    *,
    run_sheet: dict[str, Any] | None = None,
    play_mode: Any = "roleplay",
    story_injections: list[str] | None = None,
) -> tuple[list[str], list[str]]:
    """收集房间暗线秘密词与不可见角色私有词（纯函数，供服务/上下文共用）。"""
    private: list[str] = []
    hidden: list[str] = []
    sheet = run_sheet if isinstance(run_sheet, dict) else {}
    truth = _txt(sheet.get("gm_truth"))
    if len(truth) >= 4:
        private.append(truth)
    injection_rows = list(story_injections or [])
    for index, row in enumerate(sheets or []):
        if not isinstance(row, dict):
            continue
        secret = _txt(row.get("secret_line"))
        if len(secret) >= 4 and secret not in private:
            private.append(secret)
        injection = (
            str(injection_rows[index])
            if index < len(injection_rows) and str(injection_rows[index]).strip()
            else "story_agent"
        )
        policy = character_visibility_policy(play_mode, injection)
        terms = character_hidden_terms(
            row, play_mode=play_mode, story_injection=injection
        )
        if policy != "visible" and terms:
            hidden.extend(item for item in terms if len(item) >= 4)
            name = _txt(row.get("name"))
            if len(name) >= 2:
                hidden.append(name)
    return private, list(dict.fromkeys(item for item in hidden if item))
