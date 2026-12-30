"""结构化交互埋点与赛后反馈。

设计原则：
1. 与业务事件日志（event）解耦，便于单独关闭、清理和做量化分析。
2. 只存哈希后的档案标识；不写邮箱、暗线原文、DM 私密内容。
3. 暗线回复只记录“是否作答/选项序号/耗时”，不记录内容。
"""

from __future__ import annotations

import hashlib
import secrets
import statistics
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.application.mode_config import MODE_BY_RULESET
from app.config import settings
from app.domain.agent_feedback import (
    decode_agent_feedback_comment,
    encode_agent_feedback_comment,
    normalize_feedback_agent_type,
    normalize_reason_tags,
    summarize_reason_tags,
)
from app.domain.errors import GameError
from app.infrastructure.db.models import Feedback, InteractionEvent, Room

INPUT_TYPES = {
    "free_text",
    "option",
    "quick_action",
    "secret_reply",
    "gm_assist",
    "gm_narration",
    "question_prompt",
    "node_enter",
    "session_start",
    "secret_open",
    "kp_ooc",
}
# 玩家实际输入：用于选项率/自由输入率等体验指标。
PLAYER_INPUT_TYPES = {"free_text", "option", "quick_action"}
# 这些输入默认只保留元数据，不落原文。
PRIVATE_INPUT_TYPES = {"secret_reply", "gm_assist", "gm_narration", "kp_ooc"}
FEEDBACK_TARGETS = {"room", "node", "check", "message"}
FEEDBACK_DIMENSIONS = {
    "overall",
    "coherence",
    "pacing",
    "npc_consistency",
    "agency",
    "fairness",
    "atmosphere",
    "replay",
    "helpful",
}
# Agent 飞轮层级的反馈主体：对局主持/故事生成/旧 kp_agent 兼容别名、
# AI 玩家与角色 Agent；实际落库前会归一旧别名。
AGENT_FEEDBACK_TYPES = {
    "host_agent",
    "story_agent",
    "kp_agent",
    "ai_player_agent",
    "character_agent",
}


def _elapsed_ms(started_at: Any) -> int | None:
    """把 ISO 时间转成距现在的毫秒数；非法值返回 None。"""
    if not started_at:
        return None
    try:
        then = datetime.fromisoformat(str(started_at))
    except (TypeError, ValueError):
        return None
    if then.tzinfo is None:
        then = then.replace(tzinfo=timezone.utc)
    return max(0, int((datetime.now(timezone.utc) - then).total_seconds() * 1000))


def _percentile(values: list[int], fraction: float) -> int:
    if not values:
        return 0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(round((len(ordered) - 1) * fraction))))
    return int(ordered[index])


def _latency_summary(values: list[int]) -> dict[str, Any]:
    if not values:
        return {"count": 0, "avg_ms": 0, "p50_ms": 0, "p95_ms": 0, "max_ms": 0}
    return {
        "count": len(values),
        "avg_ms": round(sum(values) / len(values), 1),
        "p50_ms": _percentile(values, 0.5),
        "p95_ms": _percentile(values, 0.95),
        "max_ms": max(values),
    }


class AnalyticsService:
    """写入与聚合交互埋点；不参与游戏规则判定。"""

    def __init__(self, salt: str | None = None) -> None:
        self.salt = salt or settings.analytics_salt

    @property
    def enabled(self) -> bool:
        return bool(settings.analytics_enabled)

    def profile_hash(self, profile_id: int | None) -> str:
        if profile_id is None:
            return ""
        digest = hashlib.sha256(
            f"{self.salt}:{int(profile_id)}".encode("utf-8")
        ).hexdigest()
        return digest[:16]

    def record_interaction(
        self,
        session: Session,
        room: Room,
        *,
        profile_id: int | None,
        input_type: str,
        action_text: str = "",
        options: list[str] | None = None,
        selected_option: str | None = None,
        selected_index: int | None = None,
        source_id: str | None = None,
        node_id: str | None = None,
        decision_ms: int | None = None,
        client_decision_ms: int | None = None,
        edit_count: int = 0,
        response_ms: float | int | None = None,
        narration_seq: int | None = None,
        check_outcome: str | None = None,
        node_resolved: bool = False,
        resolution_source: str = "",
        fallback: bool = False,
        repeated: bool = False,
        llm_calls: int = 0,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        total_tokens: int = 0,
        assist_seq: int | None = None,
        turn_id: str | None = None,
    ) -> InteractionEvent | None:
        if not self.enabled:
            return None
        normalized = input_type if input_type in INPUT_TYPES else "free_text"
        safe_text = "" if normalized in PRIVATE_INPUT_TYPES else (action_text or "")
        row = InteractionEvent(
            room_id=room.id,
            turn_id=(turn_id or secrets.token_hex(6))[:32],
            mode="host_gm" if room.dm_mode else "ai_gm",
            ruleset_mode=MODE_BY_RULESET.get(room.ruleset_id or "", ""),
            ruleset_id=room.ruleset_id or "",
            content_pack_id=room.content_pack_id or "",
            module_id=room.module_id or "",
            node_id=str(node_id or "")[:64],
            profile_id_hash=self.profile_hash(profile_id),
            input_type=normalized,
            action_text=safe_text,
            options_json=list(options or []),
            selected_option=(selected_option or "")[:255],
            selected_index=selected_index,
            source_id=str(source_id or "")[:64],
            decision_ms=int(decision_ms) if decision_ms is not None else None,
            client_decision_ms=(
                int(client_decision_ms) if client_decision_ms is not None else None
            ),
            edit_count=max(0, int(edit_count or 0)),
            response_ms=(int(round(response_ms)) if response_ms is not None else None),
            narration_seq=narration_seq,
            check_outcome=str(check_outcome or "")[:24],
            node_resolved=bool(node_resolved),
            resolution_source=str(resolution_source or "")[:16],
            auto_resolved=resolution_source == "auto",
            fallback=bool(fallback),
            repeated=bool(repeated),
            llm_calls=max(0, int(llm_calls or 0)),
            prompt_tokens=max(0, int(prompt_tokens or 0)),
            completion_tokens=max(0, int(completion_tokens or 0)),
            total_tokens=max(0, int(total_tokens or 0)),
            assist_seq=assist_seq,
        )
        session.add(row)
        return row

    def attach_llm_usage(
        self,
        session: Session,
        room: Room,
        *,
        source_id: str,
        input_type: str,
        usage: dict[str, Any] | None,
        fallback: bool = False,
    ) -> InteractionEvent | None:
        """把异步暗线 worker 的模型调用回填到对应交互行。

        暗线回复行通常在玩家提交时就已写入；worker 处理完后按
        room_id + source_id + input_type 找到最近一行并累加 token。
        """
        if not self.enabled:
            return None
        normalized = input_type if input_type in INPUT_TYPES else "secret_reply"
        row = session.scalar(
            select(InteractionEvent)
            .where(
                InteractionEvent.room_id == room.id,
                InteractionEvent.source_id == str(source_id or "")[:64],
                InteractionEvent.input_type == normalized,
            )
            .order_by(InteractionEvent.id.desc())
            .limit(1)
        )
        if row is None:
            row = self.record_interaction(
                session,
                room,
                profile_id=None,
                input_type=normalized,
                source_id=source_id,
                fallback=fallback,
            )
            if row is None:
                return None
        payload = usage or {}
        prompt = int(payload.get("prompt_tokens") or 0)
        completion = int(payload.get("completion_tokens") or 0)
        total = int(payload.get("total_tokens") or 0) or (prompt + completion)
        row.llm_calls = int(row.llm_calls or 0) + 1
        row.prompt_tokens = int(row.prompt_tokens or 0) + prompt
        row.completion_tokens = int(row.completion_tokens or 0) + completion
        row.total_tokens = int(row.total_tokens or 0) + total
        if fallback:
            row.fallback = True
        return row

    def submit_feedback(
        self,
        session: Session,
        room: Room,
        *,
        profile_id: int | None,
        target_type: str,
        target_id: str,
        dimension: str,
        score: int,
        comment: str = "",
    ) -> tuple[Feedback, list[dict[str, Any]]]:
        if not self.enabled:
            raise GameError("ANALYTICS_DISABLED", "分析埋点已关闭，暂不能提交反馈", 409)
        if target_type not in FEEDBACK_TARGETS:
            raise GameError("FEEDBACK_TARGET_INVALID", "反馈对象类型不合法", 422)
        if dimension not in FEEDBACK_DIMENSIONS:
            raise GameError("FEEDBACK_DIMENSION_INVALID", "反馈维度不合法", 422)
        if not 1 <= int(score) <= 5:
            raise GameError("FEEDBACK_SCORE_INVALID", "评分必须在 1–5 之间", 422)
        text = (comment or "").strip()
        if len(text) > 2000:
            raise GameError("FEEDBACK_COMMENT_TOO_LONG", "反馈最多 2000 字", 422)
        profile_hash = self.profile_hash(profile_id)
        target_id = str(target_id or "")[:64]
        # 同一玩家对同一对象的同一维度只保留最新评分，避免重复提交拉高均值。
        row = session.scalar(
            select(Feedback).where(
                Feedback.room_id == room.id,
                Feedback.profile_id_hash == profile_hash,
                Feedback.target_type == target_type,
                Feedback.target_id == target_id,
                Feedback.dimension == dimension,
            )
        )
        was_existing_low = row is not None and int(row.score or 0) <= int(
            getattr(settings, "feedback_experience_low_score", 2) or 2
        )
        if row is None:
            row = Feedback(
                room_id=room.id,
                profile_id_hash=profile_hash,
                target_type=target_type,
                target_id=target_id,
                dimension=dimension,
                score=int(score),
                comment=text,
            )
            session.add(row)
        else:
            row.score = int(score)
            row.comment = text
        session.flush()
        from app.application.feedback_experience_service import (
            record_player_feedback_candidates,
        )

        candidates = record_player_feedback_candidates(
            session,
            feedback_id=row.id,
            dimension=dimension,
            score=int(score),
            increment_existing=not was_existing_low,
        )
        return row, candidates

    def submit_agent_feedback(
        self,
        session: Session,
        *,
        profile_id: int,
        room_id: int,
        agent_type: str,
        message_id: str,
        rating: str,
        comment: str = "",
        reason_tags: list[str] | None = None,
    ) -> tuple[Feedback, list[dict[str, Any]]]:
        """记录单条 Agent 输出反馈（赞/踩），供 Agent 飞轮分别归因。

        - target_type=message，dimension=helpful；
        - score: 5=up, 1=down；
        - target_id 编码 agent_type 与消息 id，便于后续拆出
          host_agent / story_agent / ai_player_agent / character_agent 独立飞轮；
          旧 kp_agent 作为 host_agent 兼容别名在写入前归一；
        - 原因标签与备注编码后写入 comment，不改表结构。
        """
        if not self.enabled:
            raise GameError("ANALYTICS_DISABLED", "分析埋点已关闭，暂不能提交反馈", 409)
        agent_type = str(agent_type or "").strip()
        if agent_type not in AGENT_FEEDBACK_TYPES:
            raise GameError("FEEDBACK_AGENT_INVALID", "反馈的 Agent 类型不合法", 422)
        agent_type = normalize_feedback_agent_type(agent_type)
        rating = str(rating or "").strip().lower()
        if rating not in {"up", "down"}:
            raise GameError("FEEDBACK_RATING_INVALID", "反馈只能是 up 或 down", 422)
        message_id = str(message_id or "").strip()[:32]
        if not message_id:
            raise GameError("FEEDBACK_MESSAGE_REQUIRED", "缺少反馈消息 id", 422)
        comment = (comment or "").strip()
        if len(comment) > 2000:
            raise GameError("FEEDBACK_COMMENT_TOO_LONG", "反馈最多 2000 字", 422)
        tags, reason_error = normalize_reason_tags(reason_tags, rating)
        if reason_error == "FEEDBACK_REASON_INVALID":
            raise GameError("FEEDBACK_REASON_INVALID", "反馈原因标签不合法", 422)
        if reason_error == "FEEDBACK_REASON_RATING_MISMATCH":
            raise GameError(
                "FEEDBACK_REASON_RATING_MISMATCH", "反馈原因与赞/踩不匹配", 422
            )
        if reason_error == "FEEDBACK_REASON_TOO_MANY":
            raise GameError("FEEDBACK_REASON_TOO_MANY", "反馈原因标签过多", 422)
        encoded_comment = encode_agent_feedback_comment(tags, comment)
        if len(encoded_comment) > 2000:
            raise GameError("FEEDBACK_COMMENT_TOO_LONG", "反馈最多 2000 字", 422)
        score = 5 if rating == "up" else 1
        profile_hash = self.profile_hash(profile_id)
        target_id = f"agent:{agent_type}:{message_id}"[:64]
        row = session.scalar(
            select(Feedback).where(
                Feedback.room_id == int(room_id or 0),
                Feedback.profile_id_hash == profile_hash,
                Feedback.target_type == "message",
                Feedback.target_id == target_id,
                Feedback.dimension == "helpful",
            )
        )
        was_existing_down = row is not None and int(row.score or 0) == 1
        if row is None:
            row = Feedback(
                room_id=int(room_id or 0),
                profile_id_hash=profile_hash,
                target_type="message",
                target_id=target_id,
                dimension="helpful",
                score=score,
                comment=encoded_comment,
            )
            session.add(row)
        else:
            row.score = score
            row.comment = encoded_comment
        session.flush()
        from app.application.feedback_experience_service import (
            record_agent_feedback_candidates,
        )

        candidates = record_agent_feedback_candidates(
            session,
            feedback_id=row.id,
            agent_type=agent_type,
            rating=rating,
            reason_tags=tags,
            increment_existing=not was_existing_down,
        )
        return row, candidates

    def list_feedback(self, session: Session, room: Room) -> list[dict[str, Any]]:
        rows = session.scalars(
            select(Feedback).where(Feedback.room_id == room.id).order_by(Feedback.id)
        ).all()
        items = []
        for row in rows:
            decoded = decode_agent_feedback_comment(row.comment)
            items.append(
                {
                    "id": row.id,
                    "target_type": row.target_type,
                    "target_id": row.target_id,
                    "dimension": row.dimension,
                    "score": row.score,
                    "comment": row.comment,
                    "note": decoded["note"],
                    "reason_tags": decoded["reason_tags"],
                    "created_at": row.created_at.isoformat() if row.created_at else "",
                }
            )
        return items

    def summarize(self, session: Session, room: Room) -> dict[str, Any]:
        """聚合一局的交互与反馈，供 E2E 报告和房主查看。"""
        rows = session.scalars(
            select(InteractionEvent)
            .where(InteractionEvent.room_id == room.id)
            .order_by(InteractionEvent.id)
        ).all()
        feedback_rows = session.scalars(
            select(Feedback).where(Feedback.room_id == room.id).order_by(Feedback.id)
        ).all()

        input_types: dict[str, int] = {}
        for row in rows:
            input_types[row.input_type] = input_types.get(row.input_type, 0) + 1

        player_inputs = [row for row in rows if row.input_type in PLAYER_INPUT_TYPES]
        option_count = sum(1 for row in player_inputs if row.input_type == "option")
        free_count = sum(1 for row in player_inputs if row.input_type == "free_text")
        # 题目的手输答案也走 free_text，但带 source_id；不能算成自由行动。
        action_rows = [
            row
            for row in rows
            if row.input_type in {"free_text", "quick_action"} and not row.source_id
        ]
        question_rows = [
            row
            for row in rows
            if row.source_id and row.input_type in {"option", "free_text"}
        ]

        decisions = [
            row.decision_ms for row in question_rows if row.decision_ms is not None
        ]
        client_decisions = [
            row.client_decision_ms
            for row in question_rows
            if row.client_decision_ms is not None
        ]
        responses = [row.response_ms for row in rows if row.response_ms is not None]
        checks = [row.check_outcome for row in rows if row.check_outcome]
        edits = [row.edit_count for row in player_inputs]
        llm_rows = [row for row in action_rows if row.llm_calls]
        resolved_actions = [row for row in action_rows if row.node_resolved]
        auto_resolved = [
            row for row in resolved_actions if row.resolution_source == "auto"
        ]
        llm_resolved = [
            row for row in resolved_actions if row.resolution_source == "llm"
        ]
        assist_queries = input_types.get("gm_assist", 0)
        gm_narrations = input_types.get("gm_narration", 0)
        adopted_assists = sum(
            1 for row in rows if row.input_type == "gm_narration" and row.assist_seq
        )

        feedback_by_dimension: dict[str, list[int]] = {}
        for row in feedback_rows:
            feedback_by_dimension.setdefault(row.dimension, []).append(row.score)

        def _rate(part: int, total: int) -> float:
            return round(part / total, 3) if total else 0.0

        prompt_tokens = sum(row.prompt_tokens for row in rows)
        completion_tokens = sum(row.completion_tokens for row in rows)
        estimated_cost = (
            prompt_tokens / 1_000_000 * settings.llm_input_price_per_m_tokens
            + completion_tokens / 1_000_000 * settings.llm_output_price_per_m_tokens
        )

        return {
            "room_id": room.id,
            "mode": "host_gm" if room.dm_mode else "ai_gm",
            "ruleset_mode": MODE_BY_RULESET.get(room.ruleset_id or "", ""),
            "ruleset_id": room.ruleset_id or "",
            "content_pack_id": room.content_pack_id or "",
            "module_id": room.module_id or "",
            "interaction_count": len(rows),
            "input_types": dict(sorted(input_types.items())),
            "node_entries": input_types.get("node_enter", 0),
            "question_prompts": input_types.get("question_prompt", 0),
            "session_starts": input_types.get("session_start", 0),
            "secret_opens": input_types.get("secret_open", 0),
            "player_inputs": len(player_inputs),
            "option_count": option_count,
            "free_input_count": free_count,
            "option_rate": _rate(option_count, len(player_inputs)),
            "free_input_rate": _rate(free_count, len(player_inputs)),
            "decision_latency": _latency_summary(decisions),
            "client_decision_latency": _latency_summary(client_decisions),
            "response_latency": _latency_summary(responses),
            "check_outcomes": {
                state: checks.count(state) for state in sorted(set(checks))
            },
            "node_resolution_rate": _rate(
                sum(1 for row in action_rows if row.node_resolved), len(action_rows)
            ),
            "auto_resolve_rate": _rate(len(auto_resolved), len(resolved_actions)),
            "llm_resolve_rate": _rate(len(llm_resolved), len(resolved_actions)),
            "auto_resolved_actions": len(auto_resolved),
            "llm_resolved_actions": len(llm_resolved),
            "fallback_rate": _rate(
                sum(1 for row in action_rows if row.fallback), len(action_rows)
            ),
            "repeated_rate": _rate(
                sum(1 for row in action_rows if row.repeated), len(action_rows)
            ),
            "avg_edit_count": round(sum(edits) / len(edits), 2) if edits else 0,
            "llm": {
                "calls": sum(row.llm_calls for row in rows),
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": sum(row.total_tokens for row in rows),
                "estimated_cost_usd": round(estimated_cost, 6),
                "cost_note": "按 LLM_INPUT/OUTPUT_PRICE_PER_M_TOKENS 估算，不含缓存折扣",
                "avg_tokens_per_action": (
                    round(sum(row.total_tokens for row in llm_rows) / len(llm_rows), 1)
                    if llm_rows
                    else 0
                ),
                "start_tokens": sum(
                    row.total_tokens
                    for row in rows
                    if row.input_type == "session_start"
                ),
                "secret_tokens": sum(
                    row.total_tokens
                    for row in rows
                    if row.input_type in {"secret_reply", "secret_open"}
                ),
            },
            "gm_assist_queries": assist_queries,
            "gm_narrations": gm_narrations,
            "assist_adoption_rate": _rate(adopted_assists, assist_queries),
            "secret_replies": input_types.get("secret_reply", 0),
            "feedback": {
                "count": len(feedback_rows),
                "dimensions": {
                    dimension: {
                        "count": len(scores),
                        "avg": round(statistics.mean(scores), 2),
                    }
                    for dimension, scores in sorted(feedback_by_dimension.items())
                },
                "comment_count": sum(1 for row in feedback_rows if row.comment.strip()),
                "reason_tags": summarize_reason_tags(
                    row.comment for row in feedback_rows
                ),
            },
        }
