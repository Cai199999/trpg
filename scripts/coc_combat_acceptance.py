#!/usr/bin/env python3
"""P4-3 真实验收：CoC 简化回合制战斗 + 重伤/濒死链（真实 deepseek-flash）。"""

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


def _narration(view: Any) -> str:
    messages = [
        str(message.text or "")
        for message in (getattr(view, "messages", None) or [])
        if getattr(message, "kind", "") == "narration"
    ]
    return messages[-1] if messages else ""


def _new_events(events: list[dict], start_seq: int, event_type: str) -> list[dict]:
    return [
        item
        for item in events
        if int(item.get("seq") or 0) > start_seq and item.get("type") == event_type
    ]


def _model_error(events: list[dict], start_seq: int) -> str:
    """真实模型不可用（配额/鉴权/网络）时返回错误摘要，不能当作验收通过。"""
    for event in events:
        if int(event.get("seq") or 0) <= start_seq:
            continue
        event_type = str(event.get("type") or "")
        payload = dict(event.get("payload") or {})
        if event_type in {"turn.invalid", "llm.fallback"}:
            kind = str(payload.get("error_kind") or "")
            if kind in {"quota", "auth"}:
                return f"{event_type}:{kind}:{str(payload.get('reason') or payload.get('plan_error') or '')[:200]}"
        if event_type == "system.message" and "模型额度不足" in str(
            payload.get("text") or ""
        ):
            return f"system.message:{str(payload.get('text') or '')[:120]}"
    return ""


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
            module_id="the_thirteenth_bell",
            character={"source": "pregen", "id": "reporter"},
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
        "module_id": "the_thirteenth_bell",
        "character": "reporter",
        "combat": {},
        "major_wound_first_aid": {},
        "dying_death_save": {},
    }

    started = _run_tool(
        service,
        room_id,
        "coc_combat_start",
        {
            "enemies": [
                {
                    "id": "thug",
                    "name": "持刀暴徒",
                    "hp": 15,
                    "dex": 30,
                    "attack_skill": 30,
                    "dodge": 5,
                    "damage": "1d4",
                }
            ],
            "reason": "一个持刀暴徒堵住了走廊",
        },
    )
    out["combat"]["started_ok"] = bool(started.get("ok"))
    out["combat"]["started"] = started.get("result") or started

    attempts: list[dict[str, Any]] = []
    hit_payload: dict[str, Any] | None = None
    model_error = ""
    actions = [
        "我握紧拳头冲上去，狠狠挥拳攻击那个持刀暴徒，把它逼退。",
        "我继续追击持刀暴徒，找机会再挥拳打它。",
        "我稳住脚步，再次挥拳攻击持刀暴徒。",
    ]
    for action in actions:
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
        attacks = _new_events(after_events, start_seq, "combat.attack")
        tool_calls = _new_events(after_events, start_seq, "agent.tool_call")
        turn_error = _model_error(after_events, start_seq)
        record = {
            "action": action,
            "elapsed_seconds": elapsed,
            "error": error,
            "model_error": turn_error,
            "narration_preview": _narration(view)[:220] if view else "",
            "tool_calls": [
                {
                    "tool": call.get("payload", {}).get("tool"),
                    "ok": call.get("payload", {}).get("ok"),
                    "error": call.get("payload", {}).get("error"),
                }
                for call in tool_calls
            ],
            "combat_attacks": [
                {
                    "actor": event["payload"].get("actor"),
                    "target_name": event["payload"].get("target_name"),
                    "hit": event["payload"].get("hit"),
                    "damage": event["payload"].get("damage"),
                    "auto": event["payload"].get("auto"),
                    "roll": event["payload"].get("roll"),
                    "defense_roll": event["payload"].get("defense_roll"),
                    "target_hp_after": event["payload"].get("target_hp_after"),
                }
                for event in attacks
            ],
        }
        attempts.append(record)
        if turn_error:
            model_error = turn_error
            break
        manual_hits = [
            event
            for event in attacks
            if not event["payload"].get("auto") and event["payload"].get("hit")
        ]
        if manual_hits:
            hit_payload = dict(manual_hits[-1].get("payload") or {})
            out["combat"]["narration_preview"] = record["narration_preview"]
            break

    latest_state = _sheet(service, room_id)
    out["model_error"] = model_error
    out["combat"].update(
        {
            "attempts": attempts,
            "hit_found": hit_payload is not None,
            "hit_payload": {
                key: hit_payload.get(key)
                for key in (
                    "skill",
                    "roll",
                    "target",
                    "degree",
                    "success",
                    "state",
                    "hit",
                    "damage",
                    "target_name",
                    "target_hp_before",
                    "target_hp_after",
                    "actor",
                    "combat_round",
                )
            }
            if hit_payload
            else {},
            "auto_enemy_turns": sum(
                1
                for attempt in attempts
                for item in attempt["combat_attacks"]
                if item.get("auto")
            ),
            "current_combat": latest_state.get("combat"),
            "recent_events": [
                event["type"]
                for event in _events(service, room_id)
                if event["type"].startswith("combat.")
            ][-10:],
            "passed": bool(
                not model_error
                and started.get("ok")
                and hit_payload is not None
                and any(
                    item.get("auto")
                    for attempt in attempts
                    for item in attempt["combat_attacks"]
                )
            ),
        }
    )
    if model_error:
        out["passed"] = False
        out_path = (
            ROOT / "data" / "golden" / "eval" / "coc_combat_acceptance_20261217.json"
        )
        out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(out, ensure_ascii=False, indent=2))
        print(f"[model unavailable] {model_error}")
        return 6

    # 结束战斗后验证重伤/急救/濒死链，动作仍由真实模型规划工具。
    ended = _run_tool(
        service,
        room_id,
        "coc_combat_end",
        {"outcome": "resolved", "reason": "验收战斗阶段结束"},
    )
    out["combat"]["ended_ok"] = bool(ended.get("ok"))

    # 先做一次未触发重伤的轻伤急救：目标保持清醒，真实模型应规划 coc_first_aid。
    minor_damage = _run_tool(
        service, room_id, "coc_damage", {"field": "hp", "delta": -3}
    )
    sheet_minor = _sheet(service, room_id)
    out["major_wound_first_aid"] = {
        "minor_damage_ok": bool(minor_damage.get("ok")),
        "sheet_after_minor_damage": {
            "conditions": list(sheet_minor.get("conditions") or []),
            "lifecycle_status": sheet_minor.get("lifecycle_status", ""),
            "hp": int((sheet_minor.get("derived") or {}).get("hp", 0) or 0),
        },
    }
    first_aid_attempts: list[dict[str, Any]] = []
    first_aid_events_before = len(
        [event for event in _events(service, room_id) if event["type"] == "combat.first_aid"]
    )
    first_aid_model_error = ""
    for action in [
        "我撕下衣角，给自己流血的伤口做一次急救包扎。",
        "我再给自己包扎一次，看看能不能多恢复一点。",
    ]:
        before_events = _events(service, room_id)
        start_seq = max([int(item.get("seq") or 0) for item in before_events] or [0])
        started_at = time.perf_counter()
        error = ""
        view = None
        try:
            view = service.act(room_id, action, profile_id=profile_id)
        except Exception as exc:  # pragma: no cover
            error = str(exc)
        elapsed = round(time.perf_counter() - started_at, 2)
        after_events = _events(service, room_id)
        new_aids = _new_events(after_events, start_seq, "combat.first_aid")
        tool_calls = _new_events(after_events, start_seq, "agent.tool_call")
        turn_error = _model_error(after_events, start_seq)
        first_aid_attempts.append(
            {
                "action": action,
                "elapsed_seconds": elapsed,
                "error": error,
                "model_error": turn_error,
                "narration_preview": _narration(view)[:220] if view else "",
                "tool_calls": [
                    {
                        "tool": call.get("payload", {}).get("tool"),
                        "ok": call.get("payload", {}).get("ok"),
                        "error": call.get("payload", {}).get("error"),
                    }
                    for call in tool_calls
                ],
                "first_aid_events": [
                    {
                        "healed": event["payload"].get("healed"),
                        "dying": event["payload"].get("dying"),
                        "stabilized": event["payload"].get("stabilized"),
                        "hp": event["payload"].get("hp"),
                    }
                    for event in new_aids
                ],
            }
        )
        if turn_error:
            first_aid_model_error = turn_error
            break
    sheet_fa = _sheet(service, room_id)
    all_aid_events = [
        event for event in _events(service, room_id) if event["type"] == "combat.first_aid"
    ]
    first_aid_passed = bool(
        not first_aid_model_error
        and len(all_aid_events) - first_aid_events_before == 1
        and bool((sheet_fa.get("combat") or {}).get("first_aid_used"))
    )
    out["major_wound_first_aid"].update(
        {
            "attempts": first_aid_attempts,
            "first_aid_event_count": len(all_aid_events),
            "new_first_aid_events": len(all_aid_events) - first_aid_events_before,
            "sheet_after_first_aid": {
                "conditions": list(sheet_fa.get("conditions") or []),
                "hp": int((sheet_fa.get("derived") or {}).get("hp", 0) or 0),
                "first_aid_used": bool((sheet_fa.get("combat") or {}).get("first_aid_used")),
            },
            "first_aid_passed": first_aid_passed,
        }
    )
    if first_aid_model_error:
        out["model_error"] = first_aid_model_error
        out["passed"] = False
        out_path = (
            ROOT / "data" / "golden" / "eval" / "coc_combat_acceptance_20261217.json"
        )
        out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(out, ensure_ascii=False, indent=2))
        print(f"[model unavailable] {first_aid_model_error}")
        return 6

    # 重伤链：单次伤害 ≥ 半血触发重伤并做 CON 保持意识检定。
    damage_mw = _run_tool(
        service, room_id, "coc_damage", {"field": "hp", "delta": -6}
    )
    sheet_mw = _sheet(service, room_id)
    mw_events = [
        event for event in _events(service, room_id) if event["type"] == "combat.major_wound"
    ]
    out["major_wound_first_aid"].update(
        {
            "major_wound_damage_ok": bool(damage_mw.get("ok")),
            "major_wound_event": dict(mw_events[-1].get("payload") or {})
            if mw_events
            else {},
            "sheet_after_major_wound": {
                "conditions": list(sheet_mw.get("conditions") or []),
                "lifecycle_status": sheet_mw.get("lifecycle_status", ""),
                "hp": int((sheet_mw.get("derived") or {}).get("hp", 0) or 0),
            },
            "passed": bool(first_aid_passed and mw_events),
        }
    )

    downed = _run_tool(
        service, room_id, "coc_damage", {"field": "hp", "delta": -20}
    )
    sheet_down = _sheet(service, room_id)
    downed_events = [
        event for event in _events(service, room_id) if event["type"] == "combat.downed"
    ]
    death_attempts: list[dict[str, Any]] = []
    death_event_payload: dict[str, Any] = {}
    death_event_count = len(
        [event for event in _events(service, room_id) if event["type"] == "combat.death_save"]
    )
    for action in [
        "我努力保持清醒，进行 CON 死亡豁免，看看能不能稳住伤势。",
        "我在濒死中咬牙做死亡豁免检定。",
    ]:
        before_events = _events(service, room_id)
        start_seq = max([int(item.get("seq") or 0) for item in before_events] or [0])
        started_at = time.perf_counter()
        error = ""
        view = None
        try:
            view = service.act(room_id, action, profile_id=profile_id)
        except Exception as exc:  # pragma: no cover
            error = str(exc)
        elapsed = round(time.perf_counter() - started_at, 2)
        after_events = _events(service, room_id)
        new_deaths = _new_events(after_events, start_seq, "combat.death_save")
        tool_calls = _new_events(after_events, start_seq, "agent.tool_call")
        death_attempts.append(
            {
                "action": action,
                "elapsed_seconds": elapsed,
                "error": error,
                "narration_preview": _narration(view)[:220] if view else "",
                "tool_calls": [
                    {
                        "tool": call.get("payload", {}).get("tool"),
                        "ok": call.get("payload", {}).get("ok"),
                        "error": call.get("payload", {}).get("error"),
                    }
                    for call in tool_calls
                ],
                "death_save_events": [
                    {
                        "success": event["payload"].get("success"),
                        "lifecycle_status": event["payload"].get("lifecycle_status"),
                        "conditions": event["payload"].get("conditions"),
                    }
                    for event in new_deaths
                ],
            }
        )
        if new_deaths:
            death_event_payload = dict(new_deaths[-1].get("payload") or {})
            break
    sheet_death = _sheet(service, room_id)
    all_death_events = [
        event for event in _events(service, room_id) if event["type"] == "combat.death_save"
    ]
    out["dying_death_save"] = {
        "damage_ok": bool(downed.get("ok")),
        "downed_event": dict(downed_events[-1].get("payload") or {}) if downed_events else {},
        "sheet_after_down": {
            "conditions": list(sheet_down.get("conditions") or []),
            "lifecycle_status": sheet_down.get("lifecycle_status", ""),
            "hp": int((sheet_down.get("derived") or {}).get("hp", 0) or 0),
            "dying": bool((sheet_down.get("combat") or {}).get("dying")),
        },
        "attempts": death_attempts,
        "new_death_save_events": len(all_death_events) - death_event_count,
        "death_save_payload": {
            key: death_event_payload.get(key)
            for key in ("success", "lifecycle_status", "conditions", "stabilized")
        }
        if death_event_payload
        else {},
        "sheet_after_death_save": {
            "conditions": list(sheet_death.get("conditions") or []),
            "lifecycle_status": sheet_death.get("lifecycle_status", ""),
        },
        "passed": bool(
            downed.get("ok")
            and "濒死" in (sheet_down.get("conditions") or [])
            and len(all_death_events) - death_event_count >= 1
        ),
    }
    out["passed"] = bool(
        out["combat"].get("passed")
        and out["major_wound_first_aid"].get("passed")
        and out["dying_death_save"].get("passed")
    )
    out_path = (
        ROOT / "data" / "golden" / "eval" / "coc_combat_acceptance_20261217.json"
    )
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=2))
    print(f"[saved] {out_path}")
    return 0 if out["passed"] else 5


if __name__ == "__main__":
    raise SystemExit(main())
