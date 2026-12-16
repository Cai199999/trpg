from app.application.diagnosis_service import diagnose_snapshots
from app.application.game_service import GameService
from app.application.keeper_policy import (
    KEEPER_CONTRACT_ID,
    apply_failure_forward,
    failure_forward_clock_minutes,
    keeper_contract,
)
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.infrastructure.llm.base import LLMResult
from app.infrastructure.llm.openai_compat import build_system_prompt


class KeeperFailureLLM:
    """固定用失败结算 kn_01，用于验证 CoC 失败前进。"""

    def __init__(self) -> None:
        self.contexts: list[dict] = []

    def respond(self, context: dict) -> LLMResult:
        self.contexts.append(context)
        if context.get("phase") == "start":
            return LLMResult(narration="钟楼的门虚掩着，雨停了。")
        if context.get("phase") == "plan":
            return LLMResult(
                narration="",
                tool_calls=[
                    {
                        "tool": "resolve_node",
                        "args": {"node_id": "kn_01", "outcome": "failure"},
                    }
                ],
            )
        return LLMResult(narration="你被门上的抓痕慑住，耽搁了不少时间。")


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


def test_keeper_contract_only_for_coc() -> None:
    contract = keeper_contract("coc7e")
    assert contract is not None
    assert contract["id"] == KEEPER_CONTRACT_ID
    assert any("失败前进" in item for item in contract["principles"])
    assert any("世界变化要落库" in item for item in contract["principles"])
    assert any(
        "角色知识边界" in item and "gm_truth" in item
        for item in contract["principles"]
    )
    assert any("物品与数值以实时状态为准" in item for item in contract["principles"])
    assert keeper_contract("dnd5e_srd") is None
    assert keeper_contract("custom_d100") is None


def test_failure_forward_clock_minutes_grade_by_outcome_pressure_and_node() -> None:
    common = {
        "base_clock_min": 3,
        "low_clock_min": 2,
        "high_clock_min": 5,
        "critical_multiplier": 2,
    }
    assert (
        failure_forward_clock_minutes(
            {}, outcome="failure", pressure="low", **common
        )
        == 2
    )
    assert (
        failure_forward_clock_minutes(
            {}, outcome="failure", pressure="normal", **common
        )
        == 3
    )
    assert (
        failure_forward_clock_minutes(
            {}, outcome="failure", pressure="high", **common
        )
        == 5
    )
    assert (
        failure_forward_clock_minutes(
            {}, outcome="critical_failure", pressure="normal", **common
        )
        == 6
    )
    assert (
        failure_forward_clock_minutes(
            {}, outcome="critical_failure", pressure="high", **common
        )
        == 10
    )
    node = {"failure_clock_min": 4, "critical_failure_clock_min": 7}
    assert (
        failure_forward_clock_minutes(
            node, outcome="failure", pressure="high", **common
        )
        == 4
    )
    assert (
        failure_forward_clock_minutes(
            node, outcome="critical_failure", pressure="low", **common
        )
        == 7
    )


def test_failure_forward_is_coc_only_and_tracks_time_pressure() -> None:
    state = {"clock_min": 30}
    assert (
        apply_failure_forward(
            state,
            ruleset_id="dnd5e_srd",
            node_id="n",
            outcome="failure",
            clock_min=10,
        )
        is None
    )
    assert state == {"clock_min": 30}

    result = apply_failure_forward(
        state,
        ruleset_id="coc7e",
        node_id="kn_01",
        outcome="failure",
        clock_min=10,
    )
    assert result is not None
    assert result["kind"] == "time"
    assert result["clock_min"] == 10
    assert state["clock_min"] == 40
    assert state["failure_pressure"] == 1


def test_keeper_contract_and_consequence_are_rendered_into_prompt() -> None:
    prompt = build_system_prompt({"ruleset": {}, "keeper": keeper_contract("coc7e")})
    assert "CoC 守秘人契约" in prompt
    assert "失败前进" in prompt

    narrate = build_system_prompt(
        {
            "phase": "narrate",
            "ruleset": {},
            "keeper_consequence": {"narrative_hint": "你们多花了 10 分钟。"},
        }
    )
    assert "你们多花了 10 分钟" in narrate


def test_coc_failure_forward_reaches_state_snapshot_and_events() -> None:
    room_id, profile = _coc_room()
    llm = KeeperFailureLLM()
    service = GameService(llm=llm)
    service.start(room_id)

    # 行动原文明确提到节点标题，允许在没有检定结果时按失败结算。
    service.act(room_id, "我查看钟楼外的抓痕", profile_id=profile["id"])

    view = service.get_session(room_id, profile["id"])
    assert view.state["current_node_id"] == "kn_02"
    assert view.state["failure_pressure"] == 1
    # 普通失败按常规压力 +3 分钟；另有本回合 turn_tick。
    assert view.state["clock_min"] >= 3

    events = service.get_events(room_id)
    forward = next(
        event for event in events if event["type"] == "keeper.failure_forward"
    )
    assert forward["payload"]["failure_level"] == "failure"
    assert forward["payload"]["pressure_level"] == "normal"
    assert forward["payload"]["clock_min"] == 3
    changed = [
        event
        for event in events
        if event["type"] == "state.changed"
        and event["payload"].get("reason") == "keeper_failure_forward"
    ]
    assert changed
    assert (
        changed[-1]["payload"]["after"]
        == changed[-1]["payload"]["before"] + 3
    )

    snapshots = service.list_turn_snapshots(room_id, profile["id"])
    action = next(
        item["payload"]
        for item in snapshots
        if item["payload"].get("entry_kind") == "action"
    )
    assert action["keeper"]["contract"] == KEEPER_CONTRACT_ID
    consequence = action["keeper"]["failure_consequence"]
    assert consequence["kind"] == "time"
    assert consequence["clock_min"] == 3
    assert consequence["pressure"] == 1
    assert "多花了 3 分钟" in consequence["narrative_hint"]
    # 叙事阶段必须拿到失败代价提示，避免只落状态不落故事。
    narrate_contexts = [
        context for context in llm.contexts if context.get("phase") == "narrate"
    ]
    assert narrate_contexts
    assert narrate_contexts[-1]["keeper_consequence"]["clock_min"] == 3


def test_diagnosis_flags_coc_failure_without_cost() -> None:
    payloads = [
        {
            "payload": {
                "turn_id": "t1",
                "entry_kind": "action",
                "intent_label": "investigate",
                "routing_decision": {"source": "llm", "next": "kn_02"},
                "keeper": {
                    "contract": KEEPER_CONTRACT_ID,
                    "failure_consequence": {},
                },
                "extra": {"check_state": "failure"},
            }
        },
        {
            "payload": {
                "turn_id": "t2",
                "entry_kind": "action",
                "intent_label": "investigate",
                "routing_decision": {"source": "llm", "next": "kn_03"},
                "keeper": {
                    "contract": KEEPER_CONTRACT_ID,
                    "failure_consequence": {"kind": "time", "clock_min": 10},
                },
                "extra": {"check_state": "critical_failure"},
            }
        },
        {
            "payload": {
                "turn_id": "t3",
                "entry_kind": "action",
                "intent_label": "investigate",
                "routing_decision": {"source": "no_resolution"},
                "keeper": {
                    "contract": KEEPER_CONTRACT_ID,
                    "failure_consequence": {},
                },
                "extra": {"check_state": "failure"},
            }
        },
    ]
    report = diagnose_snapshots(payloads, room_id=1, ruleset_mode="coc")
    assert report["metrics"]["coc_keeper"]["failure_turns"] == 2
    assert report["metrics"]["coc_keeper"]["failure_with_cost"] == 1
    assert report["metrics"]["coc_keeper"]["failure_cost_ratio"] == 0.5
    codes = {finding["code"] for finding in report["findings"]}
    assert "coc.failure_without_cost" in codes
