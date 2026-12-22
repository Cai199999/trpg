#!/usr/bin/env python3
"""把指定房间当前生成的故事导出为 Markdown 文档。"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
import sys  # noqa: E402

sys.path.insert(0, str(ROOT))


def _text(value: Any, limit: int = 4000) -> str:
    text = str(value or "").strip()
    return text[:limit]


def _slug(value: str) -> str:
    cleaned = re.sub(r"[^\w\u4e00-\u9fff-]+", "_", value).strip("_")
    return cleaned[:60] or "story"


def _render_sheet(room: Any, sheet: dict[str, Any]) -> str:
    state = room.state_json if isinstance(room.state_json, dict) else {}
    lines: list[str] = []
    title = _text(room.title or sheet.get("title") or "未命名故事", 120)
    lines.append(f"# 《{title}》")
    lines.append("")
    tags = sheet.get("tags") or []
    labels = sheet.get("tag_labels") or []
    if isinstance(labels, dict):
        tag_text = "、".join(str(labels.get(tag) or tag) for tag in tags)
    elif isinstance(labels, list) and labels:
        tag_text = "、".join(str(item) for item in labels)
    else:
        tag_text = "、".join(str(item) for item in tags)
    lines.extend(
        [
            f"- 房间 ID：{getattr(room, 'id', '')}",
            f"- 房间号：{getattr(room, 'code', '')}",
            f"- 故事来源：{sheet.get('story_source') or getattr(room, 'story_source', '')}",
            f"- 故事阶段：{sheet.get('story_stage') or state.get('story_stage') or ''}",
            f"- 规则系统：{(sheet.get('ruleset') or {}).get('id') or getattr(room, 'ruleset_id', '')} "
            f"{(sheet.get('ruleset') or {}).get('version') or getattr(room, 'ruleset_version', '')}",
            f"- 标签：{tag_text or '（无）'}",
            f"- 筹备模式：{state.get('play_mode') or 'roleplay'}",
            f"- 标题来源：{state.get('title_source') or ''}（{state.get('title_status') or ''}）",
            "",
            "## 故事梗概",
            "",
            _text(sheet.get("premise") or "（暂无梗概）") or "（暂无梗概）",
            "",
            "## 开场",
            "",
            _text(sheet.get("opening") or "（暂无开场）") or "（暂无开场）",
            "",
        ]
    )
    beats = sheet.get("beats") or []
    if beats:
        lines.extend(["## 节拍", ""])
        lines.extend(f"- {_text(item, 300)}" for item in beats if str(item).strip())
        lines.append("")
    npcs = [item for item in (sheet.get("npcs") or []) if isinstance(item, dict)]
    antagonist = sheet.get("antagonist")
    if isinstance(antagonist, dict) and antagonist:
        antagonist_name = str(antagonist.get("name") or antagonist.get("id") or "").strip()
        if antagonist_name and not any(
            str(item.get("name") or item.get("id") or "").strip() == antagonist_name
            for item in npcs
        ):
            npcs = [*npcs, antagonist]
    if npcs:
        lines.extend(["## 人物（NPC）", ""])
        from app.domain.narrative_quality_platform import format_npc_profile_text

        for npc in npcs:
            name = _text(npc.get("name") or "未命名人物", 80)
            lines.append(
                f"- **{name}**：{format_npc_profile_text(npc) or '（未填写身份）'}"
            )
        lines.append("")
    nodes = [
        item
        for item in (sheet.get("key_nodes") or [])
        if isinstance(item, dict) and str(item.get("kind") or "") != "recovery"
    ]
    if nodes:
        lines.extend(["## 关键节点", ""])
        for node in nodes:
            node_title = _text(node.get("title") or node.get("id") or "节点", 120)
            summary = _text(
                node.get("summary")
                or ((node.get("guidance") or {}).get("story") if isinstance(node.get("guidance"), dict) else "")
                or "",
                500,
            )
            lines.append(f"### {node_title}")
            if summary:
                lines.append("")
                lines.append(summary)
            required = [
                _text(item, 300)
                for item in (node.get("required_facts") or [])
                if str(item).strip()
            ]
            remaining_required = [item for item in required if item not in summary]
            if remaining_required:
                lines.append("")
                lines.append("必须事实：")
                lines.extend(f"- {item}" for item in remaining_required)
            lines.append("")
    clues = [item for item in (sheet.get("clues") or []) if isinstance(item, dict)]
    if clues:
        lines.extend(["## 线索", ""])
        for clue in clues:
            clue_id = _text(clue.get("id") or "", 40)
            text_value = _text(clue.get("text") or "", 800)
            group = _text(clue.get("source_group") or "", 40)
            truth = _text(clue.get("truth_status") or "true", 40)
            lines.append(f"- **{clue_id or '线索'}** [{group or '来源'} / {truth}]：{text_value}")
        lines.append("")
    from app.domain.narrative_quality_platform import key_item_markdown_lines

    item_lines = key_item_markdown_lines(sheet)
    if item_lines:
        lines.extend(["## 关键道具", "", *item_lines, ""])
    conclusions = [item for item in (sheet.get("conclusions") or []) if isinstance(item, dict)]
    if conclusions:
        lines.extend(["## 结论", ""])
        for conclusion in conclusions:
            cid = _text(conclusion.get("id") or "", 40)
            ctext = _text(conclusion.get("text") or conclusion.get("summary") or "", 800)
            lines.append(f"- **{cid or '结论'}**：{ctext}")
        lines.append("")
    endings = [item for item in (sheet.get("endings") or []) if isinstance(item, dict)]
    if endings:
        lines.extend(["## 结局", ""])
        for ending in endings:
            eid = _text(ending.get("id") or "", 40)
            etitle = _text(ending.get("title") or "结局", 120)
            summary = _text(ending.get("summary") or ending.get("epilogue") or "", 600)
            lines.append(f"- **{etitle}**（{eid}）：{summary}")
        lines.append("")
    worldbook = [item for item in (sheet.get("worldbook") or []) if isinstance(item, dict)]
    if worldbook:
        lines.extend(["## 世界书", ""])
        for entry in worldbook:
            keywords = entry.get("keywords") or []
            key_text = "、".join(str(item) for item in keywords if str(item).strip())
            lines.append(
                f"- **{key_text or entry.get('id') or '条目'}**：{_text(entry.get('text') or '', 800)}"
            )
        lines.append("")
    protagonist = sheet.get("protagonist_profile")
    if isinstance(protagonist, dict) and protagonist:
        lines.extend(["## 主角提示（角色创建参考）", ""])
        for label, key in (
            ("职业", "occupation"),
            ("公开身份", "public_identity"),
            ("动机", "desire"),
            ("弱点", "flaw"),
            ("信念", "belief"),
        ):
            value = _text(protagonist.get(key) or "", 500)
            if value:
                lines.append(f"- {label}：{value}")
        lines.append("")
    requirements = sheet.get("character_requirements")
    if isinstance(requirements, dict) and requirements:
        lines.extend(["## 角色要求", ""])
        lines.append("```json")
        lines.append(json.dumps(requirements, ensure_ascii=False, indent=2))
        lines.append("```")
        lines.append("")
    truth_raw = sheet.get("gm_truth")
    if isinstance(truth_raw, dict):
        truth_lines: list[str] = []
        label_map = {
            "summary": "摘要",
            "motive": "动机",
            "mechanism": "机制",
            "affected": "对象/去向",
            "evidence_cross": "交叉证据",
            "san_rule": "理智规则",
            "public_boundary": "公开边界",
            "npc_secrets": "人物秘密",
        }
        for key, value in truth_raw.items():
            if value in (None, "", [], {}):
                continue
            label = label_map.get(str(key), str(key))
            if isinstance(value, dict):
                nested = "；".join(
                    f"{sub_key}：{sub_value}"
                    for sub_key, sub_value in value.items()
                    if sub_value not in (None, "", [], {})
                )
                truth_lines.append(f"- **{label}**：{nested}")
            elif isinstance(value, (list, tuple)):
                truth_lines.append(
                    f"- **{label}**：{'；'.join(str(item) for item in value)}"
                )
            else:
                truth_lines.append(f"- **{label}**：{value}")
        if truth_lines:
            lines.extend(["## 主持人内部真相（GM only）", "", *truth_lines, ""])
    else:
        truth = _text(truth_raw or "", 4000)
        if truth:
            lines.extend(["## 主持人内部真相（GM only）", "", truth, ""])
    return "\n".join(lines).rstrip() + "\n"


def _render_roster(room_id: int, markdown: str) -> str:
    from sqlalchemy import select

    from app.infrastructure.db.models import RoomCharacter, RoomMember
    from app.infrastructure.db.session import db_session

    rows: list[str] = []
    with db_session() as session:
        members = list(
            session.scalars(
                select(RoomMember)
                .where(RoomMember.room_id == room_id)
                .order_by(RoomMember.seat_no, RoomMember.id)
            ).all()
        )
        for member in members:
            if member.role == "gm":
                continue
            character = session.scalar(
                select(RoomCharacter).where(
                    RoomCharacter.room_id == room_id,
                    RoomCharacter.member_id == member.id,
                )
            )
            sheet = (
                dict(character.state_json or character.snapshot_json or {})
                if character is not None
                else {}
            )
            name = str(sheet.get("name") or "待确认角色")
            occupation = str(sheet.get("occupation") or sheet.get("class") or "")
            color = str(sheet.get("theme_color") or "")
            role_label = "AI 同伴" if member.is_ai else "玩家"
            rows.append(
                f"- **{name}**（{role_label}，座位 {member.seat_no}）"
                + (f" · {occupation}" if occupation else "")
                + (f" · 主题色 `{color}`" if color else "")
            )
    if not rows:
        return markdown
    return markdown.rstrip() + "\n\n## 本局角色（公开信息）\n\n" + "\n".join(rows) + "\n"


def _render_playtest(room_id: int, markdown: str) -> str:
    """把房间实际发生的对局行动、检定、线索与 KP 叙事追加到文档末尾。"""
    from sqlalchemy import select

    from app.infrastructure.db.models import Event, Room
    from app.infrastructure.db.session import db_session

    with db_session() as session:
        room = session.get(Room, room_id)
        if room is None:
            return markdown
        events = list(
            session.scalars(
                select(Event).where(Event.room_id == room_id).order_by(Event.seq)
            ).all()
        )
        state = room.state_json if isinstance(room.state_json, dict) else {}
        sheet = room.run_sheet_json if isinstance(room.run_sheet_json, dict) else {}
        node_titles = {
            str(node.get("id") or ""): str(node.get("title") or node.get("id") or "")
            for node in (sheet.get("key_nodes") or [])
            if isinstance(node, dict)
        }
        if not any(event.type == "narrative.completed" for event in events):
            return markdown
        lines = ["", "## 实际对局记录", ""]
        status = str(getattr(room, "status", "") or "")
        turn_count = int(state.get("turn_count") or 0)
        current_node = str(state.get("current_node_id") or "")
        clues = [
            str(item) if not isinstance(item, dict) else str(item.get("id") or "")
            for item in (state.get("clues") or [])
        ]
        lines.extend(
            [
                f"- 当前状态：{status or '未知'}",
                f"- 当前回合数：{turn_count}",
                f"- 当前节点：{node_titles.get(current_node) or current_node or '（未知）'}",
                f"- 已获得线索：{'、'.join(item for item in clues if item) or '（无）'}",
                "",
            ]
        )
        started = False
        turn_number = 0
        in_turn = False
        for event in events:
            payload = event.payload_json if isinstance(event.payload_json, dict) else {}
            if event.type == "session.started":
                started = True
                continue
            if not started:
                continue
            if event.type == "room.chat":
                text = _text(payload.get("text") or "", 1200)
                if not text or payload.get("phase") in {"prep_synopsis", "prep_chat"}:
                    continue
                author = _text(
                    payload.get("author_name") or payload.get("from") or "同伴", 80
                )
                if not in_turn:
                    if "### 同伴登场" not in lines:
                        lines.extend(["### 同伴登场", ""])
                    lines.append(f"- **{author}**：{text}")
                continue
            if event.type == "action.declared":
                turn_number += 1
                in_turn = True
                author = _text(payload.get("author_name") or "玩家", 80)
                action_text = _text(payload.get("text") or "", 2000)
                lines.extend(
                    [
                        "",
                        f"### 第 {turn_number} 回合 · {author}",
                        "",
                        f"**玩家行动**：{action_text}",
                        "",
                    ]
                )
                continue
            if event.type == "check.resolved":
                detail = _text(
                    payload.get("detail")
                    or (
                        f"{payload.get('skill') or payload.get('kind') or '检定'}"
                        f"：掷出 {payload.get('roll')}，目标 {payload.get('target')}，"
                        f"{payload.get('degree') or ''}"
                    ),
                    800,
                )
                lines.append(f"- **检定**：{detail}")
                continue
            if event.type == "clue.discovered":
                clue = payload.get("clue") if isinstance(payload.get("clue"), dict) else {}
                clue_id = _text(clue.get("id") or "", 60)
                clue_text = _text(clue.get("text") or "", 1200)
                lines.append(f"- **获得线索 `{clue_id}`**：{clue_text}")
                continue
            if event.type == "node.resolved":
                node_id = str(payload.get("node_id") or "")
                next_id = str(payload.get("next") or "")
                parts = [node_titles.get(node_id) or node_id or "节点"]
                if payload.get("outcome"):
                    parts.append(f"结果 {payload.get('outcome')}")
                if next_id:
                    parts.append(f"推进到「{node_titles.get(next_id) or next_id}」")
                lines.append(f"- **节点推进**：{' · '.join(parts)}")
                continue
            if event.type == "narrative.completed":
                narrative = _text(payload.get("text") or "", 6000)
                if narrative:
                    if not in_turn:
                        lines.extend(["", "### 开场叙事", "", narrative, ""])
                    else:
                        lines.extend(["", "**KP 叙事**：", "", narrative, ""])
                continue
        if turn_number == 0 and "### 开场叙事" not in lines and "### 同伴登场" not in lines:
            return markdown
    return markdown.rstrip() + "\n\n" + "\n".join(lines).strip() + "\n"


def _fmt_time(value: Any) -> str:
    if value is None:
        return ""
    return value.isoformat(timespec="seconds") if getattr(value, "isoformat", None) else str(value)


def _render_flow(room_id: int, markdown: str) -> str:
    """渲染从建房间、角色保存到道具/角色跨故事带入的完整生命周期记录。"""
    from sqlalchemy import func, select

    from app.domain.narrative_quality_platform import key_item_markdown_lines
    from app.infrastructure.db.models import (
        Character,
        Event,
        ItemInstance,
        NarrativeEvaluation,
        NarrativeExperience,
        Room,
        RoomCharacter,
        RoomMember,
        WarehouseEvent,
        WarehouseItem,
    )
    from app.infrastructure.db.session import db_session

    with db_session() as session:
        room = session.get(Room, room_id)
        if room is None:
            return markdown
        events = list(
            session.scalars(
                select(Event).where(Event.room_id == room.id).order_by(Event.seq)
            ).all()
        )
        members = list(
            session.scalars(
                select(RoomMember)
                .where(RoomMember.room_id == room.id)
                .order_by(RoomMember.seat_no, RoomMember.id)
            ).all()
        )
        room_chars = {
            item.member_id: item
            for item in session.scalars(
                select(RoomCharacter).where(RoomCharacter.room_id == room.id)
            ).all()
        }
        profile_ids = [int(m.profile_id) for m in members if m.profile_id]
        character_ids: set[int] = {
            int(rc.character_id) for rc in room_chars.values() if rc.character_id
        }
        for event in events:
            if event.type == "character.retained" and isinstance(event.payload_json, dict):
                if event.payload_json.get("character_id"):
                    character_ids.add(int(event.payload_json["character_id"]))
        characters = {
            item.id: item
            for item in session.scalars(
                select(Character).where(Character.id.in_(character_ids))
            ).all()
        } if character_ids else {}
        character_usage: dict[int, list[dict[str, Any]]] = {}
        if character_ids:
            usage_rows = session.execute(
                select(RoomCharacter, Room)
                .join(Room, Room.id == RoomCharacter.room_id)
                .where(RoomCharacter.character_id.in_(character_ids))
                .order_by(RoomCharacter.room_id)
            ).all()
            for rc, usage_room in usage_rows:
                character_usage.setdefault(int(rc.character_id), []).append(
                    {
                        "room_id": usage_room.id,
                        "title": usage_room.title,
                        "status": usage_room.status,
                    }
                )
        room_items = list(
            session.scalars(
                select(ItemInstance)
                .where(ItemInstance.room_id == room.id)
                .order_by(ItemInstance.id)
            ).all()
        )
        room_warehouse_events = list(
            session.scalars(
                select(WarehouseEvent)
                .where(WarehouseEvent.room_id == room.id)
                .order_by(WarehouseEvent.id)
            ).all()
        )
        linked_warehouse_ids: set[int] = set()
        for item in room_items:
            if item.source_type == "warehouse" and str(item.source_id).isdigit():
                linked_warehouse_ids.add(int(item.source_id))
        for event in room_warehouse_events:
            if event.item_id:
                linked_warehouse_ids.add(int(event.item_id))
            payload = event.payload_json if isinstance(event.payload_json, dict) else {}
            if payload.get("warehouse_item_id"):
                linked_warehouse_ids.add(int(payload["warehouse_item_id"]))
        all_warehouse_events: list[WarehouseEvent] = []
        if profile_ids and linked_warehouse_ids:
            all_warehouse_events = list(
                session.scalars(
                    select(WarehouseEvent)
                    .where(
                        WarehouseEvent.profile_id.in_(profile_ids),
                        WarehouseEvent.item_id.in_(linked_warehouse_ids),
                    )
                    .order_by(WarehouseEvent.created_at, WarehouseEvent.id)
                ).all()
            )
        elif room_warehouse_events:
            all_warehouse_events = list(room_warehouse_events)
        warehouse_items = {
            item.id: item
            for item in session.scalars(
                select(WarehouseItem).where(WarehouseItem.id.in_(linked_warehouse_ids))
            ).all()
        } if linked_warehouse_ids else {}
        lineage_room_ids = {room.id}
        for usage in character_usage.values():
            for row in usage:
                lineage_room_ids.add(int(row["room_id"]))
        for event in all_warehouse_events:
            if event.room_id:
                lineage_room_ids.add(int(event.room_id))
        evaluation_rows: list[dict[str, Any]] = []
        try:
            eval_rows = list(
                session.scalars(
                    select(NarrativeEvaluation).order_by(
                        NarrativeEvaluation.created_at, NarrativeEvaluation.id
                    )
                ).all()
            )
            for row in eval_rows:
                report = row.report_json if isinstance(row.report_json, dict) else {}
                metadata = ((report.get("story") or {}).get("metadata") or {})
                if not isinstance(metadata, dict):
                    continue
                eval_room_id = metadata.get("room_id")
                try:
                    eval_room_id_int = int(eval_room_id)
                except (TypeError, ValueError):
                    continue
                if eval_room_id_int not in lineage_room_ids:
                    continue
                overall = report.get("overall") if isinstance(report.get("overall"), dict) else {}
                llm = report.get("llm") if isinstance(report.get("llm"), dict) else {}
                revision = report.get("revision") if isinstance(report.get("revision"), dict) else {}
                evaluation_rows.append(
                    {
                        "evaluation_id": row.id,
                        "room_id": eval_room_id_int,
                        "title": (report.get("story") or {}).get("title") or "",
                        "score": overall.get("score"),
                        "passed": overall.get("passed"),
                        "model": llm.get("model") or row.model,
                        "llm_status": llm.get("status") or "",
                        "findings": [
                            str(item.get("code") or "")
                            for item in report.get("findings") or []
                            if isinstance(item, dict)
                        ],
                        "revision_brief_count": len(report.get("revision_brief") or []),
                        "revision": {
                            "source_evaluation_id": revision.get("source_evaluation_id"),
                            "model": revision.get("model"),
                            "change_summary": list(revision.get("change_summary") or []),
                        }
                        if revision
                        else None,
                    }
                )
        except Exception:  # noqa: BLE001 - 旧库/局部测试可没有叙事质量表
            evaluation_rows = []
        active_experience_rows: list[dict[str, Any]] = []
        active_experience_count = 0
        try:
            active_experience_count = int(
                session.scalar(
                    select(func.count()).select_from(NarrativeExperience).where(
                        NarrativeExperience.status == "active"
                    )
                )
                or 0
            )
            for exp in session.scalars(
                select(NarrativeExperience)
                .where(NarrativeExperience.status == "active")
                .order_by(NarrativeExperience.updated_at.desc(), NarrativeExperience.id.desc())
                .limit(8)
            ).all():
                history = list(exp.review_history_json or [])
                last_note = str((history[-1] or {}).get("note") or "") if history else ""
                active_experience_rows.append(
                    {
                        "experience_id": exp.id,
                        "dimension": exp.dimension,
                        "pattern": exp.pattern,
                        "constraint_text": exp.constraint_text,
                        "updated_at": _fmt_time(exp.updated_at),
                        "last_note": last_note,
                    }
                )
        except Exception:  # noqa: BLE001
            active_experience_rows = []

    lines = ["", "## 全流程记录", "", "### 1. 房间创建与基础信息", ""]
    state = room.state_json if isinstance(room.state_json, dict) else {}
    lines.extend(
        [
            f"- 房间：#{room.id} / 房间号 `{room.code or ''}` / 《{room.title}》",
            f"- 故事来源：{getattr(room, 'story_source', '') or ''}；规则：{room.ruleset_id} {room.ruleset_version or ''}；模式：{state.get('play_mode') or ''}；主持模式：{'人类 KP + AI 辅助' if room.dm_mode else 'AI 主持'}",
            f"- 状态：{room.status}；创建：{_fmt_time(room.created_at)}；开始：{_fmt_time(getattr(room, 'started_at', None)) or '未开始'}；结束：{_fmt_time(getattr(room, 'ended_at', None)) or '未结束'}",
        ]
    )
    lines.extend(["", "### 2. 角色创建、保存与跨局使用", ""])
    if members:
        for member in members:
            if member.role == "gm":
                lines.append(
                    f"- **主持人**（成员 #{member.id}，角色层独立，不占玩家席位）"
                )
                continue
            rc = room_chars.get(member.id)
            rc_sheet = (rc.state_json or rc.snapshot_json or {}) if rc else {}
            name = str(rc_sheet.get("name") or f"成员 #{member.id}")
            role_label = "AI 同伴" if member.is_ai else "玩家"
            lines.append(
                f"- **{name}**（{role_label}，成员 #{member.id}，座位 {member.seat_no}）"
            )
            lines.append(
                f"  - 本局角色：{name}"
                + (f"；角色库 ID `{rc.character_id}`" if rc and rc.character_id else "；未关联角色库（预制/临时卡）")
            )
            if rc and rc.character_id and rc.character_id in characters:
                character = characters[rc.character_id]
                usage = character_usage.get(character.id, [])
                usage_text = "、".join(
                    f"房间 #{item['room_id']}《{item['title']}》({item['status']})"
                    + ("【本局】" if int(item["room_id"]) == room.id else "")
                    for item in usage
                )
                lines.append(
                    f"  - 角色库状态：origin={character.origin}；tags={list(character.tags_json or [])}；status={character.status}；version={character.version}；adventure_count={character.adventure_count}；跨局使用：{usage_text or '仅本局'}"
                )
            for event in events:
                if event.type not in {"character.submitted", "character.retained"}:
                    continue
                payload = event.payload_json if isinstance(event.payload_json, dict) else {}
                if int(payload.get("member_id") or 0) != member.id:
                    continue
                label = "提交角色" if event.type == "character.submitted" else "赛后保存角色"
                lines.append(
                    f"  - {label}：seq {event.seq} · {_fmt_time(event.created_at)} · name={payload.get('name') or ''} character_id={payload.get('character_id')}"
                )
    else:
        lines.append("- 无成员记录")
    static_keys = key_item_markdown_lines(dict(room.run_sheet_json or {}))
    lines.extend(["", "### 3. 关键道具（故事设计）", ""])
    lines.extend(static_keys or ["- （无）"])
    lines.extend(["", "### 4. 对局道具实例", ""])
    if room_items:
        for item in room_items:
            lines.append(
                f"- #{item.id} **{item.name}**：容器={item.container}；owner_profile={item.owner_profile_id or '-'}；状态={item.status}；uses={item.uses_remaining if item.uses_remaining is not None else '-'}；source={item.source_type or '-'}:{item.source_id or '-'}；node={item.node_id or '-'}；clue={item.clue_id or '-'}；创建={_fmt_time(item.created_at)}"
            )
    else:
        lines.append("- 本局无运行时道具实例")
    lines.extend(["", "### 5. 跨故事道具流转（仓库 / 账号背包）", ""])
    if all_warehouse_events:
        for event in all_warehouse_events:
            payload = event.payload_json if isinstance(event.payload_json, dict) else {}
            item_name = payload.get("name") or ""
            if not item_name and event.item_id in warehouse_items:
                item_name = warehouse_items[event.item_id].name
            lines.append(
                f"- {_fmt_time(event.created_at)} · **{event.action}** · 道具 #{event.item_id or '-'}「{item_name or '未命名'}」 {event.from_container or '-'} → {event.to_container or '-'} · 关联房间 #{event.room_id or '-'} · profile {event.profile_id or '-'}"
            )
        for item_id in sorted(linked_warehouse_ids):
            item = warehouse_items.get(item_id)
            if item is None:
                continue
            lines.append(
                f"- 仓库/背包条目 #{item.id}「{item.name}」当前：container={item.container}；status={item.status}；uses={item.uses_remaining if item.uses_remaining is not None else '-'}"
            )
    else:
        lines.append("- 无仓库/账号背包流转记录")
    lines.extend(["", "### 6. 故事测评与改进链", ""])
    if evaluation_rows:
        for row in evaluation_rows:
            lines.append(
                f"- 评测 #{row['evaluation_id']}（房间 #{row['room_id']}《{str(row['title']).strip('《》')}》）：score={row['score']}；passed={row['passed']}；model={row['model'] or '-'}；llm_status={row['llm_status'] or '-'}；findings={len(row['findings'])}；revision_brief={row['revision_brief_count']}"
            )
            if row["findings"]:
                lines.append(f"  - 问题代码：{'、'.join(row['findings'][:12])}")
            if row["revision"] and row["revision"].get("change_summary"):
                lines.append(
                    f"  - 改写自评测 #{row['revision'].get('source_evaluation_id')}；摘要：{'；'.join(row['revision']['change_summary'][:8])}"
                )
    else:
        lines.append("- 尚无关联到本房间/角色/道具谱系的故事测评记录")
    lines.extend(["", "#### 当前生效经验与改进约束", ""])
    if active_experience_count:
        lines.append(
            f"- 当前 active 脱敏经验总数：{active_experience_count}（已注入故事生成/审查提示词）；最近更新的生效经验："
        )
        for exp in active_experience_rows:
            lines.append(
                f"  - #{exp['experience_id']} [{exp['dimension']}] {exp['pattern']}"
                f"；约束：{str(exp['constraint_text'])[:180]}"
                + (f"；最近审核：{exp['last_note']}" if exp.get("last_note") else "")
            )
    else:
        lines.append("- 当前没有 active 脱敏经验")
    selected_events = [
        event
        for event in events
        if event.type
        in {
            "room.created",
            "member.joined",
            "character.submitted",
            "member.ready",
            "session.started",
            "warehouse.withdrawn",
            "warehouse.returned",
            "warehouse.deposited",
            "character.retained",
            "ending.reached",
            "room.state_changed",
        }
    ]
    lines.extend(["", "### 8. 关键事件时间线", ""])
    if selected_events:
        for event in selected_events[:80]:
            payload = event.payload_json if isinstance(event.payload_json, dict) else {}
            summary = json.dumps(payload, ensure_ascii=False)
            if len(summary) > 180:
                summary = summary[:177] + "..."
            lines.append(
                f"- seq {event.seq} · {_fmt_time(event.created_at)} · `{event.type}`：{summary}"
            )
    else:
        lines.append("- 无关键事件记录")
    return markdown.rstrip() + "\n\n" + "\n".join(lines).strip() + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="导出房间故事为 Markdown")
    parser.add_argument("--room-id", type=int, required=True)
    parser.add_argument("--out", default="")
    args = parser.parse_args()

    from app.infrastructure.db.models import Room
    from app.infrastructure.db.session import db_session

    with db_session() as session:
        room = session.get(Room, args.room_id)
        if room is None:
            raise SystemExit(f"房间不存在：{args.room_id}")
        sheet = dict(room.run_sheet_json or {})
        title = str(room.title or sheet.get("title") or "未命名故事")
        markdown = _render_sheet(room, sheet)
    markdown = _render_roster(args.room_id, markdown)
    markdown = _render_playtest(args.room_id, markdown)
    markdown = _render_flow(args.room_id, markdown)
    out = (
        Path(args.out)
        if args.out
        else ROOT / "docs" / "stories" / f"room_{args.room_id}_{_slug(title)}.md"
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(markdown, encoding="utf-8")
    print(f"[story-markdown] wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
