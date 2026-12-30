from sqlalchemy import select

from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.config import settings
from app.domain.errors import GameError
from app.infrastructure.db.models import (
    Feedback,
    InteractionEvent,
    Room,
    SecretThread,
)
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session
from app.infrastructure.llm.base import LLMResult


class AskPlayerLLM:
    """首轮规划 ask_player，其余时间只叙事。"""

    def respond(self, context: dict) -> LLMResult:
        if context.get("phase") == "plan":
            return LLMResult(
                narration="",
                tool_calls=[
                    {
                        "tool": "ask_player",
                        "args": {
                            "question": "你要先查左边还是右边？",
                            "options": ["先查左边", "先查右边"],
                        },
                    }
                ],
            )
        return LLMResult(narration="你停下来，等待自己做出决定。")


class SecretThreadLLM:
    def respond(self, context: dict) -> LLMResult:
        if context.get("phase") == "plan":
            return LLMResult(
                narration="",
                tool_calls=[
                    {
                        "tool": "open_secret_thread",
                        "args": {
                            "reason": "你听见有人叫出了你暗线里的名字",
                            "options": ["承认", "隐瞒", "撒谎"],
                            "suggested": "隐瞒",
                            "deadline_node_id": "kn_01",
                        },
                    }
                ],
            )
        return LLMResult(narration="你听见一个不该出现的名字，周围忽然安静下来。")


def _profile(slot: str = "custom") -> dict:
    return next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == slot
    )


def _room(slot: str = "custom") -> tuple[int, dict]:
    profile = _profile(slot)
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            module_id="lighthouse_30",
            character={"source": "pregen", "id": "reporter"},
        )
    )
    return room_id, profile


def _interactions(room_id: int) -> list[InteractionEvent]:
    with db_session() as session:
        return list(
            session.scalars(
                select(InteractionEvent)
                .where(InteractionEvent.room_id == room_id)
                .order_by(InteractionEvent.id)
            ).all()
        )


def test_turn_progress_labels_distinguish_investigation_from_idle() -> None:
    advanced = GameService._turn_progress(
        node_advanced=True,
        ending_reached=False,
        clues_gained=["clue_01"],
        npc_trust_delta=0,
        check_state="success",
        fallback=False,
    )
    assert advanced["status"] == "node"
    assert advanced["label"] == "剧情推进 · 线索+1"

    clue = GameService._turn_progress(
        node_advanced=False,
        ending_reached=False,
        clues_gained=["clue_01"],
        npc_trust_delta=0,
        check_state="success",
        fallback=False,
    )
    assert clue["status"] == "clue"

    # 结局挂在当前节点上时不会改变 current_node，仍应显示“抵达结局”。
    ending = GameService._turn_progress(
        node_advanced=False,
        ending_reached=True,
        clues_gained=["clue_05"],
        npc_trust_delta=0,
        check_state="failure",
        fallback=False,
    )
    assert ending["status"] == "ending"
    assert ending["label"] == "抵达结局 · 线索+1"

    idle = GameService._turn_progress(
        node_advanced=False,
        ending_reached=False,
        clues_gained=[],
        npc_trust_delta=0,
        check_state=None,
        fallback=False,
    )
    assert idle["status"] == "flavor"

    fallback = GameService._turn_progress(
        node_advanced=False,
        ending_reached=False,
        clues_gained=[],
        npc_trust_delta=0,
        check_state=None,
        fallback=True,
    )
    assert fallback["status"] == "fallback"


def test_extract_check_state_reads_nested_npc_talk_check() -> None:
    """npc_talk 的社交检定嵌在 result.check，不能被当成“无检定”。"""
    state, detail = GameService()._extract_check_state(
        [
            {
                "tool": "npc_talk",
                "ok": True,
                "result": {
                    "refused": True,
                    "check": {
                        "state": "failure",
                        "detail": "persuade 检定（regular）：掷出 71，目标 30，失败",
                    },
                },
            }
        ]
    )
    assert state == "failure"
    assert "目标 30" in detail


def test_action_writes_interaction_event_without_raw_profile_id() -> None:
    room_id, profile = _room()
    service = GameService()
    service.start(room_id)

    view = service.act(
        room_id,
        "我调查守塔人的日志",
        profile_id=profile["id"],
        input_type="free_text",
        client_elapsed_ms=1200,
        edit_count=3,
    )
    narratives = [message for message in view.messages if message.kind == "narration"]
    assert narratives
    assert narratives[-1].payload["progress"]["status"] in {
        "node",
        "ending",
        "clue",
        "npc",
        "check",
        "cost",
        "flavor",
    }

    rows = _interactions(room_id)
    action_rows = [
        row for row in rows if row.input_type in {"free_text", "quick_action"}
    ]
    assert len(action_rows) == 1
    row = action_rows[0]
    assert row.input_type == "free_text"
    assert row.action_text == "我调查守塔人的日志"
    assert row.mode == "ai_gm"
    # 三个游戏的调试维度随行落库。
    assert row.ruleset_mode == "custom"
    assert row.ruleset_id == "custom_d100"
    assert row.content_pack_id == "custom_lighthouse"
    assert row.module_id == "lighthouse_30"
    # 只存哈希，不存内部档案 ID/邮箱。
    assert row.profile_id_hash
    assert row.profile_id_hash != str(profile["id"])
    assert len(row.profile_id_hash) == 16
    assert row.response_ms is not None and row.response_ms >= 0
    assert row.narration_seq is not None
    assert row.llm_calls == 2
    assert row.total_tokens == 0  # Mock 不返回 usage
    assert row.client_decision_ms == 1200
    assert row.edit_count == 3
    assert row.resolution_source in {"", "llm", "auto"}
    assert row.auto_resolved is (row.resolution_source == "auto")
    # 开局会写一条初始 node_enter。
    assert any(item.input_type == "node_enter" for item in rows)

    summary = service.analytics_summary(room_id, profile["id"])
    assert summary["free_input_count"] == 1
    assert summary["option_rate"] == 0
    assert summary["mode"] == "ai_gm"
    assert summary["ruleset_mode"] == "custom"
    assert summary["node_entries"] >= 1
    # 开局 1 次 + 本回合 plan/narrate 2 次。
    assert summary["llm"]["calls"] == 3
    assert summary["llm"]["start_tokens"] == 0
    # Mock 不返回 usage，估算成本应为 0；字段用于真实模型局的成本回归。
    assert summary["llm"]["estimated_cost_usd"] == 0


def test_question_answer_records_option_and_decision_latency() -> None:
    room_id, profile = _room()
    service = GameService(llm=AskPlayerLLM())
    service.start(room_id)

    view = service.act(room_id, "我看看四周", profile_id=profile["id"])
    assert view.question is not None
    question_id = view.question["id"]

    service.answer_question(
        room_id,
        profile["id"],
        question_id,
        "先查左边",
        input_type="option",
        selected_index=0,
    )

    rows = [row for row in _interactions(room_id) if row.input_type == "option"]
    assert len(rows) == 1
    row = rows[0]
    assert row.source_id == question_id
    assert row.options_json == ["先查左边", "先查右边"]
    assert row.selected_option == "先查左边"
    assert row.selected_index == 0
    # 题目展示到作答的耗时由 asked_at 计算，应存在且非负。
    assert row.decision_ms is not None and row.decision_ms >= 0

    # 一次行动 + 它触发的提问 + 作答共享 turn_id。
    action_row = next(
        item
        for item in _interactions(room_id)
        if item.input_type == "free_text" and not item.source_id
    )
    prompt_rows = [
        item for item in _interactions(room_id) if item.input_type == "question_prompt"
    ]
    assert len(prompt_rows) == 1
    assert prompt_rows[0].source_id == question_id
    assert prompt_rows[0].turn_id == action_row.turn_id
    assert row.turn_id == action_row.turn_id

    summary = service.analytics_summary(room_id, profile["id"])
    assert summary["option_count"] == 1
    assert summary["question_prompts"] == 1
    # 本局玩家输入 = 1 次自由行动 + 1 次选项作答。
    assert summary["option_rate"] == 0.5
    assert summary["decision_latency"]["count"] == 1


def test_feedback_is_stored_and_aggregated() -> None:
    room_id, profile = _room()
    service = GameService()
    service.start(room_id)

    service.submit_feedback(
        room_id,
        profile["id"],
        "room",
        str(room_id),
        "overall",
        5,
        "整体节奏不错。",
    )
    service.submit_feedback(
        room_id,
        profile["id"],
        "node",
        "kn_01",
        "coherence",
        4,
    )

    with db_session() as session:
        rows = list(
            session.scalars(
                select(Feedback)
                .where(Feedback.room_id == room_id)
                .order_by(Feedback.id)
            ).all()
        )
    assert len(rows) == 2
    assert rows[0].profile_id_hash != str(profile["id"])
    assert rows[0].comment == "整体节奏不错。"

    # 同一玩家/对象/维度重复提交只更新，不新增行。
    service.submit_feedback(
        room_id,
        profile["id"],
        "room",
        str(room_id),
        "overall",
        3,
        "改评分。",
    )

    summary = service.analytics_summary(room_id, profile["id"])
    assert summary["feedback"]["count"] == 2
    assert summary["feedback"]["dimensions"]["overall"]["avg"] == 3.0
    assert summary["feedback"]["dimensions"]["coherence"]["avg"] == 4.0
    assert summary["feedback"]["comment_count"] == 1

    try:
        service.submit_feedback(
            room_id, profile["id"], "room", str(room_id), "overall", 6
        )
    except GameError as exc:
        assert exc.code == "FEEDBACK_SCORE_INVALID"
    else:  # pragma: no cover - 防御性断言
        raise AssertionError("超出 1–5 的评分应被拒绝")

    # 分析概览只对房主开放。
    try:
        service.analytics_summary(room_id, _profile("dnd")["id"])
    except GameError as exc:
        assert exc.code == "NOT_HOST"
    else:  # pragma: no cover - 防御性断言
        raise AssertionError("非房主不应能读取分析概览")


def test_secret_reply_stores_metadata_but_redacts_content() -> None:
    room_id, profile = _room()
    with db_session() as session:
        room = session.get(Room, room_id)
        member = GameRepository().get_member_by_profile(session, room_id, profile["id"])
        room_character = GameRepository().get_room_character_for_member(
            session, room.id, member.id
        )
        sheet = dict(room_character.state_json or {})
        sheet["secret_line"] = "我其实是被派来偷灯塔的。"
        room_character.state_json = sheet
    service = GameService(llm=SecretThreadLLM())
    service.start(room_id, profile_id=profile["id"])
    view = service.act(room_id, "我继续听", profile_id=profile["id"])
    assert view.secret_thread is not None
    thread_id = view.secret_thread["id"]

    service.reply_secret_thread(room_id, profile["id"], thread_id, "隐瞒")

    rows = [row for row in _interactions(room_id) if row.input_type == "secret_reply"]
    assert len(rows) == 1
    row = rows[0]
    assert row.source_id == thread_id
    assert row.selected_index == 1
    # 隐私边界：暗线内容、选项原文、选择原文都不落埋点。
    assert row.action_text == ""
    assert row.selected_option == ""
    assert row.options_json == []

    with db_session() as session:
        thread = session.scalar(
            select(SecretThread).where(SecretThread.public_id == thread_id)
        )
        assert thread is not None


def test_gm_assist_adoption_is_recorded() -> None:
    profile = _profile("custom")
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            module_id="lighthouse_30",
            character=None,
            dm_mode=True,
        )
    )
    service = GameService()
    assist = service.gm_assist(room_id, profile["id"], [])
    assert assist["event_seq"]
    service.gm_assist_send(
        room_id,
        profile["id"],
        "（GM 旁白）门在你们身后合上。",
        assist_seq=assist["event_seq"],
    )

    summary = service.analytics_summary(room_id, profile["id"])
    assert summary["mode"] == "host_gm"
    assert summary["ruleset_mode"] == "custom"
    assert summary["gm_assist_queries"] == 1
    assert summary["gm_narrations"] == 1
    assert summary["assist_adoption_rate"] == 1.0


def test_secret_worker_usage_is_attached_to_interaction_row() -> None:
    room_id, profile = _room()
    service = GameService()
    analytics = service.analytics
    with db_session() as session:
        room = session.get(Room, room_id)
        analytics.record_interaction(
            session,
            room,
            profile_id=profile["id"],
            input_type="secret_reply",
            source_id="thread-usage",
        )
    usage = {
        "prompt_tokens": 100,
        "completion_tokens": 20,
        "total_tokens": 120,
    }
    with db_session() as session:
        room = session.get(Room, room_id)
        analytics.attach_llm_usage(
            session,
            room,
            source_id="thread-usage",
            input_type="secret_reply",
            usage=usage,
        )
        analytics.attach_llm_usage(
            session,
            room,
            source_id="thread-usage",
            input_type="secret_open",
            usage=usage,
        )

    rows = _interactions(room_id)
    reply = next(row for row in rows if row.input_type == "secret_reply")
    opened = next(row for row in rows if row.input_type == "secret_open")
    assert reply.llm_calls == 1
    assert reply.total_tokens == 120
    assert opened.llm_calls == 1
    assert opened.total_tokens == 120
    # 暗线 worker 的内容仍然是空的。
    assert reply.action_text == ""
    assert reply.selected_option == ""


def test_analytics_can_be_disabled(monkeypatch) -> None:
    monkeypatch.setattr(settings, "analytics_enabled", False)
    room_id, profile = _room()
    service = GameService()
    service.start(room_id)
    service.act(room_id, "我调查周围", profile_id=profile["id"])

    assert _interactions(room_id) == []

    try:
        service.submit_feedback(
            room_id, profile["id"], "room", str(room_id), "overall", 5
        )
    except GameError as exc:
        assert exc.code == "ANALYTICS_DISABLED"
    else:  # pragma: no cover - 防御性断言
        raise AssertionError("关闭分析后反馈接口应返回 ANALYTICS_DISABLED")
