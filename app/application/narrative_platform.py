"""叙事质量中台门面：注册子中台、接收完整故事 `.md` 并串联评测与数据子中台。

后续扩展新子中台时，在领域注册表登记能力，并在这里按同一 schema 版本编排；
平台生成侧只需调用 `evaluate_markdown` / `revise_evaluation`，不需要了解存储细节。
"""

from __future__ import annotations

from typing import Any

from app.application import narrative_rewrite_platform
from app.application.llm_usage_service import (
    current_llm_usage_context,
    llm_usage_context,
)
from app.application.narrative_data_platform import NarrativeDataPlatform
from app.application.narrative_eval_platform import (
    LLMCall,
    PROMPT_VERSION,
    evaluate_parsed_story,
)
from app.config import settings
from app.domain.errors import GameError
from app.domain.narrative_quality_platform import (
    PLATFORM_SCHEMA_VERSION,
    RUBRIC_VERSION,
    list_subplatforms,
    compare_quality_reports,
    parse_story_markdown,
    rubric_payload,
)


class NarrativeQualityPlatformService:
    def __init__(
        self,
        *,
        data_platform: NarrativeDataPlatform | None = None,
        llm_call: LLMCall | None = None,
        rewrite_call: LLMCall | None = None,
    ) -> None:
        self.data = data_platform or NarrativeDataPlatform()
        self._llm_call = llm_call
        self._rewrite_call = rewrite_call

    def subplatforms(self) -> dict[str, Any]:
        return {
            "schema_version": PLATFORM_SCHEMA_VERSION,
            "rubric_version": RUBRIC_VERSION,
            "prompt_version": PROMPT_VERSION,
            "rubric": rubric_payload()["dimensions"],
            "items": list_subplatforms(),
        }

    def evaluate_markdown(
        self,
        markdown: str,
        *,
        title: str = "",
        source: str = "uploaded_markdown",
        metadata: dict[str, Any] | None = None,
        previous_evaluation_id: int | None = None,
        use_llm: bool | None = None,
        llm_call: LLMCall | None = None,
    ) -> dict[str, Any]:
        text = str(markdown or "").strip()
        if not text:
            raise GameError(
                "NARRATIVE_MARKDOWN_EMPTY", "请提交完整故事 .md 内容", 422
            )
        if previous_evaluation_id is not None:
            previous = self.data.get_evaluation(previous_evaluation_id)
            if previous is None:
                raise GameError(
                    "NARRATIVE_EVALUATION_NOT_FOUND",
                    "上一轮评测不存在，无法建立复评血缘",
                    404,
                )
        parsed = parse_story_markdown(text)
        meta = dict(metadata or {})
        resolved_title = str(title or parsed.get("title") or "").strip()
        if resolved_title and not meta.get("title"):
            meta["title"] = resolved_title
        artifact = self.data.store_artifact(
            text, title=resolved_title, source=source, metadata=meta
        )
        usage_scope: dict[str, Any] = {
            "metadata": {
                "artifact_id": int(artifact["artifact_id"]),
                "source": source,
                "title": resolved_title,
            }
        }
        if not current_llm_usage_context().get("ref_type"):
            usage_scope["ref_type"] = "narrative_artifact"
            usage_scope["ref_id"] = str(artifact["artifact_id"])
        with llm_usage_context(**usage_scope):
            report = evaluate_parsed_story(
                parsed,
                metadata=meta,
                llm_call=llm_call if llm_call is not None else self._llm_call,
                use_llm=use_llm,
            )
        saved = self.data.save_evaluation(
            int(artifact["artifact_id"]),
            report,
            previous_evaluation_id=previous_evaluation_id,
            model=str(report.get("llm", {}).get("model") or ""),
            prompt_version=PROMPT_VERSION,
            experiences=list(report.get("deidentified_experiences") or []),
        )
        saved["artifact"] = artifact
        return saved

    def revise_evaluation(
        self,
        evaluation_id: int,
        markdown: str,
        *,
        title: str = "",
        metadata: dict[str, Any] | None = None,
        use_llm: bool | None = None,
        llm_call: LLMCall | None = None,
    ) -> dict[str, Any]:
        self.get_evaluation(evaluation_id)
        return self.evaluate_markdown(
            markdown,
            title=title,
            source="revision_submission",
            metadata=metadata,
            previous_evaluation_id=evaluation_id,
            use_llm=use_llm,
            llm_call=llm_call,
        )

    def rewrite_evaluation(
        self,
        evaluation_id: int,
        *,
        use_llm: bool | None = None,
        rewrite_call: LLMCall | None = None,
        evaluation_use_llm: bool | None = None,
        evaluation_llm_call: LLMCall | None = None,
    ) -> dict[str, Any]:
        """按修改简报自动改写完整 `.md`，自动创建修订制品并复评（闭环）。"""
        source_eval = self.get_evaluation(evaluation_id)
        artifact = self.get_artifact(int(source_eval["artifact_id"]))
        original_md = str(artifact.get("markdown") or "")
        original_parsed = parse_story_markdown(original_md)
        explicit_call = rewrite_call or self._rewrite_call
        auto_available = bool(
            settings.narrative_quality_llm_enabled
            and settings.llm_provider != "mock"
            and settings.deepseek_api_key
        )
        if use_llm is False:
            raise GameError(
                "NARRATIVE_REWRITE_DISABLED",
                "本次请求显式关闭了自动改写",
                409,
            )
        if explicit_call is None and not auto_available:
            raise GameError(
                "NARRATIVE_REWRITE_UNAVAILABLE",
                "改写模型未配置或当前为 mock 环境，无法执行真实叙事改写",
                503,
            )
        caller = explicit_call or narrative_rewrite_platform.default_narrative_rewrite_call
        rewrite_scope: dict[str, Any] = {
            "metadata": {
                "rewritten_from_evaluation_id": int(evaluation_id),
                "source_artifact_id": int(artifact["artifact_id"]),
            }
        }
        if not current_llm_usage_context().get("ref_type"):
            rewrite_scope["ref_type"] = "narrative_evaluation"
            rewrite_scope["ref_id"] = str(evaluation_id)
        try:
            with llm_usage_context(**rewrite_scope):
                rewrite = narrative_rewrite_platform.apply_revision(
                    original_parsed,
                    source_eval.get("report") or {},
                    llm_call=caller,
                )
        except Exception as exc:
            raise GameError(
                "NARRATIVE_REWRITE_FAILED",
                f"叙事改写失败：{str(exc)[:300]}",
                502,
            ) from exc
        metadata = dict(artifact.get("metadata") or {})
        metadata.update(
            {
                "rewritten_from_evaluation_id": evaluation_id,
                "rewrite_model": rewrite.get("model") or "",
                "rewrite_prompt_version": rewrite.get("prompt_version") or "",
                "rewrite_change_summary": list(rewrite.get("change_summary") or []),
                "rewrite_validation": dict(rewrite.get("validation") or {}),
            }
        )
        revised = self.evaluate_markdown(
            rewrite["markdown"],
            title=str(artifact.get("title") or original_parsed.get("title") or ""),
            source="auto_rewrite_submission",
            metadata=metadata,
            previous_evaluation_id=evaluation_id,
            use_llm=evaluation_use_llm,
            llm_call=evaluation_llm_call,
        )
        context = {
            "source_evaluation_id": evaluation_id,
            "model": rewrite.get("model") or "",
            "usage": rewrite.get("usage") or {},
            "prompt_version": rewrite.get("prompt_version") or "",
            "change_summary": list(rewrite.get("change_summary") or []),
            "addressed_issue_codes": list(rewrite.get("addressed_issue_codes") or []),
            "validation": dict(rewrite.get("validation") or {}),
        }
        updated = self.data.attach_report_section(
            int(revised["evaluation_id"]), "revision", context
        ) or revised
        updated["artifact"] = revised.get("artifact")
        updated["experiences_stored"] = revised.get("experiences_stored", 0)
        updated["rewrite"] = context
        return updated

    def get_evaluation(self, evaluation_id: int) -> dict[str, Any]:
        row = self.data.get_evaluation(evaluation_id)
        if row is None:
            raise GameError(
                "NARRATIVE_EVALUATION_NOT_FOUND", "评测记录不存在", 404
            )
        return row

    def list_evaluations(
        self, *, artifact_id: int | None = None, limit: int = 50
    ) -> dict[str, Any]:
        return {
            "schema_version": PLATFORM_SCHEMA_VERSION,
            "items": self.data.list_evaluations(
                artifact_id=artifact_id, limit=limit
            ),
        }

    def create_experience(self, **kwargs: Any) -> dict[str, Any]:
        result = self.data.create_experience(**kwargs)
        if isinstance(result, dict) and result.get("error"):
            code = {
                "invalid_dimension": "NARRATIVE_EXPERIENCE_DIMENSION_INVALID",
                "invalid_status": "NARRATIVE_EXPERIENCE_STATUS_INVALID",
                "invalid_input": "NARRATIVE_EXPERIENCE_INPUT_INVALID",
            }.get(result["error"], "NARRATIVE_EXPERIENCE_INPUT_INVALID")
            raise GameError(code, str(result.get("message") or "经验卡创建失败"), 422)
        return result

    def update_experience_status(
        self, experience_id: int, status: str, note: str = ""
    ) -> dict[str, Any]:
        result = self.data.update_experience_status(experience_id, status, note)
        if result is None:
            raise GameError("NARRATIVE_EXPERIENCE_NOT_FOUND", "经验卡不存在", 404)
        if isinstance(result, dict) and result.get("error"):
            code = (
                "NARRATIVE_EXPERIENCE_STATUS_INVALID"
                if result["error"] == "invalid_status"
                else "NARRATIVE_EXPERIENCE_TRANSITION_INVALID"
            )
            raise GameError(code, result["message"], 409)
        return result

    def evaluation_diff(
        self, evaluation_id: int, against_evaluation_id: int | None = None
    ) -> dict[str, Any]:
        current = self.get_evaluation(evaluation_id)
        baseline_id = against_evaluation_id or current.get("previous_evaluation_id")
        if not baseline_id:
            raise GameError(
                "NARRATIVE_DIFF_NO_BASELINE",
                "这次评测没有可比较的上一轮评测；可传 against 指定对比评测",
                409,
            )
        baseline = self.get_evaluation(int(baseline_id))
        before_artifact = self.get_artifact(int(baseline["artifact_id"]))
        after_artifact = self.get_artifact(int(current["artifact_id"]))
        before_report = dict(baseline.get("report") or {})
        after_report = dict(current.get("report") or {})
        before_report["evaluation_id"] = baseline["evaluation_id"]
        after_report["evaluation_id"] = current["evaluation_id"]
        diff = compare_quality_reports(
            before_report,
            after_report,
            before_markdown=str(before_artifact.get("markdown") or ""),
            after_markdown=str(after_artifact.get("markdown") or ""),
        )
        return {
            "schema_version": PLATFORM_SCHEMA_VERSION,
            "evaluation_id": current["evaluation_id"],
            "against_evaluation_id": baseline["evaluation_id"],
            "artifact_id": current["artifact_id"],
            "against_artifact_id": baseline["artifact_id"],
            "diff": diff,
        }

    def trends(self, limit: int = 50) -> dict[str, Any]:
        payload = self.data.evaluation_trend(limit=limit)
        payload.update(
            {
                "rubric_version": RUBRIC_VERSION,
                "prompt_version": PROMPT_VERSION,
            }
        )
        return payload

    def summary(self) -> dict[str, Any]:
        payload = self.data.summary()
        payload.update(
            {
                "rubric_version": RUBRIC_VERSION,
                "prompt_version": PROMPT_VERSION,
                "rewrite_prompt_version": narrative_rewrite_platform.PROMPT_VERSION,
                "subplatforms": [item["id"] for item in list_subplatforms()],
            }
        )
        return payload

    def get_artifact(self, artifact_id: int) -> dict[str, Any]:
        artifact = self.data.get_artifact(artifact_id, include_content=True)
        if artifact is None:
            raise GameError("NARRATIVE_ARTIFACT_NOT_FOUND", "故事制品不存在", 404)
        return artifact

    def list_artifacts(self, limit: int = 50) -> dict[str, Any]:
        return {
            "schema_version": PLATFORM_SCHEMA_VERSION,
            "items": self.data.list_artifacts(limit=limit),
        }

    def list_experiences(
        self,
        *,
        dimension: str | None = None,
        status: str | None = None,
        limit: int = 100,
    ) -> dict[str, Any]:
        return {
            "schema_version": PLATFORM_SCHEMA_VERSION,
            "rubric_version": RUBRIC_VERSION,
            "items": self.data.list_experiences(
                dimension=dimension, status=status, limit=limit
            ),
        }
