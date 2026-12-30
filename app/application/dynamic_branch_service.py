"""动态分支 Agent：进入剧本外场景时生成受控的分支节点序列。

边界：
- 只产出 1..max_nodes 个临时场景节点（title/summary/guidance），由服务端物化并保证回到返回点；
- 不允许修改核心事实、既有线索/道具/结局拓扑；不新增关键线索和永久事实；
- 主线主持挂起而非删除：返回后由主线用分支摘要恢复；
- 真实模型调用统一记录到 llm_usage_record，purpose=branch_agent:plan；
  mock/无 Key 不伪装调用，由调用方回退到既有单节点兜底。
"""

from __future__ import annotations

import json
import time
from contextlib import contextmanager
from typing import Any, Callable, Iterator

from app.config import settings

from app.domain.dynamic_branch import (
    BRANCH_MODE_ENDING,
    BRANCH_MODE_FORK,
    BRANCH_MODE_RETURN,
    branch_role_for_mode,
    normalize_branch_mode,
)
from app.domain.play_mode import (
    character_visibility_policy,
    normalize_play_mode,
    story_generation_guidance,
)
from app.domain.story_chain import (
    chain_context_payload,
    root_chain,
    story_chain_enabled,
)

PLAN_PURPOSE = "branch_agent:plan"
CONTINUE_PURPOSE = "branch_agent:continue"
ENDING_PURPOSE = "branch_agent:ending"
NARRATE_PURPOSE = "branch_agent:narrate"
SUMMARY_PURPOSE = "branch_agent:summary"


def _txt(value: Any) -> str:
    return str(value or "").strip()


def normalize_branch_service_mode(value: Any) -> str:
    """service 层运行模式：return / fork / ending / continue。"""
    raw = str(value or "").strip().lower()
    if raw in {"return", BRANCH_MODE_FORK, BRANCH_MODE_ENDING, "continue"}:
        return raw
    return BRANCH_MODE_RETURN


def branch_purpose_for_mode(mode: str, continuation: int = 0) -> str:
    normalized = normalize_branch_service_mode(mode)
    if normalized == "ending":
        return ENDING_PURPOSE
    if normalized == "continue":
        return CONTINUE_PURPOSE
    if normalized == BRANCH_MODE_FORK and int(continuation or 0) > 0:
        return CONTINUE_PURPOSE
    return PLAN_PURPOSE


def configured_branch_model() -> str:
    return (
        _txt(settings.branch_agent_model)
        or _txt(getattr(settings, "story_pipeline_model", ""))
        or _txt(getattr(settings, "story_draft_model", ""))
        or _txt(settings.deepseek_model)
    )


def build_branch_context_snapshot(
    *,
    run_sheet: dict[str, Any],
    state: dict[str, Any],
    current_node: dict[str, Any] | None,
    player_action: str,
    anchor_node_id: str,
    return_to: str,
    branch_depth: int = 1,
    room_title: str = "",
    proposal_hint: dict[str, Any] | None = None,
    max_nodes: int = 3,
    branch_mode: str = BRANCH_MODE_RETURN,
    continuation: int = 0,
    existing_nodes: list[dict[str, Any]] | None = None,
    branch_facts: list[dict[str, Any]] | None = None,
    archived_path: list[dict[str, Any]] | None = None,
    can_end: bool = False,
) -> dict[str, Any]:
    """裁剪分支 Agent 的只读上下文快照（按可见性，不含其他玩家暗线/系统提示）。"""
    sheet = run_sheet if isinstance(run_sheet, dict) else {}
    node = current_node if isinstance(current_node, dict) else {}
    mode = normalize_branch_service_mode(branch_mode)
    domain_mode = (
        BRANCH_MODE_ENDING
        if mode == BRANCH_MODE_ENDING
        else (BRANCH_MODE_FORK if mode in {"fork", "continue"} else BRANCH_MODE_RETURN)
    )
    chain_state = state if isinstance(state, dict) else {}
    root = root_chain(chain_state) or {}
    play_mode = normalize_play_mode(
        chain_state.get("play_mode") or root.get("play_mode") or "roleplay"
    )
    visibility = character_visibility_policy(play_mode)
    root_policy = _txt(root.get("role_visibility_policy"))
    if root_policy == "hidden" or visibility == "hidden":
        visibility = "hidden"
    character_info: dict[str, Any] = {
        "visibility": visibility,
        "included": visibility == "visible",
    }
    if visibility == "visible":
        # 仅饰演模式且可见策略下注入角色公开信息与角色钩子；不可见时不读取、不序列化。
        profile = (
            sheet.get("protagonist_profile")
            if isinstance(sheet.get("protagonist_profile"), dict)
            else {}
        )
        if profile:
            character_info["protagonist_profile"] = {
                key: _txt(profile.get(key))[:160]
                for key in (
                    "name",
                    "desire",
                    "fear",
                    "flaw",
                    "mask",
                    "stakes",
                    "relationship_binding",
                )
                if _txt(profile.get(key))
            }
        arcs = sheet.get("character_arcs")
        if isinstance(arcs, list) and arcs:
            character_info["character_arcs"] = [
                {
                    key: _txt(item.get(key))[:160]
                    for key in ("name", "arc", "hook", "role")
                    if _txt(item.get(key))
                }
                for item in arcs[:4]
                if isinstance(item, dict)
            ]
        hooks = [
            item
            for item in (sheet.get("hook_events") or [])
            if isinstance(item, dict)
        ][:6]
        if hooks:
            character_info["hook_events"] = [
                {
                    "id": _txt(item.get("id")),
                    "title": _txt(item.get("title") or item.get("event"))[:80],
                    "field": _txt(item.get("field")),
                    "description": _txt(item.get("description"))[:120],
                }
                for item in hooks
            ]
    clues = [
        {
            "id": _txt(clue.get("id")),
            "text": _txt(clue.get("text"))[:120],
        }
        for clue in (sheet.get("clues") or [])
        if isinstance(clue, dict) and _txt(clue.get("id")) in set(state.get("clues") or [])
    ]
    npcs = [
        {
            "id": _txt(npc.get("id")),
            "name": _txt(npc.get("name")),
            "role": _txt(npc.get("public_identity") or npc.get("role"))[:80],
        }
        for npc in (sheet.get("npcs") or [])
        if isinstance(npc, dict)
    ][:8]
    existing_direction = [
        {
            "title": _txt(item.get("title"))[:60],
            "summary": _txt(item.get("summary"))[:160],
        }
        for item in (existing_nodes or [])
        if isinstance(item, dict)
    ][-6:]
    known_branch_facts = [
        {
            "kind": _txt(item.get("kind")) or "clue",
            "title": _txt(item.get("title"))[:60],
            "text": _txt(item.get("text"))[:160],
            "source_node_id": _txt(item.get("source_node_id")),
        }
        for item in (branch_facts or [])
        if isinstance(item, dict)
    ][:12]
    archived_titles = [
        _txt(item.get("title"))[:60]
        for item in (archived_path or [])
        if isinstance(item, dict) and _txt(item.get("title"))
    ][:10]
    snapshot = {
        "schema_version": "dynamic_branch_context.v3",
        "room_title": _txt(room_title or sheet.get("title")),
        "premise": _txt(sheet.get("premise"))[:400],
        "tone": _txt(sheet.get("tone"))[:80],
        "gm_truth_hidden": _txt(sheet.get("gm_truth"))[:1200],
        "case_facts_hidden": sheet.get("case_facts") if isinstance(sheet.get("case_facts"), dict) else {},
        "current_node": {
            "id": _txt(node.get("id")),
            "title": _txt(node.get("title")),
            "summary": _txt(node.get("summary"))[:240],
        },
        "anchor_node_id": _txt(anchor_node_id),
        "return_to": _txt(return_to),
        "branch_depth": int(branch_depth or 1),
        "max_nodes": max(1, int(max_nodes or 1)),
        "known_clues": clues[-8:],
        "known_npcs": npcs,
        "state": {
            "clock_min": int(state.get("clock_min", 0) or 0),
            "flags": sorted(str(item) for item in (state.get("flags") or []))[:20],
            "clues_count": len(state.get("clues") or []),
        },
        "player_action": _txt(player_action)[:400],
        "proposal_hint": {
            "title": _txt((proposal_hint or {}).get("title"))[:80],
            "summary": _txt((proposal_hint or {}).get("summary"))[:300],
            "guidance": _txt((proposal_hint or {}).get("guidance"))[:400],
        },
        "branch_mode": mode,
        "role": branch_role_for_mode(domain_mode),
        "continuation": max(0, int(continuation or 0)),
        "existing_direction_nodes": existing_direction,
        "existing_branch_facts": known_branch_facts,
        "archived_mainline_titles": archived_titles,
        "can_end": bool(can_end),
        "play_mode": play_mode,
        "play_mode_guidance": story_generation_guidance(play_mode),
        "quality_experiment": (
            {
                "experiment_id": _txt(chain_state.get("quality_experiment", {}).get("experiment_id")),
                "variant": _txt(chain_state.get("quality_experiment", {}).get("variant")),
                "constraint": _txt(chain_state.get("quality_experiment", {}).get("constraint")),
            }
            if isinstance(chain_state.get("quality_experiment"), dict)
            and chain_state.get("quality_experiment", {}).get("enabled")
            else {}
        ),
        "character_info": character_info,
        "story_chain": {
            **chain_context_payload(chain_state),
            "enabled": story_chain_enabled(chain_state),
        },
        "world_facts_hidden": {
            "case_facts": sheet.get("case_facts")
            if isinstance(sheet.get("case_facts"), dict)
            else {},
            "npc_public": [
                {
                    "id": _txt(npc.get("id")),
                    "name": _txt(npc.get("name")),
                    "role": _txt(npc.get("public_identity") or npc.get("role"))[:80],
                }
                for npc in (sheet.get("npcs") or [])[:8]
                if isinstance(npc, dict)
            ],
            "world_facts": [
                _txt(
                    item.get("text") if isinstance(item, dict) else item
                )[:160]
                for item in (sheet.get("world_facts") or [])[:12]
                if _txt(item.get("text") if isinstance(item, dict) else item)
            ],
            "timeline_anchors": [
                _txt(
                    (
                        item.get("label")
                        or item.get("when")
                        if isinstance(item, dict)
                        else item
                    )
                )[:120]
                for item in (sheet.get("timeline_anchors") or [])[:8]
                if _txt(
                    (
                        item.get("label") or item.get("when")
                        if isinstance(item, dict)
                        else item
                    )
                )
            ],
        },
    }
    return snapshot


def build_branch_messages(snapshot: dict[str, Any]) -> list[dict[str, str]]:
    mode = normalize_branch_service_mode(snapshot.get("branch_mode"))
    experiment = (
        snapshot.get("quality_experiment")
        if isinstance(snapshot.get("quality_experiment"), dict)
        else {}
    )
    experiment_note = ""
    if _txt(experiment.get("constraint")):
        experiment_note = (
            " 实验变体约束（"
            + _txt(experiment.get("variant") or "")
            + "）："
            + _txt(experiment.get("constraint"))
        )
    if mode == BRANCH_MODE_RETURN:
        system = (
            "你是跑团动态分支规划 Agent。玩家想暂时离开主线去调查剧本外的新场景/新对象。"
            "你根据给定的只读上下文生成 1 到 max_nodes 个临时分支节点，最后必须能回到 return_to。"
            "只输出 JSON，不要 Markdown："
            '{"nodes":[{"title":"不超过30字","summary":"不超过120字，写玩家能看到的新场景/新线索表面",'
            '"guidance":"不超过120字，下一步可做什么并最终回到原主线"}],'
            '"return_note":"可选，返回时的过渡句"}。'
            "硬性约束：不得改变 case_facts、既有节点/线索/结局 ID 与拓扑；"
            "不得新增核心线索、关键道具或永久事实；不得泄露 GM 隐藏真相（gm_truth_hidden 仅供避免矛盾）；"
            "不得写出其他玩家暗线；每个节点只写当前分支局部见闻，不能凭空推进主线；"
            "节点数量不超过 max_nodes；优先延续玩家提案与当前角色/线索可见信息。"
            + experiment_note
        )
    elif mode == BRANCH_MODE_ENDING:
        system = (
            "你是跑团动态分支规划 Agent，现在负责让玩家正在经历的新走向（同一故事世界内生成的新主线方向，"
            "不是新故事）收束为一个完整的新结局。沿用既有世界事实、角色、道具、线索与 NPC 基础设定，"
            "不要回到原主线，也不要另起新故事。只输出 JSON，不要 Markdown："
            '{"ending":{"title":"不超过40字","summary":"不超过240字，说明新走向的结果与代价",'
            '"epilogue":"不超过240字，收束画面"},'
            '"new_clues":[],"return_note":"可选的走向说明"}。'
            "硬性约束：不得改写 case_facts、既有节点/线索/结局 ID 与 NPC 秘密；"
            "不得泄露 gm_truth_hidden 原文；不得写出其他玩家暗线；"
            "严格遵循 play_mode 与 play_mode_guidance，character_info.visibility=hidden 时"
            "不得引用或推测玩家角色背景、钩子或暗线；"
            "结局必须延续已生成的新走向节点与玩家行动，"
            "兑现玩家已做出的选择与代价，不替玩家做未发生的决定。"
            + experiment_note
        )
    else:
        step = (
            "玩家已在新走向中继续前进，请按需续写下一段新走向节点（不超过 max_nodes 个节点）。"
            if mode == "continue"
            else "玩家选择开启一条新的主线走向，请生成这条新走向的开端节点（1 到 max_nodes 个节点）。"
        )
        system = (
            "你是跑团故事链路规划 Agent（故事链路层）。这是直接根据必要信息生成新故事链路，"
            "不做分段式流水线（不拆成主题/世界/角色/大纲等阶段），一次给出后续链路内容。"
            "这不是临时侧场景，而是玩家在同一故事世界与同一状态下开启的新走向："
            "沿用原故事的世界事实、角色卡、物品、已有线索与 NPC 基础设定，只是主线方向发生分叉，不另起新故事。"
            + step
            + "只输出 JSON，不要 Markdown："
            '{"nodes":[{"title":"不超过30字","summary":"不超过120字，写玩家能看到的新场景/新线索表面",'
            '"guidance":"不超过120字，下一步可做什么"}],'
            '"new_clues":[{"kind":"clue|fact|evidence","title":"不超过24字","text":"不超过120字，玩家可发现的线索/证据/事实",'
            '"source":"来源说明"}],'
            '"ending":{"title":"可选，仅当新走向自然收束时给出","summary":"","epilogue":""},'
            '"return_note":"可选的走向说明"}。'
            "硬性约束：不得改变 case_facts、既有节点/线索/结局 ID 与既有 NPC 秘密；"
            "不得泄露 gm_truth_hidden 原文；不得写出其他玩家暗线；"
            "严格遵循 play_mode 与 play_mode_guidance；当 character_info.visibility=hidden 时，"
            "不得引用或推测玩家角色背景、角色钩子或暗线；"
            "与 story_chain 的父链/根链摘要、已有节点与已授权事实保持一致；"
            "new_clues 最多 3 条，必须与既有事实/时间线一致、有明确来源，不得直接否定 case_facts；"
            "没有合适的新线索时 new_clues 返回空数组；"
            "不得替玩家做决定；节点数量不超过 max_nodes；延续玩家提案、已有新走向节点与当前可见信息。"
            + experiment_note
        )
    user = json.dumps(snapshot, ensure_ascii=False)
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]


def normalize_branch_nodes(
    data: dict[str, Any], *, max_nodes: int = 3
) -> list[dict[str, str]]:
    raw_nodes = data.get("nodes") if isinstance(data, dict) else None
    if not isinstance(raw_nodes, list):
        return []
    nodes: list[dict[str, str]] = []
    for item in raw_nodes:
        if not isinstance(item, dict):
            continue
        title = _txt(item.get("title"))[:80]
        summary = _txt(item.get("summary"))[:300]
        guidance = _txt(item.get("guidance"))[:400] or summary
        if not title or not summary:
            continue
        if any(node["title"] == title and node["summary"] == summary for node in nodes):
            continue
        nodes.append({"title": title, "summary": summary, "guidance": guidance})
        if len(nodes) >= max(1, int(max_nodes or 1)):
            break
    return nodes


def normalize_branch_facts(
    data: dict[str, Any], *, max_facts: int = 3
) -> list[dict[str, str]]:
    """归一化分支 Agent 提议的新线索/事实/证物（授权校验在服务端另行执行）。"""
    raw_items = None
    if isinstance(data, dict):
        raw_items = data.get("new_clues")
        if not isinstance(raw_items, list):
            raw_items = data.get("new_facts")
    if not isinstance(raw_items, list):
        return []
    facts: list[dict[str, str]] = []
    for item in raw_items:
        if isinstance(item, str):
            item = {"text": item}
        if not isinstance(item, dict):
            continue
        text = _txt(item.get("text"))[:300]
        if not text:
            continue
        kind = _txt(item.get("kind")).lower() or "clue"
        if kind not in {"clue", "fact", "evidence"}:
            kind = "clue"
        title = (_txt(item.get("title")) or text[:24])[:80]
        source = _txt(item.get("source"))[:120]
        if any(fact["text"] == text for fact in facts):
            continue
        facts.append(
            {"kind": kind, "title": title, "text": text, "source": source}
        )
        if len(facts) >= max(1, int(max_facts or 1)):
            break
    return facts


def normalize_branch_ending(data: dict[str, Any]) -> dict[str, str] | None:
    raw = data.get("ending") if isinstance(data, dict) else None
    if not isinstance(raw, dict):
        return None
    title = _txt(raw.get("title"))[:80]
    summary = _txt(raw.get("summary"))[:400]
    epilogue = _txt(raw.get("epilogue"))[:400]
    if not title or not summary:
        return None
    return {"title": title, "summary": summary, "epilogue": epilogue}


@contextmanager
def _branch_usage_scope(
    *,
    branch_id: str,
    room_id: int | None,
    depth: int,
    anchor_node_id: str,
    player_action: str,
    branch_mode: str = BRANCH_MODE_RETURN,
    continuation: int = 0,
) -> Iterator[None]:
    from app.application.llm_usage_service import (
        current_llm_usage_context,
        llm_usage_context,
    )

    metadata = {
        "branch_id": branch_id,
        "branch_depth": int(depth or 1),
        "anchor_node_id": anchor_node_id,
        "branch_mode": str(branch_mode or BRANCH_MODE_RETURN),
        "continuation": int(continuation or 0),
        "player_action_chars": len(str(player_action or "")),
    }
    current = current_llm_usage_context()
    if current.get("ref_type"):
        # 回归/评测内保留外层归属，分支信息在 metadata 中可聚合。
        with llm_usage_context(metadata=metadata, room_id=room_id):
            yield
        return
    with llm_usage_context(
        ref_type="dynamic_branch",
        ref_id=branch_id,
        room_id=room_id,
        metadata=metadata,
    ):
        yield


class DynamicBranchService:
    def __init__(self, *, llm_call: Callable[[dict[str, Any]], dict[str, Any]] | None = None) -> None:
        self._llm_call = llm_call

    def available(self) -> bool:
        if self._llm_call is not None:
            return True
        return bool(
            settings.story_dynamic_branch_enabled
            and settings.llm_provider != "mock"
            and settings.deepseek_api_key
        )

    def _call_http(self, snapshot: dict[str, Any]) -> dict[str, Any]:
        import httpx

        from app.application.story_stage_llm_service import parse_stage_json

        if settings.llm_provider == "mock" or not settings.deepseek_api_key:
            raise RuntimeError(
                "真实模型未配置（LLM_PROVIDER=mock 或缺少 DEEPSEEK_API_KEY），"
                "拒绝静默回退 mock 分支 Agent"
            )
        model = configured_branch_model()
        body = {
            "model": model,
            "temperature": 0.6,
            "max_tokens": int(settings.branch_agent_max_tokens or 4096),
            "messages": build_branch_messages(snapshot),
        }
        headers = {
            "Authorization": f"Bearer {settings.deepseek_api_key}",
            "Content-Type": "application/json",
        }
        started = time.perf_counter()
        with httpx.Client(
            timeout=float(settings.branch_agent_timeout_seconds or 60.0)
        ) as client:
            response = client.post(
                f"{settings.deepseek_base_url.rstrip('/')}/chat/completions",
                json=body,
                headers=headers,
            )
            response.raise_for_status()
            raw = response.json()
        choice = raw["choices"][0]
        content = str(choice["message"].get("content") or "")
        if str(choice.get("finish_reason") or "") == "length":
            raise ValueError("分支 Agent 输出被 token 上限截断")
        data = parse_stage_json(content)
        data["_model"] = model
        data["_usage"] = raw.get("usage") or {}
        data["_latency_ms"] = (time.perf_counter() - started) * 1000
        return data

    def plan_branch(
        self,
        *,
        run_sheet: dict[str, Any],
        state: dict[str, Any],
        current_node: dict[str, Any] | None,
        player_action: str,
        anchor_node_id: str,
        return_to: str = "",
        branch_id: str,
        depth: int = 1,
        max_nodes: int = 3,
        room_id: int | None = None,
        room_title: str = "",
        proposal_hint: dict[str, Any] | None = None,
        branch_mode: str = BRANCH_MODE_RETURN,
        continuation: int = 0,
        existing_nodes: list[dict[str, Any]] | None = None,
        branch_facts: list[dict[str, Any]] | None = None,
        archived_path: list[dict[str, Any]] | None = None,
        can_end: bool = False,
    ) -> dict[str, Any]:
        if not self.available():
            raise RuntimeError("branch_agent_unavailable")
        mode = normalize_branch_service_mode(branch_mode)
        purpose = branch_purpose_for_mode(mode, continuation)
        snapshot = build_branch_context_snapshot(
            run_sheet=run_sheet,
            state=state,
            current_node=current_node,
            player_action=player_action,
            anchor_node_id=anchor_node_id,
            return_to=return_to,
            branch_depth=depth,
            room_title=room_title,
            proposal_hint=proposal_hint,
            max_nodes=max_nodes,
            branch_mode=mode,
            continuation=continuation,
            existing_nodes=existing_nodes,
            branch_facts=branch_facts,
            archived_path=archived_path,
            can_end=can_end,
        )
        caller = self._llm_call or self._call_http
        with _branch_usage_scope(
            branch_id=branch_id,
            room_id=room_id,
            depth=depth,
            anchor_node_id=anchor_node_id,
            player_action=player_action,
            branch_mode=mode,
            continuation=continuation,
        ):
            data = caller(snapshot)
            if not isinstance(data, dict):
                raise ValueError("分支 Agent 返回不是对象")
            usage = data.pop("_usage", None)
            model = _txt(data.pop("_model", ""))
            latency_ms = float(data.pop("_latency_ms", 0.0) or 0.0)
            from app.application.llm_usage_service import record_llm_usage

            if usage:
                # 自定义 llm_call 也可能带 _usage；统一入账（外层回归 ref 自动继承）。
                record_llm_usage(
                    purpose=purpose,
                    model=model or configured_branch_model(),
                    usage=usage,
                    latency_ms=latency_ms,
                    metadata={
                        "branch_id": branch_id,
                        "branch_depth": int(depth or 1),
                        "anchor_node_id": anchor_node_id,
                        "branch_mode": mode,
                        "continuation": int(continuation or 0),
                    },
                )
            nodes = normalize_branch_nodes(data, max_nodes=max_nodes)
            new_facts = (
                normalize_branch_facts(data)
                if mode != BRANCH_MODE_RETURN
                else []
            )
            ending = (
                normalize_branch_ending(data)
                if mode in {BRANCH_MODE_FORK, BRANCH_MODE_ENDING, "continue"}
                else None
            )
            if mode == BRANCH_MODE_RETURN:
                if not nodes:
                    raise ValueError("分支 Agent 未返回有效节点")
            elif mode == BRANCH_MODE_ENDING:
                if not ending:
                    raise ValueError("分支 Agent 未返回有效新走向结局")
                nodes = []
            elif not nodes and not ending:
                raise ValueError("分支 Agent 未返回有效节点或收束结局")
            return {
                "nodes": nodes,
                "new_clues": new_facts,
                "ending": ending,
                "can_end": bool(data.get("can_end")) or bool(ending),
                "branch_mode": mode,
                "purpose": purpose,
                "source": "branch_agent",
                "model": model or configured_branch_model(),
                "return_note": _txt(data.get("return_note"))[:200],
                "usage": usage or {},
            }

_OFFPATH_PHRASES = (
    "离开这里",
    "离开当前",
    "离开主线",
    "暂时离开",
    "先去别处",
    "去别处",
    "去外面",
    "到外面",
    "出去看看",
    "出去走走",
    "四处看看",
    "四处走走",
    "随便逛逛",
    "换个地方",
    "换条路",
    "绕开这里",
    "另找线索",
)
_OFFPATH_PLACES = (
    "外面",
    "别处",
    "镇上",
    "城里",
    "村里",
    "码头外",
    "后巷",
    "屋顶",
    "楼上",
    "地下室",
    "仓库",
    "商店",
    "旅馆",
    "教堂",
    "图书馆",
    "酒馆",
    "医院",
    "警局",
    "港口",
    "树林",
    "山上",
    "河边",
    "对岸",
    "附近",
    "四周",
    "周边",
)


def is_offpath_action(
    action: str, node: dict[str, Any] | None, intent_label: str = ""
) -> bool:
    """确定性离题判定：只用于在 GM 未主动提议时触发受控动态分支。

    保守策略：明确离开/探索短语，或 move 意图且指向当前节点/链接关键词之外的地点；
    不拦截也不限制玩家行动，仅决定是否请求分支 Agent。
    """
    text = _txt(action)
    if not text or not isinstance(node, dict):
        return False
    node_title = _txt(node.get("title"))
    if any(phrase in text for phrase in _OFFPATH_PHRASES):
        return True
    link_keywords = {
        _txt(keyword)
        for link in (node.get("links") or [])
        if isinstance(link, dict)
        for keyword in (link.get("keywords") or [])
        if _txt(keyword)
    }
    if node_title and node_title in text:
        return False
    if any(keyword and keyword in text for keyword in link_keywords):
        return False
    if intent_label == "move":
        return any(place in text for place in _OFFPATH_PLACES)
    # 非 move 行动但明确提到当前节点之外的地点且有探索/前往动作，也触发。
    if any(place in text for place in _OFFPATH_PLACES) and any(
        verb in text for verb in ("去", "前往", "走向", "查看", "调查", "探索", "找")
    ):
        return True
    return False

