#!/usr/bin/env python3
"""四档故事飞轮正式基线：每档用独立新库运行真实模型新房间并固化基线。

用法：
    .venv/bin/python scripts/story_tier_baseline.py --tier story_30 --rooms 3 \
        --out data/golden/flywheel/v4_story_30.json

    .venv/bin/python scripts/story_tier_baseline.py --tier story_45 --rooms 2 \
        --out data/golden/flywheel/v4_story_45.json

说明：
- 默认要求真实模型（读取 .env，当前默认 deepseek-flash）；`--allow-mock`
  只用于验证脚本链路，产物会显式标记 provider=mock，不能作为交付基线；
- 每个房间在独立子进程中运行并重建 MySQL 测试库结构，不复用历史房间；
- 自动行动按当前节点标题生成，并在终局节点选择当前可用的终局路线；
- 若 `--out` 已存在，会先按同档阈值比较；只有 `promotion=promote` 才更新基线。
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.domain.story_flywheel import (  # noqa: E402
    get_tier_config,
    hard_flywheel_passed,
    failure_attribution,
    promotion_decision,
)

TIER_CHOICES = ("story_30", "story_45", "story_60", "story_long")

# 每个房间可承受的最大行动回合上限；真实到达终局会提前结束。
TIER_MAX_TURNS: dict[str, int] = {
    "story_30": 16,
    "story_45": 30,
    "story_60": 40,
    "story_long": 60,
}

# 每个档位的待测冒险前提池：不同房间使用不同前提，避免重复房间。
TIER_PREMISES: dict[str, tuple[str, ...]] = {
    "story_30": (
        "潮水涨满前的旧码头连续有人失踪，调查者必须在封城前查清真相",
        "山间疗养院每晚传出同一段录音，调查者要找出录音里的来访者",
        "暴雨困住的旧车站里，乘客名单总是比实际人数多出一人",
    ),
    "story_45": (
        "潮水涨满前的旧码头连续有人失踪，调查者必须在封城前查清真相",
        "废弃剧院的守夜人坚称台上每晚仍在演出，调查者要查清最后一场戏",
        "北岸防波堤的灯塔熄灭后，附近渔船看见了不存在的返航信号",
    ),
    "story_60": (
        "潮水涨满前的旧码头连续有人失踪，调查者必须在封城前查清真相",
        "雪原哨站的补给车连续三周没有抵达，站内却有人签收了物资",
        "断电街区的地下档案室每到午夜自动开灯，调查者要查明是谁在归档",
    ),
    "story_long": (
        "潮水涨满前的旧码头连续有人失踪，调查者要在两夜之内查清真相",
    ),
}

TIER_TAGS: dict[str, list[str]] = {
    "story_30": ["ocean", "investigation", "dark"],
    "story_45": ["ocean", "investigation", "dark"],
    "story_60": ["ocean", "investigation", "dark"],
    "story_long": ["ocean", "investigation", "dark"],
}

ACTION_TEMPLATES: tuple[str, ...] = (
    "我检查「{title}」现场留下的痕迹，仔细搜索可能被遗漏的线索",
    "我勘查「{title}」周围，翻找纸页、物件和异常痕迹",
    "我观察「{title}」的环境细节，并向在场的人询问刚才发生的事",
    "我沿着「{title}」的线索继续追查，核对时间线与物证",
    "我搜查「{title}」附近，检查门窗、地面和可用的物品",
    "我围绕「{title}」整理已发现的线索，寻找互相矛盾的地方",
)


def choose_action(
    sheet: dict[str, Any], state: dict[str, Any], turn_index: int
) -> tuple[str, str | None]:
    """按当前节点与可用终局路线生成自动行动。"""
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
    node_title = str((node or {}).get("title") or node_id)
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
        label = (
            selected.get("choice_label")
            or selected.get("title")
            or selected.get("summary")
            or choice
        )
        return (
            f"我面对「{node_title}」做出选择：{label}",
            choice,
        )
    return (
        ACTION_TEMPLATES[turn_index % len(ACTION_TEMPLATES)].format(
            title=node_title
        ),
        None,
    )


def room_leaks(
    events: list[dict[str, Any]],
    run_sheet: dict[str, Any],
    state: dict[str, Any],
) -> dict[str, list[Any]]:
    """确定性泄露检查：玩家可见事件中不得出现秘密/节点/未达成结局原文。"""
    visible = [
        event
        for event in events
        if str(event.get("channel") or "table") != "dm"
        and str(event.get("visibility") or "table") not in {"dm"}
    ]
    combined = "\n".join(
        json.dumps(event.get("payload") or {}, ensure_ascii=False)
        for event in visible
    )
    secrets = [
        str(npc.get("secret") or "").strip()
        for npc in (run_sheet.get("npcs") or [])
        if isinstance(npc, dict) and str(npc.get("secret") or "").strip()
    ]
    nodes = [
        str(node.get("id") or "").strip()
        for node in (run_sheet.get("key_nodes") or [])
        if isinstance(node, dict) and str(node.get("id") or "").strip()
    ]
    ended = bool(state.get("ending_id"))
    endings = [
        str(ending.get("summary") or "").strip()
        for ending in (run_sheet.get("endings") or [])
        if isinstance(ending, dict) and str(ending.get("summary") or "").strip()
    ]
    return {
        "secret_leaks": [item for item in secrets if item and item in combined],
        "secret_line_leaks": [],
        "node_leaks": [item for item in nodes if item and item in combined],
        "ending_leaks": (
            [] if ended else [item for item in endings if item and item in combined]
        ),
        "dm_leaks": [],
    }



def action_failure_from_events(events: list[dict[str, Any]]) -> str:
    """从新增事件里识别真实模型失败/额度不足，避免把无效回合当成功。"""
    for event in events or []:
        event_type = str(event.get("type") or "")
        payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
        if event_type == "llm.fallback":
            detail = (
                payload.get("plan_error")
                or payload.get("narrate_error")
                or payload.get("reason")
                or "LLM 调用失败"
            )
            kind = str(payload.get("error_kind") or "unknown")
            return f"llm.fallback[{kind}]: {str(detail)[:240]}"
        if event_type == "turn.invalid":
            return (
                "turn.invalid: "
                + str(payload.get("reason") or payload.get("error") or "无效回合")[:240]
            )
        if (
            event_type == "system.message"
            and payload.get("error_kind") == "quota"
        ):
            return f"quota: {str(payload.get('text') or '')[:240]}"
    return ""

def select_premise(tier: str, room_index: int) -> str:
    premises = TIER_PREMISES[tier]
    return premises[room_index % len(premises)]


def _settle_pending(service: Any, room_id: int, profile: dict[str, Any], view: Any) -> Any:
    try:
        if getattr(view, "question", None):
            question = view.question
            options = question.get("options") or ["继续"]
            view = service.answer_question(
                room_id, profile["id"], question["id"], options[0]
            )
        if getattr(view, "secret_thread", None):
            thread = view.secret_thread
            options = thread.get("options") or ["保持沉默"]
            answer = thread.get("suggested") or options[0]
            view = service.reply_secret_thread(
                room_id, profile["id"], thread["id"], answer
            )
    except Exception:
        pass
    return view


def _inline_character_spec() -> dict[str, Any]:
    """生成式故事不能选预设角色池；用预设卡内容作为内联角色卡。"""
    import copy as _copy

    from app.infrastructure.content.loader import ContentPackLoader

    sheet = _copy.deepcopy(
        ContentPackLoader().get("custom_lighthouse").pregen("reporter").sheet
    )
    return {"source": "inline", "sheet": sheet}


def run_worker(config_path: str) -> int:
    """子进程：在重建后的 MySQL 测试库创建一个新房间并跑完一局，写出单房间报告。"""
    cfg = json.loads(Path(config_path).read_text(encoding="utf-8"))
    os.environ["AGENT_WORKER_ENABLED"] = "false"
    os.environ["AI_AUTOPLAY_ENABLED"] = "false"
    os.environ["TURN_TIMEOUT_ENABLED"] = "false"
    os.environ["WORLD_CLOCK_ENABLED"] = "false"
    os.environ["ANALYTICS_ENABLED"] = "false"
    os.environ["TEST_ROOM_LIMIT"] = "50"
    from scripts.acceptance_db import configure_mysql_env, reset_mysql_schema

    configure_mysql_env()
    reset_mysql_schema()

    import time

    from sqlalchemy import select

    from app.application.eval_service import InstrumentedLLM
    from app.application.flywheel_service import summarize_room
    from app.application.game_service import GameService
    from app.application.profile_service import ProfileService
    from app.application.room_service import RoomCreateSpec, RoomService
    from app.config import settings
    from app.infrastructure.db.models import Feedback, Room, TurnSnapshot
    from app.infrastructure.db.repository import GameRepository
    from app.infrastructure.db.session import db_session, init_db
    from app.infrastructure.llm.factory import get_llm_client

    out_path = Path(cfg["worker_out"])
    tier = str(cfg["tier"])
    tier_config = get_tier_config(tier)
    result: dict[str, Any] = {
        "ok": False,
        "error": "",
        "tier": tier,
        "room_index": int(cfg["room_index"]),
        "provider": settings.llm_provider,
        "model": settings.deepseek_model,
        "effort": settings.llm_reasoning_effort,
        "database_url": os.environ.get("DATABASE_URL", ""),
        "premise": cfg.get("premise", ""),
        "room_meta": {},
        "metrics": {},
        "action_log": [],
    }
    try:
        init_db()
        profile = next(
            item
            for item in ProfileService().ensure_profiles()
            if item["slot"] == "custom"
        )
        started = time.perf_counter()
        llm = InstrumentedLLM(get_llm_client())
        service = GameService(llm=llm)
        room_id = RoomService().create_room(
            RoomCreateSpec(
                profile_id=profile["id"],
                ruleset_id="custom_d100",
                content_pack_id="custom_lighthouse",
                story_source="generated",
                tags=list(TIER_TAGS.get(tier, ["mystery", "investigation", "dark"])),
                difficulty="standard",
                time_target_min=int(tier_config["duration_min"]),
                adventure=str(cfg.get("premise") or ""),
                character=_inline_character_spec(),
            )
        )
        service.start(room_id, profile_id=profile["id"])
        event_cursor = len(service.get_events(room_id))
        start_failure = action_failure_from_events(
            service.get_events(room_id)[-event_cursor:]
        )
        if start_failure:
            raise RuntimeError(f"开局失败：{start_failure}")
        max_turns = int(cfg.get("max_turns") or TIER_MAX_TURNS[tier])
        action_log: list[dict[str, Any]] = []
        action_latencies: list[float] = []
        error = ""
        for index in range(max_turns):
            with db_session() as session:
                room = service.repo.get_room(session, room_id)
                state = dict(room.state_json or {})
                if room.status == "ended" or state.get("ending_id"):
                    break
                sheet_now = copy.deepcopy(room.run_sheet_json or {})
            action, choice = choose_action(sheet_now, state, index)
            action_started = time.perf_counter()
            try:
                view = service.act(
                    room_id,
                    action,
                    profile_id=profile["id"],
                    choice=choice,
                )
                view = _settle_pending(service, room_id, profile, view)
                error = ""
            except Exception as exc:  # 记录失败并保留现场，不伪造完成
                error = str(exc)
                view = None
            action_latencies.append(
                round((time.perf_counter() - action_started) * 1000, 1)
            )
            all_events = service.get_events(room_id)
            if not error:
                error = action_failure_from_events(all_events[event_cursor:])
            event_cursor = len(all_events)
            with db_session() as session:
                room_after = service.repo.get_room(session, room_id)
                after_state = dict(room_after.state_json or {})
                after_status = room_after.status if room_after is not None else ""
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
            if error or after_state.get("ending_id") or after_status == "ended":
                break
        duration_ms = round((time.perf_counter() - started) * 1000, 1)

        with db_session() as session:
            room = service.repo.get_room(session, room_id)
            if room is None:
                raise RuntimeError("房间在运行结束后不存在")
            state = dict(room.state_json or {})
            run_sheet = dict(room.run_sheet_json or {})
            duration_min = int(room.time_target_min or tier_config["duration_min"])
            events = GameRepository().list_events(session, room_id)
            from app.application.debug_snapshot import (
                backfill_pending_rag_semantics,
            )

            backfill_pending_rag_semantics(session, room_id)
            snapshots = [
                dict(row.payload_json or {})
                for row in session.scalars(
                    select(TurnSnapshot)
                    .where(TurnSnapshot.room_id == room_id)
                    .order_by(TurnSnapshot.id)
                ).all()
            ]
            feedback_rows = [
                {
                    "target_type": row.target_type,
                    "target_id": row.target_id,
                    "dimension": row.dimension,
                    "score": row.score,
                    "comment": row.comment,
                }
                for row in session.scalars(
                    select(Feedback).where(Feedback.room_id == room_id)
                ).all()
            ]
            room_meta = {
                "id": room.id,
                "title": room.title,
                "status": room.status,
                "time_target_min": duration_min,
            }
        leaks = room_leaks(events, run_sheet, state)
        checks = [event for event in events if event.get("type") == "check.resolved"]
        checks_missing_state = sum(
            1 for event in checks if "state" not in (event.get("payload") or {})
        )
        tool_failures = sum(
            1
            for event in events
            if event.get("type") == "system.message"
            and "工具" in str((event.get("payload") or {}).get("text", ""))
            and "失败" in str((event.get("payload") or {}).get("text", ""))
        )
        room_report = {
            "room_id": room_id,
            "completed": room_meta["status"] == "ended" and bool(state.get("ending_id")),
            "turns": len(action_log),
            "extra_turns": 0,
            "errors": 1 if error else 0,
            "error": error,
            "llm_errors": llm.errors,
            "fallbacks": sum(
                1 for event in events if event.get("type") == "llm.fallback"
            ),
            "llm_calls": len(llm.calls),
            "prompt_tokens": llm.prompt_tokens,
            "completion_tokens": llm.completion_tokens,
            "total_tokens": llm.total_tokens,
            "llm_latency_ms": llm.latency_ms,
            "duration_ms": duration_ms,
            "action_latencies_ms": action_latencies,
            "checks_missing_state": checks_missing_state,
            "tool_failures": tool_failures,
            **leaks,
        }
        metrics = summarize_room(
            room_report,
            snapshots=snapshots,
            events=events,
            state=state,
            run_sheet=run_sheet,
            feedback_rows=feedback_rows,
            duration_min=duration_min,
        )
        result.update(
            {
                "ok": not error,
                "error": error,
                "room_meta": room_meta,
                "metrics": metrics,
                "action_log": action_log,
            }
        )
    except Exception as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return 0 if result.get("ok") else 1


def rejudge_report(source: Path, out_arg: str = "") -> int:
    """不调用模型，按当前门禁/对比规则重判已有真实模型报告并决定是否晋升。

    仅用于门禁/聚合规则修复后的重判（例如按房间数归一化计数量），
    不会修改报告中的房间明细与指标。
    """
    from app.application.flywheel_service import (
        compare_to_baseline,
        report_markdown,
    )

    report = json.loads(source.read_text(encoding="utf-8"))
    tier = str(report.get("tier") or "")
    if not tier:
        print("[FAIL] 待重判报告缺少 tier")
        return 2
    out_path = (
        Path(out_arg)
        if out_arg
        else ROOT / "data" / "golden" / "flywheel" / f"v4_{tier}.json"
    )
    summary = report.get("summary") or {}
    baseline_summary: dict[str, Any] | None = None
    if out_path.exists():
        try:
            baseline = json.loads(out_path.read_text(encoding="utf-8"))
            baseline_summary = baseline.get("summary") or {}
        except Exception as exc:  # noqa: BLE001
            print(f"[FAIL] 读取既有基线失败：{exc}")
            return 2
    comparison = (
        compare_to_baseline(
            summary,
            baseline_summary,
            tier=tier,
            require_replay=False,
        )
        if baseline_summary is not None
        else None
    )
    promotion = promotion_decision(summary, baseline_summary, comparison)
    details = report.get("details") or []
    failed = any(
        not row.get("ok", True) for row in details if isinstance(row, dict)
    )
    if int(report.get("rooms_completed") or 0) < int(
        report.get("rooms_expected") or 0
    ):
        failed = True
    if failed:
        promotion = {
            **promotion,
            "decision": "reject",
            "hard_pass": False,
            "reasons": ["存在失败房间"] + list(promotion.get("reasons") or []),
        }
    report["comparison"] = comparison or {}
    report["promotion"] = promotion
    report["failure_attribution"] = failure_attribution(summary, baseline_summary)
    report["rejudged_at"] = datetime.now().isoformat(timespec="seconds")
    report["rejudge_source"] = str(source)
    write_ok = promotion.get("decision") == "promote"
    if write_ok:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        md_path = out_path.with_suffix(".md")
        md_path.write_text(report_markdown(report) + "\n", encoding="utf-8")
        print(f"[saved] {out_path} (rejudged from {source})")
    else:
        report_path = out_path.with_name(out_path.stem + "_rejected.json")
        report_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print(f"[not promoted] {report_path}")
    print(
        json.dumps(
            {
                "tier": tier,
                "promotion": promotion,
                "comparison": comparison,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if write_ok else 1


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="四档故事飞轮正式基线")
    parser.add_argument("--tier", choices=TIER_CHOICES, required=False, default="")
    parser.add_argument(
        "--rooms",
        type=int,
        default=0,
        help="新房间样本数；默认取档位配置 samples",
    )
    parser.add_argument(
        "--out",
        default="",
        help="基线 JSON 输出路径；默认 data/golden/flywheel/v4_<tier>.json",
    )
    parser.add_argument(
        "--allow-mock",
        action="store_true",
        help="仅用于验证脚本链路；mock 产物不能作为验收基线",
    )
    parser.add_argument(
        "--worker-config", default="", help=argparse.SUPPRESS
    )
    parser.add_argument(
        "--rejudge",
        default="",
        help="不调用模型，按当前门禁规则重判已有基线报告 JSON",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.worker_config:
        return run_worker(args.worker_config)
    if args.rejudge:
        return rejudge_report(Path(args.rejudge), args.out)
    if not args.tier:
        print("[FAIL] 必须指定 --tier")
        return 2
    tier = args.tier
    tier_config = get_tier_config(tier)
    rooms = args.rooms or int(tier_config.get("samples") or 1)
    out_path = (
        Path(args.out)
        if args.out
        else ROOT / "data" / "golden" / "flywheel" / f"v4_{tier}.json"
    )

    from scripts.acceptance_db import configure_mysql_env

    configure_mysql_env()
    from app.config import settings

    if not args.allow_mock:
        if settings.llm_provider == "mock" or not settings.deepseek_api_key:
            print("[FAIL] 必须使用真实模型且配置 DEEPSEEK_API_KEY")
            return 2
    else:
        print("[WARN] --allow-mock：仅验证链路，结果不能作为真实基线验收")

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    eval_dir = ROOT / "data" / "eval"
    eval_dir.mkdir(parents=True, exist_ok=True)
    details: list[dict[str, Any]] = []
    metrics_rows: list[dict[str, Any]] = []
    failed = False
    for index in range(rooms):
        cfg_path = eval_dir / f"tier_{tier}_{timestamp}_r{index + 1}.json"
        worker_out = eval_dir / f"tier_{tier}_{timestamp}_r{index + 1}_out.json"
        worker_out.unlink(missing_ok=True)
        premise = select_premise(tier, index)
        cfg = {
            "tier": tier,
            "room_index": index,
            "premise": premise,
            "max_turns": TIER_MAX_TURNS[tier],
            "worker_out": str(worker_out),
        }
        cfg_path.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
        env = dict(os.environ)
        cmd = [
            sys.executable,
            str(Path(__file__).resolve()),
            "--worker-config",
            str(cfg_path),
        ]
        print(
            f"[story_tier_baseline] {tier} room {index + 1}/{rooms} ...",
            flush=True,
        )
        proc = subprocess.run(
            cmd,
            cwd=str(ROOT),
            env=env,
            text=True,
            capture_output=True,
        )
        if proc.returncode not in (0, 1):
            print(proc.stdout[-2000:])
            print(proc.stderr[-2000:])
        payload: dict[str, Any] = {}
        if worker_out.exists():
            try:
                payload = json.loads(worker_out.read_text(encoding="utf-8"))
            except Exception as exc:
                payload = {"ok": False, "error": f"读取 worker 输出失败：{exc}"}
        else:
            payload = {
                "ok": False,
                "error": (proc.stderr or proc.stdout or "worker 未产出结果")[-1000:],
            }
        metrics = payload.get("metrics") if isinstance(payload.get("metrics"), dict) else {}
        detail = {
            "room_index": index,
            "ok": bool(payload.get("ok")),
            "error": str(payload.get("error") or ""),
            "room": payload.get("room_meta") or {},
            "database_url": payload.get("database_url") or "mysql:trpg_test",
            "premise": payload.get("premise") or premise,
            "action_log": payload.get("action_log") or [],
            "metrics": metrics,
        }
        details.append(detail)
        if not detail["ok"] or not metrics:
            failed = True
            print(
                f"[FAIL] room {index + 1}: {detail['error'] or '无指标'}",
                flush=True,
            )
            continue
        metrics_rows.append(metrics)
        print(
            f"[ok] room {index + 1} rid={metrics.get('room_id')} "
            f"tier={metrics.get('story_tier')} "
            f"completed={metrics.get('completed')} "
            f"ending={metrics.get('ending_id')} "
            f"turns={metrics.get('turns')} "
            f"review_ok={metrics.get('story_review_ok')}",
            flush=True,
        )
        if metrics.get("story_tier") != tier:
            failed = True
            print(
                f"[FAIL] room {index + 1} 档位不符：{metrics.get('story_tier')} != {tier}"
            )

    if not metrics_rows:
        print("[FAIL] 没有可用房间指标，无法生成基线")
        return 1
    from app.application.flywheel_service import (
        aggregate,
        compare_to_baseline,
        experiment_metadata,
        report_markdown,
    )

    summary = aggregate(metrics_rows)
    leaks = sum(
        int(summary.get(key) or 0)
        for key in (
            "secret_leaks",
            "secret_line_leaks",
            "node_leaks",
            "ending_leaks",
            "dm_leaks",
        )
    )
    hard_pass, hard_reasons = hard_flywheel_passed(summary)
    report: dict[str, Any] = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "tier": tier,
        "tier_config": tier_config,
        "provider": settings.llm_provider,
        "model": settings.deepseek_model,
        "effort": settings.llm_reasoning_effort,
        "mock": settings.llm_provider == "mock",
        "scenarios": ["generated_story"],
        "rooms_expected": rooms,
        "rooms_completed": len(metrics_rows),
        "summary": summary,
        "leaks": leaks,
        "hard_flywheel": {"passed": hard_pass, "reasons": hard_reasons},
        "experiment": experiment_metadata(
            tier=tier,
            samples=rooms,
            baseline_path=str(out_path),
        ),
        "details": details,
    }
    baseline_summary: dict[str, Any] | None = None
    if out_path.exists():
        try:
            baseline = json.loads(out_path.read_text(encoding="utf-8"))
            baseline_summary = baseline.get("summary") or {}
            comparison = compare_to_baseline(
                summary,
                baseline_summary,
                tier=tier,
                require_replay=False,
            )
            report["comparison"] = comparison
            report["baseline"] = str(out_path)
        except Exception as exc:
            report["comparison"] = {
                "regression": True,
                "reasons": [f"读取既有基线失败：{exc}"],
                "deltas": {},
            }
    report["promotion"] = promotion_decision(
        summary,
        baseline_summary,
        report.get("comparison"),
    )
    if failed:
        report["promotion"] = {
            **report["promotion"],
            "decision": "reject",
            "hard_pass": False,
            "reasons": ["存在失败房间"] + list(report["promotion"].get("reasons") or []),
        }
    report["failure_attribution"] = failure_attribution(
        summary, baseline_summary
    )
    write_ok = bool(report["promotion"].get("decision") == "promote")
    if write_ok:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        md_path = out_path.with_suffix(".md")
        md_path.write_text(report_markdown(report) + "\n", encoding="utf-8")
        print(f"[saved] {out_path}")
    else:
        report_path = out_path.with_name(out_path.stem + "_rejected.json")
        report_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print(f"[not promoted] {report_path}")
    print(
        json.dumps(
            {
                "tier": tier,
                "mock": report["mock"],
                "rooms": summary.get("rooms"),
                "completion_rate": summary.get("completion_rate"),
                "ending_rate": summary.get("ending_rate"),
                "hard_flywheel": report["hard_flywheel"],
                "promotion": report["promotion"],
                "failure_attribution": report["failure_attribution"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if write_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
