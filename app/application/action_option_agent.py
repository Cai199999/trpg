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

from app.application.llm_usage_service import record_llm_usage
from app.config import settings
from app.infrastructure.llm.base import reasoning_effort_param


def build_visible_interaction_context(context: dict[str, Any] | None) -> dict[str, Any]:
    """从 GM 上下文裁剪出玩家可见的交互投影，不包含隐藏真相、暗线或必得事实。"""
    data = context if isinstance(context, dict) else {}
    world = data.get("world") if isinstance(data.get("world"), dict) else {}
    node = world.get("current_node") if isinstance(world.get("current_node"), dict) else {}
    guidance = node.get("guidance") if isinstance(node.get("guidance"), dict) else {}
    clues = [
        {
            "id": str(item.get("id") or ""),
            "text": str(item.get("text") or "")[:120],
        }
        for item in (world.get("discovered_clues") or [])
        if isinstance(item, dict)
    ][-6:]
    npcs = [
        {
            "id": str(item.get("id") or ""),
            "name": str(item.get("name") or item.get("id") or ""),
            "role": str(
                item.get("public_identity")
                or item.get("role")
                or item.get("occupation")
                or ""
            )[:80],
        }
        for item in (world.get("npcs") or [])
        if isinstance(item, dict)
    ][:6]
    inventory = [
        {
            "id": str(item.get("id") or ""),
            "name": str(item.get("name") or item.get("id") or ""),
            "type": str(item.get("item_type") or item.get("kind") or ""),
        }
        for item in (world.get("inventory") or [])
        if isinstance(item, dict)
    ][:6]
    conclusions = [
        {"id": str(item.get("id") or ""), "text": str(item.get("text") or "")[:120]}
        for item in (world.get("known_conclusions") or world.get("conclusions") or [])
        if isinstance(item, dict) and item.get("known") is not False
    ][:4]
    check = data.get("check_detail") if isinstance(data.get("check_detail"), dict) else {}
    check_outcome = str(data.get("check_state") or "")
    if not check_outcome and check.get("outcome"):
        check_outcome = str(check.get("outcome"))
    return {
        "current_node": {
            "title": str(node.get("title") or ""),
            "scene_id": str(node.get("scene_id") or ""),
            "objective": str(guidance.get("standard") or guidance.get("story") or "")[:160],
        },
        "discovered_clues": clues,
        "known_conclusions": conclusions,
        "npcs": npcs,
        "inventory": inventory,
        "check_outcome": check_outcome or "none",
        "scene_pressure": str(data.get("scene_pressure") or "normal"),
    }


def _interaction_entities(context: dict[str, Any] | None) -> list[dict[str, Any]]:
    visible = context if isinstance(context, dict) else {}
    entities: list[dict[str, Any]] = []
    for npc in visible.get("npcs") or []:
        if not isinstance(npc, dict):
            continue
        name = str(npc.get("name") or npc.get("id") or "").strip()
        if not name:
            continue
        entities.append(
            {
                "kind": "npc",
                "id": str(npc.get("id") or ""),
                "name": name,
                "label": f"与{name}交谈",
                "action": f"我向{name}询问相关情况。",
            }
        )
    for clue in visible.get("discovered_clues") or []:
        if not isinstance(clue, dict):
            continue
        text = str(clue.get("text") or "").strip()
        if not text:
            continue
        label = text[:14].rstrip("，。！？；：、,.!?;:").strip() or text[:14]
        entities.append(
            {
                "kind": "clue",
                "id": str(clue.get("id") or ""),
                "name": label,
                "label": f"复查{label}",
                "action": f"我再仔细核对{label}。",
            }
        )
    for item in visible.get("inventory") or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or item.get("id") or "").strip()
        if not name:
            continue
        entities.append(
            {
                "kind": "item",
                "id": str(item.get("id") or ""),
                "name": name,
                "label": f"查看{name}",
                "action": f"我查看{name}。",
            }
        )
    return entities[:8]


class ActionOptionAgent:
    def __init__(self) -> None:
        self._cache: "OrderedDict[str, tuple[float, Future]]" = OrderedDict()
        self._cache_lock = threading.Lock()

    @staticmethod
    def _cache_key(text: str, context: dict[str, Any] | None = None) -> str:
        raw = str(text or "")
        if context:
            raw += "\n" + json.dumps(context, ensure_ascii=False, sort_keys=True)
        return hashlib.sha1(raw.encode("utf-8")).hexdigest()

    def _eligible(self, narration: str) -> bool:
        return bool(
            settings.action_option_agent_enabled
            and settings.llm_provider != "mock"
            and settings.deepseek_api_key
            and str(narration or "").strip()
        )

    @staticmethod
    def _normalize_result(
        data: dict[str, Any],
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if not isinstance(data, dict):
            return {}
        summary = str(data.get("summary") or "").strip()[:80]
        raw_options = data.get("options")
        if not isinstance(raw_options, list):
            return {}
        options: list[str] = []
        option_details: list[dict[str, Any]] = []
        for item in raw_options:
            if isinstance(item, dict):
                raw_label = item.get("label") or item.get("text") or item.get("action")
                kind = str(item.get("kind") or "other").strip()[:16]
                target = str(item.get("target") or "").strip()[:60]
            else:
                raw_label = item
                kind = "other"
                target = ""
            option = " ".join(str(raw_label or "").split()).strip()
            if not option or len(option) > 60:
                continue
            if option in options:
                continue
            options.append(option)
            option_details.append({"label": option, "kind": kind or "other", "target": target})
            if len(options) >= 3:
                break
        if not options:
            return {}
        prompt = str(data.get("prompt") or "").strip()[:80]
        return {
            "summary": summary,
            "prompt": prompt,
            "options": options,
            "option_details": option_details,
            "entities": _interaction_entities(context),
            "source": "agent",
        }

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

    def prefetch(
        self, narration: str, context: dict[str, Any] | None = None
    ) -> Future | None:
        """在叙事校验/后续处理期间后台预热候选行动，结果按叙事+可见状态缓存。"""
        if not settings.action_option_prefetch_enabled or not self._eligible(narration):
            return None
        text = str(narration or "").strip()
        key = self._cache_key(text, context)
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
                data = (
                    self._generate_with_llm(text, context)
                    if context
                    else self._generate_with_llm(text)
                )
                future.set_result(self._normalize_result(data, context))
            except Exception:
                future.set_result({})

        threading.Thread(
            target=_run, name="action-option-prefetch", daemon=True
        ).start()
        return future

    def generate(
        self, *, narration: str, context: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        if not self._eligible(narration):
            return {}
        text = str(narration or "").strip()
        key = self._cache_key(text, context)
        future = self._get_cached_future(key)
        if future is not None:
            try:
                result = future.result(timeout=20.0)
            except Exception:
                result = {}
            if result:
                return dict(result)
        try:
            data = (
                self._generate_with_llm(text, context)
                if context
                else self._generate_with_llm(text)
            )
        except Exception:
            return {}
        return self._normalize_result(data, context)

    def _generate_with_llm(
        self, narration: str, context: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        system = (
            "你是跑团行动提示助手。只读下面“可见状态”和主持人叙事，不参考历史、"
            "不推测后续、不使用隐藏信息。先用不超过 30 字概括玩家此刻面对的局面；"
            "再给 3 个玩家此刻可以尝试的具体行动选项，每个不超过 20 字，"
            "第一人称、具体可执行、彼此不同。选项优先围绕可见的 NPC、线索、道具、"
            "当前节点目标或检定后果；不要编造叙事和可见状态中没有的线索、道具或人物，"
            "不要写行动结果，不要替玩家决定。只输出 JSON："
            '{"summary":"...","prompt":"...","options":['
            '{"label":"...","kind":"investigate|talk|inspect|use|move|other","target":"..."}]}'
        )
        model = settings.action_option_model or settings.deepseek_model
        visible = context if isinstance(context, dict) else {}
        user_payload = {
            "visible_state": visible,
            "narration": narration[-3000:],
        }
        payload = {
            "model": model,
            "temperature": 0.3,
            "max_tokens": settings.action_option_max_tokens,
            "messages": [
                {"role": "system", "content": system},
                {
                    "role": "user",
                    "content": json.dumps(user_payload, ensure_ascii=False),
                },
            ],
            **reasoning_effort_param(),
        }
        started = time.perf_counter()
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
            data = response.json()
            content = str(data["choices"][0]["message"]["content"])
        record_llm_usage(
            purpose="action_option",
            model=model,
            usage=data.get("usage"),
            latency_ms=(time.perf_counter() - started) * 1000,
            metadata={"narration_chars": len(str(narration or ""))},
        )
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
        "只读当前主持人叙事，给出 3 个玩家此刻可尝试的具体行动；"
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
