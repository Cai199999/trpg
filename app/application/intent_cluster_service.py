"""未分类行动的聚类与候选类别提议。

只读分析，不自动注册类别：
- 先从快照里提取 unclassified/other 的玩家行动；
- 再由 LLM 提议最多 3 个候选类别；
- 没有连贯类别时允许返回空数组；
- 结果只作为人工确认的输入，不影响运行时分类。
"""

from __future__ import annotations

import json
import time
from collections import Counter
from typing import Any

import httpx

from app.application.intent_classifier import normalize_intent_label
from app.application.llm_usage_service import record_llm_usage
from app.config import settings
from app.infrastructure.llm.openai_compat import _extract_json

MAX_CANDIDATES = 3


def extract_unclassified_actions(
    payloads: list[dict[str, Any]], limit: int = 200
) -> list[dict[str, Any]]:
    """从快照 payload 中提取未分类行动，按出现次数排序。"""
    counts: Counter[str] = Counter()
    for payload in payloads:
        if normalize_intent_label(payload.get("intent_label")) != "unclassified":
            continue
        text = str(payload.get("player_input") or "").strip()
        if text:
            counts[text] += 1
    return [
        {"text": text, "count": count}
        for text, count in counts.most_common(max(1, limit))
    ]


def parse_candidates(text: str) -> list[dict[str, Any]]:
    """校验 LLM 输出，去掉空类别；最多 3 个。"""
    try:
        parsed = _extract_json(text)
    except ValueError:
        return []
    raw = parsed.get("candidates")
    if not isinstance(raw, list):
        return []
    candidates: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        candidate_id = str(item.get("id") or "").strip()
        name = str(item.get("name") or "").strip()
        description = str(item.get("description") or "").strip()
        if not candidate_id or not name or not description:
            continue
        candidates.append(
            {
                "id": candidate_id[:40],
                "name": name[:40],
                "description": description[:300],
                "examples": [
                    str(example)[:120]
                    for example in item.get("examples") or []
                    if str(example).strip()
                ][:5],
                "tool_hints": [
                    str(hint)[:60]
                    for hint in item.get("tool_hints") or []
                    if str(hint).strip()
                ][:8],
                "rationale": str(item.get("rationale") or "")[:300],
            }
        )
        if len(candidates) >= MAX_CANDIDATES:
            break
    return candidates


def propose_categories(
    actions: list[dict[str, Any]], model: str = ""
) -> dict[str, Any]:
    """LLM 聚类并提议候选类别；失败/未配置时返回 fallback。"""
    if not actions:
        return {"status": "empty", "candidates": [], "usage": {}}
    if settings.llm_provider == "mock" or not settings.deepseek_api_key:
        return {
            "status": "fallback",
            "candidates": [],
            "note": "未配置真实模型，仅输出原始未分类行动。",
            "usage": {},
        }
    payload = {
        "model": model or settings.intent_preclassify_model or settings.deepseek_model,
        "temperature": 0.2,
        # flash 是推理模型：思维链与正文共享 max_tokens，800 会被思维链吃光。
        "max_tokens": 2048,
        "messages": [
            {
                "role": "system",
                "content": (
                    "你是跑团意图类别设计器。根据未分类的玩家行动，提议最多 3 个"
                    "新意图类别。只在确有连贯模式时提议；没有就返回空数组，"
                    "禁止为了凑数强行归类。只输出 JSON："
                    '{"candidates":[{"id":"kebab-case","name":"中文名",'
                    '"description":"适用边界","examples":["..."],'
                    '"tool_hints":["..."],"rationale":"为什么现有类别不适用"}]}'
                ),
            },
            {
                "role": "user",
                "content": json.dumps(
                    {"unclassified_actions": actions[:80]}, ensure_ascii=False
                ),
            },
        ],
    }
    headers = {
        "Authorization": f"Bearer {settings.deepseek_api_key}",
        "Content-Type": "application/json",
    }
    try:
        started = time.perf_counter()
        with httpx.Client(
            timeout=settings.intent_preclassify_timeout_seconds * 3
        ) as client:
            response = client.post(
                f"{settings.deepseek_base_url.rstrip('/')}/chat/completions",
                json=payload,
                headers=headers,
            )
            response.raise_for_status()
            data = response.json()
        record_llm_usage(
            purpose="intent_cluster",
            model=str(payload.get("model") or ""),
            usage=data.get("usage"),
            latency_ms=(time.perf_counter() - started) * 1000,
            metadata={"actions_count": min(len(actions), 80)},
        )
        content = str(data["choices"][0]["message"]["content"])
    except Exception as exc:
        return {
            "status": "error",
            "candidates": [],
            "note": str(exc)[:300],
            "usage": {},
        }
    usage = data.get("usage") or {}
    if not content.strip():
        return {
            "status": "error",
            "candidates": [],
            "note": "模型只输出思维链，content 为空；需要更高 max_tokens。",
            "usage": usage,
        }
    candidates = parse_candidates(content)
    return {
        "status": "proposed" if candidates else "no_candidates",
        "candidates": candidates,
        "usage": usage,
    }
