from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.domain.rulesets.states import aggregate_states, state_from_result
from app.infrastructure.llm.mock import MockLLMClient


def test_state_from_result_maps_four_states() -> None:
    assert state_from_result("critical", True) == "critical_success"
    assert state_from_result("extreme", True) == "success"
    assert state_from_result("regular", True) == "success"
    assert state_from_result("failure", False) == "failure"
    assert state_from_result("fumble", False) == "critical_failure"
    # d20 自然 20 但总值未过 DC：不是大成功。
    assert state_from_result("critical", False) == "failure"


def test_aggregate_states_prefers_worst() -> None:
    assert aggregate_states([]) is None
    assert aggregate_states(["success", "critical_success"]) == "critical_success"
    assert aggregate_states(["success", "failure"]) == "failure"
    assert aggregate_states(["failure", "critical_failure"]) == "critical_failure"


def test_mock_picks_narration_by_state() -> None:
    script = {
        "stages": [
            {
                "id": "kn",
                "when": {"current_node_id": "kn"},
                "narration": "成功文本",
                "narration_by_state": {
                    "failure": "失败文本",
                    "critical_failure": "大失败文本",
                    "critical_success": "大成功文本",
                },
            }
        ],
        "fallback": "兜底",
    }
    base = {
        "module": {"mock_script": script},
        "phase": "narrate",
        "mode": "action",
        "action": "看看",
        "state": {"current_node_id": "kn"},
        "planned_stage_id": "kn",
    }
    client = MockLLMClient()

    assert client.respond({**base, "check_state": "failure"}).narration == "失败文本"
    assert (
        client.respond({**base, "check_state": "critical_failure"}).narration
        == "大失败文本"
    )
    assert (
        client.respond({**base, "check_state": "critical_success"}).narration
        == "大成功文本"
    )
    assert client.respond({**base, "check_state": "success"}).narration == "成功文本"


def test_custom_v1_failed_final_check_does_not_use_success_narration() -> None:
    service = GameService()
    created = service.create_session()
    service.start(created.session_id)
    service.act(created.session_id, "我撬开地下室铁门")
    service.act(created.session_id, "我调查守塔人的日志")

    view = service.act(created.session_id, "我点亮灯塔控制台")

    texts = [message.text for message in view.messages]
    # seed=7 下 occult 95 / DC 40 掷出 42，应判失败。
    assert any("你们按记忆里的顺序拨动开关" in text for text in texts)
    assert all("你们按日志的顺序拨动开关" not in text for text in texts)

    events = service.get_events(created.session_id)
    checks = [event for event in events if event["type"] == "check.resolved"]
    assert checks[-1]["payload"]["state"] == "failure"
    narratives = [event for event in events if event["type"] == "narrative.completed"]
    assert narratives[-1]["payload"]["check_state"] == "failure"


def test_coc_failed_attack_does_not_use_success_narration() -> None:
    profile = next(
        profile
        for profile in ProfileService().ensure_profiles()
        if profile["slot"] == "coc"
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
    service = GameService()
    service.start(room_id)
    service.act(room_id, "我调查钟楼门上的抓痕")
    service.act(room_id, "我上楼查看钟室里的影子")

    view = service.act(room_id, "我割断钟绳阻止第十三声")

    texts = [message.text for message in view.messages]
    assert any("你们扑向钟绳" in text for text in texts)
    assert all("影子转过身。你们冲向钟绳" not in text for text in texts)

    events = service.get_events(room_id)
    attack = [
        event["payload"]
        for event in events
        if event["type"] == "check.resolved"
        and event["payload"].get("kind") == "attack"
    ][-1]
    assert attack["state"] == "failure"
