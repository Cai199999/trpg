from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.domain.views import MessageView
from app.infrastructure.db.models import Room, RoomCharacter, RoomMember, SessionArchive
from app.infrastructure.db.repository import GameRepository


class MemoryService:
    """滚动摘要：每 N 轮把最近对话压缩成内部事件，供下一次上下文使用。"""

    def __init__(self, repo: GameRepository, every: int | None = None) -> None:
        self.repo = repo
        self.every = every or settings.memory_summary_every

    def maybe_summarize(self, session: Session, room: Room) -> dict | None:
        state = dict(room.state_json or {})
        turn_count = int(state.get("turn_count", 0)) + 1
        state["turn_count"] = turn_count
        self.repo.update_state(session, room, state)
        if turn_count % self.every != 0:
            return None

        recent = self.repo.list_messages(session, room.id, include_chat=False)[-(self.every * 2) :]
        text = self._build_summary(room, state, recent)
        payload = {
            "text": text,
            "turn_from": turn_count - self.every + 1,
            "turn_to": turn_count,
            "current_node_id": state.get("current_node_id"),
            "resolved_nodes": state.get("resolved_nodes", []),
            "clue_ids": state.get("clues", []),
        }
        self.repo.append_event(
            session,
            room,
            "memory.summary",
            "system",
            "dm",
            "system",
            None,
            payload,
        )
        return payload

    def _build_summary(self, room: Room, state: dict, recent: list[MessageView]) -> str:
        run_sheet = room.run_sheet_json or {}
        node_title = ""
        for node in run_sheet.get("key_nodes", []):
            if node.get("id") == state.get("current_node_id"):
                node_title = node.get("title", "")
                break
        resolved_titles = [
            node.get("title", node.get("id", ""))
            for node in run_sheet.get("key_nodes", [])
            if node.get("id") in state.get("resolved_nodes", [])
            and str(node.get("kind") or "") != "recovery"
        ]
        clue_texts = [
            clue.get("text", "")
            for clue in run_sheet.get("clues", [])
            if clue.get("id") in state.get("clues", [])
        ]
        lines = [f"当前目标：{node_title or '未知'}"]
        if resolved_titles:
            lines.append("已推进：" + "、".join(resolved_titles))
        if clue_texts:
            lines.append("已发现：" + "；".join(clue_texts))
        compressed: list[tuple[str, int]] = []
        for message in recent:
            text = message.text.replace("\n", " ")
            if len(text) > 80:
                text = text[:80] + "…"
            line = f"{message.role}：{text}"
            if compressed and compressed[-1][0] == line:
                compressed[-1] = (line, compressed[-1][1] + 1)
            else:
                compressed.append((line, 1))
        for line, count in compressed:
            lines.append(line if count == 1 else f"{line}（×{count}）")
        return "\n".join(lines)[:1200]


    def archive_room(self, session: Session, room: Room) -> list[int]:
        """对局结束时为每个参与者归档摘要；供跨局冷档案检索使用。"""
        if room.status != "ended":
            return []
        state = dict(room.state_json or {})
        run_sheet = room.run_sheet_json or {}
        summary = self._build_archive_summary(session, room, state, run_sheet)
        run_sheet_summary = {
            "id": run_sheet.get("id") or room.module_id or "",
            "title": run_sheet.get("title") or room.title,
            "module_id": room.module_id or "",
            "premise": str(run_sheet.get("premise") or "")[:500],
            "ending_id": state.get("ending_id"),
            "resolved_nodes": list(state.get("resolved_nodes") or []),
            "clues": list(state.get("clues") or []),
            "conclusions": list((state.get("conclusions") or {}).keys())
            if isinstance(state.get("conclusions"), dict)
            else [],
        }
        transcript = {
            "turn_count": int(state.get("turn_count", 0) or 0),
            "ending": state.get("ending"),
            "ending_epilogue": state.get("ending_epilogue"),
            "world_clock_min": int(state.get("world_clock_min", 0) or 0),
        }
        members = list(
            session.scalars(
                select(RoomMember).where(RoomMember.room_id == room.id)
            ).all()
        )
        archived: list[int] = []
        for member in members:
            if not member.profile_id or member.role == "gm":
                continue
            room_character = session.scalar(
                select(RoomCharacter).where(
                    RoomCharacter.room_id == room.id,
                    RoomCharacter.member_id == member.id,
                )
            )
            character_snapshots = {}
            if room_character is not None:
                character_snapshots[str(member.id)] = {
                    "name": str((room_character.state_json or {}).get("name") or ""),
                    "sheet": room_character.state_json or {},
                }
            archive = session.scalar(
                select(SessionArchive).where(
                    SessionArchive.profile_id == member.profile_id,
                    SessionArchive.room_id == room.id,
                )
            )
            if archive is None:
                archive = SessionArchive(
                    user_id=room.host_id,
                    profile_id=member.profile_id,
                    room_id=room.id,
                    title=room.title,
                    ended_at=room.ended_at,
                    summary=summary,
                    transcript_json=transcript,
                    character_snapshots_json=character_snapshots,
                    run_sheet_summary=run_sheet_summary,
                    ruleset_id=room.ruleset_id,
                    ruleset_version=room.ruleset_version or "",
                    content_pack_id=room.content_pack_id,
                    content_pack_version=room.content_pack_version,
                    size_bytes=len(summary.encode("utf-8")),
                    status="active",
                )
                session.add(archive)
                session.flush()
            else:
                archive.title = room.title
                archive.ended_at = room.ended_at
                archive.summary = summary
                archive.transcript_json = transcript
                archive.character_snapshots_json = character_snapshots
                archive.run_sheet_summary = run_sheet_summary
                archive.size_bytes = len(summary.encode("utf-8"))
                archive.status = "active"
            archived.append(archive.id)
        return archived

    def _build_archive_summary(
        self,
        session: Session,
        room: Room,
        state: dict,
        run_sheet: dict,
    ) -> str:
        node_titles = {
            str(node.get("id") or ""): str(node.get("title") or "")
            for node in run_sheet.get("key_nodes") or []
        }
        resolved_titles = [
            node_titles[node_id]
            for node_id in (state.get("resolved_nodes") or [])
            if node_id in node_titles
        ]
        clue_texts = [
            str(clue.get("text") or "")
            for clue in run_sheet.get("clues") or []
            if str(clue.get("id") or "") in (state.get("clues") or [])
        ]
        conclusion_texts = []
        conclusions_state = state.get("conclusions") or {}
        if isinstance(conclusions_state, dict):
            conclusion_texts = [
                str(item.get("text") or "")
                for item in run_sheet.get("conclusions") or []
                if str(item.get("id") or "") in conclusions_state
            ]
        lines = [
            f"标题：{room.title}",
            f"结局：{state.get('ending') or state.get('ending_id') or '未记录'}",
        ]
        if resolved_titles:
            lines.append("已推进节点：" + "、".join(resolved_titles))
        if clue_texts:
            lines.append("已发现线索：" + "；".join(clue_texts))
        if conclusion_texts:
            lines.append("已形成结论：" + "；".join(conclusion_texts))
        return "\n".join(lines)[:2000]
