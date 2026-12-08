from sqlalchemy import select

from app.application.context_service import ContextService
from app.application.game_service import GameService
from app.domain.views import MessageView
from app.infrastructure.db.models import RoomCharacter
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session


def test_context_has_world_state_and_recent_messages() -> None:
    service = GameService()
    session = service.create_session()
    service.start(session.session_id)
    service.act(session.session_id, "我撬开地下室铁门")

    repo = GameRepository()
    with db_session() as db:
        room = repo.get_room(db, session.session_id)
        assert room is not None
        context = ContextService(repo).build(db, room, "action", "继续")

    assert context["world"]["current_node"]["id"] == "kn_02"
    assert context["world"]["unresolved_node_ids"] == [
        "kn_02",
        "kn_02b",
        "kn_03",
        "kn_04",
        "kn_05",
    ]
    assert context["world"]["discovered_clues"][0]["id"] == "clue_01"
    assert context["state"]["resolved_nodes"] == ["kn_01"]
    assert context["story_bible"]["resolved_beats"] == ["地下室铁门"]
    assert context["story_bible"]["remaining_beats"]
    assert context["story_bible"]["current_objective"]
    assert context["context_meta"]["included_messages"] <= 12
    assert context["context_meta"]["message_budget_chars"] == 3000


def test_message_budget_truncates_oldest() -> None:
    repo = GameRepository()
    service = ContextService(repo, recent_limit=10, char_budget=120)
    messages = [
        MessageView(
            id=index,
            role="GM",
            kind="narration",
            text="x" * 100,
            created_at="",
        )
        for index in range(5)
    ]
    fitted, meta = service._fit_messages(messages)
    assert meta["truncated"] is True
    assert len(fitted) <= 2
    assert fitted[-1]["text"].startswith("x")


def test_dedupe_retrieval_preserves_raw_hit_count() -> None:
    """被最近消息覆盖也算 RAG 命中，raw_count 不能变成 0。"""
    text = "钟楼门上有抓痕"
    retrieval = {
        "count": 1,
        "items": [{"seq": 3, "text": text, "score": 10.0}],
    }
    recent = [MessageView(id=1, role="GM", kind="narration", text=text, created_at="")]
    result = ContextService._dedupe_retrieval(retrieval, recent)
    assert result["raw_count"] == 1
    assert result["deduped"] == 1
    assert result["count"] == 0
    assert result["items"] == []


def test_older_messages_are_digested_not_full() -> None:
    repo = GameRepository()
    service = ContextService(
        repo,
        recent_limit=8,
        char_budget=3000,
        recent_full_messages=4,
        digest_chars=40,
    )
    messages = [
        MessageView(
            id=index,
            role="GM",
            kind="narration",
            text="长" * 200,
            created_at="",
        )
        for index in range(8)
    ]
    fitted, meta = service._fit_messages(messages)
    assert meta["full_messages"] == 4
    assert meta["digest_messages"] == 4
    assert [item.get("digest") for item in fitted[:4]] == [True] * 4
    assert all(len(item["text"]) <= 41 for item in fitted[:4])
    assert all("digest" not in item for item in fitted[4:])


def test_start_context_has_no_tool_catalog() -> None:
    service = GameService()
    session = service.create_session()
    repo = GameRepository()
    with db_session() as db:
        room = repo.get_room(db, session.session_id)
        assert room is not None
        context = ContextService(repo).build(db, room, "start", "", phase="start")
    assert context["ruleset"]["tool_catalog"] == []


def test_retrieval_dedupes_text_already_in_recent_messages() -> None:
    retrieval = {
        "items": [
            {"seq": 1, "text": "你推开门，里面很暗。"},
            {"seq": 2, "text": "远处传来脚步声。"},
        ],
        "count": 2,
    }
    recent = [
        MessageView(
            id=1,
            role="GM",
            kind="narration",
            text="你推开门，里面很暗。",
            created_at="",
        )
    ]
    deduped = ContextService._dedupe_retrieval(retrieval, recent)
    assert deduped["count"] == 1
    assert deduped["deduped"] == 1
    assert deduped["items"][0]["seq"] == 2


def test_trim_memory_keeps_newest_within_budget() -> None:
    items = [
        {"seq": 1, "text": "旧" * 100},
        {"seq": 2, "text": "中" * 100},
        {"seq": 3, "text": "新" * 100},
    ]

    kept, meta = ContextService._trim_memory(items, 260)

    assert kept[-1] == items[-1]
    assert len(kept) <= len(items)
    assert meta["trimmed"] >= 1
    assert meta["chars"] > 0


def test_context_meta_reports_required_fact_sources() -> None:
    service = GameService()
    session = service.create_session()
    service.start(session.session_id)
    service.act(session.session_id, "我撬开地下室铁门")
    repo = GameRepository()
    with db_session() as db:
        room = repo.get_room(db, session.session_id)
        context = ContextService(repo).build(db, room, "action", "继续")

    sources = context["context_meta"]["required_fact_sources"]
    assert set(sources) == {"messages", "retrieval", "node"}
    assert all(isinstance(value, int) for value in sources.values())
    if context["required_facts"]:
        assert isinstance(context["required_facts"][0]["sources"], list)


def test_redact_retrieval_replaces_private_terms() -> None:
    secret = "我曾在灯塔下埋了一个人"
    retrieval = {
        "count": 1,
        "items": [{"seq": 1, "text": f"有人低声说：{secret}"}],
    }

    result = ContextService._redact_retrieval(retrieval, [secret])

    assert result["redacted"] == 1
    assert secret not in result["items"][0]["text"]
    assert result["items"][0]["redacted"] is True
    assert "……" in result["items"][0]["text"]


def test_context_redacts_character_secret_before_generation() -> None:
    service = GameService()
    created = service.create_session()
    service.start(created.session_id)
    repo = GameRepository()
    secret = "我曾在灯塔下埋了一个人"

    with db_session() as db:
        room = repo.get_room(db, created.session_id)
        assert room is not None
        member = db.scalars(
            select(RoomCharacter).where(RoomCharacter.room_id == room.id)
        ).first()
        assert member is not None
        state = dict(member.state_json or {})
        state["secret_line"] = secret
        member.state_json = state
        repo.append_event(
            db,
            room,
            "narrative.completed",
            "table",
            "table",
            "ai",
            None,
            {"text": f"有人低声说：{secret}，随后离开。"},
        )
        # 追加一条更新的公开事件，模拟“秘密台词已经发生，不是当前行动”。
        repo.append_event(
            db,
            room,
            "narrative.completed",
            "table",
            "table",
            "ai",
            None,
            {"text": "雨声更密了，远处的钟楼没有亮灯。"},
        )

    with db_session() as db:
        room = repo.get_room(db, created.session_id)
        context = ContextService(repo).build(db, room, "action", "有人低声说了什么")

    items = context["retrieval"]["items"]
    assert context["retrieval"]["redacted"] >= 1
    assert all(secret not in item["text"] for item in items)
    assert context["context_meta"]["retrieval_redacted"] >= 1
    # 最近消息同样先脱敏；事件与消息去重后，检索项可能为空。
    assert context["context_meta"]["messages_redacted"] >= 1
    assert context["context_meta"]["private_terms_count"] >= 1
    assert all(
        secret not in str(message.get("text") or "") for message in context["messages"]
    )
