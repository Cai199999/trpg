"""StoryBlueprint v1：阶段化故事产物的唯一事实来源（SSOT）。

阶段：theme → world → characters → outline → scene_cards → prose。
- 预设模组/生成式故事都可以投影为 blueprint；
- blueprint 可单向投影回 run_sheet；运行期状态仍在 state/事件流；
- 校验只做结构、引用与硬事实检查；告警不阻断已批准蓝图之外的内容。
"""

from __future__ import annotations

import copy
import hashlib
import json
from typing import Any

STORY_BLUEPRINT_SCHEMA_VERSION = "story_blueprint.v1"
EVENT_PROJECTION_VERSION = 1

STAGE_ORDER = ("theme", "world", "characters", "outline", "scene_cards", "prose")
STAGE_PARENTS: dict[str, list[str]] = {
    "theme": [],
    "world": ["theme"],
    "characters": ["theme", "world"],
    "outline": ["theme", "world", "characters"],
    "scene_cards": ["theme", "world", "characters", "outline"],
    "prose": ["theme", "world", "characters", "outline", "scene_cards"],
}
VALID_STATUSES = ("draft", "reviewing", "approved", "locked", "stale")
# 显式阶段字段；其余 run_sheet 字段进入 extra_fields，保证投影可往返。
THEME_KEYS = (
    "schema_version",
    "id",
    "title",
    "premise",
    "opening",
    "genre",
    "tone",
    "content_rating",
    "difficulty",
    "preset_tier",
    "ruleset",
    "duration",
    "players",
    "tags",
    "tag_labels",
    "controlling_idea",
    "dramatic_question",
    "tone_constraints",
)
WORLD_KEYS = (
    "scene",
    "worldbook",
    "world_events",
    "npc_events",
    "san_triggers",
    "hazard_triggers",
    "pacing",
    "style_guide",
    "npc_trust_policy",
    "phrase_aliases",
    "session_reset_fields",
    "inventory_as_items",
    "world_facts",
    "information_boundaries",
)
CHARACTER_KEYS = (
    "npcs",
    "character_requirements",
    "protagonist_profile",
    "character_arcs",
    "antagonist",
)
OUTLINE_KEYS = (
    "case_facts",
    "gm_truth",
    "key_nodes",
    "clues",
    "conclusions",
    "endings",
    "hook_events",
    "narrative_signals",
    "event_graph",
    "desire_conflict_events",
    "acts",
    "sequences",
    "foreshadowing_records",
    "foreshadowing_plan",
    "timeline_anchors",
    "compass",
    "rolling_plan",
    "fabula",
    "syuzhet",
    "consistency_check",
)
_STAGE_KEYS = {
    "theme": THEME_KEYS,
    "world": WORLD_KEYS,
    "characters": CHARACTER_KEYS,
    "outline": OUTLINE_KEYS,
}


def _canonical_hash(payload: Any) -> str:
    raw = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _blueprint_hashable(blueprint: dict[str, Any]) -> dict[str, Any]:
    """蓝图 hash 不含诊断性 pipeline_trace，保证同一内容 hash 稳定。"""
    return {
        key: value
        for key, value in blueprint.items()
        if key not in {"blueprint_hash", "pipeline_trace"}
    }


def _stage_artifact(
    stage: str,
    content: dict[str, Any],
    *,
    source: str,
    status: str,
    version: int = 1,
    story_id: str = "",
    stage_id: str = "",
) -> dict[str, Any]:
    return {
        "stage": stage,
        "id": stage_id or f"{story_id or 'story'}:{stage}",
        "schema_version": STORY_BLUEPRINT_SCHEMA_VERSION,
        "status": status,
        "source": source,
        "version": int(version),
        "parent_stages": list(STAGE_PARENTS[stage]),
        "content": copy.deepcopy(content),
        "content_hash": _canonical_hash(content),
    }


def _scene_cards_content(run_sheet: dict[str, Any]) -> dict[str, Any]:
    cards = []
    for node in run_sheet.get("key_nodes") or []:
        if not isinstance(node, dict):
            continue
        node_id = str(node.get("id") or "")
        if not node_id:
            continue
        existing = node.get("scene_card")
        card = copy.deepcopy(existing) if isinstance(existing, dict) else {}
        cards.append(
            {
                "node_id": node_id,
                "title": str(node.get("title") or ""),
                "scene_id": str(node.get("scene_id") or ""),
                "has_scene_card": bool(card),
                "scene_card": card,
            }
        )
    return {"cards": cards}


def create_story_blueprint(
    run_sheet: dict[str, Any],
    *,
    source: str = "preset",
    status: str = "approved",
    version: int = 1,
    blueprint_id: str = "",
    stage_contents: dict[str, dict[str, Any]] | None = None,
    pipeline_trace: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """从现有 run_sheet 生成阶段化蓝图（不改写输入）。

    ``stage_contents`` 允许分层流水线传入各阶段实际产物；缺省从 run_sheet 投影。
    """
    data = copy.deepcopy(run_sheet or {})
    data.pop("blueprint", None)
    if status not in VALID_STATUSES:
        status = "draft"
    default_contents = {
        "theme": {key: data[key] for key in THEME_KEYS if key in data},
        "world": {key: data[key] for key in WORLD_KEYS if key in data},
        "characters": {
            key: data[key] for key in CHARACTER_KEYS if key in data
        },
        "outline": {key: data[key] for key in OUTLINE_KEYS if key in data},
        "scene_cards": _scene_cards_content(data),
        "prose": {"format": "short_form_run", "drafts": []},
    }
    provided = stage_contents if isinstance(stage_contents, dict) else {}
    content_by_stage = {
        stage: copy.deepcopy(
            provided[stage]
            if isinstance(provided.get(stage), dict)
            else default_contents[stage]
        )
        for stage in STAGE_ORDER
    }
    known = {
        key
        for keys in (*_STAGE_KEYS.values(),)
        for key in keys
    }
    known.update({"blueprint"})
    extra_fields = {
        key: copy.deepcopy(value)
        for key, value in data.items()
        if key not in known
    }
    story_id = str(data.get("id") or "story")
    stages = {
        stage: _stage_artifact(
            stage,
            content_by_stage[stage],
            source=source,
            status=status,
            version=version,
            story_id=story_id,
            stage_id=f"{blueprint_id or story_id}:{stage}",
        )
        for stage in STAGE_ORDER
    }
    blueprint: dict[str, Any] = {
        "schema_version": STORY_BLUEPRINT_SCHEMA_VERSION,
        "blueprint_version": int(version),
        "id": blueprint_id or f"bp:{story_id}",
        "title": str(data.get("title") or ""),
        "source": source,
        "status": status,
        "stage_order": list(STAGE_ORDER),
        "stages": stages,
        "extra_fields": extra_fields,
        "source_run_sheet_hash": _canonical_hash(data),
        "pipeline_trace": list(pipeline_trace or []),
    }
    blueprint["blueprint_hash"] = _canonical_hash(_blueprint_hashable(blueprint))
    return blueprint


def project_blueprint_to_run_sheet(blueprint: dict[str, Any]) -> dict[str, Any]:
    """把蓝图投影为实时规则引擎使用的 run_sheet（不含 blueprint 字段）。"""
    result: dict[str, Any] = {}
    stages = blueprint.get("stages") or {}
    for stage in ("theme", "world", "characters", "outline"):
        content = (stages.get(stage) or {}).get("content") or {}
        if isinstance(content, dict):
            result.update(copy.deepcopy(content))
    # scene_cards 阶段可覆写 outline 节点上的 scene_card。
    cards_content = (stages.get("scene_cards") or {}).get("content") or {}
    cards = cards_content.get("cards") if isinstance(cards_content, dict) else None
    if isinstance(cards, list):
        nodes = {
            str(node.get("id") or ""): node
            for node in (result.get("key_nodes") or [])
            if isinstance(node, dict)
        }
        for card in cards:
            if not isinstance(card, dict):
                continue
            node = nodes.get(str(card.get("node_id") or ""))
            if node is None:
                continue
            scene_card = card.get("scene_card")
            if isinstance(scene_card, dict) and scene_card:
                node["scene_card"] = copy.deepcopy(scene_card)
    extra = blueprint.get("extra_fields")
    if isinstance(extra, dict):
        result.update(copy.deepcopy(extra))
    return result


def _without_runtime_recovery(sheet: dict[str, Any]) -> dict[str, Any]:
    """运行时 recovery / dynamic 节点属于运行期扩展，不参与蓝图投影漂移比较。

    这两类节点物化时会向 run_sheet 追加节点/临时边；如果把它们当作蓝图漂移，
    任何成功恢复或动态展开的房间都会被 gates 判失败。这里只剔除 recovery /
    dynamic 节点及其临时边，其余节点/字段变化仍然照常报漂移。
    """
    result = copy.deepcopy(sheet or {})
    nodes = result.get("key_nodes")
    if not isinstance(nodes, list):
        return result
    runtime_kinds = {"recovery", "dynamic"}
    recovery_ids = {
        str(node.get("id") or "")
        for node in nodes
        if isinstance(node, dict)
        and str(node.get("kind") or "") in runtime_kinds
        and node.get("id")
    }
    cleaned: list[dict[str, Any]] = []
    for node in nodes:
        if not isinstance(node, dict):
            cleaned.append(node)
            continue
        if str(node.get("id") or "") in recovery_ids:
            continue
        item = copy.deepcopy(node)
        links = item.get("links")
        if isinstance(links, list):
            item["links"] = [
                link
                for link in links
                if not (
                    isinstance(link, dict)
                    and (
                        str(link.get("kind") or "") in runtime_kinds
                        or str(link.get("to") or "") in recovery_ids
                    )
                )
            ]
        cleaned.append(item)
    result["key_nodes"] = cleaned
    return result


def sync_outline_content_from_run_sheet(
    blueprint: dict[str, Any], run_sheet: dict[str, Any]
) -> dict[str, Any]:
    """分层生成后把最终 run_sheet 的 outline 内容回写蓝图，保持投影一致。

    只同步 OUTLINE_KEYS 与对应阶段 hash / pipeline_trace hash / blueprint hash，
    不改变蓝图版本与阶段状态；用于分层生成合并 theme/world 后再刷新 depth/planning
    派生字段的场景，避免蓝图与 run_sheet 出现假漂移。
    """
    result = copy.deepcopy(blueprint or {})
    stages = result.get("stages")
    if not isinstance(stages, dict):
        return result
    synced = False
    for stage, stage_keys in _STAGE_KEYS.items():
        artifact = stages.get(stage)
        if not isinstance(artifact, dict):
            continue
        content = artifact.get("content")
        if not isinstance(content, dict):
            content = {}
        changed = False
        for key in stage_keys:
            if key in (run_sheet or {}):
                if content.get(key) != run_sheet[key]:
                    content[key] = copy.deepcopy(run_sheet[key])
                    changed = True
            elif key in content:
                # 最终修复可能删除占位条目（如无名反派），同步移除避免假漂移。
                content.pop(key, None)
                changed = True
        if not changed:
            continue
        synced = True
        artifact["content"] = content
        artifact["content_hash"] = _canonical_hash(content)
        for item in result.get("pipeline_trace") or []:
            if isinstance(item, dict) and item.get("stage") == stage:
                item["output_hash"] = artifact["content_hash"]
    # 修复血缘等非阶段字段进入 extra_fields，保持投影一致。
    known = {key for keys in _STAGE_KEYS.values() for key in keys}
    known.update({"blueprint", "story_review"})
    extra = {
        key: copy.deepcopy(value)
        for key, value in (run_sheet or {}).items()
        if key not in known
    }
    if extra != (result.get("extra_fields") or {}):
        result["extra_fields"] = extra
        synced = True
    if not synced:
        return result
    result["source_run_sheet_hash"] = _canonical_hash(
        {key: value for key, value in (run_sheet or {}).items() if key != "blueprint"}
    )
    return _refresh_blueprint_hash(result)


def check_projection_drift(
    blueprint: dict[str, Any], run_sheet: dict[str, Any]
) -> list[dict[str, Any]]:
    """蓝图投影与当前 run_sheet 是否漂移（忽略 run_sheet.blueprint 自身）。

    忽略运行时 recovery 节点/临时边：它们由 replan 在状态层追加，不属于
    生成期蓝图 DSOT；其余差异仍按原规则报漂移。
    """
    actual = copy.deepcopy(run_sheet or {})
    actual.pop("blueprint", None)
    # 审查记录是生成后的诊断元数据，不参与 SSOT 投影漂移比较。
    actual.pop("story_review", None)
    projected = _without_runtime_recovery(project_blueprint_to_run_sheet(blueprint))
    projected.pop("story_review", None)
    actual = _without_runtime_recovery(actual)
    if projected == actual:
        return []
    keys = sorted(set(projected) | set(actual))
    changed = [
        key for key in keys if projected.get(key) != actual.get(key)
    ]
    return [
        {
            "code": "blueprint.projection_drift",
            "severity": "warning",
            "detail": "蓝图投影与 run_sheet 不一致：" + "、".join(changed[:8]),
            "evidence": {"changed_keys": changed[:20]},
        }
    ]


def _reachability(key_nodes: list[dict[str, Any]]) -> tuple[list[str], list[list[str]], int, int]:
    nodes = {
        str(node.get("id") or ""): node
        for node in key_nodes
        if isinstance(node, dict) and node.get("id")
    }
    incoming = {node_id: 0 for node_id in nodes}
    edges = 0
    unknown = 0
    for node_id, node in nodes.items():
        for link in node.get("links") or []:
            if not isinstance(link, dict):
                continue
            target = str(link.get("to") or "")
            if not target:
                continue
            edges += 1
            if target not in nodes:
                unknown += 1
            else:
                incoming[target] = incoming.get(target, 0) + 1
    roots = [node_id for node_id, count in incoming.items() if count == 0] or list(nodes)
    reachable: set[str] = set()
    stack = list(roots)
    while stack:
        current = stack.pop()
        if current in reachable or current not in nodes:
            continue
        reachable.add(current)
        for link in nodes[current].get("links") or []:
            if isinstance(link, dict) and str(link.get("to") or "") in nodes:
                stack.append(str(link["to"]))
    unreachable = sorted(set(nodes) - reachable)
    cycles: list[list[str]] = []

    def visit(node_id: str, path: list[str], visiting: set[str]) -> None:
        if len(cycles) >= 3:
            return
        if node_id in visiting:
            index = path.index(node_id) if node_id in path else 0
            cycles.append(path[index:] + [node_id])
            return
        visiting.add(node_id)
        path.append(node_id)
        for link in nodes.get(node_id, {}).get("links") or []:
            if isinstance(link, dict) and str(link.get("to") or "") in nodes:
                visit(str(link["to"]), path, visiting)
        path.pop()
        visiting.discard(node_id)

    for node_id in nodes:
        visit(node_id, [], set())
        if len(cycles) >= 3:
            break
    return unreachable, cycles, unknown, edges


def validate_blueprint(blueprint: dict[str, Any]) -> list[dict[str, Any]]:
    """结构/引用/哈希校验；返回 issues（空列表表示通过）。"""
    issues: list[dict[str, Any]] = []
    if not isinstance(blueprint, dict):
        return [
            {
                "code": "blueprint.invalid",
                "severity": "error",
                "detail": "蓝图不是对象",
                "evidence": {},
            }
        ]
    if blueprint.get("schema_version") != STORY_BLUEPRINT_SCHEMA_VERSION:
        issues.append(
            {
                "code": "blueprint.schema_version",
                "severity": "error",
                "detail": "蓝图 schema_version 不匹配",
                "evidence": {
                    "actual": blueprint.get("schema_version"),
                    "expected": STORY_BLUEPRINT_SCHEMA_VERSION,
                },
            }
        )
    expected_hash = _canonical_hash(_blueprint_hashable(blueprint))
    if blueprint.get("blueprint_hash") and blueprint["blueprint_hash"] != expected_hash:
        issues.append(
            {
                "code": "blueprint.hash_mismatch",
                "severity": "error",
                "detail": "blueprint_hash 与内容不一致",
                "evidence": {},
            }
        )
    status = str(blueprint.get("status") or "")
    if status not in VALID_STATUSES:
        issues.append(
            {
                "code": "blueprint.invalid_status",
                "severity": "error",
                "detail": f"未知蓝图状态：{status}",
                "evidence": {"status": status},
            }
        )
    if list(blueprint.get("stage_order") or []) != list(STAGE_ORDER):
        issues.append(
            {
                "code": "blueprint.stage_order",
                "severity": "warning",
                "detail": "阶段顺序不是标准顺序",
                "evidence": {"stage_order": blueprint.get("stage_order")},
            }
        )
    stages = blueprint.get("stages")
    if not isinstance(stages, dict):
        issues.append(
            {
                "code": "blueprint.stages_missing",
                "severity": "error",
                "detail": "缺少 stages",
                "evidence": {},
            }
        )
        return issues
    for stage in STAGE_ORDER:
        artifact = stages.get(stage)
        if not isinstance(artifact, dict):
            issues.append(
                {
                    "code": "blueprint.stage_missing",
                    "severity": "error",
                    "detail": f"缺少阶段产物：{stage}",
                    "evidence": {"stage": stage},
                }
            )
            continue
        content = artifact.get("content")
        if not isinstance(content, dict):
            issues.append(
                {
                    "code": "blueprint.stage_content_invalid",
                    "severity": "error",
                    "detail": f"阶段产物不是对象：{stage}",
                    "evidence": {"stage": stage},
                }
            )
            continue
        if artifact.get("content_hash") != _canonical_hash(content):
            issues.append(
                {
                    "code": "blueprint.stage_hash_mismatch",
                    "severity": "error",
                    "detail": f"阶段产物 hash 不一致：{stage}",
                    "evidence": {"stage": stage},
                }
            )
        if str(artifact.get("status") or "") not in VALID_STATUSES:
            issues.append(
                {
                    "code": "blueprint.stage_status_invalid",
                    "severity": "warning",
                    "detail": f"阶段状态非法：{stage}",
                    "evidence": {"stage": stage, "status": artifact.get("status")},
                }
            )
        missing_parents = [
            parent
            for parent in artifact.get("parent_stages") or []
            if parent not in STAGE_PARENTS.get(stage, [])
        ]
        if missing_parents:
            issues.append(
                {
                    "code": "blueprint.stage_parents",
                    "severity": "warning",
                    "detail": f"阶段 {stage} 声明了未知父阶段",
                    "evidence": {"parents": missing_parents},
                }
            )
    # 语义检查：draft 允许不完整，approved/locked 要求结构可用。
    strict = status in {"approved", "locked"}
    theme = (stages.get("theme") or {}).get("content") or {}
    if not str(theme.get("title") or "").strip():
        issues.append(
            {
                "code": "blueprint.theme_title_missing",
                "severity": "error" if strict else "warning",
                "detail": "theme 缺少 title",
                "evidence": {},
            }
        )
    outline = (stages.get("outline") or {}).get("content") or {}
    key_nodes = outline.get("key_nodes")
    if not isinstance(key_nodes, list) or not key_nodes:
        issues.append(
            {
                "code": "blueprint.no_nodes",
                "severity": "error" if strict else "warning",
                "detail": "outline 缺少 key_nodes",
                "evidence": {},
            }
        )
    else:
        node_ids = []
        for node in key_nodes:
            if isinstance(node, dict) and node.get("id"):
                node_ids.append(str(node["id"]))
            else:
                issues.append(
                    {
                        "code": "blueprint.node_invalid",
                        "severity": "error" if strict else "warning",
                        "detail": "存在没有 id 的节点",
                        "evidence": {},
                    }
                )
        duplicates = sorted(
            {item for item in node_ids if node_ids.count(item) > 1}
        )
        if duplicates:
            issues.append(
                {
                    "code": "blueprint.duplicate_nodes",
                    "severity": "error",
                    "detail": "节点 id 重复：" + "、".join(duplicates),
                    "evidence": {"ids": duplicates},
                }
            )
        unreachable, cycles, unknown_links, _edges = _reachability(key_nodes)
        if unknown_links:
            issues.append(
                {
                    "code": "blueprint.unknown_links",
                    "severity": "error",
                    "detail": f"存在 {unknown_links} 条未知节点连线",
                    "evidence": {"count": unknown_links},
                }
            )
        if unreachable:
            issues.append(
                {
                    "code": "blueprint.unreachable_nodes",
                    "severity": "error" if strict else "warning",
                    "detail": "存在不可达节点：" + "、".join(unreachable),
                    "evidence": {"nodes": unreachable},
                }
            )
        if cycles:
            issues.append(
                {
                    "code": "blueprint.node_cycles",
                    "severity": "warning",
                    "detail": f"节点图存在 {len(cycles)} 个环",
                    "evidence": {"cycles": cycles},
                }
            )
    clue_ids = {
        str(item.get("id") or "")
        for item in (outline.get("clues") or [])
        if isinstance(item, dict) and item.get("id")
    }
    for node in key_nodes or []:
        if not isinstance(node, dict):
            continue
        for item in node.get("key_items") or []:
            if not isinstance(item, dict):
                continue
            clue_id = str(item.get("clue_id") or "")
            if clue_id and clue_id not in clue_ids:
                issues.append(
                    {
                        "code": "blueprint.missing_clue_ref",
                        "severity": "error" if strict else "warning",
                        "detail": f"节点 {node.get('id')} 引用了不存在的线索 {clue_id}",
                        "evidence": {"node_id": node.get("id"), "clue_id": clue_id},
                    }
                )
    endings = outline.get("endings") or []
    if not endings:
        issues.append(
            {
                "code": "blueprint.no_endings",
                "severity": "error" if strict else "warning",
                "detail": "outline 缺少 endings",
                "evidence": {},
            }
        )
    elif strict and not any(
        isinstance(item, dict) and item.get("guaranteed")
        for item in endings
    ):
        issues.append(
            {
                "code": "blueprint.no_guaranteed_ending",
                "severity": "error",
                "detail": "已批准蓝图缺少 guaranteed 结局",
                "evidence": {},
            }
        )
    cards = (
        (stages.get("scene_cards") or {}).get("content") or {}
    ).get("cards") or []
    node_id_set = {
        str(node.get("id") or "")
        for node in key_nodes or []
        if isinstance(node, dict) and node.get("id")
    }
    for card in cards:
        if not isinstance(card, dict):
            continue
        node_id = str(card.get("node_id") or "")
        if node_id and node_id not in node_id_set:
            issues.append(
                {
                    "code": "blueprint.scene_card_orphan",
                    "severity": "error" if strict else "warning",
                    "detail": f"场景卡引用了不存在的节点：{node_id}",
                    "evidence": {"node_id": node_id},
                }
            )
    return issues


def blueprint_summary(blueprint: dict[str, Any]) -> dict[str, Any]:
    """紧凑摘要：用于调试快照/API，不返回完整阶段内容。"""
    stages = blueprint.get("stages") or {}
    summary = {
        "schema_version": blueprint.get("schema_version"),
        "blueprint_version": blueprint.get("blueprint_version"),
        "id": blueprint.get("id"),
        "source": blueprint.get("source"),
        "status": blueprint.get("status"),
        "blueprint_hash": blueprint.get("blueprint_hash"),
        "stages": {
            stage: {
                "status": (stages.get(stage) or {}).get("status"),
                "version": (stages.get(stage) or {}).get("version"),
                "content_hash": (stages.get(stage) or {}).get("content_hash"),
            }
            for stage in STAGE_ORDER
            if stage in stages
        },
    }
    longform = blueprint.get("longform_state")
    if isinstance(longform, dict):
        longform_stages = longform.get("stages") or {}
        summary["longform"] = {
            "status": longform.get("status"),
            "current_stage": longform.get("current_stage"),
            "stages": {
                name: {
                    "status": (longform_stages.get(name) or {}).get("status"),
                    "version": (longform_stages.get(name) or {}).get("version"),
                }
                for name in longform_stages
            },
        }
    return summary


class StoryBlueprintError(ValueError):
    """蓝图操作错误；带机器可读 code。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _refresh_blueprint_hash(blueprint: dict[str, Any]) -> dict[str, Any]:
    blueprint["blueprint_hash"] = _canonical_hash(_blueprint_hashable(blueprint))
    return blueprint


def _downstream_stages(stage: str) -> list[str]:
    """返回依赖该阶段的所有下游阶段（按标准顺序）。"""
    if stage not in STAGE_ORDER:
        return []
    index = STAGE_ORDER.index(stage)
    return [
        candidate
        for candidate in STAGE_ORDER[index + 1 :]
        if stage in STAGE_PARENTS.get(candidate, [])
        or any(
            stage in STAGE_PARENTS.get(parent, [])
            for parent in STAGE_PARENTS.get(candidate, [])
        )
        or _is_transitive_parent(stage, candidate)
    ]


def _is_transitive_parent(stage: str, candidate: str) -> bool:
    stack = list(STAGE_PARENTS.get(candidate, []))
    seen: set[str] = set()
    while stack:
        current = stack.pop()
        if current == stage:
            return True
        if current in seen:
            continue
        seen.add(current)
        stack.extend(STAGE_PARENTS.get(current, []))
    return False


def _mark_downstream_stale(blueprint: dict[str, Any], stage: str) -> None:
    downstream = _downstream_stages(stage)
    stages = blueprint.get("stages") or {}
    for name in downstream:
        artifact = stages.get(name)
        if not isinstance(artifact, dict):
            continue
        artifact["status"] = "stale"
        artifact["stale_reason"] = f"upstream:{stage}"


def _next_blueprint_version(blueprint: dict[str, Any]) -> int:
    return int(blueprint.get("blueprint_version") or 0) + 1


def update_blueprint_stage(
    blueprint: dict[str, Any],
    stage: str,
    content: dict[str, Any],
    *,
    status: str = "reviewing",
    source: str = "human",
    note: str = "",
) -> dict[str, Any]:
    """人工修改阶段产物：版本 +1，下游自动标记 stale，不允许改已锁定内容。"""
    if stage not in STAGE_ORDER:
        raise StoryBlueprintError("BLUEPRINT_STAGE_INVALID", f"未知蓝图阶段：{stage}")
    if not isinstance(content, dict):
        raise StoryBlueprintError("BLUEPRINT_CONTENT_INVALID", "阶段内容必须是对象")
    result = copy.deepcopy(blueprint)
    if result.get("status") == "locked":
        raise StoryBlueprintError("BLUEPRINT_LOCKED", "蓝图已锁定，不能修改")
    stages = result.get("stages")
    if not isinstance(stages, dict) or not isinstance(stages.get(stage), dict):
        raise StoryBlueprintError("BLUEPRINT_STAGE_MISSING", f"缺少阶段产物：{stage}")
    artifact = stages[stage]
    if artifact.get("status") == "locked":
        raise StoryBlueprintError("BLUEPRINT_STAGE_LOCKED", f"阶段已锁定：{stage}")
    artifact["content"] = copy.deepcopy(content)
    artifact["content_hash"] = _canonical_hash(content)
    artifact["version"] = int(artifact.get("version") or 0) + 1
    artifact["status"] = status if status in VALID_STATUSES else "reviewing"
    artifact.pop("stale_reason", None)
    if source:
        artifact["source"] = source
    if note:
        artifact["review_note"] = str(note)[:300]
    _mark_downstream_stale(result, stage)
    result["status"] = "reviewing"
    result["blueprint_version"] = _next_blueprint_version(result)
    return _refresh_blueprint_hash(result)


def approve_blueprint_stage(
    blueprint: dict[str, Any], stage: str, *, note: str = "", actor: str = ""
) -> dict[str, Any]:
    """批准单个阶段；全部阶段批准后蓝图自动进入 approved。"""
    if stage not in STAGE_ORDER:
        raise StoryBlueprintError("BLUEPRINT_STAGE_INVALID", f"未知蓝图阶段：{stage}")
    result = copy.deepcopy(blueprint)
    stages = result.get("stages")
    if not isinstance(stages, dict) or not isinstance(stages.get(stage), dict):
        raise StoryBlueprintError("BLUEPRINT_STAGE_MISSING", f"缺少阶段产物：{stage}")
    artifact = stages[stage]
    if artifact.get("status") == "locked":
        return result
    artifact["status"] = "approved"
    artifact.pop("stale_reason", None)
    if note:
        artifact["review_note"] = str(note)[:300]
    if actor:
        artifact["approved_by"] = str(actor)[:120]
    all_approved = all(
        isinstance(stages.get(name), dict)
        and str(stages[name].get("status") or "") in {"approved", "locked"}
        for name in STAGE_ORDER
    )
    # 先刷新阶段状态带来的结构 hash，再做语义校验，避免把旧 blueprint_hash
    # 误判为错误而阻止整份蓝图进入 approved。
    _refresh_blueprint_hash(result)
    has_errors = any(
        issue.get("severity") == "error" for issue in validate_blueprint(result)
    )
    if all_approved and not has_errors:
        result["status"] = "approved"
    elif result.get("status") != "locked":
        result["status"] = "reviewing"
    result["blueprint_version"] = _next_blueprint_version(result)
    return _refresh_blueprint_hash(result)


def reject_blueprint_stage(
    blueprint: dict[str, Any], stage: str, *, note: str = "", actor: str = ""
) -> dict[str, Any]:
    """驳回阶段：回到 draft，下游标记 stale，记录修改意见。"""
    if stage not in STAGE_ORDER:
        raise StoryBlueprintError("BLUEPRINT_STAGE_INVALID", f"未知蓝图阶段：{stage}")
    result = copy.deepcopy(blueprint)
    if result.get("status") == "locked":
        raise StoryBlueprintError("BLUEPRINT_LOCKED", "蓝图已锁定，不能驳回")
    stages = result.get("stages")
    if not isinstance(stages, dict) or not isinstance(stages.get(stage), dict):
        raise StoryBlueprintError("BLUEPRINT_STAGE_MISSING", f"缺少阶段产物：{stage}")
    artifact = stages[stage]
    if artifact.get("status") == "locked":
        raise StoryBlueprintError("BLUEPRINT_STAGE_LOCKED", f"阶段已锁定：{stage}")
    artifact["status"] = "draft"
    if note:
        artifact["review_note"] = str(note)[:300]
    if actor:
        artifact["rejected_by"] = str(actor)[:120]
    _mark_downstream_stale(result, stage)
    result["status"] = "reviewing"
    result["blueprint_version"] = _next_blueprint_version(result)
    return _refresh_blueprint_hash(result)


def approve_blueprint(
    blueprint: dict[str, Any], *, actor: str = "", lock: bool = False
) -> dict[str, Any]:
    """批准整份蓝图：要求无 error 且所有阶段已批准/锁定。"""
    result = copy.deepcopy(blueprint)
    errors = [
        issue
        for issue in validate_blueprint(result)
        if issue.get("severity") == "error"
    ]
    if errors:
        raise StoryBlueprintError(
            "BLUEPRINT_INVALID",
            "蓝图存在阻断错误：" + "；".join(str(item.get("detail")) for item in errors[:3]),
        )
    stages = result.get("stages") or {}
    not_approved = [
        name
        for name in STAGE_ORDER
        if str((stages.get(name) or {}).get("status") or "") not in {"approved", "locked"}
    ]
    if not_approved:
        raise StoryBlueprintError(
            "BLUEPRINT_STAGES_NOT_APPROVED",
            "仍有阶段未批准：" + "、".join(not_approved),
        )
    result["status"] = "locked" if lock else "approved"
    if actor:
        result["approved_by"] = str(actor)[:120]
    for name in STAGE_ORDER:
        artifact = stages.get(name)
        if not isinstance(artifact, dict):
            continue
        artifact["status"] = "locked" if lock else "approved"
        artifact.pop("stale_reason", None)
    result["blueprint_version"] = _next_blueprint_version(result)
    return _refresh_blueprint_hash(result)


def lock_blueprint(blueprint: dict[str, Any], *, actor: str = "") -> dict[str, Any]:
    """锁定已批准蓝图版本。"""
    result = copy.deepcopy(blueprint)
    if result.get("status") not in {"approved", "locked"}:
        raise StoryBlueprintError("BLUEPRINT_NOT_APPROVED", "只有已批准蓝图可以锁定")
    result["status"] = "locked"
    if actor:
        result["locked_by"] = str(actor)[:120]
    stages = result.get("stages") or {}
    for name in STAGE_ORDER:
        artifact = stages.get(name)
        if isinstance(artifact, dict):
            artifact["status"] = "locked"
            artifact.pop("stale_reason", None)
    result["blueprint_version"] = _next_blueprint_version(result)
    return _refresh_blueprint_hash(result)


def set_blueprint_longform_state(
    blueprint: dict[str, Any],
    longform_state: dict[str, Any] | None,
    *,
    bump_version: bool = True,
) -> dict[str, Any]:
    """把长篇 8 环节状态机挂到蓝图（仅准备/生成阶段）。"""
    result = copy.deepcopy(blueprint)
    if result.get("status") == "locked":
        raise StoryBlueprintError("BLUEPRINT_LOCKED", "蓝图已锁定，不能更新长篇状态")
    if longform_state is None:
        result.pop("longform_state", None)
    else:
        result["longform_state"] = copy.deepcopy(longform_state)
    if bump_version:
        result["blueprint_version"] = _next_blueprint_version(result)
    return _refresh_blueprint_hash(result)



def validate_stage_content(
    stage: str, content: Any
) -> list[dict[str, Any]]:
    """校验单个阶段产物结构（供分层 LLM 生成器重试判定）。"""
    issues: list[dict[str, Any]] = []
    if stage not in STAGE_ORDER:
        return [
            {
                "code": "stage_content.unknown_stage",
                "severity": "error",
                "detail": f"未知阶段：{stage}",
                "evidence": {"stage": stage},
            }
        ]
    if not isinstance(content, dict):
        return [
            {
                "code": "stage_content.not_object",
                "severity": "error",
                "detail": f"阶段 {stage} 产物必须是对象",
                "evidence": {"stage": stage},
            }
        ]
    if stage == "theme":
        for field in ("title", "premise", "opening"):
            if not str(content.get(field) or "").strip():
                issues.append(
                    {
                        "code": "stage_content.missing_field",
                        "severity": "error",
                        "detail": f"theme 缺少 {field}",
                        "evidence": {"stage": stage, "field": field},
                    }
                )
    elif stage == "world":
        if "worldbook" in content and not isinstance(content.get("worldbook"), list):
            issues.append(
                {
                    "code": "stage_content.invalid_field",
                    "severity": "error",
                    "detail": "world.worldbook 必须是数组",
                    "evidence": {"stage": stage, "field": "worldbook"},
                }
            )
    elif stage == "characters":
        if "npcs" in content and not isinstance(content.get("npcs"), list):
            issues.append(
                {
                    "code": "stage_content.invalid_field",
                    "severity": "error",
                    "detail": "characters.npcs 必须是数组",
                    "evidence": {"stage": stage, "field": "npcs"},
                }
            )
    elif stage == "outline":
        nodes = content.get("key_nodes")
        if not isinstance(nodes, list) or not nodes:
            issues.append(
                {
                    "code": "stage_content.missing_field",
                    "severity": "error",
                    "detail": "outline 缺少 key_nodes",
                    "evidence": {"stage": stage, "field": "key_nodes"},
                }
            )
        elif any(
            not isinstance(node, dict) or not str(node.get("id") or "").strip()
            for node in nodes
        ):
            issues.append(
                {
                    "code": "stage_content.invalid_field",
                    "severity": "error",
                    "detail": "outline.key_nodes 存在缺少 id 的节点",
                    "evidence": {"stage": stage, "field": "key_nodes"},
                }
            )
    elif stage == "scene_cards":
        cards = content.get("cards")
        if cards is not None and not isinstance(cards, list):
            issues.append(
                {
                    "code": "stage_content.invalid_field",
                    "severity": "error",
                    "detail": "scene_cards.cards 必须是数组",
                    "evidence": {"stage": stage, "field": "cards"},
                }
            )
        elif isinstance(cards, list) and any(
            not isinstance(card, dict) or not str(card.get("node_id") or "").strip()
            for card in cards
        ):
            issues.append(
                {
                    "code": "stage_content.invalid_field",
                    "severity": "error",
                    "detail": "scene_cards.cards 存在缺少 node_id 的卡片",
                    "evidence": {"stage": stage, "field": "cards"},
                }
            )
    elif stage == "prose":
        drafts = content.get("drafts")
        if drafts is not None and not isinstance(drafts, list):
            issues.append(
                {
                    "code": "stage_content.invalid_field",
                    "severity": "error",
                    "detail": "prose.drafts 必须是数组",
                    "evidence": {"stage": stage, "field": "drafts"},
                }
            )
    return issues
