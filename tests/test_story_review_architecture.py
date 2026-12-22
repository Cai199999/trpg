"""v4 Phase D4：生成后审查、rubric 检查清单、有界修订与分段观测。"""

from __future__ import annotations

import copy

from support import inline_character
from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.application.story_eval_service import room_report
from app.application.story_generator_service import StoryGeneratorService
from app.application.story_review_service import (
    StoryReviewService,
    segmented_quality_report,
)
from app.domain.story_blueprint import check_projection_drift
from app.infrastructure.db.models import Room
from app.infrastructure.db.session import db_session
from app.infrastructure.llm.base import LLMResult


class _QuietLLM:
    def respond(self, context: dict) -> LLMResult:
        if context.get("phase") == "start":
            return LLMResult(narration="雨夜里的码头只剩潮声。你下一步做什么？")
        return LLMResult(narration="潮水继续上涨。你下一步做什么？")


def _generated() -> dict:
    return StoryGeneratorService().generate(
        ruleset_id="custom_d100",
        ruleset_version="2.0",
        character_schema_version="2.0",
        tags=["ocean", "investigation", "dark"],
        difficulty="standard",
        duration_min=30,
        character={
            "name": "记者",
            "important_person": "失踪的守塔人",
            "meaningful_place": "海边的旧灯塔",
            "precious_item": "采访笔记本",
        },
        seed=3,
    )


def test_generated_story_passes_deterministic_review_and_rubric() -> None:
    sheet = _generated()
    review = sheet["story_review"]
    assert review["ok"] is True
    assert review["error_count"] == 0
    assert review["warning_count"] == 0
    assert review["revision_count"] == 0
    assert all(item["status"] == "pass" for item in review["rubric"].values())
    assert review["core_snapshot_protected"] is True
    segmented = review["segmented_quality"]
    assert len(segmented["segments"]) == 3
    assert [item["segment"] for item in segmented["segments"]] == [
        "front",
        "middle",
        "back",
    ]
    assert all(
        item["scene_plan_complete_rate"] == 1.0
        for item in segmented["segments"]
    )
    assert segmented["degradation_flagged"] is False


def test_review_detects_structural_style_and_knowledge_issues() -> None:
    broken = copy.deepcopy(_generated())
    broken["scene_card_removed"] = True
    broken["key_nodes"][0]["scene_card"].pop("scene_goal", None)
    broken["key_nodes"][0]["scene_card"].pop("conflict", None)
    broken["clues"][0]["text"] = "{" + broken["clues"][0]["text"] + "}"
    broken["clues"][1]["text"] = broken["clues"][0]["text"]
    broken["controlling_idea"] = ""
    party_view = next(
        view
        for step in broken["fabula"]
        for view in step["actor_views"]
        if view["actor_id"] == "party"
    )
    party_view["known_fact_ids"].append("gm_truth")
    result = StoryReviewService().review_story(broken)
    codes = {item["code"] for item in result["issues"]}
    assert "scene.plan_incomplete" in codes
    assert "style.duplicate_clue_text" in codes
    assert "style.template_placeholder" in codes
    assert "theme.controlling_idea_missing" in codes
    assert "knowledge_boundary.violation" in codes
    assert result["ok"] is False
    assert result["rubric"]["knowledge"]["status"] == "error"
    assert result["rubric"]["theme"]["status"] == "error"


def test_bounded_revision_repairs_derived_structure_without_overwriting_core() -> None:
    sheet = _generated()
    broken = copy.deepcopy(sheet)
    broken["key_nodes"][0]["scene_card"].pop("scene_goal", None)
    broken["key_nodes"][0]["scene_card"].pop("conflict", None)
    before = StoryReviewService().review_story(broken)
    assert before["issues"]
    revised = StoryReviewService().review_and_revise_story(broken, max_revisions=1)
    report = revised["story_review"]
    assert report["revision_count"] == 1
    assert report["revisions"][0]["status"] == "revised"
    assert report["revisions"][0]["changed_keys"]
    assert report["initial_issue_count"] > 0
    assert report["ok"] is True
    assert report["issues"] == []
    assert report["core_snapshot_protected"] is True
    assert revised["case_facts"] == broken["case_facts"]
    assert revised["gm_truth"] == broken["gm_truth"]
    assert [node["id"] for node in revised["key_nodes"]] == [
        node["id"] for node in broken["key_nodes"]
    ]
    assert all(
        node["scene_card"]["scene_goal"] and node["scene_card"]["conflict"]
        for node in revised["key_nodes"]
    )


def test_llm_soft_review_and_revision_are_bounded_and_protected() -> None:
    sheet = _generated()
    calls: list[dict] = []
    review_calls = {"count": 0}

    def fake_llm(payload: dict) -> dict:
        calls.append(payload)
        if payload.get("stage") == "review":
            review_calls["count"] += 1
            if review_calls["count"] == 1:
                return {
                    "issues": [
                        {
                            "dimension": "characters",
                            "code": "thin_subtext",
                            "severity": "warning",
                            "detail": "知情者的潜台词不足",
                        }
                    ]
                }
            return {"issues": []}
        if payload.get("stage") == "revision":
            return {
                "updates": {
                    "controlling_idea": "修订后的控制性主题：真相与代价",
                    "dramatic_question": "修订后的戏剧问题",
                    "npc_profiles": [
                        {
                            "id": "informant",
                            "desire": "修订后的欲望：既想说出真相又害怕被追查",
                            "suppressed_pressure": "修订后的压抑情绪：只能用沉默回避",
                            "secret": "试图覆写的秘密不应生效",
                        }
                    ],
                }
            }
        return {}

    service = StoryReviewService()
    revised = service.review_and_revise_story(
        sheet, llm_call=fake_llm, max_revisions=1, use_llm=True
    )
    assert [item["stage"] for item in calls] == ["review", "revision", "review"]
    review = revised["story_review"]
    assert review["llm_review_used"] is True
    assert review["revision_count"] == 1
    assert review["ok"] is True
    assert review["issues"] == []
    assert revised["controlling_idea"] == "修订后的控制性主题：真相与代价"
    assert revised["dramatic_question"] == "修订后的戏剧问题"
    informant = next(npc for npc in revised["npcs"] if npc["id"] == "informant")
    assert informant["desire"].startswith("修订后的欲望")
    assert informant["suppressed_pressure"].startswith("修订后的压抑情绪")
    original = next(npc for npc in sheet["npcs"] if npc["id"] == "informant")
    # 秘密等硬信息必须保持不变。
    assert informant["secret"] == original["secret"]
    assert informant["knowledge"] == original["knowledge"]
    assert revised["case_facts"] == sheet["case_facts"]
    assert revised["gm_truth"] == sheet["gm_truth"]
    assert review["core_snapshot_protected"] is True
    revision_log = review["revisions"][0]
    assert revision_log["status"] == "revised"
    assert "controlling_idea" in revision_log["changed_keys"]
    assert any(
        key.startswith("npcs.informant.") for key in revision_log["changed_keys"]
    )
    assert revision_log["remaining_issue_codes"] == []


def test_segmented_quality_and_eval_review_summary() -> None:
    sheet = _generated()
    segmented = segmented_quality_report(sheet)
    assert len(segmented["segments"]) == 3
    assert segmented["degradation_flagged"] is False
    profile = next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "custom"
    )
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            story_source="generated",
            tags=["ocean", "investigation", "dark"],
            character=inline_character(),
        )
    )
    service = GameService(llm=_QuietLLM())
    service.start(room_id, profile_id=profile["id"])
    report = room_report(room_id)
    summary = report["observed"]["story_review"]
    assert summary["ok"] is True
    assert summary["error_count"] == 0
    assert summary["rubric"]["theme"]["status"] == "pass"
    with db_session() as session:
        room = session.get(Room, room_id)
        run_sheet = dict(room.run_sheet_json or {})
    assert check_projection_drift(run_sheet.get("blueprint"), run_sheet) == []


def test_review_flags_repeated_ledger_motif_as_soft_style_warning() -> None:
    sheet = _generated()
    sheet["premise"] = "旧码头漂来一本账本，账本里夹着登记簿，登记簿又指向另一本账本。"
    sheet["clues"][0]["text"] = sheet["clues"][0]["text"] + "（账本）"
    result = StoryReviewService().review_story(sheet)
    codes = {item["code"] for item in result["issues"]}
    assert "style.ledger_motif_repetition" in codes
    assert result["rubric"]["style"]["status"] == "warn"
