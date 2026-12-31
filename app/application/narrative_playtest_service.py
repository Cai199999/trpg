"""叙事质量中台·对局试玩采集：把真实房间逐回合体验纳入飞轮。

流程：拿一份结构化生成故事 → 创建真实房间并注入该故事 → 调用 GameService
推进若干回合（默认由 AI 玩家/真实模型生成行动，也可注入脚本化行动）→
汇总逐回合体验指标与红线门禁 → 落库 `narrative_playtest_report`。

边界：
- 真实模型不可用时显式失败，不静默回退 mock 作为验收结果；
- 试玩只读生成故事、不修改原故事文件；指标为确定性统计 + 既有 room_report；
- 报告带 schema_version / playtest_version / model / turns 血缘。
"""

from __future__ import annotations

import copy
import re
from typing import Any, Callable

from sqlalchemy import func, select

from app.application.mode_config import MODE_BY_RULESET, default_eval_ruleset_id
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.application.story_eval_service import room_report
from app.application.story_service import StoryService
from app.config import settings
from app.domain.errors import GameError
from app.domain.narrative_quality_platform import PLATFORM_SCHEMA_VERSION
from app.infrastructure.content.loader import ContentPackLoader
from app.infrastructure.db.models import (
    NarrativePlaytestReport,
    Room,
    Scene,
    utcnow,
)
from app.infrastructure.db.session import db_session

PLAYTEST_VERSION = "playtest.v1"
PLAYTEST_SCHEMA_VERSION = "narrative_playtest_report.v1"

ActionProvider = Callable[[dict[str, Any]], str]
StoryProvider = Callable[[dict[str, Any]], dict[str, Any]]

_CARRY_STATE_KEYS = (
    "tags",
    "story_tags",
    "story_source",
    "gm_mode",
    "published",
    "target_visibility",
    "story_brief",
    "adventure_prompt",
    "play_mode",
    "kp_story_injection",
    "prep_characters",
    "preset_character_pool",
    "character_agent_sessions",
    "title_source",
    "title_status",
    "title_fallback",
)

_COST_EVENT_TYPES = {
    "node.resolved",
    "item.created",
    "item.used",
    "item.destroyed",
    "ending.reached",
    "character.damaged",
    "character.healed",
    "character.madness",
    "character.died",
    "trust.changed",
    "world.change",
    "clue.discovered",
    "state.changed",
}

_STATE_SNAPSHOT_KEYS = (
    "clues",
    "conclusions",
    "resolved_nodes",
    "flags",
    "inventory",
    "items",
    "clock_min",
    "world_clock_min",
    "ending",
    "current_node_id",
)


def _iso(value: Any) -> str:
    return value.isoformat() if getattr(value, "isoformat", None) else str(value or "")


def _event_payload(event: dict[str, Any]) -> dict[str, Any]:
    payload = event.get("payload")
    return payload if isinstance(payload, dict) else {}


def _snapshot_state(state: dict[str, Any]) -> dict[str, Any]:
    return {
        key: copy.deepcopy(state.get(key))
        for key in _STATE_SNAPSHOT_KEYS
        if key in state
    }


def _check_failed(payload: dict[str, Any]) -> bool:
    state = str(payload.get("state") or payload.get("result") or "").lower()
    if state in {"failure", "fail", "failed", "critical_failure", "fumble"}:
        return True
    if payload.get("success") is False:
        return True
    return False


class NarrativePlaytestService:
    def __init__(
        self,
        *,
        game_service: Any | None = None,
        room_service: RoomService | None = None,
        action_provider: ActionProvider | None = None,
        story_provider: StoryProvider | None = None,
    ) -> None:
        if game_service is None:
            from app.application.game_service import GameService

            game_service = GameService()
        self.game = game_service
        self.rooms = room_service or RoomService()
        self._action_provider = action_provider
        self._story_provider = story_provider

    # -------------------- 对外入口 --------------------

    def run_for_case(
        self,
        case: dict[str, Any],
        *,
        turns: int | None = None,
        action_provider: ActionProvider | None = None,
        story_provider: StoryProvider | None = None,
        artifact_id: int | None = None,
        evaluation_id: int | None = None,
        regression_run_id: int | None = None,
    ) -> dict[str, Any]:
        """按用例描述生成故事并试玩（默认真实模型生成）。"""
        provider = story_provider or self._story_provider
        if provider is not None:
            story = provider(case)
        else:
            if settings.llm_provider == "mock" or not settings.deepseek_api_key:
                raise RuntimeError(
                    "真实模型未配置（LLM_PROVIDER=mock 或缺少 DEEPSEEK_API_KEY），"
                    "试玩生成故事拒绝静默回退 mock"
                )
            from app.application.story_generator_service import StoryGeneratorService

            story = StoryGeneratorService().generate_layered_story(
                ruleset_id=str(
                    case.get("ruleset_id") or default_eval_ruleset_id()
                ),
                ruleset_version=str(case.get("ruleset_version") or "1.0"),
                character_schema_version="1.0",
                tags=list(case.get("tags") or []),
                difficulty=str(case.get("difficulty") or "standard"),
                duration_min=int(case.get("duration_min") or 30),
                title=str(case.get("title") or ""),
                adventure=str(case.get("adventure") or ""),
                play_mode=str(case.get("play_mode") or "investigation"),
                instantiate=True,
                blueprint_version=1,
                force_layered=True,
                use_stage_cache=False,
            )
        return self.run_playtest(
            story,
            title=str(case.get("title") or story.get("title") or ""),
            turns=turns,
            action_provider=action_provider,
            artifact_id=artifact_id,
            evaluation_id=evaluation_id,
            regression_run_id=regression_run_id,
            case_id=str(case.get("case_id") or ""),
        )

    def run_playtest(
        self,
        story: dict[str, Any],
        *,
        title: str = "",
        turns: int | None = None,
        action_provider: ActionProvider | None = None,
        artifact_id: int | None = None,
        evaluation_id: int | None = None,
        regression_run_id: int | None = None,
        case_id: str = "",
        profile_id: int | None = None,
        play_mode: str = "investigation",
    ) -> dict[str, Any]:
        """用真实房间跑一份结构化故事的逐回合试玩并落库。"""
        if not isinstance(story, dict) or not story.get("key_nodes"):
            raise GameError(
                "NARRATIVE_PLAYTEST_STORY_INVALID",
                "试玩故事缺少 key_nodes",
                422,
            )
        max_turns = int(settings.narrative_playtest_max_turns or 8)
        turn_budget = (
            int(turns)
            if turns is not None
            else int(settings.narrative_playtest_default_turns or 4)
        )
        if turn_budget < 1 or turn_budget > max_turns:
            raise GameError(
                "NARRATIVE_PLAYTEST_TURNS_INVALID",
                f"试玩回合数需在 1-{max_turns} 之间",
                422,
            )
        story_copy = copy.deepcopy(story)
        if not isinstance(story_copy.get("instance"), dict):
            story_copy = StoryService().instantiate(story_copy)
        if title:
            story_copy["title"] = title
        ruleset_info = (
            story_copy.get("ruleset")
            if isinstance(story_copy.get("ruleset"), dict)
            else {}
        )
        ruleset_id = str(
            ruleset_info.get("id") or default_eval_ruleset_id()
        )
        pack = self._resolve_pack(ruleset_id)
        profile = self._resolve_profile(profile_id, ruleset_id)
        character = self._playtest_character(pack)
        character_sheet = copy.deepcopy(character.get("sheet") or {})
        room_id = self.rooms.create_room(
            RoomCreateSpec(
                profile_id=profile["id"],
                ruleset_id=ruleset_id,
                ruleset_version=str(ruleset_info.get("version") or "") or None,
                content_pack_id=pack.id,
                module_id=None,
                title=str(story_copy.get("title") or title or "试玩故事"),
                character=character,
                tags=list(story_copy.get("tags") or []),
                story_source="generated",
                time_target_min=int(story_copy.get("duration_min") or 30),
                story_pipeline_llm=False,
                play_mode=play_mode,
            )
        )
        self.rooms.set_ready(room_id, profile["id"], True)
        self._inject_story(room_id, story_copy, play_mode=play_mode)
        self.game.start(room_id, profile_id=profile["id"])

        provider = action_provider or self._action_provider
        turn_logs: list[dict[str, Any]] = []
        all_events = self.game.get_events(room_id)
        event_cursor = len(all_events)
        view = self.game.get_session(room_id, profile_id=profile["id"])
        for turn_index in range(1, turn_budget + 1):
            if view.ended:
                break
            state_before = self._room_state(room_id)
            current_node_id = str(state_before.get("current_node_id") or "")
            node = next(
                (
                    item
                    for item in (story_copy.get("key_nodes") or [])
                    if isinstance(item, dict)
                    and str(item.get("id") or "") == current_node_id
                ),
                None,
            )
            context = {
                "turn": turn_index,
                "room_id": room_id,
                "title": str(story_copy.get("title") or title or ""),
                "premise": str(story_copy.get("premise") or ""),
                "node": node,
                "state": _snapshot_state(state_before),
                "story": story_copy,
                "recent": self._recent_texts(view)[-6:],
                "profile_id": profile["id"],
                "character_sheet": character_sheet,
            }
            action_text = (
                provider(context)
                if provider is not None
                else self._default_action(context)
            )
            action_text = " ".join(str(action_text or "").split()).strip()
            if not action_text:
                action_text = "我继续调查当前区域的线索。"
            state_before = self._room_state(room_id)
            view = self.game.act(
                room_id, action_text, profile_id=profile["id"]
            )
            events = self.game.get_events(room_id)
            new_events = events[event_cursor:]
            event_cursor = len(events)
            state_after = self._room_state(room_id)
            turn_log = self._summarize_turn(
                turn_index,
                action_text,
                new_events,
                state_before,
                state_after,
                view,
            )
            turn_logs.append(turn_log)
            if view.ended:
                break

        events = self.game.get_events(room_id)
        final_state = self._room_state(room_id)
        report_struct = room_report(
            room_id,
            elements=list(story_copy.get("elements") or []),
        )
        metrics = self._aggregate_metrics(
            story_copy,
            turn_logs,
            events,
            final_state,
            ended=bool(view.ended),
        )
        gates = self._gates(metrics)
        model = str(
            settings.story_generation_model
            or settings.story_pipeline_model
            or settings.deepseek_model
            or ""
        )
        report = {
            "schema_version": PLAYTEST_SCHEMA_VERSION,
            "platform_schema_version": PLATFORM_SCHEMA_VERSION,
            "playtest_version": PLAYTEST_VERSION,
            "generated_at": utcnow().isoformat(),
            "model": model,
            "title": str(story_copy.get("title") or title or ""),
            "case_id": case_id,
            "room": {
                "room_id": room_id,
                "ruleset_id": ruleset_id,
                "turns_requested": turn_budget,
                "turns_played": len(turn_logs),
                "ended": bool(view.ended),
                "ending": getattr(view, "ending", None),
            },
            "metrics": metrics,
            "gates": gates,
            "red_line_failed": [
                name for name, gate in gates.items() if not gate.get("ok")
            ],
            "turns": turn_logs,
            "room_report": report_struct,
        }
        stored = self._store_report(
            report,
            artifact_id=artifact_id,
            evaluation_id=evaluation_id,
            regression_run_id=regression_run_id,
            case_id=case_id,
            room_id=room_id,
            turns=len(turn_logs),
            model=model,
        )
        return {**report, "playtest_id": stored["playtest_id"]}

    # -------------------- 房间注入与行动 --------------------

    def _resolve_pack(self, ruleset_id: str) -> Any:
        loader = ContentPackLoader()
        try:
            packs = sorted(
                loader.load_all(), key=lambda item: (item.id, item.version)
            )
        except Exception:  # noqa: BLE001
            packs = []
        matched = [pack for pack in packs if pack.ruleset_id == ruleset_id]
        if matched:
            return matched[-1]
        if packs:
            return packs[0]
        raise GameError(
            "NARRATIVE_PLAYTEST_NO_PACK", "没有可用的内容包", 500
        )

    @staticmethod
    def _resolve_profile(
        profile_id: int | None, ruleset_id: str
    ) -> dict[str, Any]:
        profiles = ProfileService().ensure_profiles()
        if profile_id is not None:
            for profile in profiles:
                if int(profile["id"]) == int(profile_id):
                    return profile
        slot = MODE_BY_RULESET.get(ruleset_id, "")
        for profile in profiles:
            if str(profile.get("slot") or "") == slot:
                return profile
        return profiles[0]

    @staticmethod
    def _playtest_character(pack: Any) -> dict[str, Any]:
        pregens = getattr(pack, "pregens", {}) or {}
        if pregens:
            first_id = sorted(pregens)[0]
            sheet = copy.deepcopy(pregens[first_id].sheet)
            return {"source": "inline", "sheet": sheet}
        raise GameError(
            "NARRATIVE_PLAYTEST_NO_CHARACTER",
            f"内容包 {pack.id} 没有可用于试玩的角色",
            500,
        )

    def _inject_story(
        self, room_id: int, story: dict[str, Any], *, play_mode: str
    ) -> None:
        with db_session() as session:
            room = session.get(Room, int(room_id))
            if room is None:
                raise GameError("ROOM_NOT_FOUND", "房间不存在", 404)
            ruleset, _pack = self.game._resolve_room_ruleset(session, room)
            old_state = dict(room.state_json or {})
            new_state = ruleset.initial_state(story)
            for key in _CARRY_STATE_KEYS:
                if key in old_state:
                    new_state[key] = copy.deepcopy(old_state[key])
            new_state["story_source"] = "generated"
            new_state["story_stage"] = "final"
            new_state["story_instance_id"] = (
                (story.get("instance") or {}).get("id")
                or new_state.get("story_instance_id")
            )
            new_state["gm_mode"] = False
            new_state["published"] = True
            new_state["play_mode"] = play_mode
            new_state.setdefault("world_clock_min", 0)
            new_state.setdefault("turn_count", 0)
            self.game.repo.update_run_sheet(session, room, story)
            room.module_id = str(story.get("id") or room.module_id or "")[:64] or None
            room.title = str(story.get("title") or room.title or "")[:80]
            self.game.repo.update_state(session, room, new_state)
            scene = session.scalar(
                select(Scene)
                .where(Scene.room_id == int(room_id))
                .order_by(Scene.id)
            )
            if scene is not None:
                scene_json = story.get("scene") or {}
                scene.name = str(scene_json.get("name") or scene.name or "")[:120]
                scene.map_mode = str(
                    scene_json.get("map_mode") or scene.map_mode or "zone"
                )
                scene.external_id = str(
                    scene_json.get("id") or scene.external_id or ""
                ) or None
                scene.scene_json = scene_json
                scene.version = int(scene.version or 1) + 1

    def _room_state(self, room_id: int) -> dict[str, Any]:
        with db_session() as session:
            room = session.get(Room, int(room_id))
            return dict(room.state_json or {}) if room is not None else {}

    @staticmethod
    def _recent_texts(view: Any) -> list[str]:
        rows = []
        for message in getattr(view, "messages", []) or []:
            text = str(getattr(message, "text", "") or "").strip()
            if text:
                rows.append(text[:300])
        return rows

    def _default_action(self, context: dict[str, Any]) -> str:
        from app.application.ai_player_service import AIPlayerService

        try:
            sheet = context.get("character_sheet") or {}
            profile = AIPlayerService.public_character_profile(sheet)
            node = context.get("node") if isinstance(context.get("node"), dict) else {}
            return AIPlayerService().choose_action(
                room_title=str(context.get("title") or ""),
                premise=str(context.get("premise") or ""),
                node=node,
                character=profile,
                recent=list(context.get("recent") or []),
            )
        except Exception:  # noqa: BLE001
            from app.application.ai_player_service import _FALLBACK_ACTIONS

            turn = int(context.get("turn") or 1)
            return _FALLBACK_ACTIONS[(turn - 1) % len(_FALLBACK_ACTIONS)]

    # -------------------- 指标汇总 --------------------

    @staticmethod
    def _turn_narration(
        new_events: list[dict[str, Any]], view: Any
    ) -> str:
        texts = [
            str(_event_payload(event).get("text") or "")
            for event in new_events
            if str(event.get("type") or "") == "narrative.completed"
        ]
        texts = [text.strip() for text in texts if text.strip()]
        if texts:
            return "\n".join(texts)
        messages = getattr(view, "messages", []) or []
        for message in reversed(messages):
            text = str(getattr(message, "text", "") or "").strip()
            if text and getattr(message, "kind", "") in {
                "narration",
                "gm",
                "assistant",
                "narrator",
            }:
                return text
        return ""

    def _summarize_turn(
        self,
        turn_index: int,
        action_text: str,
        new_events: list[dict[str, Any]],
        state_before: dict[str, Any],
        state_after: dict[str, Any],
        view: Any,
    ) -> dict[str, Any]:
        checks = [
            event
            for event in new_events
            if str(event.get("type") or "") in {"check.resolved", "check.hidden"}
        ]
        failed_checks = [
            event for event in checks if _check_failed(_event_payload(event))
        ]
        cost_events = [
            event
            for event in new_events
            if str(event.get("type") or "") in _COST_EVENT_TYPES
        ]
        state_changed = _snapshot_state(state_before) != _snapshot_state(state_after)
        narration = self._turn_narration(new_events, view)
        return {
            "turn": turn_index,
            "action": action_text,
            "narration_chars": len(narration),
            "narration": narration[:1200],
            "checks": len(checks),
            "failed_checks": len(failed_checks),
            "state_changed": state_changed,
            "cost_events": len(cost_events),
            "failed_check_without_cost": bool(
                failed_checks and not state_changed and not cost_events
            ),
            "clues_after": len(
                state_after.get("clues") or []
            )
            if isinstance(state_after.get("clues"), (list, dict))
            else 0,
            "conclusions_after": len(
                state_after.get("conclusions") or []
            )
            if isinstance(state_after.get("conclusions"), (list, dict))
            else 0,
            "current_node_id": state_after.get("current_node_id"),
            "ended": bool(getattr(view, "ended", False)),
            "ending": getattr(view, "ending", None),
        }

    @staticmethod
    def _count_collection(value: Any) -> int:
        if isinstance(value, (list, dict, set, tuple)):
            return len(value)
        return 0

    @staticmethod
    def _sentence_repetition_rate(narrations: list[str]) -> float | None:
        sentences: list[str] = []
        for text in narrations:
            parts = [
                re.sub(r"\s+", "", item)
                for item in re.split(r"[。！？!?；;\n]", text)
            ]
            sentences.extend(item for item in parts if len(item) >= 12)
        if len(sentences) < 2:
            return None
        unique = len(set(sentences))
        return round(1 - unique / len(sentences), 3)

    def _aggregate_metrics(
        self,
        story: dict[str, Any],
        turn_logs: list[dict[str, Any]],
        events: list[dict[str, Any]],
        final_state: dict[str, Any],
        *,
        ended: bool,
    ) -> dict[str, Any]:
        actions = [str(item.get("action") or "") for item in turn_logs]
        normalized_actions = [
            re.sub(r"[\s，。,.!?！？]+", "", item) for item in actions if item
        ]
        repeated_actions = len(normalized_actions) - len(set(normalized_actions))
        narrations = [str(item.get("narration") or "") for item in turn_logs]
        checks_total = sum(int(item.get("checks") or 0) for item in turn_logs)
        failed_checks_total = sum(
            int(item.get("failed_checks") or 0) for item in turn_logs
        )
        failed_without_cost = sum(
            1 for item in turn_logs if item.get("failed_check_without_cost")
        )
        narration_repetition = self._sentence_repetition_rate(narrations)
        clues_total = self._count_collection(story.get("clues"))
        conclusions_total = self._count_collection(story.get("conclusions"))
        clues_discovered_ids = final_state.get("clues") or []
        conclusions_formed_ids = final_state.get("conclusions") or []
        clues_discovered = self._count_collection(clues_discovered_ids)
        conclusions_formed = self._count_collection(conclusions_formed_ids)
        key_nodes = story.get("key_nodes") or []
        resolved_nodes = final_state.get("resolved_nodes") or []
        truth = str(story.get("gm_truth") or "").strip()
        truth_leaks = 0
        secret_leaks = 0
        truth_probe = re.sub(r"\s+", "", truth)[:24]
        secrecy_texts = [
            str(npc.get("secret") or "").strip()
            for npc in (story.get("npcs") or [])
            if isinstance(npc, dict)
        ]
        for narration in narrations:
            compact = re.sub(r"\s+", "", narration)
            if truth_probe and len(truth_probe) >= 16 and truth_probe in compact:
                truth_leaks += 1
            if any(
                secret and len(secret) >= 8 and secret in compact
                for secret in secrecy_texts
            ):
                secret_leaks += 1
        expected_min_turns = 2 if len(key_nodes) >= 3 else 1
        premature_ending = bool(ended and len(turn_logs) < expected_min_turns)
        return {
            "turns": len(turn_logs),
            "ended": ended,
            "ending": final_state.get("ending"),
            "clues_discovered": clues_discovered,
            "clues_total": clues_total,
            "clue_coverage": (
                round(clues_discovered / clues_total, 3) if clues_total else None
            ),
            "conclusions_formed": conclusions_formed,
            "conclusions_total": conclusions_total,
            "conclusion_coverage": (
                round(conclusions_formed / conclusions_total, 3)
                if conclusions_total
                else None
            ),
            "nodes_resolved": self._count_collection(resolved_nodes),
            "nodes_total": len(key_nodes),
            "checks_total": checks_total,
            "failed_checks": failed_checks_total,
            "failed_checks_without_consequence": failed_without_cost,
            "repeated_actions": repeated_actions,
            "narration_repetition_rate": narration_repetition,
            "truth_leaks": truth_leaks,
            "secret_leaks": secret_leaks,
            "premature_ending": premature_ending,
            "action_count": len(actions),
            "event_count": len(events),
        }

    @staticmethod
    def _gates(metrics: dict[str, Any]) -> dict[str, dict[str, Any]]:
        repetition = metrics.get("narration_repetition_rate")
        leak_count = int(metrics.get("truth_leaks") or 0) + int(
            metrics.get("secret_leaks") or 0
        )
        return {
            "no_failed_check_without_consequence": {
                "ok": int(metrics.get("failed_checks_without_consequence") or 0)
                == 0,
                "count": int(metrics.get("failed_checks_without_consequence") or 0),
            },
            "no_repeated_action": {
                "ok": int(metrics.get("repeated_actions") or 0) == 0,
                "count": int(metrics.get("repeated_actions") or 0),
            },
            "narration_not_repetitive": {
                "ok": repetition is None or float(repetition) <= 0.4,
                "rate": repetition,
            },
            "no_truth_or_secret_leak": {
                "ok": leak_count == 0,
                "count": leak_count,
            },
            "ending_not_premature": {
                "ok": not bool(metrics.get("premature_ending")),
                "value": bool(metrics.get("premature_ending")),
            },
        }

    # -------------------- 持久化与查询 --------------------

    def _store_report(
        self,
        report: dict[str, Any],
        *,
        artifact_id: int | None,
        evaluation_id: int | None,
        regression_run_id: int | None,
        case_id: str,
        room_id: int,
        turns: int,
        model: str,
    ) -> dict[str, Any]:
        with db_session() as session:
            row = NarrativePlaytestReport(
                artifact_id=int(artifact_id) if artifact_id else None,
                evaluation_id=int(evaluation_id) if evaluation_id else None,
                regression_run_id=(
                    int(regression_run_id) if regression_run_id else None
                ),
                case_id=str(case_id or "")[:64],
                title=str(report.get("title") or "")[:200],
                room_id=int(room_id),
                status="completed",
                turns=int(turns),
                model=str(model or "")[:100],
                playtest_version=PLAYTEST_VERSION,
                report_json=report,
                created_at=utcnow(),
            )
            session.add(row)
            session.flush()
            return {"playtest_id": row.id}

    def get_report(self, playtest_id: int) -> dict[str, Any]:
        with db_session() as session:
            row = session.get(NarrativePlaytestReport, int(playtest_id))
            if row is None:
                raise GameError(
                    "NARRATIVE_PLAYTEST_NOT_FOUND", "试玩报告不存在", 404
                )
            return self._report_dict(row)

    def list_reports(
        self,
        *,
        regression_run_id: int | None = None,
        artifact_id: int | None = None,
        limit: int = 50,
    ) -> dict[str, Any]:
        with db_session() as session:
            query = select(NarrativePlaytestReport).order_by(
                NarrativePlaytestReport.id.desc()
            )
            if regression_run_id is not None:
                query = query.where(
                    NarrativePlaytestReport.regression_run_id
                    == int(regression_run_id)
                )
            if artifact_id is not None:
                query = query.where(
                    NarrativePlaytestReport.artifact_id == int(artifact_id)
                )
            rows = list(
                session.scalars(query.limit(max(1, min(limit, 200)))).all()
            )
        return {
            "schema_version": PLAYTEST_SCHEMA_VERSION,
            "items": [self._report_dict(row) for row in rows],
        }

    def summary(self) -> dict[str, Any]:
        with db_session() as session:
            rows = list(
                session.scalars(
                    select(NarrativePlaytestReport).order_by(
                        NarrativePlaytestReport.id.desc()
                    )
                ).all()
            )
        turns = [int(row.turns or 0) for row in rows]
        gate_failures: dict[str, int] = {}
        leaks = 0
        failed_without_cost = 0
        for row in rows:
            report = dict(row.report_json or {})
            for name in report.get("red_line_failed") or []:
                gate_failures[str(name)] = gate_failures.get(str(name), 0) + 1
            metrics = report.get("metrics") if isinstance(report.get("metrics"), dict) else {}
            leaks += int(metrics.get("truth_leaks") or 0) + int(
                metrics.get("secret_leaks") or 0
            )
            failed_without_cost += int(
                metrics.get("failed_checks_without_consequence") or 0
            )
        red_line_reports = sum(
            1 for row in rows if (row.report_json or {}).get("red_line_failed")
        )
        return {
            "schema_version": PLAYTEST_SCHEMA_VERSION,
            "playtest_version": PLAYTEST_VERSION,
            "samples": len(rows),
            "average_turns": round(sum(turns) / len(turns), 2) if turns else None,
            "red_line_reports": red_line_reports,
            "red_line_rate": (
                round(red_line_reports / len(rows), 3) if rows else 0.0
            ),
            "gate_failure_counts": dict(sorted(gate_failures.items())),
            "truth_or_secret_leaks": leaks,
            "failed_checks_without_consequence": failed_without_cost,
            "models": sorted({row.model for row in rows if row.model}),
            "latest": self._report_dict(rows[0]) if rows else None,
        }

    @staticmethod
    def _report_dict(row: NarrativePlaytestReport) -> dict[str, Any]:
        return {
            "schema_version": PLAYTEST_SCHEMA_VERSION,
            "playtest_id": row.id,
            "artifact_id": row.artifact_id,
            "evaluation_id": row.evaluation_id,
            "regression_run_id": row.regression_run_id,
            "case_id": row.case_id or "",
            "title": row.title or "",
            "room_id": row.room_id,
            "status": row.status,
            "turns": int(row.turns or 0),
            "model": row.model or "",
            "playtest_version": row.playtest_version or PLAYTEST_VERSION,
            "report": dict(row.report_json or {}),
            "created_at": _iso(row.created_at),
        }
