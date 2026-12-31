import time
from sqlalchemy import select

from app.application.game_service import GameService
from app.application.keeper_policy import keeper_contract
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.application.secret_thread_service import SecretThreadService
from app.application.story_generator_service import StoryGeneratorService
from app.domain.story_graph import available_ending_choices
from app.infrastructure.db.models import Room
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session
from app.infrastructure.llm.base import LLMResult


def _coc_profile() -> dict:
    return next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "coc"
    )


def _sleeper_room(pregen: str = "william_harper") -> tuple[int, dict]:
    profile = _coc_profile()
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="coc7e",
            content_pack_id="core_coc7e",
            module_id="the_sleepless_castle",
            character={"source": "pregen", "id": pregen},
        )
    )
    return room_id, profile


def _build_context(room_id: int, profile_id: int, action: str = "测试"):
    service = GameService()
    with db_session() as session:
        room = service.repo.get_room(session, room_id)
        member = service.repo.get_member_by_profile(session, room_id, profile_id)
        room_character = service.repo.get_room_character_for_member(
            session, room.id, member.id
        )
        ruleset, pack = service._resolve_room_ruleset(session, room)
        ctx = service.context_service.build(
            session,
            room,
            "action",
            action,
            ruleset=ruleset,
            pack=pack,
            phase="plan",
            actor_character=room_character,
            viewer_profile_id=profile_id,
        )
        return ctx, room


def test_sleepless_castle_san_triggers_and_second_ritual_source() -> None:
    from app.infrastructure.content.loader import ContentPackLoader

    module = (
        ContentPackLoader().get("core_coc7e", "1.0.0").module("the_sleepless_castle")
    )
    node_ids = {node["id"] for node in module.data["key_nodes"]}
    triggers = module.data["san_triggers"]
    assert triggers
    for item in triggers:
        assert item["node_id"] in node_ids
        assert item["trigger"]
        assert item["check_kind"] == "sanity"
        assert int(item["failure_loss"]) >= 0
    clues = {item["id"]: item for item in module.data["clues"]}
    assert clues["clue_12"]["source_group"] == "testimony"
    assert clues["clue_12"]["tier"] == "reward"
    ritual = next(
        item
        for item in module.data["conclusions"]
        if item["id"] == "concl_ritual_mechanism"
    )
    timing = next(
        item
        for item in module.data["conclusions"]
        if item["id"] == "concl_bell_timing"
    )
    assert "clue_12" in ritual["evidence_pool"]
    assert "clue_12" in timing["evidence_pool"]
    assert {
        clues[item]["source_group"] for item in ritual["evidence_pool"]
    } >= {"physical", "document", "testimony"}

    endings = {item["id"]: item for item in module.data["endings"]}
    for choice in ("write_after_bell", "write_before_bell", "cut_rope", "stop_writing"):
        ending = next(e for e in endings.values() if e.get("choice") == choice)
        assert ending["choice_narrative"]
    choices = available_ending_choices(
        module.data,
        {
            "flags": [
                "knows_william_source",
                "knows_ritual_mechanism",
                "knows_bell_timing",
            ]
        },
    )
    assert all(item.get("narrative") for item in choices)


def test_context_exposes_keyframe_ledgers_voice_and_worldbook() -> None:
    room_id, profile = _sleeper_room("lucas_fenn")
    ctx, room = _build_context(room_id, profile["id"], "我想找钥匙打开塔楼的门")
    keyframe = ctx["scene_keyframe"]
    assert keyframe["location"]
    assert keyframe["present_characters"]
    assert keyframe["forbidden_reveals"]
    assert keyframe["closing_rule"]
    assert any("脚印" in str(item) for item in keyframe["affordances"])
    assert keyframe["speakers"]

    knowledge = ctx["knowledge_ledger"]
    assert knowledge["boundaries"]
    assert knowledge["character_known"]
    foreshadowing = ctx["foreshadowing_ledger"]
    assert foreshadowing["open_clues"]
    assert foreshadowing["remaining_beats"]

    worldbook = ctx["worldbook"]
    assert any("钥匙" in entry["text"] for entry in worldbook)
    # 未满足 requires_clues 的条目不应注入。
    ctx2, _ = _build_context(room_id, profile["id"], "二十年前发生过什么")
    assert not any(
        "二十年前" in entry["text"] for entry in ctx2["worldbook"]
    )
    with db_session() as session:
        room_row = session.get(Room, room_id)
        state = dict(room_row.state_json or {})
        state["clues"] = ["clue_03"]
        room_row.state_json = state
    ctx3, _ = _build_context(room_id, profile["id"], "二十年前发生过什么")
    assert any("二十年前" in entry["text"] for entry in ctx3["worldbook"])
    assert ctx["memory"]["layers"]["structured_state"]["present"] is True


def test_pacing_clock_advances_on_node_beats() -> None:
    from app.infrastructure.content.loader import ContentPackLoader

    room_id, profile = _sleeper_room()
    service = GameService()
    from tests.test_deterministic_items import _member_ctx

    ctx, room, db = _member_ctx(service, room_id, profile["id"])
    try:
        first = service.tools.execute(
            ctx, "resolve_node", {"node_id": "kn_01", "outcome": "success"}
        )
        assert first["ok"] is True
        assert int(ctx.state.get("world_clock_min", 0)) == 1
        second = service.tools.execute(
            ctx, "resolve_node", {"node_id": "kn_01", "outcome": "success"}
        )
        assert second["ok"] is True
        assert int(ctx.state.get("world_clock_min", 0)) >= 2
    finally:
        db.__exit__(None, None, None)


def test_secret_thread_is_limited_per_node_and_has_default_notice() -> None:
    room_id, profile = _sleeper_room("lucas_fenn")
    service = GameService()
    with db_session() as session:
        room = session.get(Room, room_id)
        member = service.repo.get_member_by_profile(session, room_id, profile["id"])
        rc = service.repo.get_room_character_for_member(session, room.id, member.id)
        sheet = dict(rc.state_json or {})
        sheet["secret_line"] = "我藏起了残页。"
        rc.state_json = sheet
        session.flush()

    service.secret_threads = SecretThreadService()
    with db_session() as session:
        room = session.get(Room, room_id)
        member = service.repo.get_member_by_profile(session, room_id, profile["id"])
        first = service.tools.secret_threads.open_thread(
            session,
            room,
            member,
            {
                "reason": "暗线决定",
                "options": ["承认", "隐瞒"],
                "suggested": "隐瞒",
                "deadline_node_id": "kn_01",
            },
        )
        assert first["opened"] is True
        from app.infrastructure.db.models import SecretThread

        thread = session.scalar(
            select(SecretThread).where(
                SecretThread.room_id == room_id,
                SecretThread.public_id == first["thread_id"],
            )
        )
        assert thread is not None
        thread.status = "resolved"
        session.flush()
        second = service.tools.secret_threads.open_thread(
            session,
            room,
            member,
            {
                "reason": "暗线决定二",
                "options": ["承认", "隐瞒"],
                "suggested": "承认",
                "deadline_node_id": "kn_01",
            },
        )
        assert second["opened"] is False
        assert second["reason"] == "node_limit"
        from app.infrastructure.db.models import Event

        messages = list(
            session.scalars(
                select(Event).where(
                    Event.room_id == room_id,
                    Event.channel == f"gm:{profile['id']}",
                )
            ).all()
        )
        assert any("默认" in str((item.payload_json or {}).get("text", "")) for item in messages)


class RevisionLLM:
    def __init__(self) -> None:
        self.revision_seen = False
        self.calls = 0

    def respond(self, context: dict) -> LLMResult:
        self.calls += 1
        if context.get("phase") == "plan":
            return LLMResult(narration="")
        if context.get("phase") == "start":
            return LLMResult(narration="门廊的雨声很密。")
        if context.get("narration_revision"):
            self.revision_seen = True
            return LLMResult(narration="雨声压低，走廊尽头传来一声轻响。你们准备先看哪边？")
        return LLMResult(narration="你的 HP 变成 99，伤口消失了。")


def test_narration_revision_runs_once_and_recovers() -> None:
    room_id, profile = _sleeper_room()
    llm = RevisionLLM()
    service = GameService(llm=llm)
    service.start(room_id, profile_id=profile["id"])
    service.act(room_id, "我检查自己的伤口", profile_id=profile["id"])
    snapshots = service.list_turn_snapshots(room_id, profile["id"])
    action = next(
        item["payload"]
        for item in snapshots
        if item["payload"].get("entry_kind") == "action"
    )
    validation = action["narration_validation"]
    assert validation["revision"]["attempted"] is True
    assert validation["revision"]["applied"] is True
    assert validation["blocked"] is False
    assert llm.revision_seen is True
    assert "HP 变成 99" not in action["final_narrative"]
    assert action["final_narrative"].rstrip().endswith(("？", "?"))


def test_retrieval_returns_typed_categories() -> None:
    from app.application.retrieval_service import RetrievalService

    room_id, profile = _sleeper_room()
    service = GameService()
    with db_session() as session:
        room = service.repo.get_room(session, room_id)
        for text in ("雨夜里有脚步声", "雨夜里门开了", "雨夜里灯灭了"):
            service.repo.append_event(
                session,
                room,
                "narrative.completed",
                "table",
                "table",
                "ai",
                None,
                {"text": text, "turn_id": "t"},
            )
        service.repo.append_event(
            session,
            room,
            "clue.discovered",
            "table",
            "table",
            "ai",
            None,
            {"clue": {"id": "c1", "text": "雨夜里的线索"}, "source": "test"},
        )
        result = RetrievalService(service.repo).retrieve(
            session, room, "雨夜", scope="gm"
        )
        assert result["items"]
        assert all(item.get("category") for item in result["items"])
        categories = [item["category"] for item in result["items"]]
        assert categories.count("narrative") <= 2


def test_generated_story_nodes_include_scene_cards() -> None:
    generated = StoryGeneratorService().generate(
        ruleset_id="coc7e",
        ruleset_version="1.0",
        character_schema_version="1.0",
        tags=["cosmic_horror", "investigation"],
        difficulty="standard",
        duration_min=30,
        seed=7,
    )
    for node in generated["key_nodes"]:
        card = node["scene_card"]
        assert card["narrative_direction"]
        assert card["scene_setting"]
        assert card["key_points"]
        assert card["tone"]
        assert card["character_state_keyframe"]["beats_required"] >= 2


def test_keeper_mentions_voice_and_state_assets() -> None:
    contract = keeper_contract("coc7e")
    assert any("物品与数值以实时状态为准" in item for item in contract["principles"])


class StreamingLLM:
    def respond(self, context: dict) -> LLMResult:
        return self.respond_stream(context, lambda text: None)

    def respond_stream(self, context: dict, on_delta) -> LLMResult:
        if context.get("phase") == "plan":
            return LLMResult(narration="")
        if context.get("phase") == "start":
            return LLMResult(narration="门廊的雨声很密。")
        text = "雨声压低，走廊尽头传来一声轻响。你们准备先看哪边？"
        on_delta(text[:6])
        on_delta(text[6:])
        return LLMResult(narration=text)


def test_action_supports_streaming_delta_callback() -> None:
    room_id, profile = _sleeper_room()
    service = GameService(llm=StreamingLLM())
    service.start(room_id, profile_id=profile["id"])
    chunks: list[str] = []
    view = service.act(
        room_id,
        "我朝走廊尽头走两步",
        profile_id=profile["id"],
        on_delta=chunks.append,
    )
    assert chunks
    assert "雨声压低" in "".join(chunks)
    assert view is not None


def test_turn_order_initialized_enforced_and_advanced() -> None:
    from app.application.game_service import GameService
    from app.application.room_service import RoomCreateSpec, RoomService
    from app.application.profile_service import ProfileService
    from app.infrastructure.db.models import Profile, Room
    from app.infrastructure.db.repository import GameRepository
    from app.infrastructure.db.session import db_session
    from app.domain.errors import GameError
    from sqlalchemy import select

    def second_profile() -> int:
        with db_session() as session:
            user = GameRepository().get_or_create_demo_user(session)
            profile = session.scalar(
                select(Profile).where(
                    Profile.user_id == user.id, Profile.slot == "test2_turn"
                )
            )
            if profile is None:
                profile = Profile(
                    user_id=user.id,
                    slot="test2_turn",
                    family="coc",
                    display_name="玩家二",
                    preferences_json={},
                    status="active",
                )
                session.add(profile)
                session.flush()
            return profile.id

    host = _coc_profile()
    second = second_profile()
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=host["id"],
            ruleset_id="coc7e",
            content_pack_id="core_coc7e",
            module_id="the_sleepless_castle",
            character={"source": "pregen", "id": "william_harper"},
        )
    )
    RoomService().join_room(room_id, second, {"source": "pregen", "id": "ada_morrow"})
    RoomService().set_ready(room_id, second, True)
    service = GameService()
    service.start(room_id, profile_id=host["id"])
    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
        assert state["turn_order"]
        assert state["turn_member_id"] == state["turn_order"][0]
    try:
        service.act(room_id, "我抢先行动", profile_id=second)
        assert False, "should reject out-of-turn action"
    except GameError as exc:
        assert exc.code == "NOT_YOUR_TURN"
    from app.infrastructure.db.models import Event

    with db_session() as session:
        violations = list(
            session.scalars(
                select(Event).where(
                    Event.room_id == room_id,
                    Event.type == "turn.violation",
                )
            ).all()
        )
        assert len(violations) == 1
        assert (violations[0].payload_json or {}).get("kind") == "out_of_turn"
        assert (violations[0].payload_json or {}).get("expected_member_id") == (
            state["turn_member_id"]
        )
    service.act(room_id, "我查看门厅", profile_id=host["id"])
    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
        assert state["turn_member_id"] == state["turn_order"][1]


def test_optional_vector_retriever_returns_candidates(monkeypatch) -> None:
    from app.application.retrieval_service import (
        LocalHashingVectorRetriever,
        RetrievalService,
    )
    from app.config import settings

    monkeypatch.setattr(settings, "retrieval_vector_enabled", True)
    monkeypatch.setattr(settings, "retrieval_vector_quota", 2)
    # 强制走本地哈希向量，避免测试读取本地 .env 的线上 embedding 配置。
    monkeypatch.setattr(settings, "embedding_api_url", "")
    monkeypatch.setattr(settings, "embedding_model", "")
    room_id, profile = _sleeper_room()
    service = GameService()
    with db_session() as session:
        room = service.repo.get_room(session, room_id)
        service.repo.append_event(
            session,
            room,
            "narrative.completed",
            "table",
            "table",
            "ai",
            None,
            {"text": "雨夜里的脚步声在走廊响起了"},
        )
        retriever = RetrievalService(service.repo)
        assert isinstance(retriever.vector_retriever, LocalHashingVectorRetriever)
        candidates = retriever.vector_retriever.search(
            session, room, "雨夜 走廊", scope="gm", top_k=3
        )
        assert candidates
        assert all("seq" in item and item["score"] > 0 for item in candidates)
        result = retriever.retrieve(session, room, "雨夜 走廊", scope="gm")
        assert result["items"]


def test_streaming_records_first_token_timing() -> None:
    room_id, profile = _sleeper_room()
    service = GameService(llm=StreamingLLM())
    service.start(room_id, profile_id=profile["id"])
    service.act(
        room_id,
        "我朝走廊尽头走两步",
        profile_id=profile["id"],
        on_delta=lambda text: None,
    )
    snapshots = service.list_turn_snapshots(room_id, profile["id"])
    action = next(
        item["payload"]
        for item in snapshots
        if item["payload"].get("entry_kind") == "action"
    )
    timings = action["extra"]["phase_timings_ms"]
    assert "narrate_ms" in timings
    assert "plan_ms" in timings
    assert timings["first_token_ms"] >= timings["plan_ms"]
    assert timings["narrate_first_token_ms"] >= 0
    assert timings["first_token_mode"] == "stream"


class PerspectiveLLM:
    def __init__(self) -> None:
        self.phases: list[str] = []

    def respond(self, context: dict) -> LLMResult:
        phase = str(context.get("phase") or "")
        self.phases.append(phase)
        if phase == "plan":
            return LLMResult(narration="")
        if phase == "start":
            return LLMResult(narration="门厅里点着一盏灯。")
        if phase == "perspective":
            return LLMResult(narration="（第一人称）我贴着墙，听见走廊尽头有人停步。")
        return LLMResult(narration="走廊尽头传来一声轻响。你们准备先看哪边？")


def test_optional_perspective_intermediate_pass(monkeypatch) -> None:
    from app.config import settings

    monkeypatch.setattr(settings, "narration_perspective_intermediate_enabled", True)
    room_id, profile = _sleeper_room()
    llm = PerspectiveLLM()
    service = GameService(llm=llm)
    service.start(room_id, profile_id=profile["id"])
    view = service.act(
        room_id,
        "我独自贴着墙听走廊动静",
        profile_id=profile["id"],
        visibility="solo",
    )
    assert "perspective" in llm.phases
    assert view is not None


def test_cold_archive_is_written_on_end_and_retrieved_in_next_room() -> None:
    from app.infrastructure.db.models import SessionArchive

    room_id, profile = _sleeper_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    service.end(room_id, profile_id=profile["id"])
    with db_session() as session:
        archive = session.scalar(
            select(SessionArchive).where(
                SessionArchive.room_id == room_id,
                SessionArchive.profile_id == profile["id"],
            )
        )
        assert archive is not None
        assert archive.summary
        assert "黑鸦堡" in archive.summary

    new_room_id, same_profile = _sleeper_room()
    ctx, _ = _build_context(new_room_id, same_profile["id"], "我还记得黑鸦堡的旧事")
    assert ctx["world"]["cold_archive"]
    assert any(item["room_id"] == room_id for item in ctx["world"]["cold_archive"])


def test_room_checkpoint_create_and_restore() -> None:
    from app.infrastructure.db.models import Room

    room_id, profile = _sleeper_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    with db_session() as session:
        room = session.get(Room, room_id)
        before = dict(room.state_json or {})
    saved = service.create_checkpoint(room_id, profile["id"], "第一回合前")
    assert saved["checkpoint_id"]
    listed = service.list_checkpoints(room_id, profile["id"])
    assert any(item["checkpoint_id"] == saved["checkpoint_id"] for item in listed)

    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
        state["current_node_id"] = "kn_04"
        state["temp_marker"] = "changed"
        room.state_json = state
    restored = service.restore_checkpoint(
        room_id, profile["id"], saved["checkpoint_id"]
    )
    assert restored is not None
    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
        assert state.get("current_node_id") == before.get("current_node_id")
        assert "temp_marker" not in state


def test_room_chat_marks_ooc_and_stays_out_of_gm_context() -> None:
    room_id, profile = _sleeper_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    service.room_chat(room_id, profile["id"], "我们待会先查地窖。")
    events = service.get_events(room_id)
    chats = [event for event in events if event["type"] == "room.chat"]
    assert chats and chats[-1]["payload"].get("ooc") is True
    with db_session() as session:
        room = service.repo.get_room(session, room_id)
        ruleset, pack = service._resolve_room_ruleset(session, room)
        ctx = service.context_service.build(
            session,
            room,
            "action",
            "我看看四周",
            ruleset=ruleset,
            pack=pack,
            phase="narrate",
            viewer_profile_id=profile["id"],
        )
    assert all(
        "待会先查地窖" not in str(item.get("text") or "")
        for item in ctx.get("messages") or []
    )


def test_gm_turn_approval_queue() -> None:
    from app.application.room_service import RoomCreateSpec, RoomService
    from app.application.profile_service import ProfileService
    from app.infrastructure.db.models import Profile, Room
    from app.infrastructure.db.repository import GameRepository
    from app.infrastructure.db.session import db_session
    from app.domain.errors import GameError
    from sqlalchemy import select

    def second_profile() -> int:
        with db_session() as session:
            user = GameRepository().get_or_create_demo_user(session)
            profile = session.scalar(
                select(Profile).where(
                    Profile.user_id == user.id, Profile.slot == "test2_gmapp"
                )
            )
            if profile is None:
                profile = Profile(
                    user_id=user.id,
                    slot="test2_gmapp",
                    family="custom",
                    display_name="玩家二",
                    preferences_json={},
                    status="active",
                )
                session.add(profile)
                session.flush()
            return profile.id

    from app.infrastructure.content.loader import ContentPackLoader
    import copy

    gm = next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "custom"
    )
    pr_id = second_profile()
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=gm["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            module_id="lighthouse_30",
            character={"source": "pregen", "id": "reporter"},
            dm_mode=True,
            visibility="public",
        )
    )
    RoomService().join_room(room_id, pr_id, {"source": "pregen", "id": "reporter"})
    service = GameService()
    RoomService().set_room_character(
        room_id, pr_id, {"source": "pregen", "id": "reporter"}
    )
    with db_session() as session:
        member = service.repo.get_member_by_profile(session, room_id, pr_id)
        service.decide_member_character(room_id, gm["id"], member.id, approve=True)
    RoomService().set_ready(room_id, pr_id, True)
    service.update_room_settings(room_id, gm["id"], {"gm_approval_enabled": True})
    service.start(room_id, profile_id=gm["id"])

    view = service.act(room_id, "我想推开灯塔的门", profile_id=pr_id)
    pending = view.state.get("pending_gm_approval")
    assert pending and pending["text"] == "我想推开灯塔的门"
    approvals = service.list_gm_approvals(room_id, gm["id"])
    assert approvals and approvals[0]["id"] == pending["id"]
    try:
        service.act(room_id, "我再试一次", profile_id=pr_id)
        assert False, "should block while pending"
    except GameError as exc:
        assert exc.code == "GM_APPROVAL_PENDING"
    decided = service.approve_gm_approval(room_id, gm["id"], pending["id"])
    assert "pending_gm_approval" not in (decided.state or {})
    with db_session() as session:
        room = session.get(Room, room_id)
        assert not (room.state_json or {}).get("pending_gm_approval")

    view2 = service.act(room_id, "我想检查墙上的刻痕", profile_id=pr_id)
    pending2 = view2.state.get("pending_gm_approval")
    rejected = service.reject_gm_approval(room_id, gm["id"], pending2["id"], "暂缓")
    assert "pending_gm_approval" not in (rejected.state or {})


def test_single_player_hooks_exist_for_all_pregens() -> None:
    from app.infrastructure.content.loader import ContentPackLoader

    pack = ContentPackLoader().get("core_coc7e", "1.0.0")
    for pid in ("william_harper", "ada_morrow", "lucas_fenn", "mara_voss"):
        hook = pack.pregens[pid].sheet.get("solo_hook")
        assert isinstance(hook, dict)
        assert hook.get("trigger") and hook.get("private_clue")


class SwipeLLM:
    def respond(self, context: dict) -> LLMResult:
        if context.get("phase") == "plan":
            return LLMResult(narration="")
        if context.get("phase") == "start":
            return LLMResult(narration="门厅里点着一盏灯。")
        if context.get("narration_swipe"):
            return LLMResult(narration="另一版叙述：灯影摇晃，走廊尽头传来轻响。你们准备先看哪边？")
        return LLMResult(narration="雨声里，走廊尽头传来一声轻响。你们准备怎么做？")


def test_swipe_last_narration_keeps_variants_and_state() -> None:
    room_id, profile = _sleeper_room()
    service = GameService(llm=SwipeLLM())
    service.start(room_id, profile_id=profile["id"])
    service.act(room_id, "我看向走廊", profile_id=profile["id"])
    view = service.swipe_last_narration(room_id, profile["id"])
    narrative = next(
        message
        for message in reversed(view.messages)
        if message.kind == "narration"
    )
    assert "另一版叙述" in narrative.text
    events = service.get_events(room_id)
    latest = next(
        event
        for event in reversed(events)
        if event["type"] == "narrative.completed"
    )
    variants = latest["payload"].get("variants") or []
    assert len(variants) == 2
    assert latest["payload"].get("selected_variant_id") == "v1"
    assert all(item.get("state_version") for item in variants)


def test_openai_embedding_retriever_adapter_uses_vectors() -> None:
    from app.application.retrieval_service import OpenAIEmbeddingVectorRetriever

    room_id, profile = _sleeper_room()
    service = GameService()
    with db_session() as session:
        room = service.repo.get_room(session, room_id)
        service.repo.append_event(
            session,
            room,
            "narrative.completed",
            "table",
            "table",
            "ai",
            None,
            {"text": "雨夜的走廊里传来脚步声"},
        )
        retriever = OpenAIEmbeddingVectorRetriever(
            service.repo,
            base_url="http://embedding.invalid",
            api_key="k",
            model="embed",
        )
        retriever._embed = lambda texts: [
            [1.0, 0.0] if "雨夜" in text else [0.0, 1.0] for text in texts
        ]
        candidates = retriever.search(
            session, room, "雨夜", scope="gm", top_k=3
        )
        assert candidates
        assert candidates[0]["score"] > 0


def test_gm_approval_room_setting_exposed() -> None:
    from app.application.room_service import RoomCreateSpec, RoomService

    gm = next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "custom"
    )
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=gm["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            module_id="lighthouse_30",
            character={"source": "pregen", "id": "reporter"},
            dm_mode=True,
        )
    )
    service = GameService()
    assert service.room_settings(room_id, gm["id"])["gm_approval_enabled"] is False
    updated = service.update_room_settings(
        room_id, gm["id"], {"gm_approval_enabled": True}
    )
    assert updated["gm_approval_enabled"] is True


def test_action_option_prefetch_cache_reuses_background_result(monkeypatch) -> None:
    from app.application.action_option_agent import ActionOptionAgent
    from app.config import settings

    monkeypatch.setattr(settings, "llm_provider", "openai_compatible")
    monkeypatch.setattr(settings, "deepseek_api_key", "test-key")
    monkeypatch.setattr(settings, "action_option_agent_enabled", True)
    monkeypatch.setattr(settings, "action_option_prefetch_enabled", True)
    agent = ActionOptionAgent()
    calls = {"count": 0}

    def fake_generate(narration: str) -> dict:
        calls["count"] += 1
        time.sleep(0.02)
        return {
            "summary": "预热摘要",
            "options": ["我检查脚印。", "我问维尔太太。", "我上楼。"],
        }

    import time

    monkeypatch.setattr(agent, "_generate_with_llm", fake_generate)
    future = agent.prefetch("门厅里有湿脚印。")
    assert future is not None
    result = agent.generate(narration="门厅里有湿脚印。")
    assert result["options"] == ["我检查脚印。", "我问维尔太太。", "我上楼。"]
    assert result["summary"] == "预热摘要"
    assert calls["count"] == 1

    # 再次命中缓存，不重复调用模型。
    again = agent.generate(narration="门厅里有湿脚印。")
    assert again["options"] == result["options"]
    assert calls["count"] == 1


def test_action_option_prefetch_disabled_in_mock(monkeypatch) -> None:
    from app.application.action_option_agent import ActionOptionAgent
    from app.config import settings

    monkeypatch.setattr(settings, "llm_provider", "mock")
    agent = ActionOptionAgent()
    assert agent.prefetch("门厅里有湿脚印。") is None
    assert agent.generate(narration="门厅里有湿脚印。") == {}


def test_openai_embedding_retriever_http_payload_and_fallback(monkeypatch) -> None:
    import httpx
    from app.application.retrieval_service import (
        LocalHashingVectorRetriever,
        OpenAIEmbeddingVectorRetriever,
    )

    room_id, profile = _sleeper_room()
    service = GameService()
    with db_session() as session:
        room = service.repo.get_room(session, room_id)
        service.repo.append_event(
            session,
            room,
            "narrative.completed",
            "table",
            "table",
            "ai",
            None,
            {"text": "潮湿的走廊里有脚步声"},
        )
        recorded = {}
        vectors_by_text = {
            "走廊": [1.0, 0.0],
            "潮湿的走廊里有脚步声": [0.9, 0.1],
        }

        class FakeResponse:
            status_code = 200
            def raise_for_status(self):
                return None
            def json(self):
                return {
                    "data": [
                        {"index": index, "embedding": vectors_by_text.get(text, [0.0, 1.0])}
                        for index, text in enumerate(recorded["input"])
                    ]
                }

        class FakeClient:
            def __init__(self, *args, **kwargs):
                pass
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def post(self, url, json=None, headers=None):
                recorded["url"] = url
                recorded["input"] = list(json["input"])
                return FakeResponse()

        monkeypatch.setattr(httpx, "Client", FakeClient)
        retriever = OpenAIEmbeddingVectorRetriever(
            service.repo,
            base_url="https://embed.example/v1",
            api_key="secret",
            model="embed-model",
            fallback=LocalHashingVectorRetriever(service.repo),
        )
        candidates = retriever.search(session, room, "走廊", scope="gm", top_k=3)
        assert recorded["url"] == "https://embed.example/v1/embeddings"
        assert candidates and candidates[0]["score"] > 0

        # 配置完整 URL 时不重复拼接 /embeddings。
        retriever_direct = OpenAIEmbeddingVectorRetriever(
            service.repo,
            base_url="https://embed.example/v1/embeddings",
            api_key="secret",
            model="embed-model",
        )
        retriever_direct.search(session, room, "走廊", scope="gm", top_k=1)
        assert recorded["url"] == "https://embed.example/v1/embeddings"

        # 适配器请求异常时回退本地哈希向量。
        def broken_embed(texts):
            raise RuntimeError("embedding unavailable")

        retriever._embed = broken_embed
        fallback_candidates = retriever.search(session, room, "走廊", scope="gm", top_k=3)
        assert isinstance(fallback_candidates, list)


def test_vale_is_reluctant_to_mention_lost_brother() -> None:
    from app.application.keeper_policy import knowledge_for_trust
    from app.infrastructure.content.loader import ContentPackLoader

    module = (
        ContentPackLoader().get("core_coc7e", "1.0.0").module("the_sleepless_castle")
    )
    npc = module.data["npcs"][0]
    assert "不愿提起" in npc["attitude"]
    assert "弟弟" in npc["attitude"]
    assert "沉默" in npc["voice"]["tone"]
    assert {"旧主人", "二十年前", "艾德蒙", "弟弟"} <= set(npc["reluctance"])
    low = " ".join(knowledge_for_trust(npc, 1))
    assert "二十年前" not in low and "艾德蒙" not in low and "招魂" not in low
    high = " ".join(knowledge_for_trust(npc, 3))
    assert "二十年前" in high and "艾德蒙" in high


def test_swipe_on_opening_without_prior_action() -> None:
    room_id, profile = _sleeper_room()
    service = GameService(llm=SwipeLLM())
    service.start(room_id, profile_id=profile["id"])
    # 刚开局还没有 action.declared，不能因 last_action 为空而 500。
    view = service.swipe_last_narration(room_id, profile["id"])
    assert view is not None
    events = service.get_events(room_id)
    latest = next(
        event for event in reversed(events) if event["type"] == "narrative.completed"
    )
    assert latest["payload"].get("variants")


def test_swipe_variants_do_not_duplicate_in_gm_context() -> None:
    room_id, profile = _sleeper_room()
    service = GameService(llm=SwipeLLM())
    service.start(room_id, profile_id=profile["id"])
    service.act(room_id, "我看向走廊", profile_id=profile["id"])
    with db_session() as session:
        room = service.repo.get_room(session, room_id)
        before_view = service._build_view(session, room, profile_id=profile["id"])
    old_text = next(
        m.text for m in reversed(before_view.messages) if m.kind == "narration"
    )
    # SwipeLLM 的换写结果与原叙事不同。
    service.swipe_last_narration(room_id, profile["id"])
    with db_session() as session:
        room = service.repo.get_room(session, room_id)
        ruleset, pack = service._resolve_room_ruleset(session, room)
        ctx = service.context_service.build(
            session,
            room,
            "action",
            "我继续观察",
            ruleset=ruleset,
            pack=pack,
            phase="narrate",
            viewer_profile_id=profile["id"],
        )
        messages = ctx.get("messages") or []
    texts = [str(item.get("text") or "") for item in messages]
    assert not any(old_text[:30] in text and "另一版叙述" not in text for text in texts)
    assert sum("另一版叙述" in text for text in texts) == 1


def test_world_clock_worker_does_not_double_advance_on_fast_ticks() -> None:
    from app.application.world_clock_service import WorldClockWorker
    from app.infrastructure.db.models import Room

    room_id, profile = _sleeper_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
        state["world_clock_min"] = 0
        state["world_clock_last_tick_at"] = time.time()
        room.state_json = state
    worker = WorldClockWorker(tick_seconds=60, minutes_per_tick=1)
    assert worker.run_once() == 0
    with db_session() as session:
        room = session.get(Room, room_id)
        assert int((room.state_json or {}).get("world_clock_min") or 0) == 0
        state = dict(room.state_json or {})
        state["world_clock_last_tick_at"] = time.time() - 61
        room.state_json = state
    worker.run_once()
    with db_session() as session:
        room = session.get(Room, room_id)
        assert int((room.state_json or {}).get("world_clock_min") or 0) == 1
    # 紧接着再跑一次不满足 tick 间隔，不再推进。
    worker.run_once()
    with db_session() as session:
        room = session.get(Room, room_id)
        assert int((room.state_json or {}).get("world_clock_min") or 0) == 1
