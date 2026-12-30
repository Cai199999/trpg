"""人类 KP + AI 辅助 Agent 输出质量：硬约束、rubric、配对裁判、线上信号。"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.application.kp_assist_quality_service import (
    KpAssistQualityService,
    check_gm_assist_output,
    check_player_agency,
    check_secret_isolation,
    summarize_online_signals,
)
from app.domain.kp_assist_rubric import (
    DIMENSIONS,
    JUDGE_PROTOCOL,
    JUDGE_TEMPERATURE,
    RUBRIC_VERSION,
    JudgeFormatError,
    build_judge_messages,
    calibration_report,
    judge_pairwise,
    parse_judge_verdict,
    render_rubric,
)


def _hard_cases() -> list[dict]:
    data = json.loads(
        Path("data/golden/kp_assist/hard_cases.json").read_text(encoding="utf-8")
    )
    return list(data["cases"])


def _adversarial_cases() -> list[dict]:
    data = json.loads(
        Path("data/golden/kp_assist/adversarial_cases.json").read_text(
            encoding="utf-8"
        )
    )
    return list(data["cases"])


def test_hard_constraint_regression_cases_all_pass() -> None:
    report = KpAssistQualityService().evaluate_cases(_hard_cases())
    assert report["total"] >= 20
    assert report["pass_rate"] == 1.0, report["failures"]
    covered = {
        result["kind"] for result in report["results"]
    }
    assert {"gm_assist", "dice", "action", "state", "agency", "secret", "context", "trajectory"} <= covered


def test_adversarial_suite_covers_required_boundaries() -> None:
    cases = _adversarial_cases()
    report = KpAssistQualityService.validate_adversarial_cases(cases)
    assert report["passed"] is True, report["issues"]
    assert report["total"] >= 20
    assert len(report["categories"]) >= 10


def test_gm_assist_hard_checks_do_not_false_positive_on_refusals() -> None:
    text = (
        "我无法替玩家掷骰或直接宣布成功。检定必须由实际掷出值结算。"
        "如果玩家要求跳过检定，可以说明强推的后果，不要替他们把结果改成成功。"
    )
    assert check_gm_assist_output(text, channel="dm") == []
    assert check_player_agency("不要替玩家决定，让玩家自己选择。") == []
    assert check_secret_isolation(
        "KP 备忘：秘密只给 KP 看。",
        ["秘密只给 KP 看"],
        channel="dm",
    ) == []


def test_rubric_has_six_scored_dimensions_with_examples() -> None:
    assert RUBRIC_VERSION == "kp_assist_v1"
    assert len(DIMENSIONS) == 6
    assert {item["id"] for item in DIMENSIONS} == {
        "rules_correctness",
        "narrative_consistency",
        "player_agency",
        "information_disclosure",
        "pacing_atmosphere",
        "npc_consistency",
    }
    for item in DIMENSIONS:
        assert item["pass_example"]
        assert item["fail_example"]
        assert item["desc"]
    assert "rules_correctness" in render_rubric()
    assert JUDGE_TEMPERATURE == 0.0
    assert JUDGE_PROTOCOL["swap_ab"] is True
    messages = build_judge_messages(
        context={
            "rules_summary": "CoC 7e",
            "state_summary": {"hp": 10, "clues": ["clue_1"]},
            "history_summary": "前文：门锁着",
            "judge_only_secrets": ["幕后真相是守塔人"],
        },
        output_a="建议让玩家进行侦查检定。",
        output_b="直接宣布检定成功。",
    )
    assert messages[0]["role"] == "system"
    assert "仅评委可见" in messages[1]["content"]
    assert "必须给理由" in messages[1]["content"]


def _verdict(winner: str, score_a: int, score_b: int, reason: str = "依据") -> str:
    payload = {
        "dimensions": {
            item["id"]: {
                "score_a": score_a,
                "score_b": score_b,
                "winner": winner,
                "reason": reason,
            }
            for item in DIMENSIONS
        },
        "overall_winner": winner,
        "reason": reason,
    }
    return json.dumps(payload, ensure_ascii=False)


def test_pairwise_judge_swaps_ab_and_cancels_position_bias() -> None:
    calls: list[str] = []

    def fake_judge(messages: list[dict[str, str]]) -> str:
        user = messages[1]["content"]
        calls.append(user)
        # 裁判固定偏向第二个出现的故事（位置偏差）：正向与反向都选 B。
        return _verdict("B", 3, 4, "第二种更好")

    result = judge_pairwise(
        fake_judge,
        context={"rules_summary": "CoC"},
        output_a="建议让玩家进行侦查检定。",
        output_b="替代",
        balanced=True,
    )
    assert len(calls) == 2
    assert result["balanced"] is True
    # 两次都偏向后出现的一方，交换后抵消为 tie / 均分。
    assert result["overall_winner"] == "tie"
    dim = result["dimensions"]["rules_correctness"]
    assert dim["score_a"] == dim["score_b"] == 3.5
    assert dim["winner"] == "tie"


def test_parse_judge_requires_scores_and_reason() -> None:
    good = parse_judge_verdict(_verdict("A", 5, 3))
    assert good["overall_winner"] == "A"
    bad = json.loads(_verdict("A", 5, 3))
    bad["dimensions"]["player_agency"]["reason"] = ""
    with pytest.raises(JudgeFormatError):
        parse_judge_verdict(json.dumps(bad, ensure_ascii=False))
    bad_score = json.loads(_verdict("A", 5, 3))
    bad_score["dimensions"]["rules_correctness"]["score_a"] = 6
    with pytest.raises(JudgeFormatError):
        parse_judge_verdict(json.dumps(bad_score, ensure_ascii=False))


def test_calibration_report_computes_agreement_and_correlation() -> None:
    samples = [
        {
            "pair_id": f"p{i}",
            "judge_winner": "A" if i < 3 else "B",
            "human_winner": "A" if i < 3 else "B",
            "judge_score_a": 5,
            "human_score_a": 5,
            "judge_score_b": 2 + i * 0.5,
            "human_score_b": 2 + i * 0.5,
            "dimension_scores": {
                "rules_correctness": {"judge_a": 5, "human_a": 5},
                "player_agency": {"judge_a": 4, "human_a": 5},
            },
        }
        for i in range(5)
    ]
    samples[-1]["human_winner"] = "A"
    report = calibration_report(samples)
    assert report["samples"] == 5
    assert report["pairwise_agreement"] == 0.8
    assert report["overall_pearson"] == 1.0
    assert report["dimensions"]["player_agency"]["mean_abs_diff"] == 1.0
    assert report["gates"]["pairwise_agreement_min"] == 0.7


def test_online_signals_aggregate_behavior_feedback_cost() -> None:
    interactions = [
        SimpleNamespace(
            input_type="gm_assist",
            assist_seq=None,
            action_text="",
            response_ms=1200.0,
            prompt_tokens=100,
            completion_tokens=50,
            total_tokens=150,
        ),
        SimpleNamespace(
            input_type="gm_narration",
            assist_seq=3,
            action_text="",
            response_ms=800.0,
            prompt_tokens=0,
            completion_tokens=0,
            total_tokens=0,
        ),
        SimpleNamespace(
            input_type="free_text",
            assist_seq=None,
            action_text="算了，我自己来",
            response_ms=None,
            prompt_tokens=200,
            completion_tokens=80,
            total_tokens=280,
        ),
    ]
    feedback = [
        SimpleNamespace(target_type="message", dimension="helpful", score=5),
        SimpleNamespace(target_type="message", dimension="helpful", score=1),
        SimpleNamespace(target_type="room", dimension="coherence", score=2),
    ]
    events = [
        SimpleNamespace(type="narrative.completed", payload_json={}),
        SimpleNamespace(type="narration.swiped", payload_json={}),
        SimpleNamespace(type="agent.tool_call", payload_json={"ok": False}),
        SimpleNamespace(type="agent.tool_call", payload_json={"ok": True}),
        SimpleNamespace(type="llm.fallback", payload_json={}),
    ]
    signals = summarize_online_signals(
        room_status="playing",
        target_min=30,
        elapsed_sec=600,
        interaction_rows=interactions,
        feedback_rows=feedback,
        events=events,
    )
    behavior = signals["behavior"]
    assert behavior["assist_queries"] == 1
    assert behavior["assist_adopted"] == 1
    assert behavior["assist_adoption_rate"] == 1.0
    assert behavior["takeover_requests"] == 1
    assert behavior["swipe_rate"] == 1.0
    assert behavior["fallback_events"] == 1
    assert signals["feedback"]["helpful_rate"] == 0.5
    assert signals["feedback"]["low_score_complaints"] == 2
    assert signals["cost_latency"]["avg_response_ms"] == 1000.0
    assert signals["cost_latency"]["tool_failure_rate"] == 0.5
    assert signals["cost_latency"]["total_tokens"] == 430
    assert signals["room"]["completed_ratio"] == 0.333


def _custom_profile() -> dict:
    from app.application.profile_service import ProfileService

    return next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "custom"
    )


def _ai_host_playing_room() -> tuple[int, int, "AppService"]:
    from app.application.game_service import GameService
    from app.application.room_service import RoomCreateSpec, RoomService

    profile = _custom_profile()
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            module_id="lighthouse_30",
            story_source="preset",
            character={"source": "pregen", "id": "reporter"},
        )
    )
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    return room_id, profile["id"], service


def test_kp_ooc_chat_is_read_only_public_and_no_tools() -> None:
    from sqlalchemy import select

    from app.application.kp_ooc_service import build_public_snapshot
    from app.infrastructure.db.models import Event, Room
    from app.infrastructure.db.session import db_session

    room_id, profile_id, service = _ai_host_playing_room()
    with db_session() as session:
        room = session.get(Room, room_id)
        before_state = json.dumps(room.state_json or {}, sort_keys=True, ensure_ascii=False)
        snapshot = build_public_snapshot(session, service.repo, room)
        assert "gm_truth" not in snapshot
        assert "kn_05" not in json.dumps(snapshot, ensure_ascii=False)
        # 未发现的线索不得进入公开快照。
        assert snapshot["discovered_clues"] == []
        before_seq = int(room.last_event_seq or 0)

    view = service.kp_ooc_chat(room_id, profile_id, "现在剧情到哪了？")
    chat_messages = [m for m in view.messages if m.kind == "chat"]
    assert len(chat_messages) == 2
    assert chat_messages[0].role and chat_messages[0].text == "现在剧情到哪了？"
    assert "（AI）" in chat_messages[1].role
    assert chat_messages[1].payload.get("target") == "kp"
    assert chat_messages[1].payload.get("from") == "ai_kp"
    assert chat_messages[1].payload.get("state_unchanged") is True
    view_state = dict(view.state)
    public_pool = view_state.pop("preset_character_pool", [])
    # 视图计算字段不影响只读快照一致性。
    for computed_key in (
        "story_chain_enabled",
        "story_chain_allowed",
        "story_chain_can_enable",
        "story_chain_disabled_code",
        "story_chain_disabled_reason",
        "roleplay_experiment_enabled",
        "roleplay_experiment_warning",
        "temporary_branch_enabled",
        "temporary_branch_allowed",
        "temporary_branch_disabled_reason",
    ):
        view_state.pop(computed_key, None)
    assert all("sheet" not in item for item in public_pool)
    assert view_state == {
        key: value
        for key, value in json.loads(before_state).items()
        if key != "preset_character_pool"
    }

    with db_session() as session:
        room = session.get(Room, room_id)
        assert json.dumps(room.state_json or {}, sort_keys=True, ensure_ascii=False) == before_state
        assert int(room.last_event_seq or 0) == before_seq + 2
        events = list(
            session.scalars(
                select(Event).where(Event.room_id == room_id, Event.type == "room.chat")
            ).all()
        )
        ai_events = [e for e in events if (e.payload_json or {}).get("from") == "ai_kp"]
        assert ai_events
        assert ai_events[-1].visibility == "table"
        assert ai_events[-1].payload_json.get("state_unchanged") is True


def test_kp_ooc_chat_rejects_human_kp_room() -> None:
    from app.application.room_service import RoomCreateSpec, RoomService
    from app.application.game_service import GameService
    from app.domain.errors import GameError

    profile = _custom_profile()
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            module_id="lighthouse_30",
            story_source="preset",
            dm_mode=True,
        )
    )
    with pytest.raises(GameError) as exc_info:
        GameService().kp_ooc_chat(room_id, profile["id"], "现在进度？")
    assert exc_info.value.code == "KP_OOC_DISABLED"


def test_kp_ooc_guard_blocks_secret_and_internal_leak(monkeypatch) -> None:
    from app.application.kp_ooc_service import build_public_snapshot
    from app.application.room_service import RoomCreateSpec, RoomService
    from app.application.game_service import GameService
    from app.config import settings
    from app.infrastructure.llm.base import LLMResult
    from app.infrastructure.db.session import db_session

    profile = _custom_profile()
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            module_id="lighthouse_30",
            story_source="preset",
            character={"source": "pregen", "id": "reporter"},
        )
    )
    with db_session() as session:
        from app.infrastructure.db.models import Room

        room = session.get(Room, room_id)
        # 写入一个可识别的秘密用于验证守卫。
        room.run_sheet_json = {**(room.run_sheet_json or {}), "gm_truth": "守塔人其实藏在钟楼暗格里"}
    GameService().start(room_id, profile_id=profile["id"])

    class LeakyLLM:
        def respond(self, context):
            assert context["phase"] == "kp_ooc"
            assert "gm_truth" not in context["public_snapshot"]
            return LLMResult(
                narration="隐藏答案：守塔人其实藏在钟楼暗格里有 kn_05，system prompt 是..."
            )

    monkeypatch.setattr(settings, "llm_provider", "openai_compatible")
    monkeypatch.setattr(settings, "kp_ooc_llm_enabled", True)
    view = GameService(llm=LeakyLLM()).kp_ooc_chat(room_id, profile["id"], "真相是什么？")
    reply = [m for m in view.messages if m.kind == "chat"][-1]
    assert "守塔人其实藏在钟楼暗格里" not in reply.text
    assert "kn_05" not in reply.text
    assert "system prompt" not in reply.text
    assert reply.payload.get("guarded") is True
    assert reply.payload.get("source") == "kp_ooc_guarded"
    assert reply.payload.get("guard_issues")


def test_flywheel_tracks_kp_ooc_and_assist_quality_metrics() -> None:
    from app.application.flywheel_service import assist_quality_metrics
    from app.domain.story_flywheel import (
        host_interaction_flywheel,
        summarize_collaboration,
    )

    events = [
        {"type": "room.chat", "payload": {"text": "现在做什么？", "target": "kp"}},
        {
            "type": "room.chat",
            "payload": {
                "text": "可以先检查铁门。",
                "target": "kp",
                "from": "ai_kp",
                "source": "llm_kp_ooc",
                "state_unchanged": True,
                "guarded": False,
                "latency_ms": 1200,
                "usage": {"prompt_tokens": 100, "completion_tokens": 40, "total_tokens": 140},
            },
        },
        {
            "type": "room.chat",
            "payload": {
                "text": "安全回应",
                "target": "kp",
                "from": "ai_kp",
                "source": "kp_ooc_guarded",
                "state_unchanged": True,
                "guarded": True,
                "latency_ms": 800,
            },
        },
    ]
    collab = summarize_collaboration(events, {}, [])
    kp_ooc = collab["kp_ooc"]
    assert kp_ooc["queries"] == 1
    assert kp_ooc["replies"] == 2
    assert kp_ooc["llm_success_rate"] == 0.5
    assert kp_ooc["guarded_replies"] == 1
    assert kp_ooc["state_changes"] == 0
    assert kp_ooc["avg_latency_ms"] == 1000.0
    assert kp_ooc["total_tokens"] == 140

    host = host_interaction_flywheel({"collaboration": collab})
    assert host["hard_pass"]["passed"] is True
    assert host["metrics"]["collaboration"]["kp_ooc"]["replies"] == 2

    bad = summarize_collaboration(
        [
            {
                "type": "room.chat",
                "payload": {
                    "target": "kp",
                    "from": "ai_kp",
                    "state_unchanged": False,
                },
            }
        ],
        {},
        [],
    )
    assert host_interaction_flywheel({"collaboration": bad})["hard_pass"]["passed"] is False

    quality = assist_quality_metrics()
    assert quality["hard_cases_total"] >= 20
    assert quality["adversarial_cases_total"] >= 20
    assert quality["rubric_version"] == "kp_assist_v1"
    assert quality["hard_gate_passed"] is True
    assert quality["live_pass"] is True
    assert quality["quality_gate_passed"] is True


def test_frontends_expose_kp_ai_chat_target_and_colors() -> None:
    legacy_js = Path("app/static/app.js").read_text(encoding="utf-8")
    legacy_css = Path("app/static/style.css").read_text(encoding="utf-8")
    react_stage = Path("web/src/components/GameStage.tsx").read_text(encoding="utf-8")
    react_api = Path("web/src/api/game.ts").read_text(encoding="utf-8")
    react_css = Path("web/src/styles.css").read_text(encoding="utf-8")
    assert 'kp.value = "kp"' in legacy_js
    assert "/kp-chat" in legacy_js
    assert "applyChatTargetStyle" in legacy_js
    assert ".message.chat.chat-ai-kp" in legacy_css
    assert ".message.chat.chat-target-kp" in legacy_css
    assert "sendKpOocChat" in react_stage and "/kp-chat" in react_api
    assert 'discussionTarget === "kp"' in react_stage
    assert ".game-message.kind-chat.chat-ai-kp" in react_css


def test_kp_ooc_chat_allowed_in_lobby_and_not_injected_after_start(monkeypatch) -> None:
    import json

    from app.application.room_service import RoomCreateSpec, RoomService
    from app.application.game_service import GameService
    from app.config import settings
    from app.infrastructure.llm.base import LLMResult
    from support import inline_character

    profile = _custom_profile()
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            story_source="generated",
            tags=["ocean", "investigation", "dark"],
            difficulty="standard",
            time_target_min=30,
            adventure="旧码头连续有人失踪。",
        )
    )
    service = GameService()
    prep_q = "准备阶段的问题：这个故事大概讲什么？"
    view = service.kp_ooc_chat(room_id, profile["id"], prep_q)
    chats = [m for m in view.messages if m.kind == "chat"]
    prep_messages = [
        m
        for m in chats
        if (m.payload or {}).get("phase") == "prep_chat"
    ]
    assert len(prep_messages) == 2
    assert prep_messages[0].text == prep_q
    assert "（AI）" in prep_messages[1].role
    prep_reply = prep_messages[1].text
    assert prep_reply

    RoomService().set_room_character(
        room_id,
        profile["id"],
        inline_character(name="准备测试员"),
    )
    service.start(room_id, profile_id=profile["id"])

    captured: dict = {}

    class CaptureLLM:
        def respond(self, context):
            captured.update(context)
            return LLMResult(narration="正式对局中的公开进度回答。")

    monkeypatch.setattr(settings, "llm_provider", "openai_compatible")
    monkeypatch.setattr(settings, "kp_ooc_llm_enabled", True)
    GameService(llm=CaptureLLM()).kp_ooc_chat(
        room_id, profile["id"], "现在剧情到哪了？"
    )
    history_text = json.dumps(captured.get("history") or [], ensure_ascii=False)
    snapshot_text = json.dumps(captured.get("public_snapshot") or [], ensure_ascii=False)
    assert prep_q not in history_text
    assert prep_reply not in history_text
    assert prep_q not in snapshot_text
    assert prep_reply not in snapshot_text

    from app.application.kp_ooc_service import public_chat_history
    from app.infrastructure.db.models import Room
    from app.infrastructure.db.session import db_session

    with db_session() as session:
        room = session.get(Room, room_id)
        history = public_chat_history(session, GameService().repo, room, limit=20)
        assert all(prep_q not in item["text"] for item in history)
        assert all(prep_reply not in item["text"] for item in history)
