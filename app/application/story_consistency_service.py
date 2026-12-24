"""生成后一致性修订：用受限 patch 修复机制/时间线/道具/规则例外等语义矛盾。

边界：
- 只允许修订叙事文本与一致性字段，禁止改 case_facts、节点/线索/结局 ID 与拓扑；
- patch 应用后复跑确定性修复与核心快照校验，任一失败则拒绝整份修订；
- 默认关闭；真实模型不可用时显式记录 unavailable/failed，不静默 mock。
"""

from __future__ import annotations

import copy
import json
from typing import Any, Callable

from app.application.story_stage_llm_service import parse_stage_json
from app.config import settings

PROMPT_VERSION = "story_consistency.v1"
ConsistencyLLM = Callable[[dict[str, Any]], dict[str, Any]]

_PATCHABLE_TOP_KEYS = (
    "gm_truth",
    "world_facts",
    "timeline_anchors",
    "san_triggers",
    "key_nodes",
    "clues",
    "endings",
    "npcs",
)

_CORE_SNAPSHOT_KEYS = (
    "case_facts",
    "key_nodes",
    "clues",
    "endings",
    "npcs",
)

_PATCHABLE_LIST_FIELDS: dict[str, set[str]] = {
    "key_nodes": {
        "title",
        "guidance",
        "required_facts",
        "key_items",
        "summary",
        "beats_required",
        "pressure",
    },
    "clues": {
        "text",
        "critical_detail",
        "source_note",
        "reveal_terms",
        "source_npc",
        "requires_item",
    },
    "endings": {
        "title",
        "summary",
        "epilogue",
        "choice",
        "choice_label",
        "choice_narrative",
    },
    "npcs": {
        "goal",
        "desire",
        "fear",
        "flaw",
        "mask",
        "voice",
        "trust_condition",
        "knowledge",
        "knowledge_tiers",
        "suppressed_pressure",
    },
}

_PROTECTED_LIST_FIELDS: dict[str, tuple[str, ...]] = {
    "key_nodes": ("id", "links", "scene_id", "keywords"),
    "clues": ("id", "node_id", "source_group", "truth_status", "clue_role"),
    "endings": ("id", "theme_axis", "condition", "keywords"),
    "npcs": ("id", "name", "secret", "role", "public_identity"),
}


def _merge_list_patch(
    existing: Any,
    patch_items: Any,
    key: str,
) -> tuple[list[dict[str, Any]], bool, str]:
    """按 id 合并数组 patch：只覆盖白名单文案字段，保护核心字段不被改写。"""
    if not isinstance(existing, list) or not isinstance(patch_items, list):
        return [], False, f"invalid_patch:{key}"
    merged_by_id: dict[str, dict[str, Any]] = {}
    ordered: list[dict[str, Any]] = []
    for item in existing:
        if not isinstance(item, dict):
            continue
        item_id = _txt(item.get("id"))
        copy_item = copy.deepcopy(item)
        ordered.append(copy_item)
        if item_id:
            merged_by_id[item_id] = copy_item
    changed = False
    allowed = _PATCHABLE_LIST_FIELDS.get(key, set())
    protected = _PROTECTED_LIST_FIELDS.get(key, ())
    for raw in patch_items:
        if not isinstance(raw, dict):
            continue
        item_id = _txt(raw.get("id"))
        if not item_id or item_id not in merged_by_id:
            continue
        target = merged_by_id[item_id]
        for field in protected:
            if field in raw and raw[field] != target.get(field):
                return existing, False, f"protected_field_changed:{key}.{field}"
        for field in allowed:
            if field in raw and raw[field] != target.get(field):
                target[field] = copy.deepcopy(raw[field])
                changed = True
    return ordered, changed, ""


def _txt(value: Any) -> str:
    return str(value or "").strip()


def _core_signature(story: dict[str, Any]) -> dict[str, Any]:
    """提取不可变核心签名：ID、拓扑、真相与关键事实。"""
    nodes = [
        {
            "id": _txt(node.get("id")),
            "links": [
                {
                    "to": _txt(link.get("to")),
                    "conditions": copy.deepcopy(link.get("conditions")),
                    "keywords": copy.deepcopy(link.get("keywords")),
                }
                for link in (node.get("links") or [])
                if isinstance(link, dict)
            ],
        }
        for node in (story.get("key_nodes") or [])
        if isinstance(node, dict)
    ]
    clues = [
        {
            "id": _txt(clue.get("id")),
            "node_id": _txt(clue.get("node_id")),
            "source_group": _txt(clue.get("source_group")),
            "truth_status": _txt(clue.get("truth_status")),
        }
        for clue in (story.get("clues") or [])
        if isinstance(clue, dict)
    ]
    endings = [
        {"id": _txt(ending.get("id")), "theme_axis": _txt(ending.get("theme_axis"))}
        for ending in (story.get("endings") or [])
        if isinstance(ending, dict)
    ]
    npcs = [
        {
            "id": _txt(npc.get("id")),
            "name": _txt(npc.get("name")),
            "secret": _txt(npc.get("secret")),
        }
        for npc in (story.get("npcs") or [])
        if isinstance(npc, dict)
    ]
    return {
        "case_facts": copy.deepcopy(story.get("case_facts") or {}),
        "nodes": nodes,
        "clues": clues,
        "endings": endings,
        "npcs": npcs,
    }


def _compact_story_payload(story: dict[str, Any]) -> dict[str, Any]:
    return {
        "title": _txt(story.get("title")),
        "premise": _txt(story.get("premise")),
        "opening": _txt(story.get("opening")),
        "case_facts": copy.deepcopy(story.get("case_facts") or {}),
        "gm_truth": story.get("gm_truth"),
        "world_facts": copy.deepcopy(story.get("world_facts") or []),
        "timeline_anchors": copy.deepcopy(story.get("timeline_anchors") or []),
        "san_triggers": copy.deepcopy(story.get("san_triggers") or []),
        "key_nodes": [
            {
                "id": node.get("id"),
                "title": node.get("title"),
                "guidance": node.get("guidance"),
                "required_facts": copy.deepcopy(node.get("required_facts") or []),
                "key_items": copy.deepcopy(node.get("key_items") or []),
            }
            for node in (story.get("key_nodes") or [])
            if isinstance(node, dict)
        ],
        "clues": [
            {
                key: clue.get(key)
                for key in (
                    "id",
                    "node_id",
                    "source_group",
                    "truth_status",
                    "clue_role",
                    "text",
                    "critical_detail",
                    "source_note",
                    "reveal_terms",
                    "conclusion_ids",
                    "source_npc",
                )
            }
            for clue in (story.get("clues") or [])
            if isinstance(clue, dict)
        ],
        "endings": [
            {
                key: ending.get(key)
                for key in (
                    "id",
                    "title",
                    "summary",
                    "epilogue",
                    "choice",
                    "choice_label",
                    "choice_narrative",
                    "theme_axis",
                    "condition",
                )
            }
            for ending in (story.get("endings") or [])
            if isinstance(ending, dict)
        ],
        "npcs": [
            {
                key: npc.get(key)
                for key in (
                    "id",
                    "name",
                    "role",
                    "public_identity",
                    "goal",
                    "desire",
                    "fear",
                    "flaw",
                    "mask",
                    "voice",
                    "trust_condition",
                    "knowledge",
                    "knowledge_tiers",
                )
            }
            for npc in (story.get("npcs") or [])
            if isinstance(npc, dict)
        ],
    }


def build_consistency_messages(payload: dict[str, Any]) -> list[dict[str, str]]:
    system = (
        "你是跑团故事一致性修订器。只输出 JSON，不要 Markdown。"
        "检查并修复机制说明、开场、世界书、关键节点、线索、结局、时间线与关键道具之间的语义矛盾："
        "同一机制规则的方向/时序/例外条件必须一致；时间线日期一致；"
        "关键道具持有者/位置一致；默认/触发状态说法一致；开场不得重复首节点现象；"
        "SAN 触发现象必须符合机制说明。不得改变 case_facts、节点/线索/结局 ID 与拓扑、"
        "线索来源分组与真伪属性、NPC 名称与秘密。"
    )
    instruction = (
        "只输出 JSON：{\"issues_found\":[{\"code\":\"...\",\"detail\":\"...\"}],"
        "\"patches\":{\"gm_truth\":\"可选\",\"world_facts\":[..]可选,"
        "\"timeline_anchors\":[..],\"san_triggers\":[..],\"key_nodes\":[..],"
        "\"clues\":[..],\"endings\":[..],\"npcs\":[..]}}。"
        "patches 只需包含需要修改的顶层字段，未修改字段不要返回；"
        "数组字段必须保留原有全部 ID 与顺序、节点 links 与线索 node_id/source_group/truth_status、"
        "结局 id/theme_axis 不变；修改要最小化并保持事实一致。"
    )
    user = json.dumps(
        {
            "prompt_version": PROMPT_VERSION,
            "task": instruction,
            "story": payload,
        },
        ensure_ascii=False,
    )
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]


def default_consistency_llm_call(payload: dict[str, Any]) -> dict[str, Any]:
    import httpx

    if settings.llm_provider == "mock" or not settings.deepseek_api_key:
        raise RuntimeError(
            "真实模型未配置（LLM_PROVIDER=mock 或缺少 DEEPSEEK_API_KEY），拒绝静默回退 mock"
        )
    model = (
        settings.story_consistency_model
        or settings.story_generation_model
        or settings.story_pipeline_model
        or settings.deepseek_model
    )
    body = {
        "model": model,
        "temperature": 0.1,
        "max_tokens": int(settings.story_consistency_max_tokens or 16384),
        "messages": build_consistency_messages(payload),
    }
    headers = {
        "Authorization": f"Bearer {settings.deepseek_api_key}",
        "Content-Type": "application/json",
    }
    with httpx.Client(
        timeout=float(settings.story_consistency_timeout_seconds or 180.0)
    ) as client:
        response = client.post(
            f"{settings.deepseek_base_url.rstrip('/')}/chat/completions",
            json=body,
            headers=headers,
        )
        response.raise_for_status()
        choice = response.json()["choices"][0]
        content = str(choice["message"].get("content") or "")
        finish_reason = str(choice.get("finish_reason") or "")
    if finish_reason == "length":
        raise ValueError("一致性修订输出被 token 上限截断")
    return parse_stage_json(content)


def _validate_patch(story: dict[str, Any], patched: dict[str, Any]) -> tuple[bool, str]:
    if _core_signature(story) != _core_signature(patched):
        return False, "core_signature_changed"
    # 额外保护：关键字段不得被清空或改成不合法类型。
    if patched.get("gm_truth") in (None, ""):
        return False, "gm_truth_empty"
    for key in ("key_nodes", "clues", "endings", "npcs"):
        if key in story and not isinstance(patched.get(key), list):
            return False, f"invalid_type:{key}"
    return True, ""


class StoryConsistencyService:
    def __init__(self, *, llm_call: ConsistencyLLM | None = None) -> None:
        self._llm_call = llm_call

    def revise(
        self,
        story: dict[str, Any],
        *,
        llm_call: ConsistencyLLM | None = None,
        use_llm: bool | None = None,
    ) -> dict[str, Any]:
        if not isinstance(story, dict):
            return story
        enabled = (
            bool(use_llm)
            if use_llm is not None
            else bool(settings.story_consistency_llm_enabled)
        )
        if not enabled:
            return story
        current = copy.deepcopy(story)
        call = llm_call or self._llm_call
        if call is None:
            if settings.llm_provider == "mock" or not settings.deepseek_api_key:
                current["consistency_revision"] = {
                    "status": "unavailable",
                    "prompt_version": PROMPT_VERSION,
                    "reason": "真实模型未配置，跳过一致性修订（不静默回退 mock）",
                }
                return current
            call = default_consistency_llm_call
        payload = _compact_story_payload(current)
        try:
            response = call(payload)
        except Exception as exc:  # noqa: BLE001
            current["consistency_revision"] = {
                "status": "failed",
                "prompt_version": PROMPT_VERSION,
                "error": str(exc)[:300],
            }
            return current
        patches = (
            response.get("patches") if isinstance(response, dict) else None
        )
        issues = (
            response.get("issues_found") if isinstance(response, dict) else None
        )
        if not isinstance(patches, dict) or not patches:
            current["consistency_revision"] = {
                "status": "no_patch",
                "prompt_version": PROMPT_VERSION,
                "issues_found": issues if isinstance(issues, list) else [],
                "changed_keys": [],
            }
            return current
        candidate = copy.deepcopy(current)
        applied_keys: list[str] = []
        for key in _PATCHABLE_TOP_KEYS:
            if key not in patches:
                continue
            if key in _PATCHABLE_LIST_FIELDS:
                merged, changed, error = _merge_list_patch(
                    current.get(key) or [], patches[key], key
                )
                if error:
                    current["consistency_revision"] = {
                        "status": "rejected",
                        "prompt_version": PROMPT_VERSION,
                        "reason": error,
                        "issues_found": issues if isinstance(issues, list) else [],
                        "changed_keys": applied_keys,
                    }
                    return current
                if not changed:
                    continue
                candidate[key] = merged
                applied_keys.append(key)
                continue
            candidate[key] = copy.deepcopy(patches[key])
            applied_keys.append(key)
        if not applied_keys:
            current["consistency_revision"] = {
                "status": "no_patch",
                "prompt_version": PROMPT_VERSION,
                "issues_found": issues if isinstance(issues, list) else [],
                "changed_keys": [],
            }
            return current
        ok, reason = _validate_patch(current, candidate)
        if not ok:
            current["consistency_revision"] = {
                "status": "rejected",
                "prompt_version": PROMPT_VERSION,
                "reason": reason,
                "issues_found": issues if isinstance(issues, list) else [],
                "changed_keys": applied_keys,
            }
            return current
        from app.domain.story_graph import (
            normalize_generated_san_triggers,
            repair_story_quality_contract,
        )

        candidate["san_triggers"] = normalize_generated_san_triggers(
            candidate,
            ruleset_id=str((candidate.get("ruleset") or {}).get("id") or ""),
        )
        candidate = repair_story_quality_contract(
            candidate,
            ruleset_id=str((candidate.get("ruleset") or {}).get("id") or ""),
        )
        ok_after, reason_after = _validate_patch(current, candidate)
        if not ok_after:
            current["consistency_revision"] = {
                "status": "rejected",
                "prompt_version": PROMPT_VERSION,
                "reason": f"post_repair:{reason_after}",
                "issues_found": issues if isinstance(issues, list) else [],
                "changed_keys": applied_keys,
            }
            return current
        candidate["consistency_revision"] = {
            "status": "applied",
            "prompt_version": PROMPT_VERSION,
            "issues_found": issues if isinstance(issues, list) else [],
            "changed_keys": applied_keys,
            "quality_repairs": list(candidate.get("quality_repairs") or []),
        }
        return candidate
