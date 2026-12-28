"""叙事质量中台·叙事改写执行器：按评测修改简报生成完整修订稿。

边界：
- 输入是当前完整 `.md` + 该篇评测的 `revision_brief`，不是黄金集原文；
- 输出完整 Markdown（不是 diff），并校验原有标准章节未被丢失；
- 模型不可用/失败/结构校验失败显式抛错，不静默伪造改写结果。
"""

from __future__ import annotations

import json
import re
import time
from typing import Any, Callable

from app.application.llm_usage_service import record_llm_usage
from app.config import settings
from app.domain.narrative_quality_platform import parse_story_markdown

PROMPT_VERSION = "narrative_rewrite.v1"
LLMCall = Callable[[dict[str, Any]], dict[str, Any]]

_SYSTEM_PROMPT = (
    "你是叙事质量中台的“叙事改写执行器”。"
    "你会拿到一篇完整故事 Markdown、针对该篇的修改简报（revision_brief）与改写原则。"
    "请直接改写故事正文，修复简报中的问题，同时保持原有 ## 章节标题与平台导出格式，"
    "不要丢失原有章节、不要输出解释或 Markdown 代码块。"
    "黄金集只用于理解结构与节奏改进方向，禁止复制任何具体人名、地点、机构、事故、物件、意象或固定短语。"
    "只输出合法 JSON，不要 Markdown，不要代码块。"
)


def configured_rewrite_model() -> str:
    return (
        str(settings.narrative_rewrite_model or "").strip()
        or str(settings.narrative_quality_model or "").strip()
        or str(settings.story_review_llm_model or "").strip()
        or str(settings.deepseek_model or "").strip()
    )


def _extract_json(text: str) -> dict[str, Any]:
    raw = str(text or "").strip()
    if not raw:
        raise ValueError("改写模型未返回正文")
    start = raw.find("{")
    end = raw.rfind("}")
    if start < 0 or end <= start:
        raise ValueError(f"改写模型未返回 JSON：{raw[:120]}")
    try:
        data = json.loads(raw[start : end + 1])
    except json.JSONDecodeError as exc:
        raise ValueError(f"改写模型 JSON 解析失败：{exc}") from exc
    if not isinstance(data, dict):
        raise ValueError("改写模型输出不是 JSON 对象")
    return data


def build_rewrite_messages(payload: dict[str, Any]) -> list[dict[str, str]]:
    user_payload = {
        "task": "revise_story_markdown",
        "prompt_version": PROMPT_VERSION,
        "rubric_version": payload.get("rubric_version") or "",
        "story_title": payload.get("story_title") or "",
        "story_metadata": payload.get("story_metadata") or {},
        "required_section_headings": payload.get("required_section_headings") or [],
        "revision_brief": payload.get("revision_brief") or [],
        "rewrite_guidance": payload.get("rewrite_guidance") or "",
        "findings": payload.get("findings") or [],
        "story_markdown": payload.get("story_markdown") or "",
        "constraints": [
            "输出必须是完整故事 Markdown 字符串，包含原文所有 ## 章节标题（保持原词）",
            "按 revision_brief 逐条修改；高优先级 P0 必须处理",
            "若简报要求恢复或具体化核心机制，应让其出现在 GM 真相、线索、结局与实际对局/现象中",
            "不得凭空添加与修改简报无关的新设定；保持故事内部事实一致",
            "禁止复用模板长句或黄金集具体意象",
        ],
        "output_schema": {
            "markdown": "完整修订后的故事 Markdown 字符串",
            "change_summary": ["本次修改要点"],
            "addressed_issue_codes": ["已处理的 issue code 或 brief 项"],
        },
    }
    return [
        {"role": "system", "content": _SYSTEM_PROMPT},
        {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
    ]


def default_narrative_rewrite_call(payload: dict[str, Any]) -> dict[str, Any]:
    """真实模型改写调用；失败抛错由平台显式记录。"""
    import httpx

    if not settings.deepseek_api_key:
        raise RuntimeError("缺少 DEEPSEEK_API_KEY，无法调用叙事改写模型")
    model = configured_rewrite_model()
    body = {
        "model": model,
        "temperature": 0.25,
        "max_tokens": max(4096, int(settings.narrative_rewrite_max_tokens or 32768)),
        "messages": build_rewrite_messages(payload),
    }
    headers = {
        "Authorization": f"Bearer {settings.deepseek_api_key}",
        "Content-Type": "application/json",
    }
    started = time.perf_counter()
    with httpx.Client(
        timeout=float(settings.narrative_rewrite_timeout_seconds or 240.0)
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
        purpose="narrative_rewrite",
        model=str(body.get("model") or ""),
        usage=usage,
        latency_ms=(time.perf_counter() - started) * 1000,
        metadata={
            "finish_reason": finish_reason,
            "truncated": finish_reason == "length",
        },
    )
    if finish_reason == "length":
        raise ValueError("改写模型输出被 token 上限截断")
    data = _extract_json(content)
    data["_model"] = model
    data["_usage"] = usage
    return data


def _strip_code_fence(markdown: str) -> str:
    text = str(markdown or "").strip()
    match = re.match(r"^```(?:markdown|md)?\s*\n?(.*?)\n?```$", text, re.S)
    if match:
        return match.group(1).strip()
    return text


def normalize_rewrite_result(data: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise ValueError("改写结果不是对象")
    markdown = _strip_code_fence(str(data.get("markdown") or ""))
    if not markdown:
        raise ValueError("改写模型未返回 markdown")
    summary_raw = data.get("change_summary") or []
    if isinstance(summary_raw, str):
        summary_raw = [summary_raw]
    change_summary = [
        str(item).strip()[:500]
        for item in summary_raw
        if str(item or "").strip()
    ][:30]
    codes_raw = data.get("addressed_issue_codes") or []
    if isinstance(codes_raw, str):
        codes_raw = [codes_raw]
    addressed = [
        str(item).strip()[:120]
        for item in codes_raw
        if str(item or "").strip()
    ][:50]
    return {
        "markdown": markdown,
        "change_summary": change_summary,
        "addressed_issue_codes": addressed,
        "model": str(data.get("_model") or configured_rewrite_model()),
        "usage": data.get("_usage") if isinstance(data.get("_usage"), dict) else {},
    }


def validate_revised_markdown(
    original_parsed: dict[str, Any], revised_markdown: str
) -> tuple[dict[str, Any], dict[str, Any]]:
    """校验修订稿结构完整：保留原平台章节标题、非截断、基本实体数量。"""
    revised_parsed = parse_story_markdown(revised_markdown)
    issues: list[str] = []
    original_sections = list((original_parsed.get("raw_sections") or {}).keys())
    revised_sections = set((revised_parsed.get("raw_sections") or {}).keys())
    missing_sections = [
        heading for heading in original_sections if heading not in revised_sections
    ]
    if missing_sections:
        issues.append(f"缺少原始章节：{', '.join(missing_sections[:8])}")
    original_chars = len(str(original_parsed.get("source_markdown") or ""))
    revised_chars = len(str(revised_parsed.get("source_markdown") or ""))
    if original_chars and revised_chars < max(120, int(original_chars * 0.4)):
        issues.append(
            f"修订稿长度异常缩短：{original_chars} → {revised_chars} 字符"
        )
    original_clues = len(original_parsed.get("clues") or [])
    revised_clues = len(revised_parsed.get("clues") or [])
    if original_clues >= 2 and revised_clues < max(1, original_clues - 1):
        issues.append(f"线索数量丢失过多：{original_clues} → {revised_clues}")
    validation = {
        "ok": not issues,
        "issues": issues,
        "original_chars": original_chars,
        "revised_chars": revised_chars,
        "preserved_sections": [
            heading for heading in original_sections if heading in revised_sections
        ],
        "missing_sections": missing_sections,
        "original_clue_count": original_clues,
        "revised_clue_count": revised_clues,
        "original_title": original_parsed.get("title") or "",
        "revised_title": revised_parsed.get("title") or "",
    }
    return revised_parsed, validation


def apply_revision(
    original_parsed: dict[str, Any],
    evaluation_report: dict[str, Any],
    *,
    llm_call: LLMCall | None = None,
) -> dict[str, Any]:
    """调用改写模型并校验输出；任何失败都抛出明确异常。"""
    if llm_call is None:
        raise RuntimeError("未配置改写模型调用")
    original_sections = list((original_parsed.get("raw_sections") or {}).keys())
    payload = {
        "rubric_version": evaluation_report.get("rubric_version") or "",
        "story_title": original_parsed.get("title") or "",
        "story_metadata": evaluation_report.get("story", {}).get("metadata") or {},
        "required_section_headings": original_sections,
        "revision_brief": evaluation_report.get("revision_brief") or [],
        "rewrite_guidance": (
            (evaluation_report.get("llm") or {}).get("rewrite_guidance") or ""
        ),
        "findings": evaluation_report.get("findings") or [],
        "story_markdown": original_parsed.get("source_markdown") or "",
    }
    raw = llm_call(payload)
    normalized = normalize_rewrite_result(raw if isinstance(raw, dict) else {})
    _revised_parsed, validation = validate_revised_markdown(
        original_parsed, normalized["markdown"]
    )
    if not validation["ok"]:
        raise ValueError(
            "修订稿未通过结构校验：" + "；".join(validation["issues"])
        )
    normalized["validation"] = validation
    normalized["prompt_version"] = PROMPT_VERSION
    return normalized
