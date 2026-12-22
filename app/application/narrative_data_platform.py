"""叙事质量中台·数据子中台：制品、评测、复评血缘与脱敏经验卡持久化。

边界：
- 只负责存取与去重聚合，不做评测判断；
- 报告与元数据 JSON 化保存，保留 rubric/prompt/model 版本；
- 经验卡只存脱敏后的结构经验，不存故事专名与具体情节。
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from sqlalchemy import func, select

from app.domain.narrative_quality_platform import PLATFORM_SCHEMA_VERSION
from app.infrastructure.db.models import (
    NarrativeArtifact,
    NarrativeEvaluation,
    NarrativeExperience,
    utcnow,
)
from app.infrastructure.db.session import db_session


def _digest(text: str) -> str:
    return hashlib.sha256(str(text or "").encode("utf-8")).hexdigest()


def _iso(value: Any) -> str:
    return value.isoformat() if getattr(value, "isoformat", None) else str(value or "")


class NarrativeDataPlatform:
    """数据子中台服务；可单独被其它评测/分析子中台复用。"""

    def store_artifact(
        self,
        markdown: str,
        *,
        title: str = "",
        source: str = "uploaded_markdown",
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        content = str(markdown or "")
        digest = _digest(content)
        meta = dict(metadata or {})
        with db_session() as session:
            artifact = NarrativeArtifact(
                title=str(title or meta.get("title") or "")[:200],
                source=str(source or "uploaded_markdown")[:64],
                content_md=content,
                content_hash=digest,
                metadata_json=meta,
            )
            session.add(artifact)
            session.flush()
            return self._artifact_dict(artifact, include_content=False)

    def get_artifact(
        self, artifact_id: int, *, include_content: bool = True
    ) -> dict[str, Any] | None:
        with db_session() as session:
            artifact = session.get(NarrativeArtifact, artifact_id)
            if artifact is None:
                return None
            return self._artifact_dict(artifact, include_content=include_content)

    def list_artifacts(self, limit: int = 50) -> list[dict[str, Any]]:
        with db_session() as session:
            rows = list(
                session.scalars(
                    select(NarrativeArtifact)
                    .order_by(NarrativeArtifact.id.desc())
                    .limit(max(1, min(limit, 200)))
                ).all()
            )
            return [self._artifact_dict(row, include_content=False) for row in rows]

    def save_evaluation(
        self,
        artifact_id: int,
        report: dict[str, Any],
        *,
        previous_evaluation_id: int | None = None,
        status: str = "completed",
        model: str = "",
        prompt_version: str = "",
        experiences: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        safe_report = json.loads(json.dumps(report, ensure_ascii=False))
        with db_session() as session:
            evaluation = NarrativeEvaluation(
                artifact_id=artifact_id,
                previous_evaluation_id=previous_evaluation_id,
                status=status,
                rubric_version=str(
                    safe_report.get("rubric_version") or "narrative_quality.v1"
                ),
                prompt_version=str(
                    prompt_version or safe_report.get("prompt_version") or ""
                )[:64],
                model=str(model or safe_report.get("model") or "")[:100],
                score=int(safe_report.get("overall", {}).get("score") or 0),
                passed=bool(safe_report.get("overall", {}).get("passed")),
                report_json=safe_report,
            )
            session.add(evaluation)
            session.flush()
            evaluation_id = evaluation.id
            safe_report["evaluation_id"] = evaluation_id
            evaluation.report_json = json.loads(
                json.dumps(safe_report, ensure_ascii=False)
            )
            stored_cards = self._upsert_experiences(
                session,
                evaluation_id=evaluation_id,
                artifact_id=artifact_id,
                cards=experiences if experiences is not None else [],
            )
            return {
                "evaluation_id": evaluation_id,
                "artifact_id": artifact_id,
                "previous_evaluation_id": previous_evaluation_id,
                "status": status,
                "score": int(evaluation.score),
                "passed": bool(evaluation.passed),
                "rubric_version": evaluation.rubric_version,
                "prompt_version": evaluation.prompt_version,
                "model": evaluation.model,
                "created_at": _iso(evaluation.created_at or utcnow()),
                "experiences_stored": stored_cards,
                "report": safe_report,
            }

    def get_evaluation(self, evaluation_id: int) -> dict[str, Any] | None:
        with db_session() as session:
            row = session.get(NarrativeEvaluation, evaluation_id)
            if row is None:
                return None
            return self._evaluation_dict(row)

    def attach_report_section(
        self, evaluation_id: int, key: str, value: Any
    ) -> dict[str, Any] | None:
        """给已存评测报告追加结构化上下文（如自动改写/复评血缘），保留原报告。"""
        with db_session() as session:
            row = session.get(NarrativeEvaluation, evaluation_id)
            if row is None:
                return None
            report = dict(row.report_json or {})
            report[str(key)] = value
            row.report_json = json.loads(
                json.dumps(report, ensure_ascii=False)
            )
            session.flush()
            return self._evaluation_dict(row)

    def list_evaluations(
        self, *, artifact_id: int | None = None, limit: int = 50
    ) -> list[dict[str, Any]]:
        with db_session() as session:
            query = select(NarrativeEvaluation).order_by(NarrativeEvaluation.id.desc())
            if artifact_id is not None:
                query = query.where(NarrativeEvaluation.artifact_id == artifact_id)
            rows = list(session.scalars(query.limit(max(1, min(limit, 200)))).all())
            return [self._evaluation_dict(row) for row in rows]

    def list_experiences(
        self,
        *,
        dimension: str | None = None,
        status: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        with db_session() as session:
            query = select(NarrativeExperience).order_by(
                NarrativeExperience.occurrences.desc(),
                NarrativeExperience.id.desc(),
            )
            if dimension:
                query = query.where(NarrativeExperience.dimension == dimension)
            if status:
                query = query.where(NarrativeExperience.status == status)
            rows = list(session.scalars(query.limit(max(1, min(limit, 500)))).all())
            return [self._experience_dict(row) for row in rows]

    def summary(self) -> dict[str, Any]:
        """数据子中台总览：样本量、通过率、平均分与经验卡状态分布。"""
        with db_session() as session:
            artifact_count = int(
                session.scalar(select(func.count()).select_from(NarrativeArtifact)) or 0
            )
            eval_rows = list(
                session.scalars(
                    select(NarrativeEvaluation).order_by(NarrativeEvaluation.id.desc())
                ).all()
            )
            experience_rows = list(
                session.scalars(select(NarrativeExperience)).all()
            )
        scores = [int(row.score or 0) for row in eval_rows]
        status_counts: dict[str, int] = {}
        for row in experience_rows:
            status_counts[row.status] = status_counts.get(row.status, 0) + 1
        return {
            "schema_version": PLATFORM_SCHEMA_VERSION,
            "artifacts": artifact_count,
            "evaluations": len(eval_rows),
            "evaluations_passed": sum(1 for row in eval_rows if bool(row.passed)),
            "pass_rate": (
                round(
                    sum(1 for row in eval_rows if bool(row.passed)) / len(eval_rows),
                    3,
                )
                if eval_rows
                else 0.0
            ),
            "average_score": round(sum(scores) / len(scores), 1) if scores else None,
            "revision_linked_evaluations": sum(
                1 for row in eval_rows if row.previous_evaluation_id is not None
            ),
            "experiences": len(experience_rows),
            "experience_status_counts": dict(sorted(status_counts.items())),
            "latest_evaluation": (
                self._evaluation_dict(eval_rows[0]) if eval_rows else None
            ),
        }

    def create_experience(
        self,
        *,
        dimension: str,
        pattern: str,
        principle: str,
        constraint_text: str = "",
        check_hint: str = "",
        pattern_key: str = "",
        status: str = "candidate",
        source: str = "curated",
    ) -> dict[str, Any]:
        """人工沉淀脱敏经验卡；按维度/模式/约束指纹幂等去重。"""
        from app.domain.narrative_quality_platform import (
            EXPERIENCE_STATUSES,
            RUBRIC_DIMENSIONS,
        )

        valid_dimensions = {item["id"] for item in RUBRIC_DIMENSIONS}
        dim = str(dimension or "narrative_craft").strip()
        if dim not in valid_dimensions:
            return {"error": "invalid_dimension", "message": f"无效维度：{dim}"}
        if status not in EXPERIENCE_STATUSES:
            return {"error": "invalid_status", "message": f"无效状态：{status}"}
        pattern_text = str(pattern or "").strip()
        principle_text = str(principle or "").strip()
        constraint_value = str(constraint_text or "").strip()
        if not pattern_text or not principle_text:
            return {"error": "invalid_input", "message": "pattern 与 principle 不能为空"}
        key = str(pattern_key or "").strip() or dim + "_" + _digest(pattern_text)[:12]
        fingerprint = _digest(
            " ".join([principle_text, constraint_value]).strip()
        )[:32]
        now = utcnow()
        with db_session() as session:
            existing = session.scalar(
                select(NarrativeExperience).where(
                    NarrativeExperience.dimension == dim,
                    NarrativeExperience.pattern_key == key[:96],
                    NarrativeExperience.constraint_fingerprint == fingerprint,
                )
            )
            if existing is not None:
                return {**self._experience_dict(existing), "created": False}
            history = []
            if status != "candidate":
                history.append(
                    {
                        "from": "",
                        "to": status,
                        "note": "manual creation",
                        "at": now.isoformat(),
                    }
                )
            row = NarrativeExperience(
                evaluation_id=None,
                artifact_id=None,
                source=str(source or "curated")[:24],
                dimension=dim,
                pattern_key=key[:96],
                constraint_fingerprint=fingerprint,
                pattern=pattern_text,
                principle=principle_text,
                constraint_text=constraint_value,
                check_hint=str(check_hint or "").strip(),
                occurrences=1,
                status=status,
                review_history_json=history,
                created_at=now,
                updated_at=now,
            )
            session.add(row)
            session.flush()
            return {**self._experience_dict(row), "created": True}

    def update_experience_status(
        self, experience_id: int, status: str, note: str = ""
    ) -> dict[str, Any] | None:
        from app.domain.narrative_quality_platform import (
            EXPERIENCE_STATUSES,
            can_transition_experience_status,
        )

        if status not in EXPERIENCE_STATUSES:
            return {
                "error": "invalid_status",
                "message": f"无效经验状态：{status}",
            }
        with db_session() as session:
            row = session.get(NarrativeExperience, experience_id)
            if row is None:
                return None
            current = str(row.status or "candidate")
            if not can_transition_experience_status(current, status):
                return {
                    "error": "invalid_transition",
                    "message": f"不允许从 {current} 直接变更为 {status}",
                }
            if current != status:
                history = list(row.review_history_json or [])
                history.append(
                    {
                        "from": current,
                        "to": status,
                        "note": str(note or "")[:500],
                        "at": utcnow().isoformat(),
                    }
                )
                row.review_history_json = history
                row.status = status
                row.updated_at = utcnow()
            session.flush()
            return self._experience_dict(row)

    def apply_experience_rollout(
        self,
        experience_ids: list[int],
        decision: str,
        reason: str = "",
    ) -> dict[str, Any]:
        """按回归决策批量推进经验卡生命周期（promote/rollback/reject）。

        promote：candidate → validated → active，validated → active，active 保持；
        rollback：active → retired，validated → candidate；
        reject：不改状态，只返回建议结果。
        """
        from app.domain.narrative_quality_platform import (
            can_transition_experience_status,
        )

        normalized = str(decision or "").lower()
        if normalized not in {"promote", "reject", "rollback"}:
            return {"error": "invalid_decision", "message": f"无效决策：{decision}"}
        unique_ids: list[int] = []
        for raw in experience_ids or []:
            value = int(raw or 0)
            if value > 0 and value not in unique_ids:
                unique_ids.append(value)
        note = f"rollout {normalized}: {str(reason or '')[:400]}"
        rows_out: list[dict[str, Any]] = []
        updated_count = 0
        with db_session() as session:
            for experience_id in unique_ids:
                row = session.get(NarrativeExperience, experience_id)
                if row is None:
                    rows_out.append(
                        {
                            "experience_id": experience_id,
                            "found": False,
                            "applied": False,
                            "skipped_reason": "not_found",
                        }
                    )
                    continue
                before = str(row.status or "candidate")
                steps: list[str] = []
                if normalized == "promote":
                    if before == "candidate":
                        steps = ["validated", "active"]
                    elif before == "validated":
                        steps = ["active"]
                elif normalized == "rollback":
                    if before == "active":
                        steps = ["retired"]
                    elif before == "validated":
                        steps = ["candidate"]
                applied_steps: list[str] = []
                for target in steps:
                    if not can_transition_experience_status(row.status, target):
                        continue
                    history = list(row.review_history_json or [])
                    history.append(
                        {
                            "from": row.status,
                            "to": target,
                            "note": note,
                            "at": utcnow().isoformat(),
                        }
                    )
                    row.review_history_json = history
                    row.status = target
                    row.updated_at = utcnow()
                    applied_steps.append(target)
                if applied_steps:
                    updated_count += 1
                skipped_reason = ""
                if not applied_steps:
                    if normalized == "reject":
                        skipped_reason = "decision_reject"
                    elif row.status == "active" and normalized == "promote":
                        skipped_reason = "already_active"
                    else:
                        skipped_reason = f"no_transition_from_{row.status}"
                rows_out.append(
                    {
                        "experience_id": experience_id,
                        "found": True,
                        "before": before,
                        "after": row.status,
                        "applied": bool(applied_steps),
                        "applied_steps": applied_steps,
                        "skipped_reason": skipped_reason,
                    }
                )
        return {
            "decision": normalized,
            "updated": updated_count,
            "items": rows_out,
        }

    def calibration_export(
        self,
        *,
        limit: int = 50,
        include_markdown: bool = True,
        unique_titles: bool = True,
    ) -> dict[str, Any]:
        """导出人工校准样本（跨故事留出集）；每条带模型评分/问题与故事原文。"""
        with db_session() as session:
            eval_rows = list(
                session.scalars(
                    select(NarrativeEvaluation).order_by(
                        NarrativeEvaluation.id.desc()
                    )
                ).all()
            )
            artifact_ids = {row.artifact_id for row in eval_rows}
            artifacts = {
                row.id: row
                for row in session.scalars(
                    select(NarrativeArtifact).where(
                        NarrativeArtifact.id.in_(artifact_ids)
                    )
                ).all()
            } if artifact_ids else {}
        items: list[dict[str, Any]] = []
        seen_titles: set[str] = set()
        for row in eval_rows:
            artifact = artifacts.get(row.artifact_id)
            title = (
                artifact.title
                if artifact is not None and artifact.title
                else str((row.report_json or {}).get("story", {}).get("title") or "")
            )
            if unique_titles:
                key = title.strip() or f"artifact:{row.artifact_id}"
                if key in seen_titles:
                    continue
                seen_titles.add(key)
            report = row.report_json if isinstance(row.report_json, dict) else {}
            overall = report.get("overall") if isinstance(report.get("overall"), dict) else {}
            llm = report.get("llm") if isinstance(report.get("llm"), dict) else {}
            dims = llm.get("dimensions") if isinstance(llm.get("dimensions"), dict) else {}
            item: dict[str, Any] = {
                "evaluation_id": row.id,
                "artifact_id": row.artifact_id,
                "title": title,
                "score": overall.get("score", row.score),
                "passed": bool(overall.get("passed", row.passed)),
                "rubric_version": row.rubric_version,
                "prompt_version": row.prompt_version,
                "llm_status": llm.get("status") or "",
                "llm_model": llm.get("model") or row.model,
                "dimensions": {
                    key: value.get("score")
                    for key, value in dims.items()
                    if isinstance(value, dict)
                },
                "findings": [
                    {
                        "code": finding.get("code"),
                        "severity": finding.get("severity"),
                        "dimension": finding.get("dimension"),
                        "title": finding.get("title"),
                    }
                    for finding in (report.get("findings") or [])
                    if isinstance(finding, dict)
                ],
                "revision_brief_count": len(report.get("revision_brief") or []),
                "human_review": {
                    "quality_score": None,
                    "preferred": None,
                    "notes": "",
                    "reviewer": "",
                },
                "created_at": _iso(row.created_at),
            }
            if include_markdown and artifact is not None:
                item["story_markdown"] = artifact.content_md
            items.append(item)
            if len(items) >= max(1, min(int(limit), 200)):
                break
        return {
            "schema_version": "narrative_calibration_export.v1",
            "generated_at": utcnow().isoformat(),
            "unique_titles": bool(unique_titles),
            "include_markdown": bool(include_markdown),
            "items": items,
        }

    def evaluation_trend(self, limit: int = 50) -> dict[str, Any]:
        """按时间正序返回最近评测点，供趋势视图使用。"""
        with db_session() as session:
            rows = list(
                session.scalars(
                    select(NarrativeEvaluation).order_by(
                        NarrativeEvaluation.id.asc()
                    )
                ).all()
            )
            selected = rows[-max(1, min(limit, 500)) :]
            artifact_ids = {row.artifact_id for row in selected}
            artifacts = {
                row.id: row
                for row in session.scalars(
                    select(NarrativeArtifact).where(
                        NarrativeArtifact.id.in_(artifact_ids)
                    )
                ).all()
            } if artifact_ids else {}
        points: list[dict[str, Any]] = []
        for row in selected:
            report = row.report_json if isinstance(row.report_json, dict) else {}
            overall = report.get("overall") if isinstance(report.get("overall"), dict) else {}
            llm = report.get("llm") if isinstance(report.get("llm"), dict) else {}
            dims = llm.get("dimensions") if isinstance(llm.get("dimensions"), dict) else {}
            revision = report.get("revision") if isinstance(report.get("revision"), dict) else {}
            artifact = artifacts.get(row.artifact_id)
            points.append(
                {
                    "evaluation_id": row.id,
                    "artifact_id": row.artifact_id,
                    "title": artifact.title if artifact is not None else "",
                    "score": overall.get("score", row.score),
                    "passed": bool(overall.get("passed", row.passed)),
                    "rubric_version": row.rubric_version,
                    "model": llm.get("model") or row.model,
                    "llm_status": llm.get("status") or "",
                    "dimensions": {
                        key: value.get("score")
                        for key, value in dims.items()
                        if isinstance(value, dict)
                    },
                    "hard_gate_failed": list(overall.get("hard_gate_failed") or []),
                    "previous_evaluation_id": row.previous_evaluation_id,
                    "revision_source_evaluation_id": revision.get("source_evaluation_id"),
                    "created_at": _iso(row.created_at),
                }
            )
        scores = [
            float(point["score"])
            for point in points
            if isinstance(point.get("score"), (int, float))
        ]
        return {
            "schema_version": PLATFORM_SCHEMA_VERSION,
            "points": points,
            "series": {
                "average_score": round(sum(scores) / len(scores), 1) if scores else None,
                "samples": len(points),
                "passed": sum(1 for point in points if point.get("passed")),
                "revision_linked": sum(
                    1 for point in points if point.get("previous_evaluation_id")
                ),
            },
        }

    @staticmethod
    def _artifact_dict(
        artifact: NarrativeArtifact, *, include_content: bool
    ) -> dict[str, Any]:
        data = {
            "schema_version": PLATFORM_SCHEMA_VERSION,
            "artifact_id": artifact.id,
            "title": artifact.title,
            "source": artifact.source,
            "content_hash": artifact.content_hash,
            "metadata": dict(artifact.metadata_json or {}),
            "created_at": _iso(artifact.created_at),
        }
        if include_content:
            data["markdown"] = artifact.content_md
        return data

    @staticmethod
    def _evaluation_dict(row: NarrativeEvaluation) -> dict[str, Any]:
        return {
            "schema_version": PLATFORM_SCHEMA_VERSION,
            "evaluation_id": row.id,
            "artifact_id": row.artifact_id,
            "previous_evaluation_id": row.previous_evaluation_id,
            "status": row.status,
            "rubric_version": row.rubric_version,
            "prompt_version": row.prompt_version,
            "model": row.model,
            "score": row.score,
            "passed": bool(row.passed),
            "report": dict(row.report_json or {}),
            "created_at": _iso(row.created_at),
        }

    @staticmethod
    def _experience_dict(row: NarrativeExperience) -> dict[str, Any]:
        return {
            "schema_version": PLATFORM_SCHEMA_VERSION,
            "experience_id": row.id,
            "evaluation_id": row.evaluation_id,
            "artifact_id": row.artifact_id,
            "source": row.source,
            "dimension": row.dimension,
            "pattern_key": row.pattern_key,
            "constraint_fingerprint": row.constraint_fingerprint,
            "pattern": row.pattern,
            "principle": row.principle,
            "constraint_text": row.constraint_text,
            "check_hint": row.check_hint,
            "occurrences": row.occurrences,
            "status": row.status,
            "review_history": list(row.review_history_json or []),
            "created_at": _iso(row.created_at),
            "updated_at": _iso(row.updated_at),
        }

    def _upsert_experiences(
        self,
        session: Any,
        *,
        evaluation_id: int,
        artifact_id: int,
        cards: list[dict[str, Any]],
    ) -> int:
        stored = 0
        for card in cards:
            if not isinstance(card, dict):
                continue
            dimension = str(card.get("dimension") or "narrative_craft").strip()
            pattern = str(card.get("pattern") or "").strip()
            principle = str(card.get("principle") or "").strip()
            constraint_text = str(card.get("constraint_text") or "").strip()
            if not pattern or not principle:
                continue
            pattern_key = str(
                card.get("pattern_key") or dimension + "_" + _digest(pattern)[:12]
            )[:96]
            fingerprint = _digest(
                " ".join([principle, constraint_text]).strip()
            )[:32]
            existing = session.scalar(
                select(NarrativeExperience).where(
                    NarrativeExperience.dimension == dimension,
                    NarrativeExperience.pattern_key == pattern_key,
                    NarrativeExperience.constraint_fingerprint == fingerprint,
                )
            )
            if existing is not None:
                existing.occurrences = int(existing.occurrences or 1) + 1
                existing.evaluation_id = evaluation_id
                existing.artifact_id = artifact_id
                existing.pattern = pattern
                existing.principle = principle
                existing.constraint_text = constraint_text
                existing.check_hint = str(card.get("check_hint") or "").strip()
                existing.updated_at = utcnow()
            else:
                session.add(
                    NarrativeExperience(
                        evaluation_id=evaluation_id,
                        artifact_id=artifact_id,
                        source="evaluation",
                        dimension=dimension,
                        pattern_key=pattern_key,
                        constraint_fingerprint=fingerprint,
                        pattern=pattern,
                        principle=principle,
                        constraint_text=constraint_text,
                        check_hint=str(card.get("check_hint") or "").strip(),
                        occurrences=1,
                        status="candidate",
                    )
                )
            stored += 1
        return stored
