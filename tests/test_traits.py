from typing import Any

import pytest

from app.application.character_service import CharacterService
from app.application.game_service import GameService
from app.application.lobby_service import LobbyService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.domain.errors import GameError
from app.domain.traits import (
    expire_after_adventure,
    merge_trait,
    normalize_trait,
    scope_label,
)
from app.infrastructure.db.session import db_session


def _coc_room(*, difficulty: str = "standard") -> tuple[int, dict]:
    profile = next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "coc"
    )
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="coc7e",
            content_pack_id="core_coc7e",
            module_id="the_thirteenth_bell",
            difficulty=difficulty,
            character={"source": "pregen", "id": "reporter"},
        )
    )
    return room_id, profile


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


def _sheet(service: GameService, session_id: int) -> dict:
    with db_session() as db:
        room = service.repo.get_room(db, session_id)
        member = service.repo.get_member(db, room.id)
        character = service.repo.get_room_character_for_member(db, room.id, member.id)
        return dict(character.state_json or character.snapshot_json or {})


def _san(service: GameService, session_id: int) -> int:
    return int((_sheet(service, session_id).get("derived") or {}).get("san", 0))


def _cleanup_character(character_id: int) -> None:
    from app.infrastructure.db.models import Character

    with db_session() as db:
        character = db.get(Character, character_id)
        if character is not None:
            character.status = "deleted"
            character.tags_json = []


def test_scope_and_stacking_helpers() -> None:
    assert normalize_trait({"name": "旧伤", "adventures": 2})["scope"] == "adventures:2"
    assert (
        normalize_trait({"name": "标记", "until_event": "kn_02"})["scope"]
        == "until_event:kn_02"
    )
    assert scope_label("permanent") == "永久"
    assert scope_label("adventures:2") == "还剩 2 次冒险"

    traits, action, _ = merge_trait([], normalize_trait({"name": "旧伤"}))
    assert action == "added" and len(traits) == 1
    traits, action, _ = merge_trait(traits, normalize_trait({"name": "旧伤"}))
    assert action == "ignored" and len(traits) == 1

    kept, removed = expire_after_adventure([{"trait_id": "a", "scope": "adventures:1"}])
    assert kept == [] and len(removed) == 1
    kept, removed = expire_after_adventure([{"trait_id": "b", "scope": "adventures:2"}])
    assert kept[0]["scope"] == "adventures:1" and removed == []


def test_trait_effects_apply_and_rollback() -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    before = _san(service, room_id)

    granted = _run_tool(
        service,
        room_id,
        "trait_grant",
        {
            "name": "冷汗",
            "trait_id": "cold_sweat",
            "scope": "adventures:1",
            "effects": [{"path": "san", "op": "add", "value": -5}],
        },
    )
    assert granted["ok"] is True
    assert granted["result"]["status"] == "added"
    assert granted["result"]["trait"]["name"] == "冷汗"
    assert _san(service, room_id) == before - 5
    traits = _sheet(service, room_id).get("traits") or []
    assert traits[0]["trait_id"] == "cold_sweat"
    assert traits[0]["applied_effects"]

    panel = service.get_session(room_id, profile["id"]).character_panel
    traits_section = next(
        section for section in panel["sections"] if section["id"] == "traits"
    )
    item = traits_section["fields"][0]["value"][0]
    assert item["scope_type"] == "adventures"
    assert item["remaining"] == 1
    assert item["removable"] is True
    assert item["visibility_label"] == "本人"

    removed = _run_tool(service, room_id, "trait_remove", {"trait_id": "cold_sweat"})
    assert removed["ok"] is True
    assert removed["result"]["status"] == "removed"
    assert _san(service, room_id) == before
    assert _sheet(service, room_id).get("traits") == []

    # 移除后再次获取同一 trait_id，必须重新应用效果。
    again = _run_tool(
        service,
        room_id,
        "trait_grant",
        {
            "name": "冷汗",
            "trait_id": "cold_sweat",
            "scope": "adventures:1",
            "effects": [{"path": "san", "op": "add", "value": -5}],
        },
    )
    assert again["ok"] is True
    assert _san(service, room_id) == before - 5


def test_until_event_trait_expires_on_node_resolution() -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    _run_tool(
        service,
        room_id,
        "trait_grant",
        {
            "name": "钟声恐惧",
            "scope": "until_event:kn_01",
            "effects": [{"path": "san", "op": "add", "value": -1}],
        },
    )
    resolved = _run_tool(service, room_id, "resolve_node", {"node_id": "kn_01"})
    assert resolved["ok"] is True
    assert resolved["result"]["expired_traits"]
    assert _sheet(service, room_id).get("traits") == []


def test_permanent_effects_require_hardcore() -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    rejected = _run_tool(
        service,
        room_id,
        "trait_grant",
        {
            "name": "永生印记",
            "scope": "permanent",
            "effects": [{"path": "san", "op": "add", "value": 1}],
        },
    )
    assert rejected["ok"] is False
    assert "硬核" in rejected["error"]

    hardcore_id, hardcore_profile = _coc_room(difficulty="hardcore")
    hardcore = GameService()
    hardcore.start(hardcore_id, profile_id=hardcore_profile["id"])
    accepted = _run_tool(
        hardcore,
        hardcore_id,
        "trait_grant",
        {
            "name": "永生印记",
            "scope": "permanent",
            "effects": [{"path": "san", "op": "add", "value": 1}],
        },
    )
    assert accepted["ok"] is True


def test_conditions_are_normalized_to_top_level() -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    added = _run_tool(
        service, room_id, "coc_condition", {"condition": "临时疯狂", "add": True}
    )
    assert added["ok"] is True
    sheet = _sheet(service, room_id)
    assert "临时疯狂" in sheet.get("conditions", [])
    assert "临时疯狂" in (sheet.get("combat") or {}).get("conditions", [])


def test_adventures_trait_expires_at_adventure_end() -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    before = _san(service, room_id)
    _run_tool(
        service,
        room_id,
        "trait_grant",
        {
            "name": "短暂阴影",
            "scope": "adventures:1",
            "effects": [{"path": "san", "op": "add", "value": -3}],
        },
    )
    assert _san(service, room_id) == before - 3

    service.end(room_id, profile_id=profile["id"])
    assert _san(service, room_id) == before
    assert _sheet(service, room_id).get("traits") == []

    retained = CharacterService().retain_from_room(room_id, profile["id"])
    assert retained["adventure_count"] == 1
    assert retained["status"] == "active"


def test_hardcore_death_rolls_back_and_enters_graveyard() -> None:
    room_id, profile = _coc_room(difficulty="hardcore")
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    _run_tool(
        service,
        room_id,
        "trait_grant",
        {"name": "幸存者", "trait_id": "survivor", "scope": "permanent"},
    )
    damaged = _run_tool(service, room_id, "coc_damage", {"field": "hp", "delta": -99})
    assert damaged["ok"] is True
    death = _run_tool(
        service, room_id, "coc_lifecycle", {"event": "death", "reason": "重伤"}
    )
    assert death["ok"] is True
    assert death["result"]["status"] == "dead"

    service.end(room_id, profile_id=profile["id"])
    retained = CharacterService().retain_from_room(room_id, profile["id"])
    assert retained["status"] == "dead"
    assert retained["adventure_count"] == 1

    detail = CharacterService().get_character_detail(profile["id"], retained["id"])
    sheet = detail["sheet"]
    assert sheet["lifecycle_status"] == "dead"
    assert sheet["inventory"] == []
    assert any(trait.get("trait_id") == "survivor" for trait in sheet.get("traits", []))
    lobby = LobbyService().get_lobby(profile["id"])["lobby"]
    assert any(item["id"] == retained["id"] for item in lobby["graveyard"])

    # 死亡角色不能再进入新冒险。
    with pytest.raises(GameError) as exc:
        RoomService().create_room(
            RoomCreateSpec(
                profile_id=profile["id"],
                ruleset_id="coc7e",
                content_pack_id="core_coc7e",
                story_source="generated",
                tags=["cosmic_horror", "dark", "investigation"],
                character={
                    "source": "library",
                    "character_id": retained["id"],
                },
            )
        )
    assert exc.value.code == "CHARACTER_UNAVAILABLE"
    _cleanup_character(retained["id"])


def test_permanent_madness_is_engine_hard_state() -> None:
    room_id, profile = _coc_room(difficulty="hardcore")
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    _run_tool(service, room_id, "coc_damage", {"field": "san", "delta": -999})
    madness = _run_tool(
        service, room_id, "coc_lifecycle", {"event": "permanent_madness"}
    )
    assert madness["ok"] is True
    assert madness["result"]["status"] == "permanent_madness"

    service.end(room_id, profile_id=profile["id"])
    retained = CharacterService().retain_from_room(room_id, profile["id"])
    assert retained["status"] == "permanent_madness"
    detail = CharacterService().get_character_detail(profile["id"], retained["id"])
    assert detail["sheet"]["lifecycle_status"] == "permanent_madness"
    _cleanup_character(retained["id"])


def test_lifecycle_rejects_alive_character() -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    death = _run_tool(service, room_id, "coc_lifecycle", {"event": "death"})
    assert death["ok"] is False
    assert "HP" in death["error"]

    madness = _run_tool(
        service, room_id, "coc_lifecycle", {"event": "permanent_madness"}
    )
    assert madness["ok"] is False
    assert "SAN" in madness["error"]
