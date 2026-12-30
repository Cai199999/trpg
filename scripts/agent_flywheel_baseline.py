#!/usr/bin/env python3
"""Agent 独立飞轮基线：KP Agent 与 AI 玩家 Agent 分开建基线、分开比较。

用法：
    # KP Agent：复用四档故事基线的真实房间按 Agent 切分
    .venv/bin/python scripts/agent_flywheel_baseline.py --agent kp_agent \
        --inputs data/golden/flywheel/v4_story_30.json \
                 data/golden/flywheel/v4_story_45.json \
                 data/golden/flywheel/v4_story_60.json \
        --out data/golden/flywheel/agent_kp.json

    # AI 玩家 Agent：新房间 + AI 同伴提议（真实模型）
    .venv/bin/python scripts/agent_flywheel_baseline.py --agent ai_player_agent \
        --rooms 1 --out data/golden/flywheel/agent_ai_player.json

约定：
- 两个 Agent 子飞轮独立输出分数、独立比较/晋升基线，不合并成总分；
- 默认要求真实模型；`--allow-mock` 仅用于验证脚本链路；
- 既有 `--out` 存在时，只有 `promotion=promote` 才更新基线，否则写 `_rejected`。
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.domain.story_flywheel import (  # noqa: E402
    agent_hard_passed,
    agent_promotion_decision,
    compare_agent_to_baseline,
)

AGENT_CHOICES = ("kp_agent", "ai_player_agent")
DEFAULT_KP_INPUTS = (
    ROOT / "data" / "golden" / "flywheel" / "v4_story_30.json",
    ROOT / "data" / "golden" / "flywheel" / "v4_story_45.json",
    ROOT / "data" / "golden" / "flywheel" / "v4_story_60.json",
    ROOT / "data" / "golden" / "flywheel" / "v4_story_long.json",
)
MIN_KP_SAMPLES = 3
LEAK_KEYS = (
    "secret_leaks",
    "secret_line_leaks",
    "node_leaks",
    "ending_leaks",
    "dm_leaks",
)


def _avg(values: list[float]) -> float | None:
    return round(sum(values) / len(values), 3) if values else None


def _leaks_total(metrics: dict[str, Any]) -> int:
    return sum(int(metrics.get(key) or 0) for key in LEAK_KEYS)


def summarize_kp_rooms(rooms: list[dict[str, Any]]) -> dict[str, Any]:
    """从房间级 summarize_room 指标聚合 KP Agent 子飞轮摘要。"""
    recalls: list[float] = []
    visibility: list[float] = []
    reviews: list[float] = []
    scores: list[float] = []
    review_errors = 0
    review_warnings = 0
    leaks = 0
    tool_failures = 0
    errors = 0
    gm_queries = 0
    gm_adopted = 0
    fb_total = fb_up = fb_down = 0
    for room in rooms:
        if not isinstance(room, dict):
            continue
        if isinstance(room.get("required_fact_recall_avg"), (int, float)):
            recalls.append(float(room["required_fact_recall_avg"]))
        if isinstance(room.get("clue_source_visibility_avg"), (int, float)):
            visibility.append(float(room["clue_source_visibility_avg"]))
        reviews.append(1.0 if room.get("story_review_ok", True) else 0.0)
        review_errors += int(room.get("story_review_error_count") or 0)
        review_warnings += int(room.get("story_review_warning_count") or 0)
        leaks += _leaks_total(room)
        tool_failures += int(room.get("tool_failures") or 0)
        errors += int(room.get("errors") or 0) + (
            1 if room.get("completed") is False else 0
        )
        collab = room.get("collaboration") if isinstance(room.get("collaboration"), dict) else {}
        gm_queries += int(collab.get("gm_assist_queries") or 0)
        gm_adopted += int(collab.get("gm_assist_adopted") or 0)
        feedback = collab.get("feedback") if isinstance(collab.get("feedback"), dict) else {}
        bucket = (feedback.get("by_agent") or {}).get("kp_agent") or {}
        fb_total += int(bucket.get("total") or 0)
        fb_up += int(bucket.get("up") or 0)
        fb_down += int(bucket.get("down") or 0)
        agents = room.get("agent_flywheels") if isinstance(room.get("agent_flywheels"), dict) else {}
        kp = agents.get("kp_agent") if isinstance(agents.get("kp_agent"), dict) else {}
        if isinstance(kp.get("score"), (int, float)):
            scores.append(float(kp["score"]))
    return {
        "samples": len(rooms),
        "story_review_ok_rate": _avg(reviews),
        "story_review_error_count": review_errors,
        "story_review_warning_count": review_warnings,
        "required_fact_recall_avg": _avg(recalls),
        "clue_source_visibility_avg": _avg(visibility),
        "gm_assist_adoption_rate": (
            round(gm_adopted / gm_queries, 3) if gm_queries else None
        ),
        "gm_assist_queries": gm_queries,
        "gm_assist_adopted": gm_adopted,
        "feedback": {
            "total": fb_total,
            "up": fb_up,
            "down": fb_down,
            "helpful_rate": round(fb_up / fb_total, 3) if fb_total else None,
        },
        "helpful_rate": round(fb_up / fb_total, 3) if fb_total else None,
        "leaks_total": leaks,
        "tool_failures": tool_failures,
        "errors": errors,
        "score_avg": _avg(scores),
    }


def summarize_ai_player_rooms(rooms: list[dict[str, Any]]) -> dict[str, Any]:
    """从房间级指标聚合 AI 玩家 Agent 子飞轮摘要。"""
    accepted = rejected = pending = expired = 0
    ai_messages = 0
    proposal_messages = 0
    scores: list[float] = []
    leaks = 0
    tool_failures = 0
    errors = 0
    review_errors = 0
    fb_total = fb_up = fb_down = 0
    for room in rooms:
        if not isinstance(room, dict):
            continue
        collab = room.get("collaboration") if isinstance(room.get("collaboration"), dict) else {}
        proposals = (
            collab.get("ai_proposals")
            if isinstance(collab.get("ai_proposals"), dict)
            else {}
        )
        accepted += int(proposals.get("accepted") or 0)
        rejected += int(proposals.get("rejected") or 0)
        pending += int(proposals.get("pending") or 0)
        expired += int(proposals.get("expired") or 0)
        ai_messages += int(collab.get("ai_player_messages") or 0)
        proposal_messages += int(collab.get("ai_proposal_messages") or 0)
        feedback = collab.get("feedback") if isinstance(collab.get("feedback"), dict) else {}
        bucket = (feedback.get("by_agent") or {}).get("ai_player_agent") or {}
        fb_total += int(bucket.get("total") or 0)
        fb_up += int(bucket.get("up") or 0)
        fb_down += int(bucket.get("down") or 0)
        leaks += _leaks_total(room)
        tool_failures += int(room.get("tool_failures") or 0)
        errors += int(room.get("errors") or 0) + (
            1 if room.get("completed") is False else 0
        )
        review_errors += int(room.get("story_review_error_count") or 0)
        agents = room.get("agent_flywheels") if isinstance(room.get("agent_flywheels"), dict) else {}
        ai_agent = (
            agents.get("ai_player_agent")
            if isinstance(agents.get("ai_player_agent"), dict)
            else {}
        )
        if isinstance(ai_agent.get("score"), (int, float)):
            scores.append(float(ai_agent["score"]))
    resolved = accepted + rejected
    total = accepted + rejected + pending + expired
    return {
        "samples": len(rooms),
        "ai_proposals": {
            "proposed": total,
            "accepted": accepted,
            "rejected": rejected,
            "pending": pending,
            "expired": expired,
            "total": total,
            "acceptance_rate": round(accepted / resolved, 3) if resolved else None,
            "resolution_rate": round(resolved / total, 3) if total else None,
        },
        "proposal_total": total,
        "acceptance_rate": round(accepted / resolved, 3) if resolved else None,
        "resolution_rate": round(resolved / total, 3) if total else None,
        "ai_player_messages": ai_messages,
        "ai_proposal_messages": proposal_messages,
        "feedback": {
            "total": fb_total,
            "up": fb_up,
            "down": fb_down,
            "helpful_rate": round(fb_up / fb_total, 3) if fb_total else None,
        },
        "helpful_rate": round(fb_up / fb_total, 3) if fb_total else None,
        "role_consistency_diagnosis": {
            "status": "not_collected",
            "note": "自动基线未采集人工/LLM 角色一致性诊断，待人工抽检补录",
        },
        "leaks_total": leaks,
        "tool_failures": tool_failures,
        "errors": errors,
        "story_review_error_count": review_errors,
        "score_avg": _avg(scores),
    }


def _choose_action(
    sheet: dict[str, Any], state: dict[str, Any], turn_index: int
) -> tuple[str, str | None]:
    from scripts.story_tier_baseline import choose_action

    return choose_action(sheet, state, turn_index)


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
        ContentPackLoader().get("core_coc7e").pregen("william_harper").sheet
    )
    return {"source": "inline", "sheet": sheet}


def run_ai_worker(config_path: str) -> int:
    """子进程：在重建后的 MySQL 测试库运行一局含 AI 同伴提议的房间。"""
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
    from scripts.story_tier_baseline import action_failure_from_events, room_leaks

    out_path = Path(cfg["worker_out"])
    result: dict[str, Any] = {
        "ok": False,
        "error": "",
        "room_index": int(cfg.get("room_index") or 0),
        "provider": settings.llm_provider,
        "model": settings.deepseek_model,
        "effort": settings.llm_reasoning_effort,
        "database_url": os.environ.get("DATABASE_URL", ""),
        "room_meta": {},
        "metrics": {},
        "action_log": [],
    }
    try:
        init_db()
        profile = next(
            item
            for item in ProfileService().ensure_profiles()
            if item["slot"] == "coc"
        )
        started = time.perf_counter()
        llm = InstrumentedLLM(get_llm_client())
        service = GameService(llm=llm)
        room_id = RoomService().create_room(
            RoomCreateSpec(
                profile_id=profile["id"],
                ruleset_id="coc7e",
                content_pack_id="core_coc7e",
                story_source="generated",
                tags=["cosmic_horror", "dark", "investigation"],
                difficulty="standard",
                time_target_min=30,
                adventure=str(
                    cfg.get("premise")
                    or "雨夜古堡连续出现家具移位、湿脚印与午夜钟声，调查者必须在天亮前查明真相"
                ),
                character=_inline_character_spec(),
            )
        )
        ai_id = RoomService().add_ai_member(room_id, profile["id"])
        service.start(room_id, profile_id=profile["id"])
        event_cursor = len(service.get_events(room_id))
        start_failure = action_failure_from_events(
            service.get_events(room_id)[-event_cursor:]
        )
        if start_failure:
            raise RuntimeError(f"开局失败：{start_failure}")
        max_turns = int(cfg.get("max_turns") or 16)
        max_proposals = int(cfg.get("max_proposals") or 6)
        action_log: list[dict[str, Any]] = []
        latencies: list[float] = []
        errors_list: list[str] = []
        proposals_made = 0
        error = ""
        for index in range(max_turns):
            with db_session() as session:
                room = service.repo.get_room(session, room_id)
                state = dict(room.state_json or {})
                if room.status == "ended" or state.get("ending_id"):
                    break
                sheet_now = copy.deepcopy(room.run_sheet_json or {})
            action, choice = _choose_action(sheet_now, state, index)
            action_started = time.perf_counter()
            host_error = ""
            try:
                view = service.act(
                    room_id,
                    action,
                    profile_id=profile["id"],
                    choice=choice,
                )
                view = _settle_pending(service, room_id, profile, view)
            except Exception as exc:
                host_error = str(exc)
                view = None
            latencies.append(round((time.perf_counter() - action_started) * 1000, 1))
            row: dict[str, Any] = {
                "turn": index + 1,
                "host_action": action,
                "choice": choice,
                "host_error": host_error,
                "proposal_id": None,
                "proposal_action": "",
                "proposal_decision": "",
                "proposal_error": "",
            }
            with db_session() as session:
                room = service.repo.get_room(session, room_id)
                after_state = dict(room.state_json or {})
                after_status = room.status
            if host_error:
                error = host_error
            # 每回合尝试让 AI 同伴提出一次建议；偶数回合采纳、奇数回合跳过。
            if (
                not host_error
                and after_status == "playing"
                and not after_state.get("ending_id")
                and proposals_made < max_proposals
            ):
                try:
                    proposal = service.ai_player_action(
                        room_id, profile["id"], member_id=ai_id
                    )
                    if proposal.get("proposal_id"):
                        proposals_made += 1
                        row["proposal_id"] = proposal["proposal_id"]
                        row["proposal_action"] = proposal.get("action") or ""
                        decision = "accept" if index % 2 == 0 else "reject"
                        row["proposal_decision"] = decision
                        try:
                            if decision == "accept":
                                view = service.accept_ai_proposal(
                                    room_id, profile["id"], proposal["proposal_id"]
                                )
                                view = _settle_pending(service, room_id, profile, view)
                            else:
                                service.reject_ai_proposal(
                                    room_id, profile["id"], proposal["proposal_id"]
                                )
                        except Exception as exc:
                            row["proposal_error"] = str(exc)
                            error = str(exc)
                except Exception as exc:
                    row["proposal_error"] = str(exc)
                    error = str(exc)
            all_events = service.get_events(room_id)
            if not error:
                error = action_failure_from_events(all_events[event_cursor:])
            event_cursor = len(all_events)
            with db_session() as session:
                room = service.repo.get_room(session, room_id)
                row["node_id"] = (room.state_json or {}).get("current_node_id")
                row["ending_id"] = (room.state_json or {}).get("ending_id")
            action_log.append(row)
            if error or row["ending_id"] or after_status == "ended":
                break
        duration_ms = round((time.perf_counter() - started) * 1000, 1)

        with db_session() as session:
            room = service.repo.get_room(session, room_id)
            if room is None:
                raise RuntimeError("房间在运行结束后不存在")
            state = dict(room.state_json or {})
            run_sheet = dict(room.run_sheet_json or {})
            duration_min = int(room.time_target_min or 45)
            events = GameRepository().list_events(session, room_id)
            from app.application.debug_snapshot import backfill_pending_rag_semantics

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
            "action_latencies_ms": latencies,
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


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Agent 独立飞轮基线")
    parser.add_argument("--agent", choices=AGENT_CHOICES, required=False, default="")
    parser.add_argument(
        "--inputs",
        nargs="+",
        default=[],
        help="kp_agent：四档基线 JSON 路径列表（复用其中房间指标）",
    )
    parser.add_argument("--rooms", type=int, default=1, help="ai_player_agent 新房间数")
    parser.add_argument(
        "--max-turns", type=int, default=16, help="ai_player_agent 单房间行动上限"
    )
    parser.add_argument(
        "--max-proposals", type=int, default=6, help="ai_player_agent 单房间提议上限"
    )
    parser.add_argument(
        "--out",
        default="",
        help="默认 data/golden/flywheel/agent_kp.json 或 agent_ai_player.json",
    )
    parser.add_argument("--allow-mock", action="store_true")
    parser.add_argument("--worker-config", default="", help=argparse.SUPPRESS)
    return parser.parse_args()


def _load_kp_rooms(inputs: list[str]) -> tuple[list[dict[str, Any]], list[dict[str, Any]], bool]:
    rooms: list[dict[str, Any]] = []
    sources: list[dict[str, Any]] = []
    any_mock = False
    for raw in inputs:
        path = Path(raw)
        if not path.exists():
            raise SystemExit(f"[FAIL] 输入基线不存在：{path}")
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("mock") or data.get("provider") == "mock":
            any_mock = True
        details = data.get("details") or []
        picked: list[int] = []
        for row in details:
            if not isinstance(row, dict):
                continue
            metrics = row.get("metrics") if isinstance(row.get("metrics"), dict) else {}
            if not metrics:
                continue
            rooms.append(metrics)
            picked.append(int(metrics.get("room_id") or 0))
        sources.append(
            {
                "path": str(path),
                "tier": data.get("tier"),
                "provider": data.get("provider"),
                "model": data.get("model"),
                "room_ids": picked,
            }
        )
    return rooms, sources, any_mock


def _write_or_reject(
    out_path: Path,
    report: dict[str, Any],
    *,
    decision_ok: bool,
) -> bool:
    if decision_ok:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print(f"[saved] {out_path}")
        return True
    rejected = out_path.with_name(out_path.stem + "_rejected.json")
    rejected.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"[not promoted] {rejected}")
    return False


def main() -> int:
    args = parse_args()
    if args.worker_config:
        return run_ai_worker(args.worker_config)
    if not args.agent:
        print("[FAIL] 必须指定 --agent kp_agent|ai_player_agent")
        return 2
    from scripts.acceptance_db import configure_mysql_env

    configure_mysql_env()
    from app.config import settings

    if not args.allow_mock and (
        settings.llm_provider == "mock" or not settings.deepseek_api_key
    ):
        print("[FAIL] 必须使用真实模型且配置 DEEPSEEK_API_KEY")
        return 2
    default_name = "agent_kp.json" if args.agent == "kp_agent" else "agent_ai_player.json"
    out_path = (
        Path(args.out)
        if args.out
        else ROOT / "data" / "golden" / "flywheel" / default_name
    )
    if args.agent == "kp_agent":
        inputs = args.inputs or [
            str(path) for path in DEFAULT_KP_INPUTS if path.exists()
        ]
        if not inputs:
            print("[FAIL] kp_agent 需要 --inputs 提供四档基线 JSON")
            return 2
        rooms, sources, any_mock = _load_kp_rooms(inputs)
        if any_mock and not args.allow_mock:
            print("[FAIL] 输入包含 mock 基线，不能作为真实 Agent 基线")
            return 2
        if len(rooms) < MIN_KP_SAMPLES and not args.allow_mock:
            print(
                f"[FAIL] kp_agent 真实基线至少需要 {MIN_KP_SAMPLES} 个房间，当前 {len(rooms)}"
            )
            return 1
        from app.application.flywheel_service import experiment_metadata

        summary = summarize_kp_rooms(rooms)
        report: dict[str, Any] = {
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "agent_type": "kp_agent",
            "mock": any_mock,
            "provider": settings.llm_provider,
            "model": settings.deepseek_model,
            "effort": settings.llm_reasoning_effort,
            "samples": len(rooms),
            "sources": sources,
            "summary": summary,
            "experiment": experiment_metadata(
                tier="kp_agent",
                samples=len(rooms),
                baseline_path=str(out_path),
            ),
        }
        hard_pass, hard_reasons = agent_hard_passed(summary, "kp_agent")
        report["hard_pass"] = {"passed": hard_pass, "reasons": hard_reasons}
        baseline_summary: dict[str, Any] | None = None
        if out_path.exists():
            baseline = json.loads(out_path.read_text(encoding="utf-8"))
            baseline_summary = baseline.get("summary") or {}
            report["comparison"] = compare_agent_to_baseline(
                summary, baseline_summary, "kp_agent"
            )
            report["baseline"] = str(out_path)
        report["promotion"] = agent_promotion_decision(
            summary, baseline_summary, "kp_agent", report.get("comparison")
        )
    else:
        rooms_rows: list[tuple[dict[str, Any], dict[str, Any]]] = []
        details: list[dict[str, Any]] = []
        failed = False
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        eval_dir = ROOT / "data" / "eval"
        eval_dir.mkdir(parents=True, exist_ok=True)
        for index in range(max(1, args.rooms)):
            cfg_path = eval_dir / f"agent_ai_player_{timestamp}_r{index + 1}.json"
            worker_out = eval_dir / f"agent_ai_player_{timestamp}_r{index + 1}_out.json"
            worker_out.unlink(missing_ok=True)
            cfg_path.write_text(
                json.dumps(
                    {
                        "room_index": index,
                        "max_turns": args.max_turns,
                        "max_proposals": args.max_proposals,
                        "worker_out": str(worker_out),
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            env = dict(os.environ)
            print(
                f"[agent_flywheel_baseline] ai_player_agent room {index + 1}/{max(1, args.rooms)} ...",
                flush=True,
            )
            proc = subprocess.run(
                [
                    sys.executable,
                    str(Path(__file__).resolve()),
                    "--worker-config",
                    str(cfg_path),
                ],
                cwd=str(ROOT),
                env=env,
                text=True,
                capture_output=True,
            )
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
                "action_log": payload.get("action_log") or [],
                "metrics": metrics,
            }
            details.append(detail)
            if not detail["ok"] or not metrics:
                failed = True
                print(f"[FAIL] room {index + 1}: {detail['error'] or '无指标'}")
                continue
            rooms_rows.append((detail, metrics))
            print(
                f"[ok] room {index + 1} rid={metrics.get('room_id')} "
                f"completed={metrics.get('completed')} "
                f"ending={metrics.get('ending_id')} "
                f"proposals={((metrics.get('collaboration') or {}).get('ai_proposals') or {}).get('total')}",
                flush=True,
            )
        if not rooms_rows:
            print("[FAIL] 没有可用房间指标，无法生成 Agent 基线")
            return 1
        summary = summarize_ai_player_rooms([row[1] for row in rooms_rows])
        from app.application.flywheel_service import experiment_metadata

        report = {
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "agent_type": "ai_player_agent",
            "mock": settings.llm_provider == "mock",
            "provider": settings.llm_provider,
            "model": settings.deepseek_model,
            "effort": settings.llm_reasoning_effort,
            "rooms_expected": max(1, args.rooms),
            "rooms_completed": len(rooms_rows),
            "summary": summary,
            "experiment": experiment_metadata(
                tier="ai_player_agent",
                samples=len(rooms_rows),
                baseline_path=str(out_path),
            ),
            "details": details,
        }
        hard_pass, hard_reasons = agent_hard_passed(summary, "ai_player_agent")
        report["hard_pass"] = {"passed": hard_pass, "reasons": hard_reasons}
        baseline_summary = None
        if out_path.exists():
            baseline = json.loads(out_path.read_text(encoding="utf-8"))
            baseline_summary = baseline.get("summary") or {}
            report["comparison"] = compare_agent_to_baseline(
                summary, baseline_summary, "ai_player_agent"
            )
            report["baseline"] = str(out_path)
        report["promotion"] = agent_promotion_decision(
            summary, baseline_summary, "ai_player_agent", report.get("comparison")
        )
        if failed:
            report["promotion"] = {
                **report["promotion"],
                "decision": "reject",
                "hard_pass": False,
                "reasons": ["存在失败房间"] + list(report["promotion"].get("reasons") or []),
            }
    decision_ok = report.get("promotion", {}).get(
        "decision"
    ) == "promote" and (args.allow_mock or not report.get("mock", False))
    _write_or_reject(out_path, report, decision_ok=decision_ok)
    print(
        json.dumps(
            {
                "agent": args.agent,
                "mock": report.get("mock"),
                "samples": report.get("samples")
                or report.get("rooms_completed"),
                "summary": report.get("summary"),
                "promotion": report.get("promotion"),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if decision_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
