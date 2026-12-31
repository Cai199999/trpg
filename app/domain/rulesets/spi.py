"""Ruleset SPI 可选钩子与通用回退（供共享内核调用，避免直接引用规则集实现）。

四个核心扩展点（见 docs/architecture/COC_LAYER_AUDIT.md）：
- 检定（check）：参数归一、语义/技能解析、分类与计划期去重评分；
- 状态变更（effect）：由 RuleSet.apply_effects 与工具层后处理钩子承担；
- 角色模型（actor schema）：RuleSet.character_schema / validate_character / initial_character；
- 回合/场景流程（turn/encounter flow）：规则集专属工具与后续 turn_flow 扩展。

本模块只做“有钩子则调用、无钩子则通用回退”，不包含任何 CoC 专属逻辑。
"""

from __future__ import annotations

from typing import Any


def normalize_check_args(args: dict[str, Any]) -> dict[str, Any]:
    """通用检定额度归一：大小写属性名等模型常见写法。"""
    normalized = dict(args)
    if str(normalized.get("kind") or "skill") == "characteristic":
        for key in ("skill", "target_key", "ability"):
            value = str(normalized.get(key) or "").strip()
            if value:
                normalized[key] = value.lower()
    return normalized


def normalize_check_request(ruleset: Any, args: dict[str, Any]) -> dict[str, Any]:
    hook = getattr(ruleset, "prepare_check_args", None)
    if callable(hook):
        return dict(hook(dict(args)))
    return normalize_check_args(args)


def resolve_check_request(
    ruleset: Any,
    sheet: dict[str, Any],
    args: dict[str, Any],
    action: str = "",
) -> tuple[dict[str, Any], dict[str, Any]]:
    hook = getattr(ruleset, "resolve_check_semantics", None)
    if callable(hook):
        resolved = hook(sheet, dict(args), action)
        if isinstance(resolved, tuple) and len(resolved) == 2:
            return dict(resolved[0] or {}), dict(resolved[1] or {})
    return dict(args), {}


def is_auxiliary_check(ruleset: Any, payload: dict[str, Any]) -> bool:
    hook = getattr(ruleset, "is_auxiliary_check", None)
    if callable(hook):
        return bool(hook(payload))
    return False


def annotate_hidden_check(ruleset: Any, payload: dict[str, Any]) -> dict[str, Any]:
    hook = getattr(ruleset, "annotate_hidden_check", None)
    if callable(hook):
        result = hook(payload)
        if isinstance(result, dict):
            return result
    return payload


def score_custom_check_candidate(
    sheet: dict[str, Any], args: dict[str, Any]
) -> int:
    """通用检定候选评分：技能值优先，其次属性值，缺省 30。"""
    skill = str(args.get("skill") or args.get("target_key") or "").strip()
    values = sheet.get("skills") or {}
    if skill in values:
        try:
            return int(values[skill])
        except (TypeError, ValueError):
            return 30
    attrs = (
        sheet.get("characteristics")
        or sheet.get("attributes")
        or sheet.get("abilities")
        or {}
    )
    if skill in attrs:
        try:
            return int(attrs[skill])
        except (TypeError, ValueError):
            return 10
    return 30


def resolve_planned_check(
    ruleset: Any,
    tool: str,
    sheet: dict[str, Any],
    args: dict[str, Any],
    action: str = "",
) -> dict[str, Any] | None:
    """计划期检定去重：规则集声明哪些工具是检定、返回解析后参数/评分/桶。"""
    hook = getattr(ruleset, "resolve_planned_check", None)
    if not callable(hook):
        return None
    result = hook(str(tool or ""), sheet, dict(args), action)
    if not isinstance(result, dict):
        return None
    if not isinstance(result.get("args"), dict):
        return None
    result["bucket"] = "hidden" if result.get("bucket") == "hidden" else "public"
    try:
        result["score"] = int(result.get("score") or 0)
    except (TypeError, ValueError):
        result["score"] = 0
    return result


def keeper_contract_for(ruleset: Any) -> dict[str, Any] | None:
    """获取规则集声明的守秘人契约；未实现该 SPI 时返回 None。"""
    hook = getattr(ruleset, "keeper_contract", None)
    if callable(hook):
        result = hook()
        return dict(result) if isinstance(result, dict) and result else None
    return None


def expire_madness_for_room(
    repo: Any,
    session: Any,
    room: Any,
    state: dict[str, Any],
) -> list[dict[str, Any]]:
    """按房间规则集结算到期的规则专属状态（如疯狂时钟）；无实现时返回空。"""
    from app.rulesets.factory import LEGACY_ROOM_RULESET, default_registry

    try:
        registry = default_registry()
        ruleset_id = getattr(room, "ruleset_id", None) or LEGACY_ROOM_RULESET[0]
        version = getattr(room, "ruleset_version", None) or LEGACY_ROOM_RULESET[1]
        ruleset = registry.resolve(ruleset_id, version)
    except Exception:
        return []
    hook = getattr(ruleset, "expire_madness", None)
    if not callable(hook):
        return []
    result = hook(repo, session, room, state)
    return list(result or [])


def active_sheet_for(room_character: Any) -> dict[str, Any]:
    """读取角色卡当前生效 sheet；缺省回退角色默认卡（与旧 active_sheet 行为一致）。"""
    if room_character is None:
        from app.rulesets.custom_d100.common import clone_default_character

        return clone_default_character()
    sheet = getattr(room_character, "state_json", None) or getattr(
        room_character, "snapshot_json", None
    )
    if sheet:
        return dict(sheet)
    from app.rulesets.custom_d100.common import clone_default_character

    return clone_default_character()


def apply_failure_resource_effects(
    ruleset: Any,
    sheet: dict[str, Any],
    effects: dict[str, Any],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """把节点失败代价中的资源项交给规则集解析，返回 (新 sheet, 已应用记录)。"""
    hook = getattr(ruleset, "apply_failure_resource_effects", None)
    if callable(hook):
        result = hook(sheet, dict(effects))
        if isinstance(result, tuple) and len(result) == 2:
            return dict(result[0] or {}), list(result[1] or [])
    return dict(sheet), []


def character_rules_for_slot(slot: str | None) -> Any | None:
    """获取角色创建规则适配器；无专属规则的模式返回 None。"""
    if not str(slot or "").strip():
        return None
    from app.rulesets.character_adapters import character_rules_for_slot as _resolve

    return _resolve(slot)


def narration_validation_spec_for(ruleset: Any) -> Any:
    """获取规则集的叙事状态断言声明；未声明时返回通用默认（仅 hp 与死亡）。"""
    from app.domain.rulesets.narration_spec import DEFAULT_NARRATION_SPEC

    hook = getattr(ruleset, "narration_validation_spec", None)
    if callable(hook):
        spec = hook()
        if spec is not None:
            return spec
    return DEFAULT_NARRATION_SPEC


def intent_skills_for(ruleset: Any, intent_id: str) -> list[str]:
    """规则集可声明检定意图对应的技能族（供节点相关性判断）。"""
    hook = getattr(ruleset, "intent_skills", None)
    if callable(hook):
        values = hook(str(intent_id or ""))
        if isinstance(values, (list, tuple, set)):
            return [str(item) for item in values if str(item or "").strip()]
    return []


def plan_character_context_for(ruleset: Any, sheet: dict[str, Any]) -> dict[str, Any]:
    """规则集可返回规划阶段额外的角色摘要（如社交技能概览）。"""
    hook = getattr(ruleset, "plan_character_context", None)
    if callable(hook):
        result = hook(dict(sheet or {}))
        if isinstance(result, dict):
            return result
    return {}


def recent_check_hint_for(
    ruleset: Any, events: list[dict[str, Any]], member_id: str
) -> dict[str, Any]:
    """规则集可返回最近一次可补救检定提示（默认无）。"""
    hook = getattr(ruleset, "recent_check_hint", None)
    if callable(hook):
        result = hook(events, str(member_id or ""))
        if isinstance(result, dict):
            return result
    return {}


def default_ruleset() -> Any:
    """共享服务未显式传规则集时的默认实现（由组合根决定）。"""
    from app.rulesets.factory import default_ruleset as _resolve

    return _resolve()
