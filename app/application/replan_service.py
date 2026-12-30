"""卡关重规划：把恢复路径物化成可重放的 recovery 节点。

边界：
- 只在 LLM 已经调用 resolve_node 时生效，不额外调用 LLM；
- 不凭空生成剧情事实：recovery 节点唯一出口仍指向原本被挡住的既有节点；
- 只在同一节点提示次数耗尽或重复失败达到阈值后触发；
- 每个 recovery 节点都有确定性 id、明确代价与状态变化，可被快照/事件回放；
- 节点总数有上限；达到上限或关闭时回退旧的“放宽一条既有边”策略。
"""

from __future__ import annotations

import copy
import re
from typing import Any

from app.domain.story_graph import condition_matches

from app.domain.dynamic_branch import (
    BRANCH_MODE_RETURN,
    NEW_MAINLINE_MODES,
    branch_role_for_mode,
    normalize_branch_mode,
)

RECOVERY_KIND = "recovery"
RECOVERY_FLAG = "recovery_used"


def _slug(value: str) -> str:
    """把节点 id 收敛成可放进 id/flag 的安全片段。"""
    cleaned = re.sub(r"[^0-9A-Za-z_]+", "_", str(value or "")).strip("_")
    return cleaned[:40] or "node"


def recovery_node_id(source_node_id: str, index: int) -> str:
    return f"recovery__{_slug(source_node_id)}__{max(1, int(index))}"


def is_recovery_node(node: dict[str, Any] | None) -> bool:
    """判断节点是否为系统物化的过渡节点。"""
    if not isinstance(node, dict):
        return False
    return str(node.get("kind") or "") == RECOVERY_KIND


def replan_eligible(
    state: dict[str, Any], node_id: str | None, threshold: int
) -> tuple[bool, str]:
    """判断当前节点是否已经卡到需要重规划。"""
    if not node_id or threshold <= 0:
        return False, ""
    attempts = state.get("guide_attempts") or {}
    hint_count = int(attempts.get(node_id) or 0) if isinstance(attempts, dict) else 0
    if hint_count >= threshold:
        return True, "guide_attempts_exhausted"

    entries = state.get("node_attempts") or {}
    attempts_for_node = entries.get(node_id) if isinstance(entries, dict) else None
    if isinstance(attempts_for_node, dict):
        attempts_for_node = [attempts_for_node]
    repeated = len(attempts_for_node) if isinstance(attempts_for_node, list) else 0
    turns = int(state.get("turns_since_progress", 0) or 0)
    if repeated >= threshold and turns >= threshold:
        return True, "repeated_failures"
    return False, ""


def choose_recovery_link(
    run_sheet: dict[str, Any],
    node: dict[str, Any],
    state: dict[str, Any],
    outcome: str,
    action: str,
) -> dict[str, Any] | None:
    """挑一条最接近可用的既有 link，作为 recovery 节点的目的地。

    优先级：
    1. 条件已满足、只是关键词没命中（代价最低）；
    2. 目标节点尚未结算；
    3. 原文顺序靠前。
    """
    nodes = {
        str(item.get("id")): item
        for item in run_sheet.get("key_nodes", []) or []
        if item.get("id")
    }
    resolved = set(state.get("resolved_nodes") or [])
    scored: list[tuple[int, int, int, dict[str, Any], bool]] = []
    for index, link in enumerate(node.get("links") or []):
        target = str(link.get("to") or "")
        if target not in nodes:
            continue
        # 不把恢复节点当作恢复目的地，避免 recovery 套 recovery。
        if is_recovery_node(nodes[target]):
            continue
        condition_met = condition_matches(link.get("condition"), state, outcome)
        already_resolved = target in resolved
        scored.append(
            (
                0 if condition_met else 1,
                1 if already_resolved else 0,
                index,
                link,
                condition_met,
            )
        )
    if not scored:
        return None

    scored.sort(key=lambda item: (item[0], item[1], item[2]))
    _, _, _, link, condition_met = scored[0]
    return {
        "triggered": True,
        "to": link.get("to"),
        "kind": link.get("kind"),
        "condition": link.get("condition"),
        "condition_met": condition_met,
        "keywords": list(link.get("keywords") or []),
        "exclude_keywords": list(link.get("exclude_keywords") or []),
        "action": action[:200],
    }


def materialize_recovery_node(
    run_sheet: dict[str, Any],
    source_node: dict[str, Any],
    recovery: dict[str, Any],
    *,
    reason: str,
    clock_min: int,
    max_nodes: int,
    turn_id: str = "",
) -> dict[str, Any] | None:
    """把恢复边物化成一个可重放的 recovery 节点。

    副作用是刻意的：会就地修改 ``run_sheet``：
    1. 追加 recovery 节点；
    2. 给 source 节点追加一条“仅在本 recovery 未消费前可用”的边。

    返回创建出的节点；目的地不存在、达到上限或参数非法时返回 ``None``，
    调用方应回退旧的“放宽既有边”策略。
    """
    if not isinstance(run_sheet, dict) or not isinstance(source_node, dict):
        return None
    if not isinstance(recovery, dict):
        return None
    target_id = str(recovery.get("to") or "")
    if not target_id:
        return None

    nodes = list(run_sheet.get("key_nodes") or [])
    by_id = {str(item.get("id")): item for item in nodes if item.get("id")}
    target = by_id.get(target_id)
    if target is None or is_recovery_node(target):
        return None

    existing = [item for item in nodes if is_recovery_node(item)]
    if max_nodes >= 0 and len(existing) >= max_nodes:
        return None

    source_id = str(source_node.get("id") or "")
    # 始终修改 run_sheet 内的 source 对象；调用方可以传入另一份拷贝里的节点。
    source_current = by_id.get(source_id)
    if not source_id or source_current is None:
        return None
    same_source = [
        item
        for item in existing
        if str((item.get("recovery") or {}).get("source_node_id") or "") == source_id
    ]
    index = len(same_source) + 1
    node_id = recovery_node_id(source_id, index)
    # 防御：slug 可能把不同 source id 收敛到同一个 id，递增到未占用为止。
    while node_id in by_id:
        index += 1
        node_id = recovery_node_id(source_id, index)

    availability_flag = f"recovery_open__{_slug(source_id)}__{index}"
    source_title = str(source_current.get("title") or source_id)
    target_title = str(target.get("title") or target_id)
    cost = {
        "clock_min": max(0, int(clock_min)),
        "scars": 1,
        "flags": [RECOVERY_FLAG],
    }
    recovery_node = {
        "id": node_id,
        "title": f"绕行：{source_title}",
        "kind": RECOVERY_KIND,
        "scene_id": source_current.get("scene_id"),
        "summary": (
            f"「{source_title}」的正常去路被条件挡住。"
            f"你们付出时间代价绕行，前往「{target_title}」。"
        ),
        "recommended_capabilities": [],
        "links": [
            {
                "to": target_id,
                "kind": RECOVERY_KIND,
                "bridge": f"绕行后抵达「{target_title}」",
            }
        ],
        "flags": [RECOVERY_FLAG],
        "guidance": {
            "standard": f"正路走不通。接受绕行代价，继续前往「{target_title}」。",
            "story": (
                "无论尝试哪一种正门，都被同一个障碍挡回；"
                "你们只能退开，沿更远的路绕过去。"
            ),
            "hardcore": "绕行会消耗时间，但不会凭空跳过门禁。",
        },
        "recovery": {
            "source_node_id": source_id,
            "target_node_id": target_id,
            "reason": reason,
            "availability_flag": availability_flag,
            "cost": cost,
            "turn_id": turn_id,
        },
    }

    # 图上补一条真实边，让快照、可达性与回放都能看到“source → recovery”。
    source_current["links"] = list(source_current.get("links") or []) + [
        {
            "to": node_id,
            "kind": RECOVERY_KIND,
            "bridge": f"绕行前往「{target_title}」",
            "condition": f"flag:{availability_flag}",
        }
    ]
    nodes.append(recovery_node)
    run_sheet["key_nodes"] = nodes
    return recovery_node


def apply_recovery_cost(
    state: dict[str, Any], recovery_node: dict[str, Any]
) -> dict[str, Any]:
    """进入 recovery 节点时结算代价，并打开 source→recovery 的临时边。"""
    meta = recovery_node.get("recovery") or {}
    cost = meta.get("cost") or {}
    clock_before = int(state.get("clock_min", 0) or 0)
    clock_delta = max(0, int(cost.get("clock_min", 0) or 0))
    if clock_delta:
        state["clock_min"] = clock_before + clock_delta

    flags = {str(flag) for flag in (state.get("flags") or [])}
    flags.update(str(flag) for flag in cost.get("flags") or [])
    availability = str(meta.get("availability_flag") or "")
    if availability:
        flags.add(availability)
    state["flags"] = sorted(flags)

    scars = int(cost.get("scars", 0) or 0)
    if scars:
        state["recovery_scars"] = int(state.get("recovery_scars", 0) or 0) + scars

    return {
        "clock_min_before": clock_before,
        "clock_min_delta": clock_delta,
        "clock_min_after": int(state.get("clock_min", 0) or 0),
        "flags_added": [availability] if availability else [],
        "scars": scars,
    }


def consume_recovery_availability(
    state: dict[str, Any], recovery_node: dict[str, Any]
) -> str | None:
    """recovery 节点结算后关闭临时边，避免同一 source 反复无条件绕行。"""
    availability = str(
        (recovery_node.get("recovery") or {}).get("availability_flag") or ""
    )
    if not availability:
        return None
    flags = [str(flag) for flag in (state.get("flags") or [])]
    if availability not in flags:
        return None
    state["flags"] = [flag for flag in flags if flag != availability]
    return availability


# ---- 运行期 LLM 提议动态节点（受控扩展） ----

DYNAMIC_KIND = "dynamic"


def is_dynamic_node(node: dict[str, Any] | None) -> bool:
    if not isinstance(node, dict):
        return False
    return str(node.get("kind") or "") == DYNAMIC_KIND


def dynamic_node_id(source_node_id: str, index: int) -> str:
    return f"dynamic__{_slug(source_node_id)}__{max(1, int(index))}"


def materialize_dynamic_node(
    run_sheet: dict[str, Any],
    source_node: dict[str, Any],
    target_link: dict[str, Any],
    payload: dict[str, Any],
    *,
    turn_id: str = "",
    max_nodes: int = 3,
) -> dict[str, Any] | None:
    """把 LLM 提议的新场景物化为可重放 dynamic 节点。

    边界（平台特性）：
    - 只生成一个中间场景节点，不新增线索/物品/旗标，不覆写已确认事实；
    - 必须有一条既有目标边作为返回路径，不能凭空跳过既有主线；
    - 每个房间有物化上限，节点带确定性 id 与事件，可被蓝图漂移检查忽略；
    - 内容只来自 LLM 的 title/summary/guidance 提议，由规则层校验长度后落库。
    """
    if not isinstance(run_sheet, dict) or not isinstance(source_node, dict):
        return None
    if not isinstance(payload, dict) or not isinstance(target_link, dict):
        return None
    target_id = str(target_link.get("to") or "")
    if not target_id:
        return None
    title = str(payload.get("title") or "").strip()[:80]
    summary = str(payload.get("summary") or "").strip()[:300]
    guidance = str(payload.get("guidance") or "").strip()[:400]
    if not title or not summary:
        return None
    nodes = list(run_sheet.get("key_nodes") or [])
    by_id = {str(item.get("id") or ""): item for item in nodes if isinstance(item, dict)}
    target = by_id.get(target_id)
    if target is None or is_recovery_node(target) or is_dynamic_node(target):
        return None
    existing = [item for item in nodes if is_dynamic_node(item)]
    if max_nodes >= 0 and len(existing) >= max_nodes:
        return None
    source_id = str(source_node.get("id") or "")
    source_current = by_id.get(source_id)
    if not source_id or source_current is None:
        return None
    same_source = [
        item
        for item in existing
        if str((item.get("dynamic") or {}).get("source_node_id") or "") == source_id
    ]
    index = len(same_source) + 1
    node_id = dynamic_node_id(source_id, index)
    while node_id in by_id:
        index += 1
        node_id = dynamic_node_id(source_id, index)
    capabilities = [
        copy.deepcopy(item)
        for item in (source_current.get("recommended_capabilities") or [])
        if isinstance(item, dict)
    ]
    node = {
        "id": node_id,
        "title": title,
        "kind": DYNAMIC_KIND,
        "scene_id": source_current.get("scene_id"),
        "summary": summary,
        "recommended_capabilities": capabilities,
        "required_facts": [],
        "links": [
            {
                "to": target_id,
                "kind": str(target_link.get("kind") or "clue"),
                "bridge": f"从「{title}」回到原本的调查线",
            }
        ],
        "beats_required": 1,
        "pressure": source_current.get("pressure") or "normal",
        "guidance": {
            "story": guidance or summary,
            "standard": summary,
            "hardcore": "探索这条新线索会立即回到原调查线，不改变既有事实。",
        },
        "dynamic": {
            "source_node_id": source_id,
            "target_node_id": target_id,
            "proposed_by": "llm_dynamic_node",
            "turn_id": turn_id,
        },
    }
    source_current["links"] = list(source_current.get("links") or []) + [
        {
            "to": node_id,
            "kind": DYNAMIC_KIND,
            "bridge": f"临时转入新场景：{title}",
        }
    ]
    nodes.append(node)
    run_sheet["key_nodes"] = nodes
    return {"run_sheet": run_sheet, "node": node}


def materialize_branch_nodes(
    run_sheet: dict[str, Any],
    source_node: dict[str, Any],
    original_link: dict[str, Any] | None,
    payload_nodes: list[dict[str, Any]],
    *,
    branch_id: str,
    anchor_node_id: str,
    return_to: str = "",
    turn_id: str = "",
    max_nodes: int = 3,
    depth: int = 1,
    branch_mode: str = BRANCH_MODE_RETURN,
    continuation_index: int = 0,
) -> dict[str, Any] | None:
    """把分支 Agent 生成的 1..N 个节点物化为可回放的 dynamic 分支链。

    返回 {run_sheet, nodes, edge_links}：
    - 节点 id 确定性生成（dynamic__<source>__<n>）；
    - ``branch_mode="return"``：节点链按顺序相连，最后一个节点必须回到 return_to；
    - ``branch_mode="fork"/"ending"``：新主线走向，最后一个节点不强制返回，
      后续节点或收束结局由动态分支 Agent 按需续写；
    - 不修改既有核心事实/线索/结局/道具，只复制来源节点的推荐能力与压力。
    """
    if not isinstance(run_sheet, dict) or not isinstance(source_node, dict):
        return None
    mode = normalize_branch_mode(branch_mode)
    is_new_mainline = mode in NEW_MAINLINE_MODES
    nodes_raw = [
        item
        for item in (payload_nodes or [])
        if isinstance(item, dict)
        and str(item.get("title") or "").strip()
        and str(item.get("summary") or "").strip()
    ][: max(1, int(max_nodes or 1))]
    if not nodes_raw:
        return None
    nodes = list(run_sheet.get("key_nodes") or [])
    by_id = {
        str(item.get("id") or ""): item
        for item in nodes
        if isinstance(item, dict) and item.get("id")
    }
    source_id = str(source_node.get("id") or "")
    source_current = by_id.get(source_id)
    if not source_id or source_current is None:
        return None
    return_target = str(return_to or "")
    if not is_new_mainline:
        if not return_target:
            if isinstance(original_link, dict):
                return_target = str(original_link.get("to") or "")
            if not return_target:
                return_target = source_id
        if return_target not in by_id:
            if return_target == source_id:
                return_target = source_id
            else:
                return None
    existing_dynamic = [
        item for item in nodes if isinstance(item, dict) and is_dynamic_node(item)
    ]
    same_source = [
        item
        for item in existing_dynamic
        if str((item.get("dynamic") or {}).get("source_node_id") or "") == source_id
    ]
    index = len(same_source) + 1
    node_ids: list[str] = []
    for _ in nodes_raw:
        node_id = dynamic_node_id(source_id, index)
        while node_id in by_id:
            index += 1
            node_id = dynamic_node_id(source_id, index)
        node_ids.append(node_id)
        by_id[node_id] = {"id": node_id}
        index += 1
    capabilities = [
        copy.deepcopy(item)
        for item in (source_current.get("recommended_capabilities") or [])
        if isinstance(item, dict)
    ]
    created_nodes: list[dict[str, Any]] = []
    base_order = max(0, int(continuation_index or 0))
    for order, (raw, node_id) in enumerate(zip(nodes_raw, node_ids)):
        title = str(raw.get("title") or "").strip()[:80]
        summary = str(raw.get("summary") or "").strip()[:300]
        guidance = str(raw.get("guidance") or "").strip()[:400] or summary
        has_next = order + 1 < len(node_ids)
        if has_next:
            next_id = node_ids[order + 1]
            next_kind = DYNAMIC_KIND
            bridge = f"从「{title}」继续深入"
        elif is_new_mainline:
            next_id = ""
            next_kind = ""
            bridge = ""
        else:
            next_id = return_target
            next_kind = str((original_link or {}).get("kind") or "return")
            bridge = "从临时场景回到原本的调查线"
        node_links = (
            [{"to": next_id, "kind": next_kind, "bridge": bridge}]
            if next_id
            else []
        )
        node = {
            "id": node_id,
            "title": title,
            "kind": DYNAMIC_KIND,
            "scene_id": source_current.get("scene_id"),
            "summary": summary,
            "recommended_capabilities": capabilities,
            "required_facts": [],
            "links": node_links,
            "beats_required": 1,
            "pressure": source_current.get("pressure") or "normal",
            "guidance": {
                "story": guidance or summary,
                "standard": summary,
                "hardcore": (
                    "这条新走向推进主线方向，不改变既有核心事实。"
                    if is_new_mainline
                    else "探索这条临时分支会回到原调查线，不改变既有事实。"
                ),
            },
            "dynamic": {
                "source_node_id": source_id,
                "target_node_id": next_id,
                "proposed_by": "branch_agent" if branch_id else "llm_dynamic_node",
                "turn_id": turn_id,
                "branch_id": str(branch_id),
                "branch_mode": mode,
                "role": branch_role_for_mode(mode),
                "anchor_node_id": str(anchor_node_id or source_id),
                "return_to": return_target,
                "branch_depth": max(1, int(depth or 1)),
                "branch_order": base_order + order + 1,
            },
        }
        created_nodes.append(node)
        by_id[node_id] = node
    source_link = {
        "to": node_ids[0],
        "kind": DYNAMIC_KIND,
        "bridge": (
            f"开启新走向：{created_nodes[0]['title']}"
            if is_new_mainline
            else f"临时转入新场景：{created_nodes[0]['title']}"
        ),
    }
    source_current["links"] = list(source_current.get("links") or []) + [source_link]
    for node in created_nodes:
        nodes.append(node)
    run_sheet["key_nodes"] = nodes
    edge_links: list[dict[str, Any]] = []
    prev_id = source_id
    for node in created_nodes:
        edge_link = next(
            (
                link
                for link in (by_id.get(prev_id, {}) or {}).get("links", [])
                if isinstance(link, dict) and str(link.get("to") or "") == node["id"]
            ),
            {},
        )
        if not edge_link:
            # 上一节点链接近似构造：用与物化时相同的 bridge 字段兜底。
            edge_link = {
                "to": node["id"],
                "kind": DYNAMIC_KIND,
                "bridge": (
                    f"开启新走向：{node['title']}"
                    if is_new_mainline
                    else f"临时转入新场景：{node['title']}"
                ),
            }
        edge_links.append({"from": prev_id, "to": node["id"], "link": copy.deepcopy(edge_link)})
        prev_id = node["id"]
    if not is_new_mainline:
        # 最后一个节点返回原线/锚点。
        last_node = created_nodes[-1]
        return_link = copy.deepcopy((last_node.get("links") or [{}])[0])
        edge_links.append({"from": last_node["id"], "to": return_target, "link": return_link})
    return {
        "run_sheet": run_sheet,
        "nodes": created_nodes,
        "edge_links": edge_links,
        "return_to": return_target,
        "mode": mode,
    }
