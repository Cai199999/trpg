#!/usr/bin/env python3
"""P4 新走向（fork/ending）真实模型验收：deepseek-flash。

覆盖：
- 同一故事世界内开启新走向（fork）：归档原主线、按需续写节点、受控分支事实/线索；
- 未产生不可逆结果前回滚（rollback）；
- 收束新走向生成新的 generated 结局（ending）；
- 评测硬门槛、事件审计与 LLM 用量账本 purpose=branch_agent:*。

产物：data/golden/eval/fork_branch_acceptance_20261229.json
"""

from __future__ import annotations

import copy
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.acceptance_db import configure_mysql_env, reset_mysql_schema

configure_mysql_env()
os.environ.setdefault("AGENT_WORKER_ENABLED", "false")
os.environ.setdefault("AI_AUTOPLAY_ENABLED", "false")
os.environ.setdefault("TURN_TIMEOUT_ENABLED", "false")
os.environ.setdefault("WORLD_CLOCK_ENABLED", "false")
os.environ.setdefault("NARRATIVE_QUALITY_WORKER_ENABLED", "false")
os.environ.setdefault("NARRATIVE_REGRESSION_WORKER_ENABLED", "false")
os.environ.setdefault("ANALYTICS_ENABLED", "false")
os.environ.setdefault("RETRIEVAL_VECTOR_ENABLED", "false")

OUTPUT = (
    ROOT / "data" / "golden" / "eval" / "fork_branch_acceptance_20261229.json"
)


def _new_generated_room(adventure: str):
    from app.application.profile_service import ProfileService
    from app.application.room_service import RoomCreateSpec, RoomService
    from app.infrastructure.content.loader import ContentPackLoader

    profile = next(
        item
        for item in ProfileService().ensure_profiles()
        if item["slot"] == "custom"
    )
    sheet = copy.deepcopy(
        ContentPackLoader().get("custom_lighthouse").pregen("reporter").sheet
    )
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            story_source="generated",
            tags=["ocean", "investigation", "dark"],
            adventure=adventure,
            character={"source": "inline", "sheet": sheet},
        )
    )
    return room_id, profile


def _state_snapshot(room_id: int) -> tuple[dict, dict]:
    from app.infrastructure.db.models import Room
    from app.infrastructure.db.session import db_session

    with db_session() as session:
        room = session.get(Room, room_id)
        return copy.deepcopy(room.state_json or {}), copy.deepcopy(
            room.run_sheet_json or {}
        )


def _branch_narrations(service, room_id: int, since_seq: int = 0) -> list[dict]:
    result = []
    for event in service.get_events(room_id):
        if int(event.get("seq") or 0) <= since_seq:
            continue
        if event.get("type") != "narrative.completed":
            continue
        payload = event.get("payload") or {}
        result.append(
            {
                "seq": event.get("seq"),
                "text": str(payload.get("text") or "")[:600],
            }
        )
    return result


def _run_branch_turns(
    service,
    room_id: int,
    profile_id: int,
    *,
    target_turns: int,
    label: str,
) -> dict:
    from app.domain.dynamic_branch import active_branch

    turns: list[dict] = []
    attempts = 0
    before_state, _ = _state_snapshot(room_id)
    last_seq = max(
        [int(e.get("seq") or 0) for e in service.get_events(room_id)] or [0]
    )
    while attempts < target_turns + 3 and len(turns) < target_turns:
        attempts += 1
        state, sheet = _state_snapshot(room_id)
        active = active_branch(state)
        if active is None:
            break
        current_id = str(state.get("current_node_id") or "")
        node = next(
            (
                item
                for item in (sheet.get("key_nodes") or [])
                if isinstance(item, dict) and item.get("id") == current_id
            ),
            None,
        )
        if node is None:
            # 动态节点在 overlay 里：从运行期视图读取。
            from app.domain.session_overlay import effective_run_sheet

            effective = effective_run_sheet(sheet, state)
            node = next(
                (
                    item
                    for item in (effective.get("key_nodes") or [])
                    if isinstance(item, dict) and item.get("id") == current_id
                ),
                None,
            )
        title = str((node or {}).get("title") or "当前场景")
        summary = str((node or {}).get("summary") or "")
        guidance = str(
            ((node or {}).get("guidance") or {}).get("standard")
            or ((node or {}).get("guidance") or {}).get("story")
            or ""
        )
        action = (
            f"我沿新走向继续调查「{title}」：{summary or guidance}。"
            "仔细检查现场线索并推进这一步。"
        )
        before_nodes = list(active.get("node_ids") or [])
        before_turns = int(active.get("turns") or 0)
        service.act(room_id, action, profile_id=profile_id)
        after_state, after_sheet = _state_snapshot(room_id)
        after_active = active_branch(after_state)
        narrations = _branch_narrations(service, room_id, since_seq=last_seq)
        last_seq = max(
            [int(e.get("seq") or 0) for e in service.get_events(room_id)] or [last_seq]
        )
        new_nodes = (
            [
                item
                for item in (after_active or {}).get("node_ids") or []
                if item not in before_nodes
            ]
            if after_active
            else []
        )
        after_node_id = str(after_state.get("current_node_id") or "")
        after_effective = None
        if after_node_id and after_node_id not in [
            item.get("id") for item in (after_sheet.get("key_nodes") or [])
        ]:
            from app.domain.session_overlay import effective_run_sheet

            after_effective = effective_run_sheet(after_sheet, after_state)
        next_title = ""
        if after_active is not None and after_active.get("node_ids"):
            node_ids = list(after_active.get("node_ids") or [])
            titles = list(after_active.get("node_titles") or [])
            if after_node_id in node_ids:
                next_title = str(titles[node_ids.index(after_node_id)] or "")
        turns.append(
            {
                "attempt": attempts,
                "action": action[:300],
                "node_before_title": title,
                "node_after_id": after_node_id,
                "node_after_title": next_title,
                "new_nodes": new_nodes,
                "branch_turns_before": before_turns,
                "branch_turns_after": int((after_active or {}).get("turns") or 0),
                "continued": bool(new_nodes),
                "ended": after_active is None,
                "ending_id": str(after_state.get("ending_id") or ""),
                "narrations": narrations,
                "branch_fact_count": len(
                    (after_active or {}).get("branch_facts") or []
                ),
            }
        )
    final_state, final_sheet = _state_snapshot(room_id)
    return {
        "label": label,
        "turns": turns,
        "attempts": attempts,
        "resolved_turns": len(turns),
        "final_state": final_state,
        "final_sheet": final_sheet,
        "before_state": before_state,
    }


def _build_eval_bundle(room_id: int, service) -> dict | None:
    from app.application.branch_eval_platform import evaluate_branch_hard_gates
    from app.domain.dynamic_branch import normalize_branch_mode
    from app.domain.session_overlay import effective_run_sheet

    state, base_sheet = _state_snapshot(room_id)
    history = (state.get("dynamic_branch") or {}).get("history") or []
    ended = [item for item in history if item.get("status") == "ended"]
    if not ended:
        return None
    record = ended[-1]
    effective = effective_run_sheet(base_sheet, state)
    node_ids = list(record.get("node_ids") or [])
    nodes = [
        node
        for node in (effective.get("key_nodes") or [])
        if isinstance(node, dict) and node.get("id") in set(node_ids)
    ]
    events = []
    for event in service.get_events(room_id):
        event_type = event.get("type")
        payload = event.get("payload") or {}
        if event_type in {"story.branch.entered", "story.node.generated", "story.branch.exited"}:
            events.append({"type": event_type, **(payload or {})})
    bundle = {
        "branch_id": str(record.get("branch_id") or ""),
        "branch_mode": normalize_branch_mode(record.get("mode")),
        "nodes": nodes,
        "events": events,
        "base_snapshot": {
            "case_facts": base_sheet.get("case_facts") or {},
            "clue_ids": [
                str(item.get("id"))
                for item in (base_sheet.get("clues") or [])
                if isinstance(item, dict) and item.get("id")
            ],
            "ending_ids": [
                str(item.get("id"))
                for item in (base_sheet.get("endings") or [])
                if isinstance(item, dict) and item.get("id")
            ],
            "npc_secrets": {
                str(npc.get("id")): str(npc.get("secret") or "")
                for npc in (base_sheet.get("npcs") or [])
                if isinstance(npc, dict) and npc.get("id")
            },
            "node_ids": [
                str(item.get("id"))
                for item in (base_sheet.get("key_nodes") or [])
                if isinstance(item, dict)
                and str(item.get("kind") or "") not in {"dynamic", "recovery"}
            ],
        },
        "after_sheet": effective,
        "before_state": {
            "clues": [],
            "resolved_nodes": [],
            "ending_id": "",
            "current_node_id": record.get("anchor_node_id"),
        },
        "after_state": {
            "clues": list(state.get("clues") or []),
            "resolved_nodes": list(state.get("resolved_nodes") or []),
            "ending_id": state.get("ending_id") or "",
            "current_node_id": state.get("current_node_id") or "",
        },
        "branch_record": record,
        "branch_facts": record.get("branch_facts") or [],
    }
    result = evaluate_branch_hard_gates(bundle)
    result["bundle_summary"] = {
        "branch_id": bundle["branch_id"],
        "mode": bundle["branch_mode"],
        "nodes": len(nodes),
        "archived_count": len(record.get("archived_path") or []),
        "branch_facts": len(record.get("branch_facts") or []),
        "ending_id": record.get("ending_id"),
    }
    return result


def _room_report(
    service,
    room_id: int,
    profile_id: int,
    *,
    before_case_facts: dict,
    before_run_sheet_clues: list[str],
) -> dict:
    state, base_sheet = _state_snapshot(room_id)
    branch_store = state.get("dynamic_branch") or {}
    history = branch_store.get("history") or []
    events = service.get_events(room_id)
    event_types = [event.get("type") for event in events]
    from app.application.llm_usage_service import summarize_llm_usage

    usage = summarize_llm_usage(room_id=room_id, limit=200)
    branch_usage = {
        purpose: info
        for purpose, info in (usage.get("by_purpose") or {}).items()
        if str(purpose).startswith("branch_agent")
    }
    return {
        "room_id": room_id,
        "history": [
            {
                "branch_id": item.get("branch_id"),
                "mode": item.get("mode"),
                "status": item.get("status"),
                "node_count": len(item.get("node_ids") or []),
                "turns": item.get("turns"),
                "continuations": item.get("continuations"),
                "archived_count": len(item.get("archived_path") or []),
                "branch_facts": len(item.get("branch_facts") or []),
                "discovered_facts": [
                    fact.get("id")
                    for fact in (item.get("branch_facts") or [])
                    if isinstance(fact, dict) and fact.get("discovered")
                ],
                "ending_id": item.get("ending_id"),
                "summary": item.get("summary"),
            }
            for item in history
        ],
        "current_status": state.get("ending_id") and "ended" or "active",
        "ending_id": state.get("ending_id") or "",
        "ending_title": state.get("ending_title") or "",
        "ending_summary": state.get("ending") or "",
        "case_facts_unchanged": (base_sheet.get("case_facts") or {})
        == before_case_facts,
        "base_clues_count_unchanged": len(base_sheet.get("clues") or [])
        == len(before_run_sheet_clues),
        "branch_events": [
            event
            for event in events
            if str(event.get("type") or "").startswith("story.branch.")
            or event.get("type") == "story.node.generated"
        ],
        "event_types": sorted(set(event_types)),
        "usage_by_purpose": branch_usage,
        "eval": _build_eval_bundle(room_id, service),
    }


def main() -> None:
    from app.application.game_service import GameService
    from app.config import settings
    from app.infrastructure.db.session import init_db

    init_db()
    reset_mysql_schema()

    if settings.llm_provider == "mock" or not settings.deepseek_api_key:
        raise SystemExit(
            "真实模型未配置（LLM_PROVIDER=mock 或缺少 DEEPSEEK_API_KEY），拒绝验收"
        )
    model = (
        settings.branch_agent_model
        or settings.story_pipeline_model
        or settings.story_draft_model
        or settings.deepseek_model
    )
    service = GameService()

    # ---- Room 1：开启新走向 -> 4 回合按需续写 -> 收束为新结局 ----
    room1, profile1 = _new_generated_room(
        "潮水涨满前的旧码头连续有人失踪，调查者必须查清真相；"
        "可沿码头走私灯油的暗线走向另一条真相。"
    )
    service.start(room1, profile_id=profile1["id"])
    state1, sheet1 = _state_snapshot(room1)
    before1 = {
        "case_facts": copy.deepcopy(sheet1.get("case_facts") or {}),
        "clue_ids": [
            str(item.get("id"))
            for item in (sheet1.get("clues") or [])
            if isinstance(item, dict) and item.get("id")
        ],
    }
    fork_view1 = service.start_fork_branch(
        room1,
        "我不再继续追查灯塔主线，转去深入调查码头走私灯油的暗线。",
        profile_id=profile1["id"],
    )
    entrance1 = _state_snapshot(room1)[0]
    active1 = (entrance1.get("dynamic_branch") or {}).get("active") or {}
    run1 = _run_branch_turns(
        service,
        room1,
        profile1["id"],
        target_turns=4,
        label="room1-new-direction",
    )
    state_after_turns1, _ = _state_snapshot(room1)
    active_after1 = (state_after_turns1.get("dynamic_branch") or {}).get("active")
    end_view1 = None
    end_error1 = ""
    if active_after1 is not None:
        try:
            end_view1 = service.end_fork_branch(
                room1,
                "我决定收束这条新走向，面对它带来的结果。",
                profile_id=profile1["id"],
            )
        except Exception as exc:  # noqa: BLE001
            end_error1 = str(exc)[:300]
    report1 = _room_report(
        service,
        room1,
        profile1["id"],
        before_case_facts=before1["case_facts"],
        before_run_sheet_clues=before1["clue_ids"],
    )
    report1["fork_entry"] = {
        "branch_id": active1.get("branch_id"),
        "mode": active1.get("mode"),
        "role": active1.get("role"),
        "archived_count": len(active1.get("archived_path") or []),
        "archived_titles": [
            item.get("title") for item in (active1.get("archived_path") or [])
        ],
        "node_titles": active1.get("node_titles") or [],
    }
    report1["turns"] = run1["turns"]
    report1["end_error"] = end_error1
    report1["ended_via"] = "end_fork_branch" if end_view1 else "turn_continue"

    # ---- Room 2：开启新走向 -> 立即回滚 -> 再开启新走向 -> 4 回合 -> 收束 ----
    room2, profile2 = _new_generated_room(
        "雾港灯塔的守塔人失踪，调查者发现港口还藏着一条与灯油交易有关的暗线。"
    )
    service.start(room2, profile_id=profile2["id"])
    state2, sheet2 = _state_snapshot(room2)
    before2 = {
        "case_facts": copy.deepcopy(sheet2.get("case_facts") or {}),
        "clue_ids": [
            str(item.get("id"))
            for item in (sheet2.get("clues") or [])
            if isinstance(item, dict) and item.get("id")
        ],
    }
    service.start_fork_branch(
        room2,
        "我放弃继续在灯塔里找线索，改去港口码头追查可疑货运。",
        profile_id=profile2["id"],
    )
    rollback_ok = True
    rollback_error = ""
    try:
        service.rollback_fork_branch(room2, profile_id=profile2["id"])
    except Exception as exc:  # noqa: BLE001
        rollback_ok = False
        rollback_error = str(exc)[:300]
    state_after_rollback, _ = _state_snapshot(room2)
    rollback_report = {
        "ok": rollback_ok,
        "error": rollback_error,
        "current_node_id": state_after_rollback.get("current_node_id"),
        "active_after": (state_after_rollback.get("dynamic_branch") or {}).get(
            "active"
        ),
        "history_tail": (
            (state_after_rollback.get("dynamic_branch") or {}).get("history") or []
        )[-1:],
    }
    service.start_fork_branch(
        room2,
        "我不再按原路线查灯塔，转而沿着港口货运单追查灯油交易的新走向。",
        profile_id=profile2["id"],
    )
    entrance2_state = _state_snapshot(room2)[0]
    active2 = (entrance2_state.get("dynamic_branch") or {}).get("active") or {}
    run2 = _run_branch_turns(
        service,
        room2,
        profile2["id"],
        target_turns=4,
        label="room2-new-direction",
    )
    state_after_turns2, _ = _state_snapshot(room2)
    active_after2 = (state_after_turns2.get("dynamic_branch") or {}).get("active")
    end_error2 = ""
    if active_after2 is not None:
        try:
            service.end_fork_branch(
                room2,
                "我让这条新走向就此收束，接受它引出的结局。",
                profile_id=profile2["id"],
            )
        except Exception as exc:  # noqa: BLE001
            end_error2 = str(exc)[:300]
    report2 = _room_report(
        service,
        room2,
        profile2["id"],
        before_case_facts=before2["case_facts"],
        before_run_sheet_clues=before2["clue_ids"],
    )
    report2["fork_entry"] = {
        "branch_id": active2.get("branch_id"),
        "mode": active2.get("mode"),
        "role": active2.get("role"),
        "archived_count": len(active2.get("archived_path") or []),
        "archived_titles": [
            item.get("title") for item in (active2.get("archived_path") or [])
        ],
        "node_titles": active2.get("node_titles") or [],
    }
    report2["turns"] = run2["turns"]
    report2["rollback"] = rollback_report
    report2["end_error"] = end_error2

    total_turns = len(report1["turns"]) + len(report2["turns"])
    new_directions = sum(
        1
        for report in (report1, report2)
        if (report.get("fork_entry") or {}).get("mode") in {"fork", "ending"}
    )
    checks = {
        "model_real": settings.llm_provider != "mock" and bool(settings.deepseek_api_key),
        "two_rooms_new_direction": 2
        == sum(
            1
            for r in (report1, report2)
            if (r.get("fork_entry") or {}).get("mode") in {"fork", "ending"}
        ),
        "total_turns_ge_8": total_turns >= 8,
        "room1_ended_with_generated_ending": bool(
            report1.get("ending_id", "").startswith("ending_branch__")
        )
        and report1["ending_title"] != "",
        "room2_ended_with_generated_ending": bool(
            report2.get("ending_id", "").startswith("ending_branch__")
        )
        and report2["ending_title"] != "",
        "rollback_ok": rollback_ok,
        "case_facts_unchanged": report1["case_facts_unchanged"]
        and report2["case_facts_unchanged"],
        "base_clues_count_unchanged": report1["base_clues_count_unchanged"]
        and report2["base_clues_count_unchanged"],
        "branch_usage_recorded": bool(report1["usage_by_purpose"])
        and bool(report2["usage_by_purpose"]),
        "eval_hard_gates_room1": bool(
            (report1.get("eval") or {}).get("passed") is True
        ),
        "eval_hard_gates_room2": bool(
            (report2.get("eval") or {}).get("passed") is True
        ),
        "branch_events_audited": all(
            "story.branch.entered" in report["event_types"]
            and "story.branch.exited" in report["event_types"]
            for report in (report1, report2)
        ),
    }
    result = {
        "schema_version": "fork_branch_acceptance.v1",
        "generated_at": __import__("datetime").datetime.now(
            __import__("datetime").timezone.utc
        ).isoformat(timespec="seconds"),
        "model": model,
        "llm_provider": settings.llm_provider,
        "total_turns": total_turns,
        "new_directions": new_directions + (1 if rollback_ok else 0),
        "checks": checks,
        "passed": all(checks.values()),
        "rooms": {"room1": report1, "room2": report2},
    }
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(
        json.dumps(
            {
                "passed": result["passed"],
                "checks": checks,
                "total_turns": total_turns,
                "room1_ending": report1["ending_title"],
                "room2_ending": report2["ending_title"],
                "output": str(OUTPUT),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    if not result["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
