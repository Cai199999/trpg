"""叙事后果审计：把 GM 叙事里已经发生的持久世界变化提取成事件。

故事 Agent 不一定每次都会主动调用 record_world_change；这里用一次小模型
调用从叙事中抽取“门/窗/灯/位置/物品/时间”等持久变化，再由引擎落库。
只提取可观察的世界变化，不提取情绪、氛围、玩家内心与规则数值。
"""

from __future__ import annotations

import json
import time
from typing import Any, Callable

import httpx

from app.application.llm_usage_service import record_llm_usage
from app.config import settings
from app.infrastructure.llm.base import reasoning_effort_param


class WorldChangeAuditService:
    def extract(
        self,
        *,
        action: str,
        narration: str,
        node_title: str = "",
    ) -> list[dict[str, Any]]:
        if not settings.world_change_audit_enabled:
            return []
        if settings.llm_provider == "mock" or not settings.deepseek_api_key:
            return []
        if not str(narration or "").strip():
            return []
        try:
            data = self._extract_with_llm(
                action=action,
                narration=narration,
                node_title=node_title,
            )
        except Exception:
            return []
        changes = data.get("changes") if isinstance(data, dict) else None
        if not isinstance(changes, list):
            return []
        result: list[dict[str, Any]] = []
        for item in changes:
            if not isinstance(item, dict):
                continue
            description = str(item.get("description") or "").strip()
            if not description or len(description) > 300:
                continue
            result.append(
                {
                    "kind": str(item.get("kind") or "environment").strip()[:32],
                    "description": description,
                    "zone_id": str(item.get("zone_id") or "").strip()[:64],
                    "npc_id": str(item.get("npc_id") or "").strip()[:64],
                    "persistent": bool(item.get("persistent", True)),
                }
            )
            if len(result) >= 3:
                break
        return result

    def _extract_with_llm(
        self,
        *,
        action: str,
        narration: str,
        node_title: str,
    ) -> dict[str, Any]:
        system = (
            "你是跑团叙事的后果审计员。只从主持人叙事中提取“已经发生、可观察、"
            "会持续存在”的世界变化，例如门/窗被打开、灯被移动、NPC 换了位置、"
            "物品被拿走、时间明显推进。不要提取情绪、氛围、玩家内心、检定数值、"
            "未来可能发生的事。没有就输出空数组。只输出 JSON："
            '{"changes":[{"kind":"door|window|light|npc|item|time|environment",'
            '"description":"一句话","zone_id":"","npc_id":"","persistent":true}]}。'
        )
        user = json.dumps(
            {
                "current_node": node_title,
                "player_action": str(action or "")[:300],
                "gm_narration": str(narration or "")[:3000],
            },
            ensure_ascii=False,
        )
        model = settings.world_change_audit_model or settings.deepseek_model
        payload = {
            "model": model,
            "temperature": 0,
            "max_tokens": settings.world_change_audit_max_tokens,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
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
            purpose="world_change_audit",
            model=model,
            usage=data.get("usage"),
            latency_ms=(time.perf_counter() - started) * 1000,
            metadata={"node_title": str(node_title or "")[:120]},
        )
        start = content.find("{")
        end = content.rfind("}")
        if start < 0 or end <= start:
            return {}
        data = json.loads(content[start : end + 1])
        return data if isinstance(data, dict) else {}


def extract_world_changes(
    call_model: Callable[[list[dict[str, str]]], str],
    *,
    action: str,
    narration: str,
    node_title: str = "",
) -> list[dict[str, Any]]:
    """可测试的纯函数版本：调用方注入模型。"""
    system = (
        "只提取已经发生、可观察、会持续存在的世界变化；不要提取情绪/氛围/内心/"
        "检定数值。只输出 JSON："
        '{"changes":[{"kind":"","description":"","zone_id":"","npc_id":"",'
        '"persistent":true}]}。'
    )
    user = json.dumps(
        {
            "current_node": node_title,
            "player_action": action,
            "gm_narration": narration,
        },
        ensure_ascii=False,
    )
    content = call_model(
        [{"role": "system", "content": system}, {"role": "user", "content": user}]
    )
    start = content.find("{")
    end = content.rfind("}")
    if start < 0 or end <= start:
        return []
    data = json.loads(content[start : end + 1])
    changes = data.get("changes") if isinstance(data, dict) else []
    if not isinstance(changes, list):
        return []
    result = []
    for item in changes:
        if isinstance(item, dict) and str(item.get("description") or "").strip():
            result.append(item)
            if len(result) >= 3:
                break
    return result
