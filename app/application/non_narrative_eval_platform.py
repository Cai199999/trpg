"""非叙事维度测试中台：规则正确性、多人协作、UI E2E 与性能观测。

- 只读数据库与既有评测产物，不改变对局或故事；
- 没有实时数据时明确返回 no_artifact/available，不伪造通过；
- 作为质量中台补充维度，供 summary 与页面统一查看。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.config import settings

SCHEMA_VERSION = "non_narrative_eval_platform.v1"
ROOT = Path(__file__).resolve().parents[2]
EVAL_DIR = ROOT / "data" / "golden" / "eval"


def _latest(directory: Path, pattern: str) -> Path | None:
    files = sorted(directory.glob(pattern))
    return files[-1] if files else None


def _read_json(path: Path | None) -> dict[str, Any]:
    if path is None or not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _relative(path: Path | None) -> str:
    if path is None:
        return ""
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = max(
        0, min(len(ordered) - 1, int(round((pct / 100) * len(ordered))) - 1)
    )
    return round(ordered[index], 1)


class NonNarrativeEvaluationPlatform:
    def __init__(self, *, eval_dir: Path | None = None) -> None:
        self.eval_dir = eval_dir or EVAL_DIR

    def summary(self) -> dict[str, Any]:
        items = [
            self._rules(),
            self._multiplayer(),
            self._ui_e2e(),
            self._performance(),
        ]
        available = [
            item
            for item in items
            if item["status"] not in {"no_artifact"}
        ]
        return {
            "schema_version": SCHEMA_VERSION,
            "total_evaluators": len(items),
            "available_evaluators": len(available),
            "attention_count": sum(
                1 for item in items if item["status"] == "attention"
            ),
            "items": items,
        }

    @staticmethod
    def _item(
        item_id: str,
        *,
        status: str,
        source: str = "",
        metrics: dict[str, Any] | None = None,
        note: str = "",
    ) -> dict[str, Any]:
        return {
            "id": item_id,
            "status": status,
            "source": source,
            "metrics": metrics or {},
            "note": note,
        }

    def _rules(self) -> dict[str, Any]:
        try:
            from app.rulesets.factory import default_registry

            registry = default_registry()
            descriptors = registry.descriptors()
            tool_counts = {
                descriptor.engine_key: len(
                    registry.engine_by_key(
                        descriptor.engine_key
                    ).tool_specs()
                )
                for descriptor in descriptors
            }
        except Exception:  # noqa: BLE001
            descriptors, tool_counts = [], {}
        artifact = _latest(self.eval_dir, "coc_rules_acceptance_*.json")
        data = _read_json(artifact)
        artifact_passed = (
            bool(data.get("passed")) if "passed" in data else None
        )
        metrics = {
            "rulesets": len(descriptors),
            "tool_counts": tool_counts,
            "rules_acceptance_passed": artifact_passed,
        }
        if artifact_passed is not None:
            status = "pass" if artifact_passed else "attention"
        elif descriptors:
            status = "available"
        else:
            status = "no_artifact"
        return self._item(
            "rules_correctness",
            status=status,
            source=_relative(artifact) or "live:ruleset_registry",
            metrics=metrics,
        )

    def _multiplayer(self) -> dict[str, Any]:
        live = {
            "rooms": 0,
            "multi_member_rooms": 0,
            "dm_mode_rooms": 0,
            "kp_ooc_replies": 0,
            "kp_ooc_state_changes": 0,
            "a2a_responded": 0,
            "a2a_failed": 0,
        }
        try:
            from app.infrastructure.db.models import Event, Room, RoomMember
            from app.infrastructure.db.session import db_session
            from sqlalchemy import func, select

            with db_session() as session:
                live["rooms"] = int(
                    session.scalar(select(func.count()).select_from(Room)) or 0
                )
                live["dm_mode_rooms"] = int(
                    session.scalar(
                        select(func.count())
                        .select_from(Room)
                        .where(Room.dm_mode.is_(True))
                    )
                    or 0
                )
                member_counts = session.execute(
                    select(
                        RoomMember.room_id,
                        func.count(RoomMember.id),
                    ).group_by(RoomMember.room_id)
                ).all()
                live["multi_member_rooms"] = sum(
                    1 for _, count in member_counts if int(count or 0) > 1
                )
                events = session.scalars(
                    select(Event).where(
                        Event.type.in_(["room.chat", "a2a.responded"])
                    )
                ).all()
                for event in events:
                    payload = (
                        event.payload_json
                        if isinstance(event.payload_json, dict)
                        else {}
                    )
                    if event.type == "room.chat":
                        if (
                            payload.get("ooc")
                            and payload.get("target") == "kp"
                            and payload.get("from") == "ai_kp"
                        ):
                            live["kp_ooc_replies"] += 1
                            if payload.get("state_unchanged") is False:
                                live["kp_ooc_state_changes"] += 1
                    elif event.type == "a2a.responded":
                        if str(payload.get("status") or "") == "ok":
                            live["a2a_responded"] += 1
                        else:
                            live["a2a_failed"] += 1
        except Exception:  # noqa: BLE001
            pass
        artifact = _latest(self.eval_dir, "coc_multiplayer_acceptance_*.json")
        data = _read_json(artifact)
        artifact_passed = (
            bool(data.get("passed")) if "passed" in data else None
        )
        ok = live["kp_ooc_state_changes"] == 0 and (
            artifact_passed is not False
        )
        if artifact_passed is not None or live["multi_member_rooms"] > 0 or live["kp_ooc_replies"] > 0:
            status = "pass" if ok else "attention"
        elif live["rooms"] > 0:
            status = "available"
        else:
            status = "no_artifact"
        return self._item(
            "multiplayer_collaboration",
            status=status,
            source=_relative(artifact) or "live:db(rooms/events)",
            metrics=live,
        )

    def _ui_e2e(self) -> dict[str, Any]:
        candidates = [
            path
            for pattern in (
                "ui_browser_smoke*.json",
                "react_frontend_e2e*.json",
                "e2e_*.json",
                "play_mode_acceptance_*.json",
            )
            for path in self.eval_dir.glob(pattern)
        ]
        e2e_dir = ROOT / "data" / "e2e"
        candidates.extend(e2e_dir.glob("modes_*.json"))
        latest = (
            max(candidates, key=lambda item: item.stat().st_mtime)
            if candidates
            else None
        )
        data = _read_json(latest)
        if not data:
            return self._item("ui_e2e", status="no_artifact")
        passed = data.get("passed")
        if passed is None and isinstance(data.get("summary"), dict):
            passed = data["summary"].get("passed")
        if passed is None and isinstance(data.get("checks"), dict):
            passed = all(bool(value) for value in data["checks"].values())
        if passed is None and isinstance(data.get("runs"), list) and data["runs"]:
            passed = all(
                bool(run.get("completed"))
                and all(bool(value) for value in (run.get("checks") or {}).values())
                for run in data["runs"]
                if isinstance(run, dict)
            )
        status = (
            "pass"
            if passed is True
            else "attention"
            if passed is False
            else "available"
        )
        return self._item(
            "ui_e2e",
            status=status,
            source=_relative(latest),
            metrics={
                key: value
                for key, value in data.items()
                if isinstance(value, (int, float, bool, str))
            },
        )

    def _performance(self) -> dict[str, Any]:
        metrics: dict[str, Any] = {
            "llm_records": 0,
            "llm_p50_latency_ms": 0.0,
            "llm_p95_latency_ms": 0.0,
            "total_tokens": 0,
            "total_cost_usd": 0.0,
            "interaction_samples": 0,
            "interaction_p95_ms": 0.0,
        }
        try:
            from app.infrastructure.db.models import InteractionEvent, LlmUsageRecord
            from app.infrastructure.db.session import db_session
            from sqlalchemy import select

            with db_session() as session:
                usage_rows = list(
                    session.scalars(
                        select(LlmUsageRecord).order_by(LlmUsageRecord.id.desc()).limit(5000)
                    ).all()
                )
                interactions = list(
                    session.scalars(
                        select(InteractionEvent)
                        .where(InteractionEvent.response_ms.is_not(None))
                        .order_by(InteractionEvent.id.desc())
                        .limit(2000)
                    ).all()
                )
            latencies = [float(row.latency_ms or 0) for row in usage_rows]
            metrics["llm_records"] = len(usage_rows)
            metrics["llm_p50_latency_ms"] = _percentile(latencies, 50)
            metrics["llm_p95_latency_ms"] = _percentile(latencies, 95)
            metrics["total_tokens"] = sum(
                int(row.total_tokens or 0) for row in usage_rows
            )
            metrics["total_cost_usd"] = round(
                sum(float(row.cost_usd or 0.0) for row in usage_rows), 6
            )
            interaction_latencies = [
                float(row.response_ms or 0) for row in interactions
            ]
            metrics["interaction_samples"] = len(interaction_latencies)
            metrics["interaction_p95_ms"] = _percentile(
                interaction_latencies, 95
            )
        except Exception:  # noqa: BLE001
            pass
        if not metrics["llm_records"] and not metrics["interaction_samples"]:
            return self._item("performance", status="no_artifact")
        threshold = float(
            getattr(settings, "non_narrative_p95_latency_warn_ms", 60000)
            or 60000
        )
        status = (
            "attention"
            if metrics["llm_p95_latency_ms"] > threshold
            else "pass"
        )
        return self._item(
            "performance",
            status=status,
            source="live:llm_usage_record+interaction_event",
            metrics=metrics,
        )
