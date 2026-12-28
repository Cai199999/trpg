"""LLM 意图预分类：只做软提示，不限制工具或路由。

默认关闭；开启后多一次很小的模型调用，产出 intent_hint，
用于更短的规划提示与飞轮统计。没有合适类别必须返回 unclassified。
"""

from __future__ import annotations

import json
import time
from typing import Any

import httpx

from app.application.intent_classifier import (
    UNCLASSIFIED_LABEL,
    all_intent_labels,
    is_known_intent_label,
    normalize_intent_label,
)
from app.application.intent_registry import load_categories
from app.application.llm_usage_service import record_llm_usage
from app.config import settings
from app.infrastructure.llm.openai_compat import _extract_json

_CATEGORY_HINTS = {
    "combat": "攻击、战斗、伤害、制服、闪避",
    "investigate": "调查、观察、搜查、聆听、阅读、研究",
    "social": "交谈、说服、欺骗、威胁、打听、谈判",
    "move": "移动、攀爬、赶路、进入新区域",
    "skill": "使用专业技能或属性检定，但不属于以上类别",
    "item": "使用、拿取、丢弃、转移道具",
    "rest": "休息、治疗、恢复",
    "session_start": "开局、继续、初始化",
    "meta_probe": "询问系统、规则、提示或元信息",
    "unclassified": "没有合适类别，或需要想象力/临场发挥",
}


class LlmIntentClassifier:
    """一次轻量 LLM 调用，输出结构化 intent_hint。"""

    def __init__(self, model: str = "") -> None:
        self.model = (
            model or settings.intent_preclassify_model or settings.deepseek_model
        )

    def classify(self, action: str) -> dict[str, Any] | None:
        text = str(action or "").strip()
        if not text or settings.llm_provider == "mock" or not settings.deepseek_api_key:
            return None
        registry = {item["id"]: item["description"] for item in load_categories()}
        categories = {
            label: _CATEGORY_HINTS.get(label) or registry.get(label, "")
            for label in all_intent_labels()
        }
        system = (
            "你是跑团意图分类器。只输出 JSON："
            '{"label":"...","confidence":0.0,"novelty":false,"rationale":"..."}。'
            "从给定类别中选一个；没有合适类别时必须返回 unclassified，"
            "禁止为了命中而选择“最接近”的类别。"
        )
        user = json.dumps(
            {"action": text, "categories": categories}, ensure_ascii=False
        )
        payload = {
            "model": self.model,
            "temperature": 0.0,
            "max_tokens": settings.intent_preclassify_max_tokens,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        headers = {
            "Authorization": f"Bearer {settings.deepseek_api_key}",
            "Content-Type": "application/json",
        }
        started = time.perf_counter()
        try:
            with httpx.Client(
                timeout=settings.intent_preclassify_timeout_seconds
            ) as client:
                response = client.post(
                    f"{settings.deepseek_base_url.rstrip('/')}/chat/completions",
                    json=payload,
                    headers=headers,
                )
                response.raise_for_status()
                data = response.json()
            record_llm_usage(
                purpose="intent_classify",
                model=str(payload.get("model") or ""),
                usage=data.get("usage"),
                latency_ms=(time.perf_counter() - started) * 1000,
                metadata={"text_chars": len(str(text or ""))},
            )
            content = str(data["choices"][0]["message"]["content"])
            parsed = _extract_json(content)
        except Exception:
            return None
        label = normalize_intent_label(parsed.get("label"))
        if not is_known_intent_label(label):
            label = UNCLASSIFIED_LABEL
        try:
            confidence = float(parsed.get("confidence") or 0.0)
        except (TypeError, ValueError):
            confidence = 0.0
        return {
            "label": label,
            "confidence": round(max(0.0, min(1.0, confidence)), 2),
            "novelty": bool(parsed.get("novelty")),
            "rationale": str(parsed.get("rationale") or "")[:200],
            "latency_ms": round((time.perf_counter() - started) * 1000, 1),
            "usage": data.get("usage") or {},
        }
