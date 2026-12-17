"""P2 异步预生成：准备阶段在后台分层生成正式故事，开局只等待未完成阶段。

- 进程内 ThreadPoolExecutor 执行；按房间保存签名与结果；
- 结果只用于匹配签名的开局请求，不匹配时开局走正常同步生成；
- 预生成失败不静默伪造结果，开局会重新同步尝试并如实报错。
"""

from __future__ import annotations

import copy
import hashlib
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable


def request_signature(payload: Any) -> str:
    raw = json.dumps(
        copy.deepcopy(payload), ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


class StoryPrefetchService:
    _lock = threading.Lock()
    _executor: ThreadPoolExecutor | None = None
    _entries: dict[int, dict[str, Any]] = {}

    @classmethod
    def _get_executor(cls) -> ThreadPoolExecutor:
        if cls._executor is None:
            cls._executor = ThreadPoolExecutor(
                max_workers=2, thread_name_prefix="story-prefetch"
            )
        return cls._executor

    @classmethod
    def _run(
        cls,
        room_id: int,
        signature: str,
        factory: Callable[[], dict[str, Any]],
    ) -> dict[str, Any]:
        started = time.perf_counter()
        try:
            result = factory()
        except Exception as exc:  # noqa: BLE001 - 失败留给开局同步重试
            with cls._lock:
                entry = cls._entries.get(room_id)
                if entry is not None and entry.get("signature") == signature:
                    entry["status"] = "failed"
                    entry["error"] = str(exc)[:300]
                    entry["elapsed_seconds"] = round(time.perf_counter() - started, 2)
                    entry["result"] = None
            raise
        with cls._lock:
            entry = cls._entries.get(room_id)
            if entry is not None and entry.get("signature") == signature:
                entry["status"] = "done"
                entry["result"] = result
                entry["error"] = ""
                entry["elapsed_seconds"] = round(time.perf_counter() - started, 2)
        return result

    @classmethod
    def schedule(
        cls,
        room_id: int,
        signature: str,
        factory: Callable[[], dict[str, Any]],
    ) -> dict[str, Any]:
        with cls._lock:
            existing = cls._entries.get(int(room_id))
            if existing is not None and existing.get("signature") == signature:
                if existing.get("status") in {"running", "done"}:
                    return {
                        "scheduled": False,
                        "status": existing.get("status"),
                        "signature": signature,
                    }
            future = cls._get_executor().submit(
                cls._run, int(room_id), signature, factory
            )
            cls._entries[int(room_id)] = {
                "signature": signature,
                "status": "running",
                "future": future,
                "result": None,
                "error": "",
                "started_at": time.perf_counter(),
                "elapsed_seconds": None,
            }
        return {"scheduled": True, "status": "running", "signature": signature}

    @classmethod
    def wait(
        cls,
        room_id: int,
        signature: str,
        *,
        timeout: float | None = None,
    ) -> dict[str, Any] | None:
        with cls._lock:
            entry = cls._entries.get(int(room_id))
            if entry is None or entry.get("signature") != signature:
                return None
            future = entry.get("future")
            status = entry.get("status")
        if status == "running" and future is not None:
            try:
                future.result(timeout=timeout)
            except Exception:  # noqa: BLE001 - 失败由 status/同步重试处理
                return None
        with cls._lock:
            entry = cls._entries.get(int(room_id))
            if (
                entry is None
                or entry.get("signature") != signature
                or entry.get("status") != "done"
                or not isinstance(entry.get("result"), dict)
            ):
                return None
            return copy.deepcopy(entry["result"])

    @classmethod
    def status(cls, room_id: int) -> dict[str, Any]:
        with cls._lock:
            entry = cls._entries.get(int(room_id))
            if entry is None:
                return {"status": "none", "signature": ""}
            return {
                "status": entry.get("status"),
                "signature": entry.get("signature", ""),
                "elapsed_seconds": entry.get("elapsed_seconds"),
                "error": entry.get("error", ""),
            }

    @classmethod
    def clear(cls, room_id: int | None = None) -> None:
        with cls._lock:
            if room_id is None:
                cls._entries.clear()
                return
            entry = cls._entries.pop(int(room_id), None)
            future = (entry or {}).get("future")
            if future is not None and not future.done():
                future.cancel()
