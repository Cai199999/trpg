#!/usr/bin/env python3
"""P4-3 真实验收：短暂疯狂世界时钟到期 + 精神分析恢复（真实 deepseek-flash）。"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _run_tool(
    service: Any, session_id: int, tool: str, args: dict[str, Any]
) -> dict:
    from app.infrastructure.db.session import db_session

    with db_session() as db:
        room = service.repo.get_room(db, session_id)
        assert room is not None
        member = service.repo.get_member(db, room.id)
        assert member is not None
        ruleset, pack = service._resolve_room_ruleset(db, room)
        ctx = service._tool_context(db, room, member, ruleset, pack)
        return service.tools.execute(ctx, tool, args)


def _events(service: Any, room_id: int) -> list[dict]:
    from app.infrastructure.db.session import db_session

    with db_session() as db:
        return service.repo.list_events(db, room_id)


def _sheet(service: Any, room_id: int) -> dict:
    from app.infrastructure.db.session import db_session

    with db_session() as db:
        room = service.repo.get_room(db, room_id)
        member = service.repo.get_member(db, room.id)
        character = service.repo.get_room_character_for_member(
            db, room.id, member.id
        )
        return dict(character.state_json or character.snapshot_json or {})


def _set_world_clock(service: Any, room_id: int, clock: int) -> None:
    from app.infrastructure.db.session import db_session

    with db_session() as db:
        room = service.repo.get_room(db, room_id)
        state = dict(room.state_json or {})
        state["world_clock_min"] = int(clock)
        service.repo.update_state(db, room, state)


def _model_error(events: list[dict], start_seq: int) -> str:
    for event in events:
        if int(event.get("seq") or 0) <= start_seq:
            continue
        event_type = str(event.get("type") or "")
        payload = dict(event.get("payload") or {})
        if event_type in {"turn.invalid", "llm.fallback"}:
            kind = str(payload.get("error_kind") or "")
            if kind in {"quota", "auth"}:
                return f"{event_type}:{kind}:{str(payload.get('reason') or payload.get('plan_error') or '')[:150]}"
        if event_type == "system.message" and "模型额度不足" in str(
            payload.get("text") or ""
        ):
            return "model_quota"
    return ""


def _narration(view: Any) -> str:
    messages = [
        str(message.text or "")
        for message in (getattr(view, "messages", None) or [])
        if getattr(message, "kind", "") == "narration"
    ]
    return messages[-1] if messages else ""


def main() -> int:
    from app.application.game_service import GameService
    from app.application.profile_service import ProfileService
    from app.application.room_service import RoomCreateSpec, RoomService
    from app.config import settings
    from app.infrastructure.db.session import init_db

    if settings.llm_provider == "mock" or not settings.deepseek_api_key:
        print("必须使用真实模型且配置 DEEPSEEK_API_KEY")
        return 2
    init_db()
    profile = next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "coc"
    )
    profile_id = profile["id"]
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile_id,
            ruleset_id="coc7e",
            content_pack_id="core_coc7e",
            module_id="the_sleepless_castle",
            character={"source": "pregen", "id": "ada_morrow"},
            dm_mode=False,
            visibility="public",
        )
    )
    service = GameService()
    service.start(room_id, profile_id=profile_id)
    out: dict[str, Any] = {
        "model": settings.deepseek_model,
        "provider": settings.llm_provider,
        "database_url": os.environ.get("DATABASE_URL", ""),
        "room_id": room_id,
        "ruleset_id": "coc7e",
        "module_id": "the_sleepless_castle",
        "character": "ada_morrow",
        "temporary_expiry": {},
        "psychoanalysis": {},
    }

    first = _run_tool(
        service,
        room_id,
        "coc_sanity_check",
        {"kind": "sanity", "success_loss": 7, "failure_loss": 7},
    )
    second = _run_tool(
        service,
        room_id,
        "coc_sanity_check",
        {"kind": "sanity", "success_loss": 7, "failure_loss": 7},
    )
    sheet = _sheet(service, room_id)
    temporary = dict((sheet.get("madness") or {}).get("temporary") or {})
    long_term = dict((sheet.get("madness") or {}).get("indefinite") or {})
    expires = int(temporary.get("expires_world_clock_min") or 0)
    out["temporary_expiry"] = {
        "sanity_checks_ok": bool(first.get("ok") and second.get("ok")),
        "temporary": temporary,
        "long_term": long_term,
        "conditions_before": list(sheet.get("conditions") or []),
        "expires_world_clock_min": expires,
        "expired_at_clock": None,
        "conditions_after": [],
        "madness_after": {},
        "bout_ended_event": {},
        "passed": False,
    }
    if temporary and expires > 0:
        _set_world_clock(service, room_id, expires - 1)
        service.get_session(room_id, profile_id=profile_id)
        before_sheet = _sheet(service, room_id)
        still_there = "temporary" in (before_sheet.get("madness") or {})
        _set_world_clock(service, room_id, expires)
        service.get_session(room_id, profile_id=profile_id)
        after_sheet = _sheet(service, room_id)
        ended_events = [
            event
            for event in _events(service, room_id)
            if event["type"] == "sanity.bout_ended"
        ]
        out["temporary_expiry"].update(
            {
                "expired_at_clock": expires,
                "still_temporary_before_clock": still_there,
                "conditions_after": list(after_sheet.get("conditions") or []),
                "madness_after": dict(after_sheet.get("madness") or {}),
                "bout_ended_event": dict(ended_events[-1].get("payload") or {})
                if ended_events
                else {},
                "passed": bool(
                    still_there
                    and "temporary" not in (after_sheet.get("madness") or {})
                    and not any(
                        "临时疯狂" in item
                        for item in (after_sheet.get("conditions") or [])
                    )
                    and ended_events
                ),
            }
        )

    # 真实模型执行精神分析；若检定失败则推进一个世界日后重试。
    attempts: list[dict[str, Any]] = []
    model_error = ""
    therapy_payload: dict[str, Any] = {}
    current_clock = expires
    for index in range(3):
        action = (
            "我请自己坐下来，尝试进行一次精神分析治疗，"
            "处理长期疯狂并恢复理智。"
        )
        before_events = _events(service, room_id)
        start_seq = max([int(item.get("seq") or 0) for item in before_events] or [0])
        started_at = time.perf_counter()
        error = ""
        view = None
        try:
            view = service.act(room_id, action, profile_id=profile_id)
        except Exception as exc:  # pragma: no cover - 验收如实记录
            error = str(exc)
        elapsed = round(time.perf_counter() - started_at, 2)
        after_events = _events(service, room_id)
        turn_error = _model_error(after_events, start_seq)
        tool_calls = [
            event
            for event in after_events
            if int(event.get("seq") or 0) > start_seq
            and event.get("type") == "agent.tool_call"
        ]
        therapies = [
            event
            for event in after_events
            if int(event.get("seq") or 0) > start_seq
            and event.get("type") == "sanity.therapy"
        ]
        record = {
            "attempt": index + 1,
            "world_clock_min": current_clock,
            "action": action,
            "elapsed_seconds": elapsed,
            "error": error,
            "model_error": turn_error,
            "narration_preview": _narration(view)[:240] if view else "",
            "tool_calls": [
                {
                    "tool": event["payload"].get("tool"),
                    "ok": event["payload"].get("ok"),
                    "error": event["payload"].get("error"),
                }
                for event in tool_calls
            ],
            "therapy_events": [
                {
                    "success": event["payload"].get("success"),
                    "recovered_long_term": event["payload"].get(
                        "recovered_long_term"
                    ),
                    "san_before": event["payload"].get("san_before"),
                    "san_after": event["payload"].get("san_after"),
                    "san_gain": event["payload"].get("san_gain"),
                    "conditions": event["payload"].get("conditions"),
                }
                for event in therapies
            ],
        }
        attempts.append(record)
        if turn_error:
            model_error = turn_error
            break
        if therapies:
            therapy_payload = dict(therapies[-1].get("payload") or {})
            if therapy_payload.get("success"):
                break
        current_clock += 1440
        _set_world_clock(service, room_id, current_clock)

    final_sheet = _sheet(service, room_id)
    out["model_error"] = model_error
    out["psychoanalysis"] = {
        "attempts": attempts,
        "event_payload": {
            key: therapy_payload.get(key)
            for key in (
                "success",
                "recovered_long_term",
                "long_term",
                "san_before",
                "san_after",
                "san_gain",
                "conditions",
                "world_clock_min",
            )
        }
        if therapy_payload
        else {},
        "sheet_after": {
            "conditions": list(final_sheet.get("conditions") or []),
            "madness": dict(final_sheet.get("madness") or {}),
            "san": int(
                (final_sheet.get("derived") or {}).get("san", 0) or 0
            ),
        },
        "passed": bool(
            not model_error
            and therapy_payload.get("success") is True
            and therapy_payload.get("recovered_long_term") is True
            and "indefinite" not in (final_sheet.get("madness") or {})
            and not any(
                "长期疯狂" in item
                for item in (final_sheet.get("conditions") or [])
            )
        ),
    }
    out["passed"] = bool(
        out["temporary_expiry"].get("passed")
        and out["psychoanalysis"].get("passed")
    )
    out_path = (
        ROOT / "data" / "golden" / "eval" / "coc_madness_acceptance_20261217.json"
    )
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=2))
    print(f"[saved] {out_path}")
    return 0 if out["passed"] else 5


if __name__ == "__main__":
    raise SystemExit(main())
