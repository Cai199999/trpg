from sqlalchemy.orm import Session

from app.config import settings
from app.domain.views import MessageView
from app.infrastructure.db.models import Room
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
