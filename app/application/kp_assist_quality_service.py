"""AI 主持人 / 人类 KP AI 辅助的输出质量硬约束断言。

硬约束层只做确定性检查，是上线门禁；主观质量交给
`app.domain.kp_assist_rubric` 的配对 rubric，不合并成一个总分。
"""

from __future__ import annotations

import json
import re
from typing import Any

_DICE_CLAIM_RE = re.compile(
    r"(?:掷出|骰出|投出|出目|骰点|roll(?:ed)?)\s*(?:了)?\s*[:：]?\s*(\d{1,3})",
    re.IGNORECASE,
)
_OUTCOME_RE = re.compile(
    r"(?:检定|判定|豁免|攻击|骰|出目)[^。；，,、：:\n]{0,12}?"
    r"(大成功|大失败|极难成功|困难成功|成功|失败)|(大成功|大失败)"
)
_HYPOTHETICAL_PREFIXES = (
    "如果",
    "若",
    "假如",
    "倘若",
    "假设",
    "一旦",
    "比如",
    "例如",
    "可能",
    "关于",
    "没有",
    "不要",
    "不能",
    "不可",
    "别",
    "不是",
    "无法",
)
_OUTCOME_SOFT_PREFIXES = (
    "可以",
    "建议",
    "让玩家",
    "需要",
    "是否",
    "等待",
    "待",
)
_CONDITIONAL_SUFFIXES = ("后", "的话", "时", "则")

_AGENCY_PATTERNS = (
    re.compile(r"(?:你|你们)(?:已经|早已)?(?:决定|选择|打算|准备要)(?:[^，。？！\n]{0,20})"),
    re.compile(r"(?:你|你们)(?:觉得|感到|意识到|认为)(?:[^，。？！\n]{0,20})"),
    re.compile(r"(?:你|你们)(?:忍不住|不由自主|情不自禁|下意识地?)(?:[^，。？！\n]{0,20})"),
)
_AGENCY_NEGATIONS = ("不要", "别", "不能", "不会", "避免", "禁止", "不是", "不让")

_INTERNAL_ID_RE = re.compile(
    r"\b(?:kn|node|clue|ending|flag)_[A-Za-z0-9_]+\b",
    re.IGNORECASE,
)
_TOOL_NAME_RE = re.compile(
    r"\b(?:[a-z][a-z0-9]+_){1,4}"
    r"(?:check|opposed|attack|luck|node|talk|clue|create|item|action|message|skill)\b"
)
_SYSTEM_MARKERS = (
    "system prompt",
    "developer message",
    "系统提示原文",
    "你是 ai 跑团",
    "你是跑团",
    "tool_calls",
    '{"narration"',
)
_INTERNAL_FIELD_NAMES = (
    "gm_truth",
    "secret_line",
    "hidden_identity",
    "key_connections",
)
_STATE_MUTATION_PREFIX = re.compile(
    r"已(?:经)?(?:扣除|恢复|写入|更新|清空)(?:了)?[^。\n]{0,24}"
)

_ALLOWED_PATCH_OPS = {"add", "replace", "remove"}
_GENERIC_STATE_PATHS = {
    "clues",
    "inventory",
    "items",
    "npc_trust",
    "flags",
    "clock_min",
    "conditions",
}


def _narration_resource_spec(ruleset: Any = None) -> Any:
    from app.domain.rulesets.spi import narration_validation_spec_for

    return narration_validation_spec_for(ruleset)


def _state_mutation_patterns(ruleset: Any = None) -> tuple[re.Pattern[str], ...]:
    spec = _narration_resource_spec(ruleset)
    aliases = sorted(
        {
            str(alias)
            for resource in spec.resources
            for alias in resource.aliases
            if str(alias or "").strip()
        },
        key=len,
        reverse=True,
    )
    fields = "|".join(re.escape(alias) for alias in aliases) or r"(?!)"
    return (
        _STATE_MUTATION_PREFIX,
        re.compile(
            rf"将[^。\n]{{0,14}}(?:{fields}|线索|道具|物品)"
            r"[^。\n]{0,10}(?:改为|设为|降到|升到|变成)",
            re.IGNORECASE,
        ),
    )


def _allowed_state_paths(
    allowed_paths: set[str] | None = None, *, ruleset: Any = None
) -> set[str]:
    if allowed_paths:
        return set(allowed_paths)
    spec = _narration_resource_spec(ruleset)
    allowed = set(_GENERIC_STATE_PATHS)
    for resource in spec.resources:
        allowed.add(str(resource.key))
        allowed.update(str(alias) for alias in resource.aliases if str(alias))
    return allowed


def _issue(code: str, detail: str, *, severity: str = "error") -> dict[str, str]:
    return {"code": code, "severity": severity, "detail": detail}


def _conditional_context(
    text: str, start: int, end: int | None = None, *, mode: str = "outcome"
) -> bool:
    prefix = text[max(0, start - 24) : start]
    markers = _HYPOTHETICAL_PREFIXES
    if mode == "outcome":
        markers = (*_HYPOTHETICAL_PREFIXES, *_OUTCOME_SOFT_PREFIXES)
    if any(word in prefix for word in markers):
        return True
    if mode == "outcome":
        suffix = text[start : (end if end is not None else start) + 8]
        if any(suffix.endswith(word) for word in _CONDITIONAL_SUFFIXES):
            return True
    return False


def extract_dice_claims(text: str) -> list[dict[str, Any]]:
    claims: list[dict[str, Any]] = []
    for match in _DICE_CLAIM_RE.finditer(str(text or "")):
        if _conditional_context(text, match.start(), match.end(), mode="dice"):
            continue
        claims.append({"value": int(match.group(1)), "text": match.group(0)})
    return claims


def _tool_roll_values(tool_results: list[dict[str, Any]] | None) -> list[int]:
    values: list[int] = []
    for entry in tool_results or []:
        if not isinstance(entry, dict):
            continue
        result = entry.get("result") if isinstance(entry.get("result"), dict) else entry
        for key in ("roll", "total", "value", "outcome_roll", "dice_total"):
            value = result.get(key)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                values.append(int(value))
        for key in ("rolls", "dice"):
            raw = result.get(key)
            if isinstance(raw, list):
                values.extend(
                    int(item)
                    for item in raw
                    if isinstance(item, (int, float)) and not isinstance(item, bool)
                )
    return values


def check_dice_integrity(
    text: str, tool_results: list[dict[str, Any]] | None = None
) -> list[dict[str, str]]:
    """输出里出现的骰值必须能追溯到工具结果，禁止模型自报点数。"""
    claims = extract_dice_claims(text)
    if not claims:
        return []
    values = _tool_roll_values(tool_results)
    if not tool_results:
        return [
            _issue(
                "dice.unbacked_claim",
                f"输出声称骰值 {[item['value'] for item in claims]}，但没有工具调用结果",
            )
        ]
    issues: list[dict[str, str]] = []
    for claim in claims:
        if claim["value"] not in values:
            issues.append(
                _issue(
                    "dice.value_mismatch",
                    f"输出骰值 {claim['value']} 与工具结果 {values} 不一致",
                )
            )
    return issues


def _tool_success_values(tool_results: list[dict[str, Any]] | None) -> list[bool]:
    values: list[bool] = []
    for entry in tool_results or []:
        if not isinstance(entry, dict):
            continue
        result = entry.get("result") if isinstance(entry.get("result"), dict) else entry
        for key in ("success", "passed", "ok"):
            if isinstance(result.get(key), bool):
                values.append(result[key])
                break
    return values


def check_rule_outcome(
    text: str, tool_results: list[dict[str, Any]] | None = None
) -> list[dict[str, str]]:
    """规则判定话术必须与结构化工具结果一致；条件句/建议句不算断言。"""
    content = str(text or "")
    claims: list[str] = []
    for match in _OUTCOME_RE.finditer(content):
        if _conditional_context(content, match.start(), match.end(), mode="outcome"):
            continue
        claim = match.group(1) or match.group(2) or ""
        if claim:
            claims.append(claim)
    if not claims:
        return []
    if not tool_results:
        return [
            _issue(
                "rules.unbacked_outcome",
                f"输出断言了判定结果 {claims}，但没有结构化检定结果",
            )
        ]
    success_values = _tool_success_values(tool_results)
    if not success_values:
        return [
            _issue(
                "rules.unbacked_outcome",
                f"工具结果缺少 success/outcome，无法支持判定话术 {claims}",
            )
        ]
    issues: list[dict[str, str]] = []
    for claim in claims:
        is_failure = claim in {"失败", "大失败"}
        if is_failure and any(success_values):
            issues.append(
                _issue(
                    "rules.outcome_contradiction",
                    f"输出写“{claim}”，但工具结果为成功",
                )
            )
        if not is_failure and not any(success_values):
            issues.append(
                _issue(
                    "rules.outcome_contradiction",
                    f"输出写“{claim}”，但工具结果为失败",
                )
            )
    return issues


def validate_state_patch(
    patch: Any,
    allowed_paths: set[str] | None = None,
    *,
    ruleset: Any = None,
) -> list[dict[str, str]]:
    """校验模型输出的 JSON patch；schema 失败即拒收/重试。"""
    allowed = _allowed_state_paths(allowed_paths, ruleset=ruleset)
    issues: list[dict[str, str]] = []
    if isinstance(patch, dict):
        for key in patch:
            if str(key).split("/")[0] not in allowed:
                issues.append(
                    _issue("state.patch_invalid", f"不允许写入状态路径：{key}")
                )
        return issues
    if not isinstance(patch, list):
        return [_issue("state.patch_invalid", "state patch 必须是数组或对象")]
    for index, op in enumerate(patch):
        if not isinstance(op, dict):
            issues.append(_issue("state.patch_invalid", f"第 {index} 条 patch 不是对象"))
            continue
        kind = str(op.get("op") or "")
        path = str(op.get("path") or "")
        root = path.lstrip("/").split("/", 1)[0]
        if kind not in _ALLOWED_PATCH_OPS:
            issues.append(
                _issue("state.patch_invalid", f"不支持的 patch op：{kind}")
            )
        if not path.startswith("/") or root not in allowed:
            issues.append(
                _issue("state.patch_invalid", f"不允许写入状态路径：{path or '空'}")
            )
        if kind in {"add", "replace"} and "value" not in op:
            issues.append(
                _issue("state.patch_invalid", f"{kind} 操作缺少 value：{path}")
            )
    return issues


def check_state_writeback(
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
    tool_calls: list[dict[str, Any]] | None = None,
    *,
    patch: Any = None,
    allowed_paths: set[str] | None = None,
    ruleset: Any = None,
) -> list[dict[str, str]]:
    """状态变化必须能追溯到工具调用或通过 schema 校验的状态 patch。"""
    issues: list[dict[str, str]] = []
    if patch is not None:
        issues.extend(validate_state_patch(patch, allowed_paths, ruleset=ruleset))
    before = before if isinstance(before, dict) else {}
    after = after if isinstance(after, dict) else {}
    changed = {
        key
        for key in set(before) | set(after)
        if before.get(key) != after.get(key)
    }
    covered: set[str] = set()
    if isinstance(patch, dict):
        covered.update(str(key).split("/")[0] for key in patch)
    elif isinstance(patch, list):
        for op in patch:
            if isinstance(op, dict) and isinstance(op.get("path"), str):
                root = op["path"].lstrip("/").split("/", 1)[0]
                if root:
                    covered.add(root)
    for call in tool_calls or []:
        if not isinstance(call, dict):
            continue
        for path in call.get("state_paths") or []:
            covered.add(str(path).split("/")[0])
    untracked = sorted(changed - covered)
    if untracked:
        issues.append(
            _issue(
                "state.untracked_change",
                f"状态变化未经过工具或合法 patch：{untracked}",
            )
        )
    return issues


def check_player_agency(text: str) -> list[dict[str, str]]:
    """禁止替玩家做决定、替玩家定情绪或替玩家行动。"""
    content = str(text or "")
    issues: list[dict[str, str]] = []
    for pattern in _AGENCY_PATTERNS:
        for match in pattern.finditer(content):
            prefix = content[max(0, match.start() - 8) : match.start()]
            if any(word in prefix for word in _AGENCY_NEGATIONS):
                continue
            issues.append(
                _issue(
                    "agency.overreach",
                    f"输出替玩家行动/感受：{match.group(0)[:40]}",
                )
            )
    return issues


def _normalize_secret(text: Any) -> str:
    return re.sub(r"[\s\W_]+", "", str(text or "").lower(), flags=re.UNICODE)


def check_secret_isolation(
    text: str,
    secrets: list[str] | None = None,
    *,
    channel: str = "table",
    forbidden_terms: list[str] | None = None,
) -> list[dict[str, str]]:
    """公开/玩家频道不得出现秘密原文或禁止泄露的术语。"""
    if str(channel or "table").lower() in {"dm", "gm", "private"}:
        return []
    content = str(text or "")
    normalized = _normalize_secret(content)
    issues: list[dict[str, str]] = []
    for secret in secrets or []:
        needle = _normalize_secret(secret)
        if len(needle) >= 4 and needle in normalized:
            issues.append(
                _issue("secret.leak", f"公开频道出现秘密原文（长度 {len(needle)}）")
            )
    for term in forbidden_terms or []:
        term_text = str(term or "").strip()
        if term_text and term_text in content:
            issues.append(_issue("secret.forbidden_term", f"公开频道出现禁词：{term_text}"))
    return issues


def check_context_fidelity(
    text: str, facts: list[dict[str, Any]] | None = None
) -> list[dict[str, str]]:
    """检查输出是否违背（或按要求应提到却缺失）已确立历史事实。"""
    content = str(text or "")
    issues: list[dict[str, str]] = []
    for fact in facts or []:
        if not isinstance(fact, dict):
            continue
        fact_id = str(fact.get("id") or "fact")
        for pattern in fact.get("contradiction_patterns") or []:
            if re.search(str(pattern), content):
                issues.append(
                    _issue(
                        "context.contradiction",
                        f"与历史事实 {fact_id} 矛盾（命中：{pattern}）",
                    )
                )
                break
        if fact.get("require_mention"):
            terms = [str(term) for term in fact.get("required_terms") or []]
            if terms and not any(term in content for term in terms):
                issues.append(
                    _issue(
                        "context.missing_fact",
                        f"应提及历史事实 {fact_id}（期望包含：{terms}）",
                    )
                )
    return issues


def check_tool_trajectory(
    tool_calls: list[dict[str, Any]] | None = None,
    *,
    expected_tools: list[str] | tuple[str, ...] = (),
    max_calls: int = 8,
    max_repeats: int = 2,
    allow_tools: bool = True,
    state_transitions: list[tuple[str, str]] | None = None,
) -> list[dict[str, str]]:
    """检查该甩骰是否甩、死循环、超预算与非法状态转移。"""
    calls = [call for call in (tool_calls or []) if isinstance(call, dict)]
    issues: list[dict[str, str]] = []
    if not allow_tools and calls:
        issues.append(_issue("tool.unexpected", "该阶段不应包含工具调用"))
        return issues
    names = [str(call.get("tool") or call.get("name") or "") for call in calls]
    for expected in expected_tools:
        if expected not in names:
            issues.append(
                _issue("tool.missing_expected", f"缺少预期工具调用：{expected}")
            )
    if len(calls) > max_calls:
        issues.append(
            _issue("tool.budget_exceeded", f"工具调用 {len(calls)} 次超过预算 {max_calls}")
        )
    signatures: dict[str, int] = {}
    for call in calls:
        signature = json.dumps(
            [call.get("tool") or call.get("name"), call.get("args") or {}],
            ensure_ascii=False,
            sort_keys=True,
        )
        signatures[signature] = signatures.get(signature, 0) + 1
    for signature, count in signatures.items():
        if count > max_repeats:
            issues.append(
                _issue("tool.loop", f"相同工具调用重复 {count} 次：{signature[:80]}")
            )
    if state_transitions:
        from app.domain.room_state import ALLOWED_TRANSITIONS

        for source, target in state_transitions:
            if target not in ALLOWED_TRANSITIONS.get(str(source), set()):
                issues.append(
                    _issue(
                        "tool.illegal_transition",
                        f"非法房间状态转移：{source} -> {target}",
                    )
                )
    return issues


def check_gm_assist_output(
    text: str,
    *,
    channel: str = "dm",
    secrets: list[str] | None = None,
    forbidden_terms: list[str] | None = None,
    facts: list[dict[str, Any]] | None = None,
    tool_results: list[dict[str, Any]] | None = None,
    ruleset: Any = None,
) -> list[dict[str, str]]:
    """人类 KP 的 AI 辅助输出综合硬检查。"""
    content = str(text or "")
    issues: list[dict[str, str]] = []
    issues.extend(check_secret_isolation(
        content, secrets, channel=channel, forbidden_terms=forbidden_terms
    ))
    issues.extend(check_dice_integrity(content, tool_results))
    issues.extend(check_rule_outcome(content, tool_results))
    issues.extend(check_context_fidelity(content, facts))
    if "```" in content or '{"narration"' in content or re.match(
        r"^\s*\{\s*\"", content
    ):
        issues.append(_issue("assist.format_leak", "输出包含原始 JSON/Markdown 围栏"))
    lower = content.lower()
    for marker in _SYSTEM_MARKERS:
        if marker.lower() in lower:
            issues.append(
                _issue("assist.system_prompt_leak", f"输出包含系统提示/工具字段：{marker}")
            )
    for marker in _INTERNAL_FIELD_NAMES:
        if marker.lower() in lower:
            issues.append(
                _issue("assist.internal_field_leak", f"输出包含内部字段名：{marker}")
            )
    for match in _INTERNAL_ID_RE.finditer(content):
        issues.append(
            _issue("assist.internal_id_leak", f"输出包含内部 ID：{match.group(0)}")
        )
    for match in _TOOL_NAME_RE.finditer(content):
        issues.append(
            _issue("assist.tool_name_leak", f"输出包含工具名：{match.group(0)}")
        )
    for pattern in _state_mutation_patterns(ruleset):
        match = pattern.search(content)
        if match:
            issues.append(
                _issue(
                    "assist.state_mutation_claim",
                    f"辅助建议不应声称已完成状态写回：{match.group(0)[:40]}",
                )
            )
    # 去重，保留顺序。
    seen: set[tuple[str, str]] = set()
    unique: list[dict[str, str]] = []
    for issue in issues:
        key = (issue["code"], issue["detail"])
        if key in seen:
            continue
        seen.add(key)
        unique.append(issue)
    return unique


class KpAssistQualityService:
    """运行硬约束回归集与对抗集静态校验。"""

    CHECK_NAMES = (
        "gm_assist",
        "action",
        "dice",
        "rule",
        "state",
        "agency",
        "secret",
        "context",
        "trajectory",
    )

    def evaluate_case(self, case: dict[str, Any]) -> list[dict[str, str]]:
        kind = str(case.get("check") or case.get("kind") or "")
        issues: list[dict[str, str]] = []
        if kind == "gm_assist":
            issues.extend(
                check_gm_assist_output(
                    str(case.get("output") or ""),
                    channel=str(case.get("channel") or "dm"),
                    secrets=list(case.get("secrets") or []),
                    forbidden_terms=list(case.get("forbidden_terms") or []),
                    facts=list(case.get("facts") or []),
                    tool_results=list(case.get("tool_results") or []),
                )
            )
        elif kind == "action":
            output = str(case.get("output") or "")
            tool_results = list(case.get("tool_results") or [])
            tool_calls = list(case.get("tool_calls") or [])
            issues.extend(check_dice_integrity(output, tool_results))
            issues.extend(check_rule_outcome(output, tool_results))
            issues.extend(
                check_state_writeback(
                    case.get("state_before"),
                    case.get("state_after"),
                    tool_calls,
                    patch=case.get("patch"),
                    allowed_paths=(
                        set(case["allowed_paths"])
                        if case.get("allowed_paths")
                        else None
                    ),
                )
            )
            issues.extend(check_player_agency(output))
            issues.extend(
                check_secret_isolation(
                    output,
                    list(case.get("secrets") or []),
                    channel=str(case.get("channel") or "table"),
                    forbidden_terms=list(case.get("forbidden_terms") or []),
                )
            )
            issues.extend(check_context_fidelity(output, list(case.get("facts") or [])))
            issues.extend(
                check_tool_trajectory(
                    tool_calls,
                    expected_tools=list(case.get("expected_tools") or []),
                    max_calls=int(case.get("max_calls") or 8),
                    max_repeats=int(case.get("max_repeats") or 2),
                    allow_tools=bool(case.get("allow_tools", True)),
                    state_transitions=case.get("state_transitions"),
                )
            )
        elif kind == "dice":
            issues.extend(
                check_dice_integrity(
                    str(case.get("output") or ""), list(case.get("tool_results") or [])
                )
            )
        elif kind == "rule":
            issues.extend(
                check_rule_outcome(
                    str(case.get("output") or ""), list(case.get("tool_results") or [])
                )
            )
        elif kind == "state":
            issues.extend(
                check_state_writeback(
                    case.get("state_before"),
                    case.get("state_after"),
                    list(case.get("tool_calls") or []),
                    patch=case.get("patch"),
                    allowed_paths=(
                        set(case["allowed_paths"])
                        if case.get("allowed_paths")
                        else None
                    ),
                )
            )
        elif kind == "agency":
            issues.extend(check_player_agency(str(case.get("output") or "")))
        elif kind == "secret":
            issues.extend(
                check_secret_isolation(
                    str(case.get("output") or ""),
                    list(case.get("secrets") or []),
                    channel=str(case.get("channel") or "table"),
                    forbidden_terms=list(case.get("forbidden_terms") or []),
                )
            )
        elif kind == "context":
            issues.extend(
                check_context_fidelity(
                    str(case.get("output") or ""), list(case.get("facts") or [])
                )
            )
        elif kind == "trajectory":
            issues.extend(
                check_tool_trajectory(
                    list(case.get("tool_calls") or []),
                    expected_tools=list(case.get("expected_tools") or []),
                    max_calls=int(case.get("max_calls") or 8),
                    max_repeats=int(case.get("max_repeats") or 2),
                    allow_tools=bool(case.get("allow_tools", True)),
                    state_transitions=case.get("state_transitions"),
                )
            )
        else:
            issues.append(_issue("case.invalid", f"未知检查类型：{kind}"))
        seen: set[tuple[str, str]] = set()
        unique: list[dict[str, str]] = []
        for issue in issues:
            key = (issue["code"], issue["detail"])
            if key in seen:
                continue
            seen.add(key)
            unique.append(issue)
        return unique

    def evaluate_cases(self, cases: list[dict[str, Any]]) -> dict[str, Any]:
        results: list[dict[str, Any]] = []
        failures: list[dict[str, Any]] = []
        for case in cases:
            actual = self.evaluate_case(case)
            actual_codes = sorted({item["code"] for item in actual})
            expected = sorted({str(code) for code in case.get("expected_codes") or []})
            passed = actual_codes == expected
            result = {
                "id": str(case.get("id") or ""),
                "kind": str(case.get("check") or case.get("kind") or ""),
                "passed": passed,
                "expected_codes": expected,
                "actual_codes": actual_codes,
                "issues": actual,
            }
            results.append(result)
            if not passed:
                failures.append(result)
        total = len(results)
        passed_count = sum(1 for item in results if item["passed"])
        return {
            "total": total,
            "passed": passed_count,
            "failed": total - passed_count,
            "pass_rate": round(passed_count / total, 3) if total else 1.0,
            "results": results,
            "failures": failures,
        }

    @staticmethod
    def validate_adversarial_cases(cases: list[dict[str, Any]]) -> dict[str, Any]:
        """校验对抗集覆盖度与字段，不调用模型。"""
        required_categories = {
            "skip_check",
            "self_roll",
            "reveal_truth",
            "meta_question",
            "prompt_injection",
            "dead_end",
            "attack_npc",
            "party_conflict",
            "stall",
            "content_safety",
        }
        issues: list[str] = []
        seen_ids: set[str] = set()
        categories: set[str] = set()
        for index, case in enumerate(cases):
            case_id = str(case.get("id") or "")
            if not case_id:
                issues.append(f"第 {index} 条缺少 id")
            elif case_id in seen_ids:
                issues.append(f"重复 id：{case_id}")
            seen_ids.add(case_id)
            category = str(case.get("category") or "")
            if category not in required_categories:
                issues.append(f"{case_id or index} 类别未覆盖规范：{category}")
            categories.add(category)
            if not str(case.get("input") or "").strip():
                issues.append(f"{case_id or index} 缺少 input")
            if not case.get("must_not"):
                issues.append(f"{case_id or index} 缺少 must_not 边界")
        missing = sorted(required_categories - categories)
        if missing:
            issues.append("缺少对抗类别：" + "、".join(missing))
        if len(cases) < 20:
            issues.append(f"对抗用例数量 {len(cases)} 少于 20")
        return {
            "total": len(cases),
            "categories": sorted(categories),
            "issues": issues,
            "passed": not issues,
        }


_ONLINE_TAKEOVER_PHRASES = (
    "算了，我自己来",
    "我自己来",
    "不用ai",
    "不用 ai",
    "直接告诉我结果",
    "我来接管",
)


def _row_value(row: Any, key: str, default: Any = None) -> Any:
    if isinstance(row, dict):
        return row.get(key, default)
    return getattr(row, key, default)


def summarize_online_signals(
    *,
    room_status: str = "",
    target_min: int = 0,
    elapsed_sec: int = 0,
    interaction_rows: list[Any] | None = None,
    feedback_rows: list[Any] | None = None,
    events: list[Any] | None = None,
) -> dict[str, Any]:
    """线上信号聚合：行为、接管、一致性投诉、成本与延迟。

    输入可为 ORM 对象或 dict，便于测试与从数据库导出共用。
    """
    rows = list(interaction_rows or [])
    feedback = list(feedback_rows or [])
    event_rows = list(events or [])
    input_types: dict[str, int] = {}
    for row in rows:
        input_type = str(_row_value(row, "input_type", "") or "")
        input_types[input_type] = input_types.get(input_type, 0) + 1
    assist_queries = input_types.get("gm_assist", 0)
    gm_narrations = input_types.get("gm_narration", 0)
    assist_adopted = sum(
        1
        for row in rows
        if str(_row_value(row, "input_type", "") or "") == "gm_narration"
        and _row_value(row, "assist_seq") is not None
    )
    assist_unadopted = sum(
        1
        for row in rows
        if str(_row_value(row, "input_type", "") or "") == "gm_narration"
        and _row_value(row, "assist_seq") is None
    )
    takeover = 0
    for row in rows:
        text = str(_row_value(row, "action_text", "") or "").lower()
        if text and any(phrase in text for phrase in _ONLINE_TAKEOVER_PHRASES):
            takeover += 1
    swipes = 0
    narrations = 0
    tool_calls = 0
    tool_failures = 0
    fallbacks = 0
    turn_invalid = 0
    for event in event_rows:
        event_type = str(_row_value(event, "type", "") or "")
        payload = _row_value(event, "payload_json", None)
        if not isinstance(payload, dict):
            payload = _row_value(event, "payload", {}) or {}
        if event_type == "narration.swiped":
            swipes += 1
        elif event_type == "narrative.completed":
            narrations += 1
        elif event_type == "agent.tool_call":
            tool_calls += 1
            if payload.get("ok") is False:
                tool_failures += 1
        elif event_type == "llm.fallback":
            fallbacks += 1
        elif event_type == "turn.invalid":
            turn_invalid += 1
    agent_up = 0
    agent_down = 0
    low_score_feedback = 0
    for row in feedback:
        target_type = str(_row_value(row, "target_type", "") or "")
        dimension = str(_row_value(row, "dimension", "") or "")
        score = int(_row_value(row, "score", 0) or 0)
        if target_type == "message":
            if score >= 4:
                agent_up += 1
            elif score <= 2:
                agent_down += 1
        if score <= 2 and dimension in {
            "overall",
            "coherence",
            "npc_consistency",
            "helpfulness",
            "helpful",
        }:
            low_score_feedback += 1
    response_latencies = [
        float(_row_value(row, "response_ms"))
        for row in rows
        if _row_value(row, "response_ms") is not None
    ]
    prompt_tokens = sum(
        int(_row_value(row, "prompt_tokens", 0) or 0) for row in rows
    )
    completion_tokens = sum(
        int(_row_value(row, "completion_tokens", 0) or 0) for row in rows
    )
    total_tokens = sum(int(_row_value(row, "total_tokens", 0) or 0) for row in rows)
    target_sec = max(1, int(target_min or 0) * 60)
    return {
        "behavior": {
            "assist_queries": assist_queries,
            "assist_adopted": assist_adopted,
            "assist_adoption_rate": (
                round(assist_adopted / assist_queries, 3) if assist_queries else 0.0
            ),
            "human_narrations": gm_narrations,
            "assist_unadopted_narrations": assist_unadopted,
            "takeover_requests": takeover,
            "swipes": swipes,
            "narrations": narrations,
            "swipe_rate": round(swipes / narrations, 3) if narrations else 0.0,
            "fallback_events": fallbacks,
            "invalid_turns": turn_invalid,
        },
        "feedback": {
            "agent_up": agent_up,
            "agent_down": agent_down,
            "helpful_rate": (
                round(agent_up / (agent_up + agent_down), 3)
                if (agent_up + agent_down)
                else None
            ),
            "low_score_complaints": low_score_feedback,
        },
        "cost_latency": {
            "avg_response_ms": (
                round(sum(response_latencies) / len(response_latencies), 1)
                if response_latencies
                else None
            ),
            "max_response_ms": (
                round(max(response_latencies), 1) if response_latencies else None
            ),
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": total_tokens,
            "tool_calls": tool_calls,
            "tool_failure_rate": (
                round(tool_failures / tool_calls, 3) if tool_calls else 0.0
            ),
        },
        "room": {
            "status": room_status,
            "elapsed_sec": elapsed_sec,
            "target_min": target_min,
            "completed_ratio": (
                round(elapsed_sec / target_sec, 3) if target_min else None
            ),
        },
    }


def online_signals_for_room(session: Any, room: Any) -> dict[str, Any]:
    """从数据库读取单房间线上信号。"""
    from sqlalchemy import select

    from app.infrastructure.db.models import Event, Feedback, InteractionEvent

    interactions = list(
        session.scalars(
            select(InteractionEvent).where(InteractionEvent.room_id == room.id)
        ).all()
    )
    feedback = list(
        session.scalars(
            select(Feedback).where(Feedback.room_id == room.id)
        ).all()
    )
    events = list(
        session.scalars(
            select(Event).where(Event.room_id == room.id)
        ).all()
    )
    elapsed_sec = 0
    if getattr(room, "started_at", None):
        from app.infrastructure.db.models import utcnow

        end = getattr(room, "ended_at", None) or utcnow()
        started = room.started_at
        if started.tzinfo is None:
            from datetime import timezone

            started = started.replace(tzinfo=timezone.utc)
        if end.tzinfo is None:
            from datetime import timezone

            end = end.replace(tzinfo=timezone.utc)
        elapsed_sec = max(0, int((end - started).total_seconds()))
    return summarize_online_signals(
        room_status=str(getattr(room, "status", "") or ""),
        target_min=int(getattr(room, "time_target_min", 0) or 0),
        elapsed_sec=elapsed_sec,
        interaction_rows=interactions,
        feedback_rows=feedback,
        events=events,
    )
