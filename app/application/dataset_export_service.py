"""只读数据资产导出：把反馈与房间摘要导出为后续偏好/训练准备用的 JSONL。

边界：
- 只读数据库，不修改房间状态、事件或反馈；
- 导出玩家主动备注与原因标签，不额外采集未公开秘密；
- 未达到样本量前不训练奖励排序器/不微调生成模型。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.domain.agent_feedback import (
    agent_type_from_target_id,
    decode_agent_feedback_comment,
    normalize_feedback_agent_type,
)
from app.domain.story_flywheel import (
    summarize_agent_feedback,
    summarize_collaboration,
)
from app.infrastructure.db.models import Event, Feedback, Room

DATASET_SCHEMA_VERSION = "feedback_dataset.v1"


def _agent_type_from_target(target_id: str) -> str:
    raw_type, _message_id = agent_type_from_target_id(target_id)
    return raw_type


class DatasetExportService:
    def export(
        self,
        session: Session,
        *,
        out_dir: str | Path,
        room_id: int | None = None,
        all_rooms: bool = False,
    ) -> dict[str, Any]:
        target_dir = Path(out_dir)
        target_dir.mkdir(parents=True, exist_ok=True)
        feedback_query = select(Feedback).order_by(Feedback.id)
        if room_id is not None:
            feedback_query = feedback_query.where(Feedback.room_id == int(room_id))
        feedback_rows = list(session.scalars(feedback_query).all())
        room_ids = sorted({int(row.room_id or 0) for row in feedback_rows if row.room_id})
        rooms = {
            room.id: room
            for room in session.scalars(
                select(Room).where(Room.id.in_(room_ids))
            ).all()
        } if room_ids else {}

        feedback_records: list[dict[str, Any]] = []
        for row in feedback_rows:
            decoded = decode_agent_feedback_comment(row.comment)
            agent_type = _agent_type_from_target(row.target_id)
            canonical_agent_type = normalize_feedback_agent_type(agent_type)
            rating = "up" if int(row.score or 0) >= 4 else "down"
            feedback_records.append(
                {
                    "schema_version": DATASET_SCHEMA_VERSION,
                    "feedback_id": row.id,
                    "room_id": row.room_id,
                    "target_type": row.target_type,
                    "target_id": row.target_id,
                    "agent_type": canonical_agent_type,
                    "source_agent_type": agent_type,
                    "dimension": row.dimension,
                    "score": row.score,
                    "rating": rating,
                    "reason_tags": decoded["reason_tags"],
                    "note": decoded["note"],
                    "created_at": row.created_at.isoformat() if row.created_at else "",
                }
            )
        feedback_path = target_dir / "feedback.jsonl"
        feedback_path.write_text(
            "".join(
                json.dumps(item, ensure_ascii=False) + "\n"
                for item in feedback_records
            ),
            encoding="utf-8",
        )

        summary_by_room: dict[int, list[dict[str, Any]]] = {}
        for row in feedback_rows:
            summary_by_room.setdefault(int(row.room_id or 0), []).append(
                {
                    "target_type": row.target_type,
                    "dimension": row.dimension,
                    "target_id": row.target_id,
                    "score": row.score,
                    "comment": row.comment,
                }
            )
        if all_rooms:
            room_ids_to_export = sorted(
                int(item) for item in session.scalars(select(Room.id)).all()
            )
            missing_rooms = [
                rid for rid in room_ids_to_export if rid not in rooms
            ]
            if missing_rooms:
                for room in session.scalars(
                    select(Room).where(Room.id.in_(missing_rooms))
                ).all():
                    rooms[room.id] = room
        else:
            room_ids_to_export = sorted(rooms) if room_id is None else [
                int(room_id)
            ]
        if room_id is not None and room_id not in rooms:
            room = session.get(Room, int(room_id))
            if room is not None:
                rooms[room.id] = room
        room_records: list[dict[str, Any]] = []
        for rid in room_ids_to_export:
            room = rooms.get(rid)
            if room is None:
                continue
            state = room.state_json if isinstance(room.state_json, dict) else {}
            feedback_summary = summarize_agent_feedback(
                summary_by_room.get(rid, [])
            )
            event_rows = list(
                session.scalars(
                    select(Event)
                    .where(Event.room_id == rid)
                    .order_by(Event.seq)
                ).all()
            )
            event_counts: dict[str, int] = {}
            for event in event_rows:
                event_counts[event.type] = event_counts.get(event.type, 0) + 1
            events = [
                {"type": event.type, "payload": dict(event.payload_json or {})}
                for event in event_rows
            ]
            raw_feedback_rows = [
                {
                    "target_type": item["target_type"],
                    "dimension": item["dimension"],
                    "target_id": item["target_id"],
                    "score": item["score"],
                    "comment": item["comment"],
                }
                for item in summary_by_room.get(rid, [])
            ]
            collaboration = summarize_collaboration(
                events, state, raw_feedback_rows
            )
            room_records.append(
                {
                    "schema_version": DATASET_SCHEMA_VERSION,
                    "room_id": rid,
                    "title": room.title,
                    "status": room.status,
                    "ruleset_id": room.ruleset_id,
                    "story_source": state.get("story_source", ""),
                    "dm_mode": bool(room.dm_mode),
                    "duration_min": int(room.time_target_min or 0),
                    "ending_id": state.get("ending_id"),
                    "ending_title": state.get("ending_title"),
                    "story_review_ok": (state.get("story_review") or {}).get("ok"),
                    "state_summary": {
                        "clues_count": len(state.get("clues") or []),
                        "resolved_nodes_count": len(
                            state.get("resolved_nodes") or []
                        ),
                        "ending_id": state.get("ending_id"),
                        "turn_count": int(event_counts.get("action.declared", 0)),
                    },
                    "event_counts": dict(sorted(event_counts.items())),
                    "collaboration": {
                        "ask_player": collaboration.get("ask_player"),
                        "terminal_wait": collaboration.get("terminal_wait"),
                        "turn_taking": collaboration.get("turn_taking"),
                        "player_collaboration": collaboration.get(
                            "player_collaboration"
                        ),
                        "ai_proposals": collaboration.get("ai_proposals"),
                        "collaboration_score": collaboration.get(
                            "collaboration_score"
                        ),
                    },
                    "feedback_count": len(summary_by_room.get(rid, [])),
                    "feedback_by_agent": feedback_summary.get("by_agent") or {},
                    "feedback_by_reason": feedback_summary.get("by_reason") or {},
                }
            )
        rooms_path = target_dir / "rooms.jsonl"
        rooms_path.write_text(
            "".join(
                json.dumps(item, ensure_ascii=False) + "\n" for item in room_records
            ),
            encoding="utf-8",
        )
        return {
            "out_dir": str(target_dir),
            "feedback_path": str(feedback_path),
            "rooms_path": str(rooms_path),
            "feedback_count": len(feedback_records),
            "room_count": len(room_records),
            "read_only": True,
            "privacy_note": "仅导出 Feedback 公开字段与房间元数据，不写入或修改数据库。",
        }
