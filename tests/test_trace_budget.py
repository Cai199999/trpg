"""P1-4 统一 Trace 贯穿与 LLM token/成本预算硬控制测试。"""

from __future__ import annotations

import json
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import select

from app.application.agent_runtime_service import AgentRuntimeService
from app.application.budget_service import (
    BudgetService,
    clear_budget_alert_cache,
    enforce_llm_budget,
    evaluate_llm_budget,
)
from app.application.game_service import GameService
from app.application.llm_usage_service import record_llm_usage
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.application.trace_service import trace_summary
from app.config import settings
from app.domain.errors import GameError
from app.domain.llm_budget import (
    BudgetPolicyView,
    LlmBudgetExceeded,
    evaluate_budget,
)
from app.domain.trace import (
    current_trace_id,
    new_trace_id,
    normalize_trace_id,
    trace_scope,
    update_trace_context,
)
from app.infrastructure.db.models import Event, Room, utcnow
from app.infrastructure.db.session import db_session
from app.infrastructure.llm import openai_compat


def _room_id() -> int:
    profile = next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "custom"
    )
    return RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            module_id="lighthouse_30",
            character={"source": "pregen", "id": "reporter"},
        )
    )


def test_trace_context_generation_validation_and_propagation() -> None:
    assert new_trace_id("act").startswith("act-")
    assert normalize_trace_id("") .startswith("tr-")
    assert normalize_trace_id("trace-ok:1") == "trace-ok:1"
    assert normalize_trace_id("bad value with space").startswith("tr-")
    assert current_trace_id() == ""
    with trace_scope(trace_id="trace-test-1", room_id=7, source="action") as ctx:
        assert ctx.trace_id == "trace-test-1"
        assert current_trace_id() == "trace-test-1"
        updated = update_trace_context(turn_id="turn-1", profile_id=3)
        assert updated is not None
        assert updated.turn_id == "turn-1"
        assert updated.profile_id == 3
        assert current_trace_id() == "trace-test-1"
    assert current_trace_id() == ""


def test_pure_budget_evaluation_precedence_and_degrade_cap() -> None:
    policies = [
        BudgetPolicyView(
            id=1,
            scope_type="room",
            scope_id="10",
            window="turn",
            max_tokens=100,
            enforcement="warn",
        ),
        BudgetPolicyView(
            id=2,
            scope_type="agent",
            scope_id="host_agent",
            window="hour",
            max_cost_usd=0.01,
            enforcement="degrade",
            degrade_max_tokens=128,
        ),
        BudgetPolicyView(
            id=3,
            scope_type="user",
            scope_id="5",
            window="day",
            max_tokens=1000,
            enforcement="reject",
        ),
    ]
    # 未超限：allow，保持请求预算。
    allow = evaluate_budget(
        policies,
        {1: (10, 0.0), 2: (10, 0.001), 3: (10, 0.0001)},
        requested_max_tokens=512,
    )
    assert allow.action == "allow" and allow.allowed is True
    assert allow.effective_max_tokens == 512

    # warn + degrade 同时命中：取更严格的 degrade，并把 max_tokens 收紧。
    degraded = evaluate_budget(
        policies,
        {1: (100, 0.0), 2: (10, 0.01), 3: (10, 0.0001)},
        requested_max_tokens=512,
    )
    assert degraded.action == "degrade"
    assert degraded.allowed is True
    assert degraded.effective_max_tokens == 128
    assert {hit["policy_id"] for hit in degraded.hits} == {1, 2}

    # reject 最严格：拒绝且 effective=0。
    rejected = evaluate_budget(
        policies,
        {1: (0, 0.0), 2: (0, 0.0), 3: (1000, 0.0)},
        requested_max_tokens=512,
    )
    assert rejected.action == "reject"
    assert rejected.allowed is False
    assert rejected.effective_max_tokens == 0


def _seed_turn_usage(
    *,
    room_id: int,
    trace_id: str,
    turn_id: str,
    agent: str = "host_agent",
    phase: str = "plan",
    tokens: int = 100,
    cost: float = 0.001,
) -> None:
    with trace_scope(
        trace_id=trace_id,
        room_id=room_id,
        turn_id=turn_id,
        profile_id=1,
        source="action",
    ):
        record_llm_usage(
            purpose=f"gm:{phase}",
            model="deepseek-flash",
            usage={
                "prompt_tokens": tokens - 20,
                "completion_tokens": 20,
                "total_tokens": tokens,
            },
            latency_ms=100,
            metadata={
                "agent": agent,
                "phase": phase,
                "template_id": "host_agent.system",
                "prompt_hash": "a" * 64,
                "budget": {"max_tokens": 512, "estimated_prompt_tokens": 300},
            },
        )
    from app.application.llm_usage_service import flush_pending_llm_usage

    flush_pending_llm_usage()


def test_budget_service_enforces_warn_degrade_reject_and_trace_links(
    monkeypatch,
) -> None:
    clear_budget_alert_cache()
    monkeypatch.setattr(settings, "llm_provider", "openai_compatible")
    monkeypatch.setattr(settings, "deepseek_api_key", "test-key")
    room_id = _room_id()
    trace_id = "trace-budget-1"
    turn_id = "turn-budget-1"
    _seed_turn_usage(
        room_id=room_id, trace_id=trace_id, turn_id=turn_id, tokens=100
    )
    service = BudgetService()
    policy = service.upsert_policy(
        scope_type="room",
        scope_id=str(room_id),
        window="turn",
        max_tokens=50,
        enforcement="degrade",
        degrade_max_tokens=32,
        note="test degrade",
    )
    with trace_scope(
        trace_id=trace_id,
        room_id=room_id,
        turn_id=turn_id,
        profile_id=1,
        source="action",
    ):
        decision = enforce_llm_budget(
            agent="host_agent",
            phase="plan",
            model="deepseek-flash",
            requested_max_tokens=512,
            room_id=room_id,
        )
        assert decision.action == "degrade"
        assert decision.effective_max_tokens == 32
        clear_budget_alert_cache()
        with pytest.raises(LlmBudgetExceeded) as exc:
            service.upsert_policy(
                scope_type="room",
                scope_id=str(room_id),
                window="turn",
                max_tokens=50,
                enforcement="reject",
            )
            enforce_llm_budget(
                agent="host_agent",
                phase="narrate",
                model="deepseek-flash",
                requested_max_tokens=512,
                room_id=room_id,
            )
        assert exc.value.code == "LLM_BUDGET_EXCEEDED"
    with db_session() as session:
        alerts = list(
            session.scalars(
                select(Event)
                .where(
                    Event.room_id == room_id,
                    Event.type == "llm.budget_alert",
                )
                .order_by(Event.seq)
            ).all()
        )
    actions = [str((row.payload_json or {}).get("action") or "") for row in alerts]
    assert "degrade" in actions and "reject" in actions
    assert all((row.payload_json or {}).get("trace_id") == trace_id for row in alerts)
    assert all((row.payload_json or {}).get("turn_id") == turn_id for row in alerts)
    trace = trace_summary(room_id=room_id, trace_id=trace_id)
    assert trace["trace_count"] == 1
    item = trace["traces"][0]
    assert item["linked"] is True
    assert item["llm_calls"] and item["llm_calls"][0]["trace_id"] == trace_id
    assert len(item["budget_alerts"]) >= 2
    # 清理策略。
    assert service.delete_policy(int(policy["id"])) is True


def test_openai_client_applies_budget_degrade_and_reject_before_http(monkeypatch) -> None:
    clear_budget_alert_cache()
    monkeypatch.setattr(settings, "llm_provider", "openai_compatible")
    monkeypatch.setattr(settings, "deepseek_api_key", "test-key")
    monkeypatch.setattr(settings, "llm_max_retries", 0)
    room_id = _room_id()
    trace_id = "trace-http-budget"
    turn_id = "turn-http-budget"
    _seed_turn_usage(
        room_id=room_id, trace_id=trace_id, turn_id=turn_id, tokens=100
    )
    service = BudgetService()
    service.upsert_policy(
        scope_type="room",
        scope_id=str(room_id),
        window="turn",
        max_tokens=50,
        enforcement="degrade",
        degrade_max_tokens=64,
    )
    real_client = httpx.Client
    captured: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(
            200,
            request=request,
            json={
                "choices": [
                    {"message": {"content": '{"tool_calls": []}'}}
                ],
                "usage": {
                    "prompt_tokens": 10,
                    "completion_tokens": 2,
                    "total_tokens": 12,
                },
            },
        )

    monkeypatch.setattr(
        openai_compat.httpx,
        "Client",
        lambda **kwargs: real_client(transport=httpx.MockTransport(handler)),
    )
    context = {"phase": "plan", "room_id": room_id, "title": "预算测试"}
    with trace_scope(
        trace_id=trace_id,
        room_id=room_id,
        turn_id=turn_id,
        profile_id=1,
        source="action",
    ):
        result = openai_compat.OpenAICompatibleClient().respond(context)
        assert captured and captured[-1]["max_tokens"] == 64
        assert result.meta["prompt_audit"]["budget_action"] == "degrade"
        clear_budget_alert_cache()
        service.upsert_policy(
            scope_type="room",
            scope_id=str(room_id),
            window="turn",
            max_tokens=50,
            enforcement="reject",
        )
        before = len(captured)
        with pytest.raises(LlmBudgetExceeded):
            openai_compat.OpenAICompatibleClient().respond(context)
        assert len(captured) == before  # 硬拒绝发生在 HTTP 请求之前


def test_action_trace_propagates_to_events_snapshot_runtime_and_api(client) -> None:
    service = GameService()
    created = service.create_session()
    room_id = created.session_id
    service.start(room_id)
    trace_id = "trace-action-e2e"
    service.act(room_id, "我调查房间", trace_id=trace_id)

    events = service.get_events(room_id)
    action_events = [
        event for event in events if event.get("type") == "action.declared"
    ]
    assert action_events
    assert action_events[-1]["payload"]["trace_id"] == trace_id
    narrative_events = [
        event for event in events if event.get("type") == "narrative.completed"
    ]
    assert narrative_events
    assert narrative_events[-1]["payload"]["trace_id"] == trace_id

    from app.infrastructure.db.models import TurnSnapshot

    with db_session() as session:
        snapshot = session.scalar(
            select(TurnSnapshot)
            .where(TurnSnapshot.room_id == room_id)
            .order_by(TurnSnapshot.id.desc())
            .limit(1)
        )
        assert snapshot is not None
        assert (snapshot.payload_json or {}).get("trace_id") == trace_id

    runtime = AgentRuntimeService()
    runs = runtime.list_runs(room_id=room_id, kind="action", limit=5)
    detail = runtime.get_run_detail(runs[0]["id"])
    assert detail is not None
    assert detail["state"]["trace_id"] == trace_id
    assert detail["input"]["trace_id"] == trace_id

    response = client.get(
        "/api/v1/quality-platform/traces",
        params={"room_id": room_id, "trace_id": trace_id},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["schema_version"] == "trace.v1"
    assert payload["trace_count"] == 1
    trace = payload["traces"][0]
    assert trace["trace_id"] == trace_id
    assert trace["events"]
    assert trace["agent_runs"]
    assert trace["snapshots"]


def test_budget_policy_api_cost_budget_trends_and_validation(client) -> None:
    room_id = _room_id()
    created = client.post(
        "/api/v1/quality-platform/budget-policies",
        json={
            "scope_type": "room",
            "scope_id": str(room_id),
            "window": "day",
            "max_tokens": 1000,
            "max_cost_usd": 0.5,
            "enforcement": "warn",
            "note": "api-test",
        },
    )
    assert created.status_code == 200
    policy = created.json()["policy"]
    assert policy["scope_id"] == str(room_id)
    listed = client.get("/api/v1/quality-platform/budget-policies")
    assert listed.status_code == 200
    assert any(item["id"] == policy["id"] for item in listed.json()["items"])
    invalid = client.post(
        "/api/v1/quality-platform/budget-policies",
        json={
            "scope_type": "room",
            "scope_id": "",
            "window": "hour",
            "max_tokens": 10,
            "enforcement": "warn",
        },
    )
    assert invalid.status_code in {400, 422}

    trace_id = "trace-trends"
    turn_id = "turn-trends"
    _seed_turn_usage(
        room_id=room_id,
        trace_id=trace_id,
        turn_id=turn_id,
        agent="host_agent",
        phase="plan",
        tokens=123,
    )
    with trace_scope(
        trace_id=trace_id,
        room_id=room_id,
        turn_id=turn_id,
        profile_id=1,
        source="action",
    ):
        # 建立一条 warn 告警事件。
        clear_budget_alert_cache()
        BudgetService().upsert_policy(
            scope_type="room",
            scope_id=str(room_id),
            window="turn",
            max_tokens=1,
            enforcement="warn",
        )
        decision = evaluate_llm_budget(
            agent="host_agent",
            phase="plan",
            model="deepseek-flash",
            requested_max_tokens=512,
            room_id=room_id,
        )
        assert decision.action == "warn"
    trends = client.get(
        "/api/v1/quality-platform/cost-budget",
        params={"room_id": room_id, "days": 7},
    )
    assert trends.status_code == 200
    data = trends.json()
    assert data["schema_version"] == "cost_budget.v1"
    assert data["daily"]
    assert data["alerts_count"] >= 1
    assert data["by_agent"]["host_agent"]["total_tokens"] >= 123
    assert data["by_model"]["deepseek-flash"]["total_tokens"] >= 123
    deleted = client.delete(
        f"/api/v1/quality-platform/budget-policies/{policy['id']}"
    )
    assert deleted.status_code == 200
    missing = client.delete(
        "/api/v1/quality-platform/budget-policies/999999"
    )
    assert missing.status_code == 404


def test_trace_propagates_to_agent_job_a2a_and_thread_pool() -> None:
    from concurrent.futures import ThreadPoolExecutor

    from app.application.agent_job_service import a2a_identity, enqueue
    from app.application.trace_service import trace_summary
    from app.domain.trace import current_trace_context, run_with_trace_snapshot

    room_id = _room_id()
    trace_id = "trace-job-a2a-1"
    with trace_scope(
        trace_id=trace_id, room_id=room_id, turn_id="turn-job", source="action"
    ):
        snapshot = current_trace_context()
        with ThreadPoolExecutor(max_workers=1) as pool:
            assert (
                pool.submit(
                    run_with_trace_snapshot, snapshot, current_trace_id
                ).result()
                == trace_id
            )
        with db_session() as session:
            job = enqueue(
                session,
                room_id,
                "secret_reply",
                {"thread_id": "thread-1", "answer": "继续"},
                idempotency_key="trace-job-idem-1",
            )
            job_id = int(job.id)
            payload = dict(job.payload_json or {})
            assert payload["trace_id"] == trace_id
            identity = a2a_identity(
                room_id=room_id,
                job_id=job_id,
                kind="secret_reply",
                payload=payload,
                attempt=1,
            )
            assert identity["trace_id"] == trace_id
    trace = trace_summary(room_id=room_id, trace_id=trace_id)
    item = trace["traces"][0]
    assert any(job["id"] == job_id for job in item["agent_jobs"])
