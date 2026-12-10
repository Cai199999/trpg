from typing import Any

from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.domain.coc_intents import validate_coc_check
from app.infrastructure.content.loader import ContentPackLoader
from app.infrastructure.db.session import db_session
from app.infrastructure.llm.base import LLMResult


def _sheet() -> dict:
    return ContentPackLoader().get("core_coc7e", "1.0.0").pregen("reporter").sheet


def test_strength_cannot_decipher_occult_text() -> None:
    reason = validate_coc_check(
        _sheet(),
        {"kind": "characteristic", "skill": "str"},
        "我用力量去解读这个符文",
    )
    assert reason is not None
    assert "int" in reason and "edu" in reason

    assert (
        validate_coc_check(
            _sheet(),
            {"kind": "characteristic", "skill": "int"},
            "我用力量去解读这个符文",
        )
        is None
    )


def test_explicit_intent_rejects_wrong_skill_and_attribute() -> None:
    sheet = _sheet()
    assert (
        validate_coc_check(
            sheet,
            {"kind": "skill", "skill": "fighting_brawl", "intent": "decipher_occult"},
        )
        is not None
    )
    assert (
        validate_coc_check(
            sheet,
            {"kind": "characteristic", "skill": "str", "intent": "decipher_occult"},
        )
        is not None
    )
    assert (
        validate_coc_check(
            sheet,
            {"kind": "skill", "skill": "occult", "intent": "decipher_occult"},
        )
        is None
    )


def test_free_text_intent_infers_instead_of_rejecting() -> None:
    sheet = _sheet()
    # 真实模型常把玩家行动原句填进 intent；按关键词回退到合法意图。
    assert (
        validate_coc_check(
            sheet,
            {
                "kind": "skill",
                "skill": "spot_hidden",
                "intent": "调查钟楼门上的抓痕",
            },
        )
        is None
    )
    # 回退后的意图仍会约束技能组合。
    assert "只能使用" in str(
        validate_coc_check(
            sheet,
            {
                "kind": "skill",
                "skill": "fighting_brawl",
                "intent": "调查钟楼门上的抓痕",
            },
        )
    )


def test_skill_intent_mismatch_falls_back_to_action_intent() -> None:
    sheet = _sheet()
    action = "我请旅店里的客人喝一杯，听他们闲聊"

    # 模型标成 social，但 listen 属于调查；按行动文本回退后放行。
    assert (
        validate_coc_check(
            sheet,
            {"kind": "skill", "skill": "listen", "intent": "social"},
            action,
        )
        is None
    )
    # 高层 label（social）按“未指定 CoC 意图”处理；真正的 CoC 意图
    # 与技能不匹配时仍然严格拒绝。
    assert "只能使用" in str(
        validate_coc_check(
            sheet, {"kind": "skill", "skill": "listen", "intent": "decipher_occult"}
        )
    )


def test_characteristic_intent_mismatch_falls_back_to_action_intent() -> None:
    sheet = _sheet()

    assert (
        validate_coc_check(
            sheet,
            {"kind": "characteristic", "skill": "dex", "intent": "social"},
            "我攀上钟楼",
        )
        is None
    )


def test_high_level_intent_label_is_ignored() -> None:
    # 模型可能把高层类别标签填进 coc_check.intent；不应按未知 id 拒绝。
    assert (
        validate_coc_check(
            _sheet(),
            {"kind": "characteristic", "skill": "dex", "intent": "skill"},
        )
        is None
    )
    assert (
        validate_coc_check(
            _sheet(),
            {"kind": "skill", "skill": "spot_hidden", "intent": "combat"},
        )
        is None
    )


def test_uppercase_characteristic_is_normalized() -> None:
    # 真实模型常写 DEX/STR；引擎键是小写，必须归一后再校验与掷骰。
    assert (
        validate_coc_check(_sheet(), {"kind": "characteristic", "skill": "DEX"}) is None
    )


def test_single_skill_intent_fills_missing_skill() -> None:
    # 真实模型有时只给 {"kind":"skill","intent":"climb"}。
    assert validate_coc_check(_sheet(), {"kind": "skill", "intent": "climb"}) is None
    # 多技能意图仍要求模型明确指定，不能替它猜。
    assert "缺少" in str(
        validate_coc_check(_sheet(), {"kind": "skill", "intent": "investigate_scene"})
    )


def test_id_like_unknown_intent_is_still_rejected() -> None:
    assert "未知检定意图" in str(
        validate_coc_check(
            _sheet(),
            {"kind": "skill", "skill": "spot_hidden", "intent": "mystery_intent"},
        )
    )


def test_coc_check_schema_allows_optional_intent() -> None:
    from app.rulesets.coc7e.ruleset import CoC7eRuleSet

    spec = next(
        item for item in CoC7eRuleSet().tool_specs() if item.name == "coc_check"
    )
    intent = spec.parameters["properties"]["intent"]
    assert "enum" not in intent
    assert "可选" in intent["description"]


def test_unknown_or_removed_skill_is_rejected() -> None:
    sheet = _sheet()
    assert validate_coc_check(sheet, {"kind": "skill", "skill": "not_a_skill"})
    sheet["removed_skills"] = ["persuade"]
    assert "已删除" in str(
        validate_coc_check(sheet, {"kind": "skill", "skill": "persuade"})
    )


def test_custom_skill_is_allowed() -> None:
    sheet = _sheet()
    sheet["skills"]["custom_diving_photo"] = 1
    sheet["skill_labels"] = {"custom_diving_photo": "潜水摄影"}
    assert (
        validate_coc_check(sheet, {"kind": "skill", "skill": "custom_diving_photo"})
        is None
    )


def _run_tool(
    service: GameService, session_id: int, tool: str, args: dict[str, Any]
) -> dict:
    with db_session() as db:
        room = service.repo.get_room(db, session_id)
        assert room is not None
        member = service.repo.get_member(db, room.id)
        assert member is not None
        ruleset, pack = service._resolve_room_ruleset(db, room)
        ctx = service._tool_context(db, room, member, ruleset, pack)
        return service.tools.execute(ctx, tool, args)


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


def test_engine_fills_skill_from_single_intent() -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])

    result = _run_tool(
        service,
        room_id,
        "coc_check",
        {"kind": "skill", "intent": "climb"},
    )

    assert result["ok"] is True
    assert result["result"]["skill"] == "climb"


def test_engine_resolves_motive_reading_to_psychology() -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])

    for tool in ("coc_check", "coc_hidden_check"):
        result = _run_tool(
            service,
            room_id,
            tool,
            {
                "kind": "skill",
                "skill": "spot_hidden",
                "intent": "观察她答话时是否在隐瞒",
            },
        )
        assert result["ok"] is True, result
        assert result["result"]["skill"] == "psychology"


class _TwoCheckLLM:
    def respond(self, context: dict) -> LLMResult:
        if context.get("phase") == "plan":
            return LLMResult(
                narration="",
                tool_calls=[
                    {
                        "tool": "coc_check",
                        "args": {"kind": "skill", "skill": "occult"},
                    },
                    {
                        "tool": "coc_check",
                        "args": {"kind": "skill", "skill": "spot_hidden"},
                    },
                ],
            )
        return LLMResult(narration="你检查了门板和刻字。")


def test_one_turn_keeps_only_the_best_public_check() -> None:
    room_id, profile = _coc_room()
    service = GameService(llm=_TwoCheckLLM())
    service.start(room_id, profile_id=profile["id"])

    service.act(
        room_id,
        "我用神秘学解读门上的刻字，同时检查门框上的抓痕",
        profile_id=profile["id"],
    )
    events = service.get_events(room_id)
    checks = [
        event for event in events if event["type"] in {"check.resolved", "check.hidden"}
    ]
    assert len(checks) == 1, checks


def test_check_can_target_another_party_character() -> None:
    room_id, profile = _coc_room()
    RoomService().add_ai_member(
        room_id, profile["id"], character={"source": "pregen", "id": "doctor"}
    )
    service = GameService()
    service.start(room_id, profile_id=profile["id"])

    result = _run_tool(
        service,
        room_id,
        "coc_check",
        {
            "kind": "skill",
            "skill": "medicine",
            "actor": "托马斯·格雷",
            "intent": "检查伤口",
        },
    )
    assert result["ok"] is True, result
    assert result["result"]["actor"]["name"] == "托马斯·格雷"


def test_engine_accepts_uppercase_characteristic() -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])

    result = _run_tool(
        service,
        room_id,
        "coc_check",
        {"kind": "characteristic", "skill": "DEX"},
    )

    assert result["ok"] is True
    assert result["result"]["skill"] == "dex"


def test_engine_resolves_strength_occult_to_best_attribute() -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])

    # 不再把不合理组合直接判失败：引擎自动改选意图允许且数值最高的属性。
    resolved = _run_tool(
        service,
        room_id,
        "coc_check",
        {
            "kind": "characteristic",
            "skill": "str",
            "intent": "decipher_occult",
        },
    )
    assert resolved["ok"] is True
    assert resolved["result"]["skill"] in {"int", "edu"}

    accepted = _run_tool(
        service,
        room_id,
        "coc_check",
        {
            "kind": "characteristic",
            "skill": "int",
            "intent": "decipher_occult",
        },
    )
    assert accepted["ok"] is True
