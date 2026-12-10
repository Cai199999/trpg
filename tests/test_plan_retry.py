from sqlalchemy import select

from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.infrastructure.db.models import Event, TurnSnapshot
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session
from app.infrastructure.llm.base import LLMResult


class BadThenGoodLLM:
    """第一次计划漏参数，收到 retry_hint 后给出合法调用。"""

    def __init__(self) -> None:
        self.plan_calls = 0
        self.retry_seen = False

    def respond(self, context: dict) -> LLMResult:
        if context.get("phase") == "plan":
            self.plan_calls += 1
            if context.get("retry_hint"):
                self.retry_seen = True
                return LLMResult(
                    narration="",
                    tool_calls=[
                        {
                            "tool": "coc_check",
                            "args": {"kind": "skill", "skill": "spot_hidden"},
                        }
                    ],
                )
            return LLMResult(
                narration="",
                # 故意漏掉 ask_player 必填参数，触发可重规划的工具失败。
                tool_calls=[{"tool": "ask_player", "args": {}}],
            )
        return LLMResult(narration="你俯身查看门板。")


def _coc_room() -> tuple[int, dict]:
    profile = next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "coc"
    )
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="coc7e",
            content_pack_id="core_coc7e",
            module_id="the_thirteenth_bell",
            character={"source": "pregen", "id": "reporter"},
        )
    )
    return room_id, profile


def test_should_retry_plan_only_for_retryable_all_failures() -> None:
    service = GameService()
    assert service._should_retry_plan([]) is False
    assert (
        service._should_retry_plan([{"tool": "coc_check", "ok": True, "error": None}])
        is False
    )
    assert (
        service._should_retry_plan(
            [{"tool": "coc_check", "ok": False, "error": "工具参数非法：x"}]
        )
        is True
    )
    assert (
        service._should_retry_plan(
            [{"tool": "use_item", "ok": False, "error": "道具不存在"}]
        )
        is False
    )


def test_plan_retry_recovers_from_empty_tool_args() -> None:
    room_id, profile = _coc_room()
    llm = BadThenGoodLLM()
    service = GameService(llm=llm)
    service.start(room_id, profile_id=profile["id"])

    service.act(room_id, "我调查门板上的抓痕", profile_id=profile["id"])

    assert llm.retry_seen is True
    assert llm.plan_calls >= 2

    repo = GameRepository()
    with db_session() as db:
        room = repo.get_room(db, room_id)
        events = repo.list_events(db, room.id)
        snapshot = db.scalars(
            select(TurnSnapshot)
            .where(TurnSnapshot.room_id == room.id)
            .order_by(TurnSnapshot.id.desc())
        ).first()

    failed_messages = [
        event
        for event in events
        if event["type"] == "system.message"
        and "工具 ask_player 失败"
        in str((event.get("payload") or {}).get("text") or "")
    ]
    assert failed_messages == []
    assert snapshot is not None
    payload = dict(snapshot.payload_json or {})
    assert (payload.get("extra") or {}).get("plan_retry")


def test_plan_retry_hint_lists_tool_errors() -> None:
    hint = GameService._plan_retry_hint(
        [{"tool": "ask_player", "ok": False, "error": "缺少 question"}]
    )
    assert "ask_player" in hint
    assert "缺少 question" in hint
    assert "空数组" in hint
