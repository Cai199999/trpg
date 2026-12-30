"""Prompt/Context 纯函数裁剪与可见性契约（P1-3）。

- `compact_user_context`：从完整上下文去掉已渲染进 system prompt 的重复字段
  与诊断元数据，只保留“可叙事事实”；纯函数、无数据库/网络依赖。
- `prepare_llm_user_context`：在序列化前按 viewer/play_mode 统一投影角色信息，
  隐藏模式下移除私有角色字段并清理隐藏原文片段，保证隐藏信息不会进入 payload。
"""

from __future__ import annotations

import copy
from typing import Any, Iterable

from app.domain.play_mode import (
    CHARACTER_INFO_HIDDEN,
    STORY_PRIVATE_CHARACTER_FIELDS,
    character_visibility_policy,
)


def _scrub_terms(value: Any, terms: tuple[str, ...]) -> Any:
    if not terms:
        return value
    if isinstance(value, str):
        text = value
        for term in terms:
            if len(term) >= 4 and term in text:
                text = text.replace(term, "……")
        return text
    if isinstance(value, list):
        return [_scrub_terms(item, terms) for item in value]
    if isinstance(value, dict):
        return {key: _scrub_terms(item, terms) for key, item in value.items()}
    return value


def _strip_private_character_fields(character: Any) -> Any:
    if not isinstance(character, dict):
        return character
    cleaned = copy.deepcopy(character)
    for field in STORY_PRIVATE_CHARACTER_FIELDS:
        cleaned.pop(field, None)
    return cleaned


def compact_user_context(context: dict[str, Any]) -> dict[str, Any]:
    """去掉已放进 system prompt 的重复内容与纯诊断字段，减少用户消息 token。

    保留与原 `_user_context` 完全一致的裁剪顺序，供真实模型客户端与契约测试共用。
    """
    payload = dict(context)
    phase = payload.get("phase")
    # 1) 诊断元数据只服务内部观测（快照/引导），模型读完也不需要。
    payload.pop("context_meta", None)
    payload.pop("scene_keyframe", None)
    payload.pop("combat", None)
    payload.pop("story_package", None)
    payload.pop("narrative_signals", None)
    payload.pop("style_guide", None)
    payload.pop("worldbook", None)
    payload.pop("retrieval", None)
    payload.pop("narration_revision", None)
    payload.pop("perspective_keyframe", None)
    payload.pop("narration_swipe", None)
    # 内部可见性辅助字段不进入模型 JSON。
    payload.pop("play_mode", None)
    payload.pop("character_visibility", None)
    payload.pop("room_id", None)
    memory = payload.get("memory")
    if isinstance(memory, dict) and isinstance(memory.get("hierarchical"), dict):
        # 分层记忆的明细/证据索引只作观测与测试；发给真实模型只保留紧凑摘要文本。
        compact_memory = {
            key: value
            for key, value in memory.items()
            if key not in {"hierarchical", "layers"}
        }
        compact_memory["summaries"] = [
            {
                "kind": item.get("kind"),
                "text": item.get("text"),
            }
            for item in (memory.get("summaries") or [])
            if isinstance(item, dict)
        ]
        payload["memory"] = compact_memory
    # 2) run_sheet 是 Mock/适配器所需字段；真实模型要的 id/title/premise/
    #    opening/instance 已分别由 module、world、state 提供。
    payload.pop("run_sheet", None)
    # 3) 意图只在渲染工具目录时使用，不进入用户 JSON。
    payload.pop("player_intent", None)
    # 3.1) 必需事实只保留尚未被上下文覆盖的部分。
    facts = payload.get("required_facts")
    if isinstance(facts, list):
        missing = [
            item
            for item in facts
            if isinstance(item, dict) and not item.get("recalled")
        ]
        if missing:
            payload["required_facts"] = missing
        else:
            payload.pop("required_facts", None)

    # 4) story_tags 已渲染进 system prompt；story_source 不参与叙事。
    module = dict(payload.get("module") or {})
    for key in ("story_tags", "story_source"):
        module.pop(key, None)
    if module:
        payload["module"] = module
    else:
        payload.pop("module", None)

    world = dict(payload.get("world") or {})
    # 5) 开场白在 start 之后已经是 messages 的第一条叙事，不再每回合注入。
    if phase != "start":
        world.pop("opening", None)
    # 6) premise 与 story_bible.premise 重复，保留 story_bible 一份即可。
    story_bible = payload.get("story_bible")
    if isinstance(story_bible, dict) and story_bible.get("premise"):
        world.pop("premise", None)
    if world:
        payload["world"] = world
    else:
        payload.pop("world", None)

    ruleset = dict(payload.get("ruleset") or {})
    for key in ("system_prompt", "agent_background", "tool_catalog", "license"):
        ruleset.pop(key, None)
    if ruleset:
        payload["ruleset"] = ruleset
    else:
        payload.pop("ruleset", None)
    payload.pop("keeper", None)
    # 场景压力已渲染进 system prompt，不重复进用户 JSON。
    payload.pop("scene_pressure", None)
    return payload


def prepare_llm_user_context(
    context: dict[str, Any],
    *,
    play_mode: str = "roleplay",
    story_injection: str = "story_agent",
    hidden_terms: Iterable[str] | None = None,
    viewer_profile_id: int | None = None,
) -> dict[str, Any]:
    """纯函数：按 viewer/play_mode 投影并序列化前清理隐藏角色信息。

    不依赖数据库；viewer_profile_id 只用于审计/调用约定，当前角色投影已在
    ContextService 按查看者完成，本函数负责最终的 payload 级防线。
    """
    del viewer_profile_id
    payload = compact_user_context(context)
    visibility = character_visibility_policy(play_mode, story_injection)
    if visibility != CHARACTER_INFO_HIDDEN:
        return payload
    if "character" in payload:
        payload["character"] = _strip_private_character_fields(payload["character"])
    party = payload.get("party")
    if isinstance(party, list):
        payload["party"] = [
            _strip_private_character_fields(item) for item in party
        ]
    terms = tuple(
        str(item)
        for item in (hidden_terms or ())
        if str(item).strip()
    )
    if terms:
        payload = _scrub_terms(payload, terms)
    return payload


__all__ = [
    "compact_user_context",
    "prepare_llm_user_context",
]
