"""暗线线程：独立表 + 私聊频道 + 紧凑结果回注。

- 主 GM 通过 open_secret_thread 创建线程，立即返回；
- 暗线 Agent 只在 gm:<profile_id> 与玩家沟通；
- 主线推进到/越过 deadline 或终局仍未决定时采用默认选择；
- 主 GM 上下文只注入 public_safe_summary / effects / constraints。
"""

from __future__ import annotations

import json
import secrets
import time
from typing import Any

import httpx
from sqlalchemy import select

from app.application.agent_job_service import enqueue
from app.application.analytics_service import AnalyticsService
from app.application.llm_usage_service import record_llm_usage
from app.config import settings
from app.domain.mode_labels import master_label_for_ruleset
from app.domain.errors import GameError
from app.infrastructure.db.models import Room, RoomMember, SecretThread, utcnow
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session
from app.infrastructure.llm.base import reasoning_effort_param
from app.domain.rulesets.spi import active_sheet_for as active_sheet


class SecretThreadService:
    def __init__(
        self,
        repo: GameRepository | None = None,
        analytics: AnalyticsService | None = None,
    ) -> None:
        self.repo = repo or GameRepository()
        self.analytics = analytics or AnalyticsService()

    def enqueue_reply(self, thread_id: str, answer: str, session=None) -> None:
        """真实模型下的异步入口：玩家私聊落 outbox，由 worker 处理。"""

        def _mark_and_enqueue(db) -> bool:
            thread = db.scalar(
                select(SecretThread).where(SecretThread.public_id == thread_id)
            )
            if thread is None or thread.status not in {"open", "chatting"}:
                return False
            thread.status = "processing"
            thread.updated_at = utcnow()
            thread.version = int(thread.version or 1) + 1
            enqueue(
                db,
                thread.room_id,
                "secret_reply",
                {"thread_id": thread_id, "answer": answer},
            )
            return True

        if session is not None:
            _mark_and_enqueue(session)
        else:
            with db_session() as db:
                _mark_and_enqueue(db)

    def process_reply_by_id(self, thread_id: str, answer: str) -> None:
        try:
            with db_session() as session:
                thread = session.scalar(
                    select(SecretThread).where(SecretThread.public_id == thread_id)
                )
                if thread is None:
                    return
                room = session.get(Room, thread.room_id)
                member = session.get(RoomMember, thread.member_id)
                if room is None or member is None:
                    return
                result = self.reply(session, room, member, thread_id, answer)
                if result.get("llm_called"):
                    self.analytics.attach_llm_usage(
                        session,
                        room,
                        source_id=thread_id,
                        input_type="secret_reply",
                        usage=result.get("usage"),
                        fallback=bool(result.get("fallback")),
                    )
        except Exception:
            # 失败回退为可重试状态，避免线程永久卡在 processing。
            with db_session() as session:
                thread = session.scalar(
                    select(SecretThread).where(SecretThread.public_id == thread_id)
                )
                if thread is not None and thread.status == "processing":
                    thread.status = "open"
                    thread.updated_at = utcnow()
                    thread.version = int(thread.version or 1) + 1

    def open_thread(
        self,
        session,
        room: Room,
        member: RoomMember,
        args: dict[str, Any],
    ) -> dict[str, Any]:
        if member.profile_id is None:
            return {"opened": False, "reason": "ai_member"}
        existing = session.scalar(
            select(SecretThread).where(
                SecretThread.room_id == room.id,
                SecretThread.member_id == member.id,
                SecretThread.status.in_(("open", "chatting")),
            )
        )
        if existing is not None:
            return self._thread_open_result(existing)
        current_node = str((room.state_json or {}).get("current_node_id") or "")
        limit = int(settings.secret_threads_per_node_limit or 0)
        if limit > 0 and current_node:
            node_threads = list(
                session.scalars(
                    select(SecretThread).where(
                        SecretThread.room_id == room.id,
                        SecretThread.member_id == member.id,
                        SecretThread.scene_id == current_node,
                    )
                ).all()
            )
            if len(node_threads) >= limit:
                return {
                    "opened": False,
                    "reason": "node_limit",
                    "limit": limit,
                    "current_node_id": current_node,
                }

        room_character = self.repo.get_room_character_for_member(
            session, room.id, member.id
        )
        if room_character is None:
            return {"opened": False, "reason": "no_character"}
        secret_line = str(active_sheet(room_character).get("secret_line") or "").strip()
        if not secret_line:
            return {"opened": False, "reason": "no_secret_line"}

        options = [
            str(option).strip()
            for option in (args.get("options") or [])
            if str(option).strip()
        ] or ["承认", "隐瞒", "撒谎", "转移话题"]
        suggested = self._suggest(secret_line, options)
        thread = SecretThread(
            public_id=f"st_{secrets.token_hex(4)}",
            room_id=room.id,
            member_id=member.id,
            profile_id=member.profile_id,
            scene_id=str(room.state_json.get("current_node_id") or ""),
            deadline_node_id=str(
                args.get("deadline_node_id")
                or room.state_json.get("current_node_id")
                or ""
            ),
            reason=str(args.get("reason") or "暗线相关事件").strip(),
            public_summary=str(args.get("public_summary") or "").strip(),
            secret_line=secret_line,
            options_json=options,
            suggested=suggested,
            default_choice=suggested,
            status="opening",
            turn=0,
            version=1,
        )
        session.add(thread)
        session.flush()
        self.repo.append_event(
            session,
            room,
            "secret.thread.opened",
            "dm",
            "dm",
            "ai",
            None,
            {
                "thread_id": thread.public_id,
                "profile_id": member.profile_id,
                "reason": thread.reason,
                "deadline_node_id": thread.deadline_node_id,
                "suggested": suggested,
            },
            canon=True,
        )
        if settings.llm_provider == "mock" or not settings.deepseek_api_key:
            # 无模型时保持确定性，立即给出首条私聊。
            self._apply_open(
                session,
                room,
                thread,
                self._rule_open(thread),
                profile_id=member.profile_id,
            )
        else:
            enqueue(
                session,
                room.id,
                "secret_open",
                {"thread_id": thread.public_id},
            )
        return self._thread_open_result(thread)

    def process_open(self, thread_id: str) -> None:
        with db_session() as session:
            thread = session.scalar(
                select(SecretThread).where(SecretThread.public_id == thread_id)
            )
            if thread is None or thread.status != "opening":
                return
            room = session.get(Room, thread.room_id)
            if room is None:
                return
            data = self._rule_open(thread)
            llm_called = False
            if settings.llm_provider != "mock" and settings.deepseek_api_key:
                try:
                    data = self._llm_open(thread)
                    llm_called = True
                except Exception:
                    data = self._rule_open(thread)
            self._apply_open(
                session,
                room,
                thread,
                data,
                profile_id=int(thread.profile_id or 0),
            )
            if llm_called:
                # 暗线首聊的模型调用也归到本线程，便于按 Agent 统计成本。
                self.analytics.attach_llm_usage(
                    session,
                    room,
                    source_id=thread.public_id,
                    input_type="secret_open",
                    usage=data.get("_usage"),
                    fallback=not bool(data.get("reply")),
                )

    def _rule_open(self, thread: SecretThread) -> dict[str, Any]:
        options = list(thread.options_json or [])
        suggested = self._suggest(thread.secret_line, options)
        return {
            "reply": (
                f"（暗线）{thread.reason}。\n"
                f"选项：{' / '.join(options)}\n"
                f"建议：{suggested}。若主线推进前你没有决定，将默认采用这个建议。"
            ),
            "suggested": suggested,
            "default_choice": suggested,
        }

    def _llm_open(self, thread: SecretThread) -> dict[str, Any]:
        system = (
            "你是暗线 Agent，只与该玩家私聊，主持人看不到完整对话。"
            "只输出 JSON："
            '{"reply":"首条私聊","suggested":"建议选项","default_choice":"默认选项"}。'
            "建议必须来自 options；reply 不得包含暗线原文。"
        )
        data, usage = self._call_llm_json(
            system,
            {
                "secret_line": thread.secret_line,
                "reason": thread.reason,
                "public_summary": thread.public_summary,
                "options": thread.options_json,
            },
        )
        data = dict(data)
        data["reply"] = self._sanitize_private(str(data.get("reply") or ""), thread)
        data["_usage"] = usage
        return data

    def _apply_open(
        self,
        session,
        room: Room,
        thread: SecretThread,
        data: dict[str, Any],
        *,
        profile_id: int,
    ) -> None:
        suggested = str(
            data.get("suggested")
            or thread.suggested
            or thread.default_choice
            or (thread.options_json or ["保持沉默"])[0]
        )
        thread.suggested = suggested
        thread.default_choice = str(data.get("default_choice") or suggested)
        thread.status = "open"
        thread.updated_at = utcnow()
        thread.version = int(thread.version or 1) + 1
        reply = str(data.get("reply") or "").strip() or self._rule_open(thread)["reply"]
        notice = (
            f"（若在主线推进前未作决定，将按建议「{thread.default_choice}」默认结算。）"
        )
        if "默认" not in reply:
            reply = f"{reply}\n{notice}"
        self._send_private(
            session,
            room,
            profile_id,
            reply,
            from_agent="secret_agent",
            thread_id=thread.public_id,
        )

    def reply(
        self,
        session,
        room: Room,
        member: RoomMember,
        thread_id: str,
        answer: str,
    ) -> dict[str, Any]:
        answer = answer.strip()
        if not answer:
            raise GameError("EMPTY_ANSWER", "回答不能为空", 422)
        thread = self._get_thread(session, room.id, member.id, thread_id)
        if thread.status not in {"open", "chatting", "processing"}:
            raise GameError("SECRET_THREAD_CLOSED", "暗线线程已结束", 409)

        self._append_private_reply(session, room, member.profile_id, thread_id, answer)
        thread.turn = int(thread.turn or 0) + 1
        if settings.llm_provider != "mock" and settings.deepseek_api_key:
            return self._llm_reply(session, room, member, thread, answer)
        vague = any(word in answer for word in ("不确定", "再想想", "为什么", "等等"))
        if vague and thread.turn < 2:
            thread.status = "chatting"
            thread.updated_at = utcnow()
            thread.version = int(thread.version or 1) + 1
            self._send_private(
                session,
                room,
                member.profile_id,
                (
                    "不用急着定。你可以直接选一个方向；"
                    f"如果最后仍未决定，主线推进时会默认「{thread.default_choice}」。"
                ),
                from_agent="secret_agent",
                thread_id=thread_id,
            )
            return {"status": "chatting", "thread_id": thread_id}

        resolution = self._resolve(
            session,
            room,
            thread,
            answer,
            status="resolved",
        )
        self._send_private(
            session,
            room,
            member.profile_id,
            f"已记录你的决定。{master_label_for_ruleset(room.ruleset_id)} 只会收到安全摘要，不会看到完整私聊。",
            from_agent="secret_agent",
            thread_id=thread_id,
        )
        return {
            "status": thread.status,
            "thread_id": thread_id,
            "resolution": resolution,
        }

    def check_deadlines(
        self,
        session,
        room: Room,
        resolved_node_id: str,
        next_node_id: str | None,
        run_sheet: dict[str, Any] | None = None,
    ) -> None:
        """主线推进到/越过 deadline 或终局时，未决定线程采用默认选择。"""
        key_nodes = (run_sheet or {}).get("key_nodes", [])
        order = {
            node.get("id"): index
            for index, node in enumerate(key_nodes)
            if str(node.get("kind") or "") != "recovery"
        }
        # recovery 节点按目的地节点定位，避免它追加到列表末尾后误判暗线 deadline。
        for node in key_nodes:
            if str(node.get("kind") or "") != "recovery":
                continue
            target = str((node.get("recovery") or {}).get("target_node_id") or "")
            if target in order:
                order[node.get("id")] = order[target]
        threads = list(
            session.scalars(
                select(SecretThread).where(
                    SecretThread.room_id == room.id,
                    SecretThread.status.in_(("open", "chatting")),
                )
            ).all()
        )
        for thread in threads:
            deadline_index = order.get(thread.deadline_node_id)
            if deadline_index is not None:
                resolved_index = order.get(resolved_node_id)
                next_index = order.get(next_node_id) if next_node_id else len(order)
                reached = (
                    resolved_index is not None and resolved_index >= deadline_index
                )
                passed = next_node_id is None or next_index > deadline_index
                if not reached and not passed:
                    continue
            elif (
                resolved_node_id != thread.deadline_node_id and next_node_id is not None
            ):
                continue
            self._resolve(
                session,
                room,
                thread,
                str(thread.default_choice or "保持沉默"),
                status="defaulted",
            )
            self._send_private(
                session,
                room,
                int(thread.profile_id or 0),
                (
                    "主线已经推进，未收到你的决定，"
                    f"已按建议默认选择：{thread.default_choice}。"
                ),
                from_agent="secret_agent",
                thread_id=thread.public_id,
            )

    def _get_thread(
        self, session, room_id: int, member_id: int, thread_id: str
    ) -> SecretThread:
        thread = session.scalar(
            select(SecretThread).where(
                SecretThread.room_id == room_id,
                SecretThread.public_id == thread_id,
            )
        )
        if thread is None or thread.member_id != member_id:
            raise GameError("SECRET_THREAD_NOT_FOUND", "暗线线程不存在", 404)
        return thread

    def _llm_reply(
        self,
        session,
        room: Room,
        member: RoomMember,
        thread: SecretThread,
        answer: str,
    ) -> dict[str, Any]:
        history = self._private_history(session, room, thread)
        usage: dict[str, Any] | None = None
        try:
            data = self._call_llm(thread, history, answer)
            usage = data.get("_usage")
        except Exception:
            data = {}
        reply = self._sanitize_private(str(data.get("reply") or ""), thread)
        if not reply:
            resolution = self._resolve(session, room, thread, answer, status="resolved")
            self._send_private(
                session,
                room,
                member.profile_id,
                "已记录你的决定。",
                from_agent="secret_agent",
                thread_id=thread.public_id,
            )
            return {
                "status": thread.status,
                "thread_id": thread.public_id,
                "resolution": resolution,
                "llm_called": True,
                "fallback": True,
                "usage": usage,
            }

        self._send_private(
            session,
            room,
            member.profile_id,
            reply,
            from_agent="secret_agent",
            thread_id=thread.public_id,
        )
        if not data.get("resolved"):
            thread.status = "chatting"
            thread.updated_at = utcnow()
            thread.version = int(thread.version or 1) + 1
            return {
                "status": "chatting",
                "thread_id": thread.public_id,
                "llm_called": True,
                "fallback": False,
                "usage": usage,
            }

        choice = str(data.get("choice") or answer).strip()[:64]
        summary = self._sanitize_summary(
            str(data.get("public_safe_summary") or ""), thread
        )
        resolution = self._resolve(
            session,
            room,
            thread,
            choice,
            status="resolved",
            public_safe_summary=summary,
            effects=list(data.get("effects") or []),
            constraints=[str(item) for item in data.get("constraints") or []],
        )
        return {
            "status": thread.status,
            "thread_id": thread.public_id,
            "resolution": resolution,
            "llm_called": True,
            "fallback": False,
            "usage": usage,
        }

    def _private_history(
        self, session, room: Room, thread: SecretThread
    ) -> list[dict[str, str]]:
        events = self.repo.list_events(session, room.id)
        history: list[dict[str, str]] = []
        for event in events:
            payload = event.get("payload") or {}
            if payload.get("thread_id") != thread.public_id:
                continue
            if event["type"] == "gm.message":
                history.append(
                    {"role": "assistant", "content": payload.get("text", "")}
                )
            elif event["type"] == "gm.reply":
                history.append({"role": "user", "content": payload.get("text", "")})
        # 私聊可能持续很多轮；只带最近 N 条并截断单条，避免 prompt 线性膨胀。
        limit = max(1, int(settings.llm_secret_history_messages))
        max_chars = max(40, int(settings.llm_secret_history_chars))
        return [
            {
                "role": message["role"],
                "content": str(message.get("content") or "")[:max_chars],
            }
            for message in history[-limit:]
        ]

    def _call_llm(
        self,
        thread: SecretThread,
        history: list[dict[str, str]],
        answer: str,
    ) -> dict[str, Any]:
        system = (
            "你是暗线 Agent，只与该玩家私聊，主持人看不到完整对话。"
            "只输出 JSON："
            '{"reply":"给玩家的私聊","resolved":false,'
            '"choice":"","public_safe_summary":"","effects":[],"constraints":[]}。'
            "当玩家已经做出明确决定时 resolved=true，并给出 choice、"
            "public_safe_summary（不得包含暗线原文，<=120字）、effects、constraints。"
        )
        started = time.perf_counter()
        data, usage = self._call_llm_json(
            system,
            {
                "secret_line": thread.secret_line,
                "reason": thread.reason,
                "public_summary": thread.public_summary,
                "options": thread.options_json,
                "suggested": thread.suggested,
                "history": history,
                "player_answer": answer,
            },
        )
        record_llm_usage(
            purpose="secret_thread",
            model=str(settings.deepseek_model or ""),
            usage=usage,
            room_id=thread.room_id,
            latency_ms=(time.perf_counter() - started) * 1000,
            metadata={
                "thread_id": thread.public_id,
                "member_id": thread.member_id,
            },
        )
        data = dict(data)
        data["_usage"] = usage
        return data

    def _call_llm_json(
        self, system: str, payload_data: dict[str, Any]
    ) -> tuple[dict[str, Any], dict[str, Any] | None]:
        payload = {
            "model": settings.deepseek_model,
            "temperature": 0.6,
            "max_tokens": settings.llm_secret_max_tokens,
            "messages": [
                {"role": "system", "content": system},
                {
                    "role": "user",
                    "content": json.dumps(payload_data, ensure_ascii=False),
                },
            ],
            **reasoning_effort_param(),
        }
        headers = {
            "Authorization": f"Bearer {settings.deepseek_api_key}",
            "Content-Type": "application/json",
        }
        with httpx.Client(timeout=30) as client:
            response = client.post(
                f"{settings.deepseek_base_url.rstrip('/')}/chat/completions",
                json=payload,
                headers=headers,
            )
            response.raise_for_status()
            payload_json = response.json()
            content = payload_json["choices"][0]["message"]["content"]
            usage = payload_json.get("usage")
        start = content.find("{")
        end = content.rfind("}")
        if start < 0 or end <= start:
            return {}, usage
        return json.loads(content[start : end + 1]), usage

    def _sanitize_private(self, text: str, thread: SecretThread) -> str:
        """即使私聊也不允许模型逐字回显暗线原文。"""
        text = text.strip()
        if text and thread.secret_line and thread.secret_line in text:
            return "（暗线）这件事我们以后再谈。你先说说你的打算。"
        return text

    def _sanitize_summary(self, summary: str, thread: SecretThread) -> str:
        summary = summary.strip()
        if not summary:
            return ""
        if thread.secret_line and thread.secret_line in summary:
            return "该角色已就暗线相关事件做出决定。"
        return summary[:120]

    def _resolve(
        self,
        session,
        room: Room,
        thread: SecretThread,
        choice: str,
        *,
        status: str,
        public_safe_summary: str | None = None,
        effects: list[dict[str, Any]] | None = None,
        constraints: list[str] | None = None,
    ) -> dict[str, Any]:
        thread.status = status
        thread.updated_at = utcnow()
        thread.resolved_at = utcnow()
        thread.version = int(thread.version or 1) + 1
        resolution = {
            "thread_id": thread.public_id,
            "status": status,
            "choice": choice,
            "public_safe_summary": public_safe_summary
            or (
                "该角色已就暗线相关事件做出决定。"
                if status == "resolved"
                else f"主线已推进，该角色按默认「{choice}」处理暗线事件。"
            ),
            "effects": effects
            or [{"type": "flag", "value": f"secret_choice:{thread.public_id}"}],
            "constraints": constraints or ["不要在公开叙事中点破暗线原文"],
        }
        thread.resolution_json = resolution
        self.repo.append_event(
            session,
            room,
            "secret.thread.resolved",
            "dm",
            "dm",
            "ai",
            None,
            resolution,
            canon=True,
        )
        # 暗线内容是私聊，不能因为选择“承认”就自动广播到桌面。
        # 只有玩家显式调用 share_secret 才会产生 secret.shared。
        return resolution

    def _thread_open_result(self, thread: SecretThread) -> dict[str, Any]:
        return {
            "opened": True,
            "thread_id": thread.public_id,
            "options": list(thread.options_json or []),
            "suggested": thread.suggested,
            "deadline_node_id": thread.deadline_node_id,
        }

    def _suggest(self, secret_line: str, options: list[str]) -> str:
        if "隐瞒" in options:
            return "隐瞒"
        if "承认" in options and any(
            word in secret_line for word in ("复仇", "揭发", "坦白", "赎罪")
        ):
            return "承认"
        if "转移话题" in options:
            return "转移话题"
        return options[0] if options else "保持沉默"

    def _send_private(
        self,
        session,
        room: Room,
        profile_id: int,
        text: str,
        *,
        from_agent: str,
        thread_id: str | None = None,
    ) -> None:
        self.repo.append_event(
            session,
            room,
            "gm.message",
            f"gm:{profile_id}",
            f"player:{profile_id}",
            "ai",
            None,
            {
                "text": text,
                "from": from_agent,
                "thread_id": thread_id,
                "target_profile_id": profile_id,
            },
            canon=True,
        )

    def _append_private_reply(
        self,
        session,
        room: Room,
        profile_id: int,
        thread_id: str,
        text: str,
    ) -> None:
        self.repo.append_event(
            session,
            room,
            "gm.reply",
            f"gm:{profile_id}",
            f"player:{profile_id}",
            "player",
            None,
            {"text": text, "thread_id": thread_id},
            canon=True,
        )
