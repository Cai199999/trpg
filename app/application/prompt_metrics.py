"""Prompt 分段预算：把一次 LLM 调用的上下文拆成可观测的 token 估算段。

用法：
- ``context_sections``：按 context 顶层字段估算 token；
- ``merge_prompt_sections``：合并 plan/narrate 等阶段的估算；
- 真实模型客户端会把系统提示分段与上下文分段一起写进 ``LLMResult.meta``，
  GameService 再把它写进 TurnSnapshot.extra，供诊断与脚本汇总。

注意：这是估算值，不是模型 tokenizer 的精确计数；用于找瓶颈，不用于计费。
"""

from __future__ import annotations

import json
from typing import Any

from app.domain.token_budget import estimate_tokens

# 只统计对 token 影响大的顶层字段，避免把元数据拆得过碎。
_CONTEXT_KEYS = (
    "ruleset",
    "module",
    "world",
    "story_bible",
    "state",
    "character",
    "scene",
    "messages",
    "retrieval",
    "memory",
    "secret",
    "keeper",
    "tool_results",
    "check_detail",
)


def _as_text(value: Any) -> str:
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, default=str)
    return str(value or "")


def context_sections(context: dict[str, Any] | None) -> dict[str, int]:
    """按 context 顶层字段估算 token；未知字段合并到 other。"""
    if not isinstance(context, dict):
        return {}
    sections: dict[str, int] = {}
    other = 0
    for key, value in context.items():
        text = _as_text(value)
        if not text:
            continue
        tokens = estimate_tokens(text)
        if key in _CONTEXT_KEYS:
            sections[key] = tokens
        else:
            other += tokens
    if other:
        sections["other"] = other
    return sections


def merge_prompt_sections(
    *groups: dict[str, Any] | None,
) -> dict[str, int]:
    """把多组分段估算相加；非整数值忽略。"""
    merged: dict[str, int] = {}
    for group in groups:
        if not isinstance(group, dict):
            continue
        for key, value in group.items():
            if isinstance(value, (int, float)):
                merged[str(key)] = merged.get(str(key), 0) + int(value)
    return merged
