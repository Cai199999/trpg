"""辅助行动 Agent：只读当前一段 GM 叙事，给玩家 3 个可尝试的行动。

边界：
- 每次调用只带当前叙事，不带历史、角色卡、节点或隐藏信息；
- 只总结“此刻可以做什么”，不推测后续走向；
- 选项是提示，不自动执行、不替玩家决定；
- 输出失败/无模型时返回空，不影响主回合。
"""

from __future__ import annotations

import json
from typing import Any

import httpx

from app.config import settings
from app.infrastructure.llm.base import reasoning_effort_param


class ActionOptionAgent:
    def generate(self, *, narration: str) -> dict[str, Any]:
        if not settings.action_option_agent_enabled:
            return {}
        if settings.llm_provider == "mock" or not settings.deepseek_api_key:
            return {}
        text = str(narration or "").strip()
        if not text:
            return {}
        try:
            data = self._generate_with_llm(text)
        except Exception:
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
