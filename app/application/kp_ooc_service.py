"""AI KP 的只读桌聊（OOC）同步服务。

边界：
- 只允许 AI 主持房间（dm_mode=False）使用；人类 KP 房间直接走真人交流；
- 只读公开投影：不注入 gm_truth、隐藏节点、未发现线索、NPC 秘密/暗线、结局条件；
- 不提供工具、不掷骰、不写状态、不推进回合/时钟，事件只落 room.chat 公开频道；
- 输出经过公开频道硬约束守卫（秘密/内部 ID/工具名/系统提示/规则越权）。
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from app.application.kp_assist_quality_service import check_gm_assist_output


def _safe_public_npc(npc: dict[str, Any]) -> dict[str, Any]:
    public_identity = npc.get("public_identity")
    if isinstance(public_identity, dict):
        public_identity = json.dumps(public_identity, ensure_ascii=False)
    return {
        "name": str(npc.get("name") or ""),
        "role": str(npc.get("role") or ""),
        "public_identity": str(public_identity or npc.get("description") or "")[:160],
    }


def build_public_snapshot(session: Any, repo: Any, room: Any) -> dict[str, Any]:
    """构造可对所有玩家公开的只读故事快照。"""
    run_sheet = room.run_sheet_json or {}
    state = room.state_json or {}
    nodes = [
        node
        for node in (run_sheet.get("key_nodes") or [])
        if isinstance(node, dict)
    ]
    current_id = str(state.get("current_node_id") or "")
    current_node = next(
        (node for node in nodes if str(node.get("id") or "") == current_id),
        None,
    )
    current_public: dict[str, Any] = {}
    if current_node is not None:
        guidance = (
            current_node.get("guidance")
            if isinstance(current_node.get("guidance"), dict)
            else {}
        )
        current_public = {
            "title": str(current_node.get("title") or ""),
            "summary": str(current_node.get("summary") or "")[:300],
            "objective": str(
                guidance.get("story")
                or guidance.get("standard")
                or current_node.get("objective")
                or ""
            )[:300],
        }
    resolved_ids = set(str(item) for item in (state.get("resolved_nodes") or []))
    resolved_titles = [
        str(node.get("title") or node.get("id") or "")
        for node in nodes
        if str(node.get("id") or "") in resolved_ids
    ]
    discovered_ids = {str(item) for item in (state.get("clues") or [])}
    discovered_clues = [
        str(clue.get("text") or "")[:300]
        for clue in (run_sheet.get("clues") or [])
        if isinstance(clue, dict)
        and str(clue.get("id") or "") in discovered_ids
        and str(clue.get("text") or "").strip()
    ][:12]
    party: list[dict[str, str]] = []
    for member in repo.list_members(session, room.id):
        if member.role == "gm":
            continue
        room_character = repo.get_room_character_for_member(
            session, room.id, member.id
        )
        sheet = (
            (room_character.state_json or room_character.snapshot_json or {})
            if room_character is not None
            else {}
        )
        name = str(sheet.get("name") or "").strip()
        if not name:
            continue
        party.append(
            {
                "name": name,
                "occupation": str(
                    sheet.get("occupation") or sheet.get("class") or ""
                )[:60],
            }
        )
    npcs = [
        _safe_public_npc(npc)
        for npc in (run_sheet.get("npcs") or [])
        if isinstance(npc, dict) and str(npc.get("name") or "").strip()
    ][:12]
    recent_narrations: list[str] = []
    try:
        messages = repo.list_messages(
            session,
            room.id,
            include_chat=False,
            include_dm=False,
            include_player_gm=False,
        )
        recent_narrations = [
            str(message.text or "")[:320]
            for message in messages
            if str(message.kind or "") == "narration"
            and str(message.text or "").strip()
        ][-2:]
    except Exception:
        recent_narrations = []
    snapshot = {
        "title": str(room.title or run_sheet.get("title") or ""),
        "ruleset_id": str(room.ruleset_id or ""),
        "room_status": str(getattr(room, "status", "") or ""),
        "premise": str(run_sheet.get("premise") or "")[:500],
        "current_node": current_public,
        "resolved_nodes": resolved_titles[:20],
        "discovered_clues": discovered_clues,
        "party": party,
        "npcs": npcs,
        "recent_narrations": recent_narrations,
        "clock_min": int(state.get("clock_min", 0) or 0),
    }
    canonical = json.dumps(snapshot, ensure_ascii=False, sort_keys=True)
    snapshot["snapshot_hash"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
    return snapshot


def public_chat_history(
    session: Any, repo: Any, room: Any, *, limit: int = 8
) -> list[dict[str, str]]:
    """最近公开桌聊历史（只含公开桌聊内容，不含 DM 频道与秘密）。"""
    try:
        messages = repo.list_messages(
            session,
            room.id,
            include_chat=True,
            include_dm=False,
            include_player_gm=False,
        )
    except Exception:
        return []
    rows: list[dict[str, str]] = []
    room_status = str(getattr(room, "status", "") or "")
    for message in messages:
        if str(message.kind or "") != "chat":
            continue
        payload = message.payload if isinstance(message.payload, dict) else {}
        # 准备阶段的 KP 对话不进入正式开始后的 KP Agent 上下文。
        if (
            room_status != "lobby"
            and str(payload.get("phase") or "") == "prep_chat"
        ):
            continue
        text = str(message.text or "").strip()
        if not text:
            continue
        rows.append(
            {
                "author": str(message.role or ""),
                "text": text[:400],
            }
        )
    return rows[-max(1, int(limit or 8)) :]


def build_kp_ooc_context(
    snapshot: dict[str, Any],
    *,
    history: list[dict[str, str]],
    question: str,
    master_label: str = "KP",
) -> dict[str, Any]:
    return {
        "phase": "kp_ooc",
        "mode": "kp_ooc",
        "ruleset": {
            "id": str(snapshot.get("ruleset_id") or ""),
            "master_label": master_label,
        },
        "public_snapshot": snapshot,
        "history": list(history),
        "question": question,
    }


def public_progress_summary(snapshot: dict[str, Any]) -> str:
    current = snapshot.get("current_node") or {}
    lines = [
        f"公开进度：{snapshot.get('title') or '当前故事'}",
        (
            f"当前场景：{current.get('title') or '尚未进入场景'}"
            + (f"；{current.get('objective')}" if current.get("objective") else "")
        ),
    ]
    if snapshot.get("room_status") == "lobby" and snapshot.get("premise"):
        lines.append(f"准备阶段故事梗概：{str(snapshot.get('premise'))[:240]}")
    clues = snapshot.get("discovered_clues") or []
    if clues:
        lines.append("已发现线索：" + "；".join(str(item)[:80] for item in clues[:5]))
    else:
        lines.append("已发现线索：暂无")
    party = snapshot.get("party") or []
    if party:
        lines.append(
            "同行角色："
            + "、".join(
                item.get("name", "")
                + (f"（{item['occupation']}）" if item.get("occupation") else "")
                for item in party[:6]
            )
        )
    lines.append("以上只包含当前公开信息；隐藏设定、未来节点与秘密不会在桌聊中公开。")
    return "\n".join(lines)


def sanitize_public_kp_reply(
    text: str,
    *,
    secrets: list[str] | None = None,
    forbidden_terms: list[str] | None = None,
    max_chars: int = 1200,
) -> dict[str, Any]:
    """公开频道输出守卫；命中则替换为安全回应。"""
    content = str(text or "").strip()
    issues = check_gm_assist_output(
        content,
        channel="table",
        secrets=secrets,
        forbidden_terms=forbidden_terms,
    )
    if issues:
        return {
            "reply": (
                "我只能基于当前公开的场面、已发现线索与桌面规则来回答。"
                "涉及隐藏信息、主持内幕或系统设定的内容，请通过游戏内行动确认。"
            ),
            "guarded": True,
            "guard_issues": sorted({str(item["code"]) for item in issues}),
        }
    if len(content) > max_chars:
        content = content[: max_chars - 1].rstrip() + "…"
    return {"reply": content, "guarded": False, "guard_issues": []}
