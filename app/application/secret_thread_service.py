"""暗线线程：主 GM 静默开启，暗线 Agent 与玩家私聊，结果以紧凑状态回注。

P0 状态存 room.state_json["secret_threads"]，不新增表：
- open_thread 立即返回，不阻塞主对话；
- 私聊只写 gm:<profile_id> 频道；
- 主线推进到 deadline 节点时，未决定线程自动采用建议默认选择；
- 主 GM 上下文只注入 status=resolved/defaulted 的 public_safe_summary 与 effects。
"""

from __future__ import annotations

import copy
import secrets
import time
from typing import Any

from app.domain.errors import GameError
from app.infrastructure.db.models import Room, RoomMember
from app.infrastructure.db.repository import GameRepository
from app.rulesets.custom_d100.common import active_sheet


class SecretThreadService:
    def __init__(self, repo: GameRepository | None = None) -> None:
        self.repo = repo or GameRepository()

    def open_thread(
        self,
        session,
        room: Room,
        member: RoomMember,
        args: dict[str, Any],
    ) -> dict[str, Any]:
        if member.profile_id is None:
            return {"opened": False, "reason": "ai_member"}
        room_character = self.repo.get_room_character_for_member(
            session, room.id, member.id
        )
        if room_character is None:
            return {"opened": False, "reason": "no_character"}
        secret_line = str(active_sheet(room_character).get("secret_line") or "").strip()
        if not secret_line:
            return {"opened": False, "reason": "no_secret_line"}

        state = dict(room.state_json or {})
        threads = copy.deepcopy(state.get("secret_threads") or {})
        thread_id = f"st_{secrets.token_hex(3)}"
        options = [
            str(option).strip()
            for option in (args.get("options") or [])
            if str(option).strip()
        ] or ["承认", "隐瞒", "撒谎", "转移话题"]
        # 默认选择由暗线 Agent 给出，同时作为给玩家的建议选项。
        suggested = self._suggest(secret_line, options)
        deadline_node_id = str(
            args.get("deadline_node_id") or state.get("current_node_id") or ""
        )
        reason = str(args.get("reason") or "暗线相关事件").strip()
        threads[thread_id] = {
            "id": thread_id,
            "profile_id": member.profile_id,
            "member_id": member.id,
            "scene_id": state.get("current_node_id"),
            "deadline_node_id": deadline_node_id,
            "reason": reason,
            "secret_line": secret_line,
            "options": options,
            "suggested": suggested,
            "default_choice": suggested,
            "status": "open",
            "turn": 0,
            "resolution": None,
            "created_at": time.time(),
        }
        state["secret_threads"] = threads
        self.repo.update_state(session, room, state)
        self.repo.append_event(
            session,
            room,
            "secret.thread.opened",
            "dm",
            "dm",
            "ai",
            None,
            {
                "thread_id": thread_id,
                "profile_id": member.profile_id,
                "reason": reason,
                "deadline_node_id": deadline_node_id,
                "suggested": suggested,
            },
            canon=True,
        )
        self._send_private(
            session,
            room,
            member.profile_id,
            (
                f"（暗线）{reason}。\n"
                f"选项：{' / '.join(options)}\n"
                f"建议：{suggested}。若主线推进前你没有决定，将默认采用这个建议。"
            ),
            from_agent="secret_agent",
        )
        return {
            "opened": True,
            "thread_id": thread_id,
            "options": options,
            "suggested": suggested,
            "deadline_node_id": deadline_node_id,
        }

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
        state = dict(room.state_json or {})
        threads = copy.deepcopy(state.get("secret_threads") or {})
        thread = threads.get(thread_id)
        if (
            not isinstance(thread, dict)
            or int(thread.get("member_id") or 0) != member.id
        ):
            raise GameError("SECRET_THREAD_NOT_FOUND", "暗线线程不存在", 404)
        if thread.get("status") not in {"open", "chatting"}:
            raise GameError("SECRET_THREAD_CLOSED", "暗线线程已结束", 409)

        self._append_private_reply(session, room, member.profile_id, thread_id, answer)
        thread["turn"] = int(thread.get("turn", 0)) + 1
        vague = any(word in answer for word in ("不确定", "再想想", "为什么", "等等"))
        if vague and thread["turn"] < 2:
            thread["status"] = "chatting"
            threads[thread_id] = thread
            state["secret_threads"] = threads
            self.repo.update_state(session, room, state)
            self._send_private(
                session,
                room,
                member.profile_id,
                (
                    "不用急着定。你可以直接选一个方向；"
                    f"如果最后仍未决定，主线推进时会默认「{thread['default_choice']}」。"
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
        threads[thread_id] = thread
        state["secret_threads"] = threads
        self.repo.update_state(session, room, state)
        self._send_private(
            session,
            room,
            member.profile_id,
            "已记录你的决定。主 GM 只会收到安全摘要，不会看到完整私聊。",
            from_agent="secret_agent",
            thread_id=thread_id,
        )
        return {
            "status": thread["status"],
            "thread_id": thread_id,
            "resolution": resolution,
        }

    def check_deadlines(
        self,
        session,
        room: Room,
        state: dict[str, Any],
        resolved_node_id: str,
        next_node_id: str | None,
        run_sheet: dict[str, Any] | None = None,
    ) -> None:
        """主线推进到/越过 deadline 或终局时，未决定线程采用默认选择。"""
        threads = copy.deepcopy(state.get("secret_threads") or {})
        order = {
            node.get("id"): index
            for index, node in enumerate((run_sheet or {}).get("key_nodes", []))
        }
        changed = False
        for thread_id, thread in threads.items():
            if not isinstance(thread, dict):
                continue
            if thread.get("status") not in {"open", "chatting"}:
                continue
            deadline = str(thread.get("deadline_node_id") or "")
            deadline_index = order.get(deadline)
            if deadline_index is not None:
                resolved_index = order.get(resolved_node_id)
                next_index = order.get(next_node_id) if next_node_id else len(order)
                reached = (
                    resolved_index is not None and resolved_index >= deadline_index
                )
                passed = next_node_id is None or next_index > deadline_index
                if not reached and not passed:
                    continue
            elif resolved_node_id != deadline and next_node_id is not None:
                continue
            self._resolve(
                session,
                room,
                thread,
                str(thread.get("default_choice") or "保持沉默"),
                status="defaulted",
            )
            self._send_private(
                session,
                room,
                int(thread.get("profile_id") or 0),
                (
                    "主线已经推进，未收到你的决定，"
                    f"已按建议默认选择：{thread.get('default_choice')}。"
                ),
                from_agent="secret_agent",
                thread_id=thread_id,
            )
            changed = True
        if changed:
            state["secret_threads"] = threads

    def _suggest(self, secret_line: str, options: list[str]) -> str:
        """暗线 Agent 的建议：优先保护秘密，其次按暗线性质选择。"""
        if "隐瞒" in options:
            return "隐瞒"
        if "承认" in options and any(
            word in secret_line for word in ("复仇", "揭发", "坦白", "赎罪")
        ):
            return "承认"
        if "转移话题" in options:
            return "转移话题"
        return options[0] if options else "保持沉默"

    def _resolve(
        self,
        session,
        room: Room,
        thread: dict[str, Any],
        choice: str,
        *,
        status: str,
    ) -> dict[str, Any]:
        thread["status"] = status
        resolution = {
            "thread_id": thread["id"],
            "status": status,
            "choice": choice,
            "public_safe_summary": (
                "该角色已就暗线相关事件做出决定。"
                if status == "resolved"
                else f"主线已推进，该角色按默认「{choice}」处理暗线事件。"
            ),
            "effects": [{"type": "flag", "value": f"secret_choice:{thread['id']}"}],
            "constraints": ["不要在公开叙事中点破暗线原文"],
        }
        thread["resolution"] = resolution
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
        if any(word in choice for word in ("公开", "坦白", "说出", "承认")):
            self.repo.append_event(
                session,
                room,
                "secret.shared",
                "table",
                "table",
                "player",
                thread.get("member_id"),
                {
                    "text": f"（公开暗线）{thread.get('secret_line', '')}",
                    "author_name": "玩家",
                },
                canon=True,
            )
        return resolution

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
