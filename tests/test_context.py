from app.application.context_service import ContextService
from app.application.game_service import GameService
from app.domain.views import MessageView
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
