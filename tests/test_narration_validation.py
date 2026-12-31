from app.application.game_service import GameService
from app.application.narration_validator import NarrationValidator
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.application.semantic_review_service import SemanticReviewService
from app.infrastructure.llm.base import LLMResult


def _sheet() -> dict:
    return {
        "derived": {"hp": 10, "mp": 10, "san": 50},
        "inventory": ["手电", "笔记本"],
    }


def _inspect(text: str, *, clock_min: int = 10):
    from app.rulesets.coc7e.ruleset import CoC7eRuleSet

    return NarrationValidator().inspect(
        text,
        sheet=_sheet(),
        state={"clock_min": clock_min},
        run_sheet={},
        clock_min=clock_min,
        ruleset=CoC7eRuleSet(),
    )


def test_explicit_number_mismatch_is_hard() -> None:
    result = _inspect("你的 HP 变成 99，伤口不再流血。")
    assert result.hard is True
    assert any(issue["code"] == "state.number_mismatch" for issue in result.issues)


def test_delta_statement_is_not_treated_as_absolute_value() -> None:
    result = _inspect("你损失了 5 点理智，但还站得住。")
    assert result.issues == []
    assert result.hard is False


def test_death_and_permanent_madness_are_hard() -> None:
    death = _inspect("你当场死亡，眼前一黑。")
    assert death.hard is True
    assert any(issue["code"] == "state.death_mismatch" for issue in death.issues)

    madness = _inspect("你彻底疯了，再也回不来。")
    assert madness.hard is True
    assert any(issue["code"] == "state.insanity_mismatch" for issue in madness.issues)


def test_empty_inventory_claim_is_hard() -> None:
    result = _inspect("你的背包空了。")
    assert result.hard is True
    assert any(issue["code"] == "state.inventory_mismatch" for issue in result.issues)


def test_time_jump_and_daylight_are_hard() -> None:
    jump = _inspect("过了三个小时，你回到灯塔。", clock_min=10)
    assert jump.hard is True
    assert any(issue["code"] == "time.jump" for issue in jump.issues)

    daylight = _inspect("天亮了，海雾散开。", clock_min=10)
    assert daylight.hard is True
    assert any(issue["code"] == "time.jump" for issue in daylight.issues)

    later = _inspect("天亮了，海雾散开。", clock_min=400)
    assert later.issues == []


def test_consistent_narration_passes() -> None:
    result = _inspect("你的理智 50，HP 10，手电还在背包里。")
    assert result.issues == []
    assert result.hard is False


def test_check_targets_and_other_characters_are_not_state_assertions() -> None:
    result = _inspect(
        "你进行一次 SAN 检定，目标 50；灯塔看守人停止呼吸，"
        "他的背包空了，他彻底疯了。"
    )
    assert result.issues == []
    assert result.hard is False


class ContradictionLLM:
    def respond(self, context: dict) -> LLMResult:
        if context.get("phase") == "plan":
            return LLMResult(narration="")
        if context.get("phase") == "start":
            return LLMResult(narration="灯塔的门虚掩着。")
        return LLMResult(narration="你的 HP 变成 99，伤口不再流血。")


class SafeLLM:
    def respond(self, context: dict) -> LLMResult:
        if context.get("phase") == "plan":
            return LLMResult(narration="")
        if context.get("phase") == "start":
            return LLMResult(narration="灯塔的门虚掩着。")
        return LLMResult(narration="雨声压低了，你听见远处的钟响。")


class ContradictionReviewer:
    def review(
        self,
        narrative: str,
        *,
        facts: list[str] | None = None,
        state: dict | None = None
    ) -> dict:
        return {
            "status": "ok",
            "ok": False,
            "issues": [
                {
                    "code": "semantic.contradiction",
                    "severity": "error",
                    "detail": "叙事与已确立事实不一致",
                }
            ],
            "usage": {},
        }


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


def _last_action_snapshot(service: GameService, room_id: int, profile_id: int) -> dict:
    snapshots = service.list_turn_snapshots(room_id, profile_id)
    return next(
        item["payload"]
        for item in snapshots
        if item["payload"].get("entry_kind") == "action"
    )


def test_hard_validation_blocks_narration_and_writes_snapshot() -> None:
    room_id, profile = _coc_room()
    service = GameService(llm=ContradictionLLM())
    service.start(room_id, profile_id=profile["id"])
    service.act(room_id, "我检查自己的伤口", profile_id=profile["id"])

    events = service.get_events(room_id)
    narrative = next(
        event for event in reversed(events) if event["type"] == "narrative.completed"
    )
    assert narrative["payload"]["text"].startswith("你停顿了一下，周围的动静仍在继续。")
    # 每轮公开叙事最后一句必须是问句。
    assert narrative["payload"]["text"].rstrip().endswith(("？", "?"))
    assert "state.number_mismatch" in narrative["payload"]["flagged"]

    flagged = next(
        event for event in reversed(events) if event["type"] == "narration.flagged"
    )
    assert flagged["payload"]["validation"]["blocked"] is True

    payload = _last_action_snapshot(service, room_id, profile["id"])
    validation = payload["narration_validation"]
    assert validation["blocked"] is True
    assert validation["hard"] is True
    assert validation["semantic"]["status"] == "disabled"
    assert payload["final_narrative"].startswith("你停顿了一下，周围的动静仍在继续。")
    assert payload["final_narrative"].rstrip().endswith(("？", "?"))

    report = service.diagnose_room(room_id, profile["id"])
    assert report["metrics"]["narration_validation_blocked"] == 1
    assert report["metrics"]["narration_validation_codes"]["state.number_mismatch"] == 1


def test_semantic_reviewer_can_block_when_explicitly_injected() -> None:
    room_id, profile = _coc_room()
    service = GameService(llm=SafeLLM(), semantic_reviewer=ContradictionReviewer())
    service.start(room_id, profile_id=profile["id"])
    service.act(room_id, "我继续往里走", profile_id=profile["id"])

    payload = _last_action_snapshot(service, room_id, profile["id"])
    validation = payload["narration_validation"]
    assert validation["blocked"] is True
    assert validation["hard"] is False
    assert validation["semantic"]["status"] == "ok"
    assert payload["final_narrative"].startswith("你停顿了一下，周围的动静仍在继续。")
    assert payload["final_narrative"].rstrip().endswith(("？", "?"))


def test_semantic_review_defaults_to_disabled() -> None:
    result = SemanticReviewService().review("你的 HP 变成 99。", facts=[], state={})
    assert result["status"] == "disabled"
    assert result["issues"] == []


def test_ending_epilogue_allows_time_passage() -> None:
    result = NarrationValidator().inspect(
        "天亮了，海雾散开，你们终于离开灯塔。",
        sheet=_sheet(),
        state={"clock_min": 10},
        run_sheet={"scene": {"zones": [{"name": "灯塔"}]}},
        clock_min=10,
        ending=True,
    )
    assert result.issues == []
    assert result.hard is False


def test_ending_scene_location_drift_is_soft_warning() -> None:
    run_sheet = {"scene": {"zones": [{"name": "旧灯塔"}]}}
    result = NarrationValidator().inspect(
        "你们爬出井口，终于离开了这里。",
        sheet=_sheet(),
        state={"clock_min": 10},
        run_sheet=run_sheet,
        clock_min=10,
        ending=True,
        known_text="",
    )
    assert result.hard is False
    assert any(issue["code"] == "scene.location_drift" for issue in result.issues)

    known = NarrationValidator().inspect(
        "你们回到旧灯塔，海雾散开。",
        sheet=_sheet(),
        state={"clock_min": 10},
        run_sheet=run_sheet,
        clock_min=10,
        ending=True,
    )
    assert not any(issue["code"] == "scene.location_drift" for issue in known.issues)

    contextual = NarrationValidator().inspect(
        "你们爬出井口，终于离开了这里。",
        sheet=_sheet(),
        state={"clock_min": 10},
        run_sheet=run_sheet,
        clock_min=10,
        ending=True,
        known_text="前文已经描述过那口井口。",
    )
    assert not any(issue["code"] == "scene.location_drift" for issue in contextual.issues)
