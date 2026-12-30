"""叙事质量中台·评测子中台：隔离上下文评测、结构化修改简报与脱敏经验。

边界：
- 每篇 `.md` 构造独立消息上下文，不注入其它故事原文或历史对话；
- 确定性快检先跑，LLM 负责语义/主题/节奏深度评审；
- 模型不可用或失败时显式记录状态，不静默伪装成模型结论；
- 黄金集只作为结构节奏参照，提示词禁止复用具体意象/短语。
"""

from __future__ import annotations

import json
import re
import time
from datetime import datetime, timezone
from typing import Any, Callable

from app.application.llm_usage_service import record_llm_usage
from app.config import settings
from app.domain.narrative_quality_platform import (
    EVAL_REPORT_VERSION,
    RUBRIC_DIMENSIONS,
    RUBRIC_VERSION,
    deterministic_experience_cards,
    deterministic_review,
    rubric_payload,
    sanitize_experience_cards,
)

PROMPT_VERSION = "narrative_quality_eval.v1"
LLMCall = Callable[[dict[str, Any]], dict[str, Any]]

_VALID_DIMENSIONS = {item["id"] for item in RUBRIC_DIMENSIONS}
_SEVERITIES = {"error", "warning", "info"}

_SYSTEM_PROMPT = (
    "你是叙事质量中台的“评测子中台”隔离评测实例。"
    "你只评测本次提供的这一篇完整故事 Markdown，不引用、不比较其它故事。"
    "黄金集只用于提炼叙事节奏（转折密度、线索数量与揭示顺序、结构完整性），"
    "禁止把黄金集或模板中的具体人名、地点、机构、事故、物件、意象或固定短语当作模仿目标；"
    "发现具体短语/意象复用或模板化重复时，应抽象成结构性问题和修改建议。"
    "优先检查内容保真、线索去同构、NPC 具体化、SAN/结局主题化、对局节奏与叙事基础质量。"
    "只输出合法 JSON，不要 Markdown，不要代码块。"
)


def configured_model() -> str:
    return (
        str(settings.narrative_quality_model or "").strip()
        or str(settings.story_review_llm_model or "").strip()
        or str(settings.deepseek_model or "").strip()
    )


def _extract_json(text: str) -> dict[str, Any]:
    raw = str(text or "").strip()
    if not raw:
        raise ValueError("评测模型未返回正文")
    start = raw.find("{")
    end = raw.rfind("}")
    if start < 0 or end <= start:
        raise ValueError(f"评测模型未返回 JSON：{raw[:120]}")
    try:
        data = json.loads(raw[start : end + 1])
    except json.JSONDecodeError as exc:
        raise ValueError(f"评测模型 JSON 解析失败：{exc}") from exc
    if not isinstance(data, dict):
        raise ValueError("评测模型输出不是 JSON 对象")
    return data


def default_narrative_eval_call(payload: dict[str, Any]) -> dict[str, Any]:
    """真实模型评测调用；失败抛错由上层显式记录，不静默回退 mock。"""
    import httpx

    if not settings.deepseek_api_key:
        raise RuntimeError("缺少 DEEPSEEK_API_KEY，无法调用叙事质量评测模型")
    model = configured_model()
    messages = build_evaluation_messages(payload)
    body = {
        "model": model,
        "temperature": 0.2,
        "max_tokens": max(4096, int(settings.narrative_quality_max_tokens or 16384)),
        "messages": messages,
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
        usage = raw.get("usage") or {}
    record_llm_usage(
        purpose="narrative_eval",
        model=str(body.get("model") or ""),
        usage=usage,
        latency_ms=(time.perf_counter() - started) * 1000,
        metadata={
            "rubric_version": RUBRIC_VERSION,
            "prompt_version": PROMPT_VERSION,
            "story_title": str(payload.get("story_title") or ""),
            "finish_reason": finish_reason,
            "truncated": finish_reason == "length",
        },
    )
    if finish_reason == "length":
        raise ValueError("评测模型输出被 token 上限截断")
    data = _extract_json(content)
    data["_model"] = model
    data["_usage"] = usage
    return data


def build_evaluation_messages(payload: dict[str, Any]) -> list[dict[str, str]]:
    user_payload = {
        "task": "evaluate_narrative_quality",
        "rubric_version": RUBRIC_VERSION,
        "rubric": rubric_payload()["dimensions"],
        "story_title": payload.get("story_title") or "",
        "story_metadata": payload.get("story_metadata") or {},
        "deterministic_findings": payload.get("deterministic_findings") or [],
        "story_markdown": payload.get("story_markdown") or "",
        "output_schema": {
            "dimensions": {
                "<dimension_id>": {
                    "score": "0-5 number",
                    "summary": "该维度结论",
                }
            },
            "issues": [
                {
                    "dimension": "维度 id",
                    "severity": "error|warning|info",
                    "code": "issue.code",
                    "title": "问题标题",
                    "evidence": "引用章节/短句证据",
                    "suggestion": "具体可执行修改建议",
                    "section": "章节名或 whole",
                }
            ],
            "revision_brief": [
                {
                    "priority": "P0|P1|P2",
                    "section": "要改的章节",
                    "target": "目标对象（线索/NPC/结局/段落）",
                    "issue": "问题",
                    "instruction": "修改指令（可引用当前故事具体内容）",
                    "acceptance_check": "如何验证改好了",
                }
            ],
            "rewrite_guidance": "给平台改写模型的总原则",
            "deidentified_experiences": [
                {
                    "dimension": "维度 id",
                    "pattern_key": "snake_case_pattern",
                    "pattern": "抽象结构问题（不得含故事专名/具体物件/具体情节词）",
                    "principle": "可复用叙事原则",
                    "constraint_text": "后续生成/改写约束",
                    "check_hint": "检查提示",
                }
            ],
        },
        "constraints": [
            "revision_brief 面向当前故事，可以保留当前故事具体内容以便平台改写",
            "deidentified_experiences 面向跨故事经验库，必须去掉标题、角色名、地名、机构名、具体物件与具体情节意象，只保留结构描述",
            "至少给出一个修改简报和一条脱敏经验（若确有问题）；没有问题时对应数组可以为空",
            "必须覆盖全部维度评分",
        ],
    }
    return [
        {"role": "system", "content": _SYSTEM_PROMPT},
        {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
    ]


def _clamp_score(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return max(0.0, min(5.0, number))


def _normalize_llm_result(data: dict[str, Any]) -> dict[str, Any]:
    raw_dimensions = data.get("dimensions") if isinstance(data.get("dimensions"), dict) else {}
    dimensions: dict[str, dict[str, Any]] = {}
    for key, value in raw_dimensions.items():
        if key not in _VALID_DIMENSIONS:
            continue
        if isinstance(value, dict):
            dimensions[key] = {
                "score": _clamp_score(value.get("score")),
                "summary": str(value.get("summary") or "")[:800],
            }
        else:
            dimensions[key] = {"score": _clamp_score(value), "summary": ""}
    issues: list[dict[str, Any]] = []
    for item in data.get("issues") or []:
        if not isinstance(item, dict):
            continue
        dimension = str(item.get("dimension") or "narrative_craft")
        if dimension not in _VALID_DIMENSIONS:
            dimension = "narrative_craft"
        severity = str(item.get("severity") or "warning").lower()
        if severity not in _SEVERITIES:
            severity = "warning"
        issues.append(
            {
                "dimension": dimension,
                "severity": severity,
                "code": str(item.get("code") or "llm.issue")[:96],
                "title": str(item.get("title") or "")[:200],
                "evidence": str(item.get("evidence") or "")[:500],
                "suggestion": str(item.get("suggestion") or "")[:800],
                "section": str(item.get("section") or "")[:80],
                "source": "llm",
                "pattern_key": str(item.get("code") or "llm_issue")[:96],
            }
        )
    revision_brief: list[dict[str, Any]] = []
    for item in data.get("revision_brief") or []:
        if not isinstance(item, dict):
            continue
        instruction = str(item.get("instruction") or "").strip()
        if not instruction:
            continue
        priority = str(item.get("priority") or "P1").upper()
        if priority not in {"P0", "P1", "P2"}:
            priority = "P1"
        revision_brief.append(
            {
                "priority": priority,
                "section": str(item.get("section") or "")[:80],
                "target": str(item.get("target") or "")[:200],
                "issue": str(item.get("issue") or "")[:500],
                "instruction": instruction[:1200],
                "acceptance_check": str(item.get("acceptance_check") or "")[:400],
                "source": "llm",
            }
        )
    experiences = [
        item
        for item in (data.get("deidentified_experiences") or [])
        if isinstance(item, dict)
    ]
    return {
        "dimensions": dimensions,
        "issues": issues,
        "revision_brief": revision_brief,
        "rewrite_guidance": str(data.get("rewrite_guidance") or "")[:2000],
        "experiences": experiences,
    }


def _deterministic_revision_brief(findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in findings:
        severity = item.get("severity") or "warning"
        priority = "P0" if severity == "error" else "P1" if severity == "warning" else "P2"
        rows.append(
            {
                "priority": priority,
                "section": item.get("section") or "",
                "target": item.get("title") or item.get("code") or "",
                "issue": item.get("evidence") or "",
                "instruction": item.get("suggestion") or "",
                "acceptance_check": item.get("code") or "",
                "source": "deterministic",
                "code": item.get("code") or "",
            }
        )
    return rows


def _weighted_llm_score(dimensions: dict[str, dict[str, Any]]) -> float | None:
    if not dimensions:
        return None
    total_weight = 0.0
    weighted = 0.0
    for dimension in RUBRIC_DIMENSIONS:
        item = dimensions.get(dimension["id"])
        if not item:
            continue
        weight = float(dimension.get("weight") or 1.0)
        total_weight += weight
        weighted += weight * float(item.get("score") or 0) / 5.0
    if total_weight <= 0:
        return None
    return round(weighted / total_weight * 100.0, 1)


def evaluate_parsed_story(
    parsed: dict[str, Any],
    *,
    metadata: dict[str, Any] | None = None,
    llm_call: LLMCall | None = None,
    use_llm: bool | None = None,
) -> dict[str, Any]:
    """对一个已解析故事执行评测；不写数据库，便于单元测试与评测子中台复用。"""
    story_metadata = dict(metadata or {})
    deterministic_findings, deterministic_score = deterministic_review(parsed)

    if use_llm is False:
        should_llm = False
        llm_status = "disabled"
        llm_error = ""
    elif use_llm is True:
        should_llm = True
        llm_status = "pending"
        llm_error = ""
    else:
        should_llm = bool(
            settings.narrative_quality_llm_enabled
            and settings.llm_provider != "mock"
            and settings.deepseek_api_key
        )
        llm_status = "pending" if should_llm else "unavailable"
        llm_error = "" if should_llm else "评测模型未配置或当前为 mock 环境"

    llm_dimensions: dict[str, dict[str, Any]] = {}
    llm_issues: list[dict[str, Any]] = []
    llm_revision_brief: list[dict[str, Any]] = []
    llm_experiences: list[dict[str, Any]] = []
    rewrite_guidance = ""
    llm_usage: dict[str, Any] = {}
    model_name = configured_model() if should_llm else ""

    if should_llm:
        payload = {
            "story_title": parsed.get("title") or "",
            "story_metadata": story_metadata,
            "deterministic_findings": deterministic_findings,
            "story_markdown": str(parsed.get("source_markdown") or "")[
                : max(1000, int(settings.narrative_quality_max_story_chars or 60000))
            ],
        }
        caller = llm_call or default_narrative_eval_call
        try:
            raw_result = caller(payload) or {}
            if not isinstance(raw_result, dict):
                raise ValueError("评测模型返回值不是对象")
            model_name = str(raw_result.pop("_model", "") or model_name)
            llm_usage = raw_result.pop("_usage", {}) or {}
            normalized = _normalize_llm_result(raw_result)
            llm_dimensions = normalized["dimensions"]
            llm_issues = normalized["issues"]
            llm_revision_brief = normalized["revision_brief"]
            llm_experiences = normalized["experiences"]
            rewrite_guidance = normalized["rewrite_guidance"]
            llm_status = "used"
        except Exception as exc:
            llm_status = "failed"
            llm_error = str(exc)[:400]

    all_findings = [dict(item, source="deterministic") for item in deterministic_findings] + llm_issues
    llm_score = _weighted_llm_score(llm_dimensions)
    if llm_score is None:
        overall_score = int(deterministic_score)
    else:
        overall_score = int(round(0.5 * llm_score + 0.5 * deterministic_score))
    hard_gate_failed = [item for item in all_findings if item.get("severity") == "error"]
    pass_threshold = float(
        getattr(settings, "narrative_quality_pass_score", 60.0) or 60.0
    )
    rubric_required = bool(use_llm is True or (use_llm is None and should_llm))
    rubric_failed_closed = rubric_required and llm_status != "used"
    passed = (
        not hard_gate_failed
        and not rubric_failed_closed
        and (llm_score is None or llm_score >= pass_threshold)
    )

    revision_brief = _deterministic_revision_brief(deterministic_findings)
    seen_brief: set[tuple[str, str]] = {
        (item.get("section", ""), item.get("instruction", ""))
        for item in revision_brief
    }
    for item in llm_revision_brief:
        key = (item.get("section", ""), item.get("instruction", ""))
        if key in seen_brief:
            continue
        seen_brief.add(key)
        revision_brief.append(item)

    experience_cards = deterministic_experience_cards(deterministic_findings) + llm_experiences
    unique_cards: list[dict[str, Any]] = []
    seen_cards: set[tuple[str, str, str]] = set()
    for card in experience_cards:
        if not isinstance(card, dict):
            continue
        dimension = str(card.get("dimension") or "narrative_craft")
        pattern = str(card.get("pattern") or "").strip()
        principle = str(card.get("principle") or "").strip()
        key = (dimension, pattern, principle)
        if not pattern or not principle or key in seen_cards:
            continue
        seen_cards.add(key)
        unique_cards.append(dict(card, dimension=dimension))
    sanitized = sanitize_experience_cards(unique_cards, parsed)

    counts = {
        "errors": sum(1 for item in all_findings if item.get("severity") == "error"),
        "warnings": sum(1 for item in all_findings if item.get("severity") == "warning"),
        "infos": sum(1 for item in all_findings if item.get("severity") == "info"),
    }
    return {
        "schema_version": EVAL_REPORT_VERSION,
        "rubric_version": RUBRIC_VERSION,
        "prompt_version": PROMPT_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "model": model_name if llm_status == "used" else "",
        "isolation": {
            "per_story_context": True,
            "history_injected": False,
            "story_chars": len(str(parsed.get("source_markdown") or "")),
        },
        "story": {
            "title": parsed.get("title") or "",
            "metadata": story_metadata,
            "sections": list((parsed.get("raw_sections") or {}).keys()),
            "stats": {
                "clues": len(parsed.get("clues") or []),
                "npcs": len(parsed.get("npcs") or []),
                "roster": len(parsed.get("roster") or []),
                "key_nodes": len(parsed.get("key_nodes") or []),
                "endings": len(parsed.get("endings") or []),
                "turns": len(parsed.get("turns") or []),
            },
        },
        "deterministic": {
            "score": deterministic_score,
            "findings": deterministic_findings,
        },
        "llm": {
            "status": llm_status,
            "used": llm_status == "used",
            "required": rubric_required,
            "failed_closed": rubric_failed_closed,
            "model": model_name if llm_status == "used" else "",
            "error": llm_error,
            "usage": llm_usage,
            "dimensions": llm_dimensions,
            "score": llm_score,
            "pass_threshold": pass_threshold,
            "issues": llm_issues,
            "rewrite_guidance": rewrite_guidance,
        },
        "findings": all_findings,
        "revision_brief": revision_brief,
        "deidentified_experiences": sanitized["experiences"],
        "deidentification": {
            "story_specific_terms_masked": sanitized["masked_terms"],
            "overlap_masked": sanitized["overlap_masked"],
        },
        "overall": {
            "score": overall_score,
            "passed": passed,
            "pass_threshold": pass_threshold,
            "rubric_required": rubric_required,
            "rubric_failed_closed": rubric_failed_closed,
            "hard_gate_failed": [item.get("code") for item in hard_gate_failed],
            "counts": counts,
        },
    }
