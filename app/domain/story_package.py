"""StoryPackage v1：故事生成 Agent 交给对局主持 Agent 的只读故事包契约。

- 生成包只包含开局前正史：Blueprint、场景卡、正史节点、线索、NPC、结局、伏笔等；
- 对局期 dynamic / recovery 节点与 generated 结局属于 session overlay，不写回本包；
- 主持 Agent 只读消费，不得反向改写故事包。
"""

from __future__ import annotations

import copy
import hashlib
import json
from typing import Any

from app.domain.session_overlay import strip_runtime_nodes

STORY_PACKAGE_SCHEMA_VERSION = "story_package.v1"

_CANON_FIELDS = (
    "title",
    "premise",
    "opening",
    "genre",
    "tone",
    "difficulty",
    "duration",
    "tags",
    "tag_labels",
    "source",
    "blueprint",
    "scene_cards",
    "clues",
    "npcs",
    "endings",
    "conclusions",
    "worldbook",
    "foreshadowing_plan",
    "foreshadowing_records",
    "hook_events",
    "world_events",
    "npc_events",
    "timeline_anchors",
    "case_facts",
    "world_facts",
    "gm_truth",
    "controlling_idea",
    "dramatic_question",
    "protagonist_profile",
    "antagonist",
    "character_arcs",
    "character_requirements",
    "npc_trust_policy",
    "san_triggers",
    "hazard_triggers",
    "scene",
    "style_guide",
)


def _canonical_hash(payload: Any) -> str:
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _scene_cards(run_sheet: dict[str, Any], blueprint: dict[str, Any]) -> list[dict[str, Any]]:
    direct = run_sheet.get("scene_cards")
    if isinstance(direct, list):
        return copy.deepcopy([item for item in direct if isinstance(item, dict)])
    stages = blueprint.get("stages") if isinstance(blueprint.get("stages"), dict) else {}
    content = (stages.get("scene_cards") or {}).get("content") or {}
    cards = content.get("cards") if isinstance(content, dict) else None
    if isinstance(cards, list):
        return copy.deepcopy([item for item in cards if isinstance(item, dict)])
    cards = []
    for node in run_sheet.get("key_nodes") or []:
        if not isinstance(node, dict) or not node.get("id"):
            continue
        if str(node.get("kind") or "") in {"dynamic", "recovery"}:
            continue
        cards.append(
            {
                "node_id": node.get("id"),
                "title": node.get("title", ""),
                "scene_id": node.get("scene_id", ""),
                "scene_card": copy.deepcopy(node.get("scene_card") or {}),
            }
        )
    return cards


def build_story_package(
    run_sheet: dict[str, Any] | None,
    *,
    story_brief: dict[str, Any] | None = None,
    source: str = "",
    package_id: str = "",
    generation_meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """从正史 run_sheet 构建只读 StoryPackage；自动剔除运行期节点。"""
    raw = copy.deepcopy(run_sheet or {})
    raw.pop("story_package", None)
    canonical = strip_runtime_nodes(raw)
    blueprint = (
        copy.deepcopy(canonical.get("blueprint"))
        if isinstance(canonical.get("blueprint"), dict)
        else {}
    )
    resolved_source = str(
        source or canonical.get("source") or canonical.get("story_source") or "preset"
    )
    resolved_id = str(
        package_id
        or canonical.get("id")
        or (canonical.get("instance") or {}).get("id")
        or canonical.get("title")
        or "story_package"
    )
    package: dict[str, Any] = {
        "schema_version": STORY_PACKAGE_SCHEMA_VERSION,
        "package_id": resolved_id,
        "source": resolved_source,
        "readonly": True,
        "story_brief": copy.deepcopy(story_brief if isinstance(story_brief, dict) else {}),
        "key_nodes": copy.deepcopy(canonical.get("key_nodes") or []),
        "scene_cards": _scene_cards(canonical, blueprint),
    }
    for field in _CANON_FIELDS:
        if field in {"scene_cards"}:
            continue
        if field in canonical:
            package[field] = copy.deepcopy(canonical[field])
    if generation_meta is not None:
        package["generation_meta"] = copy.deepcopy(generation_meta)
    package["canonical_hash"] = _canonical_hash(
        {
            key: value
            for key, value in package.items()
            if key != "canonical_hash"
        }
    )
    return package


def host_story_package_view(package: dict[str, Any] | None) -> dict[str, Any]:
    """给对局主持 Agent 的紧凑只读视图；完整包仍保留在 generation 侧。"""
    if not isinstance(package, dict) or not package:
        return {}
    blueprint = package.get("blueprint") if isinstance(package.get("blueprint"), dict) else {}
    stages = blueprint.get("stages") if isinstance(blueprint.get("stages"), dict) else {}
    blueprint_summary = {
        "schema_version": blueprint.get("schema_version"),
        "blueprint_version": blueprint.get("blueprint_version"),
        "status": blueprint.get("status"),
        "source": blueprint.get("source"),
        "blueprint_hash": blueprint.get("blueprint_hash"),
        "stages": {
            str(name): {
                "status": (stage or {}).get("status") if isinstance(stage, dict) else None,
                "content_hash": (stage or {}).get("content_hash") if isinstance(stage, dict) else None,
            }
            for name, stage in stages.items()
        },
    }
    nodes = [
        {
            "id": node.get("id"),
            "title": node.get("title", ""),
            "kind": node.get("kind", "canon"),
            "summary": str(node.get("summary") or "")[:160],
            "scene_id": node.get("scene_id", ""),
        }
        for node in (package.get("key_nodes") or [])
        if isinstance(node, dict)
    ]
    clues = [
        {
            "id": clue.get("id"),
            "tier": clue.get("tier", "core"),
            "text": str(clue.get("text") or "")[:160],
            "node_id": clue.get("node_id", ""),
        }
        for clue in (package.get("clues") or [])
        if isinstance(clue, dict)
    ]
    npcs = [
        {
            "id": npc.get("id"),
            "name": npc.get("name", ""),
            "role": npc.get("role", ""),
            "goal": str(npc.get("goal") or "")[:120],
        }
        for npc in (package.get("npcs") or [])
        if isinstance(npc, dict)
    ]
    endings = [
        {
            "id": ending.get("id"),
            "title": ending.get("title") or ending.get("choice_label") or "",
            "kind": ending.get("kind", "preset"),
            "summary": str(ending.get("summary") or "")[:160],
        }
        for ending in (package.get("endings") or [])
        if isinstance(ending, dict)
    ]
    foreshadowing_plan = package.get("foreshadowing_plan")
    foreshadowing_records = package.get("foreshadowing_records")
    return {
        "schema_version": package.get("schema_version"),
        "package_id": package.get("package_id"),
        "readonly": True,
        "source": package.get("source"),
        "canonical_hash": package.get("canonical_hash"),
        "title": package.get("title", ""),
        "premise": str(package.get("premise") or "")[:400],
        "opening": str(package.get("opening") or "")[:400],
        "story_brief": copy.deepcopy(package.get("story_brief") or {}),
        "blueprint": blueprint_summary,
        "scene_cards": copy.deepcopy(package.get("scene_cards") or [])[:20],
        "key_nodes": nodes,
        "clues": clues,
        "npcs": npcs,
        "endings": endings,
        "foreshadowing": {
            "plan_count": len(foreshadowing_plan)
            if isinstance(foreshadowing_plan, list)
            else 0,
            "record_count": len(foreshadowing_records)
            if isinstance(foreshadowing_records, list)
            else 0,
        },
        "world_facts": copy.deepcopy(package.get("world_facts") or [])[:12],
        "generation_meta": copy.deepcopy(package.get("generation_meta") or {}),
        "contract": {
            "readonly": True,
            "runtime_overlay_excluded": True,
            "note": "对局期 dynamic/recovery 节点与 generated 结局写入 session overlay，不改写本包。",
        },
    }


def package_summary(package: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(package, dict):
        return {}
    return {
        "schema_version": package.get("schema_version"),
        "package_id": package.get("package_id"),
        "source": package.get("source"),
        "readonly": package.get("readonly"),
        "canonical_hash": package.get("canonical_hash"),
        "nodes": len(package.get("key_nodes") or []),
        "clues": len(package.get("clues") or []),
        "npcs": len(package.get("npcs") or []),
        "endings": len(package.get("endings") or []),
        "scene_cards": len(package.get("scene_cards") or []),
    }
