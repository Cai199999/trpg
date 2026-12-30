"""异步故事标题 Agent：根据故事 Agent 大纲为未填写标题的房间起名。

边界：
- 仅在创建房间时用户未填写标题且为生成式故事时调用；
- 房间先以占位标题让房主进入，命名在后台线程完成并更新房间标题；
- 只读取故事公开大纲（梗概/开场/节拍/NPC/标签/冒险设想），不读秘密；
- 失败时显式记录 title_status/failed 与错误，并回退到故事 draft 标题；
- 不使用 mock 伪装真实模型结果；mock 环境在创建时直接采用确定性标题。
"""

from __future__ import annotations

import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

import httpx

from app.application.llm_usage_service import record_llm_usage
from app.config import settings
from app.infrastructure.llm.base import reasoning_effort_param

TITLE_PLACEHOLDER = "未命名故事"
_SEQUENCE_TITLE_RE = re.compile(r"第[0-9一二三四五六七八九十百]+[个声夜次幕回章节]")
_QUOTE_CHARS = "《》「」『』\"'“”‘’。！!？? \t\r\n"


class TitleAgentError(ValueError):
    pass


def build_story_outline(
    run_sheet: dict[str, Any], state: dict[str, Any] | None = None
) -> dict[str, Any]:
    """从故事 Agent 产物提取公开大纲，供命名 Agent 使用。"""
    state = state or {}
    nodes = [
        {
            "title": str(node.get("title") or ""),
            "summary": str(
                ((node.get("guidance") or {}).get("story") if isinstance(node.get("guidance"), dict) else "")
                or node.get("summary")
                or ""
            )[:180],
        }
        for node in (run_sheet.get("key_nodes") or [])
        if isinstance(node, dict)
        and str(node.get("kind") or "") != "recovery"
        and str(node.get("title") or "").strip()
    ]
    beats = [
        str(item).strip()
        for item in (run_sheet.get("beats") or [])
        if str(item).strip()
    ]
    npcs = [
        {
            "name": str(npc.get("name") or ""),
            "role": str(npc.get("role") or ""),
        }
        for npc in (run_sheet.get("npcs") or [])
        if isinstance(npc, dict) and str(npc.get("name") or "").strip()
    ][:8]
    raw_tags = [str(tag) for tag in (run_sheet.get("tags") or []) if str(tag).strip()]
    tag_labels = run_sheet.get("tag_labels")
    if isinstance(tag_labels, dict):
        display_tags = [str(tag_labels.get(tag) or tag) for tag in raw_tags]
    elif isinstance(tag_labels, list) and tag_labels:
        display_tags = [str(item) for item in tag_labels]
    else:
        display_tags = raw_tags
    brief = state.get("story_brief") if isinstance(state.get("story_brief"), dict) else {}
    return {
        "premise": str(run_sheet.get("premise") or "")[:600],
        "opening": str(run_sheet.get("opening") or "")[:400],
        "beats": beats[:8] or [node["title"] for node in nodes[:8]],
        "node_outline": nodes[:8],
        "npcs": npcs,
        "tags": display_tags[:8],
        "adventure": str(state.get("adventure_prompt") or "")[:300],
        "story_brief": {
            "synopsis": str(brief.get("synopsis") or "")[:300],
            "notes": [
                str(item)[:160] for item in (brief.get("notes") or [])[-3:]
            ],
        },
    }


def clean_title(raw: Any) -> str:
    title = str(raw or "").strip()
    title = title.strip(_QUOTE_CHARS)
    title = re.sub(r"\s+", " ", title).strip()
    title = title[:24].strip()
    if len(title) < 2:
        raise TitleAgentError("标题过短")
    if _SEQUENCE_TITLE_RE.search(title):
        raise TitleAgentError("标题不能使用序号式命名")
    if "\n" in title:
        raise TitleAgentError("标题不能包含换行")
    return title


class TitleAgentService:
    _lock = threading.Lock()
    _executor: ThreadPoolExecutor | None = None
    _entries: dict[int, dict[str, Any]] = {}

    @classmethod
    def _get_executor(cls) -> ThreadPoolExecutor:
        if cls._executor is None:
            cls._executor = ThreadPoolExecutor(
                max_workers=2, thread_name_prefix="title-agent"
            )
        return cls._executor

    @staticmethod
    def _default_call(outline: dict[str, Any]) -> str:
        system = (
            "你是跑团故事命名 Agent。请根据故事 Agent 生成的大纲，为房间起一个中文标题。"
            "只输出 JSON：{\"title\":\"标题\"}。"
            "要求：2–14 个汉字/词，具体地点、物件或意象加氛围短语，"
            "如《死光》《黑水溪》《最后一封信》；不要序号式命名（第X个/第X夜），"
            "不要书名号、引号、解释或剧透真相。"
        )
        payload = {
            "model": settings.title_agent_model
            or settings.story_draft_model
            or settings.deepseek_model,
            "temperature": 0.8,
            "max_tokens": int(settings.title_agent_max_tokens or 512),
            "messages": [
                {"role": "system", "content": system},
                {
                    "role": "user",
                    "content": json.dumps(outline, ensure_ascii=False),
                },
            ],
            **reasoning_effort_param(),
        }
        headers = {
            "Authorization": f"Bearer {settings.deepseek_api_key}",
            "Content-Type": "application/json",
        }
        started = time.perf_counter()
        with httpx.Client(
            timeout=float(settings.title_agent_timeout_seconds or 30.0)
        ) as client:
            response = client.post(
                f"{settings.deepseek_base_url.rstrip('/')}/chat/completions",
                json=payload,
                headers=headers,
            )
            response.raise_for_status()
            data = response.json()
        choice = data["choices"][0]
        content = str(choice["message"]["content"] or "")
        record_llm_usage(
            purpose="title_agent",
            model=str(payload.get("model") or ""),
            usage=data.get("usage"),
            latency_ms=(time.perf_counter() - started) * 1000,
            metadata={
                "finish_reason": str(choice.get("finish_reason") or ""),
                "outline_keys": sorted(outline.keys())[:20]
                if isinstance(outline, dict)
                else [],
            },
        )
        return content

    @classmethod
    def generate_title(
        cls,
        outline: dict[str, Any],
        *,
        call_model: Callable[[dict[str, Any]], str] | None = None,
    ) -> dict[str, Any]:
        """调用命名模型并校验标题；失败重试一次，仍失败抛错。"""
        caller = call_model or cls._default_call
        last_error = ""
        for _attempt in range(2):
            try:
                content = caller(outline)
                text = str(content or "").strip()
                start = text.find("{")
                end = text.rfind("}")
                if start >= 0 and end > start:
                    parsed = json.loads(text[start : end + 1])
                    if not isinstance(parsed, dict):
                        raise TitleAgentError("模型输出不是对象")
                    raw_title = parsed.get("title")
                else:
                    raw_title = text
                title = clean_title(raw_title)
                return {
                    "title": title,
                    "model": settings.title_agent_model
                    or settings.story_draft_model
                    or settings.deepseek_model,
                    "raw": text[:400],
                }
            except Exception as exc:  # noqa: BLE001 - 记录错误后重试/失败
                last_error = str(exc)[:300]
        raise TitleAgentError(f"标题生成失败：{last_error}")

    @staticmethod
    def _sync_prep_synopsis(
        session: Any, room: Any, title: str
    ) -> None:
        """标题 Agent 完成后同步准备阶段聊天区的故事说明标题。"""
        from sqlalchemy import select

        from app.domain.story_briefing import prep_synopsis_text
        from app.infrastructure.db.models import Event

        run_sheet = dict(room.run_sheet_json or {})
        state = dict(room.state_json or {})
        text = prep_synopsis_text(run_sheet, state, fallback_title=title)
        if not text:
            return
        events = session.scalars(
            select(Event).where(
                Event.room_id == room.id, Event.type == "room.chat"
            )
        ).all()
        for event in events:
            payload = dict(event.payload_json or {})
            if payload.get("phase") != "prep_synopsis":
                continue
            payload["text"] = text
            payload["title"] = title
            event.payload_json = payload

    @classmethod
    def _run(cls, room_id: int) -> str:
        from app.infrastructure.db.models import Room
        from app.infrastructure.db.session import db_session

        outline: dict[str, Any] = {}
        fallback_title = TITLE_PLACEHOLDER
        with db_session() as session:
            room = session.get(Room, int(room_id))
            if room is None:
                raise TitleAgentError("房间不存在")
            state = dict(room.state_json or {})
            if state.get("title_status") != "pending":
                return str(room.title or "")
            outline = build_story_outline(dict(room.run_sheet_json or {}), state)
            fallback_title = str(
                state.get("title_fallback")
                or (room.run_sheet_json or {}).get("title")
                or TITLE_PLACEHOLDER
            )
        try:
            result = cls.generate_title(outline)
            title = str(result["title"])
            model = str(result.get("model") or "")
            with db_session() as session:
                # 与开局 finalize 并发时行锁读取最新 room，避免用生成标题期间
                # 读到的 draft run_sheet/state 覆盖已提交的正式故事。
                room = session.get(Room, int(room_id), with_for_update=True)
                if room is None:
                    return title
                state = dict(room.state_json or {})
                if state.get("title_status") != "pending":
                    return str(room.title or title)
                from app.infrastructure.db.models import utcnow

                room.title = title
                run_sheet = dict(room.run_sheet_json or {})
                run_sheet["title"] = title
                state["title_status"] = "generated"
                state["title_source"] = "title_agent"
                state["title_generated_at"] = utcnow().isoformat()
                state["title_agent_model"] = model
                state.pop("title_error", None)
                from app.infrastructure.db.repository import GameRepository

                repo = GameRepository()
                repo.update_run_sheet(session, room, run_sheet)
                repo.update_state(session, room, state)
                cls._sync_prep_synopsis(session, room, title)
                # 事件只记录标题生成结果，不展示到公开消息流。
                GameRepository().append_event(
                    session,
                    room,
                    "room.title.generated",
                    "system",
                    "system",
                    "system",
                    None,
                    {"title": title, "source": "title_agent", "model": model},
                )
                cls._mark(room_id, "done", title=title, error="")
                return title
        except Exception as exc:  # noqa: BLE001 - 显式失败并回退
            error = str(exc)[:300]
            with db_session() as session:
                room = session.get(Room, int(room_id), with_for_update=True)
                if room is None:
                    cls._mark(room_id, "failed", error=error)
                    return fallback_title
                state = dict(room.state_json or {})
                if state.get("title_status") == "pending":
                    room.title = fallback_title
                    state["title_status"] = "failed"
                    state["title_source"] = "title_agent_fallback"
                    state["title_error"] = error
                    from app.infrastructure.db.repository import GameRepository

                    repo = GameRepository()
                    repo.update_state(session, room, state)
                    cls._sync_prep_synopsis(session, room, fallback_title)
                    GameRepository().append_event(
                        session,
                        room,
                        "room.title.failed",
                        "system",
                        "system",
                        "system",
                        None,
                        {"fallback_title": fallback_title, "error": error},
                    )
            cls._mark(room_id, "failed", error=error)
            return fallback_title

    @classmethod
    def _mark(cls, room_id: int, status: str, *, title: str = "", error: str = "") -> None:
        with cls._lock:
            entry = cls._entries.get(int(room_id))
            if entry is not None:
                entry["status"] = status
                entry["title"] = title
                entry["error"] = error
                entry["elapsed_seconds"] = round(
                    time.perf_counter() - float(entry.get("started_at") or time.perf_counter()),
                    2,
                )

    @classmethod
    def process_job(cls, room_id: int) -> dict[str, Any]:
        """AgentJobWorker 执行入口：读取大纲→调用模型→版本化写回标题。"""
        title = cls._run(int(room_id))
        from app.infrastructure.db.models import Room
        from app.infrastructure.db.session import db_session

        status = "generated"
        error = ""
        with db_session() as session:
            room = session.get(Room, int(room_id))
            if room is not None:
                state = room.state_json or {}
                status = str(state.get("title_status") or "generated")
                error = str(state.get("title_error") or "")
        return {
            "title": str(title or ""),
            "title_status": status,
            "error": error,
            "model": settings.title_agent_model
            or settings.story_draft_model
            or settings.deepseek_model,
        }

    @staticmethod
    def _job_idempotency_key(room_id: int) -> str:
        return f"title:{int(room_id)}"[:128]

    @staticmethod
    def _map_job_status(status: str) -> str:
        return {
            "pending": "running",
            "processing": "running",
            "done": "done",
            "failed": "failed",
            "cancelled": "failed",
        }.get(str(status or ""), "none")

    @classmethod
    def _job_snapshot(cls, room_id: int) -> dict[str, Any] | None:
        from app.application.agent_job_service import find_job
        from app.infrastructure.db.session import db_session

        with db_session() as session:
            job = find_job(
                session,
                int(room_id),
                "title_generate",
                cls._job_idempotency_key(room_id),
            )
            if job is None:
                return None
            result = job.result_json if isinstance(job.result_json, dict) else {}
            return {
                "job_id": int(job.id),
                "raw_status": str(job.status or ""),
                "status": cls._map_job_status(job.status),
                "title": str(result.get("title") or ""),
                "error": str(job.last_error or result.get("error") or ""),
                "updated_at": job.updated_at,
            }

    @classmethod
    def schedule(cls, room_id: int) -> dict[str, Any]:
        """持久化入队标题命名任务（幂等键 title:<room>；由 AgentJobWorker 执行）。"""
        from sqlalchemy import select

        from app.application.agent_job_service import enqueue
        from app.infrastructure.db.models import AgentJob, utcnow
        from app.infrastructure.db.session import db_session

        key = cls._job_idempotency_key(room_id)
        with db_session() as session:
            existing = session.scalar(
                select(AgentJob).where(
                    AgentJob.room_id == int(room_id),
                    AgentJob.kind == "title_generate",
                    AgentJob.idempotency_key == key,
                )
            )
            if existing is not None:
                if str(existing.status or "") in {"pending", "processing", "done"}:
                    return {
                        "scheduled": False,
                        "status": cls._map_job_status(existing.status),
                        "job_id": int(existing.id),
                    }
                now = utcnow().replace(microsecond=0)
                existing.status = "pending"
                existing.attempts = 0
                existing.available_at = now
                existing.last_error = None
                existing.locked_by = None
                existing.locked_at = None
                existing.cancel_requested = False
                existing.updated_at = now
                job_id = int(existing.id)
            else:
                job = enqueue(
                    session,
                    int(room_id),
                    "title_generate",
                    {"room_id": int(room_id)},
                    idempotency_key=key,
                )
                job_id = int(job.id)
        return {"scheduled": True, "status": "running", "job_id": job_id}

    @classmethod
    def wait(cls, room_id: int, *, timeout: float | None = None) -> dict[str, Any] | None:
        """等待持久任务终态；无任务时回退旧的进程内容器状态。"""
        deadline = (
            time.perf_counter() + float(timeout)
            if timeout is not None
            else None
        )
        snapshot = cls._job_snapshot(int(room_id))
        if snapshot is None:
            with cls._lock:
                entry = cls._entries.get(int(room_id))
                if entry is None:
                    return None
                return {
                    "status": entry.get("status"),
                    "title": entry.get("title", ""),
                    "error": entry.get("error", ""),
                    "elapsed_seconds": entry.get("elapsed_seconds"),
                }
        while snapshot is not None and snapshot["status"] == "running":
            if deadline is not None and time.perf_counter() >= deadline:
                break
            time.sleep(0.05)
            snapshot = cls._job_snapshot(int(room_id))
        if snapshot is None:
            return None
        title = snapshot["title"]
        if snapshot["status"] == "done" and not title:
            from app.infrastructure.db.models import Room
            from app.infrastructure.db.session import db_session

            with db_session() as session:
                room = session.get(Room, int(room_id))
                if room is not None:
                    title = str(room.title or "")
        return {
            "status": snapshot["status"],
            "title": title,
            "error": snapshot["error"],
            "job_id": snapshot["job_id"],
            "elapsed_seconds": None,
        }

    @classmethod
    def status(cls, room_id: int) -> dict[str, Any]:
        return cls.wait(int(room_id), timeout=0) or {
            "status": "none",
            "title": "",
            "error": "",
            "elapsed_seconds": None,
        }

    @classmethod
    def clear(cls, room_id: int | None = None) -> None:
        with cls._lock:
            if room_id is None:
                cls._entries.clear()
            else:
                entry = cls._entries.pop(int(room_id), None)
                future = (entry or {}).get("future")
                if future is not None and not future.done():
                    future.cancel()
        try:
            from app.application.agent_job_service import cancel_room_jobs

            if room_id is not None:
                cancel_room_jobs(int(room_id), kind="title_generate")
        except Exception:  # noqa: BLE001 - 清理失败不影响测试/调用
            pass
