from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.domain.choice_options import build_choice_options, public_options
from app.infrastructure.llm.openai_compat import build_system_prompt


def _sheet() -> dict:
    return {
        "key_nodes": [
            {"id": "a", "title": "出发点"},
            {"id": "b", "title": "钟楼"},
            {"id": "c", "title": "墓室"},
        ]
    }


def test_build_choice_options_from_eligible_links() -> None:
    node = {
        "id": "a",
        "links": [
            {"to": "b", "bridge": "沿着钟声走向钟楼"},
            {"to": "c", "bridge": "跟着铁链下到墓室"},
            {"to": "missing", "bridge": "不存在的路"},
            {"to": "b", "condition": "flag:never", "bridge": "封锁的路"},
        ],
    }
    result = build_choice_options(_sheet(), node, {}, "auto", "随便看看")
    assert result["count"] == 2
    assert result["distinct_targets"] == 2
    assert result["illusion"] is False
    assert [item["text"] for item in result["options"]] == [
        "沿着钟声走向钟楼",
        "跟着铁链下到墓室",
    ]
    public = public_options(result)
    assert public and all("target" not in item for item in public)


def test_same_target_choices_are_marked_illusion() -> None:
    node = {
        "id": "a",
        "links": [
            {"to": "b", "bridge": "从左边绕"},
            {"to": "b", "bridge": "从右边绕"},
        ],
    }
    result = build_choice_options(_sheet(), node, {}, "auto", "")
    assert result["illusion"] is True
    assert result["distinct_targets"] == 1


def test_prompt_includes_choice_guide_without_node_ids() -> None:
    prompt = build_system_prompt(
        {
            "choice_options": [
                {"id": "opt_1", "text": "沿着钟声走向钟楼"},
                {"id": "opt_2", "text": "跟着铁链下到墓室"},
            ]
        }
    )
    assert "可达方向" in prompt
    assert "钟楼" in prompt
    assert "kn_" not in prompt


def test_snapshot_records_choice_options() -> None:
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
    assert isinstance(action["choice_options"], list)
    assert isinstance(action["choice_illusion"], bool)
    assert all("target" not in item for item in action["choice_options"])
    assert all("kn_" not in item["text"] for item in action["choice_options"])
