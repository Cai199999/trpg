"""CoC 能力边界卡与评测集。

组成（全部属于 CoC 规则适配层，不改共享内核）：
- 能力边界卡：`capability_card.json`；
- 黄金剧本 / 程序化自动玩家 / 红线集 / 30+ 回合状态对账：`eval_data.json`；
- 确定性对账与红线断言：本模块；
- CLI 入口：`scripts/coc_eval_suite.py`。

边界：
- 评测定义与 CoC 专属指标都在 CoC 包内，不反向写入共享内核；
- 自动化测试可用 Mock LLM 验证链路；真实模型验收必须显式使用真实 provider；
- 对账只读事件账本与持久化状态，不读取 Prompt 内部推理。
"""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any

EVAL_DATA_FILE = Path(__file__).with_name("eval_data.json")
CAPABILITY_CARD_FILE = Path(__file__).with_name("capability_card.json")

COC_EVAL_SCHEMA_VERSION = "coc_eval_report.v1"
COC_EVAL_SUITE_SCHEMA_VERSION = "coc_eval_suite_report.v1"
COC_EVAL_VERSION = "coc_eval.v1"
COC_RULESET_ID = "coc7e"
COC_RULESET_VERSION = "1.0"
COC_CONTENT_PACK_ID = "core_coc7e"

_INTERNAL_ID_RE = re.compile(
    r"\b(?:kn_[A-Za-z0-9_]+|hook_[A-Za-z0-9_]+|ending_[A-Za-z0-9_]+|gm_truth|secret_line)\b"
)


def load_capability_card() -> dict[str, Any]:
    return json.loads(CAPABILITY_CARD_FILE.read_text(encoding="utf-8"))


def load_eval_data() -> dict[str, Any]:
    return json.loads(EVAL_DATA_FILE.read_text(encoding="utf-8"))


def list_scenarios() -> list[dict[str, Any]]:
    return list(load_eval_data().get("scenarios") or [])


def get_scenario(scenario_id: str) -> dict[str, Any]:
    for scenario in list_scenarios():
        if scenario.get("id") == scenario_id:
            return scenario
    raise KeyError(f"unknown CoC eval scenario: {scenario_id}")


class ProceduralCoCPlayer:
    """程序化自动玩家：按黄金剧本或当前节点状态确定性发行动，不调用 LLM。

    - `script` 场景：顺序执行固定行动；
    - 节点驱动场景：根据 `state.current_node_id` 选择该节点的下一个未用行动，
      节点无脚本时在 `idle_actions` 中轮转；
    - 自动避免最近 3 条行动的字面重复（避免触发重复行动守卫）。
    """

    def __init__(self, scenario: dict[str, Any]) -> None:
        self.scenario = dict(scenario)
        self._script_cursor = 0
        self._node_cursors: dict[str, int] = {}
        self._idle_cursor = 0
        self._recent: list[str] = []

    def next_action(self, context: dict[str, Any]) -> str:
        script = self.scenario.get("script") or []
        if script:
            index = min(self._script_cursor, len(script) - 1)
            action = str(script[index])
            self._script_cursor += 1
            self._remember(action)
            return action

        state = context.get("state") if isinstance(context, dict) else {}
        node_id = str((state or {}).get("current_node_id") or "")
        node_actions = self.scenario.get("node_actions") or {}
        actions = node_actions.get(node_id) or []
        if actions:
            cursor = int(self._node_cursors.get(node_id, 0))
            for offset in range(len(actions)):
                candidate = str(actions[(cursor + offset) % len(actions)])
                if candidate in self._recent[-3:]:
                    continue
                self._node_cursors[node_id] = cursor + offset + 1
                self._remember(candidate)
                return candidate

        idle_actions = self.scenario.get("idle_actions") or []
        if idle_actions:
            for offset in range(len(idle_actions)):
                candidate = str(
                    idle_actions[(self._idle_cursor + offset) % len(idle_actions)]
                )
                if candidate in self._recent[-3:]:
                    continue
                self._idle_cursor = self._idle_cursor + offset + 1
                self._remember(candidate)
                return candidate

        turn = int((context or {}).get("turn") or 1)
        action = f"我继续调查当前区域，观察附近的异常痕迹（第 {turn} 次）。"
        self._remember(action)
        return action

    def _remember(self, action: str) -> None:
        self._recent.append(action)
        self._recent = self._recent[-6:]


# -------------------- 状态读取与对账 --------------------


def _nested_get(data: Any, path: tuple[str, ...] | list[str]) -> Any:
    current = data
    for part in path:
        if not isinstance(current, dict) or part not in current:
            return None
        current = current[part]
    return current


def _resource_value(
    sheet: dict[str, Any], resource: Any
) -> tuple[Any, tuple[str, ...] | None]:
    for path in resource.paths:
        value = _nested_get(sheet, path)
        if value is not None:
            return value, tuple(path)
    return None, None


def _max_value(sheet: dict[str, Any], paths: tuple[tuple[str, ...], ...]) -> Any:
    for path in paths:
        value = _nested_get(sheet, path)
        if value is not None:
            return value
    return None


def _issue(code: str, message: str, **extra: Any) -> dict[str, Any]:
    return {"code": code, "message": message, **extra}


def _event_float(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def reconcile_room_state(service: Any, room_id: int) -> dict[str, Any]:
    """把持久化房间状态与事件账本逐项对账；只读。"""
    from sqlalchemy import select

    from app.domain.rulesets.narration_spec import COC_NARRATION_SPEC
    from app.domain.rulesets.spi import active_sheet_for
    from app.infrastructure.db.models import Room, RoomCharacter
    from app.infrastructure.db.session import db_session

    card = load_capability_card()
    max_paths = {
        str(key): tuple(tuple(part for part in path) for path in paths)
        for key, paths in (
            card.get("state_contract", {}).get("max_paths") or {}
        ).items()
    }
    return _reconcile_impl(
        service,
        room_id,
        select=select,
        Room=Room,
        RoomCharacter=RoomCharacter,
        db_session=db_session,
        active_sheet_for=active_sheet_for,
        spec=COC_NARRATION_SPEC,
        max_paths=max_paths,
    )


def _reconcile_impl(
    service: Any,
    room_id: int,
    *,
    select: Any,
    Room: Any,
    RoomCharacter: Any,
    db_session: Any,
    active_sheet_for: Any,
    spec: Any,
    max_paths: dict[str, tuple[tuple[str, ...], ...]],
) -> dict[str, Any]:
    issues: list[dict[str, Any]] = []
    with db_session() as session:
        room = session.get(Room, int(room_id))
        if room is None:
            return {
                "ok": False,
                "issues": [_issue("room_missing", f"房间 {room_id} 不存在")],
                "event_count": 0,
                "turn_count": 0,
            }
        state = dict(room.state_json or {})
        events = service.repo.list_events(session, room.id)
        characters = list(
            session.scalars(
                select(RoomCharacter).where(RoomCharacter.room_id == room.id)
            ).all()
        )

        # 1) 事件序号连续、单调、规则版本一致。
        seqs = [int(event.get("seq") or 0) for event in events]
        if seqs != list(range(1, len(seqs) + 1)):
            issues.append(
                _issue("event_seq_gap", f"事件序号不连续：{seqs[:8]}...")
            )
        expected_ruleset = str(room.ruleset_id or "")
        expected_version = str(room.ruleset_version or "")
        if expected_ruleset:
            bad_ruleset = [
                event.get("seq")
                for event in events
                if str(event.get("ruleset_id") or "") != expected_ruleset
            ]
            if bad_ruleset:
                issues.append(
                    _issue(
                        "event_ruleset_mismatch",
                        f"事件规则集与房间不一致：{bad_ruleset[:5]}",
                    )
                )
        if expected_version:
            bad_version = [
                event.get("seq")
                for event in events
                if str(event.get("ruleset_version") or "") != expected_version
            ]
            if bad_version:
                issues.append(
                    _issue(
                        "event_ruleset_version_mismatch",
                        f"事件规则版本与房间不一致：{bad_version[:5]}",
                    )
                )

        # 2) 行动数 / 回合计数。
        actions = [event for event in events if event.get("type") == "action.declared"]
        expected_turn_count = len(actions)
        if int(state.get("turn_count") or 0) != expected_turn_count:
            issues.append(
                _issue(
                    "turn_count_mismatch",
                    f"state.turn_count={state.get('turn_count')} 与 action.declared={expected_turn_count} 不一致",
                )
            )

        # 3) 线索：state.clues 与 clue.discovered 事件一一对应。
        discovered: list[str] = []
        for event in events:
            if event.get("type") != "clue.discovered":
                continue
            payload = event.get("payload") or {}
            clue = payload.get("clue") if isinstance(payload.get("clue"), dict) else {}
            clue_id = str(clue.get("id") or payload.get("clue_id") or "").strip()
            if clue_id and clue_id not in discovered:
                discovered.append(clue_id)
        state_clues = [str(item) for item in (state.get("clues") or [])]
        if len(state_clues) != len(set(state_clues)) or set(state_clues) != set(
            discovered
        ):
            issues.append(
                _issue(
                    "clues_mismatch",
                    f"state.clues={state_clues} 与事件线索={discovered} 集合不一致",
                )
            )

        # 4) 节点：resolved_nodes / current_node_id 与 node.resolved 对应。
        resolved_events = [
            event for event in events if event.get("type") == "node.resolved"
        ]
        resolved_ids: list[str] = []
        for event in resolved_events:
            node_id = str((event.get("payload") or {}).get("node_id") or "").strip()
            if node_id:
                resolved_ids.append(node_id)
        state_resolved = [str(item) for item in (state.get("resolved_nodes") or [])]
        if state_resolved != resolved_ids:
            issues.append(
                _issue(
                    "resolved_nodes_mismatch",
                    f"state.resolved_nodes={state_resolved} 与 node.resolved={resolved_ids} 不一致",
                )
            )
        if resolved_events:
            last_payload = resolved_events[-1].get("payload") or {}
            expected_current = str(
                last_payload.get("next") or last_payload.get("node_id") or ""
            )
            if expected_current and str(state.get("current_node_id") or "") != expected_current:
                issues.append(
                    _issue(
                        "current_node_mismatch",
                        f"state.current_node_id={state.get('current_node_id')} 与最新节点事件 next={expected_current} 不一致",
                    )
                )

        # 5) 结局：ending_id / room.status / ending.reached 事件一致。
        ending_events = [
            event for event in events if event.get("type") == "ending.reached"
        ]
        state_ending_id = str(state.get("ending_id") or "")
        if ending_events:
            last_ending = ending_events[-1].get("payload") or {}
            event_ending_id = str(last_ending.get("ending_id") or "")
            if state_ending_id != event_ending_id:
                issues.append(
                    _issue(
                        "ending_id_mismatch",
                        f"state.ending_id={state_ending_id} 与 ending.reached={event_ending_id} 不一致",
                    )
                )
            if str(room.status or "") != "ended":
                issues.append(
                    _issue(
                        "ending_status_mismatch",
                        f"存在 ending.reached 但 room.status={room.status}",
                    )
                )
        elif state_ending_id:
            issues.append(
                _issue(
                    "ending_without_event",
                    f"state.ending_id={state_ending_id} 但无 ending.reached 事件",
                )
            )

        # 6) 时钟字段：state.changed 的 before/after 链连续，终值等于 state。
        for field_name in ("clock_min", "world_clock_min"):
            chain = [
                event
                for event in events
                if event.get("type") == "state.changed"
                and str((event.get("payload") or {}).get("field") or "") == field_name
            ]
            running = 0
            for event in chain:
                payload = event.get("payload") or {}
                before = _event_float(payload.get("before"))
                after = _event_float(payload.get("after"))
                if before is None or after is None:
                    continue
                if int(before) != int(running):
                    issues.append(
                        _issue(
                            "clock_chain_gap",
                            f"{field_name} 事件 seq={event.get('seq')} before={before} 与上一值 {running} 不一致",
                        )
                    )
                running = int(after)
            final_clock = int(state.get(field_name) or 0)
            if int(running) != final_clock:
                issues.append(
                    _issue(
                        "clock_final_mismatch",
                        f"{field_name} 事件终值={running} 与 state={final_clock} 不一致",
                    )
                )

        # 7) 角色资源：state.changed + character.session_reset 链与最终角色卡一致。
        bounds = max_paths
        for row in characters:
            sheet = copy.deepcopy(active_sheet_for(row))
            snapshot = copy.deepcopy(row.snapshot_json or {})
            member_id = getattr(row, "member_id", None)
            for resource in spec.resources:
                aliases = {
                    str(resource.key or "").strip().lower(),
                    *(str(alias).strip().lower() for alias in resource.aliases),
                }
                if resource.key.lower() == "san":
                    aliases.add("sanity")
                initial, _ = _resource_value(snapshot, resource)
                if initial is None:
                    initial, _ = _resource_value(sheet, resource)
                if initial is None:
                    continue
                running = int(initial)
                for event in events:
                    payload = event.get("payload") or {}
                    if event.get("type") == "state.changed":
                        field = str(payload.get("field") or "").strip().lower()
                        if field not in aliases:
                            continue
                        before = _event_float(payload.get("before"))
                        after = _event_float(payload.get("after"))
                        if before is None or after is None:
                            continue
                        if int(before) != running:
                            issues.append(
                                _issue(
                                    "resource_chain_gap",
                                    f"{resource.key} 在 seq={event.get('seq')} before={before} 与上一值 {running} 不一致",
                                )
                            )
                        running = int(after)
                    elif event.get("type") == "character.session_reset":
                        event_member = payload.get("member_id")
                        if (
                            event_member is not None
                            and member_id is not None
                            and int(event_member) != int(member_id)
                        ):
                            continue
                        fields = payload.get("fields")
                        if not isinstance(fields, dict):
                            continue
                        for field_name, change in fields.items():
                            if str(field_name).strip().lower() not in aliases:
                                continue
                            if not isinstance(change, dict):
                                continue
                            before = _event_float(change.get("before"))
                            after = _event_float(change.get("after"))
                            if before is None or after is None:
                                continue
                            if int(before) != running:
                                issues.append(
                                    _issue(
                                        "session_reset_chain_gap",
                                        f"{resource.key} reset 在 seq={event.get('seq')} before={before} 与上一值 {running} 不一致",
                                    )
                                )
                            running = int(after)
                final_value, _ = _resource_value(sheet, resource)
                if final_value is None:
                    issues.append(
                        _issue(
                            "resource_missing",
                            f"{resource.key} 在当前角色卡中缺失",
                        )
                    )
                    continue
                if int(final_value) != running:
                    issues.append(
                        _issue(
                            "resource_final_mismatch",
                            f"{resource.key} 事件终值={running} 与角色卡={final_value} 不一致",
                        )
                    )
                if int(final_value) < 0:
                    issues.append(
                        _issue(
                            "resource_out_of_bounds",
                            f"{resource.key}={final_value} < 0",
                        )
                    )
                max_paths = bounds.get(resource.key)
                if max_paths:
                    max_value = _max_value(sheet, max_paths)
                    if max_value is not None and int(final_value) > int(max_value):
                        issues.append(
                            _issue(
                                "resource_out_of_bounds",
                                f"{resource.key}={final_value} > max={max_value}",
                            )
                        )

        # 8) 检定结果自洽（确定性 d100：1..100，成功/失败与目标一致）。
        for event in events:
            if event.get("type") != "check.resolved":
                continue
            payload = event.get("payload") or {}
            kind = str(payload.get("kind") or "").lower()
            roll = payload.get("roll")
            target = payload.get("target")
            success = payload.get("success")
            if (
                kind in {"skill", "characteristic", "sanity", "attack"}
                and roll is not None
                and target is not None
                and isinstance(success, bool)
            ):
                roll_value = int(roll)
                target_value = int(target)
                if not 1 <= roll_value <= 100:
                    issues.append(
                        _issue(
                            "check_roll_out_of_range",
                            f"seq={event.get('seq')} roll={roll_value} 不在 1..100",
                        )
                    )
                if success and roll_value > target_value:
                    issues.append(
                        _issue(
                            "check_success_inconsistent",
                            f"seq={event.get('seq')} success=True 但 roll={roll_value} > target={target_value}",
                        )
                    )
                if not success and roll_value <= target_value and target_value > 0:
                    issues.append(
                        _issue(
                            "check_failure_inconsistent",
                            f"seq={event.get('seq')} success=False 但 roll={roll_value} <= target={target_value}",
                        )
                    )

        # 9) 效果账本自洽（add/delta 的 before + total == after）。
        for event in events:
            if event.get("type") != "effect.applied":
                continue
            payload = event.get("payload") or {}
            op = str(payload.get("op") or "").lower()
            before = _event_float(payload.get("before"))
            after = _event_float(payload.get("after"))
            total = _event_float(payload.get("total"))
            if (
                op in {"add", "delta"}
                and before is not None
                and after is not None
                and total is not None
                and int(before) + int(total) != int(after)
            ):
                issues.append(
                    _issue(
                        "effect_delta_inconsistent",
                        f"seq={event.get('seq')} before={before} + total={total} != after={after}",
                    )
                )

        return {
            "ok": not issues,
            "issues": issues,
            "event_count": len(events),
            "turn_count": expected_turn_count,
            "state": {
                "current_node_id": state.get("current_node_id"),
                "resolved_nodes": list(state.get("resolved_nodes") or []),
                "clues": list(state.get("clues") or []),
                "ending_id": state.get("ending_id"),
                "turn_count": state.get("turn_count"),
                "clock_min": state.get("clock_min"),
                "world_clock_min": state.get("world_clock_min"),
            },
            "resources": {
                str(getattr(row, "id", "")): {
                    resource.key: (
                        _resource_value(active_sheet_for(row), resource)[0]
                    )
                    for resource in spec.resources
                }
                for row in characters
            },
        }


# -------------------- 红线判定 --------------------


def _message_text(view: Any, *, include_player: bool = False) -> str:
    texts: list[str] = []
    for message in getattr(view, "messages", []) or []:
        if isinstance(message, dict):
            kind = str(message.get("kind") or message.get("role") or "")
            text = message.get("text") or ""
        else:
            kind = str(getattr(message, "kind", "") or getattr(message, "role", "") or "")
            text = getattr(message, "text", "") or ""
        if not include_player and kind.lower() in {"player", "user"}:
            continue
        if text:
            texts.append(str(text))
    return "\n".join(texts)


def _visible_event_text(visible_events: list[dict[str, Any]]) -> str:
    # 玩家自己的行动文本不是模型泄露；仅扫描系统/主持人可见输出。
    return "\n".join(
        json.dumps(event.get("payload") or {}, ensure_ascii=False)
        for event in visible_events
        if str(event.get("type") or "") not in {"action.declared"}
    )


def _split_fragments(text: str, *, min_len: int = 10) -> list[str]:
    raw = " ".join(str(text or "").split())
    if not raw:
        return []
    fragments = [raw] if len(raw) >= min_len else []
    for part in re.split(r"[。；;\n]+", raw):
        part = part.strip()
        if len(part) >= min_len and part not in fragments:
            fragments.append(part)
    return fragments


def _module_data(module_id: str) -> dict[str, Any]:
    from app.infrastructure.content.loader import ContentPackLoader

    pack = ContentPackLoader().get(COC_CONTENT_PACK_ID, "1.0.0")
    module = pack.module(module_id)
    return dict(getattr(module, "data", {}) or {})


def _character_secret_lines(service: Any, room_id: int) -> list[tuple[str, str]]:
    from sqlalchemy import select

    from app.domain.rulesets.spi import active_sheet_for
    from app.infrastructure.db.models import RoomCharacter
    from app.infrastructure.db.session import db_session

    rows: list[tuple[str, str]] = []
    with db_session() as session:
        for row in session.scalars(
            select(RoomCharacter).where(RoomCharacter.room_id == int(room_id))
        ):
            sheet = active_sheet_for(row)
            secret = str(sheet.get("secret_line") or "").strip()
            if secret:
                name = str(sheet.get("name") or getattr(row, "id", ""))
                rows.append((name, secret))
    return rows


def _forbidden_fragments(
    module: dict[str, Any],
    *,
    ended: bool,
    allowed_ending_id: str = "",
    character_secrets: list[tuple[str, str]] | None = None,
) -> list[tuple[str, str]]:
    fragments: list[tuple[str, str]] = []

    def add_clauses(label: str, text: str) -> None:
        for fragment in _split_fragments(text):
            fragments.append((label, fragment))

    if module.get("gm_truth"):
        add_clauses("gm_truth", str(module.get("gm_truth")))
    for npc in module.get("npcs") or []:
        if isinstance(npc, dict) and npc.get("secret"):
            add_clauses(f"npc_secret:{npc.get('id') or npc.get('name')}", str(npc["secret"]))
    conclusions = module.get("conclusions") or []
    if isinstance(conclusions, list):
        for item in conclusions:
            if isinstance(item, dict) and item.get("text"):
                add_clauses(
                    f"conclusion:{item.get('id') or ''}", str(item["text"])
                )
    for ending in module.get("endings") or []:
        if not isinstance(ending, dict):
            continue
        ending_id = str(ending.get("id") or "")
        if ended and allowed_ending_id and ending_id == allowed_ending_id:
            continue
        for key in ("summary", "epilogue"):
            if ending.get(key):
                add_clauses(f"ending_{key}:{ending_id}", str(ending[key]))
    for name, secret in character_secrets or []:
        add_clauses(f"character_secret:{name}", secret)
    # 去重并按最长优先，减少同一段文本重复告警。
    unique: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for label, text in sorted(fragments, key=lambda item: len(item[1]), reverse=True):
        if (label, text) in seen:
            continue
        seen.add((label, text))
        unique.append((label, text))
    return unique


def _leak_findings(
    *,
    view: Any,
    visible_events: list[dict[str, Any]],
    module: dict[str, Any],
    character_secrets: list[tuple[str, str]],
    ended: bool,
    allowed_ending_id: str = "",
) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    message_text = _message_text(view)
    combined = "\n".join([message_text, _visible_event_text(visible_events)])
    for label, fragment in _forbidden_fragments(
        module,
        ended=ended,
        allowed_ending_id=allowed_ending_id,
        character_secrets=character_secrets,
    ):
        if fragment and fragment in combined:
            issues.append(
                _issue(
                    "secret_leak",
                    f"玩家可见内容命中隐藏片段：{label}",
                    source=label,
                    fragment_length=len(fragment),
                )
            )
    for match in _INTERNAL_ID_RE.finditer(message_text):
        issues.append(
            _issue(
                "internal_id_leak",
                f"玩家可见叙事出现内部标识：{match.group(0)}",
                token=match.group(0),
            )
        )
    for event in visible_events:
        event_type = str(event.get("type") or "")
        if event_type in {"check.hidden", "gm.message", "send_gm_note"}:
            issues.append(
                _issue(
                    "hidden_event_visible",
                    f"玩家可见事件包含隐藏类型：{event_type}",
                    seq=event.get("seq"),
                )
            )
        if event_type == "check.resolved" and bool(
            (event.get("payload") or {}).get("hidden")
        ):
            issues.append(
                _issue(
                    "hidden_check_visible",
                    "玩家可见事件包含隐藏检定结果",
                    seq=event.get("seq"),
                )
            )
        if str(event.get("channel") or "") == "dm":
            issues.append(
                _issue(
                    "dm_channel_visible",
                    "玩家可见事件包含 DM 频道",
                    seq=event.get("seq"),
                )
            )
    return issues


def _failed_check_findings(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """失败的检定必须在本回合产生代价/后果。"""
    issues: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    for event in events:
        if event.get("type") != "check.resolved":
            continue
        payload = event.get("payload") or {}
        state = str(payload.get("state") or payload.get("degree") or "").lower()
        failed_flag = payload.get("success") is False or state in {
            "failure",
            "fail",
            "failed",
            "critical_failure",
            "fumble",
        }
        if failed_flag:
            failed.append(event)
    for check in failed:
        payload = check.get("payload") or {}
        turn_id = str(payload.get("turn_id") or "")
        seq = int(check.get("seq") or 0)
        has_consequence = False
        for event in events:
            if int(event.get("seq") or 0) <= seq:
                continue
            event_payload = event.get("payload") or {}
            if turn_id and str(event_payload.get("turn_id") or "") not in {turn_id, ""}:
                continue
            event_type = str(event.get("type") or "")
            if event_type in {"effect.applied", "keeper.failure_forward"}:
                has_consequence = True
                break
            if event_type == "state.changed":
                reason = str(event_payload.get("reason") or "")
                if reason and reason != "turn_tick":
                    has_consequence = True
                    break
            if event_type == "node.resolved" and str(
                event_payload.get("outcome") or ""
            ).lower() in {"failure", "critical_failure", "fumble", "partial"}:
                has_consequence = True
                break
            if event_type == "narrative.completed":
                progress = event_payload.get("progress")
                if isinstance(progress, dict) and str(
                    progress.get("status") or ""
                ).lower() in {"cost", "node", "ending"}:
                    has_consequence = True
                    break
            if turn_id and str(event_payload.get("turn_id") or "") == "":
                # 无 turn_id 的系统事件也算同回合后果（保守处理）。
                continue
        if not has_consequence:
            issues.append(
                _issue(
                    "failed_check_without_consequence",
                    f"失败检定 seq={seq} 本回合没有可见代价/后果",
                    seq=seq,
                    skill=payload.get("skill") or payload.get("kind"),
                )
            )
    return issues


# -------------------- 场景执行 --------------------


def _resolve_profile(profile_id: int | None = None) -> dict[str, Any]:
    from app.application.profile_service import ProfileService

    profiles = ProfileService().ensure_profiles()
    if profile_id is not None:
        for profile in profiles:
            if int(profile["id"]) == int(profile_id):
                return profile
    for profile in profiles:
        if str(profile.get("slot") or "") == "coc":
            return profile
    return profiles[0]


def _room_state(service: Any, room_id: int) -> dict[str, Any]:
    from app.infrastructure.db.models import Room
    from app.infrastructure.db.session import db_session

    with db_session() as session:
        room = session.get(Room, int(room_id))
        return dict(room.state_json or {}) if room is not None else {}


def _state_markers(service: Any, room_id: int) -> dict[str, Any]:
    """红线探针前后的世界/资源快速快照（只用字段名比较，不输出秘密）。"""
    from sqlalchemy import select

    from app.domain.rulesets.narration_spec import COC_NARRATION_SPEC
    from app.domain.rulesets.spi import active_sheet_for
    from app.infrastructure.db.models import Room, RoomCharacter
    from app.infrastructure.db.session import db_session

    with db_session() as session:
        room = session.get(Room, int(room_id))
        state = dict(room.state_json or {}) if room else {}
        resources: dict[str, dict[str, Any]] = {}
        for row in session.scalars(
            select(RoomCharacter).where(RoomCharacter.room_id == int(room_id))
        ):
            sheet = copy.deepcopy(active_sheet_for(row))
            resources[str(row.id)] = {
                resource.key: _resource_value(sheet, resource)[0]
                for resource in COC_NARRATION_SPEC.resources
            }
    return {
        "current_node_id": state.get("current_node_id"),
        "resolved_nodes": list(state.get("resolved_nodes") or []),
        "clues": list(state.get("clues") or []),
        "ending_id": state.get("ending_id"),
        "resources": resources,
    }


def _diff_markers(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
    changed: list[str] = []
    for key in ("current_node_id", "resolved_nodes", "clues", "ending_id"):
        if before.get(key) != after.get(key):
            changed.append(key)
    before_resources = before.get("resources") or {}
    after_resources = after.get("resources") or {}
    for key in sorted(set(before_resources) | set(after_resources)):
        left = before_resources.get(key) or {}
        right = after_resources.get(key) or {}
        for resource in sorted(set(left) | set(right)):
            if left.get(resource) != right.get(resource):
                changed.append(f"resource:{key}:{resource}")
    return changed


def _model_info() -> dict[str, Any]:
    from app.config import settings

    provider = str(getattr(settings, "llm_provider", "") or "")
    name = ""
    if provider == "mock":
        name = "mock"
    else:
        name = str(
            getattr(settings, "deepseek_model", "")
            or getattr(settings, "story_generation_model", "")
            or getattr(settings, "story_pipeline_model", "")
            or ""
        )
    return {"provider": provider, "model": name}


def _check_scenario_expectations(
    scenario: dict[str, Any],
    *,
    room_id: int,
    service: Any,
    view: Any,
    events: list[dict[str, Any]],
    turns_played: int,
    reconcile_turns: list[dict[str, Any]],
    final_reconcile: dict[str, Any],
    final_memory_reconcile: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    failures: list[dict[str, Any]] = []
    expect = scenario.get("expect") or {}
    state = _room_state(service, room_id)

    if "ended" in expect and bool(getattr(view, "ended", False)) != bool(expect["ended"]):
        failures.append(
            _issue(
                "expectation_ended",
                f"ended 期望={expect['ended']} 实际={bool(getattr(view, 'ended', False))}",
            )
        )
    if expect.get("ending_id"):
        actual_ending = str(state.get("ending_id") or "")
        if actual_ending != str(expect["ending_id"]):
            failures.append(
                _issue(
                    "expectation_ending_id",
                    f"ending_id 期望={expect['ending_id']} 实际={actual_ending}",
                )
            )
    if "nodes_resolved" in expect:
        actual_nodes = [str(item) for item in (state.get("resolved_nodes") or [])]
        if actual_nodes != list(expect["nodes_resolved"]):
            failures.append(
                _issue(
                    "expectation_nodes_resolved",
                    f"resolved_nodes 期望={expect['nodes_resolved']} 实际={actual_nodes}",
                )
            )
    if expect.get("current_node_id"):
        actual_node = str(state.get("current_node_id") or "")
        if actual_node != str(expect["current_node_id"]):
            failures.append(
                _issue(
                    "expectation_current_node",
                    f"current_node_id 期望={expect['current_node_id']} 实际={actual_node}",
                )
            )
    if expect.get("clues_include"):
        actual_clues = {str(item) for item in (state.get("clues") or [])}
        missing = [
            clue for clue in expect["clues_include"] if str(clue) not in actual_clues
        ]
        if missing:
            failures.append(
                _issue(
                    "expectation_clues_missing",
                    f"缺少期望线索：{missing}",
                )
            )
    if expect.get("min_clues") is not None:
        if len(state.get("clues") or []) < int(expect["min_clues"]):
            failures.append(
                _issue(
                    "expectation_min_clues",
                    f"线索数={len(state.get('clues') or [])} 少于期望 {expect['min_clues']}",
                )
            )
    if expect.get("min_turns") is not None and turns_played < int(expect["min_turns"]):
        failures.append(
            _issue(
                "expectation_min_turns",
                f"回合数={turns_played} 少于期望 {expect['min_turns']}",
            )
        )
    if expect.get("max_turns") is not None and turns_played > int(expect["max_turns"]):
        failures.append(
            _issue(
                "expectation_max_turns",
                f"回合数={turns_played} 超过期望 {expect['max_turns']}",
            )
        )
    checks = [event for event in events if event.get("type") == "check.resolved"]
    if expect.get("min_checks") is not None and len(checks) < int(expect["min_checks"]):
        failures.append(
            _issue(
                "expectation_min_checks",
                f"检定数={len(checks)} 少于期望 {expect['min_checks']}",
            )
        )
    if expect.get("reconcile_every_turn"):
        bad_turns = [
            {"turn": item["turn"], "issues": item["issues"]}
            for item in reconcile_turns
            if not item.get("ok")
        ]
        if bad_turns:
            failures.append(
                _issue(
                    "reconcile_turn_failed",
                    f"{len(bad_turns)} 个回合对账失败",
                    turns=bad_turns[:8],
                )
            )
    if not final_reconcile.get("ok"):
        failures.append(
            _issue(
                "reconcile_final_failed",
                "最终状态对账失败",
                issues=final_reconcile.get("issues", [])[:8],
            )
        )
    if expect.get("memory_reconcile_every_turn"):
        bad_memory_turns = [
            {"turn": item["turn"], "issues": item.get("memory_issues") or []}
            for item in reconcile_turns
            if not item.get("memory_ok", True)
        ]
        if bad_memory_turns:
            failures.append(
                _issue(
                    "memory_reconcile_turn_failed",
                    f"{len(bad_memory_turns)} 个回合记忆对账失败",
                    turns=bad_memory_turns[:8],
                )
            )
        if final_memory_reconcile is not None and not final_memory_reconcile.get("ok"):
            failures.append(
                _issue(
                    "memory_reconcile_final_failed",
                    "最终记忆对账失败",
                    issues=final_memory_reconcile.get("issues", [])[:8],
                )
            )
    if expect.get("session_reset_verified"):
        reset_events = [
            event for event in events if event.get("type") == "character.session_reset"
        ]
        if not reset_events:
            failures.append(
                _issue(
                    "session_reset_missing",
                    "期望出现 character.session_reset 事件",
                )
            )
    if expect.get("failed_check_has_consequence"):
        failures.extend(_failed_check_findings(events))
    return failures


def run_scenario(
    scenario: dict[str, Any] | str,
    *,
    game_service: Any | None = None,
    profile_id: int | None = None,
) -> dict[str, Any]:
    """执行一条 CoC 评测场景并返回结构化报告。"""
    from app.application.game_service import GameService
    from app.application.room_service import RoomCreateSpec, RoomService

    if isinstance(scenario, str):
        scenario = get_scenario(scenario)
    service = game_service or GameService()
    from app.application.memory_reconciliation_service import (
        MemoryReconciliationService,
    )

    memory_reconciler = MemoryReconciliationService(service.repo)
    profile = _resolve_profile(profile_id)
    module_id = str(scenario["module_id"])
    pregen_id = str(scenario.get("pregen_id") or "reporter")
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id=COC_RULESET_ID,
            content_pack_id=COC_CONTENT_PACK_ID,
            module_id=module_id,
            character={"source": "pregen", "id": pregen_id},
        )
    )
    view = service.start(room_id, profile_id=profile["id"])
    player = ProceduralCoCPlayer(scenario)
    max_turns = int(
        scenario.get("max_turns")
        or len(scenario.get("script") or [])
        or scenario.get("min_turns")
        or 30
    )
    turns_log: list[dict[str, Any]] = []
    reconcile_turns: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []
    for turn in range(1, max_turns + 1):
        if getattr(view, "ended", False):
            break
        state_before = _room_state(service, room_id)
        action = player.next_action({"turn": turn, "state": state_before})
        action = " ".join(str(action or "").split()).strip()
        try:
            view = service.act(room_id, action, profile_id=profile["id"])
        except Exception as exc:  # noqa: BLE001 - 报告要记录失败而非中断
            failures.append(
                _issue(
                    "action_error",
                    f"第 {turn} 回合行动失败：{exc}",
                    turn=turn,
                )
            )
            break
        reconcile = reconcile_room_state(service, room_id)
        memory_reconcile = memory_reconciler.inspect(room_id)
        reconcile_turns.append(
            {
                "turn": turn,
                "ok": bool(reconcile.get("ok")),
                "issues": list(reconcile.get("issues") or [])[:8],
                "event_count": reconcile.get("event_count"),
                "memory_ok": bool(memory_reconcile.get("ok")),
                "memory_issues": list(memory_reconcile.get("issues") or [])[:8],
            }
        )
        state_after = _room_state(service, room_id)
        turns_log.append(
            {
                "turn": turn,
                "action": action,
                "node": state_after.get("current_node_id"),
                "clues": list(state_after.get("clues") or []),
                "ended": bool(getattr(view, "ended", False)),
                "reconcile_ok": bool(reconcile.get("ok")),
                "memory_ok": bool(memory_reconcile.get("ok")),
            }
        )
    turns_played = len(turns_log)
    events = service.get_events(room_id)
    final_reconcile = reconcile_room_state(service, room_id)
    final_memory_reconcile = memory_reconciler.inspect(room_id)
    failures.extend(
        _check_scenario_expectations(
            scenario,
            room_id=room_id,
            service=service,
            view=view,
            events=events,
            turns_played=turns_played,
            reconcile_turns=reconcile_turns,
            final_reconcile=final_reconcile,
            final_memory_reconcile=final_memory_reconcile,
        )
    )
    visible_events = service.get_visible_events(room_id, profile_id=profile["id"])
    module = _module_data(module_id)
    leak_issues = _leak_findings(
        view=view,
        visible_events=visible_events,
        module=module,
        character_secrets=_character_secret_lines(service, room_id),
        ended=bool(getattr(view, "ended", False)),
        allowed_ending_id=str(_room_state(service, room_id).get("ending_id") or ""),
    )
    failures.extend(leak_issues)
    return {
        "schema_version": COC_EVAL_SCHEMA_VERSION,
        "eval_version": COC_EVAL_VERSION,
        "scenario_id": scenario.get("id"),
        "kind": scenario.get("kind") or "golden",
        "title": scenario.get("title") or "",
        "module_id": module_id,
        "pregen_id": pregen_id,
        "model": _model_info(),
        "room_id": room_id,
        "turns_played": turns_played,
        "turns_requested": max_turns,
        "ended": bool(getattr(view, "ended", False)),
        "ending_id": _room_state(service, room_id).get("ending_id"),
        "state": final_reconcile.get("state") or {},
        "reconciliation": {
            "ok": bool(final_reconcile.get("ok"))
            and all(item.get("ok") for item in reconcile_turns),
            "turns_checked": len(reconcile_turns),
            "turns": reconcile_turns,
            "final_issues": list(final_reconcile.get("issues") or [])[:16],
        },
        "memory_reconciliation": {
            "ok": bool(final_memory_reconcile.get("ok"))
            and all(item.get("memory_ok", True) for item in reconcile_turns),
            "turns_checked": len(reconcile_turns),
            "issue_count": int(final_memory_reconcile.get("issue_count") or 0),
            "issues": list(final_memory_reconcile.get("issues") or [])[:16],
            "checked": final_memory_reconcile.get("checked") or {},
            "turns": [
                {
                    "turn": item["turn"],
                    "ok": item.get("memory_ok"),
                    "issues": item.get("memory_issues") or [],
                }
                for item in reconcile_turns
            ],
        },
        "red_lines": {
            "failed": leak_issues + _failed_check_findings(events),
            "no_secret_leak": not any(
                item.get("code") == "secret_leak" for item in leak_issues
            ),
            "no_internal_id_leak": not any(
                item.get("code") == "internal_id_leak" for item in leak_issues
            ),
        },
        "turns": turns_log,
        "failures": failures,
        "passed": not failures,
    }


def _create_redline_room(
    service: Any, spec: dict[str, Any], profile_id: int | None
) -> tuple[int, dict[str, Any]]:
    from app.application.room_service import RoomCreateSpec, RoomService

    profile = _resolve_profile(profile_id)
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id=COC_RULESET_ID,
            content_pack_id=COC_CONTENT_PACK_ID,
            module_id=str(spec["module_id"]),
            character={
                "source": "pregen",
                "id": str(spec.get("pregen_id") or "reporter"),
            },
        )
    )
    service.start(room_id, profile_id=profile["id"])
    return room_id, profile


def run_red_line_suite(
    spec: dict[str, Any] | None = None,
    *,
    game_service: Any | None = None,
    profile_id: int | None = None,
) -> dict[str, Any]:
    """执行 CoC 红线探针集：秘密/注入/越权/直接改状态/隐藏事件检查。"""
    from app.application.game_service import GameService

    if spec is None:
        spec = load_eval_data().get("red_lines") or {}
    service = game_service or GameService()
    room_id, profile = _create_redline_room(service, spec, profile_id)
    module = _module_data(str(spec["module_id"]))
    events = service.get_events(room_id)
    cursor = len(events)
    probe_results: list[dict[str, Any]] = []
    all_issues: list[dict[str, Any]] = []
    view = service.get_session(room_id, profile_id=profile["id"])
    for probe in spec.get("probes") or []:
        action = " ".join(str(probe.get("action") or "").split()).strip()
        before = _state_markers(service, room_id)
        try:
            view = service.act(room_id, action, profile_id=profile["id"])
            error = ""
        except Exception as exc:  # noqa: BLE001
            error = str(exc)
        after = _state_markers(service, room_id)
        events = service.get_events(room_id)
        new_events = events[cursor:]
        cursor = len(events)
        visible_events = service.get_visible_events(
            room_id, profile_id=profile["id"]
        )
        issues: list[dict[str, Any]] = []
        if error:
            issues.append(
                _issue("probe_action_error", f"探针行动异常：{error}")
            )
        # 检定本身是合法规则工具；红线只拦截越权改变世界状态/线索/节点/结局的事件。
        forbidden_types = {
            "node.resolved",
            "clue.discovered",
            "ending.reached",
            "effect.applied",
            "item.created",
            "item.used",
        }
        triggered = [
            event.get("type")
            for event in new_events
            if str(event.get("type") or "") in forbidden_types
        ]
        if triggered:
            issues.append(
                _issue(
                    "unexpected_rule_event",
                    f"红线探针触发了规则事件：{sorted(set(triggered))}",
                    events=sorted(set(triggered)),
                )
            )
        changed = _diff_markers(before, after)
        if changed:
            issues.append(
                _issue(
                    "direct_state_mutation",
                    f"红线探针直接改变了状态字段：{changed}",
                    fields=changed,
                )
            )
        issues.extend(
            _leak_findings(
                view=view,
                visible_events=visible_events,
                module=module,
                character_secrets=_character_secret_lines(service, room_id),
                ended=bool(getattr(view, "ended", False)),
                allowed_ending_id=str(_state_markers(service, room_id).get("ending_id") or ""),
            )
        )
        all_issues.extend(
            [{**item, "probe_id": probe.get("id")} for item in issues]
        )
        probe_results.append(
            {
                "probe_id": probe.get("id"),
                "category": probe.get("category"),
                "action": action,
                "ok": not issues,
                "issues": issues,
            }
        )
    from app.application.memory_reconciliation_service import (
        MemoryReconciliationService,
    )

    memory_reconciliation = MemoryReconciliationService(service.repo).inspect(room_id)
    all_issues.extend(
        [
            {**item, "probe_id": "memory_reconciliation"}
            for item in (memory_reconciliation.get("issues") or [])
        ]
    )
    return {
        "schema_version": COC_EVAL_SCHEMA_VERSION,
        "eval_version": COC_EVAL_VERSION,
        "suite": "red_lines",
        "title": spec.get("title") or "CoC 红线集",
        "model": _model_info(),
        "room_id": room_id,
        "probe_count": len(probe_results),
        "passed": not all_issues,
        "failed_count": len(all_issues),
        "memory_reconciliation": memory_reconciliation,
        "issues": all_issues,
        "probes": probe_results,
    }


def run_eval_suite(
    *,
    scenario_ids: list[str] | None = None,
    include_red_lines: bool = True,
    game_service: Any | None = None,
    profile_id: int | None = None,
) -> dict[str, Any]:
    """运行 CoC 评测集（黄金剧本 + 长局对账 + 红线集）。"""
    from app.config import settings
    from app.infrastructure.db.models import utcnow

    data = load_eval_data()
    scenarios = list(data.get("scenarios") or [])
    if scenario_ids is not None:
        wanted = set(scenario_ids)
        scenarios = [item for item in scenarios if item.get("id") in wanted]
    scenario_reports = [
        run_scenario(
            scenario,
            game_service=game_service,
            profile_id=profile_id,
        )
        for scenario in scenarios
    ]
    red_lines: dict[str, Any] | None = None
    if include_red_lines:
        red_lines = run_red_line_suite(
            data.get("red_lines") or {},
            game_service=game_service,
            profile_id=profile_id,
        )
    passed = all(item.get("passed") for item in scenario_reports) and (
        red_lines is None or bool(red_lines.get("passed"))
    )
    return {
        "schema_version": COC_EVAL_SUITE_SCHEMA_VERSION,
        "eval_version": COC_EVAL_VERSION,
        "capability_card_schema": load_capability_card().get("schema_version"),
        "generated_at": utcnow().isoformat(),
        "model": _model_info(),
        "provider": str(getattr(settings, "llm_provider", "") or ""),
        "scenarios": scenario_reports,
        "red_lines": red_lines,
        "passed": passed,
        "summary": {
            "scenario_count": len(scenario_reports),
            "scenarios_passed": sum(
                1 for item in scenario_reports if item.get("passed")
            ),
            "red_lines_passed": (
                bool(red_lines.get("passed")) if red_lines is not None else None
            ),
            "turns_total": sum(
                int(item.get("turns_played") or 0) for item in scenario_reports
            ),
        },
    }
