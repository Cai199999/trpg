"""P1-1 Agent Runtime：显式状态机、checkpoint、重试/取消/超时/恢复/重放与并发锁。"""

from __future__ import annotations

import threading
from datetime import timedelta

import pytest
from sqlalchemy import select

from app.application.agent_runtime_service import AgentRuntimeService
from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.domain.agent_runtime import (
    LOAD_CONTEXT,
    NARRATE,
    PERSIST,
    PLAN,
    TOOL_LOOP,
    VALIDATE,
    RUNTIME_NODES,
    AgentRuntimeAborted,
    AgentRuntimeConcurrencyError,
    AgentRuntimeStateError,
    AgentRuntimeTransitionError,
    cancel_state,
    complete_node,
    fail_node_state,
    initial_state,
    interrupt_state,
    resume_state,
    retry_state,
    short_circuit_state,
    validate_state,
)
from app.infrastructure.db.models import AgentRun, Event, TurnSnapshot, utcnow
from app.infrastructure.db.session import db_session


def _room_id() -> int:
    with db_session() as session:
        room_id = session.scalar(select(AgentRun.room_id).limit(1))
        if room_id is not None:
            return int(room_id)
    profiles = {
        item["slot"]: item for item in ProfileService().ensure_profiles()
    }
    return RoomService().create_room(
        RoomCreateSpec(
            profile_id=profiles["custom"]["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            module_id="lighthouse_30",
            character={"source": "pregen", "id": "reporter"},
        )
    )


# ----------------------------------------------------------------------
# 纯状态机
# ----------------------------------------------------------------------
def test_state_machine_legal_and_illegal_transitions() -> None:
    state = initial_state(
        room_id=1,
        turn_id="turn-a",
        kind="action",
        input_payload={"text": "调查"},
    )
    validate_state(state)
    assert state["schema_version"] == "agent_runtime.v1"
    assert state["state_version"] == 1
    assert state["current_node"] == LOAD_CONTEXT
    assert state["node_states"][LOAD_CONTEXT]["status"] == "running"

    # 不能跳过 plan，也不能完成错误节点。
    with pytest.raises(AgentRuntimeTransitionError) as exc:
        complete_node(state, LOAD_CONTEXT, next_node=VALIDATE)
    assert exc.value.code == "AGENT_RUN_INVALID_TRANSITION"
    with pytest.raises(AgentRuntimeTransitionError):
        complete_node(state, PLAN)

    progressed = complete_node(
        state, LOAD_CONTEXT, artifact={"scene_id": "main"}
    )
    assert progressed["current_node"] == PLAN
    assert progressed["completed_nodes"] == [LOAD_CONTEXT]
    assert progressed["state_version"] == 2
    assert progressed["node_states"][PLAN]["status"] == "running"

    # 重复完成与倒序转移均非法。
    with pytest.raises(AgentRuntimeTransitionError):
        complete_node(progressed, LOAD_CONTEXT)
    with pytest.raises(AgentRuntimeTransitionError):
        complete_node(progressed, TOOL_LOOP)

    # 沿图走完所有节点，状态版本逐次递增到 7。
    current = progressed
    for node in (PLAN, TOOL_LOOP, VALIDATE, NARRATE, PERSIST):
        current = complete_node(current, node, artifact={"node": node})
    assert current["status"] == "completed"
    assert current["outcome"] == "completed"
    assert current["completed_nodes"] == list(RUNTIME_NODES)
    assert current["state_version"] == 7
    validate_state(current)

    # 完成后的状态不能再转移或取消。
    with pytest.raises(AgentRuntimeTransitionError):
        complete_node(current, PERSIST)
    with pytest.raises(AgentRuntimeTransitionError):
        cancel_state(current)

    # schema 不匹配必须被校验拒绝。
    broken = {**state, "schema_version": "agent_runtime.v0"}
    with pytest.raises(AgentRuntimeStateError):
        validate_state(broken)
    with pytest.raises(AgentRuntimeStateError):
        validate_state({**state, "status": "unknown"})
    with pytest.raises(AgentRuntimeStateError):
        validate_state({**state, "current_node": "not_a_node"})


def test_state_machine_failure_retry_resume_cancel_and_short_circuit() -> None:
    state = initial_state(room_id=2, turn_id="turn-b")
    state = complete_node(state, LOAD_CONTEXT, artifact={"ok": True})
    failed = fail_node_state(
        state,
        PLAN,
        message="模型超时",
        error_kind="timeout",
        code="AGENT_RUN_PLAN_FAILED",
        retryable=True,
    )
    assert failed["status"] == "failed"
    assert failed["error"]["node"] == PLAN
    assert failed["node_states"][PLAN]["status"] == "failed"

    retried = retry_state(failed, reason="重试规划")
    assert retried["status"] == "running"
    assert retried["current_node"] == PLAN
    assert retried["node_states"][PLAN]["attempt"] == 2
    assert retried["completed_nodes"] == [LOAD_CONTEXT]
    assert retried["retry_count"] == 1
    assert retried["retries"][-1]["node"] == PLAN
    assert retried["state_version"] == failed["state_version"] + 1

    # running 状态不允许再次 retry，避免绕过节点推进。
    with pytest.raises(AgentRuntimeTransitionError):
        retry_state(retried, from_node=LOAD_CONTEXT, reason="非法重试")

    # 从更早的已完成节点重放：后续节点与产物全部清空。
    replayed = retry_state(failed, from_node=LOAD_CONTEXT, reason="重放")
    assert replayed["current_node"] == LOAD_CONTEXT
    assert replayed["completed_nodes"] == []
    assert replayed["artifacts"] == {}
    assert replayed["node_states"][LOAD_CONTEXT]["attempt"] == 2

    # 中断后可从当前被中断节点恢复；恢复要求 interrupted 状态。
    interrupted = interrupt_state(
        state, reason="进程崩溃", error_kind="stale", code="AGENT_RUN_STALE"
    )
    assert interrupted["status"] == "interrupted"
    assert interrupted["node_states"][PLAN]["status"] == "interrupted"
    resumed = resume_state(interrupted)
    assert resumed["status"] == "running"
    assert resumed["current_node"] == PLAN
    assert resumed["node_states"][PLAN]["attempt"] == 2
    with pytest.raises(AgentRuntimeTransitionError):
        resume_state(failed)

    cancelled = cancel_state(state, reason="玩家取消")
    assert cancelled["status"] == "cancelled"
    assert cancelled["error"]["code"] == "AGENT_RUN_CANCELLED"
    with pytest.raises(AgentRuntimeTransitionError):
        retry_state(cancelled)
    with pytest.raises(AgentRuntimeTransitionError):
        complete_node(cancelled, PLAN)

    short = short_circuit_state(
        initial_state(room_id=2, turn_id="turn-c"),
        LOAD_CONTEXT,
        reason="explicit_refusal",
        artifact={"short_circuit": "explicit_refusal"},
    )
    assert short["status"] == "completed"
    assert short["outcome"] == "short_circuit"
    assert short["terminal_reason"] == "explicit_refusal"
    assert short["completed_nodes"] == [LOAD_CONTEXT]
    assert all(
        short["node_states"][node]["status"] == "skipped"
        for node in RUNTIME_NODES[1:]
    )
    assert short["state_version"] == 2


# ----------------------------------------------------------------------
# 持久化服务
# ----------------------------------------------------------------------
def test_service_persists_full_graph_checkpoints_and_replay() -> None:
    room_id = _room_id()
    service = AgentRuntimeService()
    with db_session() as session:
        run = service.create_run(
            session,
            room_id=room_id,
            turn_id="turn-full",
            input_payload={"text": "我调查灯塔"},
            timeout_seconds=60,
        )
        run_id = int(run.id)
        assert run.state_version == 1
        assert run.checkpoint_seq == 1

    for node in (LOAD_CONTEXT, PLAN, TOOL_LOOP, VALIDATE, NARRATE, PERSIST):
        state = service.complete_node(
            run_id, node, artifact={"node": node}, metrics={"m": node}
        )
        assert state["current_node"] in (*RUNTIME_NODES, PERSIST)

    detail = service.get_run_detail(run_id)
    assert detail is not None
    assert detail["status"] == "completed"
    assert detail["current_node"] == PERSIST
    assert detail["state_version"] == 7
    assert detail["checkpoint_seq"] == 7
    assert detail["summary"]["completed_nodes"] == list(RUNTIME_NODES)
    events = [item["event"] for item in detail["checkpoints"]]
    assert events == ["run.created"] + ["node.completed"] * 6
    assert [item["seq"] for item in detail["checkpoints"]] == list(range(1, 8))

    replay = service.replay_run(run_id)
    assert replay is not None
    assert replay["replay_ok"] is True
    assert replay["replay_errors"] == []
    assert replay["node_sequence"] == list(RUNTIME_NODES)
    assert replay["replayed_state"]["status"] == "completed"
    assert replay["run"]["id"] == run_id

    listed = service.list_runs(room_id=room_id, status="completed", limit=10)
    assert any(item["id"] == run_id for item in listed)


def test_service_failure_retry_short_circuit_and_stale_recovery() -> None:
    room_id = _room_id()
    service = AgentRuntimeService()
    with db_session() as session:
        failed_run = service.create_run(
            session, room_id=room_id, turn_id="turn-fail"
        )
        failed_id = int(failed_run.id)
    service.complete_node(failed_id, LOAD_CONTEXT)
    service.complete_node(failed_id, PLAN)
    failed_state = service.fail_node(
        failed_id,
        TOOL_LOOP,
        message="工具执行失败",
        error_kind="tool_error",
        code="AGENT_RUN_TOOL_FAILED",
    )
    assert failed_state["status"] == "failed"
    assert failed_state["error"]["node"] == TOOL_LOOP

    retried = service.retry_run(failed_id, reason="重新执行工具")
    assert retried is not None
    assert retried["current_node"] == TOOL_LOOP
    assert retried["summary"]["completed_nodes"] == [LOAD_CONTEXT, PLAN]
    assert retried["summary"]["retry_count"] == 1
    state = service.complete_node(failed_id, TOOL_LOOP)
    assert state["current_node"] == VALIDATE
    replay = service.replay_run(failed_id)
    assert replay is not None and replay["replay_ok"] is True
    assert "node.failed" in [item["event"] for item in replay["checkpoints"]]
    assert "run.retried" in [item["event"] for item in replay["checkpoints"]]

    # 短路运行：只记录 load_context，后续节点 skipped。
    with db_session() as session:
        short_run = service.create_run(
            session, room_id=room_id, turn_id="turn-short"
        )
        short_id = int(short_run.id)
    short_state = service.short_circuit(
        short_id,
        LOAD_CONTEXT,
        reason="repeated_action",
        artifact={"short_circuit": "repeated_action"},
    )
    assert short_state["status"] == "completed"
    assert short_state["outcome"] == "short_circuit"
    short_replay = service.replay_run(short_id)
    assert short_replay is not None
    assert short_replay["replay_ok"] is True
    assert short_replay["node_sequence"] == [LOAD_CONTEXT]
    # 短路后的 run 不能再 complete。
    with pytest.raises(AgentRuntimeTransitionError):
        service.complete_node(short_id, PLAN)

    # 租约过期回收：running -> interrupted，可 resume 后继续推进。
    with db_session() as session:
        stale_run = service.create_run(
            session, room_id=room_id, turn_id="turn-stale", timeout_seconds=600
        )
        stale_id = int(stale_run.id)
        stale_run.locked_at = utcnow() - timedelta(seconds=120)
        stale_run.updated_at = utcnow() - timedelta(seconds=120)
        stale_run.started_at = utcnow() - timedelta(seconds=120)
    recovered = service.recover_stale_runs(
        room_id=room_id, stale_seconds=30
    )
    assert any(item["id"] == stale_id for item in recovered)
    detail = service.get_run_detail(stale_id)
    assert detail is not None
    assert detail["status"] == "interrupted"
    assert detail["error"]["code"] == "AGENT_RUN_STALE"
    assert detail["error"]["retryable"] is True

    resumed = service.resume_run(stale_id)
    assert resumed is not None
    assert resumed["current_node"] == LOAD_CONTEXT
    assert resumed["status"] == "running"
    after = service.complete_node(stale_id, LOAD_CONTEXT)
    assert after["current_node"] == PLAN
    replay = service.replay_run(stale_id)
    assert replay is not None and replay["replay_ok"] is True
    assert [item["event"] for item in replay["checkpoints"]] == [
        "run.created",
        "run.interrupted",
        "run.resumed",
        "node.completed",
    ]


def test_service_guard_cancellation_and_timeout_recovery() -> None:
    room_id = _room_id()
    service = AgentRuntimeService()
    with db_session() as session:
        run = service.create_run(session, room_id=room_id, turn_id="turn-cancel")
        run_id = int(run.id)
    requested = service.request_cancel(run_id, reason="玩家取消")
    assert requested is not None and requested["cancel_requested"] is True
    with pytest.raises(AgentRuntimeAborted) as exc:
        service.guard(run_id, LOAD_CONTEXT)
    assert exc.value.kind == "cancelled"
    cancelled = service.get_run_detail(run_id)
    assert cancelled is not None and cancelled["status"] == "cancelled"
    assert cancelled["checkpoints"][-1]["event"] == "run.cancelled"
    with pytest.raises(AgentRuntimeAborted) as again:
        service.guard(run_id, LOAD_CONTEXT)
    assert again.value.kind == "cancelled"

    with db_session() as session:
        timeout_run = service.create_run(
            session, room_id=room_id, turn_id="turn-timeout", timeout_seconds=1
        )
        timeout_id = int(timeout_run.id)
        timeout_run.started_at = utcnow() - timedelta(seconds=10)
        timeout_run.locked_at = utcnow() - timedelta(seconds=10)
        timeout_run.updated_at = utcnow() - timedelta(seconds=10)
    with pytest.raises(AgentRuntimeAborted) as timed:
        service.guard(timeout_id, LOAD_CONTEXT)
    assert timed.value.kind == "timeout"
    failed = service.get_run_detail(timeout_id)
    assert failed is not None
    assert failed["status"] == "failed"
    assert failed["error"]["error_kind"] == "timeout"
    assert failed["error"]["code"] == "AGENT_RUN_TIMEOUT"
    assert failed["checkpoints"][-1]["event"] == "run.timed_out"

    # 超时失败状态可重试：从当前节点重新进入 running。
    retried = service.retry_run(timeout_id, reason="超时后重试")
    assert retried is not None
    assert retried["status"] == "running"
    assert retried["current_node"] == LOAD_CONTEXT
    assert retried["summary"]["node_states"][LOAD_CONTEXT]["attempt"] == 2
    # 重试会刷新 started_at 与租约；guard 正常通过后继续推进。
    assert service.guard(timeout_id, LOAD_CONTEXT)["status"] == "running"
    assert service.complete_node(timeout_id, LOAD_CONTEXT)["current_node"] == PLAN


def test_service_optimistic_lock_conflict_on_parallel_complete() -> None:
    room_id = _room_id()

    class RacingRuntimeService(AgentRuntimeService):
        barrier = threading.Barrier(2)

        def _state_of(self, run):
            state = super()._state_of(run)
            self.barrier.wait(timeout=10)
            return state

    service = RacingRuntimeService()
    with db_session() as session:
        run = service.create_run(session, room_id=room_id, turn_id="turn-race")
        run_id = int(run.id)

    results: list[dict] = []
    errors: list[Exception] = []
    lock = threading.Lock()

    def worker() -> None:
        local_service = RacingRuntimeService()
        local_service.barrier = service.barrier
        try:
            state = local_service.complete_node(run_id, LOAD_CONTEXT)
            with lock:
                results.append(state)
        except Exception as exc:  # noqa: BLE001
            with lock:
                errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)

    assert len(results) == 1
    assert len(errors) == 1
    assert isinstance(errors[0], AgentRuntimeConcurrencyError)
    assert errors[0].code == "AGENT_RUN_CONFLICT"
    detail = service.get_run_detail(run_id)
    assert detail is not None
    assert detail["state_version"] == 2
    assert detail["checkpoint_seq"] == 2
    completed = [
        item for item in detail["checkpoints"] if item["event"] == "node.completed"
    ]
    assert len(completed) == 1


# ----------------------------------------------------------------------
# GameService 集成
# ----------------------------------------------------------------------
def test_game_service_action_runs_explicit_node_graph() -> None:
    service = GameService()
    created = service.create_session()
    room_id = created.session_id
    service.start(room_id)
    view = service.act(room_id, "我调查房间")
    assert view is not None

    runtime = AgentRuntimeService()
    runs = runtime.list_runs(room_id=room_id, kind="action", limit=5)
    assert runs
    run = runs[0]
    assert run["status"] == "completed"
    assert run["current_node"] == PERSIST
    assert run["summary"]["completed_nodes"] == list(RUNTIME_NODES)
    assert run["state_version"] == 7
    detail = runtime.get_run_detail(run["id"])
    assert detail is not None
    assert [item["event"] for item in detail["checkpoints"]] == [
        "run.created",
        "node.completed",
        "node.completed",
        "node.completed",
        "node.completed",
        "node.completed",
        "node.completed",
    ]
    replay = runtime.replay_run(run["id"])
    assert replay is not None and replay["replay_ok"] is True
    assert replay["node_sequence"] == list(RUNTIME_NODES)

    with db_session() as session:
        snapshot = session.scalar(
            select(TurnSnapshot)
            .where(TurnSnapshot.room_id == room_id)
            .order_by(TurnSnapshot.id.desc())
            .limit(1)
        )
        assert snapshot is not None
        extra = (snapshot.payload_json or {}).get("extra") or {}
        assert extra["agent_runtime"]["run_id"] == run["id"]
        assert extra["agent_runtime"]["status"] == "completed"


def test_game_service_plan_failure_marks_run_failed_and_rolls_back(monkeypatch) -> None:
    service = GameService()
    created = service.create_session()
    room_id = created.session_id
    service.start(room_id)

    def broken_respond(_context):
        raise RuntimeError("upstream unavailable")

    # 只让行动规划阶段失败；开局已完成。
    monkeypatch.setattr(service.llm, "respond", broken_respond)
    view = service.act(room_id, "我调查房间")
    assert view is not None

    runtime = AgentRuntimeService()
    runs = runtime.list_runs(room_id=room_id, limit=5)
    assert runs
    run = runs[0]
    assert run["status"] == "failed"
    assert run["current_node"] == PLAN
    assert run["summary"]["completed_nodes"] == [LOAD_CONTEXT]
    assert run["error"]["error_kind"] in {"unavailable", "timeout", "network"}
    detail = runtime.get_run_detail(run["id"])
    assert detail is not None
    events = [item["event"] for item in detail["checkpoints"]]
    assert events == ["run.created", "node.completed", "node.failed"]
    visible = service.get_visible_events(room_id, after_seq=0)
    assert not any(
        item["type"] == "narrative.completed" and item["payload"].get("turn_id") == run["turn_id"]
        for item in visible
    )


def test_game_service_mid_turn_cancel_rolls_back_and_marks_cancelled(monkeypatch) -> None:
    service = GameService()
    created = service.create_session()
    room_id = created.session_id
    service.start(room_id)
    runtime = AgentRuntimeService()
    original = service.action_turn.execute_planned_tools
    cancelled_run_ids: list[int] = []

    def wrapped(session_id, profile_id, plan, text, turn_id, **kwargs):
        with db_session() as session:
            run = session.scalar(
                select(AgentRun)
                .where(AgentRun.room_id == room_id, AgentRun.status == "running")
                .order_by(AgentRun.id.desc())
                .limit(1)
            )
            if run is not None:
                cancelled_run_ids.append(int(run.id))
                runtime.request_cancel(int(run.id), reason="测试取消")
        return original(session_id, profile_id, plan, text, turn_id, **kwargs)

    monkeypatch.setattr(
        service.action_turn, "execute_planned_tools", wrapped
    )
    view = service.act(room_id, "我调查房间")
    assert view is not None
    assert cancelled_run_ids
    run_id = cancelled_run_ids[0]
    detail = runtime.get_run_detail(run_id)
    assert detail is not None
    assert detail["status"] == "cancelled"
    assert detail["current_node"] == VALIDATE
    assert detail["checkpoints"][-1]["event"] == "run.cancelled"
    events = service.get_visible_events(room_id, after_seq=0)
    turn_id = detail["turn_id"]
    assert any(
        item["type"] == "system.message"
        and item["payload"].get("runtime_aborted") is True
        and item["payload"].get("turn_id") == turn_id
        for item in events
    )
    with db_session() as session:
        invalid_events = list(
            session.scalars(
                select(Event).where(
                    Event.room_id == room_id, Event.type == "turn.invalid"
                )
            ).all()
        )
        assert any(
            (item.payload_json or {}).get("runtime_run_id") == run_id
            for item in invalid_events
        )
    # 被取消回合不应留下行动声明/叙事，房间时钟不推进。
    assert not any(
        item["type"] == "action.declared"
        and item["payload"].get("turn_id") == turn_id
        for item in events
    )
    assert not any(
        item["type"] == "narrative.completed"
        and item["payload"].get("turn_id") == turn_id
        for item in events
    )


def test_game_service_explicit_refusal_short_circuits_runtime() -> None:
    service = GameService()
    created = service.create_session()
    room_id = created.session_id
    service.start(room_id)
    service.act(room_id, "我拒绝继续，我要离开这里")
    runtime = AgentRuntimeService()
    runs = runtime.list_runs(room_id=room_id, kind="action", limit=5)
    assert runs
    run = runs[0]
    assert run["status"] == "completed"
    assert run["summary"]["outcome"] == "short_circuit"
    assert run["current_node"] == LOAD_CONTEXT
    assert run["summary"]["completed_nodes"] == [LOAD_CONTEXT]
    detail = runtime.get_run_detail(run["id"])
    assert detail is not None
    assert detail["state"]["terminal_reason"] == "explicit_refusal"
    replay = runtime.replay_run(run["id"])
    assert replay is not None and replay["replay_ok"] is True
    assert replay["node_sequence"] == [LOAD_CONTEXT]


def test_agent_runtime_quality_api_detail_replay_and_cancel(client) -> None:
    room_id = _room_id()
    service = AgentRuntimeService()
    with db_session() as session:
        run = service.create_run(session, room_id=room_id, turn_id="turn-api")
        run_id = int(run.id)
    service.complete_node(run_id, LOAD_CONTEXT)

    listed = client.get(
        "/api/v1/quality-platform/agent-runs", params={"room_id": room_id}
    )
    assert listed.status_code == 200
    payload = listed.json()
    assert payload["schema_version"] == "agent_runs.v1"
    assert any(item["id"] == run_id for item in payload["items"])

    detail = client.get(f"/api/v1/quality-platform/agent-runs/{run_id}")
    assert detail.status_code == 200
    assert detail.json()["current_node"] == PLAN

    replay = client.get(f"/api/v1/quality-platform/agent-runs/{run_id}/replay")
    assert replay.status_code == 200
    assert replay.json()["replay_ok"] is True

    cancelled = client.post(
        f"/api/v1/quality-platform/agent-runs/{run_id}/cancel"
    )
    assert cancelled.status_code == 200
    assert cancelled.json()["run"]["cancel_requested"] is True

    missing = client.get("/api/v1/quality-platform/agent-runs/999999")
    assert missing.status_code == 404
