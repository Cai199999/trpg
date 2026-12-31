"""P2-2 评测/LLMOps 自动化服务。

覆盖：
- 评测数据集与基线版本化（摘要可重复、版本递增、激活/对比）；
- rubric evaluator 校准与隔离（失败关闭 + 人工复核）；
- 在线 canary 稳定分桶 + 观测聚合 + 自动回滚阈值；
- 持久化评测任务队列 + 额度不足排队（等待而非失败）；
- 校准阈值复核留痕（应用/保持均记录，不静默改阈值）。
"""

from __future__ import annotations

import os
import socket
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError

from app.config import settings
from app.domain.errors import GameError
from app.domain.llmops import (
    CANARY_PROMOTED,
    CANARY_ROLLED_BACK,
    CANARY_RUNNING,
    CANARY_STOPPED,
    DATASET_SCHEMA_VERSION,
    EVAL_JOB_CANCELLED,
    EVAL_JOB_DONE,
    EVAL_JOB_FAILED,
    EVAL_JOB_PROCESSING,
    EVAL_JOB_QUEUED,
    EVAL_JOB_WAITING_QUOTA,
    assign_canary_variant,
    apply_threshold_changes,
    baseline_digest,
    build_threshold_changes,
    dataset_digest,
    evaluate_calibration_isolation,
    evaluate_canary_rollback,
    evaluate_eval_quota,
    evaluate_rubric_calibration,
    next_version_name,
)
from app.infrastructure.db.models import (
    LlmopsBaselineVersion,
    LlmopsCanaryExperiment,
    LlmopsCanaryObservation,
    LlmopsDatasetVersion,
    LlmopsEvalJob,
    LlmopsRubricCalibration,
    LlmopsThresholdReview,
    utcnow,
)
from app.infrastructure.db.session import db_session

SCHEMA_VERSION = "llmops_service.v1"


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _iso(value: datetime | None) -> str | None:
    parsed = _as_utc(value)
    return parsed.isoformat(timespec="seconds") if parsed is not None else None


def _parse_time(raw: Any) -> datetime | None:
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _now() -> datetime:
    return utcnow().replace(microsecond=0)


class LLMOpsService:
    """LLMOps 自动化入口；所有状态落 MySQL，重启可恢复。"""

    def __init__(
        self,
        *,
        usage_provider: Callable[[datetime], dict[str, Any]] | None = None,
    ) -> None:
        self.usage_provider = usage_provider

    # ---------------- 数据集版本 ----------------

    @staticmethod
    def _dataset_dict(row: LlmopsDatasetVersion) -> dict[str, Any]:
        payload = row.payload_json if isinstance(row.payload_json, dict) else {}
        return {
            "id": int(row.id),
            "dataset_key": str(row.dataset_key or ""),
            "version": str(row.version or ""),
            "digest": str(row.digest or ""),
            "item_count": int(row.item_count or 0),
            "status": str(row.status or ""),
            "note": str(row.note or ""),
            "created_by": str(row.created_by or ""),
            "schema_version": str(payload.get("schema_version") or ""),
            "created_at": _iso(row.created_at),
        }

    def register_dataset_version(
        self,
        dataset_key: str,
        items: list[dict[str, Any]],
        *,
        version: str | None = None,
        note: str = "",
        created_by: str = "",
        activate: bool = True,
    ) -> dict[str, Any]:
        key = str(dataset_key or "").strip()[:64]
        if not key:
            raise GameError("LLMOPS_DATASET_KEY_INVALID", "数据集名称不能为空", 422)
        normalized_items = [
            dict(item) for item in (items or []) if isinstance(item, dict)
        ]
        digest = dataset_digest(normalized_items)
        now = _now()
        with db_session() as session:
            existing = session.scalar(
                select(LlmopsDatasetVersion)
                .where(
                    LlmopsDatasetVersion.dataset_key == key,
                    LlmopsDatasetVersion.digest == digest,
                )
                .order_by(LlmopsDatasetVersion.id.desc())
            )
            if existing is not None:
                payload = self._dataset_dict(existing)
                payload["reused"] = True
                return payload
            versions = list(
                session.scalars(
                    select(LlmopsDatasetVersion.version).where(
                        LlmopsDatasetVersion.dataset_key == key
                    )
                ).all()
            )
            resolved_version = str(version or "").strip() or next_version_name(
                [str(item) for item in versions]
            )
            duplicate = session.scalar(
                select(LlmopsDatasetVersion).where(
                    LlmopsDatasetVersion.dataset_key == key,
                    LlmopsDatasetVersion.version == resolved_version,
                )
            )
            if duplicate is not None:
                if str(duplicate.digest or "") == digest:
                    payload = self._dataset_dict(duplicate)
                    payload["reused"] = True
                    return payload
                raise GameError(
                    "LLMOPS_DATASET_VERSION_CONFLICT",
                    f"数据集 {key}@{resolved_version} 已存在且内容不同",
                    409,
                )
            if activate:
                session.execute(
                    update(LlmopsDatasetVersion)
                    .where(
                        LlmopsDatasetVersion.dataset_key == key,
                        LlmopsDatasetVersion.status == "active",
                    )
                    .values(status="archived")
                )
            row = LlmopsDatasetVersion(
                dataset_key=key,
                version=resolved_version,
                digest=digest,
                item_count=len(normalized_items),
                payload_json={
                    "schema_version": DATASET_SCHEMA_VERSION,
                    "items": normalized_items,
                },
                status="active" if activate else "archived",
                note=str(note or "")[:300],
                created_by=str(created_by or "")[:80],
                created_at=now,
            )
            try:
                with session.begin_nested():
                    session.add(row)
                    session.flush()
            except IntegrityError as exc:
                raise GameError(
                    "LLMOPS_DATASET_VERSION_CONFLICT",
                    f"数据集 {key}@{resolved_version} 并发创建冲突",
                    409,
                ) from exc
            payload = self._dataset_dict(row)
            payload["reused"] = False
            return payload

    def get_dataset_version(self, dataset_version_id: int) -> dict[str, Any]:
        with db_session() as session:
            row = session.get(LlmopsDatasetVersion, int(dataset_version_id))
            if row is None:
                raise GameError("LLMOPS_DATASET_NOT_FOUND", "数据集版本不存在", 404)
            payload = self._dataset_dict(row)
            body = row.payload_json if isinstance(row.payload_json, dict) else {}
            payload["items"] = list(body.get("items") or [])
            return payload

    def list_dataset_versions(
        self, *, dataset_key: str = "", limit: int = 100
    ) -> dict[str, Any]:
        with db_session() as session:
            query = select(LlmopsDatasetVersion).order_by(
                LlmopsDatasetVersion.id.desc()
            )
            if dataset_key:
                query = query.where(
                    LlmopsDatasetVersion.dataset_key == str(dataset_key)[:64]
                )
            rows = list(
                session.scalars(query.limit(max(1, min(int(limit), 500)))).all()
            )
            return {
                "schema_version": SCHEMA_VERSION,
                "items": [self._dataset_dict(row) for row in rows],
            }

    def activate_dataset_version(self, dataset_version_id: int) -> dict[str, Any]:
        with db_session() as session:
            row = session.get(LlmopsDatasetVersion, int(dataset_version_id))
            if row is None:
                raise GameError("LLMOPS_DATASET_NOT_FOUND", "数据集版本不存在", 404)
            session.execute(
                update(LlmopsDatasetVersion)
                .where(
                    LlmopsDatasetVersion.dataset_key == row.dataset_key,
                    LlmopsDatasetVersion.status == "active",
                )
                .values(status="archived")
            )
            row.status = "active"
            session.flush()
            return self._dataset_dict(row)

    # ---------------- 基线版本 ----------------

    @staticmethod
    def _baseline_dict(row: LlmopsBaselineVersion) -> dict[str, Any]:
        return {
            "id": int(row.id),
            "baseline_key": str(row.baseline_key or ""),
            "version": str(row.version or ""),
            "dataset_version_id": (
                int(row.dataset_version_id)
                if row.dataset_version_id is not None
                else None
            ),
            "model": str(row.model or ""),
            "provider": str(row.provider or ""),
            "mock": bool(row.mock),
            "digest": str(row.digest or ""),
            "source_path": str(row.source_path or ""),
            "metrics": dict(row.metrics_json or {}),
            "thresholds": dict(row.thresholds_json or {}),
            "hard_pass": row.hard_pass,
            "sample_count": int(row.sample_count or 0),
            "generated_at": _iso(row.generated_at),
            "status": str(row.status or ""),
            "note": str(row.note or ""),
            "created_at": _iso(row.created_at),
        }

    def register_baseline_version(
        self,
        baseline_key: str,
        payload: dict[str, Any] | None = None,
        *,
        source_path: str = "",
        dataset_version_id: int | None = None,
        version: str | None = None,
        note: str = "",
        activate: bool = False,
    ) -> dict[str, Any]:
        key = str(baseline_key or "").strip()[:64]
        if not key:
            raise GameError("LLMOPS_BASELINE_KEY_INVALID", "基线名称不能为空", 422)
        body = dict(payload) if isinstance(payload, dict) else {}
        if not body and source_path:
            path = Path(source_path)
            if not path.exists():
                raise GameError("LLMOPS_BASELINE_SOURCE_MISSING", "基线文件不存在", 404)
            import json

            body = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(body, dict) or not body:
            raise GameError("LLMOPS_BASELINE_PAYLOAD_INVALID", "缺少基线内容", 422)
        if dataset_version_id is not None:
            with db_session() as session:
                if session.get(LlmopsDatasetVersion, int(dataset_version_id)) is None:
                    raise GameError(
                        "LLMOPS_DATASET_NOT_FOUND", "绑定的数据集版本不存在", 404
                    )
        digest = baseline_digest(body)
        now = _now()
        metrics = (
            body.get("summary")
            if isinstance(body.get("summary"), dict)
            else body.get("metrics")
            if isinstance(body.get("metrics"), dict)
            else {}
        )
        thresholds = (
            body.get("thresholds")
            if isinstance(body.get("thresholds"), dict)
            else {}
        )
        if not thresholds and body.get("tier"):
            from app.domain.story_flywheel import get_tier_config

            try:
                thresholds = dict(get_tier_config(str(body["tier"])).get("thresholds") or {})
            except ValueError:
                thresholds = {}
        hard = body.get("hard_flywheel")
        hard_pass = (
            hard.get("passed")
            if isinstance(hard, dict)
            else body.get("hard_pass")
        )
        samples_raw = (
            body.get("rooms_completed")
            if body.get("rooms_completed") is not None
            else body.get("samples")
        )
        if samples_raw is None:
            if isinstance(body.get("details"), list):
                samples_raw = len(body["details"])
            elif isinstance(body.get("rooms"), list):
                samples_raw = len(body["rooms"])
            else:
                samples_raw = 0
        with db_session() as session:
            existing = session.scalar(
                select(LlmopsBaselineVersion)
                .where(
                    LlmopsBaselineVersion.baseline_key == key,
                    LlmopsBaselineVersion.digest == digest,
                )
                .order_by(LlmopsBaselineVersion.id.desc())
            )
            if existing is not None:
                view = self._baseline_dict(existing)
                view["reused"] = True
                return view
            versions = list(
                session.scalars(
                    select(LlmopsBaselineVersion.version).where(
                        LlmopsBaselineVersion.baseline_key == key
                    )
                ).all()
            )
            resolved_version = str(version or "").strip() or next_version_name(
                [str(item) for item in versions]
            )
            duplicate = session.scalar(
                select(LlmopsBaselineVersion).where(
                    LlmopsBaselineVersion.baseline_key == key,
                    LlmopsBaselineVersion.version == resolved_version,
                )
            )
            if duplicate is not None:
                raise GameError(
                    "LLMOPS_BASELINE_VERSION_CONFLICT",
                    f"基线 {key}@{resolved_version} 已存在且内容不同",
                    409,
                )
            if activate:
                session.execute(
                    update(LlmopsBaselineVersion)
                    .where(
                        LlmopsBaselineVersion.baseline_key == key,
                        LlmopsBaselineVersion.status == "active",
                    )
                    .values(status="archived")
                )
            row = LlmopsBaselineVersion(
                baseline_key=key,
                version=resolved_version,
                dataset_version_id=(
                    int(dataset_version_id)
                    if dataset_version_id is not None
                    else None
                ),
                model=str(body.get("model") or "")[:120],
                provider=str(body.get("provider") or "")[:64],
                mock=bool(body.get("mock")),
                digest=digest,
                source_path=str(source_path or "")[:400],
                metrics_json=metrics,
                thresholds_json=thresholds,
                hard_pass=bool(hard_pass) if hard_pass is not None else None,
                sample_count=int(samples_raw or 0),
                generated_at=_parse_time(body.get("generated_at")),
                status="active" if activate else "candidate",
                note=str(note or "")[:300],
                created_at=now,
            )
            try:
                with session.begin_nested():
                    session.add(row)
                    session.flush()
            except IntegrityError as exc:
                raise GameError(
                    "LLMOPS_BASELINE_VERSION_CONFLICT",
                    f"基线 {key}@{resolved_version} 并发创建冲突",
                    409,
                ) from exc
            view = self._baseline_dict(row)
            view["reused"] = False
            return view

    def get_baseline_version(self, baseline_version_id: int) -> dict[str, Any]:
        with db_session() as session:
            row = session.get(LlmopsBaselineVersion, int(baseline_version_id))
            if row is None:
                raise GameError("LLMOPS_BASELINE_NOT_FOUND", "基线版本不存在", 404)
            return self._baseline_dict(row)

    def list_baseline_versions(
        self, *, baseline_key: str = "", limit: int = 100
    ) -> dict[str, Any]:
        with db_session() as session:
            query = select(LlmopsBaselineVersion).order_by(
                LlmopsBaselineVersion.id.desc()
            )
            if baseline_key:
                query = query.where(
                    LlmopsBaselineVersion.baseline_key == str(baseline_key)[:64]
                )
            rows = list(
                session.scalars(query.limit(max(1, min(int(limit), 500)))).all()
            )
            return {
                "schema_version": SCHEMA_VERSION,
                "items": [self._baseline_dict(row) for row in rows],
            }

    def activate_baseline_version(self, baseline_version_id: int) -> dict[str, Any]:
        with db_session() as session:
            row = session.get(LlmopsBaselineVersion, int(baseline_version_id))
            if row is None:
                raise GameError("LLMOPS_BASELINE_NOT_FOUND", "基线版本不存在", 404)
            if bool(row.mock):
                raise GameError(
                    "LLMOPS_BASELINE_MOCK",
                    "mock 基线不能激活为正式基线",
                    422,
                )
            session.execute(
                update(LlmopsBaselineVersion)
                .where(
                    LlmopsBaselineVersion.baseline_key == row.baseline_key,
                    LlmopsBaselineVersion.status == "active",
                )
                .values(status="archived")
            )
            row.status = "active"
            session.flush()
            return self._baseline_dict(row)

    def compare_baseline_versions(
        self, left_id: int, right_id: int
    ) -> dict[str, Any]:
        left = self.get_baseline_version(left_id)
        right = self.get_baseline_version(right_id)
        left_metrics = left.get("metrics") or {}
        right_metrics = right.get("metrics") or {}
        metric_delta: dict[str, Any] = {}
        for key in sorted(set(left_metrics) | set(right_metrics)):
            a = left_metrics.get(key)
            b = right_metrics.get(key)
            if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool) and not isinstance(b, bool):
                metric_delta[key] = round(float(b) - float(a), 4)
            elif a != b:
                metric_delta[key] = {"left": a, "right": b}
        left_th = left.get("thresholds") or {}
        right_th = right.get("thresholds") or {}
        threshold_delta = {
            key: {"left": left_th.get(key), "right": right_th.get(key)}
            for key in sorted(set(left_th) | set(right_th))
            if left_th.get(key) != right_th.get(key)
        }
        return {
            "schema_version": SCHEMA_VERSION,
            "left": left,
            "right": right,
            "metric_delta": metric_delta,
            "threshold_delta": threshold_delta,
            "same_digest": left.get("digest") == right.get("digest"),
        }

    # ---------------- rubric 校准与隔离 ----------------

    @staticmethod
    def _rubric_dict(row: LlmopsRubricCalibration) -> dict[str, Any]:
        return {
            "id": int(row.id),
            "calibration_key": str(row.calibration_key or ""),
            "evaluator_model": str(row.evaluator_model or ""),
            "generator_model": str(row.generator_model or ""),
            "dataset_version_id": (
                int(row.dataset_version_id)
                if row.dataset_version_id is not None
                else None
            ),
            "sample_count": int(row.sample_count or 0),
            "agreement_rate": row.agreement_rate,
            "mae": row.mae,
            "winner_agreement": row.winner_agreement,
            "passed": bool(row.passed),
            "isolation_ok": bool(row.isolation_ok),
            "blind": bool(row.blind),
            "visible_only": bool(row.visible_only),
            "report": dict(row.report_json or {}),
            "sample_ids": list(row.sample_ids_json or []),
            "status": str(row.status or ""),
            "reviewer": str(row.reviewer or ""),
            "review_note": str(row.review_note or ""),
            "created_at": _iso(row.created_at),
            "reviewed_at": _iso(row.reviewed_at),
        }

    def run_rubric_calibration(
        self,
        calibration_key: str,
        samples: list[dict[str, Any]],
        *,
        evaluator_model: str,
        generator_model: str = "",
        dataset_version_id: int | None = None,
        runtime_sample_ids: list[str] | None = None,
        blind: bool = True,
        visible_only: bool = True,
        dimensions: list[str] | None = None,
        min_samples: int | None = None,
        min_agreement: float | None = None,
        max_mae: float | None = None,
        min_winner_agreement: float | None = None,
        require_distinct_model: bool | None = None,
    ) -> dict[str, Any]:
        key = str(calibration_key or "").strip()[:120]
        if not key:
            raise GameError(
                "LLMOPS_CALIBRATION_KEY_INVALID", "校准标识不能为空", 422
            )
        resolved_dimensions = list(dimensions or [])
        if not resolved_dimensions:
            from app.application.story_judge_service import DIMENSIONS

            resolved_dimensions = [str(item["id"]) for item in DIMENSIONS]
        resolved_min_samples = int(
            min_samples
            if min_samples is not None
            else settings.llmops_rubric_min_samples
        )
        resolved_min_agreement = float(
            min_agreement
            if min_agreement is not None
            else settings.llmops_rubric_min_agreement
        )
        resolved_max_mae = float(
            max_mae if max_mae is not None else settings.llmops_rubric_max_mae
        )
        resolved_min_winner = float(
            min_winner_agreement
            if min_winner_agreement is not None
            else settings.llmops_rubric_min_winner_agreement
        )
        resolved_distinct = bool(
            require_distinct_model
            if require_distinct_model is not None
            else settings.llmops_rubric_require_distinct_model
        )
        sample_ids = [
            str(item.get("sample_id") or item.get("id") or "").strip()
            for item in samples
            if isinstance(item, dict)
            and str(item.get("sample_id") or item.get("id") or "").strip()
        ]
        isolation = evaluate_calibration_isolation(
            evaluator_model=evaluator_model,
            generator_model=generator_model,
            blind=blind,
            visible_only=visible_only,
            calibration_sample_ids=sample_ids,
            runtime_sample_ids=runtime_sample_ids,
            require_distinct_model=resolved_distinct,
        )
        report = evaluate_rubric_calibration(
            list(samples or []),
            dimensions=resolved_dimensions,
            min_samples=resolved_min_samples,
            min_agreement=resolved_min_agreement,
            max_mae=resolved_max_mae,
            min_winner_agreement=resolved_min_winner,
        )
        reasons = list(report.get("reasons") or [])
        for violation in isolation.get("violations") or []:
            reasons.append(f"isolation:{violation}")
        passed = bool(report.get("passed")) and bool(isolation.get("ok"))
        report["isolation"] = isolation
        report["reasons"] = reasons
        report["passed"] = passed
        now = _now()
        with db_session() as session:
            row = LlmopsRubricCalibration(
                calibration_key=key,
                evaluator_model=str(evaluator_model or "")[:120],
                generator_model=str(generator_model or "")[:120],
                dataset_version_id=(
                    int(dataset_version_id)
                    if dataset_version_id is not None
                    else None
                ),
                sample_count=int(report.get("sample_count") or 0),
                agreement_rate=report.get("agreement_rate"),
                mae=report.get("mae"),
                winner_agreement=report.get("winner_agreement"),
                passed=passed,
                isolation_ok=bool(isolation.get("ok")),
                blind=bool(blind),
                visible_only=bool(visible_only),
                report_json=report,
                sample_ids_json=sample_ids,
                status="pending_review" if passed else "failed",
                created_at=now,
            )
            session.add(row)
            session.flush()
            return self._rubric_dict(row)

    def review_rubric_calibration(
        self,
        calibration_id: int,
        *,
        approve: bool,
        reviewer: str = "",
        note: str = "",
    ) -> dict[str, Any]:
        with db_session() as session:
            row = session.get(LlmopsRubricCalibration, int(calibration_id))
            if row is None:
                raise GameError(
                    "LLMOPS_CALIBRATION_NOT_FOUND", "校准记录不存在", 404
                )
            if approve and not bool(row.passed):
                raise GameError(
                    "LLMOPS_CALIBRATION_NOT_PASSED",
                    "校准未通过（失败关闭），不能人工批准",
                    422,
                )
            row.status = "approved" if approve else "rejected"
            row.reviewer = str(reviewer or "")[:80]
            row.review_note = str(note or "")[:300]
            row.reviewed_at = _now()
            session.flush()
            return self._rubric_dict(row)

    def get_rubric_calibration(self, calibration_id: int) -> dict[str, Any]:
        with db_session() as session:
            row = session.get(LlmopsRubricCalibration, int(calibration_id))
            if row is None:
                raise GameError(
                    "LLMOPS_CALIBRATION_NOT_FOUND", "校准记录不存在", 404
                )
            return self._rubric_dict(row)

    def list_rubric_calibrations(
        self, *, calibration_key: str = "", limit: int = 50
    ) -> dict[str, Any]:
        with db_session() as session:
            query = select(LlmopsRubricCalibration).order_by(
                LlmopsRubricCalibration.id.desc()
            )
            if calibration_key:
                query = query.where(
                    LlmopsRubricCalibration.calibration_key
                    == str(calibration_key)[:120]
                )
            rows = list(
                session.scalars(query.limit(max(1, min(int(limit), 200)))).all()
            )
            return {
                "schema_version": SCHEMA_VERSION,
                "items": [self._rubric_dict(row) for row in rows],
            }

    # ---------------- 在线 canary ----------------

    def _canary_thresholds(self, overrides: dict[str, Any] | None) -> dict[str, Any]:
        thresholds = {
            "min_samples_per_variant": int(
                settings.llmops_canary_min_samples_per_variant
            ),
            "max_score_drop": float(settings.llmops_canary_max_score_drop),
            "max_pass_rate_drop": float(
                settings.llmops_canary_max_pass_rate_drop
            ),
            "max_hard_fail_rate_increase": float(
                settings.llmops_canary_max_hard_fail_rate_increase
            ),
            "max_error_rate_increase": float(
                settings.llmops_canary_max_error_rate_increase
            ),
        }
        if isinstance(overrides, dict):
            for key, value in overrides.items():
                if key in thresholds and isinstance(value, (int, float)) and not isinstance(value, bool):
                    thresholds[key] = value
        return thresholds

    @staticmethod
    def _canary_dict(row: LlmopsCanaryExperiment) -> dict[str, Any]:
        return {
            "id": int(row.id),
            "experiment_id": str(row.experiment_id or ""),
            "baseline_version_id": (
                int(row.baseline_version_id)
                if row.baseline_version_id is not None
                else None
            ),
            "candidate_version_id": (
                int(row.candidate_version_id)
                if row.candidate_version_id is not None
                else None
            ),
            "baseline_label": str(row.baseline_label or "baseline"),
            "candidate_label": str(row.candidate_label or "candidate"),
            "traffic_percent": float(row.traffic_percent or 0.0),
            "thresholds": dict(row.thresholds_json or {}),
            "status": str(row.status or ""),
            "rollback_reason": str(row.rollback_reason or ""),
            "note": str(row.note or ""),
            "rolled_back_at": _iso(row.rolled_back_at),
            "promoted_at": _iso(row.promoted_at),
            "stopped_at": _iso(row.stopped_at),
            "created_at": _iso(row.created_at),
            "updated_at": _iso(row.updated_at),
        }

    def create_canary_experiment(
        self,
        experiment_id: str,
        *,
        traffic_percent: float | None = None,
        baseline_version_id: int | None = None,
        candidate_version_id: int | None = None,
        baseline_label: str = "baseline",
        candidate_label: str = "candidate",
        thresholds: dict[str, Any] | None = None,
        note: str = "",
    ) -> dict[str, Any]:
        key = str(experiment_id or "").strip()[:120]
        if not key:
            raise GameError("LLMOPS_CANARY_ID_INVALID", "实验标识不能为空", 422)
        traffic = float(
            traffic_percent
            if traffic_percent is not None
            else settings.llmops_canary_default_traffic_percent
        )
        if traffic < 0 or traffic > 100:
            raise GameError(
                "LLMOPS_CANARY_TRAFFIC_INVALID", "流量比例必须在 0–100", 422
            )
        now = _now()
        with db_session() as session:
            if baseline_version_id is not None:
                self._require_baseline(session, int(baseline_version_id))
            if candidate_version_id is not None:
                self._require_baseline(session, int(candidate_version_id))
            existing = session.scalar(
                select(LlmopsCanaryExperiment).where(
                    LlmopsCanaryExperiment.experiment_id == key
                )
            )
            if existing is not None:
                return self._canary_dict(existing)
            row = LlmopsCanaryExperiment(
                experiment_id=key,
                baseline_version_id=(
                    int(baseline_version_id)
                    if baseline_version_id is not None
                    else None
                ),
                candidate_version_id=(
                    int(candidate_version_id)
                    if candidate_version_id is not None
                    else None
                ),
                baseline_label=str(baseline_label or "baseline")[:64],
                candidate_label=str(candidate_label or "candidate")[:64],
                traffic_percent=traffic,
                thresholds_json=self._canary_thresholds(thresholds),
                status=CANARY_RUNNING,
                note=str(note or "")[:300],
                created_at=now,
                updated_at=now,
            )
            session.add(row)
            session.flush()
            return self._canary_dict(row)

    @staticmethod
    def _require_baseline(session, baseline_version_id: int) -> LlmopsBaselineVersion:
        row = session.get(LlmopsBaselineVersion, int(baseline_version_id))
        if row is None:
            raise GameError("LLMOPS_BASELINE_NOT_FOUND", "基线版本不存在", 404)
        return row

    def assign_canary(self, experiment_id: str, unit_id: int | str) -> dict[str, Any]:
        with db_session() as session:
            row = session.scalar(
                select(LlmopsCanaryExperiment).where(
                    LlmopsCanaryExperiment.experiment_id
                    == str(experiment_id or "")[:120]
                )
            )
            if row is None:
                raise GameError("LLMOPS_CANARY_NOT_FOUND", "canary 实验不存在", 404)
            result = assign_canary_variant(
                experiment_id=row.experiment_id,
                unit_id=unit_id,
                traffic_percent=float(row.traffic_percent or 0.0),
                status=str(row.status or CANARY_RUNNING),
                baseline_label=str(row.baseline_label or "baseline"),
                candidate_label=str(row.candidate_label or "candidate"),
            )
            result.update(
                {
                    "baseline_version_id": (
                        int(row.baseline_version_id)
                        if row.baseline_version_id is not None
                        else None
                    ),
                    "candidate_version_id": (
                        int(row.candidate_version_id)
                        if row.candidate_version_id is not None
                        else None
                    ),
                    "experiment_status": str(row.status or ""),
                }
            )
            return result

    def record_canary_observation(
        self,
        experiment_id: str,
        *,
        unit_id: int | str = "",
        variant: str = "",
        score: float | None = None,
        passed: bool | None = None,
        hard_failed: bool = False,
        error: bool = False,
        tokens: int = 0,
        cost_usd: float = 0.0,
        metrics: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        key = str(experiment_id or "")[:120]
        with db_session() as session:
            row = session.scalar(
                select(LlmopsCanaryExperiment).where(
                    LlmopsCanaryExperiment.experiment_id == key
                )
            )
            if row is None:
                raise GameError("LLMOPS_CANARY_NOT_FOUND", "canary 实验不存在", 404)
            resolved_variant = str(variant or "").strip()
            if not resolved_variant:
                assignment = assign_canary_variant(
                    experiment_id=row.experiment_id,
                    unit_id=unit_id,
                    traffic_percent=float(row.traffic_percent or 0.0),
                    status=str(row.status or CANARY_RUNNING),
                    baseline_label=str(row.baseline_label or "baseline"),
                    candidate_label=str(row.candidate_label or "candidate"),
                )
                resolved_variant = str(assignment["variant"])
            now = _now()
            observation = LlmopsCanaryObservation(
                experiment_id=key,
                variant=resolved_variant[:64],
                unit_id=str(unit_id or "")[:80],
                score=float(score) if isinstance(score, (int, float)) else None,
                passed=bool(passed) if passed is not None else None,
                hard_failed=bool(hard_failed),
                error=bool(error),
                tokens=int(tokens or 0),
                cost_usd=float(cost_usd or 0.0),
                metrics_json=dict(metrics or {}),
                created_at=now,
            )
            session.add(observation)
            session.flush()
            evaluation = self._evaluate_canary_session(session, row)
            if (
                evaluation.get("rollback")
                and str(row.status or "") == CANARY_RUNNING
            ):
                row.status = CANARY_ROLLED_BACK
                row.rollback_reason = ";".join(evaluation["breaches"])[:300]
                row.rolled_back_at = now
                row.updated_at = now
                session.flush()
            return {
                "schema_version": SCHEMA_VERSION,
                "observation_id": int(observation.id),
                "variant": resolved_variant,
                "experiment": self._canary_dict(row),
                "evaluation": evaluation,
            }

    def _evaluate_canary_session(
        self, session, row: LlmopsCanaryExperiment
    ) -> dict[str, Any]:
        observations = list(
            session.scalars(
                select(LlmopsCanaryObservation)
                .where(LlmopsCanaryObservation.experiment_id == row.experiment_id)
                .order_by(LlmopsCanaryObservation.id)
            ).all()
        )
        payload = [
            {
                "variant": item.variant,
                "score": item.score,
                "passed": item.passed,
                "hard_failed": bool(item.hard_failed),
                "error": bool(item.error),
                "tokens": int(item.tokens or 0),
                "cost_usd": float(item.cost_usd or 0.0),
            }
            for item in observations
        ]
        thresholds = self._canary_thresholds(row.thresholds_json)
        return evaluate_canary_rollback(
            payload,
            baseline_label=str(row.baseline_label or "baseline"),
            candidate_label=str(row.candidate_label or "candidate"),
            min_samples_per_variant=int(thresholds["min_samples_per_variant"]),
            max_score_drop=float(thresholds["max_score_drop"]),
            max_pass_rate_drop=float(thresholds["max_pass_rate_drop"]),
            max_hard_fail_rate_increase=float(
                thresholds["max_hard_fail_rate_increase"]
            ),
            max_error_rate_increase=float(
                thresholds["max_error_rate_increase"]
            ),
        )

    def evaluate_canary(self, experiment_id: str) -> dict[str, Any]:
        with db_session() as session:
            row = session.scalar(
                select(LlmopsCanaryExperiment).where(
                    LlmopsCanaryExperiment.experiment_id
                    == str(experiment_id or "")[:120]
                )
            )
            if row is None:
                raise GameError("LLMOPS_CANARY_NOT_FOUND", "canary 实验不存在", 404)
            evaluation = self._evaluate_canary_session(session, row)
            evaluation["experiment"] = self._canary_dict(row)
            return evaluation

    def get_canary_experiment(self, experiment_id: str) -> dict[str, Any]:
        with db_session() as session:
            row = session.scalar(
                select(LlmopsCanaryExperiment).where(
                    LlmopsCanaryExperiment.experiment_id
                    == str(experiment_id or "")[:120]
                )
            )
            if row is None:
                raise GameError("LLMOPS_CANARY_NOT_FOUND", "canary 实验不存在", 404)
            payload = self._canary_dict(row)
            payload["evaluation"] = self._evaluate_canary_session(session, row)
            return payload

    def list_canary_experiments(self, *, limit: int = 50) -> dict[str, Any]:
        with db_session() as session:
            rows = list(
                session.scalars(
                    select(LlmopsCanaryExperiment)
                    .order_by(LlmopsCanaryExperiment.id.desc())
                    .limit(max(1, min(int(limit), 200)))
                ).all()
            )
            return {
                "schema_version": SCHEMA_VERSION,
                "items": [self._canary_dict(row) for row in rows],
            }

    def promote_canary(self, experiment_id: str, *, note: str = "") -> dict[str, Any]:
        with db_session() as session:
            row = session.scalar(
                select(LlmopsCanaryExperiment).where(
                    LlmopsCanaryExperiment.experiment_id
                    == str(experiment_id or "")[:120]
                )
            )
            if row is None:
                raise GameError("LLMOPS_CANARY_NOT_FOUND", "canary 实验不存在", 404)
            if str(row.status or "") != CANARY_RUNNING:
                raise GameError(
                    "LLMOPS_CANARY_STATE_INVALID",
                    f"canary 当前状态 {row.status} 不能晋升",
                    409,
                )
            evaluation = self._evaluate_canary_session(session, row)
            if evaluation.get("insufficient_samples"):
                raise GameError(
                    "LLMOPS_CANARY_INSUFFICIENT_SAMPLES",
                    "样本不足，不能晋升",
                    422,
                )
            if evaluation.get("rollback"):
                raise GameError(
                    "LLMOPS_CANARY_ROLLBACK_REQUIRED",
                    "候选指标越界，不能晋升",
                    422,
                )
            now = _now()
            row.status = CANARY_PROMOTED
            row.promoted_at = now
            row.updated_at = now
            if note:
                row.note = str(note)[:300]
            session.flush()
            return self._canary_dict(row)

    def stop_canary(self, experiment_id: str, *, note: str = "") -> dict[str, Any]:
        with db_session() as session:
            row = session.scalar(
                select(LlmopsCanaryExperiment).where(
                    LlmopsCanaryExperiment.experiment_id
                    == str(experiment_id or "")[:120]
                )
            )
            if row is None:
                raise GameError("LLMOPS_CANARY_NOT_FOUND", "canary 实验不存在", 404)
            if str(row.status or "") == CANARY_RUNNING:
                now = _now()
                row.status = CANARY_STOPPED
                row.stopped_at = now
                row.updated_at = now
                if note:
                    row.note = str(note)[:300]
                session.flush()
            return self._canary_dict(row)

    # ---------------- 持久化评测任务 + 额度排队 ----------------

    @staticmethod
    def _eval_job_dict(row: LlmopsEvalJob) -> dict[str, Any]:
        return {
            "id": int(row.id),
            "kind": str(row.kind or ""),
            "status": str(row.status or ""),
            "attempts": int(row.attempts or 0),
            "max_attempts": int(row.max_attempts or 0),
            "priority": int(row.priority or 0),
            "quota_tokens": int(row.quota_tokens or 0),
            "quota_cost_usd": float(row.quota_cost_usd or 0.0),
            "quota_reason": str(row.quota_reason or ""),
            "last_error": str(row.last_error or ""),
            "payload": dict(row.payload_json or {}),
            "result": (
                dict(row.result_json) if isinstance(row.result_json, dict) else None
            ),
            "idempotency_key": row.idempotency_key,
            "available_at": _iso(row.available_at),
            "locked_by": row.locked_by,
            "locked_at": _iso(row.locked_at),
            "created_at": _iso(row.created_at),
            "updated_at": _iso(row.updated_at),
        }

    def _spent_since(self, since: datetime) -> dict[str, float]:
        if self.usage_provider is not None:
            raw = self.usage_provider(since) or {}
            return {
                "tokens": int(raw.get("tokens") or raw.get("total_tokens") or 0),
                "cost_usd": float(raw.get("cost_usd") or 0.0),
            }
        from app.application.llm_usage_service import summarize_llm_usage

        summary = summarize_llm_usage(since=since) if callable(summarize_llm_usage) else {}
        if not isinstance(summary, dict):
            summary = {}
        return {
            "tokens": int(summary.get("total_tokens") or 0),
            "cost_usd": float(summary.get("cost_usd") or 0.0),
        }

    def _quota_decision(
        self, *, quota_tokens: int, quota_cost_usd: float
    ) -> dict[str, Any]:
        now = datetime.now(timezone.utc)
        day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        spent = self._spent_since(day_start)
        decision = evaluate_eval_quota(
            spent_tokens=spent["tokens"],
            spent_cost_usd=spent["cost_usd"],
            quota_tokens=int(quota_tokens or 0),
            quota_cost_usd=float(quota_cost_usd or 0.0),
        )
        decision["window"] = "day"
        decision["window_start"] = day_start.isoformat(timespec="seconds")
        return decision

    def enqueue_eval_job(
        self,
        kind: str,
        payload: dict[str, Any] | None = None,
        *,
        priority: int = 100,
        max_attempts: int = 3,
        quota_tokens: int = 0,
        quota_cost_usd: float = 0.0,
        idempotency_key: str = "",
        delay_seconds: int = 0,
    ) -> dict[str, Any]:
        normalized_kind = str(kind or "").strip()[:64]
        if not normalized_kind:
            raise GameError("LLMOPS_EVAL_JOB_KIND_INVALID", "任务类型不能为空", 422)
        key = str(idempotency_key or "").strip()[:128] or None
        now = _now()
        with db_session() as session:
            if key:
                existing = session.scalar(
                    select(LlmopsEvalJob).where(
                        LlmopsEvalJob.idempotency_key == key
                    )
                )
                if existing is not None:
                    view = self._eval_job_dict(existing)
                    view["reused"] = True
                    return view
            quota = self._quota_decision(
                quota_tokens=quota_tokens, quota_cost_usd=quota_cost_usd
            )
            status = EVAL_JOB_QUEUED if quota["allowed"] else EVAL_JOB_WAITING_QUOTA
            available_at = now + timedelta(seconds=max(0, int(delay_seconds or 0)))
            if not quota["allowed"]:
                available_at = now + timedelta(
                    seconds=max(
                        1, int(settings.llmops_eval_quota_retry_seconds or 60)
                    )
                )
            row = LlmopsEvalJob(
                kind=normalized_kind,
                payload_json=dict(payload or {}),
                status=status,
                attempts=0,
                max_attempts=max(1, int(max_attempts or 3)),
                priority=int(priority or 100),
                quota_tokens=max(0, int(quota_tokens or 0)),
                quota_cost_usd=max(0.0, float(quota_cost_usd or 0.0)),
                quota_reason=";".join(quota["reasons"])[:300],
                last_error="",
                result_json=None,
                idempotency_key=key,
                available_at=available_at,
                created_at=now,
                updated_at=now,
            )
            try:
                with session.begin_nested():
                    session.add(row)
                    session.flush()
            except IntegrityError:
                if not key:
                    raise
                existing = session.scalar(
                    select(LlmopsEvalJob).where(
                        LlmopsEvalJob.idempotency_key == key
                    )
                )
                if existing is None:
                    raise
                view = self._eval_job_dict(existing)
                view["reused"] = True
                return view
            view = self._eval_job_dict(row)
            view["reused"] = False
            view["quota_decision"] = quota
            return view

    def get_eval_job(self, job_id: int) -> dict[str, Any]:
        with db_session() as session:
            row = session.get(LlmopsEvalJob, int(job_id))
            if row is None:
                raise GameError("LLMOPS_EVAL_JOB_NOT_FOUND", "评测任务不存在", 404)
            return self._eval_job_dict(row)

    def list_eval_jobs(
        self, *, status: str = "", kind: str = "", limit: int = 50
    ) -> dict[str, Any]:
        with db_session() as session:
            query = select(LlmopsEvalJob).order_by(LlmopsEvalJob.id.desc())
            if status:
                query = query.where(
                    LlmopsEvalJob.status == str(status)[:24]
                )
            if kind:
                query = query.where(LlmopsEvalJob.kind == str(kind)[:64])
            rows = list(
                session.scalars(query.limit(max(1, min(int(limit), 200)))).all()
            )
            return {
                "schema_version": SCHEMA_VERSION,
                "items": [self._eval_job_dict(row) for row in rows],
            }

    def cancel_eval_job(self, job_id: int) -> dict[str, Any]:
        with db_session() as session:
            row = session.get(LlmopsEvalJob, int(job_id))
            if row is None:
                raise GameError("LLMOPS_EVAL_JOB_NOT_FOUND", "评测任务不存在", 404)
            if str(row.status) in {EVAL_JOB_QUEUED, EVAL_JOB_WAITING_QUOTA}:
                row.status = EVAL_JOB_CANCELLED
                row.quota_reason = ""
                row.locked_by = None
                row.locked_at = None
                row.updated_at = _now()
                session.flush()
            elif str(row.status) == EVAL_JOB_PROCESSING:
                raise GameError(
                    "LLMOPS_EVAL_JOB_IN_PROGRESS",
                    "任务执行中，暂不支持强制取消",
                    409,
                )
            return self._eval_job_dict(row)

    def _recover_stale_eval_jobs(self, session, now: datetime) -> int:
        rows = list(
            session.scalars(
                select(LlmopsEvalJob).where(
                    LlmopsEvalJob.status == EVAL_JOB_PROCESSING
                )
            ).all()
        )
        recovered = 0
        for row in rows:
            locked = _as_utc(row.locked_at) or _as_utc(row.updated_at) or _as_utc(row.created_at)
            timeout = int(
                (row.payload_json or {}).get("timeout_seconds") or 300
            )
            if locked is not None and now - locked < timedelta(seconds=timeout):
                continue
            row.locked_by = None
            row.locked_at = None
            row.updated_at = now
            if int(row.attempts or 0) >= int(row.max_attempts or 1):
                row.status = EVAL_JOB_FAILED
                row.last_error = "任务租约过期且已达最大尝试次数"
            else:
                row.status = EVAL_JOB_QUEUED
                row.last_error = "租约过期，重新排队"
            recovered += 1
        return recovered

    def _refresh_waiting_jobs(self, session, now: datetime) -> None:
        rows = list(
            session.scalars(
                select(LlmopsEvalJob).where(
                    LlmopsEvalJob.status == EVAL_JOB_WAITING_QUOTA,
                    LlmopsEvalJob.available_at <= now,
                )
            ).all()
        )
        for row in rows:
            quota = self._quota_decision(
                quota_tokens=int(row.quota_tokens or 0),
                quota_cost_usd=float(row.quota_cost_usd or 0.0),
            )
            if quota["allowed"]:
                row.status = EVAL_JOB_QUEUED
                row.quota_reason = ""
                row.updated_at = now
            else:
                row.quota_reason = ";".join(quota["reasons"])[:300]
                row.available_at = now + timedelta(
                    seconds=max(1, int(settings.llmops_eval_quota_retry_seconds or 60))
                )
                row.updated_at = now

    def run_once_eval_job(
        self,
        executor: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
        *,
        worker_id: str | None = None,
    ) -> dict[str, Any] | None:
        """认领并执行一条评测任务；额度不足的任务保持 waiting_quota 排队。"""
        resolved_worker = worker_id or (
            f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"
        )
        now = _now()
        with db_session() as session:
            self._recover_stale_eval_jobs(session, now)
            self._refresh_waiting_jobs(session, now)
            session.flush()
            candidates = list(
                session.scalars(
                    select(LlmopsEvalJob)
                    .where(
                        LlmopsEvalJob.status == EVAL_JOB_QUEUED,
                        LlmopsEvalJob.available_at <= now,
                    )
                    .order_by(
                        LlmopsEvalJob.priority.asc(), LlmopsEvalJob.id.asc()
                    )
                    .limit(20)
                ).all()
            )
            claimed_data: dict[str, Any] | None = None
            for candidate in candidates:
                quota = self._quota_decision(
                    quota_tokens=int(candidate.quota_tokens or 0),
                    quota_cost_usd=float(candidate.quota_cost_usd or 0.0),
                )
                if not quota["allowed"]:
                    candidate.status = EVAL_JOB_WAITING_QUOTA
                    candidate.quota_reason = ";".join(quota["reasons"])[:300]
                    candidate.available_at = now + timedelta(
                        seconds=max(
                            1,
                            int(settings.llmops_eval_quota_retry_seconds or 60),
                        )
                    )
                    candidate.updated_at = now
                    continue
                next_attempt = int(candidate.attempts or 0) + 1
                result = session.execute(
                    update(LlmopsEvalJob)
                    .where(
                        LlmopsEvalJob.id == candidate.id,
                        LlmopsEvalJob.status == EVAL_JOB_QUEUED,
                    )
                    .values(
                        status=EVAL_JOB_PROCESSING,
                        attempts=next_attempt,
                        locked_by=resolved_worker,
                        locked_at=now,
                        updated_at=now,
                        quota_reason="",
                    )
                )
                if result.rowcount == 0:
                    continue
                claimed_data = {
                    "job_id": int(candidate.id),
                    "kind": str(candidate.kind or ""),
                    "payload": dict(candidate.payload_json or {}),
                    "attempts": next_attempt,
                    "max_attempts": int(candidate.max_attempts or 1),
                }
                break
            if claimed_data is None:
                return None
            job_id = int(claimed_data["job_id"])
            kind = str(claimed_data["kind"])
            payload = dict(claimed_data["payload"])
            attempts = int(claimed_data["attempts"])
            max_attempts = int(claimed_data["max_attempts"])
        return self._execute_claimed_eval_job(
            job_id=job_id,
            kind=kind,
            payload=payload,
            attempts=attempts,
            max_attempts=max_attempts,
            executor=executor,
        )

    def _execute_claimed_eval_job(
        self,
        *,
        job_id: int,
        kind: str,
        payload: dict[str, Any],
        attempts: int,
        max_attempts: int,
        executor: Callable[[dict[str, Any]], dict[str, Any]] | None,
    ) -> dict[str, Any] | None:
        try:
            if executor is None:
                output = self._run_default_executor(kind, payload)
            else:
                output = executor(payload)
            if not isinstance(output, dict):
                output = {"result": output}
        except Exception as exc:  # noqa: BLE001 - 失败进入有界重试
            with db_session() as session:
                row = session.get(LlmopsEvalJob, job_id)
                if row is None:
                    return None
                row.locked_by = None
                row.locked_at = None
                row.last_error = str(exc)[:600]
                row.updated_at = _now()
                if attempts >= max_attempts:
                    row.status = EVAL_JOB_FAILED
                else:
                    row.status = EVAL_JOB_QUEUED
                    row.available_at = _now()
                session.flush()
                return self._eval_job_dict(row)
        with db_session() as session:
            row = session.get(LlmopsEvalJob, job_id)
            if row is None:
                return None
            row.status = EVAL_JOB_DONE
            row.result_json = output
            row.last_error = ""
            row.locked_by = None
            row.locked_at = None
            row.updated_at = _now()
            session.flush()
            return self._eval_job_dict(row)

    def run_eval_job_by_id(
        self,
        job_id: int,
        executor: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
        *,
        worker_id: str | None = None,
    ) -> dict[str, Any] | None:
        """受控同步路径：仅当指定任务仍处于 queued 且额度允许时领取执行。"""
        resolved_worker = worker_id or (
            f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"
        )
        now = _now()
        with db_session() as session:
            row = session.get(LlmopsEvalJob, int(job_id))
            if row is None:
                return None
            if str(row.status) == EVAL_JOB_DONE and isinstance(row.result_json, dict):
                return self._eval_job_dict(row)
            if str(row.status) != EVAL_JOB_QUEUED:
                return None
            quota = self._quota_decision(
                quota_tokens=int(row.quota_tokens or 0),
                quota_cost_usd=float(row.quota_cost_usd or 0.0),
            )
            if not quota["allowed"]:
                row.status = EVAL_JOB_WAITING_QUOTA
                row.quota_reason = ";".join(quota["reasons"])[:300]
                row.available_at = now + timedelta(
                    seconds=max(1, int(settings.llmops_eval_quota_retry_seconds or 60))
                )
                row.updated_at = now
                session.flush()
                return self._eval_job_dict(row)
            next_attempt = int(row.attempts or 0) + 1
            kind = str(row.kind or "")
            payload = dict(row.payload_json or {})
            max_attempts = int(row.max_attempts or 1)
            claimed = session.execute(
                update(LlmopsEvalJob)
                .where(
                    LlmopsEvalJob.id == int(job_id),
                    LlmopsEvalJob.status == EVAL_JOB_QUEUED,
                )
                .values(
                    status=EVAL_JOB_PROCESSING,
                    attempts=next_attempt,
                    locked_by=resolved_worker,
                    locked_at=now,
                    updated_at=now,
                    quota_reason="",
                )
            )
            if claimed.rowcount == 0:
                return None
            attempts = next_attempt
        return self._execute_claimed_eval_job(
            job_id=int(job_id),
            kind=kind,
            payload=payload,
            attempts=attempts,
            max_attempts=max_attempts,
            executor=executor,
        )

    def _run_default_executor(self, kind: str, payload: dict[str, Any]) -> dict[str, Any]:
        if kind in {"noop", "echo"}:
            return {"ok": True, "payload": payload}
        if kind == "calibration_report":
            from app.application.flywheel_calibration_service import calibrate_baselines

            report = calibrate_baselines()
            return {"ok": True, "summary": report.get("summary") or {}}
        if kind == "canary_evaluate":
            experiment_id = str(payload.get("experiment_id") or "")
            return {"ok": True, "evaluation": self.evaluate_canary(experiment_id)}
        raise GameError(
            "LLMOPS_EVAL_EXECUTOR_NOT_FOUND", f"未注册评测执行器：{kind}", 422
        )

    # ---------------- 阈值复核 ----------------

    def record_threshold_review(
        self,
        *,
        calibration_report: dict[str, Any] | None = None,
        approve: bool = False,
        baseline_key: str = "all",
        note: str = "",
        reviewer: str = "",
    ) -> dict[str, Any]:
        if calibration_report is None:
            from app.application.flywheel_calibration_service import calibrate_baselines

            calibration_report = calibrate_baselines()
        changes = build_threshold_changes(calibration_report)
        result = apply_threshold_changes(
            changes, approve=approve, note=note, reviewer=reviewer
        )
        now = _now()
        with db_session() as session:
            row = LlmopsThresholdReview(
                baseline_key=str(baseline_key or "all")[:64],
                calibration_snapshot_json={
                    "generated_at": calibration_report.get("generated_at"),
                    "summary": calibration_report.get("summary") or {},
                },
                changes_json=changes,
                decision=str(result["decision"])[:24],
                note=str(note or "")[:300],
                reviewer=str(reviewer or "")[:80],
                created_at=now,
            )
            session.add(row)
            session.flush()
            payload = dict(result)
            payload.update(
                {
                    "schema_version": "llmops_service.v1",
                    "id": int(row.id),
                    "baseline_key": str(row.baseline_key),
                    "authoritative_overrides": self._threshold_overrides(changes)
                    if result["decision"] == "applied"
                    else {},
                    "created_at": _iso(row.created_at),
                }
            )
            return payload

    @staticmethod
    def _threshold_overrides(
        changes: list[dict[str, Any]],
    ) -> dict[str, dict[str, Any]]:
        overrides: dict[str, dict[str, Any]] = {}
        for item in changes:
            baseline = str(item.get("baseline") or "")
            key = str(item.get("threshold_key") or item.get("metric") or "")
            if not baseline or not key:
                continue
            overrides.setdefault(baseline, {})[key] = {
                "metric": item.get("metric"),
                "current_threshold": item.get("current_threshold"),
                "suggested_threshold": item.get("suggested_threshold"),
                "basis": item.get("basis"),
            }
        return overrides

    def list_threshold_reviews(self, *, limit: int = 50) -> dict[str, Any]:
        with db_session() as session:
            rows = list(
                session.scalars(
                    select(LlmopsThresholdReview)
                    .order_by(LlmopsThresholdReview.id.desc())
                    .limit(max(1, min(int(limit), 200)))
                ).all()
            )
            return {
                "schema_version": SCHEMA_VERSION,
                "items": [
                    {
                        "id": int(row.id),
                        "baseline_key": str(row.baseline_key or ""),
                        "decision": str(row.decision or ""),
                        "changes": list(row.changes_json or []),
                        "note": str(row.note or ""),
                        "reviewer": str(row.reviewer or ""),
                        "calibration_snapshot": dict(
                            row.calibration_snapshot_json or {}
                        ),
                        "created_at": _iso(row.created_at),
                    }
                    for row in rows
                ],
            }
