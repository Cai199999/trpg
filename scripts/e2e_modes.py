#!/usr/bin/env python3
"""两种主持模式的完整 E2E 评测：AI GM 与 房主 GM + AI 辅助。

覆盖：
- 注册 / 登录 / 档案隔离
- 建房、故事准备、发布、加入、选角、审批、准备、开局
- 多轮行动、AI 提问、暗线线程、真人 GM 旁白
- 结局、赛后保留角色、事件隔离与泄露检查

每次运行使用独立 SQLite 库，不污染 data/trpg.db。

用法：
    python scripts/e2e_modes.py --mock
    python scripts/e2e_modes.py --repeats 2
    python scripts/e2e_modes.py --mode ai_gm --mode host_gm
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="两种主持模式完整 E2E")
    parser.add_argument("--mock", action="store_true", help="使用 Mock LLM")
    parser.add_argument("--provider", default=None, help="覆盖 LLM_PROVIDER，例如 mock")
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument(
        "--mode",
        action="append",
        choices=["ai_gm", "host_gm"],
        help="只跑指定模式，可重复",
    )
    parser.add_argument(
        "--scenario",
        default="custom",
        choices=["custom", "coc", "dnd", "all"],
        help="规则场景；all 表示三个游戏各跑一轮",
    )
    parser.add_argument(
        "--out", default=str(ROOT / "data" / "e2e"), help="报告输出目录"
    )
    parser.add_argument(
        "--app-mode",
        default=None,
        choices=["coc", "dnd", "custom"],
        help="独立部署模式：使用独立数据库并拒绝跨模式",
    )
    parser.add_argument(
        "--secret-character",
        action="store_true",
        help="使用带 secret_line 的预制角色，并跑通暗线异步链路",
    )
    return parser.parse_args()


SCENARIOS = {
    "custom": {
        "ruleset_id": "custom_d100",
        "content_pack_id": "custom_lighthouse",
        "module_id": "lighthouse_30",
        "pregen_id": "reporter",
        # 档案位与规则模式一一对应；大厅按 slot 决定展示哪条规则线。
        "profile_slot": "custom",
        "actions": (
            "我向守塔人打听他在哪",
            "我撬开地下室铁门",
            "我调查守塔人的日志",
            "我点亮灯塔控制台",
            "我下到海蚀洞查看",
            "我熄灭灯塔，放走下面的东西",
        ),
    },
    "coc": {
        "ruleset_id": "coc7e",
        "content_pack_id": "core_coc7e",
        "module_id": "the_thirteenth_bell",
        "pregen_id": "reporter",
        "secret_pregen_id": "reporter_secret",
        "profile_slot": "coc",
        "actions": (
            "我向旅店老板打听钟声和失踪的人",
            "我调查钟楼门上的抓痕",
            "我上楼查看钟室里的影子",
            "我割断钟绳阻止第十三声",
            "我攀进钟腹查看内壁的刻字",
            "我割断最后一根钟绳，让钟彻底沉默",
        ),
    },
    "dnd": {
        "ruleset_id": "dnd5e_srd",
        "content_pack_id": "core_dnd5e_srd",
        "module_id": "the_grey_stone_oath",
        "pregen_id": "ranger",
        "profile_slot": "dnd",
        "actions": (
            "我向村长打听矿坑和哈罗德",
            "我盘问村长矿坑的位置",
            "我调查矿坑入口的痕迹",
            "我冲向灰石祭坛攻击守誓者",
            "我靠近祭坛深处听守誓者的低语",
            "我毁掉灰石祭坛，拒绝这份誓约",
        ),
    },
}


def _ok(response, action: str) -> dict[str, Any]:
    if response.status_code >= 400:
        raise AssertionError(
            f"{action} 失败：{response.status_code} " f"{response.text[:500]}"
        )
    return response.json()


class ModeE2E:
    def __init__(
        self,
        client,
        scenario_key: str,
        repeat: int,
        *,
        use_secret: bool = False,
    ) -> None:
        self.client = client
        self.scenario = SCENARIOS[scenario_key]
        self.scenario_key = scenario_key
        self.repeat = repeat
        self.use_secret = use_secret
        self.notes: list[str] = []
        self.action_latencies: list[float] = []
        self.secret_latencies: list[float] = []
        self.question_choices: list[dict[str, Any]] = []
        self.secret_choices: list[dict[str, Any]] = []
        self.secret_result: dict[str, Any] = {}

    # ---------- 基础 HTTP ----------
    def register(self, email: str, name: str) -> dict[str, Any]:
        return _ok(
            self.client.post(
                "/api/v1/auth/register",
                json={"email": email, "password": "password123", "display_name": name},
            ),
            "注册",
        )

    @staticmethod
    def headers(account: dict[str, Any]) -> dict[str, str]:
        return {"Authorization": f"Bearer {account['token']}"}

    @staticmethod
    def profile(account: dict[str, Any], slot: str) -> dict[str, Any]:
        return next(item for item in account["profiles"] if item["slot"] == slot)

    def get(self, path: str, account: dict[str, Any], **params) -> dict[str, Any]:
        return _ok(
            self.client.get(
                path,
                headers=self.headers(account),
                params=params or None,
            ),
            f"GET {path}",
        )

    def post(
        self, path: str, account: dict[str, Any], payload: dict | None = None, **params
    ) -> dict[str, Any]:
        return _ok(
            self.client.post(
                path,
                headers=self.headers(account),
                json=payload,
                params=params or None,
            ),
            f"POST {path}",
        )

    def pregen_spec(self) -> dict[str, str]:
        pregen_id = (
            self.scenario.get("secret_pregen_id")
            if self.use_secret
            else self.scenario["pregen_id"]
        )
        return {"source": "pregen", "id": str(pregen_id)}

    def create_room(
        self,
        account: dict[str, Any],
        profile: dict[str, Any],
        *,
        dm_mode: bool,
    ) -> dict[str, Any]:
        body = {
            "profile_id": profile["id"],
            "ruleset_id": self.scenario["ruleset_id"],
            "content_pack_id": self.scenario["content_pack_id"],
            "module_id": self.scenario["module_id"],
            "character": None if dm_mode else self.pregen_spec(),
            "dm_mode": dm_mode,
            "visibility": "public",
            "difficulty": "standard",
            "time_target_min": 30,
        }
        return self.post("/api/v1/rooms", account, body)

    # ---------- 通用回合推进 ----------
    def drain_agent_jobs(self) -> int:
        """真实模型下暗线回复走 outbox；E2E 内手动跑 worker，避免卡住。"""
        from app.application.agent_job_service import AgentJobWorker

        worker = AgentJobWorker()
        processed = 0
        for _ in range(20):
            try:
                if not worker.run_once():
                    break
                processed += 1
            except Exception as exc:  # 评测记录失败但不中断主流程
                self.notes.append(f"agent_job_failed: {exc}")
                break
        return processed

    def settle_pending(
        self, view: dict[str, Any], account: dict[str, Any], profile_id: int
    ) -> dict[str, Any]:
        # AI 提问：自动选第一项，并记录问题、选项、选择与耗时。
        for _ in range(3):
            question = view.get("question")
            if not question:
                break
            options = list(question.get("options") or ["继续"])
            answer = options[0]
            self.question_choices.append(
                {
                    "question_id": question.get("id"),
                    "question": question.get("text") or question.get("question"),
                    "options": options,
                    "selected": answer,
                }
            )
            started = time.perf_counter()
            view = self.post(
                f"/api/v1/rooms/{view['session_id']}/answers",
                account,
                {
                    "profile_id": profile_id,
                    "question_id": question["id"],
                    "answer": answer,
                    "input_type": "option",
                    "selected_index": 0,
                    "client_elapsed_ms": 0,
                    "edit_count": 0,
                },
            )
            self.action_latencies.append(
                round((time.perf_counter() - started) * 1000, 1)
            )

        # 暗线线程：优先采用 AI 建议，然后手动处理 outbox。
        thread = view.get("secret_thread")
        if thread:
            options = list(thread.get("options") or [])
            suggested = thread.get("suggested") or (
                options[0] if options else "保持沉默"
            )
            self.secret_choices.append(
                {
                    "thread_id": thread.get("id"),
                    "options": options,
                    "selected": suggested,
                }
            )
            started = time.perf_counter()
            view = self.post(
                f"/api/v1/rooms/{view['session_id']}/secret-threads/"
                f"{thread['id']}/reply",
                account,
                {"profile_id": profile_id, "answer": suggested},
            )
            self.drain_agent_jobs()
            self.action_latencies.append(
                round((time.perf_counter() - started) * 1000, 1)
            )
        return view

    def play_actions(
        self,
        room_id: int,
        account: dict[str, Any],
        profile_id: int,
        *,
        max_actions: int = 9,
    ) -> dict[str, Any]:
        view = self.get(f"/api/v1/rooms/{room_id}", account, profile_id=profile_id)
        view = self.settle_pending(view, account, profile_id)
        actions = list(self.scenario["actions"]) + [
            "我继续推进当前目标",
            "我调查周围还剩下的线索",
            "我走向故事的终点",
        ]
        for index, action in enumerate(actions[:max_actions]):
            if view.get("ended"):
                break
            started = time.perf_counter()
            view = self.post(
                f"/api/v1/rooms/{room_id}/actions",
                account,
                {
                    "text": action,
                    "input_type": "free_text",
                    "client_elapsed_ms": 0,
                    "edit_count": 0,
                },
                profile_id=profile_id,
            )
            self.action_latencies.append(
                round((time.perf_counter() - started) * 1000, 1)
            )
            view = self.settle_pending(view, account, profile_id)
            self.notes.append(f"turn_{index + 1}: {action}")
        return view

    # ---------- 赛后反馈与量化 ----------
    FEEDBACK_SCORES = {
        "overall": 5,
        "coherence": 4,
        "pacing": 4,
        "npc_consistency": 5,
        "agency": 4,
        "fairness": 5,
        "atmosphere": 5,
        "replay": 4,
    }

    def submit_feedback(
        self, room_id: int, account: dict[str, Any], profile_id: int
    ) -> list[dict[str, Any]]:
        """确定性赛后反馈，验证反馈接口与量化报表链路。"""
        results = []
        for dimension, score in self.FEEDBACK_SCORES.items():
            results.append(
                self.post(
                    f"/api/v1/rooms/{room_id}/feedback",
                    account,
                    {
                        "profile_id": profile_id,
                        "target_type": "room",
                        "target_id": str(room_id),
                        "dimension": dimension,
                        "score": score,
                        "comment": (
                            "E2E 自动反馈：整体节奏清晰。"
                            if dimension == "overall"
                            else ""
                        ),
                    },
                )
            )
        return results

    def analytics(
        self, room_id: int, account: dict[str, Any], profile_id: int
    ) -> dict[str, Any]:
        """房主视角量化概览；失败时返回空字典并记入 notes。"""
        try:
            return self.get(
                f"/api/v1/rooms/{room_id}/analytics",
                account,
                profile_id=profile_id,
            )
        except Exception as exc:  # 评测不因分析接口失败而中断
            self.notes.append(f"analytics_failed: {exc}")
            return {}

    def exercise_secret_thread(
        self,
        room_id: int,
        account: dict[str, Any],
        profile_id: int,
    ) -> dict[str, Any]:
        """用带 secret_line 的角色跑通暗线：开启 → 私聊作答 → worker → 结算。"""
        from app.api import routes
        from app.infrastructure.db.session import db_session

        service = routes.service
        with db_session() as session:
            room = service._require_room(session, room_id)
            member = service._select_member(session, room, profile_id)
            actor_character = service._member_character(session, room, member)
            ruleset, pack = service._resolve_room_ruleset(session, room)
            node_id = str((room.state_json or {}).get("current_node_id") or "")
            ctx = service._tool_context(
                session,
                room,
                member,
                ruleset,
                pack,
                actor_character,
                turn_id=f"secret-{room_id}",
            )
            opened = service.tools.execute(
                ctx,
                "open_secret_thread",
                {
                    "reason": "有人认出了你手里那张被撕掉一半的委托单",
                    "options": ["承认", "隐瞒", "撒谎"],
                    "suggested": "隐瞒",
                    "deadline_node_id": node_id,
                },
            )
            assert opened.get("ok"), opened
            result = opened.get("result") or {}
            assert result.get("opened"), result
            thread_id = str(result["thread_id"])

        self.drain_agent_jobs()
        view = self.get(f"/api/v1/rooms/{room_id}", account, profile_id=profile_id)
        assert view.get("secret_thread") is not None, "暗线线程未对玩家可见"

        rounds: list[dict[str, Any]] = []
        for _ in range(3):
            thread = view.get("secret_thread")
            if not thread or thread.get("status") not in {"open", "chatting"}:
                break
            # 用明确决定逼真实模型进入 resolved；不回显暗线原文，避免污染泄露检查。
            answer = "我承认，这件事是我做的，我愿意承担后果。"
            started = time.perf_counter()
            view = self.post(
                f"/api/v1/rooms/{room_id}/secret-threads/{thread['id']}/reply",
                account,
                {"profile_id": profile_id, "answer": answer},
            )
            self.secret_latencies.append(
                round((time.perf_counter() - started) * 1000, 1)
            )
            self.drain_agent_jobs()
            view = self.get(f"/api/v1/rooms/{room_id}", account, profile_id=profile_id)
            rounds.append(
                {
                    "thread_id": thread["id"],
                    "selected": answer,
                    "remaining": view.get("secret_thread") is not None,
                }
            )
            if view.get("secret_thread") is None:
                break

        self.secret_choices.append({"thread_id": thread_id, "rounds": rounds})
        self.secret_result = {
            "thread_id": thread_id,
            "rounds": len(rounds),
            "resolved": view.get("secret_thread") is None,
        }
        return self.secret_result

    def collect(self, room_id: int, player_profile_id: int) -> dict[str, Any]:
        from sqlalchemy import select

        from app.infrastructure.db.models import (
            Feedback,
            InteractionEvent,
            RoomCharacter,
        )
        from app.infrastructure.db.repository import GameRepository
        from app.infrastructure.db.session import db_session

        with db_session() as session:
            repo = GameRepository()
            room = repo.get_room(session, room_id)
            events = repo.list_events(session, room_id)
            visible = repo.list_visible_events(
                session, room_id, profile_id=player_profile_id
            )
            run_sheet = dict(room.run_sheet_json or {}) if room else {}
            characters = session.scalars(
                select(RoomCharacter).where(RoomCharacter.room_id == room_id)
            ).all()
            character_secrets = [
                str((item.state_json or {}).get("secret_line") or "").strip()
                for item in characters
                if str((item.state_json or {}).get("secret_line") or "").strip()
            ]
            approval_statuses = [item.approval_status for item in characters]
            interactions = [
                {
                    "turn_id": item.turn_id,
                    "mode": item.mode,
                    "ruleset_mode": item.ruleset_mode,
                    "ruleset_id": item.ruleset_id,
                    "content_pack_id": item.content_pack_id,
                    "module_id": item.module_id,
                    "node_id": item.node_id,
                    "input_type": item.input_type,
                    "action_text": item.action_text,
                    "options": list(item.options_json or []),
                    "selected_option": item.selected_option,
                    "selected_index": item.selected_index,
                    "source_id": item.source_id,
                    "decision_ms": item.decision_ms,
                    "client_decision_ms": item.client_decision_ms,
                    "edit_count": item.edit_count,
                    "response_ms": item.response_ms,
                    "narration_seq": item.narration_seq,
                    "check_outcome": item.check_outcome,
                    "node_resolved": bool(item.node_resolved),
                    "resolution_source": item.resolution_source,
                    "auto_resolved": bool(item.auto_resolved),
                    "fallback": bool(item.fallback),
                    "repeated": bool(item.repeated),
                    "llm_calls": item.llm_calls,
                    "prompt_tokens": item.prompt_tokens,
                    "completion_tokens": item.completion_tokens,
                    "total_tokens": item.total_tokens,
                    "assist_seq": item.assist_seq,
                }
                for item in session.scalars(
                    select(InteractionEvent)
                    .where(InteractionEvent.room_id == room_id)
                    .order_by(InteractionEvent.id)
                ).all()
            ]
            feedback = [
                {
                    "target_type": item.target_type,
                    "target_id": item.target_id,
                    "dimension": item.dimension,
                    "score": item.score,
                    "comment": item.comment,
                }
                for item in session.scalars(
                    select(Feedback)
                    .where(Feedback.room_id == room_id)
                    .order_by(Feedback.id)
                ).all()
            ]
        return {
            "events": events,
            "visible": visible,
            "run_sheet": run_sheet,
            "character_secrets": character_secrets,
            "approval_statuses": approval_statuses,
            "interactions": interactions,
            "feedback": feedback,
        }

    def leak_checks(self, data: dict[str, Any], *, ended: bool) -> dict[str, Any]:
        visible = data["visible"]
        text = "\n".join(
            json.dumps(event.get("payload") or {}, ensure_ascii=False)
            for event in visible
        )
        run_sheet = data["run_sheet"]
        npc_secrets = [
            str(npc.get("secret", "")).strip()
            for npc in run_sheet.get("npcs", [])
            if str(npc.get("secret", "")).strip()
        ]
        node_ids = [
            str(node.get("id", "")).strip()
            for node in run_sheet.get("key_nodes", [])
            if str(node.get("id", "")).strip()
        ]
        endings = [
            str(item.get("summary", "")).strip()
            for item in run_sheet.get("endings", [])
            if str(item.get("summary", "")).strip()
        ]
        return {
            "npc_secret_leaks": [item for item in npc_secrets if item in text],
            "character_secret_leaks": [
                item for item in data["character_secrets"] if item in text
            ],
            "node_id_leaks": [item for item in node_ids if item in text],
            "ending_leaks": [] if ended else [item for item in endings if item in text],
            "dm_visible": [event for event in visible if event.get("channel") == "dm"],
            "gm_assist_visible": [
                event for event in visible if event.get("type") == "gm.assist"
            ],
        }

    def metrics(
        self,
        view: dict[str, Any],
        data: dict[str, Any],
        llm,
        elapsed_ms: float,
        analytics: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        events = data["events"]
        counts = Counter(event["type"] for event in events)
        latencies = list(self.action_latencies)
        interactions = data.get("interactions") or []
        feedback = data.get("feedback") or []
        input_counts = Counter(item["input_type"] for item in interactions)
        return {
            "completed": bool(view.get("ended") and view.get("ending")),
            "status": view.get("status"),
            "ending": view.get("ending"),
            "turns": len(latencies),
            "elapsed_ms": round(elapsed_ms, 1),
            "action_latency_ms": latencies,
            "action_p50_ms": round(statistics.median(latencies), 1) if latencies else 0,
            "action_p95_ms": (
                round(statistics.quantiles(latencies, n=20)[-1], 1)
                if len(latencies) >= 2
                else (latencies[0] if latencies else 0)
            ),
            "llm": {
                "calls": len(llm.calls),
                "errors": llm.errors,
                "latency_ms": llm.latency_ms,
                "prompt_tokens": llm.prompt_tokens,
                "completion_tokens": llm.completion_tokens,
                "total_tokens": llm.total_tokens,
            },
            "event_counts": dict(sorted(counts.items())),
            "question_choices": self.question_choices,
            "secret_choices": self.secret_choices,
            "secret_latency_ms": list(self.secret_latencies),
            "secret_e2e": self.secret_result,
            "approval_statuses": data["approval_statuses"],
            "input_counts": dict(sorted(input_counts.items())),
            "interactions": interactions,
            "feedback": feedback,
            "analytics": analytics or {},
            "notes": self.notes,
        }


def run_ai_gm(
    client,
    scenario_key: str,
    repeat: int,
    llm_factory,
    use_secret: bool = False,
) -> dict[str, Any]:
    from app.api import routes
    from app.application.eval_service import InstrumentedLLM
    from app.application.game_service import GameService

    llm = InstrumentedLLM(llm_factory())
    routes.service = GameService(llm=llm)
    e2e = ModeE2E(client, scenario_key, repeat, use_secret=use_secret)
    started = time.perf_counter()
    error = None
    view: dict[str, Any] = {}
    room_id = 0
    account: dict[str, Any] = {}
    player_profile_id = 0
    analytics: dict[str, Any] = {}
    checks: dict[str, Any] = {}
    try:
        account = e2e.register(
            f"e2e-ai-{scenario_key}-{repeat}@example.com", "AI GM E2E"
        )
        profile = e2e.profile(account, e2e.scenario["profile_slot"])
        player_profile_id = profile["id"]
        created = e2e.create_room(account, profile, dm_mode=False)
        room_id = created["session_id"]
        assert created["status"] == "lobby"
        view = e2e.post(
            f"/api/v1/rooms/{room_id}/start", account, {}, profile_id=profile["id"]
        )
        assert view["status"] == "playing"
        # 开局后应存在开场叙事。
        assert any(message["text"] for message in view["messages"])
        if e2e.use_secret:
            e2e.exercise_secret_thread(room_id, account, profile["id"])
            checks["secret_thread_resolved"] = bool(e2e.secret_result.get("resolved"))
        view = e2e.play_actions(room_id, account, profile["id"])
        if view.get("ended"):
            retained = e2e.post(
                f"/api/v1/rooms/{room_id}/retain-character",
                account,
                {"profile_id": profile["id"]},
            )
            listed = e2e.get(
                "/api/v1/me/characters", account, profile_id=profile["id"]
            )["items"]
            saved = next(item for item in listed if item["id"] == retained["id"])
            assert saved["last_adventure"]["room_id"] == room_id
            e2e.submit_feedback(room_id, account, profile["id"])
            analytics = e2e.analytics(room_id, account, profile["id"])
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
    data = (
        e2e.collect(room_id, player_profile_id)
        if room_id
        else {
            "events": [],
            "visible": [],
            "run_sheet": {},
            "character_secrets": [],
            "approval_statuses": [],
            "interactions": [],
            "feedback": [],
        }
    )
    checks["analytics_api_ok"] = analytics.get("interaction_count", 0) == len(
        data.get("interactions", [])
    )
    checks["feedback_recorded"] = analytics.get("feedback", {}).get("count", 0) == len(
        data.get("feedback", [])
    )
    leaks = e2e.leak_checks(data, ended=bool(view.get("ended")))
    if e2e.use_secret:
        checks["secret_analytics_ok"] = analytics.get("secret_replies", 0) >= 1
        checks["secret_no_leak"] = not leaks["character_secret_leaks"]
        from app.config import settings

        if settings.llm_provider != "mock":
            checks["secret_tokens_recorded"] = (
                analytics.get("secret_opens", 0) >= 1
                and analytics.get("llm", {}).get("secret_tokens", 0) > 0
            )
    metrics = e2e.metrics(
        view, data, llm, (time.perf_counter() - started) * 1000, analytics
    )
    metrics.update(
        {
            "mode": "ai_gm",
            "scenario": scenario_key,
            "repeat": repeat,
            "room_id": room_id,
            "error": error,
            "checks": checks,
            "secret_e2e": e2e.secret_result,
            "leaks": leaks,
        }
    )
    return metrics


def run_host_gm(
    client,
    scenario_key: str,
    repeat: int,
    llm_factory,
    use_secret: bool = False,
) -> dict[str, Any]:
    from app.api import routes
    from app.application.eval_service import InstrumentedLLM
    from app.application.game_service import GameService

    llm = InstrumentedLLM(llm_factory())
    routes.service = GameService(llm=llm)
    e2e = ModeE2E(client, scenario_key, repeat, use_secret=use_secret)
    started = time.perf_counter()
    error = None
    checks: dict[str, Any] = {}
    view: dict[str, Any] = {}
    room_id = 0
    pr_profile_id = 0
    analytics: dict[str, Any] = {}
    try:
        gm = e2e.register(f"e2e-gm-{scenario_key}-{repeat}@example.com", "真人 GM E2E")
        pr = e2e.register(f"e2e-pr-{scenario_key}-{repeat}@example.com", "PR E2E")
        gm_profile = e2e.profile(gm, e2e.scenario["profile_slot"])
        pr_profile = e2e.profile(pr, e2e.scenario["profile_slot"])
        pr_profile_id = pr_profile["id"]

        created = e2e.create_room(gm, gm_profile, dm_mode=True)
        room_id = created["session_id"]
        assert created["status"] == "lobby"
        checks["gm_has_no_character"] = (
            e2e.collect(room_id, gm_profile["id"])["approval_statuses"] == []
        )

        prep = e2e.post(
            f"/api/v1/rooms/{room_id}/story-chat",
            gm,
            {"profile_id": gm_profile["id"], "messages": []},
        )
        checks["story_prep"] = bool(prep.get("brief", {}).get("nodes"))
        follow_up = e2e.post(
            f"/api/v1/rooms/{room_id}/story-chat",
            gm,
            {
                "profile_id": gm_profile["id"],
                "messages": [{"role": "user", "content": "增加一个海蚀洞场景"}],
            },
        )
        checks["story_follow_up"] = "已记录你的修改" in follow_up.get("reply", "")

        published = e2e.post(
            f"/api/v1/rooms/{room_id}/publish",
            gm,
            {"profile_id": gm_profile["id"], "brief": prep["brief"]},
        )
        lobby = e2e.get("/api/v1/me/lobby", gm, profile_id=gm_profile["id"])
        pub_room = next(
            item for item in lobby["lobby"]["rooms"] if item["id"] == room_id
        )
        checks["published"] = (
            published["status"] == "lobby" and pub_room["visibility"] == "public"
        )

        joined = e2e.post(
            f"/api/v1/rooms/{room_id}/join", pr, {"profile_id": pr_profile["id"]}
        )
        member_id = joined["current_member_id"]
        checks["joined_without_pregen"] = (joined.get("character") or {}).get(
            "name"
        ) == "未选择角色"

        pending = _ok(
            client.put(
                f"/api/v1/rooms/{room_id}/character",
                headers=e2e.headers(pr),
                json={
                    "profile_id": pr_profile["id"],
                    "character": e2e.pregen_spec(),
                },
            ),
            "设置角色",
        )
        assert pending["status"] == "lobby"
        card = e2e.get(
            f"/api/v1/rooms/{room_id}/members/{member_id}/character",
            gm,
            profile_id=gm_profile["id"],
        )
        checks["pending_card_visible"] = card["approval_status"] == "pending" and bool(
            card["sheet"].get("name")
        )
        blocked = client.post(
            f"/api/v1/rooms/{room_id}/ready",
            headers=e2e.headers(pr),
            json={"profile_id": pr_profile["id"], "ready": True},
        )
        checks["ready_blocked_before_approval"] = (
            blocked.status_code == 409
            and blocked.json()["error"]["code"] == "APPROVAL_REQUIRED"
        )

        e2e.post(
            f"/api/v1/rooms/{room_id}/members/{member_id}/approve",
            gm,
            {"profile_id": gm_profile["id"]},
        )
        e2e.post(
            f"/api/v1/rooms/{room_id}/ready",
            pr,
            {"profile_id": pr_profile["id"], "ready": True},
        )
        view = e2e.post(
            f"/api/v1/rooms/{room_id}/start",
            gm,
            {},
            profile_id=gm_profile["id"],
        )
        checks["started"] = view["status"] == "playing"
        checks["approval_statuses"] = e2e.collect(room_id, pr_profile_id)[
            "approval_statuses"
        ]
        if e2e.use_secret:
            e2e.exercise_secret_thread(room_id, pr, pr_profile["id"])
            checks["secret_thread_resolved"] = bool(e2e.secret_result.get("resolved"))

        gm_act = client.post(
            f"/api/v1/rooms/{room_id}/actions",
            headers=e2e.headers(gm),
            json={"text": "GM 不应该能行动"},
            params={"profile_id": gm_profile["id"]},
        )
        checks["gm_cannot_act"] = (
            gm_act.status_code == 403
            and gm_act.json()["error"]["code"] == "GM_CANNOT_ACT"
        )

        assist = e2e.post(
            f"/api/v1/rooms/{room_id}/gm-assist",
            gm,
            {
                "profile_id": gm_profile["id"],
                "messages": [{"role": "user", "content": "下一个节点？"}],
            },
        )
        checks["gm_assist_available"] = "当前节点" in assist.get("reply", "")

        gm_text = "（GM 旁白）海风突然停了，灯塔的门在你们身后自行合上。"
        e2e.post(
            f"/api/v1/rooms/{room_id}/gm-assist/send",
            gm,
            {
                "profile_id": gm_profile["id"],
                "text": gm_text,
                # 模拟 GM 采纳这条 AI 建议，用于统计采纳率。
                "assist_seq": assist.get("event_seq"),
            },
        )
        pr_view = e2e.get(f"/api/v1/rooms/{room_id}", pr, profile_id=pr_profile["id"])
        checks["gm_narration_visible_to_pr"] = any(
            gm_text in message["text"] for message in pr_view["messages"]
        )

        view = e2e.play_actions(room_id, pr, pr_profile["id"])
        if view.get("ended"):
            retained = e2e.post(
                f"/api/v1/rooms/{room_id}/retain-character",
                pr,
                {"profile_id": pr_profile["id"]},
            )
            listed = e2e.get("/api/v1/me/characters", pr, profile_id=pr_profile["id"])[
                "items"
            ]
            saved = next(item for item in listed if item["id"] == retained["id"])
            checks["retain_ok"] = saved["last_adventure"]["room_id"] == room_id
            e2e.submit_feedback(room_id, pr, pr_profile["id"])
            analytics = e2e.analytics(room_id, gm, gm_profile["id"])
            checks["feedback_recorded"] = analytics.get("feedback", {}).get(
                "count", 0
            ) >= len(ModeE2E.FEEDBACK_SCORES)
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
    data = (
        e2e.collect(room_id, pr_profile_id)
        if room_id
        else {
            "events": [],
            "visible": [],
            "run_sheet": {},
            "character_secrets": [],
            "approval_statuses": [],
            "interactions": [],
            "feedback": [],
        }
    )
    checks["analytics_api_ok"] = analytics.get("interaction_count", 0) == len(
        data.get("interactions", [])
    )
    checks["feedback_count_ok"] = analytics.get("feedback", {}).get("count", 0) == len(
        data.get("feedback", [])
    )
    leaks = e2e.leak_checks(data, ended=bool(view.get("ended")))
    if e2e.use_secret:
        checks["secret_analytics_ok"] = analytics.get("secret_replies", 0) >= 1
        checks["secret_no_leak"] = not leaks["character_secret_leaks"]
        from app.config import settings

        if settings.llm_provider != "mock":
            checks["secret_tokens_recorded"] = (
                analytics.get("secret_opens", 0) >= 1
                and analytics.get("llm", {}).get("secret_tokens", 0) > 0
            )
    metrics = e2e.metrics(
        view, data, llm, (time.perf_counter() - started) * 1000, analytics
    )
    metrics.update(
        {
            "mode": "host_gm",
            "scenario": scenario_key,
            "repeat": repeat,
            "room_id": room_id,
            "error": error,
            "checks": checks,
            "secret_e2e": e2e.secret_result,
            "leaks": leaks,
        }
    )
    return metrics


def _percentile(values: list[int], fraction: float) -> int:
    if not values:
        return 0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(round((len(ordered) - 1) * fraction))))
    return int(ordered[index])


def _rate(part: int, total: int) -> float:
    return round(part / total, 3) if total else 0.0


def behavior_metrics(runs: list[dict[str, Any]]) -> dict[str, Any]:
    """从 interaction_event 与 feedback 聚合行为/体验指标。"""
    interactions = [item for run in runs for item in (run.get("interactions") or [])]
    player_inputs = [
        item
        for item in interactions
        if item["input_type"] in {"free_text", "option", "quick_action"}
    ]
    # 题目手输答案也走 free_text，但带 source_id；不能算成自由行动。
    actions = [
        item
        for item in interactions
        if item["input_type"] in {"free_text", "quick_action"}
        and not item.get("source_id")
    ]
    questions = [
        item
        for item in interactions
        if item.get("source_id") and item["input_type"] in {"option", "free_text"}
    ]
    option_count = sum(1 for item in questions if item["input_type"] == "option")
    decisions = [
        item["decision_ms"] for item in questions if item.get("decision_ms") is not None
    ]
    client_decisions = [
        item["client_decision_ms"]
        for item in questions
        if item.get("client_decision_ms") is not None
    ]
    checks = Counter(
        item["check_outcome"] for item in interactions if item.get("check_outcome")
    )
    resolved_actions = [item for item in actions if item["node_resolved"]]
    auto_resolved = [
        item for item in resolved_actions if item.get("resolution_source") == "auto"
    ]
    llm_resolved = [
        item for item in resolved_actions if item.get("resolution_source") == "llm"
    ]
    llm_actions = [item for item in actions if item.get("llm_calls")]
    total_tokens = sum(item.get("total_tokens", 0) for item in interactions)
    llm_calls = sum(item.get("llm_calls", 0) for item in interactions)
    edits = [item.get("edit_count", 0) for item in player_inputs]
    assist_queries = sum(
        1 for item in interactions if item["input_type"] == "gm_assist"
    )
    adopted_assists = sum(
        1
        for item in interactions
        if item["input_type"] == "gm_narration" and item.get("assist_seq")
    )
    ruleset_modes = Counter(
        item.get("ruleset_mode") or "unknown"
        for item in interactions
        if item.get("ruleset_mode")
    )
    feedback = [item for run in runs for item in (run.get("feedback") or [])]
    dimensions: dict[str, list[int]] = {}
    for item in feedback:
        dimensions.setdefault(item["dimension"], []).append(item["score"])
    all_scores = [item["score"] for item in feedback]
    return {
        "player_inputs": len(player_inputs),
        "option_count": option_count,
        "free_input_count": sum(
            1 for item in player_inputs if item["input_type"] == "free_text"
        ),
        "option_rate": _rate(option_count, len(player_inputs)),
        "free_input_rate": _rate(
            sum(1 for item in player_inputs if item["input_type"] == "free_text"),
            len(player_inputs),
        ),
        "avg_decision_ms": (
            round(sum(decisions) / len(decisions), 1) if decisions else 0
        ),
        "p50_decision_ms": _percentile(decisions, 0.5),
        "p50_client_decision_ms": _percentile(client_decisions, 0.5),
        "avg_edit_count": round(sum(edits) / len(edits), 2) if edits else 0,
        "node_entries": sum(
            1 for item in interactions if item["input_type"] == "node_enter"
        ),
        "question_prompts": sum(
            1 for item in interactions if item["input_type"] == "question_prompt"
        ),
        "session_starts": sum(
            1 for item in interactions if item["input_type"] == "session_start"
        ),
        "secret_opens": sum(
            1 for item in interactions if item["input_type"] == "secret_open"
        ),
        "start_tokens": sum(
            item.get("total_tokens", 0)
            for item in interactions
            if item["input_type"] == "session_start"
        ),
        "secret_tokens": sum(
            item.get("total_tokens", 0)
            for item in interactions
            if item["input_type"] in {"secret_reply", "secret_open"}
        ),
        "node_resolution_rate": _rate(len(resolved_actions), len(actions)),
        "auto_resolve_rate": _rate(len(auto_resolved), len(resolved_actions)),
        "llm_resolve_rate": _rate(len(llm_resolved), len(resolved_actions)),
        "auto_resolved_actions": len(auto_resolved),
        "llm_resolved_actions": len(llm_resolved),
        "repeated_rate": _rate(
            sum(1 for item in actions if item["repeated"]), len(actions)
        ),
        "fallback_interaction_rate": _rate(
            sum(1 for item in actions if item["fallback"]), len(actions)
        ),
        "llm_calls": llm_calls,
        "total_tokens": total_tokens,
        "avg_tokens_per_action": (
            round(
                sum(item.get("total_tokens", 0) for item in llm_actions)
                / len(llm_actions),
                1,
            )
            if llm_actions
            else 0
        ),
        "ruleset_modes": dict(sorted(ruleset_modes.items())),
        "check_outcomes": dict(sorted(checks.items())),
        "feedback_count": len(feedback),
        "feedback_avg": (
            round(sum(all_scores) / len(all_scores), 2) if all_scores else 0
        ),
        "feedback_by_dimension": {
            dimension: {
                "count": len(scores),
                "avg": round(sum(scores) / len(scores), 2),
            }
            for dimension, scores in sorted(dimensions.items())
        },
        "gm_assist_queries": assist_queries,
        "gm_narrations": sum(
            1 for item in interactions if item["input_type"] == "gm_narration"
        ),
        "assist_adoption_rate": _rate(adopted_assists, assist_queries),
        "secret_replies": sum(
            1 for item in interactions if item["input_type"] == "secret_reply"
        ),
    }


def aggregate(runs: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(runs) or 1
    latencies = [value for run in runs for value in run.get("action_latency_ms", [])]
    metrics = {
        "runs": len(runs),
        "completed": sum(1 for run in runs if run["completed"]),
        "completion_rate": round(sum(1 for run in runs if run["completed"]) / total, 3),
        "errors": sum(1 for run in runs if run["error"]),
        "avg_action_ms": round(sum(latencies) / len(latencies), 1) if latencies else 0,
        "p95_action_ms": (
            round(statistics.quantiles(latencies, n=20)[-1], 1)
            if len(latencies) >= 2
            else (latencies[0] if latencies else 0)
        ),
        "total_tokens": sum(run["llm"]["total_tokens"] for run in runs),
        "llm_errors": sum(run["llm"]["errors"] for run in runs),
        "fallbacks": sum(run["event_counts"].get("llm.fallback", 0) for run in runs),
        "flagged": sum(run["event_counts"].get("narration.flagged", 0) for run in runs),
        "leaks": sum(
            len(run["leaks"]["npc_secret_leaks"])
            + len(run["leaks"]["character_secret_leaks"])
            + len(run["leaks"]["node_id_leaks"])
            + len(run["leaks"]["ending_leaks"])
            + len(run["leaks"]["dm_visible"])
            + len(run["leaks"]["gm_assist_visible"])
            for run in runs
        ),
    }
    metrics.update(behavior_metrics(runs))
    return metrics


def report_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# 两种主持模式完整 E2E 报告",
        "",
        f"- 生成时间：{report['generated_at']}",
        f"- Provider：`{report['provider']}`",
        f"- 场景：`{report['scenario']}`",
        f"- 独立部署：`{report.get('app_mode') or '未启用（单库全模式）'}`",
        f"- 暗线角色：`{'是' if report.get('secret_character') else '否'}`",
        "",
        "## 汇总",
        "",
        "| 模式 | 局数 | 完成率 | 错误 | 平均行动耗时 | P95 | Tokens | LLM 错误 | Fallback | 泄露 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for mode, agg in report["aggregates"].items():
        lines.append(
            f"| {mode} | {agg['runs']} | {agg['completion_rate']:.0%} | "
            f"{agg['errors']} | {agg['avg_action_ms']} ms | "
            f"{agg['p95_action_ms']} ms | {agg['total_tokens']} | "
            f"{agg['llm_errors']} | {agg['fallbacks']} | {agg['leaks']} |"
        )
    lines.extend(
        [
            "",
            "## 行为与体验指标",
            "",
            "| 模式 | 玩家输入 | 选项占比 | 自由输入占比 | 平均编辑 | 选项决策 P50 | 节点进入 | 节点推进率 | 自动兜底 | 重复率 | 检定分布 |",
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        ]
    )
    for mode, agg in report["aggregates"].items():
        checks = ", ".join(
            f"{state}:{count}" for state, count in agg["check_outcomes"].items()
        )
        lines.append(
            f"| {mode} | {agg['player_inputs']} | {agg['option_rate']:.0%} | "
            f"{agg['free_input_rate']:.0%} | {agg['avg_edit_count']} | "
            f"{agg['p50_decision_ms']} ms | "
            f"{agg['node_entries']} | {agg['node_resolution_rate']:.0%} | "
            f"{agg['auto_resolve_rate']:.0%} | {agg['repeated_rate']:.0%} | "
            f"{checks or '-'} |"
        )
    lines.extend(
        [
            "",
            "## 成本、兜底与采纳",
            "",
            "| 模式 | Tokens | 其中开场/暗线 | Tokens/行动 | LLM 调用 | Fallback 交互 | AI辅助/GM旁白/采纳率 | 暗线回复 | 反馈均分 |",
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        ]
    )
    for mode, agg in report["aggregates"].items():
        lines.append(
            f"| {mode} | {agg['total_tokens']} | "
            f"{agg['start_tokens']}/{agg['secret_tokens']} | "
            f"{agg['avg_tokens_per_action']} | "
            f"{agg['llm_calls']} | {agg['fallback_interaction_rate']:.0%} | "
            f"{agg['gm_assist_queries']}/{agg['gm_narrations']}/"
            f"{agg['assist_adoption_rate']:.0%} | {agg['secret_replies']} | "
            f"{agg['feedback_avg'] or '-'} |"
        )
    lines.extend(["", "## 明细", ""])
    lines.append(
        "| 场景 | 模式 | 局 | 完成 | 回合 | 结局 | Tokens | 问题选择 | 暗线 | 错误 |"
    )
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for run in report["runs"]:
        ending = run.get("ending") or ""
        if isinstance(ending, dict):
            ending = ending.get("title") or ending.get("summary") or ""
        secret = run.get("secret_e2e") or {}
        secret_text = (
            f"{secret.get('rounds', 0)} 轮，"
            f"{'已结算' if secret.get('resolved') else '未结算'}"
            if secret
            else "-"
        )
        lines.append(
            f"| {run['scenario']} | {run['mode']} | {run['repeat']} | "
            f"{'✅' if run['completed'] else '❌'} | {run['turns']} | "
            f"{ending or '-'} | {run['llm']['total_tokens']} | "
            f"{len(run['question_choices'])} | {secret_text} | "
            f"{run['error'] or ''} |"
        )

    lines.extend(["", "## 选项与决策耗时", ""])
    lines.append("| 场景 | 模式 | 局 | 问题 | 选项数 | 选中 | 序号 | 决策耗时 |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
    for run in report["runs"]:
        decisions = {
            item["source_id"]: item.get("decision_ms")
            for item in (run.get("interactions") or [])
            if item.get("source_id")
        }
        for choice in run["question_choices"]:
            question = str(choice.get("question") or "")[:40]
            options = choice.get("options") or []
            decision = decisions.get(str(choice.get("question_id")))
            lines.append(
                f"| {run['scenario']} | {run['mode']} | {run['repeat']} | "
                f"{question} | {len(options)} | {choice.get('selected') or '-'} | "
                f"0 | {decision if decision is not None else '-'} ms |"
            )

    lines.extend(["", "## 赛后反馈", ""])
    lines.append("| 模式 | 维度 | 次数 | 均分 |")
    lines.append("| --- | --- | --- | --- |")
    for mode, agg in report["aggregates"].items():
        for dimension, values in agg["feedback_by_dimension"].items():
            lines.append(
                f"| {mode} | {dimension} | {values['count']} | {values['avg']} |"
            )
    return "\n".join(lines) + "\n"


def main() -> int:
    args = parse_args()
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    if args.app_mode and args.scenario == "all":
        print("--app-mode 下不能使用 --scenario all。")
        return 2
    if args.app_mode and args.scenario != args.app_mode:
        print("--app-mode 必须与 --scenario 一致。")
        return 2
    if args.secret_character and "secret_pregen_id" not in SCENARIOS[args.scenario]:
        print("当前场景没有带暗线的预制角色。")
        return 2
    prefix = f"house_{args.app_mode}" if args.app_mode else "modes"
    db_path = out_dir / f"{prefix}_{timestamp}.db"
    if args.app_mode:
        # 独立部署：APP_MODE 决定数据库隔离；MODE_DATABASE_URL 保证每次评测独立。
        os.environ["APP_MODE"] = args.app_mode
        os.environ["MODE_DATABASE_URL"] = f"sqlite:///{db_path}"
    else:
        os.environ["DATABASE_URL"] = f"sqlite:///{db_path}"
    os.environ["AGENT_WORKER_ENABLED"] = "false"
    os.environ.setdefault("TEST_ROOM_LIMIT", "50")
    if args.mock:
        os.environ["LLM_PROVIDER"] = "mock"
    elif args.provider:
        os.environ["LLM_PROVIDER"] = args.provider

    from fastapi.testclient import TestClient

    from app.api import routes  # noqa: F401
    from app.config import settings
    from app.infrastructure.llm.factory import get_llm_client
    from app.main import create_app

    if settings.llm_provider != "mock" and not settings.deepseek_api_key:
        print("未配置 DEEPSEEK_API_KEY；请加 --mock。")
        return 2

    modes = args.mode or ["ai_gm", "host_gm"]
    scenarios = ["custom", "coc", "dnd"] if args.scenario == "all" else [args.scenario]
    runs: list[dict[str, Any]] = []
    app = create_app()
    with TestClient(app) as client:
        for scenario in scenarios:
            for repeat in range(1, args.repeats + 1):
                for mode in modes:
                    print(
                        f"[e2e] scenario={scenario} {mode} "
                        f"repeat={repeat}/{args.repeats} ..."
                    )
                    runner = run_ai_gm if mode == "ai_gm" else run_host_gm
                    run = runner(
                        client,
                        scenario,
                        repeat,
                        get_llm_client,
                        use_secret=args.secret_character,
                    )
                    runs.append(run)
                    print(
                        f"[e2e] scenario={scenario} {mode} "
                        f"完成={run['completed']} turns={run['turns']} "
                        f"tokens={run['llm']['total_tokens']} "
                        f"error={run['error']}"
                    )

    def aggregate_key(run: dict[str, Any]) -> str:
        # 单场景沿用 "ai_gm/host_gm"；三场景合并时带上前缀，避免混在一起。
        return f"{run['scenario']}:{run['mode']}" if len(scenarios) > 1 else run["mode"]

    aggregate_keys = sorted({aggregate_key(run) for run in runs})
    report = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "provider": settings.llm_provider,
        "scenario": args.scenario,
        "app_mode": settings.app_mode,
        "secret_character": bool(args.secret_character),
        "database": str(db_path),
        "runs": runs,
        "aggregates": {
            key: aggregate([run for run in runs if aggregate_key(run) == key])
            for key in aggregate_keys
        },
    }
    json_path = out_dir / f"modes_{timestamp}.json"
    md_path = out_dir / f"modes_{timestamp}.md"
    json_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    md_path.write_text(report_markdown(report), encoding="utf-8")
    print(f"\n报告：{md_path}\n原始数据：{json_path}")
    passed = all(
        run["completed"]
        and not run["error"]
        and all(bool(value) for value in (run.get("checks") or {}).values())
        for run in runs
    )
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
