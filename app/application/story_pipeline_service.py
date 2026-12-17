"""分层故事生成流水线：逐阶段执行、上游注入、单阶段重试与 trace。

当前默认处理器是确定性投影（从 run_sheet 提取各阶段内容），用于打通：
阶段顺序 → 上游注入 → 校验/重试 → trace → StoryBlueprint。
后续可替换为逐阶段 LLM 生成器（prompt 中强制带上上游阶段产物），保持接口不变。
"""

from __future__ import annotations

import copy
import hashlib
import json
import threading
import time
from pathlib import Path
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


class StageCache:
    """分层生成阶段缓存：key 由 stage + 上游哈希 + 请求签名决定。

    可持久化到 JSON 文件跨房间复用；相同上游与请求签名直接复用阶段产物。
    """

    def __init__(
        self,
        path: str | Path | None = None,
        max_entries: int = 256,
    ) -> None:
        self.path = Path(path) if path else None
        self.max_entries = max(1, int(max_entries or 256))
        self._entries: dict[str, Any] = {}
        self._lock = threading.Lock()
        if self.path is not None and self.path.exists():
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    self._entries = {
                        str(key): value for key, value in loaded.items()
                    }
            except (OSError, ValueError):
                self._entries = {}

    def get(self, key: str) -> dict[str, Any] | None:
        if not key:
            return None
        with self._lock:
            value = self._entries.get(key)
        return copy.deepcopy(value) if isinstance(value, dict) else None

    def delete(self, key: str) -> None:
        with self._lock:
            if self._entries.pop(key, None) is not None:
                self._save_locked()

    def put(self, key: str, value: dict[str, Any]) -> None:
        if not key or not isinstance(value, dict):
            return
        with self._lock:
            self._entries.pop(key, None)
            self._entries[key] = copy.deepcopy(value)
            while len(self._entries) > self.max_entries:
                oldest = next(iter(self._entries))
                self._entries.pop(oldest, None)
            self._save_locked()

    def _save_locked(self) -> None:
        if self.path is None:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(self.path.suffix + ".tmp")
            tmp.write_text(
                json.dumps(self._entries, ensure_ascii=False, sort_keys=True),
                encoding="utf-8",
            )
            tmp.replace(self.path)
        except OSError:
            # 缓存写失败不能阻断真实生成。
            return

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)


class RedisStageCache:
    """Redis 阶段缓存后端：key 带项目前缀与 TTL，异常降级为缓存未命中。

    共享 Redis 只连接使用，不执行 KEYS/FLUSH 等危险命令。
    """

    def __init__(
        self,
        url: str = "redis://127.0.0.1:6379/0",
        *,
        prefix: str = "trpg-agent:story_pipeline:",
        ttl_seconds: int = 86400,
        client: Any = None,
    ) -> None:
        self.url = url
        self.prefix = prefix or "trpg-agent:story_pipeline:"
        self.ttl_seconds = max(0, int(ttl_seconds or 0))
        self._client = client
        self._lock = threading.Lock()
        self.last_error = ""

    def _get_client(self) -> Any:
        if self._client is None:
            try:
                import redis  # type: ignore
            except ImportError as exc:  # pragma: no cover - 依赖缺失路径
                raise RuntimeError(
                    "使用 Redis 阶段缓存需要安装 redis 依赖（pip install redis）"
                ) from exc
            with self._lock:
                if self._client is None:
                    self._client = redis.Redis.from_url(
                        self.url, decode_responses=True
                    )
        return self._client

    def get(self, key: str) -> dict[str, Any] | None:
        if not key:
            return None
        try:
            raw = self._get_client().get(self.prefix + key)
        except Exception as exc:  # noqa: BLE001 - 缓存失败不阻断生成
            self.last_error = str(exc)[:200]
            return None
        if not raw:
            return None
        try:
            value = json.loads(raw)
        except (TypeError, ValueError):
            return None
        return copy.deepcopy(value) if isinstance(value, dict) else None

    def put(self, key: str, value: dict[str, Any]) -> None:
        if not key or not isinstance(value, dict):
            return
        try:
            encoded = json.dumps(value, ensure_ascii=False, sort_keys=True)
            client = self._get_client()
            if self.ttl_seconds > 0:
                client.set(self.prefix + key, encoded, ex=self.ttl_seconds)
            else:
                client.set(self.prefix + key, encoded)
        except Exception as exc:  # noqa: BLE001
            self.last_error = str(exc)[:200]
            return

    def delete(self, key: str) -> None:
        if not key:
            return
        try:
            self._get_client().delete(self.prefix + key)
        except Exception as exc:  # noqa: BLE001
            self.last_error = str(exc)[:200]
            return

    def __len__(self) -> int:
        # 禁止 KEYS * 扫描；长度仅用于本地文件/内存后端观测。
        return 0


def build_stage_cache(
    *,
    backend: str = "file",
    path: str = "",
    max_entries: int = 256,
    redis_url: str = "redis://127.0.0.1:6379/0",
    redis_prefix: str = "trpg-agent:story_pipeline:",
    ttl_seconds: int = 86400,
    redis_client: Any = None,
) -> StageCache | RedisStageCache:
    """按配置构建阶段缓存后端；unknown backend 回退 file。"""
    name = str(backend or "file").strip().lower()
    if name == "memory":
        return StageCache(None, max_entries)
    if name == "redis":
        return RedisStageCache(
            redis_url,
            prefix=redis_prefix,
            ttl_seconds=ttl_seconds,
            client=redis_client,
        )
    return StageCache(path or None, max_entries)


def _cache_request_signature(request: dict[str, Any]) -> dict[str, Any]:
    return {
        key: copy.deepcopy(value)
        for key, value in request.items()
        if key
        not in {"run_sheet", "source", "status", "version", "blueprint_id"}
    }


class StoryPipelineService:
    """按固定阶段顺序执行生成器；每个阶段只接收上游已完成的产物。"""

    def __init__(
        self,
        *,
        max_attempts: int = 2,
        handlers: dict[str, StageHandler] | None = None,
        clock: Callable[[], float] | None = None,
        cache: StageCache | None = None,
        use_cache: bool = True,
    ) -> None:
        self.max_attempts = max(1, int(max_attempts))
        self.handlers = handlers or {}
        self.clock = clock or time.perf_counter
        self.cache = cache
        self.use_cache = bool(use_cache)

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
        use_cache: bool | None = None,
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
        active_cache = (
            self.cache
            if (self.use_cache if use_cache is None else bool(use_cache))
            else None
        )
        request_signature = _cache_request_signature(request)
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
            cache_key = (
                _short_hash(
                    {
                        "stage": stage,
                        "input_hash": input_hash,
                        "request_signature": request_signature,
                    }
                )
                if active_cache is not None
                else ""
            )
            attempts = 0
            errors: list[str] = []
            output: dict[str, Any] | None = None
            cache_hit = False
            cached = active_cache.get(cache_key) if active_cache is not None else None
            if isinstance(cached, dict):
                cached_errors = [
                    item
                    for item in validate_stage_content(stage, cached)
                    if item.get("severity") == "error"
                ]
                if cached_errors:
                    active_cache.delete(cache_key)
                else:
                    output = cached
                    cache_hit = True
            started = self.clock()
            while output is None and attempts < self.max_attempts:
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
            if cache_hit:
                elapsed_ms = 0.0
            else:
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
                "cache_hit": cache_hit,
            }
            trace.append(entry)
            if output is None:
                raise StoryPipelineError(
                    "STORY_PIPELINE_STAGE_FAILED",
                    f"阶段 {stage} 在 {attempts} 次尝试后失败：{errors[-1] if errors else ''}",
                    stage=stage,
                )
            if active_cache is not None and not cache_hit:
                active_cache.put(cache_key, output)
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
