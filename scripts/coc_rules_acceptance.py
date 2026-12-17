#!/usr/bin/env python3
"""P4-3 真实验收：花幸运（coc_spend_luck）与推骰（coc_push_check）链路。"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _events(repo: Any, room_id: int) -> list[dict]:
    from app.infrastructure.db.session import db_session

    with db_session() as session:
        return repo.list_events(session, room_id)


def _latest_check(
    events: list[dict], member_id: str
) -> dict[str, Any] | None:
    for event in reversed(events):
        if event.get("type") not in {"check.resolved", "check.hidden", "check.pushed"}:
            continue
        payload = dict(event.get("payload") or {})
        if str(payload.get("actor_member_id") or "") == member_id:
            return payload
    return None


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
    from app.infrastructure.db.repository import GameRepository
    from app.infrastructure.db.session import db_session, init_db

    if settings.llm_provider == "mock" or not settings.deepseek_api_key:
        print("必须使用真实模型且配置 DEEPSEEK_API_KEY")
        return 2
    init_db()
    repo = GameRepository()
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
    with db_session() as session:
        member = repo.get_member_by_profile(session, room_id, profile_id)
        member_id = str(member.id)
    service = GameService()
    service.start(room_id, profile_id=profile_id)

    attempts: list[dict[str, Any]] = []
    lucky_payload: dict[str, Any] | None = None
    search_actions = [
        "我举着手电，蹲下来仔细搜查大厅旧钟的底座和后面的墙缝，看有没有暗格、刮痕或被动过的迹象。",
        "我贴近旧钟的钟箱，安静听一会儿里面的齿轮声和风向。",
        "我检查大厅窗台、门缝和地毯边缘，寻找新鲜的泥印或划痕。",
        "我翻开大厅角落的旧柜子，仔细查看抽屉背面和夹层。",
        "我沿着墙根慢慢走一圈，检查每块踢脚线有没有松动。",
        "我蹲下观察地面灰尘里的脚印，判断它们从哪扇门进来。",
    ]
    for index, action in enumerate(search_actions):
        started = time.perf_counter()
        error = ""
        view = None
        try:
            view = service.act(room_id, action, profile_id=profile_id)
        except Exception as exc:  # pragma: no cover - 验收如实记录
            error = str(exc)
        elapsed = round(time.perf_counter() - started, 2)
        events = _events(repo, room_id)
        check = _latest_check(events, member_id)
        attempts.append(
            {
                "attempt": index + 1,
                "action": action,
                "elapsed_seconds": elapsed,
                "error": error,
                "check": check,
                "narration_preview": _narration(view)[:180] if view else "",
            }
        )
        if check and isinstance(check.get("luck_spend"), dict):
            if check["luck_spend"].get("eligible") and check["luck_spend"].get(
                "affordable"
            ):
                lucky_payload = check
                break

    out: dict[str, Any] = {
        "model": settings.deepseek_model,
        "provider": settings.llm_provider,
        "database_url": os.environ.get("DATABASE_URL", ""),
        "room_id": room_id,
        "ruleset_id": "coc7e",
        "module_id": "the_sleepless_castle",
        "character": "ada_morrow",
        "search_attempts": attempts,
        "luck_spend": {},
        "push_check": {},
    }
    if lucky_payload is None:
        out["error"] = "6 次真实行动内未得到可花幸运的失败检定"
        out_path = (
            ROOT / "data" / "golden" / "eval" / "coc_rules_acceptance_20261217.json"
        )
        out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 3

    spend_actions = [
        "我决定花幸运，把刚才失败的搜查检定改成功。",
        "我明确使用花幸运规则补救刚才失败的检定：消耗需要的幸运点数，让这次检定变为成功。",
    ]
    spend_attempts: list[dict[str, Any]] = []
    spend_payload: dict[str, Any] = {}
    spend_view = None
    for spend_action in spend_actions:
        started = time.perf_counter()
        spend_error = ""
        spend_view = None
        existing_before = len(
            [
                event
                for event in _events(repo, room_id)
                if event.get("type") == "check.luck_spent"
            ]
        )
        try:
            spend_view = service.act(room_id, spend_action, profile_id=profile_id)
        except Exception as exc:
            spend_error = str(exc)
        spend_elapsed = round(time.perf_counter() - started, 2)
        spend_events = [
            event
            for event in _events(repo, room_id)
            if event.get("type") == "check.luck_spent"
        ]
        if len(spend_events) > existing_before:
            spend_payload = dict(spend_events[-1].get("payload") or {})
            spend_attempts.append(
                {
                    "action": spend_action,
                    "elapsed_seconds": spend_elapsed,
                    "error": spend_error,
                    "event_count": len(spend_events),
                    "payload": spend_payload,
                    "narration_preview": _narration(spend_view)[:260]
                    if spend_view
                    else "",
                }
            )
            break
        spend_attempts.append(
            {
                "action": spend_action,
                "elapsed_seconds": spend_elapsed,
                "error": spend_error,
                "event_count": len(spend_events),
                "payload": {},
                "narration_preview": _narration(spend_view)[:260]
                if spend_view
                else "",
            }
        )
    spend_events = [
        event
        for event in _events(repo, room_id)
        if event.get("type") == "check.luck_spent"
    ]
    out["luck_spend"] = {
        "actions": spend_attempts,
        "event_count": len(spend_events),
        "payload": spend_payload,
        "passed": bool(
            spend_payload
            and spend_payload.get("success") is True
            and int(spend_payload.get("spent") or 0) > 0
            and int(spend_payload.get("luck_after", 999)) < int(
                spend_payload.get("luck_before", 0)
            )
        ),
    }

    push_attempts: list[dict[str, Any]] = []
    push_failure_payload: dict[str, Any] | None = None
    push_search_actions = [
        "我把耳朵贴到旧钟侧面的木板，仔细听里面有没有不均匀的摩擦声。",
        "我用指尖顺着旧钟底座的接缝摸索，看有没有松动的隐藏卡扣。",
        "我借着灯光检查钟摆后面的暗格，留意新近被挪动过的灰尘。",
        "我退后两步观察整面墙的挂画和踢脚线，寻找不自然的对齐痕迹。",
        "我打开手电贴着地面扫过去，查看旧钟下面有没有掉落的零件。",
        "我仔细翻查窗边那张旧桌子的抽屉底部，看有没有夹着的纸片。",
    ]
    for index, action in enumerate(push_search_actions):
        started = time.perf_counter()
        error = ""
        view = None
        try:
            view = service.act(room_id, action, profile_id=profile_id)
        except Exception as exc:  # pragma: no cover
            error = str(exc)
        elapsed = round(time.perf_counter() - started, 2)
        events = _events(repo, room_id)
        check = _latest_check(events, member_id)
        push_attempts.append(
            {
                "attempt": index + 1,
                "action": action,
                "elapsed_seconds": elapsed,
                "error": error,
                "check": check,
                "narration_preview": _narration(view)[:180] if view else "",
            }
        )
        if check and check.get("pushable") is True:
            push_failure_payload = check
            break

    out["push_check"] = {"search_attempts": push_attempts}
    if push_failure_payload is None:
        out["error"] = "6 次真实行动内未得到可推骰的失败技能检定"
        out_path = (
            ROOT / "data" / "golden" / "eval" / "coc_rules_acceptance_20261217.json"
        )
        out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 4

    push_action = (
        "我推骰孤注一掷：我不再按原方法，而是把旧钟侧板拆开，"
        "从背面齿轮缝隙里仔细检查有没有夹层。"
    )
    started = time.perf_counter()
    push_error = ""
    push_view = None
    try:
        push_view = service.act(room_id, push_action, profile_id=profile_id)
    except Exception as exc:
        push_error = str(exc)
    push_elapsed = round(time.perf_counter() - started, 2)
    push_events = [
        event
        for event in _events(repo, room_id)
        if event.get("type") == "check.pushed"
    ]
    pushed_payload = (
        dict(push_events[-1].get("payload") or {}) if push_events else {}
    )
    out["push_check"].update(
        {
            "action": push_action,
            "elapsed_seconds": push_elapsed,
            "error": push_error,
            "event_count": len(push_events),
            "payload": pushed_payload,
            "narration_preview": _narration(push_view)[:320] if push_view else "",
            "passed": bool(
                pushed_payload
                and pushed_payload.get("pushed") is True
                and pushed_payload.get("approach")
                and (
                    pushed_payload.get("success") is True
                    or pushed_payload.get("consequence_required") is True
                )
            ),
        }
    )
    out["passed"] = bool(
        out["luck_spend"].get("passed") and out["push_check"].get("passed")
    )
    out_path = (
        ROOT / "data" / "golden" / "eval" / "coc_rules_acceptance_20261217.json"
    )
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=2))
    print(f"[saved] {out_path}")
    return 0 if out["passed"] else 5


if __name__ == "__main__":
    raise SystemExit(main())
