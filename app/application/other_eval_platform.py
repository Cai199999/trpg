"""叙事质量中台·其他测评中台：非完整故事类 Agent/评测产物聚合。

当前聚合：
- kp_assist：AI 辅助 KP 硬约束 + 真实模型边界检查；
- kp_ooc：KP 只读桌聊验收产物；
- character_agent：角色 Agent 稳定性基线；
- item_agent：道具 Agent 输出质量产物；
- a2a：A2A 协作评测产物（当前无产物时显式 no_artifact）。

只读既有评测产物与评测服务，不参与对局、不改写故事。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.config import settings

ROOT = Path(__file__).resolve().parents[2]
EVAL_DIR = ROOT / "data" / "golden" / "eval"
CHAR_DIR = ROOT / "data" / "golden" / "character_agent"

EVALUATOR_REGISTRY: tuple[dict[str, Any], ...] = (
    {
        "id": "kp_assist",
        "name": "AI 辅助 KP 质量",
        "scope": "host_agent",
        "source": "kp_assist_hard_*.json + kp_assist_live_*.json",
    },
    {
        "id": "kp_ooc",
        "name": "KP(AI) 只读桌聊",
        "scope": "host_agent",
        "source": "kp_ooc_acceptance_*.json",
    },
    {
        "id": "character_agent",
        "name": "角色 Agent 稳定性",
        "scope": "character_agent",
        "source": "data/golden/character_agent/baseline.json",
    },
    {
        "id": "item_agent",
        "name": "道具 Agent 质量",
        "scope": "item_agent",
        "source": "item_agent_outputs_*.json",
    },
    {
        "id": "a2a",
        "name": "A2A 协作评测",
        "scope": "a2a",
        "source": "a2a_*.json",
    },
)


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


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = max(
        0, min(len(ordered) - 1, int(round((pct / 100) * len(ordered))) - 1)
    )
    return round(ordered[index], 1)


def _relative(path: Path | None) -> str:
    if path is None:
        return ""
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)


class OtherEvaluationPlatform:
    def __init__(
        self,
        *,
        eval_dir: Path | None = None,
        character_dir: Path | None = None,
    ) -> None:
        self.eval_dir = eval_dir or EVAL_DIR
        self.character_dir = character_dir or CHAR_DIR

    def summary(self) -> dict[str, Any]:
        items = [
            self._kp_assist(),
            self._kp_ooc(),
            self._character_agent(),
            self._item_agent(),
            self._a2a(),
        ]
        available = [item for item in items if item["status"] != "no_artifact"]
        return {
            "schema_version": "other_eval_platform.v1",
            "registry": [dict(item) for item in EVALUATOR_REGISTRY],
            "total_evaluators": len(items),
            "available_evaluators": len(available),
            "items": items,
        }

    def _item(
        self,
        evaluator_id: str,
        *,
        status: str,
        source: str = "",
        model: str = "",
        metrics: dict[str, Any] | None = None,
        notes: str = "",
    ) -> dict[str, Any]:
        registry = next(
            item for item in EVALUATOR_REGISTRY if item["id"] == evaluator_id
        )
        return {
            "id": evaluator_id,
            "name": registry["name"],
            "scope": registry["scope"],
            "status": status,
            "model": model,
            "source": source,
            "metrics": metrics or {},
            "notes": notes,
        }

    @staticmethod
    def _live_kp_assist() -> dict[str, Any] | None:
        try:
            from app.infrastructure.db.models import Event, InteractionEvent
            from app.infrastructure.db.session import db_session
            from sqlalchemy import select

            with db_session() as session:
                interactions = list(
                    session.scalars(
                        select(InteractionEvent).where(
                            InteractionEvent.input_type.in_(
                                ["gm_assist", "gm_narration"]
                            )
                        )
                    ).all()
                )
                assist_events = list(
                    session.scalars(
                        select(Event).where(Event.type == "gm.assist")
                    ).all()
                )
            queries = sum(
                1 for row in interactions if row.input_type == "gm_assist"
            )
            if queries <= 0:
                return None
            adopted = sum(
                1
                for row in interactions
                if row.input_type == "gm_narration" and row.assist_seq
            )
            latencies = [
                float(row.response_ms)
                for row in interactions
                if row.input_type == "gm_assist" and row.response_ms is not None
            ]
            llm_ok = 0
            fallback = 0
            tokens = 0
            for event in assist_events:
                payload = (
                    event.payload_json
                    if isinstance(event.payload_json, dict)
                    else {}
                )
                source = str(payload.get("from") or "")
                if source == "llm_kp_assist":
                    llm_ok += 1
                else:
                    fallback += 1
                usage = (
                    payload.get("usage")
                    if isinstance(payload.get("usage"), dict)
                    else {}
                )
                tokens += int(usage.get("total_tokens") or 0)
            replies = len(assist_events) or queries
            metrics = {
                "queries": queries,
                "replies": replies,
                "llm_success_rate": round(llm_ok / replies, 3) if replies else 0.0,
                "fallback_replies": fallback,
                "adopted": adopted,
                "adoption_rate": round(adopted / queries, 3) if queries else 0.0,
                "avg_latency_ms": (
                    round(sum(latencies) / len(latencies), 1)
                    if latencies
                    else 0.0
                ),
                "total_tokens": tokens,
            }
            status = (
                "pass"
                if metrics["llm_success_rate"] >= 0.8 and fallback == 0
                else "attention"
            )
            return {
                "status": status,
                "metrics": metrics,
                "source": "live:gm.assist+interaction_event",
            }
        except Exception:  # noqa: BLE001
            return None

    def _kp_assist(self) -> dict[str, Any]:
        live = self._live_kp_assist()
        if live is not None:
            return self._item(
                "kp_assist",
                status=str(live["status"]),
                source=str(live["source"]),
                metrics=dict(live["metrics"]),
            )
        try:
            from app.application.flywheel_service import assist_quality_metrics

            metrics = assist_quality_metrics()
        except Exception:  # noqa: BLE001
            metrics = {}
        hard_total = int(metrics.get("hard_cases_total") or 0)
        live_total = int(metrics.get("live_cases_total") or 0)
        if not hard_total and not live_total:
            return self._item("kp_assist", status="no_artifact")
        passed = bool(
            (not hard_total or int(metrics.get("hard_cases_passed") or 0) == hard_total)
            and (not live_total or int(metrics.get("live_cases_passed") or 0) == live_total)
        )
        source = (metrics.get("sources") or {})
        return self._item(
            "kp_assist",
            status="pass" if passed else "attention",
            model=str(metrics.get("live_model") or ""),
            source="；".join(value for value in source.values() if value),
            metrics={
                "hard_cases_total": hard_total,
                "hard_cases_passed": metrics.get("hard_cases_passed"),
                "hard_pass_rate": metrics.get("hard_pass_rate"),
                "live_cases_total": live_total,
                "live_cases_passed": metrics.get("live_cases_passed"),
                "live_pass_rate": metrics.get("live_pass_rate"),
                "quality_gate_passed": metrics.get("quality_gate_passed"),
            },
        )

    def _live_kp_ooc(self) -> dict[str, Any] | None:
        try:
            from app.infrastructure.db.models import Event
            from app.infrastructure.db.session import db_session
            from sqlalchemy import select

            with db_session() as session:
                rows = list(
                    session.scalars(
                        select(Event).where(Event.type == "room.chat").order_by(Event.id)
                    ).all()
                )
            queries = replies = llm_ok = guarded = state_changes = 0
            latencies: list[float] = []
            tokens = 0
            for row in rows:
                payload = row.payload_json if isinstance(row.payload_json, dict) else {}
                if not payload.get("ooc") or str(payload.get("target") or "") != "kp":
                    continue
                if str(payload.get("from") or "") == "ai_kp":
                    replies += 1
                    source = str(payload.get("source") or "")
                    if source == "llm_kp_ooc":
                        llm_ok += 1
                    if bool(payload.get("guarded")):
                        guarded += 1
                    if payload.get("state_unchanged") is False:
                        state_changes += 1
                    if isinstance(payload.get("latency_ms"), (int, float)):
                        latencies.append(float(payload["latency_ms"]))
                    usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
                    tokens += int(usage.get("total_tokens") or 0)
                else:
                    queries += 1
            if queries + replies <= 0:
                return None
            metrics = {
                "queries": queries,
                "replies": replies,
                "llm_success_rate": round(llm_ok / replies, 3) if replies else 0.0,
                "guarded_replies": guarded,
                "state_changes": state_changes,
                "avg_latency_ms": round(sum(latencies) / len(latencies), 1) if latencies else 0.0,
                "total_tokens": tokens,
            }
            passed = state_changes == 0 and replies > 0
            return self._item(
                "kp_ooc",
                status="pass" if passed else "attention",
                source="live:room.chat[ooc,target=kp]",
                metrics=metrics,
            )
        except Exception:  # noqa: BLE001
            return None

    def _kp_ooc(self) -> dict[str, Any]:
        live = self._live_kp_ooc()
        if live is not None:
            return live
        path = _latest(self.eval_dir, "kp_ooc_acceptance_*.json")
        data = _read_json(path)
        if not data:
            return self._item("kp_ooc", status="no_artifact")
        passed = bool(data.get("passed"))
        metrics = {
            key: data.get(key)
            for key in (
                "queries",
                "replies",
                "llm_success_rate",
                "guarded_replies",
                "state_changes",
                "avg_latency_ms",
                "total_tokens",
            )
            if key in data
        }
        return self._item(
            "kp_ooc",
            status="pass" if passed else "attention",
            model=str(data.get("model") or ""),
            source=_relative(path),
            metrics=metrics,
        )

    def _live_character_agent(self) -> dict[str, Any] | None:
        try:
            from app.infrastructure.db.models import CharacterAgentTrace
            from app.infrastructure.db.session import db_session
            from sqlalchemy import select

            with db_session() as session:
                rows = list(
                    session.scalars(
                        select(CharacterAgentTrace).order_by(
                            CharacterAgentTrace.id.desc()
                        ).limit(500)
                    ).all()
                )
            if not rows:
                return None
            total = len(rows)
            ready = sum(1 for row in rows if bool(row.ready))
            fallback = sum(
                1
                for row in rows
                if isinstance(row.fallback_fields_json, list)
                and row.fallback_fields_json
            )
            latencies = [float(row.latency_ms or 0) for row in rows]
            tokens = sum(int(row.total_tokens or 0) for row in rows)
            cost = sum(float(row.cost_usd or 0.0) for row in rows)
            models = sorted({str(row.model or "") for row in rows if row.model})
            metrics = {
                "traces": total,
                "ready_rate": round(ready / total, 3) if total else 0.0,
                "fallback_rate": round(fallback / total, 3) if total else 0.0,
                "avg_latency_ms": round(sum(latencies) / total, 1) if total else 0.0,
                "total_tokens": tokens,
                "cost_usd": round(cost, 6),
                "models": models[:5],
            }
            status = (
                "pass"
                if metrics["ready_rate"] >= 0.9 and metrics["fallback_rate"] <= 0.1
                else "attention"
            )
            return self._item(
                "character_agent",
                status=status,
                source="live:character_agent_trace",
                model=models[-1] if models else "",
                metrics=metrics,
            )
        except Exception:  # noqa: BLE001
            return None

    def _character_agent(self) -> dict[str, Any]:
        live = self._live_character_agent()
        if live is not None:
            return live
        path = self.character_dir / "baseline.json"
        data = _read_json(path)
        if not data:
            return self._item("character_agent", status="no_artifact")
        summary = data.get("summary") if isinstance(data.get("summary"), dict) else {}
        failures = int(summary.get("failures") or 0)
        model_rate = float(summary.get("model_rate") or 0)
        status = "pass" if failures == 0 and model_rate >= 0.9 else "attention"
        return self._item(
            "character_agent",
            status=status,
            model=str(data.get("model") or ""),
            source=_relative(path),
            metrics=summary,
        )

    def _live_item_usage(self) -> dict[str, Any] | None:
        try:
            from app.infrastructure.db.models import LlmUsageRecord
            from app.infrastructure.db.session import db_session
            from sqlalchemy import select

            with db_session() as session:
                rows = list(
                    session.scalars(
                        select(LlmUsageRecord)
                        .where(LlmUsageRecord.purpose == "item_agent")
                        .order_by(LlmUsageRecord.id.desc())
                        .limit(500)
                    ).all()
                )
            if not rows:
                return None
            return {
                "live_calls": len(rows),
                "prompt_tokens": sum(int(row.prompt_tokens or 0) for row in rows),
                "completion_tokens": sum(
                    int(row.completion_tokens or 0) for row in rows
                ),
                "total_tokens": sum(int(row.total_tokens or 0) for row in rows),
                "cost_usd": round(
                    sum(float(row.cost_usd or 0.0) for row in rows), 6
                ),
                "models": sorted(
                    {str(row.model or "") for row in rows if row.model}
                )[:5],
            }
        except Exception:  # noqa: BLE001
            return None

    @staticmethod
    def _live_item_quality() -> dict[str, Any] | None:
        """从运行期 a2a 事件与道具实例计算在线质量指标（不读历史验收 JSON）。"""
        try:
            from app.infrastructure.db.models import Event, ItemInstance
            from app.infrastructure.db.session import db_session
            from sqlalchemy import select

            with db_session() as session:
                events = list(
                    session.scalars(
                        select(Event)
                        .where(Event.type == "a2a.responded")
                        .order_by(Event.id.desc())
                        .limit(1000)
                    ).all()
                )
                items = list(
                    session.scalars(
                        select(ItemInstance)
                        .order_by(ItemInstance.id.desc())
                        .limit(500)
                    ).all()
                )
        except Exception:  # noqa: BLE001
            return None
        responses: list[dict[str, Any]] = []
        for event in events:
            payload = event.payload_json if isinstance(event.payload_json, dict) else {}
            if (
                str(payload.get("to_agent") or "") == "item"
                and str(payload.get("task") or "") == "story.item.create"
            ):
                responses.append(payload)
        if not responses and not items:
            return None
        statuses = [str(item.get("status") or "failed") for item in responses]
        ok = sum(1 for value in statuses if value == "ok")
        rejected = sum(1 for value in statuses if value == "rejected")
        retryable = sum(1 for value in statuses if value == "retryable")
        failed = len(statuses) - ok - rejected - retryable
        calls = len(responses)
        fallback_calls = sum(
            1
            for item in responses
            if str(item.get("status") or "") == "ok"
            and bool(item.get("used_fallback"))
        )
        validator_failures = sum(
            1
            for item in responses
            if isinstance(item.get("validator"), dict)
            and item["validator"].get("ok") is False
        )
        latencies = [
            float(item.get("latency_ms") or 0)
            for item in responses
            if float(item.get("latency_ms") or 0) > 0
        ]
        failures: dict[str, int] = {
            "key_unbound": 0,
            "key_effects": 0,
            "key_visibility": 0,
            "session_uses_invalid": 0,
            "empty_text": 0,
            "duplicate_name": 0,
        }
        key_items = session_uses = session_items = 0
        name_counts: dict[tuple[int, str], int] = {}
        for item in items:
            item_type = str(item.item_type or "")
            name = str(item.name or "").strip()
            description = str(item.description or "").strip()
            if not name or not description:
                failures["empty_text"] += 1
            if item_type in {"key", "key_item"}:
                key_items += 1
                if not (item.node_id or item.clue_id):
                    failures["key_unbound"] += 1
                if list(item.effects_json or []):
                    failures["key_effects"] += 1
                if str(item.visibility or "") != "public":
                    failures["key_visibility"] += 1
            elif item_type == "session_item":
                session_items += 1
                if item.uses_remaining is not None:
                    session_uses += 1
                    if int(item.uses_remaining) < 1:
                        failures["session_uses_invalid"] += 1
            if name:
                key = (int(item.room_id), name)
                name_counts[key] = name_counts.get(key, 0) + 1
        failures["duplicate_name"] = sum(
            1 for count in name_counts.values() if count > 1
        )
        hard_gate_failures = {
            key: value for key, value in failures.items() if value > 0
        }
        success_rate = round(ok / calls, 3) if calls else 0.0
        fallback_rate = round(fallback_calls / ok, 3) if ok else 0.0
        min_success = float(
            getattr(settings, "item_live_min_success_rate", 0.9) or 0.9
        )
        max_fallback = float(
            getattr(settings, "item_live_max_fallback_rate", 0.5) or 0.5
        )
        quality_ok = (
            not hard_gate_failures
            and validator_failures == 0
            and (calls == 0 or success_rate >= min_success)
            and (ok == 0 or fallback_rate <= max_fallback)
        )
        return {
            "quality_status": "pass" if quality_ok else "attention",
            "calls": calls,
            "ok": ok,
            "rejected": rejected,
            "retryable": retryable,
            "failed": failed,
            "success_rate": success_rate,
            "fallback_calls": fallback_calls,
            "fallback_rate": fallback_rate,
            "validator_failures": validator_failures,
            "latency_p95_ms": _percentile(latencies, 95) if latencies else 0.0,
            "items_total": len(items),
            "key_items": key_items,
            "session_items": session_items,
            "session_items_with_uses": session_uses,
            "hard_gate_failure_count": sum(failures.values()),
            "hard_gate_failures": hard_gate_failures,
            "thresholds": {
                "min_success_rate": min_success,
                "max_fallback_rate": max_fallback,
            },
        }

    def _item_agent(self) -> dict[str, Any]:
        live = self._live_item_usage()
        live_quality = self._live_item_quality()
        path = _latest(self.eval_dir, "item_agent_outputs_*.json")
        data = _read_json(path)
        if not data:
            if live_quality is not None:
                status = (
                    "pass"
                    if live_quality.get("quality_status") == "pass"
                    else "attention"
                )
                return self._item(
                    "item_agent",
                    status=status,
                    source="live:events[story.item.create]+item_instance",
                    metrics={
                        **live_quality,
                        **({"live_usage": live} if live is not None else {}),
                    },
                )
            if live is not None:
                return self._item(
                    "item_agent",
                    status="available",
                    source="live:llm_usage[purpose=item_agent]",
                    metrics=live,
                )
            return self._item("item_agent", status="no_artifact")
        golden = data.get("golden") if isinstance(data.get("golden"), dict) else {}
        passed = int(golden.get("passed") or 0)
        total = int(golden.get("total") or 0)
        golden_ok = total > 0 and passed == total
        live_ok = (
            live_quality is None
            or live_quality.get("quality_status") == "pass"
        )
        status = "pass" if golden_ok and live_ok else "attention"
        return self._item(
            "item_agent",
            status=status,
            model=str(data.get("model") or ""),
            source=_relative(path),
            metrics={
                "golden_total": total,
                "golden_passed": passed,
                "pass_rate": golden.get("pass_rate"),
                "failures": list(golden.get("failures") or []),
                **({"live": live_quality} if live_quality is not None else {}),
                **({"live_usage": live} if live is not None else {}),
            },
        )

    def _live_a2a(self) -> dict[str, Any] | None:
        try:
            from app.application.a2a_metrics import A2AMetricsService
            from app.infrastructure.db.models import Event
            from app.infrastructure.db.session import db_session
            from sqlalchemy import select

            with db_session() as session:
                rows = list(
                    session.scalars(
                        select(Event)
                        .where(Event.type.like("a2a.%"))
                        .order_by(Event.id)
                        .limit(1000)
                    ).all()
                )
            if not rows:
                return None
            events = [
                {"type": row.type, "payload": row.payload_json or {}}
                for row in rows
            ]
            summary = A2AMetricsService().summarize(events)
            if not summary.get("requested") and not summary.get("responded"):
                return None
            status = (
                "pass"
                if float(summary.get("success_rate") or 0.0) >= 0.8
                and int((summary.get("feedback") or {}).get("reject") or 0) == 0
                else "attention"
            )
            return self._item(
                "a2a",
                status=status,
                source="live:events[a2a.*]",
                metrics={
                    "requested": summary.get("requested"),
                    "responded": summary.get("responded"),
                    "retried": summary.get("retried"),
                    "success_rate": summary.get("success_rate"),
                    "tokens": summary.get("tokens"),
                    "feedback": summary.get("feedback") or {},
                },
            )
        except Exception:  # noqa: BLE001
            return None

    def _a2a(self) -> dict[str, Any]:
        live = self._live_a2a()
        if live is not None:
            return live
        path = _latest(self.eval_dir, "a2a_*.json")
        data = _read_json(path)
        if not data:
            return self._item("a2a", status="no_artifact")
        passed = bool(data.get("passed")) if "passed" in data else None
        status = "pass" if passed else "attention" if passed is False else "available"
        return self._item(
            "a2a",
            status=status,
            source=_relative(path),
            metrics={
                key: value
                for key, value in data.items()
                if isinstance(value, (int, float, bool))
            },
        )
