from fastapi.testclient import TestClient

from app.application.character_template_service import CharacterTemplateService


def _coc_room(client: TestClient) -> tuple[int, int]:
    profiles = {
        item["slot"]: item for item in client.get("/api/v1/me/profiles").json()["items"]
    }
    profile = profiles["coc"]
    created = client.post(
        "/api/v1/rooms",
        json={
            "profile_id": profile["id"],
            "ruleset_id": "coc7e",
            "content_pack_id": "core_coc7e",
            "module_id": "the_thirteenth_bell",
            "character": {"source": "pregen", "id": "reporter"},
        },
    ).json()
    return created["session_id"], profile["id"]


def test_builtin_template_matches_archaeologist() -> None:
    service = CharacterTemplateService()
    template = service.match("我想成为一个考古学家")
    assert template is not None
    assert template["label"] == "考古学家"
    assert "过去埋着的真相" in template["belief"]


def test_custom_template_can_be_saved_and_matched() -> None:
    service = CharacterTemplateService()
    saved = service.save_template(
        key="diver",
        label="潜水员",
        aliases=["潜水员", "潜水"],
        belief="水下没有秘密，只有还没被看见的东西。",
        secret_line="我隐瞒了一次没有上报的沉船事故。",
        description="水下作业与沉船探索。",
    )
    assert saved["label"] == "潜水员"
    matched = CharacterTemplateService().match("我想成为潜水员")
    assert matched is not None
    assert matched["key"] == "diver"
    assert matched["secret_line"].startswith("我隐瞒了一次")


def test_agent_uses_saved_template(client: TestClient) -> None:
    CharacterTemplateService().save_template(
        key="photographer",
        label="摄影师",
        aliases=["摄影师", "摄影"],
        belief="画面会记住人刻意忘掉的东西。",
        secret_line="我隐瞒了一张不该拍到的照片。",
    )
    room_id, profile_id = _coc_room(client)
    form = client.get(
        f"/api/v1/rooms/{room_id}/character-form",
        params={"profile_id": profile_id},
    ).json()
    reply = client.post(
        "/api/v1/me/characters/chat",
        json={
            "profile_id": profile_id,
            "messages": [{"role": "user", "content": "我想成为一个摄影师"}],
            "draft": form["base_sheet"],
            "room_id": room_id,
        },
    ).json()
    sheet = reply["sheet"]
    assert sheet["occupation"] == "摄影师"
    assert sheet["background"]["ideology"] == "画面会记住人刻意忘掉的东西。"
    assert sheet["secret_line"].startswith("我隐瞒了一张")


def test_agent_does_not_inject_builtin_template_belief(client: TestClient) -> None:
    from app.application.character_template_service import BUILTIN_TEMPLATE_BELIEFS

    room_id, profile_id = _coc_room(client)
    form = client.get(
        f"/api/v1/rooms/{room_id}/character-form",
        params={"profile_id": profile_id},
    ).json()
    reply = client.post(
        "/api/v1/me/characters/chat",
        json={
            "profile_id": profile_id,
            "messages": [
                {"role": "user", "content": "我想成为一名医生，见过太多救不回来的人。"}
            ],
            "draft": form["base_sheet"],
            "room_id": room_id,
        },
    ).json()
    belief = str(reply["sheet"]["background"].get("ideology") or "")
    assert belief not in BUILTIN_TEMPLATE_BELIEFS
