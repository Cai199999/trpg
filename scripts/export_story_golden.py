"""把一局真实对局导出为故事黄金集。

用法：
    python scripts/export_story_golden.py --room-id 104 \
        --database-url mysql+pymysql://user:pass@127.0.0.1:3306/trpg_coc \
        --out data/golden/stories/the_sleepless_castle_room104.json

黄金集保留完整事件流（含 DM 事件），并派生：
- 玩家行动 / GM 叙事 / 检定 / AI 发言 / 节点推进 / 道具 / 结局；
- 节奏与稳定性指标（行动数、每行动检定数、每叙事 AI 发言数等）；
- 供回归使用的 expectations，而不是只保存一份不可比较的日志。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="导出故事黄金集")
    parser.add_argument("--room-id", type=int, required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument(
        "--database-url",
        default="",
        help="默认使用当前 DATABASE_URL；可显式指定 MySQL 连接串",
    )
    parser.add_argument("--note", default="", help="人工备注")
    return parser.parse_args()


def _payload(event: dict[str, Any]) -> dict[str, Any]:
    payload = event.get("payload")
    return payload if isinstance(payload, dict) else {}


def _visible_tool_errors(events: list[dict[str, Any]]) -> int:
    total = 0
    for event in events:
        if event.get("type") != "system.message":
            continue
        text = str(_payload(event).get("text") or "")
        if (
            "工具 " in text
            and "失败" in text
            and event.get("visibility")
            in {
                "table",
                "public",
            }
        ):
            total += 1
    return total


def _turns(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """按 action.declared 的 turn_id 把事件分组成回合。"""
    turns: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for event in events:
        if event.get("type") == "action.declared":
            current = {
                "turn_id": str(_payload(event).get("turn_id") or ""),
                "action": str(_payload(event).get("text") or ""),
                "author_name": str(_payload(event).get("author_name") or ""),
                "events": [event],
            }
            turns.append(current)
        elif current is not None:
            current["events"].append(event)
    for index, turn in enumerate(turns):
        turn["index"] = index
        turn["narration"] = [
            str(_payload(event).get("text") or "")
            for event in turn["events"]
            if event.get("type") == "narrative.completed"
        ]
        turn["checks"] = [
            _payload(event)
            for event in turn["events"]
            if event.get("type") in {"check.resolved", "check.hidden"}
        ]
        turn["ai_chat"] = [
            _payload(event)
            for event in turn["events"]
            if event.get("type") == "room.chat" and _payload(event).get("ai") is True
        ]
        turn["node_events"] = [
            _payload(event)
            for event in turn["events"]
            if event.get("type") in {"node.beat", "node.resolved"}
        ]
        turn["items"] = [
            _payload(event)
            for event in turn["events"]
            if event.get("type") in {"item.created", "item.used", "item.expired"}
        ]
    return turns


def _ai_messages_per_narrative(events: list[dict[str, Any]]) -> list[int]:
    counts: list[int] = []
    current = 0
    for event in events:
        if event.get("type") == "narrative.completed":
            if current:
                counts.append(current)
            current = 0
        elif event.get("type") == "room.chat" and _payload(event).get("ai") is True:
            current += 1
    if current:
        counts.append(current)
    return counts


def action_budget_for_minutes(target_min: Any) -> int:
    """按时长目标给出行动数质量提示阈值：30 分钟短局、45 分钟中局、60 分钟长局。"""
    try:
        minutes = int(target_min or 30)
    except (TypeError, ValueError):
        minutes = 30
    if minutes <= 30:
        return 15
    if minutes <= 45:
        return 35
    return 50


def build_golden(room: Any, events: list[dict[str, Any]], run_sheet: dict) -> dict:
    counts = Counter(str(event.get("type") or "") for event in events)
    turns = _turns(events)
    node_path = [
        {
            "node_id": _payload(event).get("node_id"),
            "next": _payload(event).get("next"),
            "outcome": _payload(event).get("outcome"),
            "ending_id": _payload(event).get("ending_id"),
        }
        for event in events
        if event.get("type") == "node.resolved"
    ]
    checks_per_turn = [len(turn["checks"]) for turn in turns]
    ai_per_narrative = _ai_messages_per_narrative(events)
    state = dict(getattr(room, "state_json", None) or {})
    ending_event = next(
        (
            _payload(event)
            for event in reversed(events)
            if event.get("type") == "ending.reached"
        ),
        {},
    )
    node_ids = [
        str(node.get("id"))
        for node in (run_sheet.get("key_nodes") or [])
        if isinstance(node, dict) and node.get("id")
    ]
    resolved = {str(item) for item in (state.get("resolved_nodes") or [])}
    unresolved = [node_id for node_id in node_ids if node_id not in resolved]
    actions = len(turns)
    target_min = getattr(room, "time_target_min", None)
    if target_min is None:
        target_min = (run_sheet.get("duration") or {}).get("target_min")
    action_budget = action_budget_for_minutes(target_min)
    quality_flags: list[str] = []
    if actions > action_budget:
        quality_flags.append(
            f"行动数偏多：{actions} 次（目标 {target_min or 30} 分钟，上限 {action_budget}）"
        )
    if unresolved and len(unresolved) < len(node_ids):
        quality_flags.append(f"存在未解决节点：{', '.join(unresolved)}")
    if checks_per_turn and max(checks_per_turn) > 1:
        quality_flags.append(f"存在一回合多次检定：最多 {max(checks_per_turn)} 次")
    if ai_per_narrative and max(ai_per_narrative) > 1:
        quality_flags.append(f"存在一回合多个 AI 发言：最多 {max(ai_per_narrative)} 条")
    if ending_event.get("ending_id", "").endswith("_cost"):
        quality_flags.append("使用默认结局 ending_cost")
    return {
        "schema_version": "story_golden.v1",
        "source": {
            "room_id": room.id,
            "code": room.code,
            "title": room.title,
            "module_id": room.module_id,
            "content_pack_id": room.content_pack_id,
            "ruleset_id": room.ruleset_id,
            "status": room.status,
            "started_at": str(room.started_at or ""),
            "ended_at": str(room.ended_at or ""),
        },
        "observed": {
            "actions": actions,
            "event_counts": dict(sorted(counts.items())),
            "public_checks": counts.get("check.resolved", 0),
            "hidden_checks": counts.get("check.hidden", 0),
            "checks_per_turn": checks_per_turn,
            "ai_messages_per_narrative": ai_per_narrative,
            "ai_messages": counts.get("room.chat", 0),
            "ai_proposals": sum(
                1
                for event in events
                if event.get("type") == "room.chat"
                and _payload(event).get("proposal_id")
            ),
            "visible_tool_errors": _visible_tool_errors(events),
            "items_created": counts.get("item.created", 0),
            "items_used": counts.get("item.used", 0),
            "items_expired": counts.get("item.expired", 0),
            "clues": list(state.get("clues") or []),
            "resolved_nodes": sorted(resolved),
            "unresolved_nodes": unresolved,
            "node_path": node_path,
            "ending": ending_event,
            "quality_flags": quality_flags,
        },
        "expectations": {
            "completed": room.status == "ended",
            "ending_id": ending_event.get("ending_id"),
            "public_checks_per_turn_max": 1,
            "ai_messages_per_narrative_max": 1,
            "visible_tool_errors": 0,
            "unresolved_core_nodes": [],
        },
        "turns": [
            {
                "index": turn["index"],
                "turn_id": turn["turn_id"],
                "action": turn["action"],
                "author_name": turn["author_name"],
                "narration": turn["narration"],
                "checks": turn["checks"],
                "ai_chat": turn["ai_chat"],
                "node_events": turn["node_events"],
                "items": turn["items"],
                "event_seq_range": [
                    turn["events"][0].get("seq"),
                    turn["events"][-1].get("seq"),
                ],
            }
            for turn in turns
        ],
        "events": events,
    }


def main() -> int:
    args = parse_args()
    if args.database_url:
        os.environ["DATABASE_URL"] = args.database_url
    from app.application.game_service import GameService
    from app.infrastructure.db.session import db_session

    service = GameService()
    with db_session() as session:
        room = service.repo.get_room(session, args.room_id)
        if room is None:
            raise SystemExit(f"房间不存在：{args.room_id}")
        run_sheet = dict(room.run_sheet_json or {})
        # 使用 detached 字段，避免关闭 session 后访问 ORM 属性。
        scalar_fields = {
            "id": room.id,
            "code": room.code,
            "title": room.title,
            "module_id": room.module_id,
            "content_pack_id": room.content_pack_id,
            "ruleset_id": room.ruleset_id,
            "status": room.status,
            "started_at": room.started_at,
            "ended_at": room.ended_at,
            "time_target_min": room.time_target_min,
            "state_json": dict(room.state_json or {}),
        }
    events = service.get_events(args.room_id)
    golden = build_golden(
        type("RoomView", (), scalar_fields)(),
        events,
        run_sheet,
    )
    golden["exported_from"] = args.database_url or os.environ.get("DATABASE_URL", "")
    golden["note"] = args.note
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(golden, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(
        f"[golden] room={args.room_id} actions={golden['observed']['actions']} "
        f"ending={golden['observed']['ending'].get('ending_id')} -> {out}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
