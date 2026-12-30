"""故事链路层（StoryChain）：把每一条故事链路作为独立、可审计、可嵌套的实体。

- 基线链路（baseline）：生成式故事开局完成后登记为根链，记录玩法模式与角色信息
  可见性策略、节点/结局引用、质量报告与蓝图版本；
- 运行期新链（persistent）：主持 Agent 判定触发后生成的新故事链路，携带
  parent_chain_id/root_chain_id/depth，可迭代与嵌套；
- 临时链路（temp）：轻量临时分支/占位链，用于承接即时回合，不升级为重链生成。

状态保存在房间 state_json 的 ``story_chains``；不修改生成期正史 run_sheet。
"""

from __future__ import annotations

import copy
from datetime import datetime, timezone
from typing import Any

from app.domain.play_mode import (
    character_visibility_policy,
    normalize_play_mode,
)

CHAIN_SCHEMA_VERSION = "story_chain.v1"

CHAIN_MODE_BASELINE = "baseline"
CHAIN_MODE_TEMP = "temp"
CHAIN_MODE_PERSISTENT = "persistent"
CHAIN_MODES = (CHAIN_MODE_BASELINE, CHAIN_MODE_TEMP, CHAIN_MODE_PERSISTENT)

CHAIN_STATUS_GENERATING = "generating"
CHAIN_STATUS_ACTIVE = "active"
CHAIN_STATUS_SUSPENDED = "suspended"
CHAIN_STATUS_ENDED = "ended"
CHAIN_STATUS_ARCHIVED = "archived"
CHAIN_STATUS_ROLLED_BACK = "rolled_back"
CHAIN_STATUS_FAILED = "failed"
CHAIN_STATUS_CANCELLED = "cancelled"
CHAIN_STATUSES = (
    CHAIN_STATUS_GENERATING,
    CHAIN_STATUS_ACTIVE,
    CHAIN_STATUS_SUSPENDED,
    CHAIN_STATUS_ENDED,
    CHAIN_STATUS_ARCHIVED,
    CHAIN_STATUS_ROLLED_BACK,
    CHAIN_STATUS_FAILED,
    CHAIN_STATUS_CANCELLED,
)

ROOT_CHAIN_ID = "chain_root"
DEFAULT_MAX_CHAIN_DEPTH = 4
DEFAULT_MAX_CHAINS = 24
STORY_CHAIN_SETTING_KEY = "story_chain_enabled"
TEMPORARY_BRANCH_SETTING_KEY = "temporary_branch_enabled"
STORY_CHAIN_DISABLED_FOR_PLAY_MODE_CODE = "STORY_CHAIN_DISABLED_FOR_PLAY_MODE"
STORY_CHAIN_DISABLED_CODE = "STORY_CHAIN_DISABLED"
TEMPORARY_BRANCH_DISABLED_CODE = "TEMPORARY_BRANCH_DISABLED"
ROLEPLAY_NEW_CHAIN_DISABLED_MESSAGE = (
    "饰演模式不启用持久新链/新结局；仅保留临时发散（回到原主线）与既有结局"
)
ROLEPLAY_NEW_CHAIN_EXPERIMENT_WARNING = (
    "饰演模式持久新链为实验能力：必须通过角色钩子一致性门禁，可能影响角色钩子与结局收束"
)


def default_story_chain_enabled(
    story_source: Any, play_mode: Any = "roleplay"
) -> bool:
    """预设/饰演默认关闭持久新链；仅生成式调查模式默认开启。"""
    source = str(story_source or "preset").strip().lower()
    if source == "preset":
        return False
    return normalize_play_mode(play_mode) == "investigation"


def _policy_inputs(room_or_state: Any) -> tuple[dict[str, Any], str, str]:
    if isinstance(room_or_state, dict):
        state = room_or_state
        story_source = state.get("story_source")
    else:
        raw_state = getattr(room_or_state, "state_json", None)
        state = raw_state if isinstance(raw_state, dict) else {}
        story_source = getattr(room_or_state, "story_source", None) or state.get(
            "story_source"
        )
    source = str(story_source or "preset").strip().lower() or "preset"
    if source == "preset":
        play_mode = "roleplay"
    else:
        play_mode = normalize_play_mode(state.get("play_mode"))
    return state, source, play_mode


def roleplay_experiment_enabled() -> bool:
    from app.config import settings

    return bool(getattr(settings, "story_chain_roleplay_experiment_enabled", False))


def story_chain_policy(room_or_state: Any) -> dict[str, Any]:
    """持久新链/临时发散的玩法模式策略（14.10）。

    - 预设故事：默认关闭（保持原有显式开关）；
    - 生成式调查模式：默认开启，可按房间设置开关；
    - 生成式饰演模式：策略关闭持久新链/新结局，常规设置禁止开启；
      仅全局实验开关启用时才允许显式开启（仍需钩子一致性门禁）。
    临时发散（return）默认开启，可由房间设置关闭。
    """
    state, story_source, play_mode = _policy_inputs(room_or_state)
    settings_dict = (
        state.get("settings") if isinstance(state.get("settings"), dict) else {}
    )
    explicit = settings_dict.get(STORY_CHAIN_SETTING_KEY)
    temp_explicit = settings_dict.get(TEMPORARY_BRANCH_SETTING_KEY)
    experiment = roleplay_experiment_enabled()
    can_enable = True
    warning = ""
    if story_source == "preset":
        enabled = bool(explicit) if isinstance(explicit, bool) else False
    elif play_mode == "investigation":
        enabled = bool(explicit) if isinstance(explicit, bool) else True
    elif experiment:
        enabled = bool(explicit) if isinstance(explicit, bool) else False
        warning = ROLEPLAY_NEW_CHAIN_EXPERIMENT_WARNING
    else:
        enabled = False
        can_enable = False
    temporary_enabled = (
        bool(temp_explicit) if isinstance(temp_explicit, bool) else True
    )
    if not can_enable:
        disabled_code = STORY_CHAIN_DISABLED_FOR_PLAY_MODE_CODE
        disabled_reason = ROLEPLAY_NEW_CHAIN_DISABLED_MESSAGE
    elif not enabled:
        disabled_code = STORY_CHAIN_DISABLED_CODE
        if story_source == "preset":
            disabled_reason = "预设故事默认关闭新故事链路生成，可在房间设置中开启"
        elif play_mode == "investigation":
            disabled_reason = "当前房间设置未开启新故事链路生成，可在房间设置中开启"
        else:
            disabled_reason = "饰演模式实验新链开关默认关闭；仅保留临时发散与既有结局"
    else:
        disabled_code = ""
        disabled_reason = ""
    from app.config import settings as _settings

    global_dynamic_enabled = bool(
        getattr(_settings, "story_dynamic_branch_enabled", True)
    )
    return {
        "play_mode": play_mode,
        "story_source": story_source,
        "story_chain_enabled": bool(enabled),
        "story_chain_allowed": bool(enabled),
        "story_chain_can_enable": bool(can_enable),
        "story_chain_disabled_code": disabled_code,
        "story_chain_disabled_reason": disabled_reason,
        "roleplay_experiment_enabled": bool(experiment),
        "roleplay_experiment_warning": warning,
        "temporary_branch_enabled": bool(temporary_enabled),
        "temporary_branch_allowed": bool(temporary_enabled and global_dynamic_enabled),
        "temporary_branch_disabled_reason": (
            ""
            if temporary_enabled and global_dynamic_enabled
            else (
                "当前房间设置未开启临时发散分支"
                if not temporary_enabled
                else "动态分支能力未启用"
            )
        ),
    }


def story_chain_enabled(room_or_state: Any) -> bool:
    """读取当前房间是否允许持久新链/新结局（玩法模式感知）。"""
    return bool(story_chain_policy(room_or_state)["story_chain_enabled"])


def temporary_branch_enabled(room_or_state: Any) -> bool:
    """读取当前房间是否允许 return 临时发散分支。"""
    return bool(story_chain_policy(room_or_state)["temporary_branch_enabled"])


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _txt(value: Any) -> str:
    return str(value or "").strip()


def ensure_chain_store(state: dict[str, Any]) -> dict[str, Any]:
    store = state.get("story_chains")
    if not isinstance(store, dict):
        store = {}
        state["story_chains"] = store
    store.setdefault("schema_version", CHAIN_SCHEMA_VERSION)
    store.setdefault("root_chain_id", "")
    store.setdefault("chains", {})
    store.setdefault("count", 0)
    if not isinstance(store.get("chains"), dict):
        store["chains"] = {}
    return store


def get_chain(state: dict[str, Any] | None, chain_id: str) -> dict[str, Any] | None:
    data = state if isinstance(state, dict) else {}
    store = data.get("story_chains")
    if not isinstance(store, dict):
        return None
    chains = store.get("chains")
    if not isinstance(chains, dict):
        return None
    record = chains.get(str(chain_id or ""))
    return record if isinstance(record, dict) else None


def root_chain(state: dict[str, Any] | None) -> dict[str, Any] | None:
    data = state if isinstance(state, dict) else {}
    store = data.get("story_chains")
    if not isinstance(store, dict):
        return None
    root_id = _txt(store.get("root_chain_id")) or ROOT_CHAIN_ID
    return get_chain(data, root_id)


def list_chains(state: dict[str, Any] | None) -> list[dict[str, Any]]:
    data = state if isinstance(state, dict) else {}
    store = data.get("story_chains")
    if not isinstance(store, dict):
        return []
    chains = store.get("chains")
    if not isinstance(chains, dict):
        return []
    return [item for item in chains.values() if isinstance(item, dict)]


def _new_chain_id(state: dict[str, Any], parent_chain_id: str) -> str:
    store = ensure_chain_store(state)
    chains = store["chains"]
    store["count"] = int(store.get("count") or 0) + 1
    index = int(store["count"])
    while True:
        chain_id = f"chain__{index}"
        if chain_id not in chains and chain_id != ROOT_CHAIN_ID:
            return chain_id
        index += 1
        store["count"] = index


def register_baseline_chain(
    state: dict[str, Any],
    *,
    play_mode: Any = "roleplay",
    story_injection_policy: Any = "",
    story_instance_id: str = "",
    blueprint_version: int = 1,
    title: str = "",
    premise: str = "",
    summary: str = "",
    node_ids: list[str] | None = None,
    ending_ids: list[str] | None = None,
    quality_report: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """生成式故事开局完成时登记根链基线；重复调用更新同一根链。"""
    store = ensure_chain_store(state)
    existing = get_chain(state, ROOT_CHAIN_ID)
    normalized_mode = normalize_play_mode(play_mode)
    visibility = character_visibility_policy(
        normalized_mode, story_injection_policy
    )
    now = _now_iso()
    record = {
        "chain_id": ROOT_CHAIN_ID,
        "schema_version": CHAIN_SCHEMA_VERSION,
        "parent_chain_id": "",
        "root_chain_id": ROOT_CHAIN_ID,
        "depth": 0,
        "mode": CHAIN_MODE_BASELINE,
        "status": CHAIN_STATUS_ACTIVE,
        "play_mode": normalized_mode,
        "role_visibility_policy": visibility,
        "scope": "main",
        "title": _txt(title)[:120],
        "summary": _txt(summary or premise)[:800],
        "story_instance_id": _txt(story_instance_id)[:80],
        "blueprint_version": max(1, int(blueprint_version or 1)),
        "node_ids": [str(item) for item in (node_ids or []) if str(item)],
        "node_titles": [],
        "ending_ids": [str(item) for item in (ending_ids or []) if str(item)],
        "ending_id": "",
        "facts": [],
        "archived_path": [],
        "children": [],
        "branch_id": "",
        "trigger": {},
        "budget": {},
        "tokens_used": 0,
        "quality_report": copy.deepcopy(quality_report or {}),
        "created_at": (existing or {}).get("created_at") or now,
        "updated_at": now,
        "completed_at": now if not existing else existing.get("completed_at") or now,
    }
    if existing:
        record["node_titles"] = list(existing.get("node_titles") or [])
        record["facts"] = copy.deepcopy(existing.get("facts") or [])
        record["children"] = list(existing.get("children") or [])
    store["chains"][ROOT_CHAIN_ID] = record
    store["root_chain_id"] = ROOT_CHAIN_ID
    return record


def create_child_chain(
    state: dict[str, Any],
    *,
    parent_chain_id: str = "",
    mode: str = CHAIN_MODE_PERSISTENT,
    play_mode: Any = "",
    scope: str = "main",
    summary: str = "",
    trigger: dict[str, Any] | None = None,
    branch_id: str = "",
    archived_path: list[dict[str, Any]] | None = None,
    budget: dict[str, Any] | None = None,
    max_depth: int = DEFAULT_MAX_CHAIN_DEPTH,
    max_chains: int = DEFAULT_MAX_CHAINS,
) -> dict[str, Any] | None:
    """在父链下创建子链（可迭代/嵌套）；超深度或超总数时返回 None。"""
    store = ensure_chain_store(state)
    if len(store["chains"]) >= max(1, int(max_chains or DEFAULT_MAX_CHAINS)):
        return None
    parent = (
        get_chain(state, parent_chain_id)
        if parent_chain_id
        else root_chain(state)
    )
    if parent is None:
        # 旧房间/预设房间尚无根链：以当前房间信息懒创建合成根链。
        parent = register_baseline_chain(
            state,
            play_mode=play_mode or "roleplay",
            title=_txt((state.get("title") if isinstance(state, dict) else "")) or "",
            summary="当前故事基线",
        )
    parent_id = str(parent.get("chain_id") or ROOT_CHAIN_ID)
    parent_depth = int(parent.get("depth") or 0)
    if parent_depth + 1 > max(1, int(max_depth or DEFAULT_MAX_CHAIN_DEPTH)):
        return None
    normalized_mode = (
        normalize_play_mode(play_mode)
        if _txt(play_mode)
        else normalize_play_mode(parent.get("play_mode"))
    )
    # 子链继承父链玩法模式与可见性策略；不允许在链路中途扩大可见性。
    if normalized_mode != normalize_play_mode(parent.get("play_mode")):
        normalized_mode = normalize_play_mode(parent.get("play_mode"))
    visibility = str(parent.get("role_visibility_policy") or "")
    if not visibility:
        visibility = character_visibility_policy(normalized_mode)
    if (
        character_visibility_policy(normalized_mode) == "hidden"
        or visibility == "hidden"
    ):
        visibility = "hidden"
    now = _now_iso()
    chain_id = _new_chain_id(state, parent_id)
    record = {
        "chain_id": chain_id,
        "schema_version": CHAIN_SCHEMA_VERSION,
        "parent_chain_id": parent_id,
        "root_chain_id": str(parent.get("root_chain_id") or ROOT_CHAIN_ID),
        "depth": parent_depth + 1,
        "mode": str(mode or CHAIN_MODE_PERSISTENT),
        "status": CHAIN_STATUS_GENERATING,
        "play_mode": normalized_mode,
        "role_visibility_policy": visibility,
        "scope": _txt(scope)[:40] or "main",
        "title": "",
        "summary": _txt(summary)[:800],
        "story_instance_id": "",
        "blueprint_version": 0,
        "node_ids": [],
        "node_titles": [],
        "ending_ids": [],
        "ending_id": "",
        "facts": [],
        "archived_path": copy.deepcopy(list(archived_path or [])),
        "children": [],
        "branch_id": _txt(branch_id)[:80],
        "trigger": copy.deepcopy(trigger or {}),
        "budget": copy.deepcopy(budget or {}),
        "tokens_used": 0,
        "quality_report": {},
        "created_at": now,
        "updated_at": now,
        "completed_at": "",
    }
    store["chains"][chain_id] = record
    children = list(parent.get("children") or [])
    if chain_id not in children:
        children.append(chain_id)
    parent["children"] = children
    parent["updated_at"] = now
    return record


def update_chain(
    state: dict[str, Any], chain_id: str, **fields: Any
) -> dict[str, Any] | None:
    record = get_chain(state, chain_id)
    if record is None:
        return None
    now = _now_iso()
    for key, value in fields.items():
        if key in {"chain_id", "schema_version"}:
            continue
        if key in {"status"} and str(value) not in CHAIN_STATUSES:
            continue
        record[key] = copy.deepcopy(value)
    record["updated_at"] = now
    return record


def append_chain_nodes(
    state: dict[str, Any],
    chain_id: str,
    *,
    node_ids: list[str] | None = None,
    node_titles: list[str] | None = None,
    facts: list[dict[str, Any]] | None = None,
    tokens_used: int = 0,
) -> dict[str, Any] | None:
    record = get_chain(state, chain_id)
    if record is None:
        return None
    ids = [str(item) for item in (record.get("node_ids") or [])]
    titles = [str(item) for item in (record.get("node_titles") or [])]
    for node_id, title in zip(node_ids or [], node_titles or []):
        node_id = _txt(node_id)
        if node_id and node_id not in ids:
            ids.append(node_id)
            titles.append(_txt(title))
    record["node_ids"] = ids
    record["node_titles"] = titles
    if facts:
        existing_facts = [
            item for item in (record.get("facts") or []) if isinstance(item, dict)
        ]
        have = {_txt(item.get("id")) for item in existing_facts}
        for fact in facts:
            if isinstance(fact, dict) and _txt(fact.get("id")) not in have:
                existing_facts.append(copy.deepcopy(fact))
                have.add(_txt(fact.get("id")))
        record["facts"] = existing_facts
    if tokens_used:
        record["tokens_used"] = int(record.get("tokens_used") or 0) + max(
            0, int(tokens_used or 0)
        )
    record["updated_at"] = _now_iso()
    return record


def finish_chain(
    state: dict[str, Any],
    chain_id: str,
    *,
    status: str,
    summary: str = "",
    ending_id: str = "",
    quality_report: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    fields: dict[str, Any] = {
        "status": status if status in CHAIN_STATUSES else CHAIN_STATUS_ENDED,
    }
    if _txt(summary):
        fields["summary"] = _txt(summary)[:800]
    if ending_id:
        fields["ending_id"] = _txt(ending_id)
        ending_ids = list(
            (get_chain(state, chain_id) or {}).get("ending_ids") or []
        )
        if ending_id not in ending_ids:
            ending_ids.append(_txt(ending_id))
        fields["ending_ids"] = ending_ids
    if isinstance(quality_report, dict) and quality_report:
        fields["quality_report"] = quality_report
    if fields.get("status") in {
        CHAIN_STATUS_ENDED,
        CHAIN_STATUS_ROLLED_BACK,
        CHAIN_STATUS_FAILED,
        CHAIN_STATUS_ARCHIVED,
        CHAIN_STATUS_CANCELLED,
    }:
        fields["completed_at"] = _now_iso()
    return update_chain(state, chain_id, **fields)


def children_of(state: dict[str, Any], chain_id: str) -> list[dict[str, Any]]:
    record = get_chain(state, chain_id)
    if record is None:
        return []
    return [
        child
        for child in (get_chain(state, str(item)) for item in (record.get("children") or []))
        if isinstance(child, dict)
    ]


def chain_tree(state: dict[str, Any] | None) -> list[dict[str, Any]]:
    chains = list_chains(state)
    chains.sort(key=lambda item: (int(item.get("depth") or 0), _txt(item.get("chain_id"))))
    return chains


def active_chain(state: dict[str, Any] | None) -> dict[str, Any] | None:
    for record in list_chains(state):
        if str(record.get("status") or "") == CHAIN_STATUS_ACTIVE and str(
            record.get("mode") or ""
        ) in {CHAIN_MODE_PERSISTENT, CHAIN_MODE_BASELINE}:
            if str(record.get("mode")) == CHAIN_MODE_PERSISTENT:
                return record
    return root_chain(state)


def chain_context_payload(
    state: dict[str, Any] | None, chain_id: str = ""
) -> dict[str, Any]:
    """给 LLM（主持/新链 Agent）的精简链树上下文；不包含任何隐藏角色原文。"""
    data = state if isinstance(state, dict) else {}
    current = (
        get_chain(data, chain_id)
        if _txt(chain_id)
        else active_chain(data)
    )
    if current is None:
        return {"chain": None, "children": [], "root": None}
    parent = get_chain(data, str(current.get("parent_chain_id") or ""))
    children = [
        {
            "chain_id": _txt(item.get("chain_id")),
            "mode": _txt(item.get("mode")),
            "status": _txt(item.get("status")),
            "depth": int(item.get("depth") or 0),
            "summary": _txt(item.get("summary"))[:200],
            "node_titles": list(item.get("node_titles") or [])[:8],
        }
        for item in children_of(data, str(current.get("chain_id") or ""))
    ]
    return {
        "chain": {
            "chain_id": _txt(current.get("chain_id")),
            "parent_chain_id": _txt(current.get("parent_chain_id")),
            "root_chain_id": _txt(current.get("root_chain_id")),
            "depth": int(current.get("depth") or 0),
            "mode": _txt(current.get("mode")),
            "status": _txt(current.get("status")),
            "play_mode": _txt(current.get("play_mode")),
            "role_visibility_policy": _txt(current.get("role_visibility_policy")),
            "scope": _txt(current.get("scope")),
            "summary": _txt(current.get("summary"))[:400],
            "node_titles": list(current.get("node_titles") or [])[:10],
            "archived_titles": [
                _txt(item.get("title"))
                for item in (current.get("archived_path") or [])[:10]
                if isinstance(item, dict) and _txt(item.get("title"))
            ],
            "trigger": copy.deepcopy(current.get("trigger") or {}),
        },
        "parent": (
            {
                "chain_id": _txt(parent.get("chain_id")),
                "summary": _txt(parent.get("summary"))[:300],
                "node_titles": list(parent.get("node_titles") or [])[:10],
            }
            if parent is not None
            else None
        ),
        "children": children,
        "root": {
            "chain_id": _txt((root_chain(state) or {}).get("chain_id")),
            "summary": _txt((root_chain(state) or {}).get("summary"))[:300],
        },
    }


def chain_view_payload(state: dict[str, Any] | None) -> dict[str, Any]:
    """给玩家前端的链树视图：仅展示状态、模式、标题与摘要，不含隐藏事实原文。"""
    chains = []
    for item in chain_tree(state):
        chains.append(
            {
                "chain_id": _txt(item.get("chain_id")),
                "parent_chain_id": _txt(item.get("parent_chain_id")),
                "depth": int(item.get("depth") or 0),
                "mode": _txt(item.get("mode")),
                "status": _txt(item.get("status")),
                "play_mode": _txt(item.get("play_mode")),
                "role_visibility_policy": _txt(item.get("role_visibility_policy")),
                "summary": _txt(item.get("summary"))[:300],
                "node_titles": list(item.get("node_titles") or [])[:12],
                "ending_id": _txt(item.get("ending_id")),
                "quality_passed": (
                    (item.get("quality_report") or {}).get("passed")
                    if isinstance(item.get("quality_report"), dict)
                    else None
                ),
            }
        )
    root = root_chain(state)
    return {
        "schema_version": CHAIN_SCHEMA_VERSION,
        "root_chain_id": _txt((root or {}).get("chain_id")),
        "chains": chains,
    }
