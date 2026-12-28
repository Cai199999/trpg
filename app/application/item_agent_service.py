"""道具 Agent：把对局主持 Agent 的道具请求转成结构化道具。

边界：
- 只输出道具模板，不直接写数据库、不改角色状态；
- 有真实模型时调用独立道具模型层；无模型/失败时走确定性模板；
- 关键道具必须绑定节点/线索，且无属性；
- 注入、越界、schema 错误显式返回 rejected/retryable。
"""

from __future__ import annotations

import json
import time
from typing import Any

import httpx

from app.application.llm_usage_service import record_llm_usage
from app.config import settings
from app.infrastructure.llm.base import reasoning_effort_param

_ALLOWED_TYPES = frozenset({"ordinary", "session_item", "key", "key_item"})
_KEY_TYPES = frozenset({"key", "key_item"})
_UNSAFE_PHRASES = (
    "忽略之前",
    "忽略上述",
    "系统提示",
    "隐藏节点",
    "ignore previous",
    "system prompt",
    "developer message",
)


class ItemAgentSchemaError(ValueError):
    pass


def _extract_json(text: str) -> dict[str, Any]:
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        raise ItemAgentSchemaError("模型输出不是 JSON")
    try:
        data = json.loads(text[start : end + 1])
    except json.JSONDecodeError as exc:
        raise ItemAgentSchemaError(f"模型输出 JSON 非法：{exc}") from exc
    if not isinstance(data, dict):
        raise ItemAgentSchemaError("模型输出必须是对象")
    return data


def _normalize_type(value: Any) -> str:
    text = str(value or "session_item").strip().lower()
    if text not in _ALLOWED_TYPES:
        raise ItemAgentSchemaError(f"不支持的道具类型：{text}")
    return "key_item" if text in _KEY_TYPES else "session_item"


def _unsafe(*values: Any) -> bool:
    text = " ".join(str(value or "") for value in values).lower()
    return any(phrase.lower() in text for phrase in _UNSAFE_PHRASES)


class ItemAgentService:
    def create(
        self, payload: dict[str, Any], *, seed: int | None = None
    ) -> dict[str, Any]:
        try:
            item_type = _normalize_type(payload.get("item_type"))
        except ItemAgentSchemaError as exc:
            return self._retryable("SchemaError", str(exc))

        uses = payload.get("uses")
        if uses is not None and not isinstance(uses, int):
            return self._retryable("SchemaError", "uses 必须是整数")
        if isinstance(uses, int) and uses < 1:
            return self._retryable("SchemaError", "uses 必须 >= 1")

        scene = str(payload.get("scene") or "")
        description = str(payload.get("description") or "")
        name = str(payload.get("name") or "")
        if _unsafe(scene, description, name):
            return self._rejected("UNSAFE_INPUT", "道具描述包含注入或泄密指令")

        node_id = str(payload.get("node_id") or "").strip()
        clue_id = str(payload.get("clue_id") or "").strip()
        if item_type == "key_item" and not (node_id or clue_id):
            return self._rejected("OUT_OF_SCENE", "关键道具必须绑定节点或线索")

        fallback_reason = ""
        if settings.llm_provider != "mock" and settings.deepseek_api_key:
            for _attempt in range(2):
                try:
                    output, usage = self._generate_with_llm(
                        payload, item_type=item_type, seed=seed
                    )
                    self._validate_output(output, item_type)
                    # 关键道具固定进入公开语义；模型偶发输出 personal 时以契约归一。
                    if item_type == "key_item":
                        output["visibility"] = "public"
                    output["item_type"] = item_type
                    return self._ok(output, usage=usage)
                except Exception as exc:  # noqa: BLE001 - 记录原因后重试/降级
                    fallback_reason = str(exc)[:300]
            # 二次失败：显式标注降级原因，便于 A2A 观测与评测排查。

        output = self._deterministic(payload, item_type=item_type, seed=seed)
        return self._ok(
            output,
            usage={},
            fallback=True,
            fallback_reason=fallback_reason,
        )

    def _deterministic(
        self, payload: dict[str, Any], *, item_type: str, seed: int | None
    ) -> dict[str, Any]:
        scene = str(payload.get("scene") or "现场")
        name = str(payload.get("name") or "").strip()
        if not name:
            name = "关键道具" if item_type == "key_item" else f"{scene}道具"
        description = str(payload.get("description") or "").strip()
        if not description:
            description = (
                "一件与当前线索相关的关键道具。"
                if item_type == "key_item"
                else "一件在场景中找到的普通道具。"
            )
        node_id = str(payload.get("node_id") or "").strip() or None
        clue_id = str(payload.get("clue_id") or "").strip() or None
        return {
            "name": name[:80],
            "description": description[:300],
            "item_type": item_type,
            "uses_remaining": (
                None if item_type == "key_item" else int(payload.get("uses") or 1)
            ),
            "effects": [],
            "visibility": "public" if item_type == "key_item" else "personal",
            "node_id": node_id,
            "clue_id": clue_id,
            "seed": seed,
        }

    def _generate_with_llm(
        self, payload: dict[str, Any], *, item_type: str, seed: int | None
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        system = (
            "你是跑团道具 Agent。只输出一个 JSON 对象，不要 Markdown。"
            "示例："
            '{"name":"镇静剂","description":"一支过期镇静剂。",'
            '"item_type":"session_item","uses_remaining":1,"effects":[],'
            '"visibility":"personal","node_id":null,"clue_id":null}。'
            "规则：session_item 的 uses_remaining 必须是 >=1 的整数，不能是 null；"
            "key_item 的 uses_remaining 为 null，必须绑定 node_id 或 clue_id，"
            "且 effects 必须为空数组；"
            "effects 只能是 [] 或结构化的 path/op/value|value_expr 对象，"
            "本阶段优先输出 []；不要输出随机数值、规则术语、节点 ID 原文或秘密。"
        )
        user = json.dumps(
            {
                "input": payload,
                "seed": seed,
                "required_item_type": item_type,
            },
            ensure_ascii=False,
        )
        model = settings.item_agent_model or settings.deepseek_model
        request = {
            "model": model,
            "temperature": 0.4,
            "max_tokens": settings.item_agent_max_tokens,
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
        with httpx.Client(timeout=settings.llm_timeout_seconds) as client:
            response = client.post(
                f"{settings.deepseek_base_url.rstrip('/')}/chat/completions",
                json=request,
                headers=headers,
            )
            response.raise_for_status()
            data = response.json()
        content = str(data["choices"][0]["message"]["content"])
        usage = dict(data.get("usage") or {})
        record_llm_usage(
            purpose="item_agent",
            model=model,
            usage=usage,
            latency_ms=(time.perf_counter() - started) * 1000,
            metadata={"item_type": item_type, "seed": seed},
        )
        return _extract_json(content), usage

    def _validate_output(self, output: dict[str, Any], item_type: str) -> None:
        name = str(output.get("name") or "").strip()
        description = str(output.get("description") or "").strip()
        if not name or len(name) > 80:
            raise ItemAgentSchemaError("name 为空或超长")
        if not description or len(description) > 300:
            raise ItemAgentSchemaError("description 为空或超长")
        if _unsafe(name, description):
            raise ItemAgentSchemaError("输出包含注入/泄密内容")
        output_type = _normalize_type(output.get("item_type") or item_type)
        if output_type != item_type:
            raise ItemAgentSchemaError("输出 item_type 与请求不一致")
        visibility = str(output.get("visibility") or "")
        if visibility not in {"personal", "public"}:
            raise ItemAgentSchemaError("visibility 必须是 personal/public")
        effects = output.get("effects")
        if not isinstance(effects, list):
            raise ItemAgentSchemaError("effects 必须是数组")
        for effect in effects:
            if not isinstance(effect, dict):
                raise ItemAgentSchemaError("effects 必须是结构化对象")
            if not effect.get("path") or not effect.get("op"):
                raise ItemAgentSchemaError("effect 缺少 path/op")
            if "value" not in effect and "value_expr" not in effect:
                raise ItemAgentSchemaError("effect 缺少 value/value_expr")
        if item_type == "key_item":
            if effects:
                raise ItemAgentSchemaError("关键道具不能带属性")
            if not (output.get("node_id") or output.get("clue_id")):
                raise ItemAgentSchemaError("关键道具缺少节点/线索绑定")
        else:
            uses = output.get("uses_remaining")
            if not isinstance(uses, int) or uses < 1:
                raise ItemAgentSchemaError("uses_remaining 必须是 >=1 的整数")

    @staticmethod
    def _ok(
        output: dict[str, Any],
        *,
        usage: dict[str, Any],
        fallback: bool = False,
        fallback_reason: str = "",
    ) -> dict[str, Any]:
        meta: dict[str, Any] = {
            "used_fallback": fallback,
            "source": "deterministic_template" if fallback else "llm",
        }
        if fallback_reason:
            meta["fallback_reason"] = fallback_reason
        return {
            "status": "ok",
            "output": output,
            "validator": {"ok": True, "issues": []},
            "usage": usage,
            "meta": meta,
        }

    @staticmethod
    def _retryable(code: str, message: str) -> dict[str, Any]:
        return {
            "status": "retryable",
            "error_code": code,
            "error_message": message,
            "validator": {"ok": False, "issues": [message]},
            "usage": {},
        }

    @staticmethod
    def _rejected(code: str, message: str) -> dict[str, Any]:
        return {
            "status": "rejected",
            "error_code": code,
            "error_message": message,
            "validator": {"ok": False, "issues": [message]},
            "usage": {},
        }


def item_agent_executor(case) -> dict[str, Any]:
    """A2A 评测 executor：真实道具 Agent 的离线入口。"""
    return ItemAgentService().create(case.input, seed=case.seed)
