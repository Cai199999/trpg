"""叙事质量中台：多样本降噪、多样性门禁、经验卡归因与对局试玩采集。"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from tests.test_narrative_quality_platform import REWRITTEN_MD, SAMPLE_MD


def _case_pairs(pairs: list[str]) -> list[dict]:
    return [
        {
            "case_id": f"case_{index + 1}",
            "title": f"治理用例 {index + 1}",
            "adventure": "调查队进入封闭地点查清异常。",
            "tags": ["cosmic_horror", "dark", "investigation"],
            "duration_min": 30,
            "split": split,
        }
        for index, split in enumerate(pairs)
    ]


def _create_suite(client: TestClient, pairs: list[str]) -> dict:
    response = client.post(
        "/api/v1/quality-platform/regression-suites",
        json={
            "name": f"gov-{uuid.uuid4().hex[:8]}",
            "description": "治理测试集",
            "cases": _case_pairs(pairs),
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def _with_unique_note(markdown: str, case_id: str) -> str:
    note = f"本故事独有补记{case_id}" * 6
    return markdown + f"\n\n- {note}\n"


def test_regression_sampling_aggregates_multiple_independent_samples(
    client: TestClient,
) -> None:
    from app.application.narrative_regression_service import NarrativeRegressionService

    suite = _create_suite(client, ["regression", "holdout"])

    def generator(case: dict, context: dict) -> str:
        note = _with_unique_note(
            REWRITTEN_MD
            if context.get("experience_mode") == "active"
            else SAMPLE_MD,
            str(case.get("case_id") or ""),
        )
        return note

    service = NarrativeRegressionService(generator=generator)
    baseline = service.execute_run(
        service.enqueue_run(
            suite["suite_id"],
            experience_mode="none",
            use_llm=False,
            samples_per_case=2,
        )["run_id"]
    )
    assert baseline["status"] == "completed", baseline.get("last_error")
    base_result = baseline["result"]
    assert base_result["samples_per_case"] == 2
    assert base_result["decision"] == "baseline"
    assert len(base_result["cases"]) == 2
    for case in base_result["cases"]:
        assert case["sample_count"] == 2
        assert len(case["samples"]) == 2
        assert len(case["evaluation_ids"]) == 2
        assert len(case["artifact_ids"]) == 2
        assert case["score"] == 46.0
        assert "markdown" not in case["samples"][0]

    candidate = service.execute_run(
        service.enqueue_run(
            suite["suite_id"],
            baseline_run_id=baseline["run_id"],
            experience_mode="active",
            use_llm=False,
            samples_per_case=2,
        )["run_id"]
    )
    assert candidate["status"] == "completed", candidate.get("last_error")
    result = candidate["result"]
    assert result["samples_per_case"] == 2
    assert len(result["candidate_evaluation_ids"]) == 4
    assert len(result["baseline_evaluation_ids"]) == 4
    assert len(result["paired_case_ids"]) == 2
    assert result["comparison"]["overall"]["candidate"]["samples"] == 4
    assert "score_values" in result["comparison"]["overall"]["candidate"]
    assert "dimension_values" in result["comparison"]["overall"]["candidate"]
    assert result["decision"] == "promote"


def test_regression_sampling_validation_and_stage_cache_disabled(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.application.narrative_regression_service import NarrativeRegressionService
    from app.application.story_generator_service import StoryGeneratorService
    from app.config import settings

    suite = _create_suite(client, ["regression"])
    service = NarrativeRegressionService()
    invalid = client.post(
        "/api/v1/quality-platform/regression-runs",
        json={
            "suite_id": suite["suite_id"],
            "experience_mode": "none",
            "samples_per_case": 11,
        },
    )
    assert invalid.status_code == 422

    captured: dict = {}

    def fake_layered(**kwargs):
        captured.update(kwargs)
        return {"id": "generated_test", "title": kwargs.get("title")}

    monkeypatch.setattr(settings, "llm_provider", "openai_compatible")
    monkeypatch.setattr(settings, "deepseek_api_key", "test-key")
    monkeypatch.setattr(
        StoryGeneratorService, "generate_layered_story", staticmethod(fake_layered)
    )
    service._default_generate_case({}, {}, experience_mode="none")
    assert captured["use_stage_cache"] is False


def test_regression_can_exclude_holdout_cases(client: TestClient) -> None:
    from app.application.narrative_regression_service import NarrativeRegressionService

    suite = _create_suite(client, ["regression", "holdout"])
    service = NarrativeRegressionService(
        generator=lambda case, context: _with_unique_note(
            SAMPLE_MD, str(case.get("case_id") or "")
        )
    )
    run = service.execute_run(
        service.enqueue_run(
            suite["suite_id"],
            experience_mode="none",
            use_llm=False,
            samples_per_case=1,
            include_holdout=False,
        )["run_id"]
    )
    assert run["status"] == "completed"
    result = run["result"]
    assert result["include_holdout"] is False
    assert [item["case_id"] for item in result["cases"]] == ["case_1"]
    assert result["cases"][0]["split"] == "regression"


def test_statistical_significance_ignores_noisy_dimension_drop() -> None:
    from app.domain.narrative_quality_platform import decide_narrative_regression

    before = {
        "samples": 3,
        "average_score": 80.0,
        "score_values": [79.0, 81.0, 80.0],
        "pass_rate": 0.5,
        "hard_failed": 1,
        "dimension_scores": {"npc_specificity": 4.0},
        "dimension_values": {"npc_specificity": [3.0, 5.0, 4.0]},
    }
    after = {
        "samples": 3,
        "average_score": 85.0,
        "score_values": [84.0, 86.0, 85.0],
        "pass_rate": 0.5,
        "hard_failed": 1,
        "dimension_scores": {"npc_specificity": 3.5},
        "dimension_values": {"npc_specificity": [2.0, 5.0, 3.5]},
    }
    noisy = decide_narrative_regression(before, after)
    assert noisy["decision"] == "promote"
    assert noisy["ignored_dimension_drops"] == ["npc_specificity(-0.5)"]
    assert noisy["statistics"]["dimension_se"]["npc_specificity"] > 0

    # 方差为 0 的稳定下降仍应触发 rollback。
    before_stable = {
        "samples": 3,
        "average_score": 80.0,
        "score_values": [80.0, 80.0, 80.0],
        "pass_rate": 0.5,
        "hard_failed": 1,
        "dimension_scores": {"npc_specificity": 4.0},
        "dimension_values": {"npc_specificity": [4.0, 4.0, 4.0]},
    }
    after_stable = {
        **after,
        "average_score": 80.0,
        "score_values": [80.0, 80.0, 80.0],
        "dimension_scores": {"npc_specificity": 3.0},
        "dimension_values": {"npc_specificity": [3.0, 3.0, 3.0]},
    }
    stable = decide_narrative_regression(before_stable, after_stable)
    assert stable["decision"] == "rollback"
    assert any("npc_specificity" in reason for reason in stable["reasons"])


def test_story_diversity_and_guard() -> None:
    from app.domain.narrative_quality_platform import (
        compute_story_diversity,
        evaluate_diversity_guard,
    )

    unique_a = "雨夜里老钟楼的指针停在同一个时刻，调查员逐级数着潮湿的木台阶。" * 8
    unique_b = "退潮后的浮标灯在礁盘上自行点亮，值班记录却缺少了整页潮位数据。" * 8
    diverse = compute_story_diversity(
        [
            {"case_id": "a", "text": unique_a},
            {"case_id": "b", "text": unique_b},
        ]
    )
    assert diverse["story_count"] == 2
    assert diverse["mean_pairwise_similarity"] < 0.5
    assert "a" in diverse["by_case"]
    identical = compute_story_diversity(
        [
            {"case_id": "a", "text": unique_a},
            {"case_id": "b", "text": unique_a},
        ]
    )
    assert identical["identical_pair_count"] >= 1
    assert identical["mean_pairwise_similarity"] >= 0.98

    guard = evaluate_diversity_guard(identical, diverse)
    assert guard["blocked"] is True
    assert guard["reasons"]

    same_baseline = evaluate_diversity_guard(identical, identical)
    assert same_baseline["blocked"] is False

    no_baseline = evaluate_diversity_guard(identical, None)
    assert no_baseline["blocked"] is True


def test_regression_diversity_guard_blocks_promote(client: TestClient) -> None:
    from app.application.narrative_regression_service import NarrativeRegressionService

    suite = _create_suite(client, ["regression", "holdout"])
    distinct_holdout = """# 盐仓夜航

- 房间 ID：902
- 标签：盐仓、悬疑

## 故事梗概

退潮后的盐仓里，每到子夜就有船桨划过干涸的盐池，调查者要查清是谁在夜里挪动了盐垛与旧船票。

## 开场

你们推开支离破碎的木门，盐粒在脚下发出细碎的声响。

## 人物（NPC）

- **陈伯**：盐仓看守。
- **阿萍**：码头记账员。

## 关键节点

### 引子：盐仓

先查看盐池边的拖痕与旧船票残角。

### 汇合：账房

进入账房核对潮汐表与货单记录。

## 线索

- **clue_01** [physical / true]：盐池边缘留有湿漉漉的船桨印，桨柄刻着旧船号。
- **clue_02** [document / true]：盐池边缘留有湿漉漉的船桨印，桨柄刻着旧船号和日期。
- **clue_03** [testimony / misleading]：有人说夜里是风推动盐垛，但潮汐表与拖痕可以反证。
- **clue_04** [observation / true]：陈伯鞋底的盐晶与池边拖痕方向相反。

## 结局

- **真相**（ending_true）：你揭开夜航真相。
- **救人**（ending_bond）：你先救出被困的人。
- **失败**（ending_failure）：你没能在涨潮前离开。

## 主持人内部真相（GM only）

【主持人内部真相】陈伯为了让私盐船趁夜离港，挪开了盐垛并用旧船票伪造夜航记录。

## 本局角色（公开信息）

- **调查员周远**（玩家，座位 1） · 记者

## 实际对局记录

- 当前状态：playing
- 当前回合数：4
- 当前节点：汇合：账房
- 已获得线索：clue_01

### 开场叙事

你们推开支离破碎的木门，盐粒在脚下发出细碎的声响。

### 第 1 回合 · 调查员周远

**玩家行动**：我查看盐池边的拖痕。

- **检定**：spot_hidden 检定（regular）：掷出 12，目标 50，成功

**KP 叙事**：

盐池边缘的湿痕指向账房后门。

### 第 2 回合 · 调查员周远

**玩家行动**：我翻看账房的货单。

- **检定**：library_use 检定（regular）：掷出 20，目标 60，成功
- **节点推进**：引子：盐仓 · 结果 success · 推进到「汇合：账房」

**KP 叙事**：

货单上的日期被重新写过，墨迹与旁边批注不同。

### 第 3 回合 · 调查员周远

**玩家行动**：我询问陈伯夜里的动静。

- **检定**：persuade 检定（regular）：掷出 40，目标 50，成功
- **节点推进**：引子：盐仓 · 结果 success

**KP 叙事**：

陈伯避开了旧船票的话题，只说夜里风大。
"""

    def generator(case: dict, context: dict) -> str:
        if context.get("experience_mode") == "active":
            # 候选故事完全同质化，模拟经验约束把故事压成同一模板。
            return REWRITTEN_MD
        return SAMPLE_MD if case["split"] == "regression" else distinct_holdout

    service = NarrativeRegressionService(generator=generator)
    baseline = service.execute_run(
        service.enqueue_run(
            suite["suite_id"],
            experience_mode="none",
            use_llm=False,
            samples_per_case=1,
        )["run_id"]
    )
    candidate = service.execute_run(
        service.enqueue_run(
            suite["suite_id"],
            baseline_run_id=baseline["run_id"],
            experience_mode="active",
            use_llm=False,
            samples_per_case=1,
        )["run_id"]
    )
    assert candidate["status"] == "completed"
    result = candidate["result"]
    assert result["diversity"]["guard"]["blocked"] is True
    assert result["decision"] == "reject"
    assert any("多样性门禁" in reason for reason in result["reasons"])


def test_holdout_rotation_archives_and_replaces(client: TestClient) -> None:
    from app.application.narrative_regression_service import NarrativeRegressionService
    from app.domain.errors import GameError

    suite = _create_suite(client, ["regression", "holdout"])
    service = NarrativeRegressionService()
    assert suite["case_count"] == 2
    rotated = service.rotate_holdout(
        suite["suite_id"],
        holdout_cases=[
            {
                "case_id": "holdout_new",
                "title": "轮换后的留出故事",
                "adventure": "新留出用例。",
                "tags": ["dark", "investigation"],
                "duration_min": 30,
                "split": "holdout",
            }
        ],
        reason="定期轮换留出集",
    )
    assert rotated["version"] == suite["version"] + 1
    assert rotated["holdout_epoch"] == 1
    assert rotated["archived_holdout_cases"] == 1
    ids = {item["case_id"] for item in rotated["cases"]}
    assert ids == {"case_1", "holdout_new"}
    archive = service.list_holdout_archive(suite["suite_id"])
    assert len(archive["items"]) == 1
    assert archive["items"][0]["cases"][0]["case_id"] == "case_2"

    with pytest.raises(GameError):
        service.rotate_holdout(
            suite["suite_id"],
            holdout_cases=[
                {
                    "case_id": "bad",
                    "title": "非留出",
                    "split": "regression",
                }
            ],
        )


def test_experience_attribution_leave_one_out_and_prune(
    client: TestClient,
) -> None:
    from app.application.narrative_regression_service import NarrativeRegressionService

    def make_experience(constraint: str) -> int:
        response = client.post(
            "/api/v1/quality-platform/experiences",
            json={
                "dimension": "narrative_craft",
                "pattern_key": f"attr-{uuid.uuid4().hex[:8]}",
                "pattern": f"归因测试-{constraint}",
                "principle": "归因测试经验",
                "constraint_text": constraint,
                "status": "active",
                "source": "curated_test",
            },
        )
        assert response.status_code == 200, response.text
        return int(response.json()["experience_id"])

    keep_id = make_experience("保留型经验约束")
    harmful_id = make_experience("有害型经验约束")
    suite = _create_suite(client, ["regression", "holdout"])

    def generator(case: dict, context: dict) -> str:
        constraints = [
            str(item.get("constraint_text") or "")
            for item in (context.get("constraints") or [])
            if isinstance(item, dict)
        ]
        if any("有害型经验约束" in text for text in constraints):
            return SAMPLE_MD
        return _with_unique_note(REWRITTEN_MD, str(case.get("case_id") or ""))

    service = NarrativeRegressionService(generator=generator)
    report = service.attribute_experiences(
        suite["suite_id"],
        experience_ids=[keep_id, harmful_id],
        samples_per_case=1,
        use_llm=False,
        prune_threshold=0.5,
        apply_prune=True,
    )
    assert report["reference_run_id"]
    items = {item["experience_id"]: item for item in report["items"]}
    assert items[harmful_id]["contribution_score"] <= -0.5
    assert items[harmful_id]["decision"] == "promote"
    assert items[keep_id]["contribution_score"] == 0.0
    assert harmful_id in report["suggested_retire_ids"]
    assert any(item["experience_id"] == harmful_id for item in report["pruned"])

    targeted = service.attribute_experiences(
        suite["suite_id"],
        reference_run_id=report["reference_run_id"],
        target_experience_ids=[keep_id],
        samples_per_case=1,
        use_llm=False,
    )
    assert len(targeted["items"]) == 1
    assert targeted["items"][0]["experience_id"] == keep_id

    listing = service.list_attributions(suite_id=suite["suite_id"])
    assert len(listing["items"]) == 3
    api_listing = client.get(
        "/api/v1/quality-platform/attributions",
        params={"suite_id": suite["suite_id"]},
    )
    assert api_listing.status_code == 200
    assert len(api_listing.json()["items"]) == 3

    client.patch(
        f"/api/v1/quality-platform/experiences/{keep_id}",
        json={"status": "retired", "note": "测试清理"},
    )


def test_regression_playtest_attaches_report_and_lineage(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.application.narrative_playtest_service import NarrativePlaytestService
    from app.application.narrative_regression_service import NarrativeRegressionService
    from app.application.story_generator_service import StoryGeneratorService

    story = StoryGeneratorService().generate(
        ruleset_id="custom_d100",
        ruleset_version="2.0",
        character_schema_version="2.0",
        tags=["urban_legend", "investigation", "dark"],
        difficulty="standard",
        duration_min=30,
        seed=5,
    )
    captured: dict = {}

    def fake_run_playtest(self, story_arg, **kwargs):
        captured.update(kwargs)
        return {
            "playtest_id": 99,
            "red_line_failed": ["no_repeated_action"],
            "metrics": {"turns": 1},
        }

    monkeypatch.setattr(
        NarrativePlaytestService, "run_playtest", fake_run_playtest
    )
    suite = _create_suite(client, ["regression"])
    service = NarrativeRegressionService(generator=lambda case, context: story)
    run = service.execute_run(
        service.enqueue_run(
            suite["suite_id"],
            experience_mode="none",
            use_llm=False,
            samples_per_case=1,
            playtest_turns=1,
        )["run_id"]
    )
    assert run["status"] == "completed", run.get("last_error")
    result = run["result"]
    assert result["playtest_turns"] == 1
    assert result["playtests"][0]["playtest_id"] == 99
    assert result["playtests"][0]["red_line_failed"] == ["no_repeated_action"]
    assert captured["artifact_id"]
    assert captured["evaluation_id"]
    assert captured["regression_run_id"] == run["run_id"]


def test_playtest_collects_turn_metrics_and_reports(client: TestClient) -> None:
    from app.application.game_service import GameService
    from app.application.narrative_playtest_service import NarrativePlaytestService
    from app.application.story_generator_service import StoryGeneratorService
    from app.infrastructure.llm.mock import MockLLMClient

    story = StoryGeneratorService().generate(
        ruleset_id="custom_d100",
        ruleset_version="2.0",
        character_schema_version="2.0",
        tags=["urban_legend", "investigation", "dark"],
        difficulty="standard",
        duration_min=30,
        seed=3,
    )
    actions = iter(
        [
            "我检查楼梯与门厅的痕迹。",
            "我询问铺主昨晚听见了什么。",
        ]
    )
    playtest = NarrativePlaytestService(
        game_service=GameService(llm=MockLLMClient()),
        action_provider=lambda context: next(actions, "我继续查看周围。"),
    )
    report = playtest.run_playtest(
        story,
        title="试玩测试故事",
        turns=2,
        case_id="playtest_case",
    )
    assert report["schema_version"] == "narrative_playtest_report.v1"
    assert report["playtest_version"] == "playtest.v1"
    assert report["room"]["turns_played"] >= 1
    assert report["room"]["turns_played"] <= 2
    assert report["metrics"]["turns"] == report["room"]["turns_played"]
    assert "failed_checks_without_consequence" in report["metrics"]
    assert "narration_repetition_rate" in report["metrics"]
    assert "room_report" in report
    assert "gates" in report
    assert report["playtest_id"] > 0

    detail = client.get(
        f"/api/v1/quality-platform/playtests/{report['playtest_id']}"
    )
    assert detail.status_code == 200, detail.text
    assert detail.json()["case_id"] == "playtest_case"
    listing = client.get("/api/v1/quality-platform/playtests")
    assert listing.status_code == 200
    assert any(
        item["playtest_id"] == report["playtest_id"]
        for item in listing.json()["items"]
    )
    summary = client.get("/api/v1/quality-platform/summary")
    assert summary.status_code == 200
    assert "narrative_playtests" in summary.json()
    assert summary.json()["narrative_playtests"]["samples"] >= 1


def test_san_trigger_normalization_and_markdown_rendering() -> None:
    from app.domain.narrative_quality_platform import render_story_sheet_markdown
    from app.domain.story_graph import normalize_generated_outline

    outline = {
        "case_facts": {
            "subject": "老周",
            "place": "盐仓",
            "item": "旧船票",
            "time_anchor": "昨夜",
            "cause": "有人挪开了盐垛",
            "motive": "掩盖私盐转运",
        },
        "gm_truth": "看守挪开盐垛以掩盖私盐船夜航。",
        "key_nodes": [
            {"id": "kn_01", "title": "引子：盐仓"},
            {"id": "kn_02", "title": "汇合：账房"},
        ],
        "san_triggers": [
            {
                "node_id": "missing_node",
                "trigger": "",
                "failure_loss": "2",
            }
        ],
    }
    normalized = normalize_generated_outline(outline, ruleset_id="coc7e")
    san = normalized["san_triggers"]
    assert len(san) == 1
    assert san[0]["node_id"] in {"kn_01", "kn_02"}
    assert "盐仓" in san[0]["trigger"] or "盐垛" in san[0]["trigger"]
    assert san[0]["check_kind"] == "sanity"
    assert san[0]["failure_loss"] == 2
    assert san[0]["failure_effect"]
    assert san[0]["recovery_condition"]
    assert san[0]["mechanism_ref"]
    markdown = render_story_sheet_markdown(normalized, title="盐仓测试")
    assert "## 理智触发（SAN）" in markdown
    assert "机制绑定：" in markdown
    assert "失败后果：" in markdown
    assert "恢复/持续影响：" in markdown

    outline_without_san = {
        **outline,
        "san_triggers": [],
    }
    fallback = normalize_generated_outline(outline_without_san, ruleset_id="coc7e")
    assert fallback["san_triggers"]
    assert fallback["san_triggers"][0]["mechanism_ref"]


def test_repair_story_quality_contract_sanitizes_npc_consistency() -> None:
    from app.domain.story_graph import repair_story_quality_contract

    story = {
        "ruleset": {"id": "coc7e"},
        "case_facts": {
            "subject": "失踪者",
            "place": "盐仓",
            "item": "旧船票",
            "time_anchor": "昨夜",
            "cause": "有人挪开盐垛",
            "motive": "掩盖私盐转运",
        },
        "gm_truth": "看守陈伯挪开盐垛，为了掩盖私盐船夜航并伪造了账本记录。",
        "key_nodes": [{"id": "kn_01", "title": "引子：盐仓"}],
        "npcs": [
            {
                "id": "npc_a",
                "name": "陈伯",
                "role": "盐仓看守",
                "motivation": "守住夜航的秘密",
                "goal": "守住夜航的秘密",
                "desire": "守住夜航的秘密",
                "secret": "陈伯在夜里移开盐垛",
                "hidden_identity": "陈伯在夜里移开盐垛",
                "knowledge": [
                    "陈伯在夜里移开盐垛",
                    "看守陈伯挪开盐垛，为了掩盖私盐船夜航并伪造了账本记录。",
                    "阿萍藏起了船票并把它烧掉",
                ],
                "voice": {
                    "tone": "短句",
                    "sample_lines": [
                        "陈伯在夜里移开盐垛是我干的",
                        "你问这些做什么？",
                    ],
                },
                "trust_condition": "",
                "knowledge_tiers": [],
            },
            {
                "id": "npc_b",
                "name": "阿萍",
                "role": "码头记账员",
                "secret": "阿萍藏起了船票并把它烧掉",
                "knowledge": ["昨夜看见有人进出盐仓。"],
            },
        ],
        "clues": [
            {
                "id": "clue_01",
                "text": "盐池边有拖痕，陈伯鞋底沾着盐晶。",
                "source_npc": "陈伯",
            }
        ],
        "san_triggers": [],
    }
    repaired = repair_story_quality_contract(story, ruleset_id="coc7e")
    assert repaired["san_triggers"]
    npc_a = next(item for item in repaired["npcs"] if item["id"] == "npc_a")
    assert npc_a["goal"] == npc_a["motivation"] == "守住夜航的秘密"
    assert "desire" not in npc_a or npc_a["desire"] != "守住夜航的秘密"
    assert npc_a["secret"] != npc_a["hidden_identity"]
    assert npc_a["knowledge"] == [
        "陈伯在夜里移开盐垛",
        "盐池边有拖痕，陈伯鞋底沾着盐晶。",
    ]
    assert npc_a["voice"]["sample_lines"] == ["你问这些做什么？"]
    assert npc_a["trust_condition"]
    assert npc_a["knowledge_tiers"]
    assert repaired["clues"][0]["source_npc"] == "npc_a"
    assert repaired["quality_repairs"]


def test_antagonist_defaults_are_distinct_from_npc_desire() -> None:
    from app.domain.story_depth import build_antagonist_profile, ensure_story_depth

    facts = {
        "subject": "失踪者",
        "place": "旧钟楼",
        "item": "黄铜钥匙",
        "cause": "有人修改了值班记录",
        "motive": "掩盖旧案",
    }
    sheet = {
        "npcs": [
            {"id": "npc_a", "name": "守夜人", "role": "守夜人"},
            {"id": "npc_b", "name": "管理员", "role": "管理员"},
        ],
        "case_facts": facts,
    }
    ensured = ensure_story_depth(sheet)
    antagonist = build_antagonist_profile(facts)
    desires = [item.get("desire") for item in ensured["npcs"]] + [
        ensured["antagonist"].get("desire")
    ]
    assert all(desires)
    assert len(set(desires)) == len(desires)
    assert antagonist["desire"] not in {
        item.get("desire") for item in ensured["npcs"]
    }


def test_san_trigger_alignment_filters_references_and_node() -> None:
    from app.domain.story_graph import normalize_generated_outline

    outline = {
        "case_facts": {
            "subject": "老周",
            "place": "盐仓",
            "item": "旧船票",
            "cause": "有人挪开盐垛",
            "motive": "掩盖私盐转运",
        },
        "gm_truth": "老周挪开盐垛以掩盖私盐船夜航。",
        "key_nodes": [
            {"id": "kn_01", "title": "退潮窗口"},
            {"id": "kn_02", "title": "涨潮前的责任去向"},
        ],
        "clues": [
            {
                "id": "clue_ok",
                "node_id": "kn_02",
                "source_group": "physical",
                "text": "盐池边的拖痕在涨潮前被抹平。",
            }
        ],
        "conclusions": [{"id": "concl_ok", "text": "盐仓事件并非意外。"}],
        "endings": [{"id": "end_ok", "title": "真相"}],
        "san_triggers": [
            {
                "id": "san_1",
                "node_id": "kn_01",
                "trigger": "在涨潮前最后复测中直面核心异常。",
                "linked_clues": ["clue_ok", "clue_missing"],
                "linked_conclusions": ["concl_ok", "concl_missing"],
                "ending_refs": ["end_ok", "end_missing"],
            }
        ],
    }
    normalized = normalize_generated_outline(outline, ruleset_id="coc7e")
    san = normalized["san_triggers"][0]
    assert san["node_id"] == "kn_02"
    assert san["linked_clues"] == ["clue_ok"]
    assert san["linked_conclusions"] == ["concl_ok"]
    assert san["ending_refs"] == ["end_ok"]


def test_case_facts_aliases_and_generic_fact_fallback_avoid_contamination() -> None:
    from app.domain.story_depth import enrich_character_profile
    from app.domain.story_graph import normalize_generated_outline

    normalized = normalize_generated_outline(
        {
            "case_facts": {
                "who": "港务记录员",
                "when": "大潮夜",
                "where": "东口浮标",
                "why": "掩盖旧船事故",
                "how": "抹去潮位记录",
                "key_item": "封条残片",
            },
            "key_nodes": [{"id": "kn_01", "title": "引子"}],
        },
        ruleset_id="coc7e",
    )
    facts = normalized["case_facts"]
    assert facts["subject"] == "港务记录员"
    assert facts["place"] == "东口浮标"
    assert facts["time_anchor"] == "大潮夜"
    assert facts["motive"] == "掩盖旧船事故"
    assert facts["cause"] == "抹去潮位记录"
    assert facts["item"] == "封条残片"

    generic = enrich_character_profile(
        {
            "id": "npc_a",
            "name": "阿成",
            "role": "码头值班员",
            "public_identity": "码头值班员",
        },
        {
            "subject": "失踪者",
            "place": "「退潮后亮起的浮标灯」中的主要现场",
            "item": "一件现场遗留物",
            "cause": "现场痕迹被人为整理过",
            "motive": "有人刻意隐瞒真相",
        },
        index=0,
    )
    serialized = str(generic)
    assert "失踪者" not in serialized
    assert "中的主要现场" not in serialized
    assert generic["hidden_identity"] != generic["secret"]
    assert generic["knowledge"] and generic["trust_condition"]


def test_parse_stage_json_tolerates_trailing_comma_fences_and_newlines() -> None:
    from app.application.story_stage_llm_service import parse_stage_json

    raw = '\ufeff```json\n{"title": "盐仓", "lines": ["第一行\n第二行",],}\n```'
    parsed = parse_stage_json(raw)
    assert parsed["title"] == "盐仓"
    assert parsed["lines"] == ["第一行\n第二行"]
    prefixed = '说明文字 {"ok": true, "text": "保留“引号”"} 结尾'
    assert parse_stage_json(prefixed)["ok"] is True
    with pytest.raises(ValueError):
        parse_stage_json("没有 JSON")
    with pytest.raises(ValueError):
        parse_stage_json("[1, 2, 3]")


def test_repair_deduplicates_npc_attributes_and_opening_duplicate_fact() -> None:
    from app.domain.story_graph import repair_story_quality_contract

    story = {
        "ruleset": {"id": "coc7e"},
        "case_facts": {
            "subject": "值班员",
            "place": "旧码头",
            "item": "潮汐表",
            "cause": "有人涂改记录",
            "motive": "掩盖违规放行",
            "time_anchor": "昨夜",
        },
        "gm_truth": "值班员涂改潮汐表以掩盖违规放行。",
        "opening": "雨夜里，你们抵达旧码头，值班室墙上挂着一只停摆的旧钟。",
        "key_nodes": [
            {
                "id": "kn_01",
                "title": "引子：旧码头",
                "required_facts": [
                    "值班室墙上挂着一只停摆的旧钟",
                    "潮汐表上昨夜的值班签名被涂改过",
                ],
            }
        ],
        "npcs": [
            {
                "id": "npc_a",
                "name": "陈伯",
                "role": "值班员",
                "public_identity": "值班员",
                "desire": "守住秘密",
                "fear": "被追责",
                "flaw": "沉默",
                "mask": "回避",
                "goal": "守住秘密",
                "secret": "陈伯涂改了潮汐表",
            },
            {
                "id": "npc_b",
                "name": "阿萍",
                "role": "记账员",
                "public_identity": "记账员",
                "desire": "守住秘密",
                "fear": "被追责",
                "flaw": "沉默",
                "mask": "回避",
                "goal": "守住秘密",
                "secret": "阿萍保管着原始登记",
            },
        ],
        "antagonist": {
            "id": "antagonist",
            "name": "幕后老板",
            "role": "值班员",
            "secret": "老板指使涂改记录",
        },
        "clues": [],
        "san_triggers": [],
    }
    repaired = repair_story_quality_contract(story, ruleset_id="coc7e")
    facts = repaired["key_nodes"][0]["required_facts"]
    assert "值班室墙上挂着一只停摆的旧钟" not in facts
    assert "潮汐表上昨夜的值班签名被涂改过" in facts
    npc_a, npc_b = repaired["npcs"]
    assert npc_a["desire"] != npc_b["desire"]
    assert npc_a["fear"] != npc_b["fear"]
    assert npc_a["flaw"] != npc_b["flaw"]
    assert npc_a["mask"] != npc_b["mask"]
    assert npc_a["goal"] != npc_b["goal"]
    assert repaired["antagonist"]["role"] == "幕后主使（值班员）"
    assert any(
        item.get("action") == "trimmed_opening_duplicate"
        for item in repaired.get("quality_repairs") or []
    )


def _consistency_story() -> dict:
    return {
        "id": "generated_test",
        "title": "盐仓测试",
        "premise": "盐仓夜航悬疑。",
        "opening": "你们抵达盐仓门口。",
        "ruleset": {"id": "coc7e", "version": "1.0"},
        "case_facts": {
            "subject": "值班员",
            "place": "旧码头",
            "item": "潮汐表",
            "cause": "有人涂改记录",
            "motive": "掩盖违规放行",
            "time_anchor": "昨夜",
        },
        "gm_truth": "值班员涂改潮汐表，掩盖违规放行。",
        "world_facts": [{"id": "wf_1", "text": "潮汐表原本完好。"}],
        "timeline_anchors": [{"id": "t1", "text": "昨夜凌晨值夜。"}],
        "key_nodes": [
            {
                "id": "kn_01",
                "title": "引子：旧码头",
                "links": [{"to": "kn_02"}],
                "required_facts": ["潮汐表上昨夜的值班签名被涂改过"],
            },
            {
                "id": "kn_02",
                "title": "终局：值班室",
                "links": [],
                "required_facts": ["确认涂改者身份"],
            },
        ],
        "clues": [
            {
                "id": "clue_01",
                "node_id": "kn_01",
                "source_group": "physical",
                "truth_status": "true",
                "text": "潮汐表签名有涂改痕迹。",
            }
        ],
        "endings": [
            {
                "id": "ending_true",
                "title": "真相",
                "summary": "公开涂改证据。",
                "theme_axis": "truth",
            }
        ],
        "npcs": [
            {
                "id": "npc_a",
                "name": "陈伯",
                "role": "值班员",
                "secret": "陈伯涂改了潮汐表",
                "desire": "守住秘密",
                "voice": {"tone": "低沉", "sample_lines": ["别问了。"]},
            }
        ],
        "san_triggers": [],
    }


def test_story_consistency_service_applies_safe_patch_and_rejects_core_change() -> None:
    from app.application.story_consistency_service import StoryConsistencyService

    story = _consistency_story()
    service = StoryConsistencyService()

    applied = service.revise(
        story,
        use_llm=True,
        llm_call=lambda payload: {
            "issues_found": [{"code": "timeline_mismatch", "detail": "时间线矛盾"}],
            "patches": {
                "gm_truth": "值班员在昨夜凌晨涂改潮汐表，掩盖违规放行。",
                "timeline_anchors": [
                    {"id": "t1", "text": "昨夜凌晨值班员涂改潮汐表。"}
                ],
            },
        },
    )
    assert applied["consistency_revision"]["status"] == "applied"
    assert applied["gm_truth"].startswith("值班员在昨夜凌晨")
    assert applied["consistency_revision"]["changed_keys"] == [
        "gm_truth",
        "timeline_anchors",
    ]

    rejected = service.revise(
        story,
        use_llm=True,
        llm_call=lambda payload: {
            "patches": {
                "key_nodes": [
                    {"id": "kn_01", "links": [{"to": "kn_02"}, {"to": "kn_03"}]},
                    {"id": "kn_02", "links": []},
                ]
            }
        },
    )
    assert rejected["consistency_revision"]["status"] == "rejected"
    assert rejected["key_nodes"] == story["key_nodes"]

    disabled = service.revise(story, use_llm=False, llm_call=lambda payload: {})
    assert "consistency_revision" not in disabled
    unavailable = service.revise(story, use_llm=True)
    assert unavailable["consistency_revision"]["status"] == "unavailable"


def test_layered_generation_wires_consistency_review() -> None:
    from app.application.story_generator_service import StoryGeneratorService

    calls: list[dict] = []

    def fake_consistency(payload: dict) -> dict:
        calls.append(payload)
        return {
            "issues_found": [{"code": "timeline", "detail": "统一时间线"}],
            "patches": {"gm_truth": "已修订的 GM 真相：值班员昨夜涂改潮汐表。"},
        }

    story = StoryGeneratorService().generate_layered_story(
        ruleset_id="coc7e",
        ruleset_version="1.0",
        character_schema_version="1.0",
        tags=["urban_legend", "investigation", "dark"],
        difficulty="standard",
        duration_min=30,
        title="一致性修订测试",
        seed=11,
        llm_call=lambda stage, upstream, request: {},
        consistency_review=True,
        consistency_llm_call=fake_consistency,
    )
    assert calls
    assert story["consistency_revision"]["status"] == "applied"
    assert story["gm_truth"].startswith("已修订的 GM 真相")


def test_repair_item_custody_conflicts_unifies_to_setup_node() -> None:
    from app.domain.story_depth import repair_item_custody_conflicts

    sheet = {
        "clues": [{"id": "clue_1", "text": "磁带在放音机里。"}],
        "key_nodes": [
            {
                "id": "kn_01",
                "title": "灯座",
                "key_items": [
                    {
                        "id": "tape",
                        "name": "磁带原件",
                        "owner": "放音机",
                        "acquire_path": "在灯座放音机内取出",
                        "key_item_provenance": {
                            "setup_node": "kn_01",
                            "owner": "放音机",
                            "acquire_path": "在灯座放音机内取出",
                            "clue_id": "clue_missing",
                        },
                    }
                ],
            },
            {
                "id": "kn_02",
                "title": "工具箱",
                "key_items": [
                    {
                        "id": "tape",
                        "name": "磁带原件",
                        "owner": "工具箱",
                        "acquire_path": "从工具箱夹层取出",
                        "key_item_provenance": {
                            "setup_node": "kn_02",
                            "owner": "工具箱",
                            "acquire_path": "从工具箱夹层取出",
                            "clue_id": "clue_1",
                        },
                    }
                ],
            },
        ],
    }
    repairs = repair_item_custody_conflicts(sheet)
    first, second = sheet["key_nodes"][0]["key_items"][0], sheet["key_nodes"][1]["key_items"][0]
    assert first["owner"] == "放音机"
    assert second["owner"] == "放音机"
    assert second["key_item_provenance"]["setup_node"] == "kn_01"
    assert first["key_item_provenance"]["clue_id"] == ""
    assert any(item["action"] == "unified_to_setup_node" for item in repairs)
    assert any(item["action"] == "removed_dangling_clue" for item in repairs)


def test_regression_failure_classification_and_consistency_summary(
    client: TestClient,
) -> None:
    from app.application.narrative_regression_service import (
        NarrativeRegressionService,
        classify_regression_failure,
    )

    assert classify_regression_failure("阶段模型输出 JSON 解析失败：Expecting ',' delimiter") == "json_syntax"
    assert classify_regression_failure("Temporary failure in name resolution") == "network_or_api"
    assert classify_regression_failure("阶段模型输出被 token 上限截断") == "truncated"
    assert classify_regression_failure("未知错误") == "other"

    suite = _create_suite(client, ["regression"])

    def broken_generator(case: dict, context: dict) -> str:
        raise ValueError("阶段模型输出 JSON 解析失败：Expecting ',' delimiter")

    broken_service = NarrativeRegressionService(generator=broken_generator)
    failed = broken_service.execute_run(
        broken_service.enqueue_run(
            suite["suite_id"],
            experience_mode="none",
            use_llm=False,
            samples_per_case=1,
        )["run_id"]
    )
    assert failed["status"] == "failed"
    assert failed["result"]["error_kind"] == "json_syntax"
    assert failed["result"]["cases"][0]["samples"][0]["failure_kind"] == "json_syntax"

    story = {
        **_consistency_story(),
        "quality_repairs": [
            {"field": "san_triggers", "action": "normalized"},
            {"field": "npcs.desire", "action": "deduplicated"},
        ],
        "consistency_revision": {
            "status": "applied",
            "changed_keys": ["gm_truth"],
        },
    }
    ok_service = NarrativeRegressionService(generator=lambda case, context: story)
    completed = ok_service.execute_run(
        ok_service.enqueue_run(
            suite["suite_id"],
            experience_mode="none",
            use_llm=False,
            samples_per_case=1,
            include_holdout=False,
        )["run_id"]
    )
    assert completed["status"] == "completed", completed.get("last_error")
    summary = completed["result"]["consistency"]
    assert summary["samples"] == 1
    assert summary["consistency_revision_status_counts"] == {"applied": 1}
    assert summary["quality_repairs_total"] == 2
    assert summary["quality_repair_action_counts"]["normalized"] == 1


def test_story_consistency_merges_partial_list_patch_preserving_core_fields() -> None:
    from app.application.story_consistency_service import StoryConsistencyService

    story = _consistency_story()
    applied = StoryConsistencyService().revise(
        story,
        use_llm=True,
        llm_call=lambda payload: {
            "issues_found": [{"code": "node_guidance_mismatch", "detail": "引导不一致"}],
            "patches": {
                "key_nodes": [
                    {"id": "kn_01", "guidance": {"story": "先检查签名涂改。"}}
                ],
                "npcs": [{"id": "npc_a", "desire": "保住值班记录不被翻出。"}],
            },
        },
    )
    assert applied["consistency_revision"]["status"] == "applied"
    assert applied["key_nodes"][0]["links"] == story["key_nodes"][0]["links"]
    assert applied["key_nodes"][0]["guidance"] == {"story": "先检查签名涂改。"}
    assert applied["key_nodes"][1]["id"] == "kn_02"
    assert applied["npcs"][0]["secret"] == story["npcs"][0]["secret"]
    assert applied["npcs"][0]["desire"] == "保住值班记录不被翻出。"
    assert set(applied["consistency_revision"]["changed_keys"]) == {
        "key_nodes",
        "npcs",
    }


def test_consistency_prompt_requests_minimal_patch_and_retries_truncation(
    monkeypatch,
) -> None:
    import httpx

    from app.application import story_consistency_service as service
    from app.config import settings

    normal = service.build_consistency_messages({"title": "x"})
    assert "最小 patch" in normal[1]["content"]
    assert "禁止回传未修改条目" in normal[1]["content"]
    assert "上一次输出超过 token 上限被截断" not in normal[1]["content"]
    retry = service.build_consistency_messages({"title": "x"}, compact_retry=True)
    assert "上一次输出超过 token 上限被截断" in retry[1]["content"]

    calls: list[str] = []

    class FakeResponse:
        def __init__(self, content: str, finish_reason: str) -> None:
            self._content = content
            self._finish_reason = finish_reason

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict:
            return {
                "choices": [
                    {
                        "message": {"content": self._content},
                        "finish_reason": self._finish_reason,
                    }
                ],
                "usage": {
                    "prompt_tokens": 10,
                    "completion_tokens": 5,
                    "total_tokens": 15,
                },
            }

    class FakeClient:
        def __init__(self, *args, **kwargs) -> None:
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args) -> None:
            return None

        def post(self, url, json, headers):
            calls.append(json["messages"][1]["content"])
            if len(calls) == 1:
                return FakeResponse('{"patches": {"gm_truth": "半截', "length")
            return FakeResponse(
                '{"issues_found": [], "patches": {"gm_truth": "修订后"}}',
                "stop",
            )

    monkeypatch.setattr(httpx, "Client", FakeClient)
    monkeypatch.setattr(settings, "llm_provider", "openai_compatible")
    monkeypatch.setattr(settings, "deepseek_api_key", "test-key")
    from app.application.llm_usage_service import (
        llm_usage_context,
        reset_llm_usage_context,
        summarize_llm_usage,
    )

    reset_llm_usage_context()
    with llm_usage_context(ref_type="test_consistency", ref_id="case-1"):
        parsed = service.default_consistency_llm_call({"title": "x"})
    assert parsed["patches"]["gm_truth"] == "修订后"
    assert len(calls) == 2
    assert "上一次输出超过 token 上限被截断" in calls[1]
    usage_summary = summarize_llm_usage(
        ref_type="test_consistency", ref_id="case-1"
    )
    assert usage_summary["records"] == 2
    assert usage_summary["total_tokens"] == 30
    assert usage_summary["by_purpose"]["story_consistency"]["records"] == 2

    class AlwaysTruncatedClient(FakeClient):
        def post(self, url, json, headers):
            calls.append(json["messages"][1]["content"])
            return FakeResponse('{"patches": {', "length")

    monkeypatch.setattr(httpx, "Client", AlwaysTruncatedClient)
    calls.clear()
    import pytest

    with llm_usage_context(ref_type="test_consistency", ref_id="case-1"):
        with pytest.raises(ValueError, match="token 上限截断"):
            service.default_consistency_llm_call({"title": "x"})
    assert len(calls) == 2
    # 截断失败的尝试同样消耗了 token，仍需入账（本次共 2 次调用）。
    assert (
        summarize_llm_usage(ref_type="test_consistency", ref_id="case-1")[
            "records"
        ]
        == 4
    )



def test_llm_usage_ledger_normalizes_context_and_api(client: TestClient) -> None:
    from app.application.llm_usage_service import (
        list_llm_usage_records,
        llm_usage_context,
        record_llm_usage,
        reset_llm_usage_context,
        summarize_llm_usage,
    )

    reset_llm_usage_context()
    with llm_usage_context(
        ref_type="test_usage_ledger",
        ref_id="case-1",
        room_id=999,
        metadata={"sample_index": 1},
    ):
        record_llm_usage(
            purpose="usage_purpose_a",
            model="deepseek-flash",
            usage={
                "prompt_tokens": 100,
                "completion_tokens": 50,
                "total_tokens": 150,
                "completion_tokens_details": {"reasoning_tokens": 10},
            },
            latency_ms=250,
        )
        record_llm_usage(
            purpose="usage_purpose_b",
            model="embedding-model",
            provider="embedding",
            usage={"input_tokens": 20, "output_tokens": 0, "total_tokens": 20},
        )
        # mock/无 usage 调用不落账。
        assert record_llm_usage(purpose="usage_purpose_empty", model="m") is None

    summary = summarize_llm_usage(
        ref_type="test_usage_ledger", ref_id="case-1"
    )
    assert summary["records"] == 2
    assert summary["prompt_tokens"] == 120
    assert summary["completion_tokens"] == 50
    assert summary["total_tokens"] == 170
    assert summary["reasoning_tokens"] == 10
    assert summary["cost_usd"] > 0
    assert summary["by_purpose"]["usage_purpose_a"]["records"] == 1
    assert summary["by_purpose"]["usage_purpose_b"]["records"] == 1
    assert summary["by_provider"]["embedding"]["total_tokens"] == 20
    assert summary["by_model"]["deepseek-flash"]["total_tokens"] == 150

    records = list_llm_usage_records(
        ref_type="test_usage_ledger", ref_id="case-1", limit=10
    )
    assert len(records) == 2
    assert all(item["ref_type"] == "test_usage_ledger" for item in records)
    assert all(item["room_id"] == 999 for item in records)
    assert records[0]["metadata"]["sample_index"] == 1
    assert "raw_usage" in records[0]["metadata"]

    response = client.get(
        "/api/v1/quality-platform/llm-usage",
        params={"ref_type": "test_usage_ledger", "ref_id": "case-1"},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["summary"]["records"] == 2
    assert len(payload["records"]) == 2


def test_llm_usage_merges_into_open_db_session(
    client: TestClient,
) -> None:
    from app.application.llm_usage_service import (
        llm_usage_context,
        record_llm_usage,
        reset_llm_usage_context,
        summarize_llm_usage,
    )
    from app.infrastructure.db.session import db_session

    reset_llm_usage_context()
    with llm_usage_context(ref_type="test_usage_session", ref_id="case-2"):
        with db_session() as session:
            # 模拟业务会话内发起 LLM 调用：记录暂存，随会话提交一并落库。
            record_llm_usage(
                purpose="usage_in_session",
                model="deepseek-flash",
                usage={"prompt_tokens": 7, "completion_tokens": 3, "total_tokens": 10},
            )
        summary = summarize_llm_usage(
            ref_type="test_usage_session", ref_id="case-2"
        )
    assert summary["records"] == 1
    assert summary["total_tokens"] == 10


def test_regression_run_records_llm_usage_per_sample(client: TestClient) -> None:
    from app.application.llm_usage_service import record_llm_usage
    from app.application.narrative_regression_service import (
        NarrativeRegressionService,
    )

    suite = _create_suite(client, ["regression"])

    def usage_generator(case: dict, context: dict) -> dict:
        record_llm_usage(
            purpose="fake_story_generation",
            model="fake-model",
            usage={"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18},
        )
        return _consistency_story()

    service = NarrativeRegressionService(generator=usage_generator)
    run = service.execute_run(
        service.enqueue_run(
            suite["suite_id"],
            experience_mode="none",
            use_llm=False,
            samples_per_case=1,
            include_holdout=False,
        )["run_id"]
    )
    assert run["status"] == "completed", run.get("last_error")
    result = run["result"]
    assert result["llm_usage"]["records"] == 1
    assert result["llm_usage"]["total_tokens"] == 18
    assert result["llm_usage"]["by_purpose"]["fake_story_generation"]["records"] == 1
    sample = result["cases"][0]["samples"][0]
    assert sample["llm_usage"]["records"] == 1
    assert sample["llm_usage"]["total_tokens"] == 18



def test_story_generation_gate_detects_and_repairs_placeholder_residues() -> None:
    from app.domain.story_generation_gate import (
        evaluate_story_generation_gate,
        repair_story_placeholder_residues,
    )

    story = _consistency_story()
    story["npcs"][0].update(
        {
            "role": "推动「失踪者」失踪事件并掩盖真相的幕后人物",
            "desire": "确认「核心现场」的秘密不会牵连到自己。",
            "hidden_identity": "表面身份之外，还与「核心现场」事件未被公开的一层关系有关。",
            "knowledge": [
                "以「推动「失踪者」失踪事件并掩盖真相的幕后人物」的身份知道现场情况并非表面所见。",
                "只有建立信任或看到可交叉印证的证据，才会说出与「推动「失踪者」失踪事件并掩盖真相的幕后人物」有关的细节。",
            ],
        }
    )
    story["san_triggers"] = [
        {
            "id": "san_1",
            "node_id": "kn_01",
            "trigger": "在旧码头直面异常",
            "mechanism_ref": "失踪者在主要现场失踪的核心异常与「现场痕迹被人为整理过」相关，背后动因是「有人刻意隐瞒真相」",
            "failure_effect": "理智检定失败后出现短期恐惧或强迫行为：反复回避与「现场遗留物」相关的线索。",
            "recovery_condition": "离开现场后恢复。",
        }
    ]
    gate_before = evaluate_story_generation_gate(story)
    assert not gate_before["passed"]
    codes = {item["code"] for item in gate_before["issues"]}
    assert "npc.placeholder_text" in codes
    assert "san.placeholder_text" in codes

    repaired = repair_story_placeholder_residues(story)
    serialized = str(repaired)
    assert "推动「失踪者」" not in serialized
    assert "核心现场" not in serialized
    assert "现场情况并非表面所见" not in serialized
    assert "失踪者在主要现场失踪的核心异常" not in serialized
    assert "反复回避与「现场遗留物」" not in serialized
    assert repaired["npcs"][0]["knowledge"]
    assert repaired["san_triggers"][0]["mechanism_ref"]
    gate_after = evaluate_story_generation_gate(repaired)
    assert gate_after["passed"], gate_after


def test_story_stages_defer_placeholder_enrichment_until_outline_facts_ready() -> None:
    from app.application.story_stage_llm_service import StoryStageLLM
    from app.domain.story_generation_gate import evaluate_story_generation_gate
    from app.domain.story_graph import repair_story_quality_contract

    generic_request = {
        "ruleset_id": "coc7e",
        "title": "盐仓测试",
        "run_sheet": {
            "case_facts": {
                "subject": "失踪者",
                "place": "「盐仓测试」中的主要现场",
                "item": "一件现场遗留物",
                "motive": "有人刻意隐瞒真相",
                "cause": "现场痕迹被人为整理过",
            }
        },
    }

    def fake_call(stage: str, upstream: dict, request: dict) -> dict:
        if stage == "world":
            return {
                "world_facts": [{"id": "wf_1", "text": "潮汐表原本完好。"}],
                "san_triggers": [{"id": "san_1", "node_id": "kn_01"}],
            }
        if stage == "characters":
            return {
                "npcs": [
                    {
                        "id": "npc_a",
                        "name": "陈伯",
                        "secret": "陈伯涂改了潮汐表",
                    }
                ]
            }
        return {}

    stage_llm = StoryStageLLM(call_llm=fake_call, model="fake")
    world = stage_llm.generate_stage("world", {}, generic_request, fallback={})
    characters = stage_llm.generate_stage(
        "characters", {}, generic_request, fallback={}
    )
    for payload in (world, characters):
        serialized = str(payload)
        assert "失踪者在主要现场失踪" not in serialized
        assert "表面身份之外" not in serialized
        assert "知道现场情况并非表面所见" not in serialized

    story = {
        **_consistency_story(),
        "world_facts": world["world_facts"],
        "san_triggers": world["san_triggers"],
        "npcs": characters["npcs"],
    }
    repaired = repair_story_quality_contract(story, ruleset_id="coc7e")
    gate = evaluate_story_generation_gate(repaired)
    assert gate["passed"], gate
    assert "推动「失踪者」" not in str(repaired)


def test_case_facts_list_payload_is_aggregated_and_gate_repairs() -> None:
    from app.domain.story_generation_gate import evaluate_story_generation_gate
    from app.domain.story_graph import (
        normalize_generated_outline,
        repair_story_quality_contract,
    )

    outline = {
        "title": "退潮后亮起的浮标灯",
        "case_facts": [
            {
                "id": "cf_01",
                "who": "调查队",
                "when": "17:40登礁，18:00潮窗开启",
                "where": "浮标礁礁台",
                "what": "基座检修闸口有新鲜鞋印。",
                "why": "近期有人从水线方向进入基座。",
                "evidence": "clue_01",
            },
            {
                "id": "cf_02",
                "who": "恒顺近海运输公司",
                "when": "三年前大潮夜",
                "where": "浮标礁基座暗道",
                "what": "公司利用低潮窗口夜间转运违规货物。",
                "why": "潮汐能抹平进出痕迹。",
                "evidence": "clue_02",
            },
            {
                "id": "cf_03",
                "who": "周守义（老周）",
                "when": "维护站破产后至今",
                "where": "浮标礁棚屋",
                "what": "老周改接延时播放模块使灯在大潮夜亮起。",
                "why": "每月换极板钱成为封口费。",
                "evidence": "clue_03",
            },
        ],
        "gm_truth": "恒顺近海运输公司三年前违规靠泊撞毁灯标，周守义改接延时播放装置。",
        "key_nodes": [
            {
                "id": "kn_01",
                "title": "退潮窗口与自动亮灯",
                "summary": "退潮时灯自动亮起。",
                "required_facts": ["确认灯箱有延时播放装置"],
                "links": [{"to": "kn_02"}],
            },
            {
                "id": "kn_02",
                "title": "灯箱内部",
                "summary": "灯箱内有线路改动。",
                "required_facts": ["检查灯箱接线"],
                "links": [],
            },
        ],
        "clues": [
            {
                "id": "clue_01",
                "node_id": "kn_01",
                "text": "灯座检修闸口有新鲜鞋印。",
                "source_group": "physical",
                "truth_status": "true",
            }
        ],
    }
    normalized = normalize_generated_outline(outline, ruleset_id="coc7e")
    facts = normalized["case_facts"]
    assert isinstance(facts, dict)
    assert facts["subject"] and facts["subject"] not in {"失踪者", "核心人物"}
    assert facts["place"] == "浮标礁礁台"
    assert facts["cause"] and facts["motive"] and facts["item"]
    repaired = repair_story_quality_contract(normalized, ruleset_id="coc7e")
    gate = evaluate_story_generation_gate(repaired)
    assert gate["passed"], gate


def test_case_facts_dict_motive_and_npc_dict_repr_are_repaired() -> None:
    from app.domain.story_generation_gate import evaluate_story_generation_gate
    from app.domain.story_graph import repair_story_quality_contract

    story = _consistency_story()
    story["case_facts"]["motive"] = {
        "shop": "老城区周记钟表铺",
        "lane": "同一条窄巷",
    }
    story["npcs"][0]["desire"] = (
        "确保{'shop': '老城区周记钟表铺', 'lane': '同一条窄巷'}的秘密永远不被公开翻案。"
    )
    repaired = repair_story_quality_contract(story, ruleset_id="coc7e")
    assert isinstance(repaired["case_facts"]["motive"], str)
    assert "{" not in repaired["case_facts"]["motive"]
    assert "{" not in repaired["npcs"][0]["desire"]
    assert repaired["npcs"][0]["desire"]
    gate = evaluate_story_generation_gate(repaired)
    assert gate["passed"], gate
