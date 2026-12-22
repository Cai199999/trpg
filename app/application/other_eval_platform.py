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

    def _kp_assist(self) -> dict[str, Any]:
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

    def _kp_ooc(self) -> dict[str, Any]:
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

    def _character_agent(self) -> dict[str, Any]:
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

    def _item_agent(self) -> dict[str, Any]:
        path = _latest(self.eval_dir, "item_agent_outputs_*.json")
        data = _read_json(path)
        if not data:
            return self._item("item_agent", status="no_artifact")
        golden = data.get("golden") if isinstance(data.get("golden"), dict) else {}
        passed = int(golden.get("passed") or 0)
        total = int(golden.get("total") or 0)
        status = "pass" if total > 0 and passed == total else "attention"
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
            },
        )

    def _a2a(self) -> dict[str, Any]:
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
