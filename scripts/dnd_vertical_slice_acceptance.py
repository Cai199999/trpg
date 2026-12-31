#!/usr/bin/env python3
"""DnD 垂直切片验收（真实模型开局 + 确定性规则工具链）。

切片：创建角色 → d20 检定 → 攻击/伤害 → 状态写库 → 回合推进 → 事件序列。
不做法术/网格/升级；目的是验证 Ruleset SPI 边界是否足够薄。
"""

from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

os.environ.setdefault("AGENT_WORKER_ENABLED", "false")
os.environ.setdefault("AI_AUTOPLAY_ENABLED", "false")
os.environ.setdefault("TURN_TIMEOUT_ENABLED", "false")
os.environ.setdefault("WORLD_CLOCK_ENABLED", "false")
os.environ.setdefault("ANALYTICS_ENABLED", "false")
os.environ.setdefault("RETRIEVAL_VECTOR_ENABLED", "false")
os.environ.setdefault("TITLE_AGENT_LLM_ENABLED", "false")

from scripts.acceptance_db import configure_mysql_env, reset_mysql_schema  # noqa: E402

configure_mysql_env()
OUTPUT = ROOT / "data" / "golden" / "eval" / "dnd_vertical_slice_acceptance_20261231.json"


def _write(report: dict[str, Any]) -> None:
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def _run_tool(service: Any, room_id: int, tool: str, args: dict[str, Any]) -> dict[str, Any]:
    from app.infrastructure.db.session import db_session

    with db_session() as db:
        room = service.repo.get_room(db, room_id)
        if room is None:
            raise RuntimeError("房间不存在")
        member = service.repo.get_member(db, room.id)
        if member is None:
            raise RuntimeError("房间成员不存在")
        ruleset, pack = service._resolve_room_ruleset(db, room)
        ctx = service._tool_context(db, room, member, ruleset, pack)
        return service.tools.execute(ctx, tool, args)


def main() -> int:
    from app.application.game_service import GameService
    from app.application.profile_service import ProfileService
    from app.application.room_service import RoomCreateSpec, RoomService
    from app.config import settings
    from app.domain.rulesets.spi import resolve_planned_check
    from app.infrastructure.content.loader import ContentPackLoader
    from app.rulesets.dnd5e.ruleset import DnD5eRuleSet

    report: dict[str, Any] = {
        "schema_version": "dnd_vertical_slice_acceptance.v1",
        "work_item": "Step 2 DnD 垂直切片",
        "output": str(OUTPUT),
        "checks": {},
        "passed": False,
    }
    if settings.llm_provider == "mock" or not settings.deepseek_api_key:
        report["error"] = "真实模型未配置，拒绝验收"
        _write(report)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 2
    report.update({"model": settings.deepseek_model, "provider": settings.llm_provider})
    checks: dict[str, Any] = report["checks"]
    try:
        reset_mysql_schema()
        profile = next(
            item for item in ProfileService().ensure_profiles() if item["slot"] == "dnd"
        )
        pack = ContentPackLoader().get("core_dnd5e_srd", "1.0.0")
        engine = DnD5eRuleSet()
        created = engine.initial_character(pregen=pack.pregen("ranger").sheet, pack=pack)
        created["name"] = "切片游侠"
        validation = engine.validate_character(created, pack=pack)
        sheet = validation.normalized or created
        checks["character_creation"] = {
            "passed": bool(validation.ok and sheet.get("name") == "切片游侠"),
            "level": sheet.get("level"),
            "class": sheet.get("class"),
            "hp": (sheet.get("derived") or {}).get("hp"),
            "validation_issues": [item.code for item in validation.issues],
        }

        started = time.perf_counter()
        room_id = RoomService().create_room(
            RoomCreateSpec(
                profile_id=profile["id"],
                ruleset_id="dnd5e_srd",
                content_pack_id="core_dnd5e_srd",
                module_id="the_grey_stone_oath",
                character={"source": "inline", "sheet": sheet},
            )
        )
        service = GameService()
        view = service.start(room_id, profile_id=profile["id"])
        start_ms = round((time.perf_counter() - started) * 1000, 1)
        hp_before = int(view.character.hp)
        checks["room_start"] = {
            "passed": bool(view.status == "playing" and view.character.name == "切片游侠"),
            "room_id": room_id,
            "start_ms": start_ms,
            "hp": hp_before,
        }

        planned = resolve_planned_check(
            engine,
            "dnd_check",
            sheet,
            {"kind": "skill", "skill": "persuasion", "dc": 12},
        )
        check = _run_tool(
            service,
            room_id,
            "dnd_check",
            {"kind": "skill", "skill": "persuasion", "dc": 12},
        )
        checks["d20_check"] = {
            "passed": bool(
                planned is not None
                and planned.get("bucket") == "public"
                and check.get("ok")
                and check.get("result", {}).get("success") is True
            ),
            "planned": planned,
            "result": check.get("result"),
        }

        attack = _run_tool(
            service,
            room_id,
            "dnd_attack",
            {"kind": "attack", "attack": "shortsword", "ac": 13},
        )
        damage = _run_tool(
            service, room_id, "dnd_damage", {"field": "hp", "delta": -5}
        )
        checks["attack_and_damage"] = {
            "passed": bool(
                attack.get("ok")
                and attack.get("result", {}).get("hit") is True
                and int(attack.get("result", {}).get("damage") or 0) > 0
                and damage.get("ok")
            ),
            "attack": attack.get("result"),
            "damage": damage.get("result"),
        }

        after = service.get_session(room_id)
        events = service.get_events(room_id)
        hp_after = int(after.character.hp)
        checks["state_persistence"] = {
            "passed": bool(
                hp_after == hp_before - 5
                and any(
                    event["type"] == "check.resolved"
                    and (event.get("payload") or {}).get("skill") == "persuasion"
                    for event in events
                )
                and any(
                    event["type"] == "state.changed"
                    and (event.get("payload") or {}).get("field") == "hp"
                    and int((event.get("payload") or {}).get("after", -1)) == hp_after
                    for event in events
                )
            ),
            "hp_before": hp_before,
            "hp_after": hp_after,
            "event_count": len(events),
        }

        node_id = str(after.state.get("current_node_id") or "")
        node_result = _run_tool(
            service,
            room_id,
            "resolve_node",
            {"node_id": node_id, "outcome": "success"},
        )
        advanced = service.get_session(room_id)
        seqs = [int(event["seq"]) for event in service.get_events(room_id)]
        checks["turn_advance"] = {
            "passed": bool(
                node_result.get("ok")
                and str(advanced.state.get("current_node_id") or "") != node_id
                and node_id in [str(item) for item in (advanced.state.get("resolved_nodes") or [])]
                and seqs == sorted(seqs)
                and len(seqs) == len(set(seqs))
            ),
            "from_node": node_id,
            "to_node": advanced.state.get("current_node_id"),
            "resolved_nodes": advanced.state.get("resolved_nodes"),
            "event_seqs_monotonic_unique": seqs == sorted(seqs) and len(seqs) == len(set(seqs)),
        }
        report["passed"] = all(bool(item.get("passed")) for item in checks.values())
    except Exception as exc:  # noqa: BLE001
        report["passed"] = False
        report["error"] = f"{type(exc).__name__}: {exc}"
    _write(report)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report.get("passed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
