"""异步故事链路任务：主持触发后由 AgentJobWorker 调用。

- 生成在后台事务中执行，不阻塞玩家当前回合；
- 失败显式把链记录标记为 failed 并写 `story.chain.failed` 事件，
  不静默回退 mock；
- 成功由 `GameService.generate_story_chain_job` 激活链节点并写
  `story.chain.ready` 事件。
"""

from __future__ import annotations

import copy
from datetime import datetime, timezone
from typing import Any


def process_story_chain_job(payload: dict[str, Any]) -> dict[str, Any]:
    from app.application.game_service import GameService
    from app.domain.story_chain import finish_chain, get_chain
    from app.infrastructure.db.models import Room
    from app.infrastructure.db.repository import GameRepository
    from app.infrastructure.db.session import db_session

    from app.config import settings

    room_id = int(payload.get("room_id") or 0)
    chain_id = str(payload.get("chain_id") or "")
    action = str(payload.get("action") or "")
    turn_id = str(payload.get("turn_id") or "")
    attempt = max(1, int(payload.get("_attempt") or 1))
    max_attempts = max(1, int(settings.story_chain_job_max_attempts or 2))
    timeout_seconds = max(10, int(settings.story_chain_job_timeout_seconds or 600))
    if not room_id or not chain_id:
        raise ValueError("story_chain_generate 任务缺少 room_id/chain_id")
    # 已取消/已完成的链任务直接跳过；超时链显式失败。
    with db_session() as session:
        room = session.get(Room, room_id, with_for_update=True)
        if room is not None:
            pre_state = copy.deepcopy(room.state_json or {})
            pre_chain = get_chain(pre_state, chain_id)
            if pre_chain is None or str(pre_chain.get("status") or "") not in {
                "generating",
                "failed",
            }:
                return {
                    "chain_id": chain_id,
                    "skipped": True,
                    "status": str((pre_chain or {}).get("status") or "missing"),
                }
            created_at_raw = str(pre_chain.get("created_at") or "")
            if created_at_raw:
                try:
                    created_at = datetime.fromisoformat(created_at_raw)
                    if created_at.tzinfo is None:
                        created_at = created_at.replace(tzinfo=timezone.utc)
                    age = (datetime.now(timezone.utc) - created_at).total_seconds()
                    if age > timeout_seconds:
                        message = (
                            f"故事链路任务超时：{int(age)}s > {timeout_seconds}s"
                        )
                        finish_chain(
                            pre_state,
                            chain_id,
                            status="failed",
                            summary=message,
                            quality_report={
                                "stage": "generation",
                                "passed": False,
                                "error": message,
                            },
                        )
                        GameRepository().append_event(
                            session,
                            room,
                            "story.chain.failed",
                            "dm",
                            "dm",
                            "system",
                            None,
                            {
                                "chain_id": chain_id,
                                "stage": "timeout",
                                "error": message,
                                "turn_id": turn_id,
                            },
                            canon=False,
                        )
                        GameRepository().update_state(session, room, pre_state)
                        return {
                            "chain_id": chain_id,
                            "failed": True,
                            "error": "timeout",
                        }
                except ValueError:
                    pass
    service = GameService()
    try:
        result = service.generate_story_chain_job(
            room_id,
            chain_id,
            action,
            payload.get("profile_id"),
            nested=bool(payload.get("nested")),
            turn_id=turn_id,
        )
        with db_session() as session:
            room = session.get(Room, room_id, with_for_update=True)
            if room is not None:
                done_state = copy.deepcopy(room.state_json or {})
                done_chain = get_chain(done_state, chain_id)
                if done_chain is not None:
                    budget = dict(done_chain.get("budget") or {})
                    budget.pop("reserved_tokens", None)
                    done_chain["budget"] = budget
                    from app.infrastructure.db.repository import GameRepository

                    GameRepository().update_state(session, room, done_state)
        return result
    except Exception as exc:  # noqa: BLE001
        with db_session() as session:
            room = session.get(Room, room_id, with_for_update=True)
            if room is not None:
                state = copy.deepcopy(room.state_json or {})
                if get_chain(state, chain_id):
                    finish_chain(
                        state,
                        chain_id,
                        status="failed",
                        summary=str(exc)[:300],
                        quality_report={
                            "stage": "generation",
                            "passed": False,
                            "error": str(exc)[:300],
                        },
                    )
                    failed_chain = get_chain(state, chain_id) or {}
                    repo = GameRepository()
                    repo.append_event(
                        session,
                        room,
                        "story.chain.failed",
                        "dm",
                        "dm",
                        "system",
                        None,
                        {
                            "chain_id": chain_id,
                            "stage": "generation",
                            "error": str(exc)[:300],
                            "turn_id": turn_id,
                        },
                        canon=False,
                    )
                    try:
                        from app.application.story_chain_eval_platform import (
                            record_evaluation,
                        )

                        record_evaluation(
                            session,
                            room_id=room_id,
                            chain_id=chain_id,
                            report={
                                "schema_version": "story_chain_evaluation.v1",
                                "stage": "generation",
                                "mode": "failed",
                                "play_mode": str(
                                    failed_chain.get("play_mode") or "roleplay"
                                ),
                                "role_visibility_policy": str(
                                    failed_chain.get(
                                        "role_visibility_policy"
                                    )
                                    or ""
                                ),
                                "passed": False,
                                "score": None,
                                "hard_gate_failed": [
                                    "story_chain.generation_failed"
                                ],
                                "issues": [
                                    {
                                        "code": "story_chain.generation_failed",
                                        "detail": str(exc)[:300],
                                    }
                                ],
                                "llm": {},
                            },
                            parent_chain_id=str(
                                failed_chain.get("parent_chain_id") or ""
                            ),
                            depth=int(failed_chain.get("depth") or 0),
                            mode="failed",
                            play_mode=str(
                                failed_chain.get("play_mode") or "roleplay"
                            ),
                            role_visibility_policy=str(
                                failed_chain.get("role_visibility_policy") or ""
                            ),
                            source="runtime_failed",
                        )
                    except Exception:  # noqa: BLE001 - 评测入库失败不阻断失败记录
                        pass
                    budget = dict((get_chain(state, chain_id) or {}).get("budget") or {})
                    budget.pop("reserved_tokens", None)
                    if get_chain(state, chain_id):
                        get_chain(state, chain_id)["budget"] = budget
                    repo.update_state(session, room, state)
        if attempt < max_attempts:
            raise
        return {
            "chain_id": chain_id,
            "failed": True,
            "attempts": attempt,
            "error": str(exc)[:300],
        }
