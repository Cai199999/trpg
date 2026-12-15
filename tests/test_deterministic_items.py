from sqlalchemy import select

from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.domain.item_visibility import public_item_visible
from app.infrastructure.db.models import ItemInstance, Profile, Room, RoomMember
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session


def _coc_profile() -> dict:
    return next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "coc"
    )


def _second_profile() -> int:
    with db_session() as session:
        user = GameRepository().get_or_create_demo_user(session)
        profile = session.scalar(
            select(Profile).where(
                Profile.user_id == user.id, Profile.slot == "test2_det"
            )
        )
        if profile is None:
            profile = Profile(
                user_id=user.id,
                slot="test2_det",
                family="coc",
                display_name="玩家二",
                preferences_json={},
                status="active",
            )
            session.add(profile)
            session.flush()
        return profile.id


def _create_sleeper_room(pregen: str) -> tuple[int, int]:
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
    return room_id, profile["id"]


def _member_ctx(service: GameService, room_id: int, profile_id: int):
    db = db_session()
    session = db.__enter__()
    room = service.repo.get_room(session, room_id)
    member = service.repo.get_member_by_profile(session, room_id, profile_id)
    ruleset, pack = service._resolve_room_ruleset(session, room)
    ctx = service._tool_context(session, room, member, ruleset, pack)
    return ctx, room, db


def test_party_inventory_and_npc_items_are_live_state() -> None:
    """上下文中的持有物品来自实时背包/NPC 数据，而不是叙事推测。"""
    room_id, profile_id = _create_sleeper_room("mara_voss")
    service = GameService()
    with db_session() as session:
        room = service.repo.get_room(session, room_id)
        member = service.repo.get_member_by_profile(
            session, room_id, profile_id
        )
        room_character = service.repo.get_room_character_for_member(
            session, room.id, member.id
        )
        ruleset, pack = service._resolve_room_ruleset(session, room)
        ctx = service.context_service.build(
            session,
            room,
            "action",
            "测试",
            ruleset=ruleset,
            pack=pack,
            phase="plan",
            actor_character=room_character,
            viewer_profile_id=profile_id,
        )
    party_inventory = {
        item["profile_id"]: item for item in ctx["world"]["party_inventory"]
    }
    mara_items = party_inventory[profile_id]["items"]
    assert "铁皮手电" in mara_items and "雨衣" in mara_items
    assert "钥匙" not in " ".join(mara_items)
    npc = ctx["world"]["npcs"][0]
    assert npc["id"] == "mrs_vale"
    assert "塔楼钥匙" in npc["items"]

    # 规划所需属性/技能与道具也来自实际角色卡和背包，而不是凭空生成。
    party = {item["profile_id"]: item for item in ctx["party"]}
    mara = party[profile_id]
    assert mara["attributes"]["str"] == 65
    assert mara["skills"]["spot_hidden"] == 50
    inventory_names = {item["name"] for item in ctx["world"]["inventory"]}
    assert {"铁皮手电", "雨衣"} <= inventory_names
    assert all(item.get("id") for item in ctx["world"]["inventory"])


def test_clue_08_requires_actual_page_item_and_is_not_auto_revealed() -> None:
    """卢卡斯残页是个人物品；未持有者不能发现，节点结算也不会自动公开。"""
    room_id, lucas_profile_id = _create_sleeper_room("lucas_fenn")
    ada_profile_id = _second_profile()
    RoomService().join_room(
        room_id,
        ada_profile_id,
        {"source": "pregen", "id": "ada_morrow"},
    )
    RoomService().set_ready(room_id, ada_profile_id, True)
    service = GameService()
    service.start(room_id, profile_id=lucas_profile_id)
    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
        state["current_node_id"] = "kn_04"
        state["resolved_nodes"] = ["kn_01", "kn_03"]
        service.repo.update_state(session, room, state)
        page = session.scalar(
            select(ItemInstance).where(
                ItemInstance.room_id == room_id,
                ItemInstance.name == "被撕下的日记页",
            )
        )
        assert page is not None
        assert page.owner_profile_id == lucas_profile_id
        assert page.container == "personal"
        assert page.clue_id == "clue_08"

    # 直接结算 kn_04：不自动公开残页线索，也不自动创建公共残页道具。
    ctx, room, db = _member_ctx(service, room_id, lucas_profile_id)
    try:
        for _ in range(3):
            result = service.tools.execute(
                ctx, "resolve_node", {"node_id": "kn_04", "outcome": "success"}
            )
            assert result["ok"] is True
        state = dict(room.state_json or {})
        assert "clue_08" not in (state.get("clues") or [])
        with db_session() as session:
            public_page = session.scalar(
                select(ItemInstance).where(
                    ItemInstance.room_id == room_id,
                    ItemInstance.name == "被撕下的日记页",
                    ItemInstance.container == "public",
                )
            )
            assert public_page is None
    finally:
        db.__exit__(None, None, None)

    # 艾达没有残页：确定性拒绝。
    ada_ctx, _, ada_db = _member_ctx(service, room_id, ada_profile_id)
    try:
        denied = service.tools.execute(
            ada_ctx, "discover_clue", {"clue_id": "clue_08"}
        )
        assert denied["ok"] is False
        assert "被撕下的日记页" in str(denied.get("error") or denied)
    finally:
        ada_db.__exit__(None, None, None)

    # 卢卡斯实际持有残页：允许发现 clue_08。
    lucas_ctx, _, lucas_db = _member_ctx(service, room_id, lucas_profile_id)
    try:
        discovered = service.tools.execute(
            lucas_ctx, "discover_clue", {"clue_id": "clue_08"}
        )
        assert discovered["ok"] is True
        assert discovered["result"]["clue"]["id"] == "clue_08"
    finally:
        lucas_db.__exit__(None, None, None)


def test_shared_page_allows_other_player_to_discover_clue() -> None:
    """物品公开后，其他玩家可以读取残页；约束来自实时归属而不是永久禁令。"""
    room_id, lucas_profile_id = _create_sleeper_room("lucas_fenn")
    ada_profile_id = _second_profile()
    RoomService().join_room(
        room_id,
        ada_profile_id,
        {"source": "pregen", "id": "ada_morrow"},
    )
    RoomService().set_ready(room_id, ada_profile_id, True)
    service = GameService()
    service.start(room_id, profile_id=lucas_profile_id)
    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
        state["current_node_id"] = "kn_04"
        state["resolved_nodes"] = ["kn_01", "kn_03"]
        service.repo.update_state(session, room, state)
        page_id = session.scalar(
            select(ItemInstance.id).where(
                ItemInstance.room_id == room_id,
                ItemInstance.name == "被撕下的日记页",
                ItemInstance.owner_profile_id == lucas_profile_id,
            )
        )
        assert page_id is not None

    lucas_ctx, _, lucas_db = _member_ctx(service, room_id, lucas_profile_id)
    try:
        shared = service.tools.execute(
            lucas_ctx, "share_item", {"item_id": int(page_id)}
        )
        assert shared["ok"] is True
    finally:
        lucas_db.__exit__(None, None, None)

    ada_ctx, _, ada_db = _member_ctx(service, room_id, ada_profile_id)
    try:
        discovered = service.tools.execute(
            ada_ctx, "discover_clue", {"clue_id": "clue_08"}
        )
        assert discovered["ok"] is True
        assert discovered["result"]["clue"]["id"] == "clue_08"
    finally:
        ada_db.__exit__(None, None, None)
