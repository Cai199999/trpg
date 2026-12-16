"""分层故事生成流水线：逐阶段执行、上游注入、单阶段重试与 trace。

当前默认处理器是确定性投影（从 run_sheet 提取各阶段内容），用于打通：
阶段顺序 → 上游注入 → 校验/重试 → trace → StoryBlueprint。
后续可替换为逐阶段 LLM 生成器（prompt 中强制带上上游阶段产物），保持接口不变。
"""

from __future__ import annotations

import copy
import hashlib
import json
import time
from typing import Any, Callable

from app.domain.story_blueprint import (
    STAGE_ORDER,
    create_story_blueprint,
    validate_blueprint,
    validate_stage_content,
)

StageHandler = Callable[[dict[str, Any], dict[str, Any]], dict[str, Any]]


class StoryPipelineError(ValueError):
    def __init__(self, code: str, message: str, *, stage: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.stage = stage


def _short_hash(payload: Any) -> str:
    raw = json.dumps(
        copy.deepcopy(payload), ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


class StoryPipelineService:
    """按固定阶段顺序执行生成器；每个阶段只接收上游已完成的产物。"""

    def __init__(
        self,
        *,
        max_attempts: int = 2,
        handlers: dict[str, StageHandler] | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.max_attempts = max(1, int(max_attempts))
        self.handlers = handlers or {}
        self.clock = clock or time.perf_counter

    @staticmethod
    def default_handlers(run_sheet: dict[str, Any]) -> dict[str, StageHandler]:
        """确定性默认处理器：按阶段从 run_sheet 提取内容，但强制上游已注入。"""
        data = copy.deepcopy(run_sheet or {})
        data.pop("blueprint", None)
        from app.domain.story_blueprint import (
            CHARACTER_KEYS,
            OUTLINE_KEYS,
            THEME_KEYS,
            WORLD_KEYS,
            STAGE_PARENTS,
            _scene_cards_content,
        )

        def require_upstream(upstream: dict[str, Any], stage: str) -> None:
            missing = [
                parent
                for parent in STAGE_PARENTS.get(stage, [])
                if parent not in upstream
            ]
            if missing:
                raise ValueError(
                    f"阶段 {stage} 缺少上游产物：" + "、".join(missing)
                )

        def handler_for(stage: str) -> StageHandler:
            def handle(upstream: dict[str, Any], request: dict[str, Any]) -> dict[str, Any]:
                require_upstream(upstream, stage)
                source = request.get("run_sheet") if isinstance(request.get("run_sheet"), dict) else data
                if stage == "theme":
                    return {key: copy.deepcopy(source[key]) for key in THEME_KEYS if key in source}
                if stage == "world":
                    return {key: copy.deepcopy(source[key]) for key in WORLD_KEYS if key in source}
                if stage == "characters":
                    return {key: copy.deepcopy(source[key]) for key in CHARACTER_KEYS if key in source}
                if stage == "outline":
                    return {key: copy.deepcopy(source[key]) for key in OUTLINE_KEYS if key in source}
                if stage == "scene_cards":
                    return _scene_cards_content(source)
                return {"format": "short_form_run", "drafts": []}

            return handle

        return {stage: handler_for(stage) for stage in STAGE_ORDER}

    def llm_handlers(
        self,
        call_llm: Callable[[str, dict[str, Any], dict[str, Any]], dict[str, Any]],
    ) -> dict[str, StageHandler]:
        """把逐阶段 LLM 调用封装为带产物校验的 stage handlers。

        ``call_llm(stage, upstream, request)`` 返回该阶段完整 content；
        校验失败会抛错，由 ``run`` 只重试当前阶段。
        """

        def make_handler(stage: str) -> StageHandler:
            def handler(
                upstream: dict[str, Any], request: dict[str, Any]
            ) -> dict[str, Any]:
                content = call_llm(
                    stage, copy.deepcopy(upstream), copy.deepcopy(request)
                )
                issues = [
                    item
                    for item in validate_stage_content(stage, content)
                    if item.get("severity") == "error"
                ]
                if issues:
                    raise ValueError(
                        f"阶段 {stage} 产物校验失败："
                        + "；".join(str(item.get("detail")) for item in issues[:3])
                    )
                return content

            return handler

        return {stage: make_handler(stage) for stage in STAGE_ORDER}

    def run(
        self,
        *,
        run_sheet: dict[str, Any],
        source: str = "generated",
        status: str = "draft",
        version: int = 1,
        blueprint_id: str = "",
        handlers: dict[str, StageHandler] | None = None,
        request_extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """执行完整阶段链并返回带 pipeline_trace 的蓝图。"""
        data = copy.deepcopy(run_sheet or {})
        data.pop("blueprint", None)
        request = {
            "run_sheet": data,
            "source": source,
            "status": status,
            "version": int(version),
            **(request_extra or {}),
        }
        active_handlers = {
            **self.default_handlers(data),
            **(handlers if handlers is not None else self.handlers),
        }
        upstream: dict[str, Any] = {}
        trace: list[dict[str, Any]] = []
        stage_contents: dict[str, dict[str, Any]] = {}
        for stage in STAGE_ORDER:
            handler = active_handlers.get(stage)
            if handler is None:
                raise StoryPipelineError(
                    "STORY_PIPELINE_HANDLER_MISSING",
                    f"缺少阶段处理器：{stage}",
                    stage=stage,
                )
            input_snapshot = copy.deepcopy(upstream)
            input_hash = _short_hash(input_snapshot)
            attempts = 0
            errors: list[str] = []
            output: dict[str, Any] | None = None
            started = self.clock()
            while attempts < self.max_attempts:
                attempts += 1
                try:
                    candidate = handler(copy.deepcopy(input_snapshot), request)
                    if not isinstance(candidate, dict):
                        raise ValueError("阶段产物必须是对象")
                    issues = [
                        item
                        for item in validate_stage_content(stage, candidate)
                        if item.get("severity") == "error"
                    ]
                    if issues:
                        raise ValueError(
                            f"阶段 {stage} 产物校验失败："
                            + "；".join(
                                str(item.get("detail")) for item in issues[:3]
                            )
                        )
                    output = copy.deepcopy(candidate)
                    break
                except Exception as exc:  # noqa: BLE001 - 记录后重试当前阶段
                    errors.append(str(exc)[:300])
            elapsed_ms = round((self.clock() - started) * 1000, 1)
            entry = {
                "stage": stage,
                "status": "ok" if output is not None else "failed",
                "attempts": attempts,
                "input_stages": list(upstream),
                "input_hash": input_hash,
                "output_hash": _short_hash(output) if output is not None else "",
                "elapsed_ms": elapsed_ms,
                "error": "" if output is not None else (errors[-1] if errors else ""),
                "retry_errors": list(errors),
                "model": str(request.get("model") or "deterministic"),
            }
            trace.append(entry)
            if output is None:
                raise StoryPipelineError(
                    "STORY_PIPELINE_STAGE_FAILED",
                    f"阶段 {stage} 在 {attempts} 次尝试后失败：{errors[-1] if errors else ''}",
                    stage=stage,
                )
            # 只接受当前阶段成功产物；失败重试不会污染已完成的 upstream。
            upstream[stage] = output
            stage_contents[stage] = output
        blueprint = create_story_blueprint(
            data,
            source=source,
            status=status,
            version=version,
            blueprint_id=blueprint_id,
            stage_contents=stage_contents,
            pipeline_trace=trace,
        )
        return blueprint

    def run_and_validate(
        self,
        *,
        run_sheet: dict[str, Any],
        source: str = "generated",
        status: str = "draft",
        version: int = 1,
        blueprint_id: str = "",
        handlers: dict[str, StageHandler] | None = None,
        request_extra: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        blueprint = self.run(
            run_sheet=run_sheet,
            source=source,
            status=status,
            version=version,
            blueprint_id=blueprint_id,
            handlers=handlers,
            request_extra=request_extra,
        )
        return blueprint, validate_blueprint(blueprint)
