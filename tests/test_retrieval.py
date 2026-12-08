from types import SimpleNamespace

from app.application.game_service import GameService
from app.application.retrieval_service import RetrievalService
from app.config import settings
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session


def _played_session() -> tuple[GameService, int]:
    service = GameService()
    created = service.create_session()
    service.start(created.session_id)
    service.act(created.session_id, "我撬开地下室铁门")
    return service, created.session_id


def test_reference_query_recalls_recent_narration() -> None:
    """“你刚才说门后有什么”应检索到上一段 GM 叙事。"""
    service, session_id = _played_session()

    result = service.recall(session_id, "你刚才说门后有什么")

    assert result["is_reference"] is True
    assert result["count"] >= 1
    texts = [item["text"] for item in result["items"]]
    assert any("门后" in text for text in texts)
    assert any(item["type"] == "narrative.completed" for item in result["items"])


def test_reference_query_without_content_still_returns_recent_dialogue() -> None:
    """“刚才你说什么”没有关键词，也要回看最近一轮对话。"""
    service, session_id = _played_session()

    result = service.recall(session_id, "刚才你说什么")

    assert result["is_reference"] is True
    assert result["count"] >= 1
    roles = {item["role"] for item in result["items"]}
    assert "GM" in roles


def test_keyword_query_finds_clue_narration() -> None:
    service = GameService()
    created = service.create_session()
    service.start(created.session_id)
    service.act(created.session_id, "我调查守塔人的日志")

    result = service.recall(created.session_id, "日志")

    assert result["is_reference"] is False
    assert any("日志" in item["text"] for item in result["items"])


def test_player_scope_excludes_dm_secret_events() -> None:
    service, session_id = _played_session()
    repo = GameRepository()
    with db_session() as db:
        room = repo.get_room(db, session_id)
        assert room is not None
        # 写入一条 DM 频道秘密叙事，玩家检索不应看到。
        repo.append_event(
            db,
            room,
            "narrative.completed",
            "dm",
            "dm",
            "ai",
            None,
            {"text": "秘密：旧神在海底醒来，灯灭就是召唤"},
        )
        player_result = RetrievalService(repo).retrieve(
            db, room, "旧神", scope="player"
        )
        gm_result = RetrievalService(repo).retrieve(db, room, "旧神", scope="gm")

    assert player_result["count"] == 0
    assert gm_result["count"] >= 1
    assert all("旧神" not in item["text"] for item in player_result["items"])


def test_recall_endpoint_is_player_scope(client) -> None:
    created = client.post("/api/v1/demo/sessions").json()
    session_id = created["session_id"]
    client.post(f"/api/v1/sessions/{session_id}/start")
    client.post(
        f"/api/v1/sessions/{session_id}/actions",
        json={"text": "我撬开地下室铁门"},
    )

    response = client.get(
        f"/api/v1/sessions/{session_id}/recall", params={"q": "刚才门后有什么"}
    )

    assert response.status_code == 200
    body = response.json()
    assert body["scope"] == "player"
    assert body["is_reference"] is True
    assert body["count"] >= 1
    assert all(item["type"] != "node.resolved" for item in body["items"])


def test_single_char_fallback_rescues_lexical_gap() -> None:
    """“钟室”与“钟楼/黑影”没有共同 bigram，单字兜底仍应召回。"""
    service = GameService()
    created = service.create_session()
    repo = GameRepository()
    with db_session() as db:
        room = repo.get_room(db, created.session_id)
        assert room is not None
        repo.append_event(
            db,
            room,
            "narrative.completed",
            "table",
            "table",
            "ai",
            None,
            {"text": "钟楼的黑影压在头顶，铜壁泛着冷光。"},
        )
        result = RetrievalService(repo).retrieve(db, room, "钟室里的影子", scope="gm")

    assert result["fallback"] is True
    assert result["count"] >= 1
    assert any("钟楼" in item["text"] for item in result["items"])


def test_bm25_prefers_repeated_term_and_long_document() -> None:
    service = RetrievalService(GameRepository())
    events = [
        SimpleNamespace(seq=1, payload_json={"text": "门后 门后 门后 有抓痕"}),
        SimpleNamespace(seq=2, payload_json={"text": "门后有抓痕"}),
        SimpleNamespace(seq=3, payload_json={"text": "钟楼外面在下雨"}),
    ]
    scores = service._bm25_scores(events, {"门后", "抓痕"})

    assert scores[1] > scores[2]
    assert 3 not in scores


def test_dynamic_top_k_scales_with_query_length() -> None:
    service, session_id = _played_session()

    short = service.recall(session_id, "日志")
    long = service.recall(
        session_id, "我调查钟楼门上的抓痕，上楼查看钟室里的影子，再割断钟绳"
    )

    assert short["top_k"] == settings.retrieval_top_k - 1
    assert long["top_k"] == settings.retrieval_top_k + 1


def test_explicit_top_k_overrides_dynamic() -> None:
    service, session_id = _played_session()
    repo = GameRepository()
    with db_session() as db:
        room = repo.get_room(db, session_id)
        assert room is not None
        result = RetrievalService(repo, top_k=2).retrieve(db, room, "日志", scope="gm")

    assert result["top_k"] == 2
    assert result["count"] <= 2


def test_long_query_filters_single_common_bigram() -> None:
    service, session_id = _played_session()
    repo = GameRepository()
    with db_session() as db:
        room = repo.get_room(db, session_id)
        assert room is not None
        repo.append_event(
            db,
            room,
            "narrative.completed",
            "table",
            "table",
            "ai",
            None,
            {"text": "最后，雨停了。"},
        )
        result = RetrievalService(repo).retrieve(
            db, room, "我割断最后一根钟绳", scope="gm"
        )

    # 只共享“最后”一个公共 bigram 的旧事件不应被注入。
    assert all("雨停了" not in item["text"] for item in result["items"])


def test_retrieval_tags_recent_source_for_reference_query() -> None:
    service, session_id = _played_session()

    result = service.recall(session_id, "刚才你说什么")

    assert result["sources"].get("recent", 0) >= 1
    assert any(item["source"] == "recent" for item in result["items"])


class _FakeVector:
    def __init__(self, seq: int) -> None:
        self.seq = seq
        self.calls = 0

    def search(self, session, room, query, scope, top_k):
        self.calls += 1
        return [{"seq": self.seq, "score": 9.0}]


def test_vector_retriever_is_opt_in_and_quota_bound(monkeypatch) -> None:
    service, session_id = _played_session()
    repo = GameRepository()
    with db_session() as db:
        room = repo.get_room(db, session_id)
        assert room is not None
        event = repo.append_event(
            db,
            room,
            "narrative.completed",
            "table",
            "table",
            "ai",
            None,
            {"text": "墙角的铜钟刻着陌生符号。"},
        )
        fake = _FakeVector(event.seq)
        retriever = RetrievalService(repo, vector_retriever=fake)

        disabled = retriever.retrieve(db, room, "日志", scope="gm")
        assert fake.calls == 0
        assert "vector" not in disabled["sources"]

        monkeypatch.setattr(settings, "retrieval_vector_enabled", True)
        enabled = retriever.retrieve(db, room, "日志", scope="gm")

    assert fake.calls == 1
    assert enabled["sources"].get("vector", 0) == 1
    assert any(item["source"] == "vector" for item in enabled["items"])
