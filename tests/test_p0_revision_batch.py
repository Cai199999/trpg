"""P0 修订回归：多人 party 注入、gm_truth、线索来源元数据、兜底结局收束。"""

from __future__ import annotations

import copy

from sqlalchemy import select

from app.application.context_service import ContextService
from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.application.story_generator_service import StoryGeneratorService
from app.domain.story_blueprint import (
    check_projection_drift,
    create_story_blueprint,
    project_blueprint_to_run_sheet,
)
from app.domain.story_graph import normalize_generated_outline
from app.domain.story_inputs import (
    ADVENTURE_LLM_PROMPT_MAX_CHARS,
    ADVENTURE_PREMISE_MAX_CHARS,
    ADVENTURE_STORAGE_MAX_CHARS,
    clip_adventure,
)
from app.domain.story_truth import validate_clues_against_gm_truth
from app.application.replan_service import materialize_recovery_node
from app.infrastructure.content.loader import ContentPackLoader
from app.infrastructure.db.models import Profile, Room
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session
from app.infrastructure.llm.base import LLMResult


def _generated(**overrides) -> dict:
    kwargs = {
        "ruleset_id": "custom_d100",
        "ruleset_version": "2.0",
        "character_schema_version": "2.0",
        "tags": ["urban_legend", "investigation", "dark"],
        "difficulty": "standard",
        "duration_min": 30,
        "adventure": "海边的雾夜灯塔附近连续有人失踪，调查者需要在潮水涨满前查清真相",
        "character": {
            "name": "记者",
            "important_person": "失踪的守塔人",
            "meaningful_place": "海边的旧灯塔",
            "precious_item": "采访笔记本",
        },
        "seed": 3,
    }
    kwargs.update(overrides)
    return StoryGeneratorService().generate(**kwargs)


class _QuietLLM:
    def respond(self, context: dict) -> LLMResult:
        if context.get("phase") == "start":
            return LLMResult(narration="雨声敲在灯塔的门上。你下一步做什么？")
        if context.get("phase") == "ending":
            return LLMResult(narration="潮声退去，这段调查在此收束。")
        return LLMResult(narration="灯塔里只剩下风声。你下一步做什么？")


class _ResolveCurrentLLM:
    """按上下文当前节点返回 resolve_node 的确定性假模型。"""

    def respond(self, context: dict) -> LLMResult:
        if context.get("phase") == "plan":
            world = context.get("world") or {}
            node = world.get("current_node") or {}
            node_id = str(node.get("id") or "")
            return LLMResult(
                narration="",
                tool_calls=[
                    {
                        "tool": "check_skill",
                        "args": {"skill": "investigation", "difficulty": "regular"},
                    },
                    {
                        "tool": "resolve_node",
                        "args": {"node_id": node_id, "outcome": "success"},
                    },
                ],
            )
        if context.get("phase") == "ending":
            return LLMResult(narration="潮声退去，故事在这里完整收束。")
        if context.get("phase") == "start":
            return LLMResult(narration="雨夜里的灯塔亮着微光。你下一步做什么？")
        return LLMResult(narration="你继续追查。你下一步做什么？")


def _custom_profile() -> dict:
    return next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "custom"
    )


def _second_profile() -> int:
    with db_session() as session:
        user = GameRepository().get_or_create_demo_user(session)
        profile = session.scalar(
            select(Profile).where(
                Profile.user_id == user.id, Profile.slot == "test2_p0"
            )
        )
        if profile is None:
            profile = Profile(
                user_id=user.id,
                slot="test2_p0",
                family="custom",
                display_name="玩家二",
            )
            session.add(profile)
            session.flush()
        return profile.id


def _generated_room(profile_id: int | None = None) -> tuple[int, dict]:
    profile = _custom_profile()
    owner_id = profile_id or profile["id"]
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=owner_id,
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            story_source="generated",
            tags=["urban_legend", "investigation", "dark"],
            adventure="海边的雾夜灯塔附近连续有人失踪，调查者需要在潮水涨满前查清真相",
            character={"source": "pregen", "id": "reporter"},
        )
    )
    return room_id, profile


def test_generated_story_forces_gm_truth_and_truth_gated_ending() -> None:
    sheet = _generated()
    assert sheet["gm_truth"]
    assert "失踪并非意外" in sheet["gm_truth"]
    assert sheet["gm_truth_validation"]["anchor_rate"] == 1.0
    assert sheet["gm_truth_validation"]["gm_truth_present"] is True
    # NPC 秘密与真相一致，而不是只复述旧模板。
    assert "失踪并非意外" in sheet["npcs"][0]["secret"]
    assert sheet["case_facts"]["motive"] in sheet["npcs"][0]["secret"]
    # 真结局由真相结论旗标把关。
    ending_true = next(e for e in sheet["endings"] if e["id"] == "ending_true")
    assert ending_true["truth_ref"] == "gm_generated_truth"
    assert "flag:knows_generated_source" in ending_true["condition"]["all"]
    # 蓝图往返保留 gm_truth，投影无漂移。
    blueprint = create_story_blueprint(sheet, source="generated", status="approved")
    assert blueprint["stages"]["outline"]["content"]["gm_truth"] == sheet["gm_truth"]
    projected = project_blueprint_to_run_sheet(blueprint)
    assert projected["gm_truth"] == sheet["gm_truth"]
    assert check_projection_drift(blueprint, {**sheet, "blueprint": blueprint}) == []
    # 运行时 recovery 节点物化后，不应被误报为蓝图漂移。
    with_recovery = copy.deepcopy(sheet)
    source = with_recovery["key_nodes"][0]
    target = source["links"][0]["to"]
    node = materialize_recovery_node(
        with_recovery,
        source,
        {"to": target},
        reason="guide_attempts_exhausted",
        clock_min=5,
        max_nodes=2,
        turn_id="t-p0",
    )
    assert node is not None
    assert check_projection_drift(blueprint, {**with_recovery, "blueprint": blueprint}) == []


def test_layered_outline_accepts_model_truth_and_fills_missing_truth() -> None:
    seen_model_truth: list[str] = []

    def fake_llm(stage: str, upstream: dict, request: dict) -> dict:
        if stage == "outline":
            seen_model_truth.append("ok")
            return {"gm_truth": "模型生成的内部真相：旧案被人刻意改写。"}
        return {}

    story = StoryGeneratorService().generate_layered_story(
        llm_call=fake_llm,
        model="fake-stage-model",
        ruleset_id="custom_d100",
        ruleset_version="2.0",
        character_schema_version="2.0",
        tags=["urban_legend", "investigation", "dark"],
        difficulty="standard",
        duration_min=30,
        seed=17,
    )
    assert seen_model_truth
    assert story["gm_truth"] == "模型生成的内部真相：旧案被人刻意改写。"

    outline = {
        "case_facts": {
            "subject": "失踪者",
            "place": "旧灯塔",
            "item": "铜钥匙",
            "time_anchor": "昨夜",
            "motive": "有人掩盖旧案",
            "cause": "失踪者被转移",
        },
        "clues": [
            {
                "id": "clue_01",
                "text": "旧灯塔里找到铜钥匙。",
                "critical_detail": "铜钥匙与失踪者有关。",
                "source_group": "physical",
            }
        ],
    }
    normalized = normalize_generated_outline(outline)
    assert normalized["gm_truth"]
    assert "失踪者" in normalized["gm_truth"]
    clue = normalized["clues"][0]
    assert clue["source_note"]
    assert len(clue["reveal_terms"]) >= 1
    verdict = validate_clues_against_gm_truth(normalized)
    assert verdict["gm_truth_present"] is True
    assert verdict["unanchored_clue_ids"] == []


def test_multiplayer_party_injected_at_generation_and_finalize() -> None:
    # 生成器级：所有玩家卡一起进入 premise / 案件锚点 / 世界书。
    sheet = StoryGeneratorService().generate(
        ruleset_id="custom_d100",
        ruleset_version="2.0",
        character_schema_version="2.0",
        tags=["urban_legend", "investigation", "dark"],
        difficulty="standard",
        duration_min=30,
        character={
            "name": "第一调查员",
            "important_person": "第一人的旧友",
            "meaningful_place": "第一人的老家",
            "precious_item": "第一人的怀表",
        },
        party=[
            {
                "name": "第一调查员",
                "important_person": "第一人的旧友",
                "meaningful_place": "第一人的老家",
                "precious_item": "第一人的怀表",
            },
            {
                "name": "第二调查员",
                "important_person": "第二人的姐姐",
                "meaningful_place": "第二人的海边屋",
                "precious_item": "第二人的口琴",
            },
        ],
        seed=11,
    )
    assert "第二调查员" in sheet["premise"]
    assert "第二人的姐姐" in sheet["premise"]
    assert len(sheet["party_members"]) == 2
    worldbook_text = " ".join(item["text"] for item in sheet["worldbook"])
    assert "第二人的姐姐" in worldbook_text
    assert "第二人的口琴" in worldbook_text

    # 房间 finalize 级：第二玩家在 join 后才进入生成，不能仍只取第一玩家。
    host_profile_id = _second_profile()
    second_profile_id = _custom_profile()["id"]
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=host_profile_id,
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            story_source="generated",
            tags=["urban_legend", "investigation", "dark"],
            character={"source": "pregen", "id": "reporter"},
        )
    )
    second_sheet = copy.deepcopy(
        ContentPackLoader().get("custom_lighthouse").pregens["reporter"].sheet
    )
    second_sheet["name"] = "第二调查员"
    second_sheet["important_person"] = "第二人的姐姐"
    second_sheet["meaningful_place"] = "第二人的海边屋"
    second_sheet["precious_item"] = "第二人的口琴"
    RoomService().join_room(
        room_id,
        second_profile_id,
        {"source": "inline", "sheet": second_sheet},
    )
    RoomService().set_ready(room_id, second_profile_id, True)
    service = GameService(llm=_QuietLLM())
    service.start(room_id, profile_id=host_profile_id)
    with db_session() as session:
        room = session.get(Room, room_id)
        assert room is not None
        run_sheet = dict(room.run_sheet_json or {})
        assert room.state_json.get("story_stage") == "final"
    assert "第二调查员" in run_sheet["premise"]
    assert "第二人的姐姐" in run_sheet["premise"]
    assert len(run_sheet.get("party_members") or []) == 2
    assert "第二人的口琴" in " ".join(
        item["text"] for item in run_sheet.get("worldbook") or []
    )


def test_generated_clue_source_metadata_is_generated_and_consumed() -> None:
    sheet = _generated(character_schema_version="2.0")
    clues = sheet["clues"]
    assert all(clue.get("source_note") for clue in clues)
    assert all(clue.get("reveal_terms") for clue in clues)
    testimony = next(clue for clue in clues if clue.get("source_npc"))
    assert testimony["source_npc"] == "informant"
    document = next(clue for clue in clues if clue.get("requires_item"))
    assert document["requires_item"] == "现场的物证"
    assert all(clue.get("source_group") for clue in clues)

    room_id, profile = _generated_room()
    service = GameService(llm=_QuietLLM())
    service.start(room_id, profile_id=profile["id"])
    with db_session() as session:
        room = service.repo.get_room(session, room_id)
        member = service.repo.get_member_by_profile(session, room_id, profile["id"])
        ruleset, pack = service._resolve_room_ruleset(session, room)
        ctx = service._tool_context(session, room, member, ruleset, pack)
        room_clues = [
            item for item in (room.run_sheet_json or {}).get("clues") or []
            if isinstance(item, dict)
        ]
        room_testimony = next(
            item for item in room_clues if item.get("source_npc")
        )
        room_document = next(
            item for item in room_clues if item.get("requires_item")
        )
        ctx.action = "我环顾四周"
        ok, reason = service.tools._clue_source_ready(
            ctx, room_testimony, dict(room.state_json or {}), "success"
        )
        assert ok is False and "知情者" in reason
        ctx.action = "我向知情者询问线索"
        ok, reason = service.tools._clue_source_ready(
            ctx, room_testimony, dict(room.state_json or {}), "success"
        )
        assert ok is True, reason

        ok, reason = service.tools._clue_source_ready(
            ctx, room_document, dict(room.state_json or {}), "success"
        )
        assert ok is False and "现场的物证" in reason

        # 强制当前节点到线索所在节点，检查上下文来源可见性与 reveal_terms 注入。
        state = dict(room.state_json or {})
        state["current_node_id"] = room_testimony["node_id"]
        room = service.repo.update_state(session, room, state) or room
        context = ContextService(service.repo).build(
            session,
            room,
            "action",
            "我向知情者询问线索",
            ruleset=ruleset,
            pack=pack,
            viewer_profile_id=profile["id"],
        )
    node_ctx = (context.get("world") or {}).get("current_node") or {}
    details = node_ctx.get("clue_details") or []
    assert details
    item = next(d for d in details if d["id"] == room_testimony["id"])
    assert item["source_npc"] == "informant"
    assert item["source_note"]
    assert item["reveal_terms"] == room_testimony["reveal_terms"]
    visibility = context["context_meta"]["clue_source_visibility"]
    assert visibility["current_node_clues"] >= 1
    assert visibility["source_visible_rate"] == 1.0


def test_generated_ending_fallback_closes_room_end_to_end() -> None:
    room_id, profile = _generated_room()
    service = GameService(llm=_ResolveCurrentLLM())
    service.start(room_id, profile_id=profile["id"])
    with db_session() as session:
        room = session.get(Room, room_id)
        run_sheet = copy.deepcopy(room.run_sheet_json or {})
        # 模拟“没有任何预设结局可用/匹配”的兜底场景；运行时必须生成并完整收束。
        run_sheet["endings"] = []
        run_sheet["generated_ending"] = {
            "title": "灯塔下的收束",
            "summary": "调查在潮水退去前结束，真相留在了灯塔里。",
            "epilogue": "雨停了，你们带着各自的答案离开。",
        }
        final_node = next(
            node for node in run_sheet["key_nodes"] if not node.get("links")
        )
        final_node["beats_required"] = 1
        state = dict(room.state_json or {})
        state["current_node_id"] = final_node["id"]
        state["node_beats"] = {final_node["id"]: 1}
        state["resolved_nodes"] = [
            node["id"]
            for node in run_sheet["key_nodes"]
            if node["id"] != final_node["id"]
        ]
        room.run_sheet_json = run_sheet
        service.repo.update_state(session, room, state)

    service.act(room_id, "我面对眼前的结局", profile_id=profile["id"])

    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
        assert room.status == "ended"
        assert state["ending_id"] == "ending_generated"
        assert state["ending_kind"] == "generated"
        assert state["ending_title"] == "灯塔下的收束"
    events = service.get_events(room_id)
    ending_event = next(e for e in events if e["type"] == "ending.reached")
    assert ending_event["payload"]["kind"] == "generated"
    assert ending_event["payload"]["ending_id"] == "ending_generated"
    assert ending_event["payload"]["title"] == "灯塔下的收束"
    assert ending_event["payload"]["epilogue"] == "雨停了，你们带着各自的答案离开。"
    narrative = [e for e in events if e["type"] == "narrative.completed"]
    assert narrative
    assert "收束" in (narrative[-1]["payload"].get("text") or "")


def test_adventure_truncation_constants_are_stage_specific() -> None:
    raw = "灯" * 1200
    assert ADVENTURE_STORAGE_MAX_CHARS == 1000
    assert ADVENTURE_LLM_PROMPT_MAX_CHARS == 500
    assert ADVENTURE_PREMISE_MAX_CHARS == 300
    assert len(clip_adventure(raw, limit=ADVENTURE_STORAGE_MAX_CHARS)) == 1000
    assert len(clip_adventure(raw, limit=ADVENTURE_LLM_PROMPT_MAX_CHARS)) == 500
    assert len(clip_adventure(raw, limit=ADVENTURE_PREMISE_MAX_CHARS)) == 300
    sheet = _generated(adventure=raw)
    assert "灯" * 300 in sheet["premise"]
    assert "灯" * 301 not in sheet["premise"]
