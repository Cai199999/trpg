from fastapi.testclient import TestClient


def _coc_profile(client: TestClient) -> dict:
    return next(
        item
        for item in client.get("/api/v1/me/profiles").json()["items"]
        if item["slot"] == "coc"
    )


def _create_room(client: TestClient, **overrides) -> dict:
    profile = _coc_profile(client)
    payload = {
        "profile_id": profile["id"],
        "ruleset_id": "coc7e",
        "content_pack_id": "core_coc7e",
        "module_id": "the_sleepless_castle",
        **overrides,
    }
    response = client.post("/api/v1/rooms", json=payload)
    assert response.status_code == 200, response.text
    return response.json()


def test_lobby_lists_sleepless_castle_with_four_scoped_pregens(
    client: TestClient,
) -> None:
    profile = _coc_profile(client)
    lobby = client.get("/api/v1/me/lobby", params={"profile_id": profile["id"]}).json()[
        "lobby"
    ]
    presets = {item["id"]: item for item in lobby["official_presets"]}
    new = presets["the_sleepless_castle"]
    assert new["players"]["max"] == 4
    assert new["players"]["recommended"] == 4
    pregen_ids = [item["id"] for item in new["pregens"]]
    assert pregen_ids == [
        "william_harper",
        "ada_morrow",
        "lucas_fenn",
        "mara_voss",
    ]
    # 私家侦探只出现在新故事里，不污染第十三声钟。
    old_ids = [item["id"] for item in presets["the_thirteenth_bell"]["pregens"]]
    assert "william_harper" not in old_ids


def test_sleepless_castle_uses_william_and_keeps_player_points(
    client: TestClient,
) -> None:
    created = _create_room(
        client, character={"source": "pregen", "id": "william_harper"}
    )
    character = created["character"]
    assert character["name"] == "威廉·哈珀"
    from app.infrastructure.content.loader import ContentPackLoader

    sheet = (
        ContentPackLoader().get("core_coc7e", "1.0.0").pregens["william_harper"].sheet
    )
    assert sheet["occupation"] == "私家侦探"
    assert character["attributes"] == {
        "str": 40,
        "con": 45,
        "siz": 50,
        "dex": 55,
        "app": 50,
        "int": 70,
        "pow": 45,
        "edu": 65,
    }
    skills = character["skills"]
    assert skills["spot_hidden"] == 80
    assert skills["psychology"] == 80
    assert skills["library_use"] == 80
    assert skills["persuade"] == 51
    assert skills["stealth"] == 50
    assert skills["disguise"] == 50


def test_sleepless_castle_defaults_to_its_own_pregen(client: TestClient) -> None:
    created = _create_room(client)
    assert created["character"]["name"] == "威廉·哈珀"


def test_pregen_cannot_cross_module(client: TestClient) -> None:
    profile = _coc_profile(client)
    response = client.post(
        "/api/v1/rooms",
        json={
            "profile_id": profile["id"],
            "ruleset_id": "coc7e",
            "content_pack_id": "core_coc7e",
            "module_id": "the_thirteenth_bell",
            "character": {"source": "pregen", "id": "william_harper"},
        },
    )
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "CHARACTER_NOT_FOUND"


def test_sleepless_castle_public_premise_does_not_spoil_detective() -> None:
    from app.infrastructure.content.loader import ContentPackLoader

    pack = ContentPackLoader().get("core_coc7e", "1.0.0")
    module = pack.module("the_sleepless_castle").data
    premise = module["premise"]
    assert "威廉" not in premise
    assert "私家侦探" not in premise
    assert "源头" in module["gm_truth"]
    william = pack.pregens["william_harper"].sheet
    assert "卢卡斯" in william["background"]["personal_description"]
    assert "恶灵" not in william["secret_line"]
    assert "源头" not in william["secret_line"]


def test_sleepless_castle_pregens_are_connected() -> None:
    from app.infrastructure.content.loader import ContentPackLoader

    pack = ContentPackLoader().get("core_coc7e", "1.0.0")
    backgrounds = {
        pid: pack.pregens[pid].sheet["background"]["personal_description"]
        for pid in ("william_harper", "ada_morrow", "lucas_fenn", "mara_voss")
    }
    assert "卢卡斯" in backgrounds["william_harper"]
    assert "威廉" in backgrounds["ada_morrow"]
    assert "维尔太太" in backgrounds["lucas_fenn"]
    assert "维尔太太" in backgrounds["mara_voss"]
    # 卢卡斯只因轻微异象邀请侦探，开局的可见卡不提前知道旧案。
    assert "异象" in backgrounds["lucas_fenn"]
    assert "二十年前" not in backgrounds["lucas_fenn"]
    assert "旧案" not in backgrounds["lucas_fenn"]


def test_sleepless_castle_opening_has_shared_surface_goal() -> None:
    """四人因不同理由留下，但开局必须有一个共同表面目标。"""
    from app.infrastructure.content.loader import ContentPackLoader

    module = (
        ContentPackLoader().get("core_coc7e", "1.0.0").module("the_sleepless_castle")
    )
    for text in (module.data["premise"], module.data["opening"]):
        assert "湿脚印和楼上的动静" in text
    assert "都得先弄清" in module.data["opening"]


def test_sleepless_castle_pregens_keep_opening_knowledge_boundaries() -> None:
    """玩家可见卡与开局暗线只写初始动机与怀疑，不提前泄露后续真相。"""
    from app.infrastructure.content.loader import ContentPackLoader

    pack = ContentPackLoader().get("core_coc7e", "1.0.0")
    sheets = {
        pid: pack.pregens[pid].sheet
        for pid in ("william_harper", "ada_morrow", "lucas_fenn", "mara_voss")
    }
    backgrounds = {
        pid: sheet["background"]["personal_description"]
        for pid, sheet in sheets.items()
    }

    # 威廉：受邀查异象是第一动机；怀疑睡眠与异象有关，但不是知道真相。
    assert "邀请" in backgrounds["william_harper"]
    assert "异象" in backgrounds["william_harper"]
    assert "怀疑自己的睡眠问题" in backgrounds["william_harper"]
    assert "真正原因" in backgrounds["william_harper"]
    assert "不知道" not in backgrounds["william_harper"]
    assert "怀疑" in sheets["william_harper"]["secret_line"]
    assert "真正原因" in sheets["william_harper"]["secret_line"]

    # 艾达：开局只写睡眠医生/梦游研究方向与观察，不提前写异象关联或后续贪欲。
    assert "研究方向正是梦游" in backgrounds["ada_morrow"]
    assert "职责" in backgrounds["ada_morrow"]
    assert "异象" not in backgrounds["ada_morrow"]
    assert "异象" not in sheets["ada_morrow"]["secret_line"]
    assert "隐瞒" not in backgrounds["ada_morrow"]

    # 卢卡斯：开局只知道轻微异象，不提前知道二十年前旧案/仪式/残页与钟声的关系。
    assert "查清异象" in backgrounds["lucas_fenn"] or "查明异象" in backgrounds["lucas_fenn"]
    assert "档案员" in backgrounds["lucas_fenn"]
    assert "二十年前" not in backgrounds["lucas_fenn"]
    assert "仪式" not in backgrounds["lucas_fenn"]
    assert "残页" not in backgrounds["lucas_fenn"]
    assert "还没把那页纸和堡里的怪事联系起来" in sheets["lucas_fenn"]["secret_line"]

    # 玛拉：不把威廉写成已确认的嫌疑人；保留保住工作的动机。
    assert "保住工作" in backgrounds["mara_voss"]
    assert "威廉" not in backgrounds["mara_voss"]
    assert "异象" not in backgrounds["mara_voss"]

    # 开局可见卡与暗线不得出现后续揭露的结论或仪式/旧案词。
    forbidden = (
        "源头",
        "附身",
        "仪式核心",
        "占据",
        "二十年前",
        "失踪案",
        "钟声",
    )
    for pid, sheet in sheets.items():
        texts = (
            sheet["background"]["personal_description"],
            sheet["secret_line"],
        )
        for text in texts:
            for word in forbidden:
                assert word not in text, f"{pid} 开局泄露了后续信息：{word}"

    # gm_truth 保存 KP 真相、角色后续演进，并绑定到结论确认。
    truth = (
        ContentPackLoader()
        .get("core_coc7e", "1.0.0")
        .module("the_sleepless_castle")
        .data["gm_truth"]
    )
    assert "gm_truth 是 KP 的真相，不是角色已知" in truth
    assert "concl_william_source" in truth
    assert "放大她的研究欲/贪欲" in truth
    assert "刻意隐瞒自己撕下的残页" in truth


def test_sleepless_castle_ritual_uses_name_and_last_bell() -> None:
    """仪式刻的是要进来的灵魂的名字，最后一声钟声带走名字并完成替换。"""
    from app.infrastructure.content.loader import ContentPackLoader

    module = (
        ContentPackLoader().get("core_coc7e", "1.0.0").module("the_sleepless_castle")
    )
    truth = module.data["gm_truth"]
    assert "最后一声钟声" in truth
    assert "带走名字" in truth
    assert "威廉的灵魂" in truth and "游荡" in truth
    assert "祂" in truth  # 只作为二十年前的背景
    assert "下一个城堡的主人" in truth
    assert "祭品" in truth
    assert "共同主线" in truth

    timing = next(
        item for item in module.data["conclusions"] if item["id"] == "concl_bell_timing"
    )
    assert "最后一声" in timing["text"]
    assert "名字只是名字" in timing["text"]

    lost = next(item for item in module.data["endings"] if item["id"] == "ending_lost")
    assert "祭品" in lost["epilogue"]


def test_sleepless_castle_opening_handles_insiders_and_outsiders() -> None:
    """不是“四名受邀者”：两名外来者 + 两名堡内成员，各自理由不同。"""
    from app.infrastructure.content.loader import ContentPackLoader

    module = (
        ContentPackLoader().get("core_coc7e", "1.0.0").module("the_sleepless_castle")
    )
    assert "不同的理由" in module.data["opening"]
    assert "三个人" in module.data["opening"]
    assert "第四个人" in module.data["opening"]
    assert "受邀者" not in module.data["opening"]
    assert "受邀者" not in module.data["premise"]
    assert "三个人先聚在门厅" in module.data["premise"]


def test_sleepless_castle_public_texts_use_plural_you() -> None:
    """公开文本用“你们”；单数“你”只留给 GM 密语/暗线。"""
    import re

    from app.infrastructure.content.loader import ContentPackLoader

    module = (
        ContentPackLoader().get("core_coc7e", "1.0.0").module("the_sleepless_castle")
    )
    public_texts = [module.data["premise"], module.data["opening"]]
    public_texts += [item.get("text", "") for item in module.data["clues"]]
    for ending in module.data["endings"]:
        public_texts += [ending.get("summary", ""), ending.get("epilogue", "")]
    for node in module.data["key_nodes"]:
        public_texts += list((node.get("guidance") or {}).values())
    public_texts += [npc.get("reply", "") for npc in module.data["npcs"]]
    for hook in module.data["hook_events"]:
        public_texts.append(hook.get("text", ""))
        public_texts.append((hook.get("followup") or {}).get("text", ""))
    public_texts += [item.get("text", "") for item in module.data["world_events"]]

    singular = re.compile(r"(?<!你)你(?!们)")
    offenders = [text for text in public_texts if singular.search(str(text))]
    assert offenders == []


def test_ada_private_sleep_log_is_reward_clue() -> None:
    from app.infrastructure.content.loader import ContentPackLoader

    pack = ContentPackLoader().get("core_coc7e", "1.0.0")
    module = pack.module("the_sleepless_castle")
    clues = {item["id"]: item for item in module.data["clues"]}
    assert clues["clue_10"]["node_id"] == "kn_04"
    assert clues["clue_10"]["tier"] == "reward"
    assert "concl_william_source" in clues["clue_10"]["conclusion_ids"]
    assert "第一晚" in clues["clue_10"]["text"]
    assert "几乎每夜" not in clues["clue_10"]["text"]
    source = next(
        item
        for item in module.data["conclusions"]
        if item["id"] == "concl_william_source"
    )
    assert "clue_10" in source["evidence_pool"]

    ada = pack.pregens["ada_morrow"].sheet
    assert "梦游" in ada["secret_line"]
    assert "记录" in ada["secret_line"]


def test_mara_secret_keeps_vale_and_key() -> None:
    from app.infrastructure.content.loader import ContentPackLoader

    mara = ContentPackLoader().get("core_coc7e", "1.0.0").pregens["mara_voss"].sheet
    assert "维尔太太" in mara["secret_line"]
    assert "钥匙" in mara["secret_line"]
    assert "同谋" in mara["secret_line"]
    # 威廉频繁夜行是后续剧情，不在开局暗线里。
    assert "威廉" not in mara["secret_line"]


def test_mara_is_servant_and_vale_keeps_tower_keys() -> None:
    """玛拉是偶尔巡夜的仆人；塔楼钥匙由维尔太太自己保管。"""
    from app.infrastructure.content.loader import ContentPackLoader

    pack = ContentPackLoader().get("core_coc7e", "1.0.0")
    mara = pack.pregens["mara_voss"].sheet
    assert mara["occupation"] == "城堡仆人"
    assert "钥匙串" not in mara["inventory"]
    description = mara["background"]["personal_description"]
    assert "从出生起就在黑鸦堡" in description
    assert "仆人" in description and "偶尔" in description and "巡夜" in description
    assert "保管钥匙" not in description
    assert "负责锁门" not in description
    assert "塔楼门" not in description
    assert "我的钥匙" not in mara["secret_line"]
    assert "维尔太太" in mara["secret_line"] and "钥匙" in mara["secret_line"]

    module = pack.module("the_sleepless_castle").data
    assert "仆人从出生起就在堡里" in module["premise"] and "看守" not in module["premise"]
    assert "仆人" in module["opening"] and "看守" not in module["opening"]
    npc = module["npcs"][0]
    knowledge = " ".join(npc["knowledge"])
    assert "由她自己保管" in knowledge
    assert "值夜钥匙串" not in knowledge
    assert "由我保管" in npc["reply"]
    assert "值夜钥匙串" not in npc["secret"]
    assert "自己保管的钥匙" in npc["secret"]
    event = next(
        item for item in module["npc_events"] if item["id"] == "vale_ally_warning"
    )
    assert "钥匙" in event["text"] and "玛拉" in event["text"]
    assert "看守玛拉" not in event["text"]


def test_bell_timing_has_testimony_fallback() -> None:
    """卢卡斯不交残页时，仍可用钟腹铭文 + 维尔太太的记忆形成时机结论。"""
    from app.infrastructure.content.loader import ContentPackLoader

    module = (
        ContentPackLoader().get("core_coc7e", "1.0.0").module("the_sleepless_castle")
    )
    clues = {item["id"]: item for item in module.data["clues"]}
    assert clues["clue_11"]["node_id"] == "kn_05"
    assert clues["clue_11"]["tier"] == "reward"
    assert clues["clue_11"]["source_group"] == "testimony"
    assert "concl_bell_timing" in clues["clue_11"]["conclusion_ids"]
    timing = next(
        item for item in module.data["conclusions"] if item["id"] == "concl_bell_timing"
    )
    assert {"clue_09", "clue_11"} <= set(timing["evidence_pool"])


def test_pregens_secret_lines_hold_key_pieces_and_costs() -> None:
    """关键拼图与代价只进各自暗线，不推到公共桌面。"""
    from app.infrastructure.content.loader import ContentPackLoader

    pregens = ContentPackLoader().get("core_coc7e", "1.0.0").pregens
    ada = pregens["ada_morrow"].sheet["secret_line"]
    lucas = pregens["lucas_fenn"].sheet["secret_line"]
    mara = pregens["mara_voss"].sheet["secret_line"]
    william = pregens["william_harper"].sheet["secret_line"]
    assert "私人睡眠记录" in ada and "宝贵的研究资料" in ada
    assert "旧日记的一页" in lucas and "档案箱底" in lucas
    assert "那页纸" in lucas and "还没" in lucas
    assert "钥匙" in mara and "同谋" in mara
    assert "睡眠" in william and "更差" in william
    assert "怀疑" in william and "真正原因" in william


def test_story_instance_keeps_question_at_end() -> None:
    from app.application.story_service import StoryService

    instance = StoryService().instantiate(
        {"id": "demo", "opening": "门开着。你们准备先查哪里？"}, seed=3
    )
    assert instance["opening"].endswith("？")
    assert "本局细节" in instance["opening"]


def test_sleepless_castle_nodes_have_pacing_pressure() -> None:
    from app.infrastructure.content.loader import ContentPackLoader

    module = (
        ContentPackLoader().get("core_coc7e", "1.0.0").module("the_sleepless_castle")
    )
    pressures = {node.get("pressure") for node in module.data["key_nodes"]}
    assert {"low", "normal", "high"} <= pressures


def test_sleepless_castle_bell_timing_endings() -> None:
    from app.domain.story_graph import select_ending
    from app.infrastructure.content.loader import ContentPackLoader

    module = (
        ContentPackLoader().get("core_coc7e", "1.0.0").module("the_sleepless_castle")
    )
    clues = {clue["id"]: clue for clue in module.data["clues"]}
    assert clues["clue_08"]["node_id"] == "kn_04"
    assert clues["clue_09"]["node_id"] == "kn_05"
    assert clues["clue_08"]["source_group"] != clues["clue_09"]["source_group"]

    conclusions = {item["id"]: item for item in module.data["conclusions"]}
    timing = conclusions["concl_bell_timing"]
    assert {"clue_08", "clue_09", "clue_11"} <= set(timing["evidence_pool"])
    assert "knows_bell_timing" in timing["unlocks"]["flags"]

    endings = {item["id"]: item for item in module.data["endings"]}
    assert "flag:knows_bell_timing" in endings["ending_seal"]["condition"]["all"]
    assert endings["ending_seal"]["choice"] == "write_after_bell"
    assert endings["ending_lost"]["choice"] == "write_before_bell"
    assert endings["ending_cut"]["choice"] == "cut_rope"
    assert endings["ending_cost"]["choice"] == "stop_writing"

    state = {
        "flags": [
            "knows_william_source",
            "knows_ritual_mechanism",
            "knows_bell_timing",
        ]
    }
    seal = select_ending(
        module.data,
        state,
        "failure",
        "",
        choice="write_after_bell",
    )
    assert seal is not None and seal["id"] == "ending_seal"

    lost = select_ending(
        module.data,
        state,
        "success",
        "",
        choice="write_before_bell",
    )
    assert lost is not None and lost["id"] == "ending_lost"

    cut = select_ending(
        module.data,
        state,
        "failure",
        "",
        choice="cut_rope",
    )
    assert cut is not None and cut["id"] == "ending_cut"

    cost = select_ending(
        module.data,
        state,
        "failure",
        "",
        choice="stop_writing",
    )
    assert cost is not None and cost["id"] == "ending_cost"


def test_sleepless_castle_finale_choice_beats_one_bad_roll() -> None:
    """同一状态、不同选择必须得到不同结局；检定失败只算代价。"""
    from app.domain.story_graph import (
        available_ending_choices,
        infer_ending_choice,
        select_ending,
    )
    from app.infrastructure.content.loader import ContentPackLoader

    module = (
        ContentPackLoader().get("core_coc7e", "1.0.0").module("the_sleepless_castle")
    )
    state = {
        "flags": [
            "knows_william_source",
            "knows_ritual_mechanism",
            "knows_bell_timing",
        ]
    }
    choices = {item["choice"] for item in available_ending_choices(module.data, state)}
    assert choices == {
        "write_after_bell",
        "write_before_bell",
        "cut_rope",
        "stop_writing",
    }

    picked = {
        select_ending(module.data, state, "failure", "", choice=choice)["id"]
        for choice in choices
    }
    assert picked == {
        "ending_seal",
        "ending_lost",
        "ending_cut",
        "ending_cost",
    }

    # 规划器漏传 choice 时，用行动原文推断，且长关键词优先。
    assert (
        infer_ending_choice(module.data, state, "我等钟声走完再补名字")
        == "write_after_bell"
    )
    assert (
        infer_ending_choice(module.data, state, "我割断钟绳让最后一声不响")
        == "cut_rope"
    )


def test_sleepless_castle_seal_choice_is_gated_by_knowledge() -> None:
    """没有钟声时机知识时，不应把“钟声后落笔”列为可选结局。"""
    from app.domain.story_graph import available_ending_choices

    from app.infrastructure.content.loader import ContentPackLoader

    module = (
        ContentPackLoader().get("core_coc7e", "1.0.0").module("the_sleepless_castle")
    )
    choices = {
        item["choice"]
        for item in available_ending_choices(
            module.data,
            {"flags": ["knows_william_source", "knows_ritual_mechanism"]},
        )
    }
    assert "write_after_bell" not in choices
    assert {"write_before_bell", "cut_rope", "stop_writing"} <= choices


def test_sleepless_castle_name_and_items_stay_natural() -> None:
    from app.infrastructure.content.loader import ContentPackLoader

    module = (
        ContentPackLoader().get("core_coc7e", "1.0.0").module("the_sleepless_castle")
    )
    assert module.title == "黑鸦堡的雨夜"
    assert "第" not in module.title
    nodes = {node["id"]: node for node in module.data["key_nodes"]}
    assert any(node.get("key_items") for node in nodes.values())
    assert any(node.get("session_items") for node in nodes.values())
    session = next(node["session_items"][0] for node in nodes.values() if node.get("session_items"))
    assert session["effects"]
    assert any(node.get("failure_effects") for node in nodes.values())


def test_host_can_change_ai_role_and_capacity_is_enforced(
    client: TestClient,
) -> None:
    created = _create_room(
        client,
        character={"source": "pregen", "id": "william_harper"},
        visibility="private",
    )
    room_id = created["session_id"]
    profile = _coc_profile(client)

    added = client.post(
        f"/api/v1/rooms/{room_id}/ai-members",
        json={
            "profile_id": profile["id"],
            "character": {"source": "pregen", "id": "ada_morrow"},
        },
    )
    assert added.status_code == 200, added.text
    ai_member = next(m for m in added.json()["members"] if m["is_ai"])
    assert ai_member["display_name"] == "艾达·莫罗"
    assert ai_member["character_preset"] is True
    assert ai_member["character_regeneratable"] is False

    blocked = client.put(
        f"/api/v1/rooms/{room_id}/ai-members/{ai_member['member_id']}/character",
        json={
            "profile_id": profile["id"],
            "character": {"source": "pregen", "id": "lucas_fenn"},
        },
    )
    assert blocked.status_code == 403
    assert blocked.json()["error"]["code"] == "AI_CHARACTER_MANAGED"

    # AI 正在扮演预设角色时不允许重新生成（也不允许换池中其他预设）。
    regenerated = client.post(
        f"/api/v1/rooms/{room_id}/ai-members/{ai_member['member_id']}/regenerate",
        json={"profile_id": profile["id"]},
    )
    assert regenerated.status_code == 409
    assert regenerated.json()["error"]["code"] == "AI_PRESET_CHARACTER_LOCKED"
    refreshed = client.get(
        f"/api/v1/rooms/{room_id}",
        params={"profile_id": profile["id"]},
    )
    assert refreshed.status_code == 200
    ai_after_reject = next(
        m for m in refreshed.json()["members"] if m["is_ai"]
    )
    assert ai_after_reject["display_name"] == "艾达·莫罗"
    assert ai_after_reject["character_preset"] is True
    assert ai_after_reject["character_regeneratable"] is False

    # 房间上限 4：已有房主 + 1 AI，还能加 2 个；第 4 个 AI 必须被拒绝。
    for _ in range(2):
        response = client.post(
            f"/api/v1/rooms/{room_id}/ai-members",
            json={"profile_id": profile["id"]},
        )
        assert response.status_code == 200, response.text
    full = client.post(
        f"/api/v1/rooms/{room_id}/ai-members",
        json={"profile_id": profile["id"]},
    )
    assert full.status_code == 409
    assert full.json()["error"]["code"] == "ROOM_FULL"
    assert added.json()["max_players"] == 4
    assert refreshed.json()["max_players"] == 4


def test_host_cannot_take_preset_already_used_by_ai(
    client: TestClient,
) -> None:
    """主持人换卡也要遵守预设角色唯一，不能和 AI 重复。"""
    created = _create_room(
        client,
        character={"source": "pregen", "id": "william_harper"},
        visibility="private",
    )
    room_id = created["session_id"]
    profile = _coc_profile(client)

    added = client.post(
        f"/api/v1/rooms/{room_id}/ai-members",
        json={
            "profile_id": profile["id"],
            "character": {"source": "pregen", "id": "ada_morrow"},
        },
    )
    assert added.status_code == 200, added.text

    blocked = client.put(
        f"/api/v1/rooms/{room_id}/character",
        json={
            "profile_id": profile["id"],
            "character": {"source": "pregen", "id": "ada_morrow"},
        },
    )
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["error"]["code"] == "CHARACTER_ALREADY_TAKEN"

    allowed = client.put(
        f"/api/v1/rooms/{room_id}/character",
        json={
            "profile_id": profile["id"],
            "character": {"source": "pregen", "id": "lucas_fenn"},
        },
    )
    assert allowed.status_code == 200, allowed.text
    host = next(member for member in allowed.json()["members"] if member["role"] == "host")
    assert host["character_name"] == "卢卡斯·费恩"


def test_pregen_gender_is_fixed_and_items_are_not_on_character_panel(
    client: TestClient,
) -> None:
    created = _create_room(
        client,
        character={"source": "pregen", "id": "ada_morrow"},
    )
    room_id = created["session_id"]
    profile = _coc_profile(client)
    view = client.get(
        f"/api/v1/rooms/{room_id}", params={"profile_id": profile["id"]}
    ).json()
    panel = view["character_panel"]
    assert "inventory" not in {section["id"] for section in panel["sections"]}
    fields = {
        field["id"]: field
        for section in panel["sections"]
        for field in section.get("fields", [])
    }
    assert fields["gender"]["label"] == "性别"
    assert fields["gender"]["kind"] == "row"
    assert fields["gender"]["value"] == "女"


def test_pregen_inventory_lands_in_personal_backpack(
    client: TestClient,
) -> None:
    created = _create_room(
        client,
        character={"source": "pregen", "id": "ada_morrow"},
    )
    room_id = created["session_id"]
    profile = _coc_profile(client)
    data = client.get(
        f"/api/v1/rooms/{room_id}/items", params={"profile_id": profile["id"]}
    ).json()
    items = {item["name"]: item for item in data["items"]}
    expected = {"病例本", "私人睡眠记录", "镇静剂", "手电"}
    assert expected <= set(items)
    assert all(items[name]["container"] == "personal" for name in expected)


def test_share_item_moves_same_item_to_public(client: TestClient) -> None:
    created = _create_room(
        client,
        character={"source": "pregen", "id": "ada_morrow"},
    )
    room_id = created["session_id"]
    profile = _coc_profile(client)
    client.post(f"/api/v1/rooms/{room_id}/start", params={"profile_id": profile["id"]})
    data = client.get(
        f"/api/v1/rooms/{room_id}/items", params={"profile_id": profile["id"]}
    ).json()
    item = next(item for item in data["items"] if item["name"] == "私人睡眠记录")
    shared = client.post(
        f"/api/v1/rooms/{room_id}/items/{item['id']}/share",
        params={"profile_id": profile["id"]},
    )
    assert shared.status_code == 200, shared.text
    result = shared.json()
    assert result["item"]["id"] == item["id"]
    assert result["item"]["container"] == "public"
    after = client.get(
        f"/api/v1/rooms/{room_id}/items", params={"profile_id": profile["id"]}
    ).json()
    moved = next(entry for entry in after["items"] if entry["id"] == item["id"])
    assert moved["container"] == "public"
