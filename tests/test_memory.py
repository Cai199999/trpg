from app.application.context_service import ContextService
from app.application.game_service import GameService
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session


def _build_context(session_id: int) -> dict:
    repo = GameRepository()
    with db_session() as db:
        room = repo.get_room(db, session_id)
        assert room is not None
        return ContextService(repo).build(db, room, "action", "继续")


def test_key_node_creates_memory_highlight() -> None:
    service = GameService()
    created = service.create_session()
    service.start(created.session_id)
    service.act(created.session_id, "我撬开地下室铁门")

    events = service.get_events(created.session_id)
    assert any(event["type"] == "memory.highlight" for event in events)

    context = _build_context(created.session_id)
    kinds = [item["kind"] for item in context["memory"]["highlights"]]
    assert "key_node" in kinds


def test_eight_turns_create_summary() -> None:
    service = GameService()
    created = service.create_session()
    service.start(created.session_id)
    for _ in range(8):
        service.act(created.session_id, "我四处看看")

    events = service.get_events(created.session_id)
    assert any(event["type"] == "memory.summary" for event in events)

    context = _build_context(created.session_id)
    assert context["memory"]["summaries"]
    assert "当前目标" in context["memory"]["summaries"][-1]["text"]
    assert context["state"]["turn_count"] == 8
