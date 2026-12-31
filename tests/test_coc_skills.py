import copy
import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.application.character_agent_service import CharacterAgentService
from app.domain.coc_skills import (
    best_social_approach,
    skill_base,
    skill_budget,
    skill_spending,
    social_profile,
)
from app.infrastructure.content.loader import ContentPackLoader
from support import inline_character
from app.rulesets.factory import default_registry

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "data" / "golden" / "characters" / "harvey_walters_coc7e.json"


def _profiles(client: TestClient) -> dict[str, dict]:
    return {
        item["slot"]: item for item in client.get("/api/v1/me/profiles").json()["items"]
    }


def _coc_room(client: TestClient) -> tuple[int, int]:
    profile = _profiles(client)["coc"]
    created = client.post(
        "/api/v1/rooms",
        json={
            "profile_id": profile["id"],
            "ruleset_id": "coc7e",
            "content_pack_id": "core_coc7e",
            "story_source": "generated",
            "tags": ["cosmic_horror", "dark", "investigation"],
            "character": inline_character("core_coc7e"),
        },
    ).json()
    return created["session_id"], profile["id"]


def test_skill_focus_recognizes_occult_and_outdoors() -> None:
    from app.rulesets.coc7e.character_rules import CocCharacterRulesAdapter

    service = CocCharacterRulesAdapter()

    assert service._skill_focus("我想成为神秘学学者，研究禁忌仪式") == "occult"
    assert service._skill_priority("occult")[:2] == ["occult", "library_use"]
    assert service._skill_focus("我是牧羊人，常年在高地牧场") == "outdoors"
    assert service._skill_priority("outdoors")[:2] == [
        "natural_world",
        "survival",
    ]


def test_latest_message_wins_for_occupation_and_secret() -> None:
    service = CharacterAgentService()
    sheet = copy.deepcopy(
        ContentPackLoader().get("core_coc7e", "1.0.0").pregen("reporter").sheet
    )
    sheet["occupation"] = "侦探"
    sheet["secret_line"] = "我隐瞒了一桩没有结案的旧案。"
    sheet["background"] = {
        "personal_description": "侦探背景。",
        "ideology": "每个细节都会留下答案。",
    }
    messages = [
        {"role": "user", "content": "我想扮演一个侦探"},
        {
            "role": "user",
            "content": "改成神秘学学者，研究禁忌仪式和古书",
        },
    ]

    cleared = service._reset_concept_fields(sheet, messages)
    result = service._fill_basic_fields(cleared, "coc", messages)

    assert result["occupation"] == "神秘学学者"
    assert "旧案" not in str(result["secret_line"])
    assert "论文" in str(result["secret_line"]) or "仪式" in str(result["secret_line"])
    assert "侦探背景" not in result["background"]["personal_description"]
    assert "神秘" in result["background"]["personal_description"]


def test_occult_scholar_allocates_occult_skill() -> None:
    sheet = copy.deepcopy(
        ContentPackLoader().get("core_coc7e", "1.0.0").pregen("reporter").sheet
    )
    sheet["occupation"] = "神秘学学者"
    before = skill_base(sheet, "occult")

    from app.rulesets.coc7e.character_rules import CocCharacterRulesAdapter

    result = CocCharacterRulesAdapter().suggest_skills(
        sheet, {}, "我想成为神秘学学者，研究禁忌仪式"
    )

    assert result["skills"]["occult"] > before


def test_skill_base_uses_catalog_for_unlisted_skills() -> None:
    """卡面没写的技能也有 CoC 基础值，而不是统一 30。"""
    sheet = ContentPackLoader().get("core_coc7e", "1.0.0").pregen("reporter").sheet
    assert skill_base(sheet, "persuade") == 10
    assert skill_base(sheet, "charm") == 15
    assert skill_base(sheet, "intimidate") == 15
    assert skill_base(sheet, "fast_talk") == 50
    assert skill_base(sheet, "dodge") == 27
    assert skill_base(sheet, "language_english") == sheet["characteristics"]["edu"]


def test_social_profile_picks_highest_approach() -> None:
    sheet = ContentPackLoader().get("core_coc7e", "1.0.0").pregen("reporter").sheet
    profile = social_profile(sheet)
    assert profile["bargain"] == 50
    assert profile["best"] == "bargain"
    approach, skill, value = best_social_approach(sheet)
    assert (approach, skill, value) == ("bargain", "fast_talk", 50)


def test_harvey_walters_golden_card_uses_exact_skill_budget() -> None:
    sheet = json.loads(GOLDEN.read_text(encoding="utf-8"))
    budget = skill_budget(sheet["characteristics"], sheet["occupation"])
    spending = skill_spending(
        sheet["skills"],
        bases=budget["bases"],
        occupation_skills=budget["occupation_skills"],
    )

    assert budget["occupation_key"] == "journalist"
    assert budget["occupation_points"] == 336  # EDU 84 × 4
    assert budget["personal_points"] == 170  # INT 85 × 2
    assert spending["invalid"] == []
    assert spending["total_spent"] == 506
    assert spending["total_spent"] == (
        budget["occupation_points"] + budget["personal_points"]
    )

    pack = ContentPackLoader().get("core_coc7e", "1.0.0")
    report = (
        default_registry().resolve("coc7e", "1.0").validate_character(sheet, pack=pack)
    )
    assert report.ok, [issue.message for issue in report.issues]


def test_coc_room_form_exposes_skill_budget_and_full_catalog(
    client: TestClient,
) -> None:
    room_id, profile_id = _coc_room(client)
    form = client.get(
        f"/api/v1/rooms/{room_id}/character-form",
        params={"profile_id": profile_id},
    ).json()

    skill_section = next(
        section for section in form["form"]["sections"] if section["id"] == "skills"
    )
    paths = {field["path"] for field in skill_section["fields"]}
    assert "skills.spot_hidden" in paths
    assert "skills.credit_rating" in paths
    assert "skills.cthulhu_mythos" not in paths
    assert len(paths) >= 40

    base_skills = form["base_sheet"]["skills"]
    assert base_skills["spot_hidden"] == 25
    assert base_skills["dodge"] == form["base_sheet"]["characteristics"]["dex"] // 2
    assert (
        base_skills["language_english"] == form["base_sheet"]["characteristics"]["edu"]
    )

    info = form["requirements"]["skill_points"]
    assert info["occupation_points"] > 0
    assert info["personal_points"] == form["base_sheet"]["characteristics"]["int"] * 2
    assert info["catalog"]["occupations"]
    assert info["catalog"]["skills"]


def test_coc_room_character_rejects_skill_overspend(client: TestClient) -> None:
    room_id, profile_id = _coc_room(client)
    form = client.get(
        f"/api/v1/rooms/{room_id}/character-form",
        params={"profile_id": profile_id},
    ).json()
    sheet = form["base_sheet"]
    sheet["name"] = "技能超支调查员"
    sheet["occupation"] = "记者"
    sheet["skills"]["spot_hidden"] = 99
    sheet["skills"]["library_use"] = 99
    sheet["skills"]["credit_rating"] = 99

    rejected = client.post(
        f"/api/v1/rooms/{room_id}/characters",
        json={"profile_id": profile_id, "sheet": sheet},
    )
    assert rejected.status_code == 422
    assert rejected.json()["error"]["code"] == "CHARACTER_POINTS_INVALID"
    assert "技能点超出" in rejected.json()["error"]["message"]

    sheet["skills"]["spot_hidden"] = 1  # 低于基础值 25
    rejected_low = client.post(
        f"/api/v1/rooms/{room_id}/characters",
        json={"profile_id": profile_id, "sheet": sheet},
    )
    assert rejected_low.status_code == 422
    assert "不能低于基础值" in rejected_low.json()["error"]["message"]


def test_coc_room_character_accepts_base_skill_values(client: TestClient) -> None:
    room_id, profile_id = _coc_room(client)
    form = client.get(
        f"/api/v1/rooms/{room_id}/character-form",
        params={"profile_id": profile_id},
    ).json()
    sheet = form["base_sheet"]
    sheet["name"] = "基础技能调查员"
    sheet["occupation"] = "记者"

    saved = client.post(
        f"/api/v1/rooms/{room_id}/characters",
        json={"profile_id": profile_id, "sheet": sheet},
    )
    assert saved.status_code == 200
    assert saved.json()["character"]["name"] == "基础技能调查员"
    assert saved.json()["created_character_id"]


def test_room_created_character_only_visible_in_its_room(
    client: TestClient,
) -> None:
    room_id, profile_id = _coc_room(client)
    form = client.get(
        f"/api/v1/rooms/{room_id}/character-form",
        params={"profile_id": profile_id},
    ).json()
    sheet = copy.deepcopy(form["base_sheet"])
    sheet["name"] = "临时牧羊人"
    sheet["occupation"] = "牧羊人"
    saved = client.post(
        f"/api/v1/rooms/{room_id}/characters",
        json={"profile_id": profile_id, "sheet": sheet},
    ).json()
    created_id = saved["created_character_id"]

    library = client.get(
        "/api/v1/me/characters", params={"profile_id": profile_id}
    ).json()["items"]
    # 未保留的 room-origin 角色不进入账号角色库。
    assert all(item["id"] != created_id for item in library)

    in_room = client.get(
        "/api/v1/me/characters",
        params={"profile_id": profile_id, "room_id": room_id},
    ).json()["items"]
    assert any(item["id"] == created_id for item in in_room)


def test_coc_agent_allocates_skills_within_budget(client: TestClient) -> None:
    room_id, profile_id = _coc_room(client)
    form = client.get(
        f"/api/v1/rooms/{room_id}/character-form",
        params={"profile_id": profile_id},
    ).json()

    reply = client.post(
        "/api/v1/me/characters/chat",
        json={
            "profile_id": profile_id,
            "messages": [{"role": "user", "content": "我叫铁头，想扮演一个地下打手"}],
            "draft": form["base_sheet"],
            "room_id": room_id,
        },
    ).json()

    sheet = reply["sheet"]
    budget = skill_budget(sheet["characteristics"], sheet["occupation"])
    spending = skill_spending(
        sheet["skills"],
        bases=budget["bases"],
        occupation_skills=budget["occupation_skills"],
    )
    assert spending["invalid"] == []
    assert spending["total_spent"] > 0
    assert spending["total_spent"] <= (
        budget["occupation_points"] + budget["personal_points"]
    )
    assert "技能点：" in reply["reply"]


def test_coc_lobby_agent_allocates_skills_without_room(client: TestClient) -> None:
    profile = _profiles(client)["coc"]
    form = client.get(
        "/api/v1/me/characters/form", params={"profile_id": profile["id"]}
    ).json()

    reply = client.post(
        "/api/v1/me/characters/chat",
        json={
            "profile_id": profile["id"],
            "messages": [{"role": "user", "content": "我叫林默，想扮演一个记者"}],
            "draft": form["base_sheet"],
        },
    ).json()

    sheet = reply["sheet"]
    budget = skill_budget(sheet["characteristics"], sheet["occupation"])
    spending = skill_spending(
        sheet["skills"],
        bases=budget["bases"],
        occupation_skills=budget["occupation_skills"],
    )
    assert spending["invalid"] == []
    assert spending["total_spent"] > 0
    assert spending["total_spent"] <= (
        budget["occupation_points"] + budget["personal_points"]
    )
    assert "技能点：" in reply["reply"]


def test_coc_agent_adds_custom_skill_and_keeps_budget(client: TestClient) -> None:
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
                {"role": "user", "content": "我叫阿潜，添加自定义技能：潜水摄影"}
            ],
            "draft": form["base_sheet"],
            "room_id": room_id,
        },
    ).json()

    sheet = reply["sheet"]
    labels = sheet.get("skill_labels") or {}
    custom_ids = [
        skill_id
        for skill_id in (sheet.get("skills") or {})
        if skill_id
        not in skill_budget(sheet["characteristics"], sheet["occupation"])["bases"]
    ]
    assert custom_ids
    assert labels[custom_ids[0]] == "潜水摄影"
    assert sheet["skills"][custom_ids[0]] == 1
    assert "自定义技能：潜水摄影" in reply["reply"]

    budget = skill_budget(sheet["characteristics"], sheet["occupation"])
    spending = skill_spending(
        sheet["skills"],
        bases=budget["bases"],
        occupation_skills=budget["occupation_skills"],
    )
    assert spending["total_spent"] <= (
        budget["occupation_points"] + budget["personal_points"]
    )


def test_coc_room_character_accepts_custom_skill_and_label(
    client: TestClient,
) -> None:
    room_id, profile_id = _coc_room(client)
    form = client.get(
        f"/api/v1/rooms/{room_id}/character-form",
        params={"profile_id": profile_id},
    ).json()
    sheet = form["base_sheet"]
    sheet["name"] = "自定义技能调查员"
    sheet["occupation"] = "记者"
    sheet["skills"]["custom_diving_photo"] = 20
    sheet["skill_labels"] = {"custom_diving_photo": "潜水摄影"}

    saved = client.post(
        f"/api/v1/rooms/{room_id}/characters",
        json={"profile_id": profile_id, "sheet": sheet},
    )
    assert saved.status_code == 200
    detail = client.get(
        f"/api/v1/me/characters/{saved.json()['created_character_id']}",
        params={"profile_id": profile_id},
    ).json()
    assert detail["sheet"]["skills"]["custom_diving_photo"] == 20
    assert detail["sheet"]["skill_labels"]["custom_diving_photo"] == "潜水摄影"


def test_coc_panel_displays_custom_skill_label() -> None:
    sheet = json.loads(GOLDEN.read_text(encoding="utf-8"))
    sheet["skills"]["custom_diving_photo"] = 20
    sheet["skill_labels"] = {"custom_diving_photo": "潜水摄影"}

    panel = default_registry().resolve("coc7e", "1.0").build_panel(sheet, state={})
    skill_rows = next(
        section.rows for section in panel.sections if section.id == "skills"
    )
    labels = {row["id"]: row["label"] for row in skill_rows}
    assert labels["custom_diving_photo"] == "潜水摄影"
    assert labels["spot_hidden"] == "侦查"


def test_removed_skill_is_not_checkable_and_unknown_defaults_to_one() -> None:
    sheet = ContentPackLoader().get("core_coc7e", "1.0.0").pregen("reporter").sheet
    assert skill_base(sheet, "not_a_real_skill") == 1
    sheet["removed_skills"] = ["persuade"]
    assert skill_base(sheet, "persuade") == 0


def test_coc_room_character_can_remove_and_restore_skills(
    client: TestClient,
) -> None:
    room_id, profile_id = _coc_room(client)
    form = client.get(
        f"/api/v1/rooms/{room_id}/character-form",
        params={"profile_id": profile_id},
    ).json()
    sheet = form["base_sheet"]
    sheet["name"] = "删技能调查员"
    sheet["occupation"] = "记者"
    sheet["removed_skills"] = ["persuade", "custom_diving_photo"]
    sheet["skills"].pop("persuade", None)
    sheet["skills"].pop("custom_diving_photo", None)
    sheet["skill_labels"] = {"custom_diving_photo": "潜水摄影"}

    saved = client.post(
        f"/api/v1/rooms/{room_id}/characters",
        json={"profile_id": profile_id, "sheet": sheet},
    )
    assert saved.status_code == 200
    detail = client.get(
        f"/api/v1/me/characters/{saved.json()['created_character_id']}",
        params={"profile_id": profile_id},
    ).json()
    assert "persuade" in detail["sheet"]["removed_skills"]
    assert "custom_diving_photo" in detail["sheet"]["removed_skills"]


def test_coc_room_character_ignores_assigning_removed_skill(
    client: TestClient,
) -> None:
    room_id, profile_id = _coc_room(client)
    form = client.get(
        f"/api/v1/rooms/{room_id}/character-form",
        params={"profile_id": profile_id},
    ).json()
    sheet = form["base_sheet"]
    sheet["name"] = "已删技能调查员"
    sheet["occupation"] = "记者"
    sheet["removed_skills"] = ["persuade"]
    sheet["skills"]["persuade"] = 20

    saved = client.post(
        f"/api/v1/rooms/{room_id}/characters",
        json={"profile_id": profile_id, "sheet": sheet},
    )
    assert saved.status_code == 200
    detail = client.get(
        f"/api/v1/me/characters/{saved.json()['created_character_id']}",
        params={"profile_id": profile_id},
    ).json()
    assert "persuade" not in detail["sheet"]["skills"]
    assert "persuade" in detail["sheet"]["removed_skills"]


def test_coc_agent_infers_archaeologist_instead_of_detective_template(
    client: TestClient,
) -> None:
    room_id, profile_id = _coc_room(client)
    form = client.get(
        f"/api/v1/rooms/{room_id}/character-form",
        params={"profile_id": profile_id},
    ).json()
    reply = client.post(
        "/api/v1/me/characters/chat",
        json={
            "profile_id": profile_id,
            "messages": [{"role": "user", "content": "我想成为一个考古学家"}],
            "draft": form["base_sheet"],
            "room_id": room_id,
        },
    ).json()
    sheet = reply["sheet"]
    assert "考古" in sheet["occupation"]
    assert sheet["background"]["ideology"] != "真相必须被记录下来。"


def test_unknown_occupation_is_freeform_not_investigator() -> None:
    from app.domain.coc_skills import resolve_occupation

    occupation = resolve_occupation("潜水员")
    assert occupation["key"] == "freeform"
    assert occupation["label"] == "潜水员"
    assert "archaeology" in occupation["skills"]


def test_agent_creates_attributes_and_two_to_three_signature_skills(
    client: TestClient,
) -> None:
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
                {
                    "role": "user",
                    "content": "我想成为一个考古学家，喜欢遗迹、古物和文献。",
                }
            ],
            "draft": form["base_sheet"],
            "room_id": room_id,
        },
    ).json()
    sheet = reply["sheet"]
    requirements = form["requirements"]
    assert any(
        int(sheet["characteristics"][key]) > int(requirements["minimums"][key])
        for key in requirements["minimums"]
    )
    bases = skill_budget(sheet["characteristics"], sheet["occupation"])["bases"]
    raised = [
        skill_id
        for skill_id, value in (sheet.get("skills") or {}).items()
        if int(value) > int(bases.get(skill_id, 0))
    ]
    assert 2 <= len(raised) <= 3
    assert "考古" in sheet["occupation"]


def test_agent_default_name_is_common_foreign_full_name(
    client: TestClient,
) -> None:
    room_id, profile_id = _coc_room(client)
    form = client.get(
        f"/api/v1/rooms/{room_id}/character-form",
        params={"profile_id": profile_id},
    ).json()
    reply = client.post(
        "/api/v1/me/characters/chat",
        json={
            "profile_id": profile_id,
            "messages": [{"role": "user", "content": "我想成为一个考古学家"}],
            "draft": form["base_sheet"],
            "room_id": room_id,
        },
    ).json()
    name = reply["sheet"]["name"]
    assert "·" in name
    assert name != "无名调查员"


def test_coc_character_form_exposes_gender(client: TestClient) -> None:
    room_id, profile_id = _coc_room(client)
    form = client.get(
        f"/api/v1/rooms/{room_id}/character-form",
        params={"profile_id": profile_id},
    ).json()
    meta = next(
        section for section in form["form"]["sections"] if section["id"] == "meta"
    )
    assert any(field["path"] == "gender" for field in meta["fields"])
    assert form["base_sheet"]["gender"] == ""


def test_character_agent_trace_records_fallback_fields(
    client: TestClient,
) -> None:
    room_id, profile_id = _coc_room(client)
    form = client.get(
        f"/api/v1/rooms/{room_id}/character-form",
        params={"profile_id": profile_id},
    ).json()
    client.post(
        "/api/v1/me/characters/chat",
        json={
            "profile_id": profile_id,
            "messages": [{"role": "user", "content": "我想成为一个考古学家"}],
            "draft": form["base_sheet"],
            "room_id": room_id,
        },
    )
    traces = client.get(
        "/api/v1/me/character-agent-traces",
        params={"profile_id": profile_id, "limit": 1},
    ).json()["items"]
    assert traces
    trace = traces[0]
    assert trace["source"] in {"mock", "model", "fallback_to_mock"}
    assert "occupation" in trace["fallback_fields"]
    assert trace["raw_output"]
    assert trace["server_skills"]
    assert trace["field_sources"]["occupation"] == "fallback"
    assert trace["field_sources"]["skills"] == "server"
    assert "latency_ms" in trace and "cost_usd" in trace


def test_character_agent_metrics_summarize_traces(client: TestClient) -> None:
    room_id, profile_id = _coc_room(client)
    form = client.get(
        f"/api/v1/rooms/{room_id}/character-form",
        params={"profile_id": profile_id},
    ).json()
    client.post(
        "/api/v1/me/characters/chat",
        json={
            "profile_id": profile_id,
            "messages": [{"role": "user", "content": "我想成为一个考古学家"}],
            "draft": form["base_sheet"],
            "room_id": room_id,
        },
    )
    metrics = client.get(
        "/api/v1/me/character-agent-metrics",
        params={"profile_id": profile_id},
    ).json()
    assert metrics["total"] >= 1
    assert metrics["signature_2_3_rate"] > 0
    assert "fallback_rate" in metrics
    assert metrics["by_occupation"]
    assert "avg_latency_ms" in metrics
    assert "estimated_cost_usd" in metrics
    assert "alerts" in metrics
    all_metrics = client.get("/api/v1/me/character-agent-metrics/all").json()
    assert all_metrics["profiles"]


def test_character_agent_trace_is_pruned(client: TestClient, monkeypatch) -> None:
    from app.config import settings

    monkeypatch.setattr(settings, "character_trace_limit", 1)
    room_id, profile_id = _coc_room(client)
    form = client.get(
        f"/api/v1/rooms/{room_id}/character-form",
        params={"profile_id": profile_id},
    ).json()
    for text in ("我想成为考古学家", "我想成为医生"):
        client.post(
            "/api/v1/me/characters/chat",
            json={
                "profile_id": profile_id,
                "messages": [{"role": "user", "content": text}],
                "draft": form["base_sheet"],
                "room_id": room_id,
            },
        )
    traces = client.get(
        "/api/v1/me/character-agent-traces",
        params={"profile_id": profile_id, "limit": 10},
    ).json()["items"]
    assert len(traces) == 1


def test_witch_maps_to_standard_occultist_occupation() -> None:
    from app.domain.coc_skills import resolve_occupation

    occupation = resolve_occupation("女巫")
    assert occupation["key"] == "occultist"
    assert occupation["label"] == "神秘学家"
    assert "occult" in occupation["skills"]
    assert occupation["formula"] == "edu4"


def test_agent_witch_uses_occult_skills_not_investigator_template(
    client: TestClient,
) -> None:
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
                {
                    "role": "user",
                    "content": "我想成为一名女巫，熟悉符咒、仪式和古老传说。",
                }
            ],
            "draft": form["base_sheet"],
            "room_id": room_id,
        },
    ).json()
    sheet = reply["sheet"]
    assert sheet["occupation"] == "女巫"
    bases = skill_budget(sheet["characteristics"], sheet["occupation"])["bases"]
    raised = [
        skill_id
        for skill_id, value in (sheet.get("skills") or {}).items()
        if int(value) > int(bases.get(skill_id, 0))
    ]
    assert "occult" in raised
    assert any(
        skill_id in raised
        for skill_id in ("library_use", "history", "anthropology", "language_other")
    )


def test_agent_suggested_skills_never_overspend_either_budget(
    client: TestClient,
) -> None:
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
                {"role": "user", "content": "我想成为一名医生，在诊所工作了很多年。"}
            ],
            "draft": form["base_sheet"],
            "room_id": room_id,
        },
    ).json()
    sheet = reply["sheet"]
    budget = skill_budget(sheet["characteristics"], sheet["occupation"])
    spending = skill_spending(
        sheet.get("skills") or {},
        bases=budget["bases"],
        occupation_skills=budget["occupation_skills"],
    )
    assert spending["occupation_spent"] <= budget["occupation_points"]
    assert spending["interest_spent"] <= budget["personal_points"]
