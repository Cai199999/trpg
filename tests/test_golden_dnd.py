from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService


def _create_dnd_room() -> int:
    profile = next(
        profile
        for profile in ProfileService().ensure_profiles()
        if profile["slot"] == "dnd"
    )
    return RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="dnd5e_srd",
            content_pack_id="core_dnd5e_srd",
            module_id="the_grey_stone_oath",
            character={"source": "pregen", "id": "ranger"},
        )
    )


def test_dnd_golden_flow() -> None:
    room_id = _create_dnd_room()
    service = GameService()

    view = service.get_session(room_id)
    assert view.title == "灰石誓约"
    assert view.ruleset["id"] == "dnd5e_srd"
    assert view.ruleset["version"] == "5.1"
    assert view.ruleset["license"]["name"] == "CC-BY-4.0"
    assert "System Reference Document 5.1" in view.ruleset["license"]["attribution"]
    assert view.character_panel["template"] == "dnd5e_srd.v1"
    assert view.character.hp == 24
    assert view.map.mode == "grid"
    assert view.map.grid["width"] == 12
    assert view.map.tokens[0].x == 2

    view = service.start(room_id)
    assert "石桥村" in view.messages[0].text

    # 社交：向村长打听。
    view = service.act(room_id, "我向村长打听矿坑和哈罗德")
    texts = [message.text for message in view.messages]
    assert any("矿坑三天前" in text for text in texts)
    assert all("看守祭坛下的封印" not in text for text in texts)

    # 节点 1：说服村长。
    view = service.act(room_id, "我盘问村长矿坑的位置")
    assert view.state["current_node_id"] == "kn_02"

    # 节点 2：调查矿坑痕迹。
    view = service.act(room_id, "我调查矿坑入口的痕迹")
    assert view.state["current_node_id"] == "kn_03"
    assert "clue_02" in view.state["clues"]

    # 节点 3：祭坛战斗，打断誓约念诵。
    view = service.act(room_id, "我冲向灰石祭坛攻击守誓者")
    assert view.state["current_node_id"] == "kn_04"
    assert view.character.hp == 21

    # 节点 4：祭坛深处的低语。
    view = service.act(room_id, "我靠近祭坛深处听守誓者的低语")
    assert view.state["current_node_id"] == "kn_05"
    # 本轮 arcana 检定失败：失败只付出代价，不发放核心线索。
    assert view.state["node_outcomes"]["kn_04"] == "failure"
    assert "clue_04" not in view.state["clues"]

    # 节点 5：毁掉祭坛，拒绝誓约，触发结局。
    view = service.act(room_id, "我毁掉灰石祭坛，拒绝这份誓约")
    assert view.ended is True
    assert view.state["ending_id"] == "ending_oath_broken"
    assert "毁掉灰石祭坛" in (view.ending or "")
    assert view.character.hp == 21

    events = service.get_events(room_id)
    seqs = [event["seq"] for event in events]
    assert seqs == list(range(1, len(seqs) + 1))
    checks = [event["payload"] for event in events if event["type"] == "check.resolved"]
    assert any(
        check.get("skill") == "persuasion" and check.get("success") for check in checks
    )
    assert any(
        check.get("skill") == "investigation" and check.get("success")
        for check in checks
    )
    assert any(
        check.get("attack") == "shortsword" and check.get("hit") for check in checks
    )
    assert all(event["ruleset_id"] == "dnd5e_srd" for event in events)
    assert all(event["ruleset_version"] == "5.1" for event in events)

    # 玩家可见文本不暴露节点 ID 与 NPC 秘密。
    texts = [message.text for message in view.messages]
    assert all("kn_" not in text for text in texts)
    assert all("看守祭坛下的封印" not in text for text in texts)
