#!/usr/bin/env python3
"""P2-1 多 Agent 协作运行时真实模型验收（deepseek-flash）。

覆盖四类 Agent 协作各 1 局：
- 主持人 Agent（host_agent）：真实行动规划/叙事，唯一状态写者；
- 真人 KP 辅助 Agent（kp_assist）：真实 gm_assist 建议，只读 GM 视图；
- AI 玩家 Agent（ai_player_agent）：真实 AI 玩家提议，只读公开桌面视图；
- 角色 Agent（character_agent）：真实角色对话建议，只读角色创建视图。

并通过 AgentCollaborationService 统一验证 a2a.message.v2 消息契约、角色写边界、
上下文投影隔离、循环/死锁/可见性拦截、并发协作与 a2a.* 事件审计。
"""

from __future__ import annotations

import copy
import json
import os
import sys
import threading
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

os.environ.setdefault("AGENT_WORKER_ENABLED", "false")
os.environ.setdefault("AI_AUTOPLAY_ENABLED", "false")
os.environ.setdefault("TURN_TIMEOUT_ENABLED", "false")
os.environ.setdefault("WORLD_CLOCK_ENABLED", "false")
os.environ.setdefault("NARRATIVE_QUALITY_WORKER_ENABLED", "false")
os.environ.setdefault("NARRATIVE_REGRESSION_WORKER_ENABLED", "false")
os.environ.setdefault("ANALYTICS_ENABLED", "false")
os.environ.setdefault("RETRIEVAL_VECTOR_ENABLED", "false")
os.environ.setdefault("TITLE_AGENT_LLM_ENABLED", "false")
os.environ.setdefault("STORY_MEMORY_LLM_ENABLED", "false")
os.environ.setdefault("STORY_CHAIN_QUALITY_LLM_ENABLED", "false")

from scripts.acceptance_db import configure_mysql_env, reset_mysql_schema  # noqa: E402

configure_mysql_env()
OUTPUT = (
    ROOT / "data" / "golden" / "eval" / "agent_collaboration_acceptance_20261230.json"
)


def _write(report: dict[str, Any]) -> None:
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def _inline_character() -> dict[str, Any]:
    from app.infrastructure.content.loader import ContentPackLoader

    sheet = copy.deepcopy(
        ContentPackLoader().get("custom_lighthouse").pregen("reporter").sheet
    )
    sheet["name"] = "协作验收调查员"
    return {"source": "inline", "sheet": sheet}


def _ensure_second_profile() -> int:
    from sqlalchemy import select

    from app.infrastructure.db.models import Profile
    from app.infrastructure.db.repository import GameRepository
    from app.infrastructure.db.session import db_session

    with db_session() as session:
        user = GameRepository().get_or_create_demo_user(session)
        profile = session.scalar(
            select(Profile).where(
                Profile.user_id == user.id, Profile.slot == "accept_collab_p2"
            )
        )
        if profile is None:
            profile = Profile(
                user_id=user.id,
                slot="accept_collab_p2",
                family="custom",
                display_name="协作验收玩家二",
                preferences_json={},
                status="active",
            )
            session.add(profile)
            session.flush()
        return int(profile.id)


def _a2a_events(room_id: int, trace_id: str) -> list[dict[str, Any]]:
    from sqlalchemy import select

    from app.infrastructure.db.models import Event
    from app.infrastructure.db.session import db_session

    with db_session() as session:
        rows = list(
            session.scalars(
                select(Event)
                .where(
                    Event.room_id == room_id,
                    Event.type.in_(["a2a.requested", "a2a.responded"]),
                )
                .order_by(Event.seq)
            ).all()
        )
    return [
        {
            "seq": int(row.seq),
            "type": str(row.type),
            "payload": dict(row.payload_json or {}),
        }
        for row in rows
        if (row.payload_json or {}).get("trace_id") == trace_id
    ]


def main() -> int:
    from app.application.agent_collaboration_service import (
        A2ACollaborationError,
        AgentCollaborationService,
        new_a2a_message,
    )
    from app.application.character_agent_service import CharacterAgentService
    from app.application.game_service import GameService
    from app.application.profile_service import ProfileService
    from app.application.room_service import RoomCreateSpec, RoomService
    from app.config import settings
    from app.infrastructure.db.models import Room, RoomMember
    from app.infrastructure.db.repository import GameRepository
    from app.infrastructure.db.session import db_session

    report: dict[str, Any] = {
        "schema_version": "agent_collaboration_acceptance.v1",
        "work_item": "P2-1 多 Agent 协作运行时",
        "output": str(OUTPUT),
    }
    if settings.llm_provider == "mock" or not settings.deepseek_api_key:
        report.update(
            {
                "passed": False,
                "error": "真实模型未配置（LLM_PROVIDER=mock 或缺少 DEEPSEEK_API_KEY），拒绝验收",
            }
        )
        _write(report)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 2
    model = settings.deepseek_model
    report.update({"model": model, "provider": settings.llm_provider})
    try:
        reset_mysql_schema()
        settings.action_option_agent_enabled = False
        settings.world_change_audit_enabled = False
        settings.story_prefetch_enabled = False
        profiles = {
            item["slot"]: item for item in ProfileService().ensure_profiles()
        }
        custom = profiles["custom"]
        coc = profiles["coc"]
        player2 = _ensure_second_profile()
        service = GameService()
        collab = AgentCollaborationService()
        repo = GameRepository()

        # ---------------- 1) 主持人 Agent：唯一状态写者 ----------------
        host_room = RoomService().create_room(
            RoomCreateSpec(
                profile_id=custom["id"],
                ruleset_id="custom_d100",
                content_pack_id="custom_lighthouse",
                module_id="lighthouse_30",
                character=_inline_character(),
                dm_mode=False,
                visibility="public",
            )
        )
        service.start(host_room, profile_id=custom["id"])
        host_seen: dict[str, Any] = {}

        def host_executor(message) -> dict[str, Any]:
            host_seen.update(message.payload)
            view = service.act(
                host_room,
                str(message.payload.get("text") or "我调查房间"),
                profile_id=custom["id"],
            )
            return {
                "status": "ok",
                "room_status": str(view.status),
                "message_count": len(view.messages),
                "current_node": str((view.state or {}).get("current_node_id") or ""),
            }

        host_trace = "collab-host-1"
        host_result = collab.execute(
            new_a2a_message(
                from_agent="player",
                to_agent="host_agent",
                task="host.turn",
                visibility="gm",
                mutates_state=True,
                trace_id=host_trace,
                request_id="req-host-1",
                payload={
                    "room_id": host_room,
                    "text": "我检查灯塔控制室里的潮汐记录与无线电设备。",
                    "gm_truth": "仅主持可见的真相备注",
                },
            ),
            host_executor,
            room_id=host_room,
        )
        host_events = _a2a_events(host_room, host_trace)
        host_ok = (
            host_result["status"] == "ok"
            and host_result["projection"]["state_writer"] is True
            and host_seen.get("gm_truth") == "仅主持可见的真相备注"
            and bool(host_events)
            and all(
                item["payload"].get("schema_version") == "a2a.message.v2"
                and item["payload"].get("read_only") is False
                and item["payload"].get("priority") == 10
                for item in host_events
            )
        )

        # ---------------- 2) 真人 KP 辅助 Agent：只读 GM 视图 ----------------
        kp_room = RoomService().create_room(
            RoomCreateSpec(
                profile_id=custom["id"],
                ruleset_id="custom_d100",
                content_pack_id="custom_lighthouse",
                module_id="lighthouse_30",
                character=None,
                dm_mode=True,
                visibility="public",
            )
        )
        RoomService().join_room(kp_room, player2, None)
        RoomService().set_room_character(kp_room, player2, _inline_character())
        with db_session() as session:
            member = repo.get_member_by_profile(session, kp_room, player2)
            member_id = int(member.id)
        service.decide_member_character(kp_room, custom["id"], member_id, approve=True)
        RoomService().set_ready(kp_room, player2, True)
        service.start(kp_room, profile_id=custom["id"])
        kp_trace = "collab-kp-1"
        kp_result = collab.execute(
            new_a2a_message(
                from_agent="human_gm",
                to_agent="kp_assist",
                task="kp.assist",
                visibility="gm",
                mutates_state=False,
                trace_id=kp_trace,
                request_id="req-kp-1",
                payload={
                    "room_id": kp_room,
                    "gm_truth": "KP 可见的隐藏真相",
                    "question": "玩家刚进入大厅，下一步怎样推进？",
                },
            ),
            lambda message: service.gm_assist(
                kp_room,
                custom["id"],
                [
                    {
                        "role": "user",
                        "content": (
                            "玩家刚进入灯塔大厅；作为 KP 我下一步怎样推进更自然，"
                            "同时保持压迫感？"
                        ),
                    }
                ],
            ),
            room_id=kp_room,
        )
        kp_events = _a2a_events(kp_room, kp_trace)
        kp_output = dict(kp_result.get("output") or {})
        kp_ok = (
            kp_result["status"] == "ok"
            and kp_result["projection"]["read_only"] is True
            and str(kp_output.get("source") or "") == "llm_kp_assist"
            and bool(str(kp_output.get("reply") or "").strip())
            and bool(kp_events)
            and all(
                item["payload"].get("schema_version") == "a2a.message.v2"
                and item["payload"].get("read_only") is True
                and item["payload"].get("priority") == 20
                for item in kp_events
            )
        )

        # ---------------- 3) AI 玩家 Agent：只读公开视图 ----------------
        ai_room = RoomService().create_room(
            RoomCreateSpec(
                profile_id=coc["id"],
                ruleset_id="coc7e",
                content_pack_id="core_coc7e",
                module_id="the_sleepless_castle",
                character={"source": "pregen", "id": "william_harper"},
            )
        )
        RoomService().add_ai_member(
            ai_room,
            coc["id"],
            character={"source": "pregen", "id": "ada_morrow"},
        )
        service.start(ai_room, profile_id=coc["id"])
        with db_session() as session:
            ai_member = next(
                item
                for item in repo.list_members(session, ai_room)
                if item.is_ai
            )
            ai_member_id = int(ai_member.id)
        ai_seen: dict[str, Any] = {}

        def ai_executor(message) -> dict[str, Any]:
            ai_seen.update(message.payload)
            return service.ai_player_action(
                ai_room, coc["id"], member_id=ai_member_id
            )

        ai_trace = "collab-ai-1"
        ai_result = collab.execute(
            new_a2a_message(
                from_agent="host_agent",
                to_agent="ai_player_agent",
                task="ai.player.action",
                visibility="table",
                mutates_state=False,
                trace_id=ai_trace,
                request_id="req-ai-1",
                payload={
                    "room_id": ai_room,
                    "gm_truth": "禁止泄漏的 GM 真相",
                    "character": {
                        "name": "Ada",
                        "secret_line": "禁止泄漏的暗线",
                    },
                    "public_snapshot": {"room_status": "playing"},
                },
            ),
            ai_executor,
            room_id=ai_room,
        )
        ai_events = _a2a_events(ai_room, ai_trace)
        ai_output = dict(ai_result.get("output") or {})
        projected_ai = ai_result.get("projected_message") or {}
        projected_text = json.dumps(projected_ai, ensure_ascii=False)
        ai_ok = (
            ai_result["status"] == "ok"
            and ai_result["projection"]["read_only"] is True
            and str(ai_output.get("status") or "") == "proposed"
            and bool(str(ai_output.get("action") or "").strip())
            and "禁止泄漏的 GM 真相" not in projected_text
            and "禁止泄漏的暗线" not in projected_text
            and "gm_truth" not in ai_seen
            and "secret_line" not in json.dumps(ai_seen, ensure_ascii=False)
            and bool(ai_events)
            and all(
                item["payload"].get("schema_version") == "a2a.message.v2"
                and item["payload"].get("read_only") is True
                and item["payload"].get("priority") == 30
                for item in ai_events
            )
        )

        # ---------------- 4) 角色 Agent：只读角色创建视图 ----------------
        char_trace = "collab-character-1"
        char_seen: dict[str, Any] = {}

        def character_executor(message) -> dict[str, Any]:
            char_seen.update(message.payload)
            return CharacterAgentService().chat(
                int(message.payload.get("profile_id") or coc["id"]),
                list(message.payload.get("messages") or []),
            )

        char_result = collab.execute(
            new_a2a_message(
                from_agent="player",
                to_agent="character_agent",
                task="character.chat",
                visibility="character",
                mutates_state=False,
                trace_id=char_trace,
                request_id="req-char-1",
                payload={
                    "room_id": host_room,
                    "profile_id": coc["id"],
                    "gm_truth": "角色 Agent 不应看到的真相",
                    "messages": [
                        {
                            "role": "user",
                            "content": "请根据默认调查员设定，给我一个简短的角色背景方向。",
                        }
                    ],
                },
            ),
            character_executor,
            room_id=host_room,
        )
        char_events = _a2a_events(host_room, char_trace)
        char_output = dict(char_result.get("output") or {})
        char_trace_meta = dict(char_output.get("trace") or {})
        char_source = str(
            char_trace_meta.get("source")
            or (char_output.get("meta") or {}).get("source")
            or ""
        )
        char_ok = (
            char_result["status"] == "ok"
            and char_result["projection"]["read_only"] is True
            and bool(str(char_output.get("reply") or "").strip())
            and char_source not in {"mock", "fallback_to_mock"}
            and "gm_truth" not in char_seen
            and bool(char_events)
            and all(
                item["payload"].get("schema_version") == "a2a.message.v2"
                and item["payload"].get("read_only") is True
                for item in char_events
            )
        )

        # ---------------- 5) 循环/权限/并发保护 ----------------
        loop_error_code = ""
        outer_trace = "collab-loop-1"

        def nested_executor(message) -> dict[str, Any]:
            nonlocal loop_error_code
            try:
                collab.execute(
                    new_a2a_message(
                        from_agent="kp_assist",
                        to_agent="host_agent",
                        task="kp.assist",
                        visibility="gm",
                        trace_id=outer_trace,
                        request_id="req-loop-inner",
                        hop_count=1,
                    ),
                    lambda inner: {"ok": True},
                    room_id=host_room,
                )
            except A2ACollaborationError as exc:
                loop_error_code = exc.code
            return {"status": "ok", "loop_error_code": loop_error_code}

        collab.execute(
            new_a2a_message(
                from_agent="host_agent",
                to_agent="kp_assist",
                task="kp.assist",
                visibility="gm",
                trace_id=outer_trace,
                request_id="req-loop-outer",
            ),
            nested_executor,
            room_id=host_room,
        )
        read_only_denied = ""
        try:
            collab.execute(
                new_a2a_message(
                    from_agent="host_agent",
                    to_agent="ai_player_agent",
                    task="ai.player.action",
                    visibility="table",
                    mutates_state=True,
                    trace_id="collab-denied-1",
                    request_id="req-denied-1",
                ),
                lambda message: {"should_not_run": True},
                room_id=ai_room,
            )
        except A2ACollaborationError as exc:
            read_only_denied = exc.code
        visibility_denied = ""
        try:
            collab.execute(
                new_a2a_message(
                    from_agent="host_agent",
                    to_agent="ai_player_agent",
                    task="ai.player.action",
                    visibility="gm",
                    trace_id="collab-denied-2",
                    request_id="req-denied-2",
                ),
                lambda message: {},
            )
        except A2ACollaborationError as exc:
            visibility_denied = exc.code
        concurrent_results: list[str] = []
        lock = threading.Lock()

        def concurrent_worker(index: int) -> None:
            result = collab.execute(
                new_a2a_message(
                    from_agent="host_agent",
                    to_agent="kp_assist",
                    task="kp.assist",
                    visibility="gm",
                    trace_id=f"collab-par-{index}",
                    request_id=f"req-par-{index}",
                ),
                lambda message: {"index": index},
                room_id=host_room,
            )
            with lock:
                concurrent_results.append(str((result.get("output") or {}).get("index")))

        threads = [threading.Thread(target=concurrent_worker, args=(i,)) for i in range(3)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=20)
        concurrent_ok = sorted(concurrent_results) == ["0", "1", "2"] and (
            collab.guard.active_count() == 0
        )

        checks = {
            "model_real": settings.llm_provider != "mock"
            and bool(settings.deepseek_api_key)
            and model == "deepseek-flash",
            "host_agent_real_single_writer": host_ok,
            "kp_assist_real_readonly_gm": kp_ok,
            "ai_player_real_readonly_public_projection": ai_ok,
            "character_agent_real_readonly_character_projection": char_ok,
            "loop_guard_intercepts_cycle": loop_error_code == "A2A_LOOP_DETECTED",
            "readonly_agent_mutation_denied": read_only_denied
            == "A2A_PERMISSION_DENIED",
            "visibility_overreach_denied": visibility_denied
            == "A2A_VISIBILITY_DENIED",
            "concurrent_collaboration_ok": concurrent_ok,
            "a2a_message_v2_contract_events": bool(host_events)
            and bool(kp_events)
            and bool(ai_events)
            and bool(char_events),
        }
        report.update(
            {
                "passed": all(checks.values()),
                "checks": checks,
                "scenarios": {
                    "host_agent": {
                        "room_id": host_room,
                        "trace_id": host_trace,
                        "status": host_result["status"],
                        "projection": host_result["projection"],
                        "output": host_result.get("output"),
                        "a2a_event_count": len(host_events),
                        "event_types": [item["type"] for item in host_events],
                    },
                    "kp_assist": {
                        "room_id": kp_room,
                        "trace_id": kp_trace,
                        "source": kp_output.get("source"),
                        "reply_preview": str(kp_output.get("reply") or "")[:240],
                        "projection": kp_result["projection"],
                        "a2a_event_count": len(kp_events),
                    },
                    "ai_player": {
                        "room_id": ai_room,
                        "trace_id": ai_trace,
                        "status": ai_output.get("status"),
                        "action_preview": str(ai_output.get("action") or "")[:200],
                        "projection": ai_result["projection"],
                        "projected_payload_keys": sorted(ai_seen.keys()),
                        "a2a_event_count": len(ai_events),
                    },
                    "character_agent": {
                        "trace_id": char_trace,
                        "reply_preview": str(char_output.get("reply") or "")[:240],
                        "source": char_source,
                        "projection": char_result["projection"],
                        "projected_payload_keys": sorted(char_seen.keys()),
                        "a2a_event_count": len(char_events),
                    },
                },
                "guards": {
                    "loop_error_code": loop_error_code,
                    "read_only_denied_code": read_only_denied,
                    "visibility_denied_code": visibility_denied,
                    "concurrent_results": concurrent_results,
                    "guard_active_count": collab.guard.active_count(),
                },
                "policy": collab.policy_snapshot(),
            }
        )
    except Exception as exc:  # noqa: BLE001
        import traceback

        report.update(
            {
                "passed": False,
                "error": f"{type(exc).__name__}: {str(exc)[:500]}",
                "traceback": traceback.format_exc()[-3000:],
            }
        )
    _write(report)
    print(
        json.dumps(
            {
                "passed": report.get("passed"),
                "checks": report.get("checks"),
                "error": report.get("error"),
                "output": str(OUTPUT),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if report.get("passed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
