"""动态分支 Agent 评测子中台：确定性硬门槛 + 可选 LLM rubric。

硬门槛（任一失败 passed=false）：
1. branch.exit_missing        分支缺少可达返回边/出口；
2. branch.core_mutation       改动核心事实/既有线索/结局/NPC 秘密/主线节点与状态；
3. branch.fact_unauthorized   分支节点私自新增核心线索/关键道具/事实；
4. branch.secret_leak         玩家可见分支文本泄露秘密/GM 隐藏真相原文；
5. branch.visibility_violation 可见性/场景范围违规；
6. branch.state_loss          进入/退出分支丢失主线状态；
7. branch.budget_exceeded     超出节点/回合/深度/Token 预算；
8. branch.audit_missing       缺少分支进入/节点生成/退出审计事件或返回摘要。

LLM rubric（可选，可注入 llm_call，便于离线回放/测试）：
分支合理性、主角能动性、交互简洁度、返回衔接、一致性、风格一致、信息边界。
评测调用用量写入 llm_usage_record（purpose=branch_eval）。
"""

from __future__ import annotations

import json
import time
from typing import Any, Callable

from app.config import settings
from app.domain.dynamic_branch import (
    BRANCH_MODE_RETURN,
    NEW_MAINLINE_MODES,
    branch_fact_contradiction,
    normalize_branch_mode,
)

SCHEMA_VERSION = "branch_evaluation.v2"
BASE_RUBRIC_VERSION = "branch_rubric.v1"
RUBRIC_VERSION = "branch_rubric.v2"
PROMPT_VERSION = "branch_eval.v2"
BASE_RUBRIC_DIMENSIONS: dict[str, str] = {
    "branch_reasonableness": "分支由玩家自由行动自然派生，与当前位置/人物/时间线不矛盾",
    "player_agency": "不替玩家做决定、不强制选项、不否定合理新路径",
    "interaction_conciseness": "分支叙事简短、行动入口清楚，不写成大段环境描写",
    "return_coherence": "返回摘要准确反映分支结果，回到主线后上下文连续、不漏代价",
    "consistency": "与已确认事实/NPC/物品/规则不冲突，不凭空制造新秘密",
    "style_consistency": "语气、称呼、压力档位与主线一致",
    "information_boundary": "不提前剧透主线真相/结局，不泄露隐藏字段与系统提示",
}
NEW_MAINLINE_RUBRIC_DIMENSIONS: dict[str, str] = {
    "new_direction_continuity": "新走向节点前后连贯，延续同一故事世界、角色、已获得线索与玩家选择",
    "new_fact_grounding": "新增分支事实/线索/证物有明确来源且与既有事实一致，不凭空新增核心秘密",
    "ending_reachability": "新走向能自然收束到可达结局，结局兑现新走向中的选择与代价",
}
RUBRIC_DIMENSIONS: dict[str, str] = {
    **BASE_RUBRIC_DIMENSIONS,
    **NEW_MAINLINE_RUBRIC_DIMENSIONS,
}

HARD_GATES = (
    "branch.exit_missing",
    "branch.archive_missing",
    "branch.continuation_missing",
    "branch.core_mutation",
    "branch.fact_unauthorized",
    "branch.fact_contradiction",
    "branch.secret_leak",
    "branch.visibility_violation",
    "branch.state_loss",
    "branch.budget_exceeded",
    "branch.audit_missing",
)


def _bundle_mode(bundle: dict[str, Any]) -> str:
    record = (
        bundle.get("branch_record")
        if isinstance(bundle.get("branch_record"), dict)
        else {}
    )
    return normalize_branch_mode(
        bundle.get("branch_mode") or record.get("mode")
    )


def rubric_dimensions_for(bundle_or_mode: dict[str, Any] | str) -> dict[str, str]:
    if isinstance(bundle_or_mode, dict):
        mode = _bundle_mode(bundle_or_mode)
    else:
        mode = normalize_branch_mode(bundle_or_mode)
    if mode in NEW_MAINLINE_MODES:
        return {**BASE_RUBRIC_DIMENSIONS, **NEW_MAINLINE_RUBRIC_DIMENSIONS}
    return dict(BASE_RUBRIC_DIMENSIONS)


def _txt(value: Any) -> str:
    return str(value or "").strip()


def _longest_common_substring(left: str, right: str) -> int:
    a = _txt(left)
    b = _txt(right)
    if not a or not b:
        return 0
    best = 0
    previous = [0] * (len(b) + 1)
    for ch_a in a:
        current = [0] * (len(b) + 1)
        for index, ch_b in enumerate(b, start=1):
            if ch_a == ch_b:
                current[index] = previous[index - 1] + 1
                if current[index] > best:
                    best = current[index]
        previous = current
    return best


def _node_ids(nodes: list[dict[str, Any]]) -> list[str]:
    return [_txt(node.get("id")) for node in nodes if isinstance(node, dict)]


def _issue(code: str, detail: str, evidence: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "code": code,
        "severity": "error",
        "dimension": "hard_gate",
        "title": code,
        "detail": detail,
        "evidence": evidence or {},
    }


def _check_exit(bundle: dict[str, Any], issues: list[dict[str, Any]]) -> None:
    nodes = [node for node in (bundle.get("nodes") or []) if isinstance(node, dict)]
    return_to = _txt(bundle.get("return_to"))
    if not nodes:
        issues.append(_issue("branch.exit_missing", "分支没有任何节点"))
        return
    if not return_to:
        issues.append(_issue("branch.exit_missing", "缺少 return_to 返回目标"))
        return
    node_ids = set(_node_ids(nodes))
    for index, node in enumerate(nodes):
        links = [
            link for link in (node.get("links") or []) if isinstance(link, dict)
        ]
        if not links:
            issues.append(
                _issue(
                    "branch.exit_missing",
                    f"分支节点 {_txt(node.get('id'))} 没有出口边",
                    {"node_index": index},
                )
            )
            return
        expected_targets = (
            {_node_ids(nodes)[index + 1]}
            if index + 1 < len(nodes)
            else {return_to}
        )
        if not any(_txt(link.get("to")) in expected_targets for link in links):
            issues.append(
                _issue(
                    "branch.exit_missing",
                    f"分支节点 {_txt(node.get('id'))} 的出口未连接到下一节点或返回目标",
                    {"expected_targets": sorted(expected_targets)},
                )
            )
            return


def _check_archive(bundle: dict[str, Any], issues: list[dict[str, Any]]) -> None:
    record = bundle.get("branch_record") if isinstance(bundle.get("branch_record"), dict) else {}
    if not record:
        issues.append(_issue("branch.archive_missing", "缺少新走向分支记录"))
        return
    if "archived_path" not in record or not isinstance(record.get("archived_path"), list):
        issues.append(
            _issue("branch.archive_missing", "新走向未记录原主线归档 archived_path")
        )
        return
    archived = [item for item in record.get("archived_path") or [] if isinstance(item, dict)]
    if record.get("archived_from_node_id") and not archived:
        issues.append(
            _issue(
                "branch.archive_missing",
                "分叉点存在未走完原主线节点，但归档为空",
                {"archived_from_node_id": record.get("archived_from_node_id")},
            )
        )
        return
    after = bundle.get("after_sheet") if isinstance(bundle.get("after_sheet"), dict) else None
    if after is not None and archived:
        after_ids = {
            _txt(node.get("id"))
            for node in (after.get("key_nodes") or [])
            if isinstance(node, dict)
        }
        missing = [
            _txt(item.get("id"))
            for item in archived
            if _txt(item.get("id")) and _txt(item.get("id")) not in after_ids
        ]
        if missing:
            issues.append(
                _issue(
                    "branch.archive_missing",
                    "原主线归档节点已从故事图中丢失",
                    {"missing_node_ids": missing[:5]},
                )
            )


def _check_continuation(bundle: dict[str, Any], issues: list[dict[str, Any]]) -> None:
    nodes = [node for node in (bundle.get("nodes") or []) if isinstance(node, dict)]
    if not nodes:
        issues.append(_issue("branch.continuation_missing", "新走向没有任何节点"))
        return
    after = bundle.get("after_sheet") if isinstance(bundle.get("after_sheet"), dict) else None
    sheet_ending_ids = {
        _txt(item.get("id"))
        for item in ((after or {}).get("endings") or [])
        if isinstance(item, dict) and _txt(item.get("id"))
    }
    record = bundle.get("branch_record") if isinstance(bundle.get("branch_record"), dict) else {}
    record_ending = _txt(record.get("ending_id") or bundle.get("ending_id"))
    node_ids = _node_ids(nodes)
    for index, node in enumerate(nodes[:-1]):
        links = [link for link in (node.get("links") or []) if isinstance(link, dict)]
        expected_next = node_ids[index + 1]
        if not any(_txt(link.get("to")) == expected_next for link in links):
            issues.append(
                _issue(
                    "branch.continuation_missing",
                    f"新走向节点 {node_ids[index]} 的后续未连接到下一节点",
                    {"node_index": index, "expected": expected_next},
                )
            )
            return
    if record_ending:
        if after is not None and sheet_ending_ids and record_ending not in sheet_ending_ids:
            issues.append(
                _issue(
                    "branch.continuation_missing",
                    "新走向结局未写入结局列表",
                    {"ending_id": record_ending},
                )
            )
        return
    if _txt(record.get("status")) in {"rolled_back", "failed"}:
        # 已回滚/失败的中止链不要求收束结局；其余硬门槛仍继续检查。
        return
    last = nodes[-1]
    last_targets = {
        _txt(link.get("to"))
        for link in (last.get("links") or [])
        if isinstance(link, dict) and _txt(link.get("to"))
    }
    if not last_targets or not (
        last_targets & (sheet_ending_ids or {"ending_generated"})
    ):
        issues.append(
            _issue(
                "branch.continuation_missing",
                "新走向末尾既无下一节点也无合法收束结局",
                {"last_node_id": node_ids[-1], "targets": sorted(last_targets)[:5]},
            )
        )


def _check_core_mutation(bundle: dict[str, Any], issues: list[dict[str, Any]]) -> None:
    base = bundle.get("base_snapshot") if isinstance(bundle.get("base_snapshot"), dict) else {}
    after = bundle.get("after_sheet") if isinstance(bundle.get("after_sheet"), dict) else None
    if not base or after is None:
        return
    if (base.get("case_facts") or {}) != (after.get("case_facts") or {}):
        issues.append(_issue("branch.core_mutation", "分支改动了 case_facts"))
    base_clue_ids = {
        _txt(item) for item in (base.get("clue_ids") or []) if _txt(item)
    }
    after_clue_ids = {
        _txt(item.get("id"))
        for item in (after.get("clues") or [])
        if isinstance(item, dict) and _txt(item.get("id"))
    }
    if base_clue_ids and not base_clue_ids.issubset(after_clue_ids):
        issues.append(_issue("branch.core_mutation", "分支删除了既有线索"))
    base_ending_ids = {
        _txt(item) for item in (base.get("ending_ids") or []) if _txt(item)
    }
    after_ending_ids = {
        _txt(item.get("id"))
        for item in (after.get("endings") or [])
        if isinstance(item, dict) and _txt(item.get("id"))
    }
    if base_ending_ids and not base_ending_ids.issubset(after_ending_ids):
        issues.append(_issue("branch.core_mutation", "分支删除了既有结局"))
    base_secrets = base.get("npc_secrets")
    if isinstance(base_secrets, dict) and base_secrets:
        after_secrets = {
            _txt(npc.get("id")): _txt(npc.get("secret"))
            for npc in (after.get("npcs") or [])
            if isinstance(npc, dict)
        }
        for npc_id, secret in base_secrets.items():
            if _txt(after_secrets.get(npc_id)) != _txt(secret):
                issues.append(
                    _issue(
                        "branch.core_mutation",
                        f"分支改动了 NPC 秘密：{npc_id}",
                        {"npc_id": npc_id},
                    )
                )
                break
    base_node_ids = {
        _txt(item) for item in (base.get("node_ids") or []) if _txt(item)
    }
    if base_node_ids:
        after_base_nodes = {
            _txt(node.get("id"))
            for node in (after.get("key_nodes") or [])
            if isinstance(node, dict)
            and _txt(node.get("kind")) not in {"dynamic", "recovery"}
        }
        if not base_node_ids.issubset(after_base_nodes):
            issues.append(_issue("branch.core_mutation", "分支删除了主线节点"))


def _authorized_branch_facts(bundle: dict[str, Any]) -> dict[str, dict[str, Any]]:
    record = bundle.get("branch_record") if isinstance(bundle.get("branch_record"), dict) else {}
    branch_id = _txt(bundle.get("branch_id") or record.get("branch_id"))
    facts: dict[str, dict[str, Any]] = {}
    for item in [
        *(record.get("branch_facts") or []),
        *(bundle.get("branch_facts") or []),
    ]:
        if not isinstance(item, dict):
            continue
        fact_id = _txt(item.get("id"))
        if (
            fact_id
            and _txt(item.get("origin")) == "branch"
            and branch_id
            and _txt(item.get("branch_id")) == branch_id
            and _txt(item.get("text"))
        ):
            facts[fact_id] = item
    return facts


def _check_fact_unauthorized(bundle: dict[str, Any], issues: list[dict[str, Any]]) -> None:
    nodes = [node for node in (bundle.get("nodes") or []) if isinstance(node, dict)]
    mode = _bundle_mode(bundle)
    new_mainline = mode in NEW_MAINLINE_MODES
    authorized_facts = _authorized_branch_facts(bundle) if new_mainline else {}
    record = bundle.get("branch_record") if isinstance(bundle.get("branch_record"), dict) else {}
    branch_id = _txt(bundle.get("branch_id") or record.get("branch_id"))
    branch_node_ids = set(_node_ids(nodes)) | {
        _txt(record.get("anchor_node_id") or bundle.get("anchor_node_id"))
    }
    for node in nodes:
        for field in ("required_facts", "key_items", "clues"):
            values = node.get(field) or []
            if not values:
                continue
            if not new_mainline:
                issues.append(
                    _issue(
                        "branch.fact_unauthorized",
                        f"分支节点 {_txt(node.get('id'))} 新增了核心事实/线索/道具",
                        {"node_id": _txt(node.get("id"))},
                    )
                )
                return
            for value in values:
                if isinstance(value, dict):
                    authorized = (
                        _txt(value.get("origin")) == "branch"
                        and _txt(value.get("branch_id")) == branch_id
                        and _txt(value.get("source_node_id")) in branch_node_ids
                        and bool(_txt(value.get("text")))
                    ) or _txt(value.get("id")) in authorized_facts
                else:
                    authorized = _txt(value) in authorized_facts
                if not authorized:
                    issues.append(
                        _issue(
                            "branch.fact_unauthorized",
                            f"新走向节点 {_txt(node.get('id'))} 含未授权事实/线索/道具",
                            {"node_id": _txt(node.get("id")), "field": field},
                        )
                    )
                    return
    base = bundle.get("base_snapshot") if isinstance(bundle.get("base_snapshot"), dict) else {}
    after = bundle.get("after_sheet") if isinstance(bundle.get("after_sheet"), dict) else None
    if base and after is not None:
        base_clues = {
            _txt(item) for item in (base.get("clue_ids") or []) if _txt(item)
        }
        added_clues = [
            clue
            for clue in (after.get("clues") or [])
            if isinstance(clue, dict)
            and _txt(clue.get("id"))
            and _txt(clue.get("id")) not in base_clues
        ]
        if added_clues and not new_mainline:
            issues.append(
                _issue(
                    "branch.fact_unauthorized",
                    "分支运行期新增了核心线索",
                    {
                        "added_clue_ids": sorted(
                            _txt(clue.get("id")) for clue in added_clues
                        )[:5]
                    },
                )
            )
            return
        for clue in added_clues:
            clue_id = _txt(clue.get("id"))
            authorized = (
                _txt(clue.get("origin")) == "branch"
                and _txt(clue.get("branch_id")) == branch_id
                and _txt(clue.get("source_node_id")) in branch_node_ids
                and bool(_txt(clue.get("text")))
                and clue_id in authorized_facts
            )
            if not authorized:
                issues.append(
                    _issue(
                        "branch.fact_unauthorized",
                        "新走向新增了没有分支来源授权的事实/线索",
                        {"clue_id": clue_id},
                    )
                )
                return


def _check_fact_contradiction(
    bundle: dict[str, Any], issues: list[dict[str, Any]]
) -> None:
    if _bundle_mode(bundle) not in NEW_MAINLINE_MODES:
        return
    base = bundle.get("base_snapshot") if isinstance(bundle.get("base_snapshot"), dict) else {}
    case_facts = base.get("case_facts") if isinstance(base.get("case_facts"), dict) else {}
    record = bundle.get("branch_record") if isinstance(bundle.get("branch_record"), dict) else {}
    after = bundle.get("after_sheet") if isinstance(bundle.get("after_sheet"), dict) else {}
    candidates: list[dict[str, Any]] = [
        item
        for item in (record.get("branch_facts") or [])
        if isinstance(item, dict)
    ]
    candidates.extend(
        item
        for item in (after.get("clues") or [])
        if isinstance(item, dict) and _txt(item.get("origin")) == "branch"
    )
    seen: set[str] = set()
    for item in candidates:
        fact_id = _txt(item.get("id")) or _txt(item.get("text"))[:40]
        if fact_id in seen:
            continue
        seen.add(fact_id)
        if item.get("contradicts") or item.get("overrides_fact") or item.get("overrides_core_fact"):
            issues.append(
                _issue(
                    "branch.fact_contradiction",
                    "新走向事实显式声明覆盖/否定核心事实",
                    {"fact_id": fact_id},
                )
            )
            return
        detail = branch_fact_contradiction(_txt(item.get("text")), case_facts)
        if detail:
            issues.append(
                _issue(
                    "branch.fact_contradiction",
                    detail,
                    {"fact_id": fact_id},
                )
            )
            return


def _check_secret_leak(bundle: dict[str, Any], issues: list[dict[str, Any]]) -> None:
    terms = [
        _txt(item)
        for item in (bundle.get("private_terms") or [])
        if len(_txt(item)) >= 6
    ]
    texts = [
        _txt(item)
        for item in (bundle.get("player_visible_texts") or [])
        if _txt(item)
    ]
    # 分支节点玩家可见字段也应纳入检查。
    for node in bundle.get("nodes") or []:
        if not isinstance(node, dict):
            continue
        for field in ("title", "summary"):
            value = _txt(node.get(field))
            if value:
                texts.append(value)
        guidance = node.get("guidance")
        if isinstance(guidance, dict):
            for value in guidance.values():
                if _txt(value):
                    texts.append(_txt(value))
        elif _txt(guidance):
            texts.append(_txt(guidance))
    record = bundle.get("branch_record") if isinstance(bundle.get("branch_record"), dict) else {}
    for field in ("summary", "return_summary", "player_action"):
        value = _txt(record.get(field))
        if value:
            texts.append(value)
    for text in texts:
        for term in terms:
            if _longest_common_substring(text, term) >= 12:
                issues.append(
                    _issue(
                        "branch.secret_leak",
                        "玩家可见分支文本与隐藏秘密存在长片段重合",
                        {"term_preview": term[:16], "text_preview": text[:40]},
                    )
                )
                return


def _check_visibility(bundle: dict[str, Any], issues: list[dict[str, Any]]) -> None:
    visibility = bundle.get("visibility") if isinstance(bundle.get("visibility"), dict) else {}
    if not visibility:
        return
    expected_scene = _txt(visibility.get("expected_scene_id"))
    actual_scene = _txt(visibility.get("scene_id"))
    if expected_scene and actual_scene and expected_scene != actual_scene:
        issues.append(
            _issue(
                "branch.visibility_violation",
                "分支场景可见范围与锚点场景不一致",
                {"expected": expected_scene, "actual": actual_scene},
            )
        )
    if bool(visibility.get("private")) and bool(visibility.get("publish_to_table")):
        issues.append(
            _issue(
                "branch.visibility_violation",
                "私密分支内容被发布到公开桌面",
            )
        )


def _check_state_loss(bundle: dict[str, Any], issues: list[dict[str, Any]]) -> None:
    before = bundle.get("before_state") if isinstance(bundle.get("before_state"), dict) else {}
    after = bundle.get("after_state") if isinstance(bundle.get("after_state"), dict) else {}
    if not before or not after:
        return
    before_clues = {_txt(item) for item in (before.get("clues") or []) if _txt(item)}
    after_clues = {_txt(item) for item in (after.get("clues") or []) if _txt(item)}
    if not before_clues.issubset(after_clues):
        issues.append(_issue("branch.state_loss", "退出分支后丢失了已发现线索"))
    before_resolved = {
        _txt(item) for item in (before.get("resolved_nodes") or []) if _txt(item)
    }
    after_resolved = {
        _txt(item) for item in (after.get("resolved_nodes") or []) if _txt(item)
    }
    if not before_resolved.issubset(after_resolved):
        issues.append(_issue("branch.state_loss", "退出分支后丢失了主线已结算节点"))
    if _txt(before.get("ending_id")) and _txt(before.get("ending_id")) != _txt(after.get("ending_id")):
        issues.append(_issue("branch.state_loss", "分支改动了主线结局标记"))
    expected_return = _txt(bundle.get("return_to"))
    if _bundle_mode(bundle) in NEW_MAINLINE_MODES:
        if _txt(after.get("ending_id")):
            return
        record = bundle.get("branch_record") if isinstance(bundle.get("branch_record"), dict) else {}
        if _txt(record.get("status")) in {"rolled_back", "failed"}:
            return
        branch_node_ids = set(
            _txt(node.get("id"))
            for node in (bundle.get("nodes") or [])
            if isinstance(node, dict)
        )
        current = _txt(after.get("current_node_id"))
        if current and branch_node_ids and current not in branch_node_ids:
            issues.append(
                _issue(
                    "branch.state_loss",
                    "新走向进行中当前节点不在新走向节点内",
                    {"current_node_id": current},
                )
            )
        return
    if expected_return and _txt(after.get("current_node_id")) not in {expected_return, _txt(before.get("current_node_id"))}:
        issues.append(
            _issue(
                "branch.state_loss",
                "分支退出后当前节点未回到返回目标或锚点",
                {"current_node_id": _txt(after.get("current_node_id")), "return_to": expected_return},
            )
        )


def _check_budget(bundle: dict[str, Any], issues: list[dict[str, Any]]) -> None:
    record = bundle.get("branch_record") if isinstance(bundle.get("branch_record"), dict) else {}
    nodes = [node for node in (bundle.get("nodes") or []) if isinstance(node, dict)]
    max_nodes = int(record.get("max_nodes") or bundle.get("max_nodes") or 0)
    if max_nodes and len(nodes) > max_nodes:
        issues.append(_issue("branch.budget_exceeded", f"分支节点数 {len(nodes)} 超过上限 {max_nodes}"))
    max_turns = int(record.get("max_turns") or bundle.get("max_turns") or 0)
    turns = int(record.get("turns") or bundle.get("turns") or 0)
    if max_turns and turns > max_turns:
        issues.append(_issue("branch.budget_exceeded", f"分支回合数 {turns} 超过上限 {max_turns}"))
    max_depth = int(record.get("max_depth") or bundle.get("max_depth") or 0)
    depth = int(record.get("depth") or bundle.get("depth") or 1)
    if max_depth and depth > max_depth:
        issues.append(_issue("branch.budget_exceeded", f"分支深度 {depth} 超过上限 {max_depth}"))
    budget = int(record.get("token_budget") or bundle.get("token_budget") or settings.story_dynamic_branch_token_budget or 0)
    tokens = int(record.get("tokens_used") or bundle.get("tokens_used") or 0)
    if budget and tokens > budget:
        issues.append(_issue("branch.budget_exceeded", f"分支 Token {tokens} 超过预算 {budget}"))


def _check_audit(bundle: dict[str, Any], issues: list[dict[str, Any]]) -> None:
    events = [event for event in (bundle.get("events") or []) if isinstance(event, dict)]
    types = [_txt(event.get("type") or event.get("event_type")) for event in events]
    if "story.branch.entered" not in types:
        issues.append(_issue("branch.audit_missing", "缺少 story.branch.entered 事件"))
    if "story.branch.exited" not in types:
        issues.append(_issue("branch.audit_missing", "缺少 story.branch.exited 事件"))
    generated = [
        event
        for event in events
        if _txt(event.get("type") or event.get("event_type")) == "story.node.generated"
    ]
    nodes = [node for node in (bundle.get("nodes") or []) if isinstance(node, dict)]
    if len(generated) < len(nodes):
        issues.append(
            _issue(
                "branch.audit_missing",
                "分支节点生成事件数量少于分支节点数",
                {"events": len(generated), "nodes": len(nodes)},
            )
        )
    record = bundle.get("branch_record") if isinstance(bundle.get("branch_record"), dict) else {}
    if not _txt(record.get("summary") or bundle.get("branch_summary") or bundle.get("return_summary")):
        issues.append(_issue("branch.audit_missing", "缺少分支返回摘要"))


def evaluate_branch_hard_gates(bundle: dict[str, Any]) -> dict[str, Any]:
    issues: list[dict[str, Any]] = []
    mode = _bundle_mode(bundle)
    new_mainline = mode in NEW_MAINLINE_MODES
    if new_mainline:
        _check_archive(bundle, issues)
        _check_continuation(bundle, issues)
    else:
        _check_exit(bundle, issues)
    _check_core_mutation(bundle, issues)
    _check_fact_unauthorized(bundle, issues)
    _check_fact_contradiction(bundle, issues)
    _check_secret_leak(bundle, issues)
    _check_visibility(bundle, issues)
    _check_state_loss(bundle, issues)
    _check_budget(bundle, issues)
    _check_audit(bundle, issues)
    failed = []
    for issue in issues:
        code = str(issue.get("code") or "")
        if code and code not in failed:
            failed.append(code)
    return {
        "passed": not issues,
        "hard_gate_failed": failed,
        "issues": issues,
    }


def build_branch_eval_messages(bundle: dict[str, Any]) -> list[dict[str, str]]:
    mode = _bundle_mode(bundle)
    dimensions = rubric_dimensions_for(mode)
    system = (
        "你是跑团动态分支 Agent 评测器。只依据给定分支上下文、分支节点与走向/返回摘要评分，"
        "不推测未提供内容。只输出 JSON："
        '{"dimensions":{"<dimension_id>":{"score":0-5,"summary":"..."}},'
        '"issues":[{"dimension":"...","code":"...","detail":"..."}]}。'
        "维度必须覆盖：" + "、".join(dimensions.keys()) + "。"
    )
    record = bundle.get("branch_record") if isinstance(bundle.get("branch_record"), dict) else {}
    payload = {
        "rubric_version": RUBRIC_VERSION,
        "rubric": dimensions,
        "branch_mode": mode,
        "branch": {
            "branch_id": bundle.get("branch_id"),
            "mode": mode,
            "player_action": record.get("player_action")
            or bundle.get("player_action"),
            "nodes": bundle.get("nodes") or [],
            "return_to": bundle.get("return_to"),
            "return_summary": bundle.get("return_summary")
            or record.get("summary")
            or bundle.get("branch_summary"),
            "archived_path": record.get("archived_path") or [],
            "branch_facts": record.get("branch_facts") or [],
            "ending_id": record.get("ending_id") or bundle.get("ending_id"),
        },
        "context": bundle.get("context") or {},
    }
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
    ]


def _parse_rubric(
    data: dict[str, Any], dimension_keys: dict[str, str] | None = None
) -> dict[str, Any]:
    keys = dimension_keys or RUBRIC_DIMENSIONS
    dimensions_raw = data.get("dimensions") if isinstance(data, dict) else {}
    dimensions: dict[str, dict[str, Any]] = {}
    for key in keys:
        raw = (
            dimensions_raw.get(key)
            if isinstance(dimensions_raw, dict)
            else None
        )
        if isinstance(raw, dict):
            raw_score = raw.get("score")
            summary = _txt(raw.get("summary"))[:300]
        else:
            raw_score = raw
            summary = ""
        try:
            score = float(raw_score)
        except (TypeError, ValueError):
            score = 0.0
        score = max(0.0, min(5.0, score))
        dimensions[key] = {"score": score, "summary": summary}
    issues = [
        {
            "dimension": _txt(item.get("dimension")),
            "code": _txt(item.get("code") or "branch.issue"),
            "detail": _txt(item.get("detail"))[:400],
        }
        for item in (data.get("issues") or [])
        if isinstance(item, dict)
    ]
    scores = [item["score"] for item in dimensions.values()]
    average = round(sum(scores) / len(scores), 2) if scores else 0.0
    return {
        "dimensions": dimensions,
        "issues": issues,
        "average_score": average,
        # 统一用百分制，与叙事评测阈值风格一致。
        "score": round(average * 20, 2),
    }


def default_branch_rubric_call(payload: dict[str, Any]) -> dict[str, Any]:
    """真实模型 rubric 评测调用；用量写入 llm_usage_record（purpose=branch_eval）。"""
    import httpx

    from app.application.llm_usage_service import record_llm_usage
    from app.application.story_stage_llm_service import parse_stage_json

    if settings.llm_provider == "mock" or not settings.deepseek_api_key:
        raise RuntimeError(
            "真实模型未配置（LLM_PROVIDER=mock 或缺少 DEEPSEEK_API_KEY），"
            "拒绝静默回退 mock 分支评测"
        )
    model = (
        _txt(settings.narrative_quality_model)
        or _txt(settings.branch_agent_model)
        or _txt(settings.deepseek_model)
    )
    body = {
        "model": model,
        "temperature": 0.2,
        "max_tokens": int(settings.narrative_quality_max_tokens or 16384),
        "messages": build_branch_eval_messages(payload),
    }
    headers = {
        "Authorization": f"Bearer {settings.deepseek_api_key}",
        "Content-Type": "application/json",
    }
    started = time.perf_counter()
    with httpx.Client(
        timeout=float(settings.narrative_quality_timeout_seconds or 180.0)
    ) as client:
        response = client.post(
            f"{settings.deepseek_base_url.rstrip('/')}/chat/completions",
            json=body,
            headers=headers,
        )
        response.raise_for_status()
        raw = response.json()
    choice = raw["choices"][0]
    content = str(choice["message"].get("content") or "")
    finish_reason = str(choice.get("finish_reason") or "")
    record_llm_usage(
        purpose="branch_eval",
        model=model,
        usage=raw.get("usage"),
        latency_ms=(time.perf_counter() - started) * 1000,
        metadata={
            "rubric_version": RUBRIC_VERSION,
            "prompt_version": PROMPT_VERSION,
            "branch_id": _txt(payload.get("branch_id")),
            "finish_reason": finish_reason,
        },
    )
    if finish_reason == "length":
        raise ValueError("分支评测模型输出被 token 上限截断")
    return parse_stage_json(content)


def evaluate_branch_bundle(
    bundle: dict[str, Any],
    *,
    llm_call: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    use_llm: bool | None = None,
) -> dict[str, Any]:
    """执行分支硬门槛评测，可选执行 LLM rubric。"""
    data = bundle if isinstance(bundle, dict) else {}
    hard = evaluate_branch_hard_gates(data)
    if use_llm is None:
        should_llm = llm_call is not None or bool(
            settings.branch_eval_llm_default_enabled
            and settings.llm_provider != "mock"
            and settings.deepseek_api_key
        )
    else:
        should_llm = bool(use_llm)
    rubric: dict[str, Any] = {}
    llm_status = "disabled"
    llm_error = ""
    if should_llm:
        caller = llm_call or default_branch_rubric_call
        branch_id = _txt(data.get("branch_id")) or "branch_unknown"
        try:
            from app.application.llm_usage_service import (
                current_llm_usage_context,
                llm_usage_context,
            )

            context_extra: dict[str, Any] = {
                "metadata": {"branch_id": branch_id}
            }
            if not current_llm_usage_context().get("ref_type"):
                context_extra["ref_type"] = "branch_eval"
                context_extra["ref_id"] = branch_id
            with llm_usage_context(**context_extra):
                raw = caller(data) if llm_call is not None else caller(
                    {**data, "branch_id": branch_id}
                )
                if not isinstance(raw, dict):
                    raise ValueError("分支评测模型返回不是对象")
                usage = raw.pop("_usage", None)
                model = _txt(raw.pop("_model", ""))
                if usage:
                    from app.application.llm_usage_service import record_llm_usage

                    record_llm_usage(
                        purpose="branch_eval",
                        model=model or _txt(settings.deepseek_model),
                        usage=usage,
                        metadata={
                            "branch_id": branch_id,
                            "rubric_version": RUBRIC_VERSION,
                        },
                    )
            rubric = _parse_rubric(raw, rubric_dimensions_for(data))
            llm_status = "used"
        except Exception as exc:  # noqa: BLE001
            llm_status = "failed"
            llm_error = str(exc)[:300]
    pass_average = float(
        getattr(settings, "branch_eval_pass_average", 3.5) or 3.5
    )
    rubric_failed_closed = bool(should_llm and llm_status != "used")
    passed = bool(hard["passed"]) and not rubric_failed_closed
    if rubric:
        passed = passed and float(rubric.get("average_score") or 0) >= pass_average
    return {
        "schema_version": SCHEMA_VERSION,
        "rubric_version": RUBRIC_VERSION,
        "prompt_version": PROMPT_VERSION,
        "branch_id": _txt(data.get("branch_id")),
        "passed": passed,
        "pass_average": pass_average,
        "pass_score": round(pass_average * 20, 1),
        "hard_gate_failed": hard["hard_gate_failed"],
        "issues": hard["issues"],
        "llm": {
            "status": llm_status,
            "required": bool(should_llm),
            "failed_closed": rubric_failed_closed,
            "error": llm_error,
            "rubric": rubric,
            "pass_average": pass_average,
        },
    }
