from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService


def _create_coc_room() -> int:
    profile = next(
        profile
        for profile in ProfileService().ensure_profiles()
        if profile["slot"] == "coc"
    )
    return RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="coc7e",
            content_pack_id="core_coc7e",
            module_id="the_thirteenth_bell",
            character={"source": "pregen", "id": "reporter"},
        )
    )


def test_coc_golden_flow() -> None:
    room_id = _create_coc_room()
    service = GameService()

    view = service.get_session(room_id)
    assert view.title == "第十三声钟"
    assert view.ruleset["id"] == "coc7e"
    assert view.ruleset["version"] == "1.0"
    assert view.module["id"] == "the_thirteenth_bell"
    assert view.character_panel["template"] == "coc7e.v1"
    assert view.map.mode == "zone"
    assert view.character.hp == 11
    assert view.character.sanity == 60

    view = service.start(room_id)
    assert "第十三声" in view.messages[0].text

    # 向 NPC 打听：只给公开信息。
    view = service.act(room_id, "我向旅店老板打听钟声和失踪的人")
    texts = [message.text for message in view.messages]
    assert any("钟楼附近" in text for text in texts)
    assert all("把耳朵献给了钟" not in text for text in texts)

    # 关键节点 1：钟楼抓痕。
    view = service.act(room_id, "我调查钟楼门上的抓痕")
    assert view.state["current_node_id"] == "kn_02"
    assert "clue_01" in view.state["clues"]

    # 关键节点 2：钟室影子，触发理智检定并损失 1 点 SAN。
    view = service.act(room_id, "我上楼查看钟室里的影子")
    assert view.state["current_node_id"] == "kn_03"
    assert view.character.sanity == 59

    # 关键节点 3：割断钟绳，钟腹深处传来第二声。
    view = service.act(room_id, "我割断钟绳阻止第十三声")
    assert view.state["current_node_id"] == "kn_04"
    assert view.character.hp == 9

    # 关键节点 4：钟腹内壁的刻字。
    view = service.act(room_id, "我攀进钟腹查看内壁的刻字")
    assert view.state["current_node_id"] == "kn_05"
    assert "clue_04" in view.state["clues"]

    # 关键节点 5：让钟彻底沉默，触发结局。
    view = service.act(room_id, "我割断最后一根钟绳，让钟彻底沉默")
    assert view.ended is True
    assert view.state["ending_id"] == "ending_silence"
    assert "割断钟绳" in (view.ending or "")
    assert view.character.hp == 9

    events = service.get_events(room_id)
    seqs = [event["seq"] for event in events]
    assert seqs == list(range(1, len(seqs) + 1))
    assert any(
        event["type"] == "check.resolved" and event["payload"].get("kind") == "sanity"
        for event in events
    )
    assert any(
        event["type"] == "state.changed" and event["payload"].get("field") == "san"
        for event in events
    )
    assert all(event["ruleset_id"] == "coc7e" for event in events)
    assert all(event["ruleset_version"] == "1.0" for event in events)

    # 玩家可见文本不暴露节点 ID 与 NPC 秘密。
    texts = [message.text for message in view.messages]
    assert all("kn_" not in text for text in texts)
    assert all("把耳朵献给了钟" not in text for text in texts)
