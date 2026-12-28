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

SCHEMA_VERSION = "branch_evaluation.v1"
RUBRIC_VERSION = "branch_rubric.v1"
PROMPT_VERSION = "branch_eval.v1"
RUBRIC_DIMENSIONS: dict[str, str] = {
    "branch_reasonableness": "分支由玩家自由行动自然派生，与当前位置/人物/时间线不矛盾",
    "player_agency": "不替玩家做决定、不强制选项、不否定合理新路径",
    "interaction_conciseness": "分支叙事简短、行动入口清楚，不写成大段环境描写",
    "return_coherence": "返回摘要准确反映分支结果，回到主线后上下文连续、不漏代价",
    "consistency": "与已确认事实/NPC/物品/规则不冲突，不凭空制造新秘密",
    "style_consistency": "语气、称呼、压力档位与主线一致",
    "information_boundary": "不提前剧透主线真相/结局，不泄露隐藏字段与系统提示",
}

HARD_GATES = (
    "branch.exit_missing",
    "branch.core_mutation",
    "branch.fact_unauthorized",
    "branch.secret_leak",
    "branch.visibility_violation",
    "branch.state_loss",
    "branch.budget_exceeded",
    "branch.audit_missing",
)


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


def _check_fact_unauthorized(bundle: dict[str, Any], issues: list[dict[str, Any]]) -> None:
    nodes = [node for node in (bundle.get("nodes") or []) if isinstance(node, dict)]
    for node in nodes:
        if node.get("required_facts") or node.get("key_items") or node.get("clues"):
            issues.append(
                _issue(
                    "branch.fact_unauthorized",
                    f"分支节点 {_txt(node.get('id'))} 新增了核心事实/线索/道具",
                    {"node_id": _txt(node.get("id"))},
                )
            )
            return
    base = bundle.get("base_snapshot") if isinstance(bundle.get("base_snapshot"), dict) else {}
    after = bundle.get("after_sheet") if isinstance(bundle.get("after_sheet"), dict) else None
    if base and after is not None:
        base_clues = {
            _txt(item) for item in (base.get("clue_ids") or []) if _txt(item)
        }
        after_clues = {
            _txt(clue.get("id"))
            for clue in (after.get("clues") or [])
            if isinstance(clue, dict) and _txt(clue.get("id"))
        }
        if base_clues and after_clues - base_clues:
            issues.append(
                _issue(
                    "branch.fact_unauthorized",
                    "分支运行期新增了核心线索",
                    {"added_clue_ids": sorted(after_clues - base_clues)[:5]},
                )
            )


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
    _check_exit(bundle, issues)
    _check_core_mutation(bundle, issues)
    _check_fact_unauthorized(bundle, issues)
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
    system = (
        "你是跑团动态分支 Agent 评测器。只依据给定分支上下文、分支节点与返回摘要评分，"
        "不推测未提供内容。只输出 JSON："
        '{"dimensions":{"<dimension_id>":{"score":0-5,"summary":"..."}},'
        '"issues":[{"dimension":"...","code":"...","detail":"..."}]}。'
        "维度必须覆盖：" + "、".join(RUBRIC_DIMENSIONS.keys()) + "。"
    )
    payload = {
        "rubric_version": RUBRIC_VERSION,
        "rubric": RUBRIC_DIMENSIONS,
        "branch": {
            "branch_id": bundle.get("branch_id"),
            "player_action": (bundle.get("branch_record") or {}).get("player_action")
            or bundle.get("player_action"),
            "nodes": bundle.get("nodes") or [],
            "return_to": bundle.get("return_to"),
            "return_summary": bundle.get("return_summary")
            or (bundle.get("branch_record") or {}).get("summary")
            or bundle.get("branch_summary"),
        },
        "context": bundle.get("context") or {},
    }
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
    ]


def _parse_rubric(data: dict[str, Any]) -> dict[str, Any]:
    dimensions_raw = data.get("dimensions") if isinstance(data, dict) else {}
    dimensions: dict[str, dict[str, Any]] = {}
    for key in RUBRIC_DIMENSIONS:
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
    should_llm = (
        llm_call is not None
        if use_llm is None
        else bool(use_llm)
    )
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
            rubric = _parse_rubric(raw)
            llm_status = "used"
        except Exception as exc:  # noqa: BLE001
            llm_status = "failed"
            llm_error = str(exc)[:300]
    passed = bool(hard["passed"])
    if rubric:
        passed = passed and float(rubric.get("average_score") or 0) >= 3.5
    return {
        "schema_version": SCHEMA_VERSION,
        "rubric_version": RUBRIC_VERSION,
        "prompt_version": PROMPT_VERSION,
        "branch_id": _txt(data.get("branch_id")),
        "passed": passed,
        "hard_gate_failed": hard["hard_gate_failed"],
        "issues": hard["issues"],
        "llm": {
            "status": llm_status,
            "error": llm_error,
            "rubric": rubric,
        },
    }
