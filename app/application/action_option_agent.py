"""辅助行动 Agent：只读当前一段 GM 叙事，给玩家 3 个可尝试的行动。

边界：
- 每次调用只带当前叙事，不带历史、角色卡、节点或隐藏信息；
- 只总结“此刻可以做什么”，不推测后续走向；
- 选项是提示，不自动执行、不替玩家决定；
- 输出失败/无模型时返回空，不影响主回合。
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from collections import OrderedDict
from concurrent.futures import Future
from typing import Any

import httpx

from app.config import settings
from app.infrastructure.llm.base import reasoning_effort_param


class ActionOptionAgent:
    def __init__(self) -> None:
        self._cache: "OrderedDict[str, tuple[float, Future]]" = OrderedDict()
        self._cache_lock = threading.Lock()

    @staticmethod
    def _cache_key(text: str) -> str:
        return hashlib.sha1(text.encode("utf-8")).hexdigest()

    def _eligible(self, narration: str) -> bool:
        return bool(
            settings.action_option_agent_enabled
            and settings.llm_provider != "mock"
            and settings.deepseek_api_key
            and str(narration or "").strip()
        )

    @staticmethod
    def _normalize_result(data: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(data, dict):
            return {}
        summary = str(data.get("summary") or "").strip()[:80]
        raw_options = data.get("options")
        if not isinstance(raw_options, list):
            return {}
        options: list[str] = []
        for item in raw_options:
            option = " ".join(str(item or "").split()).strip()
            if not option or len(option) > 60:
                continue
            if option in options:
                continue
            options.append(option)
            if len(options) >= 3:
                break
        if not options:
            return {}
        return {"summary": summary, "options": options, "source": "agent"}

    def _get_cached_future(self, key: str) -> Future | None:
        now = time.time()
        ttl = max(1, int(settings.action_option_cache_ttl_seconds))
        with self._cache_lock:
            entry = self._cache.get(key)
            if entry is None:
                return None
            created, future = entry
            if now - created > ttl:
                self._cache.pop(key, None)
                return None
            if future.done() and future.exception() is not None:
                self._cache.pop(key, None)
                return None
            self._cache.move_to_end(key)
            return future

    def prefetch(self, narration: str) -> Future | None:
        """在叙事校验/后续处理期间后台预热候选行动，结果按叙事文本缓存。"""
        if not settings.action_option_prefetch_enabled or not self._eligible(narration):
            return None
        text = str(narration or "").strip()
        key = self._cache_key(text)
        existing = self._get_cached_future(key)
        if existing is not None:
            return existing
        future: Future = Future()
        with self._cache_lock:
            self._cache[key] = (time.time(), future)
            self._cache.move_to_end(key)
            limit = max(1, int(settings.action_option_cache_max_entries))
            while len(self._cache) > limit:
                self._cache.popitem(last=False)

        def _run() -> None:
            try:
                data = self._generate_with_llm(text)
                future.set_result(self._normalize_result(data))
            except Exception:
                future.set_result({})

        threading.Thread(
            target=_run, name="action-option-prefetch", daemon=True
        ).start()
        return future

    def generate(self, *, narration: str) -> dict[str, Any]:
        if not self._eligible(narration):
            return {}
        text = str(narration or "").strip()
        key = self._cache_key(text)
        future = self._get_cached_future(key)
        if future is not None:
            try:
                result = future.result(timeout=20.0)
            except Exception:
                result = {}
            if result:
                return dict(result)
        try:
            data = self._generate_with_llm(text)
        except Exception:
            return {}
        return self._normalize_result(data)

    def _generate_with_llm(self, narration: str) -> dict[str, Any]:
        system = (
            "你是跑团行动提示助手。只读下面这一段 GM 叙事，不参考历史、"
            "不推测后续。先用不超过 30 字概括玩家此刻面对的局面；"
            "再给 3 个玩家此刻可以尝试的具体行动选项，每个不超过 20 字，"
            "第一人称、具体可执行、彼此不同。不要编造叙事中没有的线索或道具，"
            "不要写行动结果，不要替玩家决定。只输出 JSON："
            '{"summary":"...","options":["...","...","..."]}'
        )
        model = settings.action_option_model or settings.deepseek_model
        payload = {
            "model": model,
            "temperature": 0.3,
            "max_tokens": settings.action_option_max_tokens,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": narration[-3000:]},
            ],
            **reasoning_effort_param(),
        }
        with httpx.Client(timeout=20) as client:
            response = client.post(
                f"{settings.deepseek_base_url.rstrip('/')}/chat/completions",
                json=payload,
                headers={
                    "Authorization": f"Bearer {settings.deepseek_api_key}",
                    "Content-Type": "application/json",
                },
            )
            response.raise_for_status()
            content = str(response.json()["choices"][0]["message"]["content"])
        start = content.find("{")
        end = content.rfind("}")
        if start < 0 or end <= start:
            return {}
        data = json.loads(content[start : end + 1])
        return data if isinstance(data, dict) else {}


def extract_action_options(
    call_model,
    *,
    narration: str,
) -> dict[str, Any]:
    """可测试的纯函数：调用方注入模型。"""
    system = (
        "只读当前 GM 叙事，给出 3 个玩家此刻可尝试的具体行动；"
        "不推测后续、不编造线索、不写结果。输出 JSON："
        '{"summary":"...","options":["...","...","..."]}'
    )
    content = call_model(
        [
            {"role": "system", "content": system},
            {"role": "user", "content": narration},
        ]
    )
    start = content.find("{")
    end = content.rfind("}")
    if start < 0 or end <= start:
        return {}
    data = json.loads(content[start : end + 1])
    options = data.get("options") if isinstance(data, dict) else None
    if not isinstance(options, list):
        return {}
    cleaned = []
    for item in options:
        text = " ".join(str(item or "").split()).strip()
        if text and len(text) <= 60 and text not in cleaned:
            cleaned.append(text)
    return {
        "summary": str(data.get("summary") or "").strip()[:80],
        "options": cleaned[:3],
    }
