from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.domain.narration_pacing import (
    cap_narration,
    pressure_instruction,
    scene_pressure_for,
)
from app.infrastructure.llm.openai_compat import build_system_prompt


def test_scene_pressure_derivation() -> None:
    assert scene_pressure_for({"combat": True}, {}, {}, "narrate") == "high"
    assert scene_pressure_for({"kind": "recovery"}, {}, {}, "narrate") == "low"
    assert scene_pressure_for({"links": []}, {}, {}, "narrate") == "high"
    assert scene_pressure_for({"links": [{"to": "b"}]}, {}, {}, "narrate") == "normal"
    assert (
        scene_pressure_for({"combat": True}, {"pressure": "low"}, {}, "narrate")
        == "low"
    )
    assert scene_pressure_for({"pressure": "high"}, {}, {}, "narrate") == "high"


def test_pressure_instruction_and_prompt() -> None:
    assert "50–80" in pressure_instruction("high")
    assert "90–160" in pressure_instruction("normal")
    assert "180–260" in pressure_instruction("low")
    prompt = build_system_prompt({"scene_pressure": "high"})
    assert "场景压力：高" in prompt


def test_cap_narration_uses_sentence_boundary() -> None:
    text = "开头" * 8 + "。" + "后面" * 30 + "。"
    capped = cap_narration(text, "high", caps={"high": 20, "normal": 100, "low": 100})
    assert len(capped) <= 22
    assert capped.endswith("。")


def test_snapshot_records_scene_pressure() -> None:
    profile = next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "custom"
    )
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            module_id="lighthouse_30",
            character={"source": "pregen", "id": "reporter"},
        )
    )
    service = GameService()
    service.start(room_id)
    service.act(room_id, "我四处看看", profile_id=profile["id"])
    snapshots = service.list_turn_snapshots(room_id, profile["id"])
    action = next(
        item["payload"]
        for item in snapshots
        if item["payload"].get("entry_kind") == "action"
    )
    assert action["scene_pressure"] in {"low", "normal", "high"}
    assert isinstance(action["final_narrative_chars"], int)


def test_context_current_node_preserves_pressure_and_combat() -> None:
    from app.application.context_service import ContextService
    from app.infrastructure.db.repository import GameRepository

    node = ContextService(GameRepository())._current_node(
        {
            "key_nodes": [
                {
                    "id": "kn_x",
                    "title": "高压节点",
                    "pressure": "high",
                    "combat": True,
                }
            ]
        },
        {"current_node_id": "kn_x"},
    )
    assert node is not None
    assert node["pressure"] == "high"
    assert node["combat"] is True


def test_default_caps_keep_normal_narration_short() -> None:
    text = "雨声压低了走廊的灯。" * 80
    capped = cap_narration(text, "normal")
    assert len(capped) <= 221
    assert capped.endswith("。") or capped.endswith("……")


def test_cap_text_avoids_truncated_comma_ellipsis() -> None:
    from app.domain.narration_pacing import cap_text

    text = "他们走进门厅，" + "雨水顺着衣角滴落，" * 40 + "后面还有很长的一段。"
    capped = cap_text(text, 40)
    assert capped
    assert not capped.endswith("，……")
    assert "……" not in capped
    assert capped.endswith(("。", "！", "？", "；"))
    # 较早的句界也优先于分句截断。
    early = "短句结束。" + "后面是一段很长很长的描述，" * 20
    capped2 = cap_text(early, 30)
    assert capped2.endswith("。")
    assert "……" not in capped2
