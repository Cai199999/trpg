"""可选语义一致性审核：独立 check model，检查叙事是否违背已确立事实。

边界：
- 默认关闭；必须显式配置 model 与 provider；
- 未配置时不调用、不回退主叙事模型；
- 失败只返回 error，不阻塞主流程；
- 只返回结构化 issue，不直接改状态。
"""

from __future__ import annotations

import json
import time
from typing import Any

import httpx

from app.application.llm_usage_service import record_llm_usage
from app.config import settings
from app.infrastructure.llm.base import reasoning_effort_param


def _extract_json(text: str) -> dict[str, Any]:
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("语义审核输出不是 JSON")
    data = json.loads(text[start : end + 1])
    if not isinstance(data, dict):
        raise ValueError("语义审核输出必须是对象")
    return data


class SemanticReviewService:
    def review(
        self,
        narrative: str,
        *,
        facts: list[str] | None = None,
        state: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if (
            not settings.semantic_review_enabled
            or not settings.semantic_review_model
            or not settings.deepseek_api_key
        ):
            return {"status": "disabled", "ok": True, "issues": [], "usage": {}}

        system = (
            "你是 TRPG 一致性审核器。只检查叙事是否与给定事实/状态矛盾，"
            "不评价文风。只输出 JSON："
            '{"ok":true|false,"issues":[{"code":"semantic.contradiction",'
            '"detail":"..."}]}。没有矛盾时 ok=true、issues=[]。'
        )
        user = json.dumps(
            {
                "narrative": narrative,
                "required_facts": list(facts or []),
                "state": {
                    "hp": (state or {}).get("derived", {}).get("hp"),
                    "san": (state or {}).get("derived", {}).get("san"),
                    "clock_min": (state or {}).get("clock_min"),
                    "flags": (state or {}).get("flags", []),
                    "clues": (state or {}).get("clues", []),
                },
            },
            ensure_ascii=False,
        )
        request = {
            "model": settings.semantic_review_model,
            "temperature": 0.0,
            "max_tokens": settings.semantic_review_max_tokens,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            **reasoning_effort_param(),
        }
        headers = {
            "Authorization": f"Bearer {settings.deepseek_api_key}",
            "Content-Type": "application/json",
        }
        try:
            started = time.perf_counter()
            with httpx.Client(
                timeout=settings.semantic_review_timeout_seconds
            ) as client:
                response = client.post(
                    f"{settings.deepseek_base_url.rstrip('/')}/chat/completions",
                    json=request,
                    headers=headers,
                )
                response.raise_for_status()
                data = response.json()
            record_llm_usage(
                purpose="semantic_review",
                model=str(request.get("model") or ""),
                usage=data.get("usage"),
                latency_ms=(time.perf_counter() - started) * 1000,
                metadata={
                    "narrative_chars": len(str(narrative or "")),
                    "facts_count": len(list(facts or [])),
                },
            )
            content = str(data["choices"][0]["message"]["content"])
            parsed = _extract_json(content)
            issues = [
                {
                    "code": str(item.get("code") or "semantic.contradiction"),
                    "severity": "error",
                    "detail": str(item.get("detail") or ""),
                }
                for item in parsed.get("issues") or []
                if isinstance(item, dict)
            ]
            return {
                "status": "ok",
                "ok": bool(parsed.get("ok", not issues)),
                "issues": issues,
                "usage": dict(data.get("usage") or {}),
            }
        except Exception as exc:
            return {
                "status": "error",
                "ok": True,
                "issues": [],
                "usage": {},
                "error": str(exc)[:300],
            }
