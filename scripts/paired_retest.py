#!/usr/bin/env python3
"""配对复测：同一故事种子 + 固定 DICE_SEED + 统一 DC，对比不同代码版本。

用途：排查核心线索获取率差异是骰运/DC 波动还是规则代码回归。
- 通过 --app-root 指定要加载的 app 代码根（当前项目或历史 commit 解包目录）；
- 通过 secrets.randbelow 注入固定故事种子；
- 通过环境变量 DICE_SEED 固定骰子序列；
- 通过 ToolRegistry._run_check 包装统一 dc（仅评测进程生效，不改生产代码）；
- 跑同一档位、同一自动行动序列，输出核心线索获取与检定结果。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections import Counter
from pathlib import Path

TIER_MAX_TURNS = {"story_30": 16, "story_45": 30, "story_60": 40, "story_long": 60}
TIER_PREMISES = {
    "story_30": "潮水涨满前的旧码头连续有人失踪，调查者必须在封城前查清真相",
    "story_45": "潮水涨满前的旧码头连续有人失踪，调查者必须在封城前查清真相",
    "story_60": "潮水涨满前的旧码头连续有人失踪，调查者必须在封城前查清真相",
    "story_long": "潮水涨满前的旧码头连续有人失踪，调查者要在两夜之内查清真相",
}
ACTION_TEMPLATES = (
    "我检查「{title}」现场留下的痕迹，仔细搜索可能被遗漏的线索",
    "我勘查「{title}」周围，翻找纸页、物件和异常痕迹",
    "我观察「{title}」的环境细节，并向在场的人询问刚才发生的事",
    "我沿着「{title}」的线索继续追查，核对时间线与物证",
    "我搜查「{title}」附近，检查门窗、地面和可用的物品",
    "我围绕「{title}」整理已发现的线索，寻找互相矛盾的地方",
)


def choose_action(sheet: dict, state: dict, turn_index: int) -> tuple[str, str | None]:
    from app.domain.story_graph import available_ending_choices

    node_id = str(state.get("current_node_id") or "")
    node = next(
        (
            item
            for item in sheet.get("key_nodes") or []
            if isinstance(item, dict) and str(item.get("id")) == node_id
        ),
        {},
    )
    title = str((node or {}).get("title") or node_id)
    available = available_ending_choices(sheet, state)
    ending_by_choice = {
        str(ending.get("choice")): ending
        for ending in (sheet.get("endings") or [])
        if isinstance(ending, dict) and ending.get("choice")
    }
    ending_choices = [
        ending_by_choice[str(item.get("choice"))]
        for item in available
        if str(item.get("choice")) in ending_by_choice
    ]
    if not (node or {}).get("links") and ending_choices:
        selected = ending_choices[0]
        choice = str(selected.get("choice"))
        label = selected.get("choice_label") or selected.get("title") or choice
        return f"我面对「{title}」做出选择：{label}", choice
    return ACTION_TEMPLATES[turn_index % len(ACTION_TEMPLATES)].format(title=title), None


def _inline_character_spec() -> dict[str, Any]:
    """生成式故事不能选预设角色池；用预设卡内容作为内联角色卡。"""
    import copy as _copy

    from app.infrastructure.content.loader import ContentPackLoader

    sheet = _copy.deepcopy(
        ContentPackLoader().get("custom_lighthouse").pregen("reporter").sheet
    )
    return {"source": "inline", "sheet": sheet}


def settle_pending(service, room_id: int, profile: dict, view):
    try:
        if getattr(view, "question", None):
            question = view.question
            options = question.get("options") or ["继续"]
            view = service.answer_question(room_id, profile["id"], question["id"], options[0])
        if getattr(view, "secret_thread", None):
            thread = view.secret_thread
            options = thread.get("options") or ["保持沉默"]
            answer = thread.get("suggested") or options[0]
            view = service.reply_secret_thread(room_id, profile["id"], thread["id"], answer)
    except Exception:
        pass
    return view


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--app-root", required=True)
    parser.add_argument("--label", required=True)
    parser.add_argument("--tier", choices=sorted(TIER_MAX_TURNS), required=True)
    parser.add_argument("--story-seed", type=int, required=True)
    parser.add_argument("--dice-seed", type=int, default=7)
    parser.add_argument("--fixed-dc", type=int, default=55)
    parser.add_argument("--db", default="", help=argparse.SUPPRESS)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    app_root = Path(args.app_root).resolve()
    sys.path.insert(0, str(app_root))
    from scripts.acceptance_db import configure_mysql_env, reset_mysql_schema

    configure_mysql_env()
    os.environ["DICE_SEED"] = str(args.dice_seed)
    os.environ["AGENT_WORKER_ENABLED"] = "false"
    os.environ["AI_AUTOPLAY_ENABLED"] = "false"
    os.environ["TURN_TIMEOUT_ENABLED"] = "false"
    os.environ["WORLD_CLOCK_ENABLED"] = "false"
    os.environ["ANALYTICS_ENABLED"] = "false"
    os.environ["TEST_ROOM_LIMIT"] = "50"
    reset_mysql_schema()

    import secrets

    original_randbelow = secrets.randbelow
    secrets.randbelow = lambda n: int(args.story_seed) % int(n)

    from app.application.flywheel_service import summarize_room
    from app.application.game_service import GameService
    from app.application.profile_service import ProfileService
    from app.application.room_service import RoomCreateSpec, RoomService
    from app.config import settings
    from app.infrastructure.db.session import db_session, init_db
    from app.tools.registry import ToolRegistry
    import random
    import app.application.check_service as check_service_mod
    import app.domain.rulesets.dice as dice_mod

    # 评测模式：跨检定共享一条固定随机序列，模拟真实连续骰序且可复现；
    # 生产 CheckService 每次按 DICE_SEED 新建 RNG，正数种子会导致每次同值。
    stream_rng = random.Random(args.dice_seed)

    class _StreamDiceRng(dice_mod.DiceRng):
        def __init__(self, seed=None) -> None:
            self._rng = stream_rng

    dice_mod.DiceRng = _StreamDiceRng
    check_service_mod.DiceRng = _StreamDiceRng

    init_db()
    original_run_check = ToolRegistry._run_check

    def fixed_run_check(self, ctx, check_args, *, hidden=False):
        merged = dict(check_args or {})
        merged["dc"] = int(args.fixed_dc)
        return original_run_check(self, ctx, merged, hidden=hidden)

    ToolRegistry._run_check = fixed_run_check
    profile = next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "custom"
    )
    started = time.perf_counter()
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            story_source="generated",
            tags=["ocean", "investigation", "dark"],
            difficulty="standard",
            time_target_min={"story_30": 30, "story_45": 45, "story_60": 60, "story_long": 90}[args.tier],
            adventure=TIER_PREMISES[args.tier],
            character=_inline_character_spec(),
        )
    )
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    secrets.randbelow = original_randbelow
    max_turns = TIER_MAX_TURNS[args.tier]
    action_log = []
    error = ""
    for index in range(max_turns):
        with db_session() as session:
            room = service.repo.get_room(session, room_id)
            state = dict(room.state_json or {})
            if room.status == "ended" or state.get("ending_id"):
                break
            sheet_now = json.loads(json.dumps(room.run_sheet_json or {}))
        action, choice = choose_action(sheet_now, state, index)
        try:
            view = service.act(room_id, action, profile_id=profile["id"], choice=choice)
            view = settle_pending(service, room_id, profile, view)
        except Exception as exc:  # pragma: no cover
            error = str(exc)
            view = None
        with db_session() as session:
            room_after = service.repo.get_room(session, room_id)
            after_state = dict(room_after.state_json or {})
            status = room_after.status
        action_log.append(
            {
                "turn": index + 1,
                "action": action,
                "choice": choice,
                "error": error,
                "node_id": after_state.get("current_node_id"),
                "ending_id": after_state.get("ending_id"),
            }
        )
        if error or after_state.get("ending_id") or status == "ended":
            break

    from sqlalchemy import select

    from app.infrastructure.db.models import Event, Room
    from app.infrastructure.db.session import db_session

    with db_session() as session:
        room_row = session.scalars(select(Room).order_by(Room.id)).first()
        if room_row is None:
            raise RuntimeError("房间未创建成功")
        state = dict(room_row.state_json or {})
        sheet = dict(room_row.run_sheet_json or {})
        events = [
            (row.type, dict(row.payload_json or {}))
            for row in session.scalars(
                select(Event).where(Event.room_id == room_row.id).order_by(Event.seq)
            ).all()
        ]
        room_title = room_row.title
    core = [
        c
        for c in sheet.get("clues") or []
        if isinstance(c, dict) and str(c.get("tier") or "core") == "core"
    ]
    got = set(state.get("clues") or [])
    checks = [p for t, p in events if t == "check.resolved"]
    outcomes = Counter(str(c.get("state") or "?") for c in checks)
    outline = {
        "label": args.label,
        "app_root": str(app_root),
        "tier": args.tier,
        "story_seed": args.story_seed,
        "dice_seed": args.dice_seed,
        "fixed_dc": args.fixed_dc,
        "model": settings.deepseek_model,
        "provider": settings.llm_provider,
        "mock": settings.llm_provider == "mock",
        "room_id": room_id,
        "title": room_title,
        "error": error,
        "elapsed_seconds": round(time.perf_counter() - started, 1),
        "turns": len(action_log),
        "ending_id": state.get("ending_id"),
        "nodes_total": len(sheet.get("key_nodes") or []),
        "core_clues_total": len(core),
        "core_clues_found": sum(1 for c in core if c.get("id") in got),
        "core_clue_acquisition_rate": (
            round(sum(1 for c in core if c.get("id") in got) / len(core), 3)
            if core
            else None
        ),
        "missing_core": [
            {"id": c.get("id"), "node_id": c.get("node_id")}
            for c in core
            if c.get("id") not in got
        ],
        "checks_total": len(checks),
        "check_success": outcomes.get("success", 0) + outcomes.get("critical_success", 0),
        "check_outcomes": dict(outcomes),
        "discover_clue_calls": sum(
            1
            for t, p in events
            if t == "agent.tool_call" and str(p.get("tool") or "") == "discover_clue"
        ),
        "action_log": action_log,
    }
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(outline, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in outline.items() if k not in {"action_log", "missing_core"}}, ensure_ascii=False, indent=2))
    return 0 if not error else 5


if __name__ == "__main__":
    raise SystemExit(main())
