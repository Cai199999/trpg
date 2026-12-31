"""GameService 切片：AI 同伴提案行动。

从 game_service.py 抽离 AI 玩家提议、接受/拒绝提议方法，通过 Mixin 复用原服务依赖。
"""

from __future__ import annotations

import copy
import secrets
from typing import Any

from sqlalchemy import select

from app.domain.errors import GameError
from app.domain.views import SessionView
from app.infrastructure.db.models import Event, utcnow
from app.infrastructure.db.session import db_session
from app.domain.rulesets.spi import active_sheet_for as active_sheet


class GameAIProposalMixin:
    def ai_player_action(
        self,
        session_id: int,
        host_profile_id: int | None,
        *,
        member_id: int | None = None,
    ) -> dict[str, Any]:
        """让一个 AI 玩家基于公开场景生成并执行一次行动。"""
        self.ensure_ai_introductions(session_id)
        with db_session() as session:
            room = self._require_room(session, session_id)
            if room.status != "playing":
                raise GameError("ROOM_NOT_PLAYING", "房间不在进行中", 409)
            if host_profile_id is not None:
                self._require_host(room, host_profile_id)
            members = [
                member
                for member in self.repo.list_members(session, room.id)
                if member.is_ai
            ]
            if not members:
                raise GameError("AI_MEMBER_NOT_FOUND", "房间里没有 AI 玩家", 404)
            if member_id is not None:
                member = next(
                    (item for item in members if item.id == int(member_id)), None
                )
                if member is None:
                    raise GameError("AI_MEMBER_NOT_FOUND", "找不到该 AI 玩家", 404)
            else:
                state = dict(room.state_json or {})
                cursor = int(state.get("ai_action_cursor", 0) or 0)
                member = members[cursor % len(members)]
                state["ai_action_cursor"] = cursor + 1
                self.repo.update_state(session, room, state)
            character = active_sheet(self._member_character(session, room, member))
            run_sheet = room.run_sheet_json or {}
            state = dict(room.state_json or {})
            current_node_id = str(state.get("current_node_id") or "")
            node = next(
                (
                    item
                    for item in run_sheet.get("key_nodes", [])
                    if item.get("id") == current_node_id
                ),
                None,
            )
            node_info = None
            if node is not None:
                node_info = {
                    **node,
                    "beats_done": int(
                        (state.get("node_beats") or {}).get(current_node_id, 0) or 0
                    ),
                    "beats_required": max(1, int(node.get("beats_required") or 1)),
                }
            recent = [
                message.text
                for message in self.repo.list_messages(session, room.id)
                if message.kind == "narration"
            ][-3:]
            room_title = room.title
            premise = str(run_sheet.get("premise") or "")
            member_name = str(character.get("name") or "AI")
            companions: list[str] = []
            for other_member in self.repo.list_members(session, room.id):
                if other_member.id == member.id:
                    continue
                other_character = self.repo.get_room_character_for_member(
                    session, room.id, other_member.id
                )
                if other_character is not None:
                    other_name = str(active_sheet(other_character).get("name") or "")
                    if other_name:
                        companions.append(other_name)
        turn = self.ai_players.choose_turn(
            room_title=room_title,
            premise=premise,
            node=node_info,
            character=character,
            recent=recent,
            companions=companions,
        )
        action = turn["action"]
        discussion = str(turn.get("discussion") or "").strip()
        # 不做投票；一次故事输出只由一名 AI 以角色口吻提出一个提议。
        secret = str(character.get("secret_line") or "").strip()
        if secret:
            action = action.replace(secret, "……")
            discussion = discussion.replace(secret, "……")
        # 讨论与提议合并成一条消息：每名相关 AI 每次叙事只说一遍。
        proposal_text = (
            f"{discussion[:120]}\n提议：{action}" if discussion else f"提议：{action}"
        )
        # 铁律：AI 只能在讨论区提出提议；不执行、不替玩家决定。
        # 每个 AI 在每次对局主持 Agent 输出后最多提议一次。
        proposal_id = secrets.token_hex(6)
        with db_session() as session:
            room = self._require_room(session, session_id)
            if room.status != "playing":
                raise GameError("ROOM_NOT_PLAYING", "房间不在进行中", 409)
            state = dict(room.state_json or {})
            last_narrative = session.scalar(
                select(Event)
                .where(
                    Event.room_id == room.id,
                    Event.type == "narrative.completed",
                )
                .order_by(Event.seq.desc())
                .limit(1)
            )
            narrative_seq = int(last_narrative.seq) if last_narrative else 0
            existing = session.scalars(
                select(Event).where(
                    Event.room_id == room.id,
                    Event.type == "room.chat",
                    Event.seq > narrative_seq,
                )
            ).all()
            if any(
                (event.payload_json or {}).get("proposal_id")
                and int((event.payload_json or {}).get("proposal_member_id") or 0)
                == member.id
                for event in existing
            ):
                return {
                    "member_id": member.id,
                    "member_name": member_name,
                    "discussion": "",
                    "action": "",
                    "proposal_id": None,
                    "status": "already_proposed",
                }
            proposed_map = dict(state.get("ai_proposal_seq") or {})
            if int(proposed_map.get(str(member.id), -1) or -1) == narrative_seq:
                # 本轮对局主持 Agent 输出后已经提议过，不重复生成。
                return {
                    "member_id": member.id,
                    "member_name": member_name,
                    "discussion": "",
                    "action": "",
                    "proposal_id": None,
                    "status": "already_proposed",
                }
            proposed_map[str(member.id)] = narrative_seq
            state["ai_proposal_seq"] = proposed_map
            proposals = dict(state.get("ai_proposals") or {})
            proposals[proposal_id] = {
                "proposal_id": proposal_id,
                "member_id": member.id,
                "member_name": member_name,
                "action": action,
                "status": "proposed",
                "narrative_seq": narrative_seq,
                "created_at": utcnow().isoformat(),
            }
            state["ai_proposals"] = proposals
            self.repo.update_state(session, room, state)
            self.repo.append_event(
                session,
                room,
                "room.chat",
                "table",
                "table",
                "ai",
                member.id,
                {
                    "text": proposal_text,
                    "author_name": member_name,
                    "ai": True,
                    "proposal_id": proposal_id,
                    "proposal_action": action,
                    "proposal_status": "proposed",
                    "proposal_member_id": member.id,
                    "narrative_seq": narrative_seq,
                },
            )
        return {
            "member_id": member.id,
            "member_name": member_name,
            "discussion": discussion,
            "action": action,
            "proposal_id": proposal_id,
            "status": "proposed",
        }

    def accept_ai_proposal(
        self, session_id: int, profile_id: int, proposal_id: str
    ) -> SessionView:
        """房主采纳 AI 提议：由引擎执行该 AI 的行动并推进回合。"""
        with db_session() as session:
            room = self._require_room(session, session_id)
            self._require_host(room, profile_id)
            if room.status != "playing":
                raise GameError("ROOM_NOT_PLAYING", "房间不在进行中", 409)
            state = dict(room.state_json or {})
            proposals = dict(state.get("ai_proposals") or {})
            raw_proposal = proposals.get(proposal_id)
            if (
                not isinstance(raw_proposal, dict)
                or raw_proposal.get("status") not in {"pending", "proposed"}
            ):
                raise GameError("PROPOSAL_NOT_FOUND", "提议不存在或已处理", 404)
            # 必须复制后再改状态，避免原地修改 JSON 列里的嵌套 dict
            # 导致 SQLAlchemy 检测不到变化而无法落库。
            proposal = copy.deepcopy(raw_proposal)
            member_id = int(proposal.get("member_id") or 0)
            proposal["status"] = "accepted"
            proposals[proposal_id] = proposal
            state["ai_proposals"] = proposals
            self.repo.update_state(session, room, state)
            self.repo.append_event(
                session,
                room,
                "room.chat",
                "table",
                "table",
                "system",
                None,
                {
                    "text": f"✅ 房主采纳了 {proposal.get('member_name')} 的提议。",
                    "ai": False,
                    "system": True,
                    "proposal_id": proposal_id,
                    "proposal_status": "accepted",
                    "proposal_member_id": member_id,
                },
            )
        view = self.act(
            session_id,
            str(proposal.get("action") or ""),
            profile_id=None,
            member_id=member_id,
            visibility="table",
        )
        return view

    def reject_ai_proposal(
        self, session_id: int, profile_id: int, proposal_id: str
    ) -> SessionView:
        """房主跳过 AI 提议：不执行行动，直接推进回合。"""
        with db_session() as session:
            room = self._require_room(session, session_id)
            self._require_host(room, profile_id)
            state = dict(room.state_json or {})
            proposals = dict(state.get("ai_proposals") or {})
            raw_proposal = proposals.get(proposal_id)
            if (
                not isinstance(raw_proposal, dict)
                or raw_proposal.get("status") not in {"pending", "proposed"}
            ):
                raise GameError("PROPOSAL_NOT_FOUND", "提议不存在或已处理", 404)
            proposal = copy.deepcopy(raw_proposal)
            proposal["status"] = "rejected"
            proposals[proposal_id] = proposal
            state["ai_proposals"] = proposals
            self.repo.update_state(session, room, state)
            self.repo.append_event(
                session,
                room,
                "room.chat",
                "table",
                "table",
                "system",
                None,
                {
                    "text": f"⏭ 房主跳过了 {proposal.get('member_name')} 的提议。",
                    "ai": False,
                    "system": True,
                    "proposal_id": proposal_id,
                    "proposal_status": "rejected",
                    "proposal_member_id": int(proposal.get("member_id") or 0),
                },
            )
            return self._build_view(session, room, profile_id=profile_id)

