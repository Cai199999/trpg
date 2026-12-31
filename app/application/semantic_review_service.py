"""可选语义一致性审核：独立 check model，检查叙事是否违背已确立事实。

边界：
- 默认关闭；启用时 model 未显式配置则回退 `deepseek_model` 作为独立 check 层；
- 未启用时不调用；采样由调用方（GameService）按 room_id+turn_id 稳定哈希决定；
- 失败只返回 error（fail-open），不阻塞主流程；
- 只返回结构化 issue 与状态/延迟元数据，不直接改状态；运行期结果由质量中台记录。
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
        ruleset: Any = None,
    ) -> dict[str, Any]:
        model = (
            settings.semantic_review_model
            or settings.deepseek_model
            or ""
        ).strip()
        if (
            not settings.semantic_review_enabled
            or not model
            or not settings.deepseek_api_key
        ):
            return {
                "status": "disabled",
                "ok": True,
                "issues": [],
                "usage": {},
                "model": model,
                "latency_ms": 0,
            }

        system = (
            "你是 TRPG 一致性审核器。只检查叙事是否与给定事实/状态矛盾，"
            "不评价文风。只输出 JSON："
            '{"ok":true|false,"issues":[{"code":"semantic.contradiction",'
            '"detail":"..."}]}。没有矛盾时 ok=true、issues=[]。'
        )
        from app.domain.rulesets.spi import narration_validation_spec_for

        state_data = state if isinstance(state, dict) else {}
        spec = narration_validation_spec_for(ruleset)
        projected_state: dict[str, Any] = {}
        for resource in spec.resources:
            for path in resource.paths:
                current: Any = state_data
                found = True
                for part in path:
                    if isinstance(current, dict) and part in current:
                        current = current[part]
                    else:
                        found = False
                        break
                if found:
                    projected_state[resource.key] = current
                    break
        projected_state.update(
            {
                "clock_min": state_data.get("clock_min"),
                "flags": state_data.get("flags", []),
                "clues": state_data.get("clues", []),
            }
        )
        user = json.dumps(
            {
                "narrative": narrative,
                "required_facts": list(facts or []),
                "state": projected_state,
            },
            ensure_ascii=False,
        )
        request = {
            "model": model,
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
        started = time.perf_counter()
        try:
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
            latency_ms = round((time.perf_counter() - started) * 1000, 1)
            record_llm_usage(
                purpose="semantic_review",
                model=str(request.get("model") or ""),
                usage=data.get("usage"),
                latency_ms=latency_ms,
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
                "model": model,
                "latency_ms": latency_ms,
            }
        except Exception as exc:
            return {
                "status": "error",
                "ok": True,
                "issues": [],
                "usage": {},
                "error": str(exc)[:300],
                "model": model,
                "latency_ms": round((time.perf_counter() - started) * 1000, 1),
            }
