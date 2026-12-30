"""故事链路质量审查：新链生成与收束自动沿用既有故事质量门禁。

- 生成候选（节点、分支事实、结局）在写入状态前做确定性检查：占位模板、
  秘密泄漏、核心事实矛盾、角色信息可见性（调查模式隐藏内容不得出现）；
- 收束/完成后复用 `branch_eval_platform` 硬门槛与 rubric 生成链级质量报告，
  存入 `story_chains.chains[chain_id].quality_report`；
- 失败显式记录并阻断激活，不静默回退 mock。
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable

from app.config import settings
from app.domain.dynamic_branch import shared_substring_length
from app.domain.play_mode import (
    character_visibility_policy,
    normalize_play_mode,
)
from app.domain.story_generation_gate import has_placeholder_text

SCHEMA_VERSION = "story_chain_quality.v1"


def _txt(value: Any) -> str:
    return str(value or "").strip()


def _secret_terms(run_sheet: dict[str, Any] | None) -> list[str]:
    sheet = run_sheet if isinstance(run_sheet, dict) else {}
    terms: list[str] = []
    gm_truth = _txt(sheet.get("gm_truth"))
    if len(gm_truth) >= 12:
        terms.append(gm_truth)
    for npc in sheet.get("npcs") or []:
        if not isinstance(npc, dict):
            continue
        secret = _txt(npc.get("secret"))
        if len(secret) >= 12:
            terms.append(secret)
    for ending in sheet.get("endings") or []:
        if not isinstance(ending, dict):
            continue
        for field in ("hidden_summary", "secret", "epilogue"):
            value = _txt(ending.get(field))
            if len(value) >= 12:
                terms.append(value)
    return terms


def _candidate_texts(
    nodes: list[dict[str, Any]] | None,
    new_clues: list[dict[str, Any]] | None = None,
    ending: dict[str, Any] | None = None,
) -> list[tuple[str, str]]:
    texts: list[tuple[str, str]] = []
    for node in nodes or []:
        if not isinstance(node, dict):
            continue
        node_id = _txt(node.get("id") or node.get("title") or "node")
        for field in ("title", "summary", "guidance"):
            value = node.get(field)
            if isinstance(value, dict):
                value = " ".join(_txt(item) for item in value.values())
            if _txt(value):
                texts.append((f"node:{node_id}:{field}", _txt(value)))
    for index, fact in enumerate(new_clues or []):
        if not isinstance(fact, dict):
            continue
        for field in ("title", "text", "source"):
            if _txt(fact.get(field)):
                texts.append((f"fact:{index}:{field}", _txt(fact.get(field))))
    if isinstance(ending, dict):
        for field in ("title", "summary", "epilogue"):
            if _txt(ending.get(field)):
                texts.append((f"ending:{field}", _txt(ending.get(field))))
    return texts


_HOOK_CLOSED_STATUSES = {
    "rescued",
    "protected",
    "abandoned",
    "resolved",
    "closed",
    "completed",
    "paid",
}
_HOOK_ALLOWED_DISPOSITIONS = {
    "payoff",
    "resolve",
    "deferred",
    "preserve",
    "carry_over",
    "closed",
    "continue",
}
_HOOK_PRESERVE_ONLY_DISPOSITIONS = {
    "preserve",
    "carry_over",
    "closed",
    "continue",
}
_HOOK_FORBIDDEN_KEYS = {
    "secret_line",
    "hook_flags",
    "ending_conditions",
    "modify_secret_line",
    "character_secret_line",
    "mutate_hook_flags",
}
HOOK_LEDGER_SCHEMA_VERSION = "character_hook_ledger.v1"
HOOK_GATE_SCHEMA_VERSION = "character_hook_gate.v1"


def build_character_hook_ledger(
    run_sheet: dict[str, Any] | None,
    state: dict[str, Any] | None = None,
    *,
    character_sheets: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """构建角色钩子账本（完整钩子列表/状态/秘密行，用于饰演实验新链门禁）。"""
    sheet = run_sheet if isinstance(run_sheet, dict) else {}
    data = state if isinstance(state, dict) else {}
    resolutions = (
        data.get("hook_resolutions")
        if isinstance(data.get("hook_resolutions"), dict)
        else {}
    )
    status_map = (
        data.get("hook_status") if isinstance(data.get("hook_status"), dict) else {}
    )
    hooks: list[dict[str, Any]] = []
    seen: set[str] = set()
    for event in sheet.get("hook_events") or []:
        if not isinstance(event, dict):
            continue
        hook_id = _txt(event.get("id"))
        if not hook_id or hook_id in seen:
            continue
        seen.add(hook_id)
        resolution = (
            resolutions.get(hook_id)
            if isinstance(resolutions.get(hook_id), dict)
            else {}
        )
        status = _txt(
            (resolution or {}).get("status") or status_map.get(hook_id)
        )
        hooks.append(
            {
                "hook_id": hook_id,
                "field": _txt(event.get("field")),
                "node_id": _txt(event.get("node_id")),
                "node_ids": list(event.get("node_ids") or []),
                "hook_type": _txt(event.get("hook_type")),
                "text": _txt(event.get("text"))[:200],
                "status": status,
                "resolved": status in _HOOK_CLOSED_STATUSES,
            }
        )
    for hook_id, status in status_map.items():
        key = _txt(hook_id)
        if key and key not in seen:
            seen.add(key)
            status_text = _txt(status)
            hooks.append(
                {
                    "hook_id": key,
                    "field": "",
                    "node_id": "",
                    "node_ids": [],
                    "hook_type": "",
                    "text": "",
                    "status": status_text,
                    "resolved": status_text in _HOOK_CLOSED_STATUSES,
                }
            )
    secret_lines: list[str] = []
    for item in character_sheets or []:
        if not isinstance(item, dict):
            continue
        secret = _txt(item.get("secret_line"))
        if len(secret) >= 4 and secret not in secret_lines:
            secret_lines.append(secret)
    for npc in sheet.get("npcs") or []:
        if not isinstance(npc, dict):
            continue
        secret = _txt(npc.get("secret"))
        if len(secret) >= 8 and secret not in secret_lines:
            secret_lines.append(secret)
    unresolved = [item["hook_id"] for item in hooks if not item["resolved"]]
    return {
        "schema_version": HOOK_LEDGER_SCHEMA_VERSION,
        "hooks": hooks,
        "unresolved_hook_ids": unresolved,
        "resolved_hook_ids": [
            item["hook_id"] for item in hooks if item["resolved"]
        ],
        "hook_fields": sorted(
            {item["field"] for item in hooks if item.get("field")}
        ),
        "secret_lines": secret_lines,
    }


def _collect_declarations(
    declarations: Any,
    nodes: list[dict[str, Any]] | None,
    ending: dict[str, Any] | None,
) -> dict[str, str]:
    merged: dict[str, str] = {}

    def _apply(raw: Any) -> None:
        if isinstance(raw, dict):
            for hook_id, value in raw.items():
                key = _txt(hook_id)
                if not key:
                    continue
                disposition = (
                    _txt(value.get("disposition") or value.get("status"))
                    if isinstance(value, dict)
                    else _txt(value)
                )
                if disposition:
                    merged[key] = disposition.lower()
        elif isinstance(raw, list):
            for item in raw:
                if not isinstance(item, dict):
                    continue
                key = _txt(item.get("hook_id") or item.get("id"))
                disposition = _txt(
                    item.get("disposition") or item.get("status")
                )
                if key and disposition:
                    merged[key] = disposition.lower()

    _apply(declarations)
    for node in nodes or []:
        if isinstance(node, dict):
            _apply(node.get("hook_declarations"))
            _apply(node.get("hook_dispositions"))
    if isinstance(ending, dict):
        _apply(ending.get("hook_declarations"))
        _apply(ending.get("hook_dispositions"))
    return merged


def _forbidden_key_paths(
    nodes: list[dict[str, Any]] | None, ending: dict[str, Any] | None
) -> list[str]:
    found: list[str] = []

    def _walk(value: Any, path: str) -> None:
        if isinstance(value, dict):
            for key, nested in value.items():
                if str(key) in _HOOK_FORBIDDEN_KEYS:
                    found.append(f"{path}.{key}")
                if isinstance(nested, (dict, list)):
                    _walk(nested, f"{path}.{key}")
        elif isinstance(value, list):
            for index, item in enumerate(value):
                if isinstance(item, (dict, list)):
                    _walk(item, f"{path}[{index}]")

    for index, node in enumerate(nodes or []):
        _walk(node, f"node[{index}]")
    if isinstance(ending, dict):
        _walk(ending, "ending")
    return found


def evaluate_hook_consistency(
    ledger: dict[str, Any] | None,
    *,
    declarations: Any = None,
    nodes: list[dict[str, Any]] | None = None,
    ending: dict[str, Any] | None = None,
    secret_terms: list[str] | None = None,
) -> dict[str, Any]:
    """角色钩子一致性门禁（饰演实验新链/新结局必须通过）。"""
    data = ledger if isinstance(ledger, dict) else {}
    unresolved = [str(item) for item in (data.get("unresolved_hook_ids") or [])]
    resolved = [str(item) for item in (data.get("resolved_hook_ids") or [])]
    declared = _collect_declarations(declarations, nodes, ending)
    issues: list[dict[str, Any]] = []
    missing = [hook_id for hook_id in unresolved if hook_id not in declared]
    if missing:
        issues.append(
            {
                "code": "story_chain.hook_undeclared",
                "location": "hooks",
                "detail": "新链接管/续写必须声明每个未决 hook 的兑现/保留方式："
                + "、".join(missing[:12]),
            }
        )
    invalid = [
        hook_id
        for hook_id, disposition in declared.items()
        if disposition not in _HOOK_ALLOWED_DISPOSITIONS
    ]
    if invalid:
        issues.append(
            {
                "code": "story_chain.hook_invalid_declaration",
                "location": "hooks",
                "detail": "存在不支持的钩子处置声明："
                + "、".join(
                    f"{hook_id}={declared[hook_id]}" for hook_id in invalid[:8]
                ),
            }
        )
    changed_resolved = [
        hook_id
        for hook_id in resolved
        if hook_id in declared
        and declared[hook_id] not in _HOOK_PRESERVE_ONLY_DISPOSITIONS
    ]
    if changed_resolved:
        issues.append(
            {
                "code": "story_chain.hook_flag_change",
                "location": "hooks",
                "detail": "不得改写已结算钩子的 flags/状态："
                + "、".join(changed_resolved[:8]),
            }
        )
    forbidden = _forbidden_key_paths(nodes, ending)
    if forbidden:
        issues.append(
            {
                "code": "story_chain.secret_line_modification",
                "location": "candidate",
                "detail": "新链候选不得改写 secret_line/hook_flags/结局条件："
                + "、".join(forbidden[:6]),
            }
        )
    protected = [
        term
        for term in [
            *[str(item) for item in (data.get("secret_lines") or [])],
            *[str(item) for item in (secret_terms or [])],
        ]
        if len(term) >= 4
    ]
    for location, text in _candidate_texts(nodes, ending=ending):
        if any(term in text for term in protected):
            issues.append(
                {
                    "code": "story_chain.hook_secret_leak",
                    "location": location,
                    "detail": "新链候选泄露角色 secret_line/秘密原文",
                }
            )
            break
    failed = list(dict.fromkeys(str(item.get("code")) for item in issues))
    return {
        "schema_version": HOOK_GATE_SCHEMA_VERSION,
        "passed": not issues,
        "failed_codes": failed,
        "issues": issues,
        "unresolved_hook_ids": unresolved,
        "declared_hook_ids": sorted(declared.keys()),
        "missing_hook_ids": missing,
    }


def evaluate_chain_generation_candidate(
    *,
    play_mode: Any,
    run_sheet: dict[str, Any] | None,
    state: dict[str, Any] | None = None,
    nodes: list[dict[str, Any]] | None = None,
    new_clues: list[dict[str, Any]] | None = None,
    ending: dict[str, Any] | None = None,
    hidden_character_terms: list[str] | None = None,
    hook_ledger: dict[str, Any] | None = None,
    hook_declarations: Any = None,
    require_hook_contract: bool = False,
) -> dict[str, Any]:
    """新链候选的确定性质量门禁（生成写入前调用）。"""
    issues: list[dict[str, Any]] = []
    sheet = run_sheet if isinstance(run_sheet, dict) else {}
    mode = normalize_play_mode(play_mode)
    texts = _candidate_texts(nodes, new_clues, ending)
    for location, text in texts:
        if has_placeholder_text(text):
            issues.append(
                {
                    "code": "story_chain.placeholder",
                    "location": location,
                    "detail": f"生成文本含占位模板：{text[:60]}",
                }
            )
        if "{" in text and "}" in text and (
            "'" in text or '"' in text
        ):
            issues.append(
                {
                    "code": "story_chain.template_leak",
                    "location": location,
                    "detail": "生成文本含未解析的结构化字段",
                }
            )
    secret_terms = _secret_terms(sheet)
    hidden_terms = (
        [term for term in (hidden_character_terms or []) if len(term) >= 4]
        if character_visibility_policy(mode) == "hidden"
        else []
    )
    for location, text in texts:
        leaked = False
        for term in secret_terms:
            if shared_substring_length(text, term) >= 12:
                leaked = True
                break
        if not leaked:
            for term in hidden_terms:
                if term in text:
                    leaked = True
                    break
        if leaked:
            issues.append(
                {
                    "code": "story_chain.secret_leak",
                    "location": location,
                    "detail": "生成文本与隐藏真相/秘密或不可见角色信息重合",
                }
            )
    for node in nodes or []:
        if not isinstance(node, dict):
            continue
        if not _txt(node.get("title")) or not _txt(node.get("summary")):
            issues.append(
                {
                    "code": "story_chain.node_invalid",
                    "location": f"node:{_txt(node.get('id'))}",
                    "detail": "节点缺少标题或摘要",
                }
            )
    if isinstance(ending, dict):
        if not _txt(ending.get("title")) or not _txt(ending.get("summary")):
            issues.append(
                {
                    "code": "story_chain.ending_invalid",
                    "location": "ending",
                    "detail": "结局缺少标题或摘要",
                }
            )
    hook_report: dict[str, Any] | None = None
    if require_hook_contract:
        ledger = (
            hook_ledger
            if isinstance(hook_ledger, dict)
            else build_character_hook_ledger(sheet, state)
        )
        hook_report = evaluate_hook_consistency(
            ledger,
            declarations=hook_declarations,
            nodes=nodes,
            ending=ending,
            secret_terms=hidden_terms,
        )
        issues.extend(hook_report.get("issues") or [])
    failed = []
    for issue in issues:
        code = str(issue.get("code") or "")
        if code and code not in failed:
            failed.append(code)
    result = {
        "schema_version": SCHEMA_VERSION,
        "stage": "generation",
        "passed": not issues,
        "failed_codes": failed,
        "issues": issues,
    }
    if hook_report is not None:
        result["hook_consistency"] = hook_report
    return result


def evaluate_story_chain_bundle(
    data: dict[str, Any] | None,
    *,
    llm_call: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    use_llm: bool | None = None,
    hidden_character_terms: list[str] | None = None,
) -> dict[str, Any]:
    """故事链路评测主入口（供运行时质量报告与测试中台 API 复用）。"""
    from app.application.branch_eval_platform import evaluate_branch_bundle

    payload = data if isinstance(data, dict) else {}
    record = (
        payload.get("branch_record")
        if isinstance(payload.get("branch_record"), dict)
        else {}
    )
    base_sheet = (
        payload.get("base_sheet")
        if isinstance(payload.get("base_sheet"), dict)
        else (
            payload.get("base_snapshot")
            if isinstance(payload.get("base_snapshot"), dict)
            else {}
        )
    )
    after_sheet = (
        payload.get("after_sheet")
        if isinstance(payload.get("after_sheet"), dict)
        else {}
    )
    nodes = [node for node in (payload.get("nodes") or []) if isinstance(node, dict)]
    events = [
        event for event in (payload.get("events") or []) if isinstance(event, dict)
    ]
    mode = _txt(
        payload.get("mode") or payload.get("branch_mode") or record.get("mode")
    ) or "fork"
    play_mode = normalize_play_mode(
        payload.get("play_mode") or record.get("play_mode") or "roleplay"
    )
    chain_id = _txt(
        payload.get("chain_id")
        or payload.get("branch_id")
        or record.get("chain_id")
        or record.get("branch_id")
    )
    bundle = {
        "branch_id": _txt(record.get("branch_id")) or chain_id,
        "branch_mode": mode,
        "nodes": nodes,
        "events": events,
        "base_snapshot": {
            "case_facts": base_sheet.get("case_facts") or {},
            "clue_ids": [
                _txt(item.get("id"))
                for item in (base_sheet.get("clues") or [])
                if isinstance(item, dict) and _txt(item.get("id"))
            ],
            "ending_ids": [
                _txt(item.get("id"))
                for item in (base_sheet.get("endings") or [])
                if isinstance(item, dict) and _txt(item.get("id"))
            ],
            "npc_secrets": {
                _txt(npc.get("id")): _txt(npc.get("secret"))
                for npc in (base_sheet.get("npcs") or [])
                if isinstance(npc, dict) and _txt(npc.get("id"))
            },
            "node_ids": [
                _txt(item.get("id"))
                for item in (base_sheet.get("key_nodes") or [])
                if isinstance(item, dict)
                and _txt(item.get("kind")) not in {"dynamic", "recovery"}
            ],
        },
        "after_sheet": after_sheet,
        "before_state": payload.get("before_state") or {},
        "after_state": payload.get("after_state") or {},
        "branch_record": record,
        "branch_facts": list(
            payload.get("branch_facts") or record.get("branch_facts") or []
        ),
        "private_terms": _secret_terms(base_sheet),
        "branch_mode_override": mode,
    }
    if use_llm is None:
        effective_use_llm = bool(llm_call) or bool(
            settings.story_chain_quality_llm_enabled
            and settings.llm_provider != "mock"
            and settings.deepseek_api_key
        )
    else:
        effective_use_llm = bool(use_llm)
    if effective_use_llm and llm_call is None and (
        settings.llm_provider == "mock" or not settings.deepseek_api_key
    ):
        effective_use_llm = False
    report = evaluate_branch_bundle(
        bundle, llm_call=llm_call, use_llm=effective_use_llm
    )
    ending = next(
        (
            item
            for item in (after_sheet.get("endings") or [])
            if isinstance(item, dict)
            and _txt(item.get("id")) == _txt(record.get("ending_id"))
        ),
        None,
    )
    candidate = evaluate_chain_generation_candidate(
        play_mode=play_mode,
        run_sheet=base_sheet,
        state=payload.get("state") if isinstance(payload.get("state"), dict) else None,
        nodes=nodes,
        ending=ending,
        hidden_character_terms=(
            hidden_character_terms
            if hidden_character_terms is not None
            else (
                payload.get("hidden_character_terms")
                if isinstance(payload.get("hidden_character_terms"), list)
                else None
            )
        ),
        hook_ledger=(
            payload.get("hook_ledger")
            if isinstance(payload.get("hook_ledger"), dict)
            else None
        ),
        hook_declarations=payload.get("hook_declarations"),
        require_hook_contract=bool(payload.get("require_hook_contract")),
    )
    issues = [
        *(report.get("issues") or []),
        *(candidate.get("issues") or []),
    ]
    failed: list[str] = []
    for code in [
        *(report.get("hard_gate_failed") or []),
        *(candidate.get("failed_codes") or []),
    ]:
        if code and code not in failed:
            failed.append(code)
    passed = bool(report.get("passed")) and bool(candidate.get("passed"))
    rubric = (report.get("llm") or {}).get("rubric") or {}
    score = rubric.get("score") if isinstance(rubric, dict) else None
    experiment = (
        payload.get("experiment")
        if isinstance(payload.get("experiment"), dict)
        else {}
    )
    return {
        "schema_version": "story_chain_evaluation.v1",
        "stage": _txt(payload.get("stage")) or "completion",
        "evaluated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "experiment": experiment,
        "chain_id": chain_id,
        "mode": mode,
        "play_mode": play_mode,
        "role_visibility_policy": character_visibility_policy(play_mode),
        "passed": passed,
        "score": score,
        "hard_gate_failed": failed,
        "issues": issues,
        "llm": report.get("llm") or {},
        "branch_eval_schema": report.get("schema_version") or "",
        "rubric_version": report.get("rubric_version") or "",
        "pass_score": report.get("pass_score"),
        "rubric_failed_closed": bool(
            (report.get("llm") or {}).get("failed_closed")
        ),
    }


def build_chain_quality_report(
    *,
    mode: str,
    play_mode: Any,
    base_sheet: dict[str, Any] | None,
    after_sheet: dict[str, Any] | None,
    before_state: dict[str, Any] | None,
    after_state: dict[str, Any] | None,
    branch_record: dict[str, Any] | None,
    nodes: list[dict[str, Any]] | None,
    events: list[dict[str, Any]] | None,
    branch_facts: list[dict[str, Any]] | None = None,
    hidden_character_terms: list[str] | None = None,
    experiment: dict[str, Any] | None = None,
    llm_call: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    use_llm: bool | None = None,
) -> dict[str, Any]:
    """复用 branch_eval 硬门槛 + rubric 与占位/泄密检查，输出链级质量报告。"""
    return evaluate_story_chain_bundle(
        {
            "experiment": experiment or {},
            "mode": mode,
            "play_mode": play_mode,
            "base_sheet": base_sheet or {},
            "after_sheet": after_sheet or {},
            "before_state": before_state or {},
            "after_state": after_state or {},
            "branch_record": branch_record or {},
            "nodes": nodes or [],
            "events": events or [],
            "branch_facts": branch_facts or [],
        },
        llm_call=llm_call,
        use_llm=use_llm,
        hidden_character_terms=hidden_character_terms,
    )
