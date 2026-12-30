"""叙事质量中台 Phase 1：评测子中台、数据子中台与脱敏经验闭环。"""

from __future__ import annotations

import copy

import pytest

from fastapi.testclient import TestClient

from app.application.narrative_eval_platform import (
    build_evaluation_messages,
    evaluate_parsed_story,
)
from app.application.narrative_platform import NarrativeQualityPlatformService
from app.infrastructure.db.session import db_session
from app.domain.narrative_quality_platform import (
    RUBRIC_DIMENSIONS,
    parse_story_markdown,
)

SAMPLE_MD = """# 雾中钟楼

- 房间 ID：901
- 标签：钟楼、悬疑

## 故事梗概

雾夜里，旧钟楼传出不存在的第十三声钟响，调查者需要查清谁在维护钟声。

## 开场

你们来到钟楼门口，守夜人把门推开。

## 人物（NPC）

- **老周**：守夜人。
- **林岚**：管理员。

## 关键节点

### 引子：钟楼

先确认钟楼台阶上的痕迹。

### 汇合：钟室

进入钟室核对配重与钟声记录。

## 线索

- **clue_01** [physical / true]：在「引子：钟楼」的台阶上发现一枚黄铜齿轮，齿轮内侧刻着夜班编号。
- **clue_02** [document / true]：在「引子：钟楼」的台阶上发现一枚黄铜齿轮，齿轮内侧刻着夜班编号和日期。
- **clue_03** [testimony / misleading]：有人说钟声只是风声，但现场另有一份维修记录可以反证。
- **clue_04** [observation / true]：钟室摆锤的磨损方向与守夜人说法相反。

## 结局

- **真相**（ending_true）：你揭开真相。
- **救人**（ending_bond）：你先救人。
- **失败**（ending_failure）：你没能阻止。

## 主持人内部真相（GM only）

【主持人内部真相】钟楼里有人为了让钟声准时响起，偷偷移动了配重并修改值班记录。

## 本局角色（公开信息）

- **调查员沈墨**（玩家，座位 1） · 记者

## 实际对局记录

- 当前状态：playing
- 当前回合数：4
- 当前节点：汇合：钟室
- 已获得线索：clue_01

### 开场叙事

你们来到钟楼门口，守夜人把门推开。

### 第 1 回合 · 调查员沈墨

**玩家行动**：我来到钟楼门口，推开门。

- **检定**：spot_hidden 检定（regular）：掷出 12，目标 50，成功

**KP 叙事**：

守夜人脸色一变，楼梯上方传来齿轮转动声。

### 第 2 回合 · 调查员沈墨

**玩家行动**：我检查维修记录。

- **检定**：library_use 检定（regular）：掷出 20，目标 60，成功
- **节点推进**：引子：钟楼 · 结果 success · 推进到「汇合：钟室」

**KP 叙事**：

记录本上有一页被撕掉，钟楼台阶上还留着同样的齿轮碎屑。

### 第 3 回合 · 调查员沈墨

**玩家行动**：我询问守夜人夜班安排。

- **检定**：persuade 检定（regular）：掷出 40，目标 50，成功
- **节点推进**：引子：钟楼 · 结果 success

**KP 叙事**：

守夜人回避了配重的话题，只说自己没有动过钟室。

### 第 4 回合 · 调查员沈墨

**玩家行动**：我靠近钟室听钟声。

- **检定**：spot_hidden 检定（regular）：掷出 80，目标 50，失败
- **检定**：理智检定：掷出 90，目标 40，失败，损失 1 点理智

**KP 叙事**：

钟声突然在耳边炸响，你只感到一阵眩晕，随后记下损失了一点理智。
"""


def _dimension_map(score: int = 4) -> dict:
    return {
        item["id"]: {"score": score, "summary": "测试维度结论"}
        for item in RUBRIC_DIMENSIONS
    }


def test_parser_extracts_sections_entities_and_playtest() -> None:
    parsed = parse_story_markdown(SAMPLE_MD)
    assert parsed["title"] == "雾中钟楼"
    assert parsed["metadata"]["标签"] == "钟楼、悬疑"
    assert parsed["sections"]["gm_truth"].startswith("【主持人内部真相】")
    assert len(parsed["clues"]) == 4
    assert parsed["clues"][0]["source_group"] == "physical"
    assert parsed["clues"][2]["truth_status"] == "misleading"
    assert [item["name"] for item in parsed["npcs"]] == ["老周", "林岚"]
    assert len(parsed["endings"]) == 3
    assert len(parsed["key_nodes"]) == 2
    assert parsed["roster"][0]["name"] == "调查员沈墨"
    assert parsed["playtest_meta"]["当前回合数"] == "4"
    assert len(parsed["turns"]) == 4
    assert parsed["turns"][0]["author"] == "调查员沈墨"
    assert "记录本上有一页被撕掉" in parsed["turns"][1]["narration"]
    assert parsed["opening_play"].startswith("你们来到钟楼门口")


def test_deterministic_review_flags_general_narrative_quality_gaps() -> None:
    parsed = parse_story_markdown(SAMPLE_MD)
    report = evaluate_parsed_story(parsed, use_llm=False)
    codes = {item["code"] for item in report["deterministic"]["findings"]}
    assert "clue.repetitive_pattern" in codes
    assert "npc.thin_profile" in codes
    assert "npc.profile_dimensions_missing" in codes
    assert "san.consequence_not_narrated" in codes
    assert "ending.choices_thin" in codes
    assert "pacing.fast_resolution" in codes
    assert "pacing.opening_action_repetition" in codes
    assert "style.boilerplate_repetition" in codes
    assert report["llm"]["status"] == "disabled"
    assert report["overall"]["passed"] is True  # only warnings in this fixture

    mismatched = copy.deepcopy(parsed)
    mismatched["title"] = "镜中回声"
    mismatched["metadata"]["标签"] = "镜子、悬疑"
    mismatch_report = evaluate_parsed_story(mismatched, use_llm=False)
    mismatch_codes = {
        item["code"] for item in mismatch_report["deterministic"]["findings"]
    }
    assert "fidelity.title_truth_missing_anchors" in mismatch_codes
    assert "fidelity.core_theme_absent_in_playtest" in mismatch_codes
    assert mismatch_report["overall"]["passed"] is False
    assert mismatch_report["overall"]["hard_gate_failed"] == [
        "fidelity.title_truth_missing_anchors"
    ]
    assert report["revision_brief"]
    assert any(item["source"] == "deterministic" for item in report["revision_brief"])
    assert all(item["pattern"] and item["principle"] for item in report["deidentified_experiences"])


def test_llm_eval_uses_isolated_context_and_deidentifies_experiences() -> None:
    parsed = parse_story_markdown(SAMPLE_MD)
    calls: list[dict] = []

    def fake_llm(payload: dict) -> dict:
        calls.append(payload)
        return {
            "dimensions": _dimension_map(3),
            "issues": [
                {
                    "dimension": "clue_diversity",
                    "severity": "warning",
                    "code": "llm.clue_repeat",
                    "title": "线索重复",
                    "evidence": "clue_01 与 clue_02",
                    "suggestion": "改成独立来源",
                    "section": "线索",
                }
            ],
            "revision_brief": [
                {
                    "priority": "P0",
                    "section": "线索",
                    "target": "clue_02",
                    "issue": "与 clue_01 重复",
                    "instruction": "保留“雾中钟楼”核心机制，但把 clue_02 改为独立文件来源并保留调查员沈墨可核对的编号。",
                    "acceptance_check": "两条线索不再共享长句且各有验证方式",
                }
            ],
            "rewrite_guidance": "改写时只借用结构节奏，不复用黄金集具体意象。",
            "deidentified_experiences": [
                {
                    "dimension": "clue_diversity",
                    "pattern_key": "repeated_clue_evidence",
                    "pattern": "多条线索围绕“雾中钟楼”与调查员沈墨重复陈述",
                    "principle": "每条线索需要独立来源和独立验证方式",
                    "constraint_text": "禁止照搬原文：在「引子：钟楼」的台阶上发现一枚黄铜齿轮",
                    "check_hint": "检查线索最长公共子串",
                }
            ],
            "_model": "fake-eval-model",
            "_usage": {"total_tokens": 321},
        }

    report = evaluate_parsed_story(parsed, llm_call=fake_llm, use_llm=True)
    assert len(calls) == 1
    assert calls[0]["story_markdown"] == SAMPLE_MD.strip()
    messages = build_evaluation_messages(calls[0])
    assert len(messages) == 2
    assert "隔离评测实例" in messages[0]["content"]
    assert "黄金集" in messages[0]["content"] and "禁止" in messages[0]["content"]
    assert messages[1]["content"].count("story_markdown") == 1
    assert report["llm"]["status"] == "used"
    assert report["llm"]["model"] == "fake-eval-model"
    assert report["llm"]["usage"]["total_tokens"] == 321
    assert report["llm"]["issues"][0]["source"] == "llm"
    assert any(
        "雾中钟楼" in item["instruction"] for item in report["revision_brief"]
    )
    # 面向跨故事经验库的脱敏经验不能保留故事专名、标题意象或原文长片段。
    sanitized_text = " ".join(
        " ".join(str(item.get(key) or "") for key in ("pattern", "principle", "constraint_text", "check_hint"))
        for item in report["deidentified_experiences"]
    )
    assert "雾中钟楼" not in sanitized_text
    assert "调查员沈墨" not in sanitized_text
    assert "在「引子：钟楼」的台阶上发现一枚黄铜齿轮" not in sanitized_text
    assert report["deidentification"]["overlap_masked"] >= 1


def test_llm_failure_is_explicit_and_never_fakes_success() -> None:
    parsed = parse_story_markdown(SAMPLE_MD)

    def broken(_payload: dict) -> dict:
        raise RuntimeError("模型额度不足")

    report = evaluate_parsed_story(parsed, llm_call=broken, use_llm=True)
    assert report["llm"]["status"] == "failed"
    assert report["llm"]["used"] is False
    assert report["llm"]["required"] is True
    assert report["llm"]["failed_closed"] is True
    assert report["overall"]["passed"] is False
    assert "模型额度不足" in report["llm"]["error"]
    assert report["deidentified_experiences"]


def test_quality_platform_api_closes_evaluation_revision_and_data_loop(
    client: TestClient,
) -> None:
    subplatforms = client.get("/api/v1/quality-platform/subplatforms")
    assert subplatforms.status_code == 200
    payload = subplatforms.json()
    assert {item["id"] for item in payload["items"]} == {"story_evaluation", "other_evaluation", "story_chain_evaluation", "data"}
    assert payload["rubric_version"] == "narrative_quality.v1"
    assert payload["rubric"] and all(
        item.get("criteria") for item in payload["rubric"]
    )

    created = client.post(
        "/api/v1/quality-platform/evaluations",
        json={
            "markdown": SAMPLE_MD,
            "title": "雾中钟楼",
            "metadata": {"source_room_id": 901},
            "use_llm": False,
        },
    )
    assert created.status_code == 200, created.text
    first = created.json()
    evaluation_id = first["evaluation_id"]
    artifact_id = first["artifact_id"]
    assert first["artifact"]["artifact_id"] == artifact_id
    assert first["report"]["overall"]["score"] > 0
    assert first["report"]["revision_brief"]
    assert first["experiences_stored"] >= 1

    detail = client.get(f"/api/v1/quality-platform/evaluations/{evaluation_id}")
    assert detail.status_code == 200
    assert detail.json()["report"]["deidentified_experiences"]
    artifact = client.get(f"/api/v1/quality-platform/artifacts/{artifact_id}")
    assert artifact.status_code == 200
    assert artifact.json()["markdown"] == SAMPLE_MD.strip()

    experiences = client.get("/api/v1/quality-platform/experiences").json()["items"]
    assert experiences
    assert all(item["principle"] for item in experiences)
    assert all("镜中回声" not in str(item) for item in experiences)

    revised = client.post(
        f"/api/v1/quality-platform/evaluations/{evaluation_id}/revisions",
        json={
            "markdown": SAMPLE_MD,
            "title": "雾中钟楼·修订",
            "use_llm": False,
        },
    )
    assert revised.status_code == 200, revised.text
    second = revised.json()
    assert second["previous_evaluation_id"] == evaluation_id
    assert second["artifact_id"] != artifact_id
    assert second["report"]["evaluation_id"] == second["evaluation_id"]
    lineage = client.get(
        f"/api/v1/quality-platform/evaluations/{second['evaluation_id']}"
    ).json()
    assert lineage["previous_evaluation_id"] == evaluation_id

    missing = client.get("/api/v1/quality-platform/evaluations/9999999")
    assert missing.status_code == 404


def test_platform_service_is_extensible_and_exposes_rubric_metadata() -> None:
    service = NarrativeQualityPlatformService()
    info = service.subplatforms()
    assert info["schema_version"] == "narrative_platform.v1"
    assert info["rubric_version"] == "narrative_quality.v1"
    capability_ids = {item["id"] for item in info["items"]}
    assert {"story_evaluation", "other_evaluation", "story_chain_evaluation", "data"} <= capability_ids


REWRITTEN_MD = (
    SAMPLE_MD
    .replace(
        "- **老周**：守夜人。",
        "- **老周**：守夜人。动机是保住钟楼不被人拆掉；隐瞒自己偷偷换过配重；只信任能说出夜班编号的人；口吻低沉简短，常说“钟声不会等人”。",
    )
    .replace(
        "- **林岚**：管理员。",
        "- **林岚**：管理员。想要把钟楼改成展馆；隐瞒旧维修记录；需要看到登记表才愿意开口；口吻客气但回避细节，能提供夜班交接单线索。",
    )
    .replace(
        "- **clue_02** [document / true]：在「引子：钟楼」的台阶上发现一枚黄铜齿轮，齿轮内侧刻着夜班编号和日期。",
        "- **clue_02** [document / true]：维修簿第七页夹着夜班交接单，记录钟室配重被更换的具体时刻。",
    )
)


def test_auto_rewrite_loop_validates_and_links_revision() -> None:
    calls: list[dict] = []

    def fake_rewrite(payload: dict) -> dict:
        calls.append(payload)
        return {
            "markdown": REWRITTEN_MD,
            "change_summary": ["线索02改为独立文件来源", "补全NPC动机与信任条件"],
            "addressed_issue_codes": ["clue_template_isomorphism", "npc_profile_dimensions_missing"],
            "_model": "fake-rewrite-model",
            "_usage": {"total_tokens": 456},
        }

    service = NarrativeQualityPlatformService(rewrite_call=fake_rewrite)
    first = service.evaluate_markdown(SAMPLE_MD, title="雾中钟楼", use_llm=False)
    revised = service.rewrite_evaluation(first["evaluation_id"], use_llm=True, evaluation_use_llm=False)
    assert len(calls) == 1
    assert calls[0]["required_section_headings"]
    assert calls[0]["revision_brief"]
    assert "黄金集" in calls[0]["story_markdown"] or calls[0]["story_markdown"]
    assert revised["previous_evaluation_id"] == first["evaluation_id"]
    assert revised["artifact"]["artifact_id"] != first["artifact_id"]
    assert revised["rewrite"]["model"] == "fake-rewrite-model"
    assert revised["rewrite"]["usage"]["total_tokens"] == 456
    assert revised["rewrite"]["change_summary"] == [
        "线索02改为独立文件来源",
        "补全NPC动机与信任条件",
    ]
    assert revised["rewrite"]["validation"]["ok"] is True
    assert revised["report"]["revision"]["source_evaluation_id"] == first["evaluation_id"]
    assert revised["artifact"]["metadata"]["rewritten_from_evaluation_id"] == first["evaluation_id"]
    # 改写稿进入复评后，结构性问题应减少。
    first_codes = {item["code"] for item in first["report"]["deterministic"]["findings"]}
    revised_codes = {item["code"] for item in revised["report"]["deterministic"]["findings"]}
    assert "clue.repetitive_pattern" in first_codes
    assert "clue.repetitive_pattern" not in revised_codes
    assert "npc.profile_dimensions_missing" in first_codes
    assert "npc.profile_dimensions_missing" not in revised_codes


def test_auto_rewrite_rejects_truncated_or_missing_section_output() -> None:
    def truncated(_payload: dict) -> dict:
        return {
            "markdown": "# 雾中钟楼\n\n## 故事梗概\n太短了。",
            "change_summary": ["错误截断"],
        }

    service = NarrativeQualityPlatformService(rewrite_call=truncated)
    first = service.evaluate_markdown(SAMPLE_MD, title="雾中钟楼", use_llm=False)
    try:
        service.rewrite_evaluation(
            first["evaluation_id"], use_llm=True, evaluation_use_llm=False
        )
        assert False, "should reject invalid rewrite"
    except Exception as exc:
        assert getattr(exc, "code", "") == "NARRATIVE_REWRITE_FAILED"
        assert "结构校验" in str(getattr(exc, "message", exc)) or "修订稿" in str(
            getattr(exc, "message", exc)
        )


def test_auto_rewrite_is_explicitly_unavailable_without_real_model() -> None:
    service = NarrativeQualityPlatformService()
    first = service.evaluate_markdown(SAMPLE_MD, title="雾中钟楼", use_llm=False)
    try:
        service.rewrite_evaluation(
            first["evaluation_id"], use_llm=None, evaluation_use_llm=False
        )
        assert False, "should require rewrite model"
    except Exception as exc:
        assert getattr(exc, "code", "") == "NARRATIVE_REWRITE_UNAVAILABLE"

    try:
        service.rewrite_evaluation(
            first["evaluation_id"], use_llm=False, evaluation_use_llm=False
        )
        assert False, "should reject explicit disable"
    except Exception as exc:
        assert getattr(exc, "code", "") == "NARRATIVE_REWRITE_DISABLED"


def test_rewrite_api_loop_with_injected_model(monkeypatch: pytest.MonkeyPatch, client: TestClient) -> None:
    from app.application import narrative_rewrite_platform as rewrite_module
    from app.config import settings

    def fake_rewrite(payload: dict) -> dict:
        assert payload["story_title"] == "雾中钟楼"
        return {
            "markdown": REWRITTEN_MD,
            "change_summary": ["按简报修订"],
            "addressed_issue_codes": ["clue.repetitive_pattern"],
            "_model": "api-fake-rewrite",
        }

    monkeypatch.setattr(settings, "llm_provider", "openai_compatible")
    monkeypatch.setattr(settings, "deepseek_api_key", "test-key")
    monkeypatch.setattr(
        rewrite_module, "default_narrative_rewrite_call", fake_rewrite
    )
    created = client.post(
        "/api/v1/quality-platform/evaluations",
        json={"markdown": SAMPLE_MD, "title": "雾中钟楼", "use_llm": False},
    ).json()
    rewritten = client.post(
        f"/api/v1/quality-platform/evaluations/{created['evaluation_id']}/rewrite",
        json={"use_llm": True, "evaluate_use_llm": False},
    )
    assert rewritten.status_code == 200, rewritten.text
    data = rewritten.json()
    assert data["previous_evaluation_id"] == created["evaluation_id"]
    assert data["rewrite"]["model"] == "api-fake-rewrite"
    assert data["report"]["revision"]["change_summary"] == ["按简报修订"]
    detail = client.get(
        f"/api/v1/quality-platform/evaluations/{data['evaluation_id']}"
    ).json()
    assert detail["previous_evaluation_id"] == created["evaluation_id"]
    assert detail["report"]["revision"]["source_evaluation_id"] == created["evaluation_id"]


def test_story_sheet_markdown_and_narrative_quality_story_gate() -> None:
    from app.application.story_gate_service import (
        aggregate_gates,
        narrative_quality_gates,
    )
    from app.domain.narrative_quality_platform import render_story_sheet_markdown

    sheet = {
        "title": "镜中回声",
        "tags": ["镜子", "悬疑"],
        "tag_labels": {"镜子": "镜子", "悬疑": "悬疑"},
        "story_stage": "final",
        "premise": "一场围绕旧钟楼的悬疑故事。",
        "opening": "你们来到钟楼门口。",
        "npcs": [
            {
                "name": "老周",
                "role": "守夜人",
                "goal": "保住钟楼",
                "secret": "换过配重",
            }
        ],
        "key_nodes": [{"id": "kn_01", "title": "引子：钟楼", "summary": "检查台阶"}],
        "clues": [
            {
                "id": "clue_01",
                "source_group": "physical",
                "truth_status": "true",
                "text": "台阶上的黄铜齿轮刻着夜班编号。",
            }
        ],
        "endings": [
            {
                "id": "ending_true",
                "title": "真相",
                "summary": "你公开维修记录并让钟楼重新报时，代价是守夜人失去工作。",
            }
        ],
        "gm_truth": "钟楼里有人为了保住旧钟楼的运转，偷偷移动了配重并修改值班记录。",
    }
    markdown = render_story_sheet_markdown(sheet, story_source="generated")
    parsed = parse_story_markdown(markdown)
    assert parsed["title"] == "《镜中回声》"
    assert parsed["clues"][0]["id"] == "clue_01"
    assert "动机：保住钟楼" in parsed["npcs"][0]["text"]
    report = narrative_quality_gates(markdown)
    assert report["kind"] == "narrative_quality"
    assert report["status"] == "fail"
    assert "no_p0_errors" in report["failed_gates"]
    assert "content_fidelity_error_free" in report["failed_gates"]
    assert report["score"] < 100
    merged = aggregate_gates(narrative_quality=markdown)
    assert merged["status"] == "fail"
    assert "narrative_quality.no_p0_errors" in merged["failed_gates"]


def test_story_sheet_markdown_separates_npc_aliases_and_conclusion_fallbacks() -> None:
    from app.domain.narrative_quality_platform import (
        format_npc_profile_text,
        render_story_sheet_markdown,
    )

    npc = {
        "name": "老周",
        "role": "守夜人",
        "public_identity": "守夜人，住钟楼旁",
        "motivation": "保住钟楼",
        "goal": "保住钟楼",
        "desire": "证明自己不是小偷",
        "means": "熟悉钟楼机关",
        "pressure": "旧案追查",
        "secret": "换过配重",
        "hidden_identity": "旧钟表匠的学徒",
        "voice": {"tone": "短句"},
        "trust_condition": "先归还钥匙",
        "knowledge": ["钟声在午夜停过"],
    }
    profile = format_npc_profile_text(npc)
    assert profile.count("动机：") == 1
    assert "动机：保住钟楼" in profile
    assert "欲望：证明自己不是小偷" in profile
    assert "手段：熟悉钟楼机关" in profile
    assert "压力：旧案追查" in profile
    assert "隐瞒：换过配重" in profile
    assert "隐藏身份：旧钟表匠的学徒" in profile
    assert "隐瞒：换过配重；隐藏身份：" in profile

    markdown = render_story_sheet_markdown(
        {
            "title": "镜中回声",
            "premise": "旧钟楼悬疑。",
            "opening": "你们来到钟楼门口。",
            "npcs": [npc],
            "conclusions": [
                {"id": "concl_text", "text": "结论一文字"},
                {"id": "concl_statement", "statement": "结论二文字"},
                {"id": "concl_claim", "claim": "结论三文字", "title": "结论标题"},
                {"id": "concl_description", "description": "结论四文字"},
            ],
        },
        story_source="generated",
    )
    assert "- **concl_text**：结论一文字" in markdown
    assert "- **concl_statement**：结论二文字" in markdown
    assert "- **concl_claim**：结论三文字" in markdown
    assert "- **concl_description**：结论四文字" in markdown


def test_quality_platform_summary_api_and_batch_file_collection(tmp_path) -> None:
    import importlib.util
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location(
        "narrative_quality_batch", root / "scripts" / "narrative_quality_batch.py"
    )
    assert spec is not None and spec.loader is not None
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    fixture = tmp_path / "sample.md"
    fixture.write_text(SAMPLE_MD, encoding="utf-8")
    files = cli.collect_markdown_files([str(tmp_path)])
    assert files == [fixture]
    assert cli.collect_markdown_files([str(fixture), str(tmp_path)]) == [fixture]


def test_quality_platform_summary_endpoint(client: TestClient) -> None:
    created_eval = client.post(
        "/api/v1/quality-platform/evaluations",
        json={"markdown": SAMPLE_MD, "title": "摘要自测故事", "use_llm": False},
    )
    assert created_eval.status_code == 200, created_eval.text
    created_exp = client.post(
        "/api/v1/quality-platform/experiences",
        json={
            "dimension": "content_fidelity",
            "pattern": "摘要自测经验模式",
            "principle": "摘要自测原则",
            "constraint_text": "摘要自测约束",
            "check_hint": "检查摘要自测经验",
        },
    )
    assert created_exp.status_code == 200, created_exp.text
    response = client.get("/api/v1/quality-platform/summary")
    assert response.status_code == 200
    payload = response.json()
    assert payload["rubric_version"] == "narrative_quality.v1"
    assert payload["prompt_version"] == "narrative_quality_eval.v1"
    assert payload["rewrite_prompt_version"] == "narrative_rewrite.v1"
    assert payload["subplatforms"] == ["story_evaluation", "other_evaluation", "story_chain_evaluation", "data"]
    assert payload["evaluations"] >= 1
    assert payload["experiences"] >= 1
    assert payload["latest_evaluation"]


def test_quality_platform_diff_trends_and_experience_lifecycle(client: TestClient) -> None:
    created = client.post(
        "/api/v1/quality-platform/evaluations",
        json={"markdown": SAMPLE_MD, "title": "雾中钟楼", "use_llm": False},
    ).json()
    first_id = created["evaluation_id"]
    revised = client.post(
        f"/api/v1/quality-platform/evaluations/{first_id}/revisions",
        json={
            "markdown": REWRITTEN_MD,
            "title": "雾中钟楼·修订",
            "use_llm": False,
        },
    )
    assert revised.status_code == 200, revised.text
    second_id = revised.json()["evaluation_id"]

    diff_resp = client.get(f"/api/v1/quality-platform/evaluations/{second_id}/diff")
    assert diff_resp.status_code == 200, diff_resp.text
    diff_payload = diff_resp.json()
    assert diff_payload["against_evaluation_id"] == first_id
    diff = diff_payload["diff"]
    assert diff["schema_version"] == "quality_diff.v1"
    assert diff["before"]["evaluation_id"] == first_id
    assert diff["after"]["evaluation_id"] == second_id
    assert diff["score_delta"] is not None and diff["score_delta"] >= 0
    assert any(item["code"] == "clue.repetitive_pattern" for item in diff["findings_resolved"])
    assert any("线索" in heading for heading in diff["section_changes"]["changed"])
    assert diff["unified_diff_preview"]

    no_baseline = client.get(
        f"/api/v1/quality-platform/evaluations/{first_id}/diff"
    )
    assert no_baseline.status_code == 409
    assert no_baseline.json()["error"]["code"] == "NARRATIVE_DIFF_NO_BASELINE"

    explicit = client.get(
        f"/api/v1/quality-platform/evaluations/{first_id}/diff",
        params={"against": second_id},
    )
    assert explicit.status_code == 200
    assert explicit.json()["against_evaluation_id"] == second_id

    trends = client.get("/api/v1/quality-platform/trends", params={"limit": 20})
    assert trends.status_code == 200
    trend_points = trends.json()["points"]
    ids = [point["evaluation_id"] for point in trend_points]
    assert first_id in ids and second_id in ids
    assert ids == sorted(ids)
    linked = next(point for point in trend_points if point["evaluation_id"] == second_id)
    assert linked["previous_evaluation_id"] == first_id

    exp_items = client.get("/api/v1/quality-platform/experiences").json()["items"]
    assert len(exp_items) >= 2
    candidate = exp_items[0]
    assert candidate["status"] == "candidate"
    validated = client.patch(
        f"/api/v1/quality-platform/experiences/{candidate['experience_id']}",
        json={"status": "validated", "note": "复评验证有效"},
    )
    assert validated.status_code == 200, validated.text
    assert validated.json()["status"] == "validated"
    assert validated.json()["review_history"][-1]["from"] == "candidate"
    active = client.patch(
        f"/api/v1/quality-platform/experiences/{candidate['experience_id']}",
        json={"status": "active", "note": "进入生成约束"},
    )
    assert active.status_code == 200
    retired = client.patch(
        f"/api/v1/quality-platform/experiences/{candidate['experience_id']}",
        json={"status": "retired", "note": "旧规则退役"},
    )
    assert retired.status_code == 200
    assert len(retired.json()["review_history"]) == 3
    invalid = client.patch(
        f"/api/v1/quality-platform/experiences/{candidate['experience_id']}",
        json={"status": "active", "note": "非法跳转"},
    )
    assert invalid.status_code == 409
    assert invalid.json()["error"]["code"] == "NARRATIVE_EXPERIENCE_TRANSITION_INVALID"
    bad_status = client.patch(
        f"/api/v1/quality-platform/experiences/{candidate['experience_id']}",
        json={"status": "unknown"},
    )
    assert bad_status.status_code == 409
    assert bad_status.json()["error"]["code"] == "NARRATIVE_EXPERIENCE_STATUS_INVALID"
    missing = client.patch(
        "/api/v1/quality-platform/experiences/9999999",
        json={"status": "validated"},
    )
    assert missing.status_code == 404


def test_narrative_quality_job_queue_evaluate_and_failure_retry(client: TestClient) -> None:
    from app.application.narrative_job_service import NarrativeQualityJobService

    created = client.post(
        "/api/v1/quality-platform/jobs",
        json={
            "kind": "evaluate",
            "markdown": SAMPLE_MD,
            "title": "雾中钟楼",
            "use_llm": False,
        },
    )
    assert created.status_code == 200, created.text
    job = created.json()
    assert job["status"] == "pending"
    assert job["payload"]["markdown"].strip() == SAMPLE_MD.strip()

    worker = NarrativeQualityJobService()
    finished = worker.run_once(worker_id="test-worker")
    assert finished is not None
    assert finished["job_id"] == job["job_id"]
    assert finished["status"] == "completed"
    assert finished["result"]["evaluation_id"]
    assert finished["result"]["score"] > 0
    assert finished["attempts"] == 1

    detail = client.get(f"/api/v1/quality-platform/jobs/{job['job_id']}")
    assert detail.status_code == 200
    assert detail.json()["status"] == "completed"
    jobs = client.get("/api/v1/quality-platform/jobs").json()["items"]
    assert any(item["job_id"] == job["job_id"] for item in jobs)

    # 未配置模型时改写任务显式失败进重试；达到上限后 failed 并保留错误。
    failed_job = client.post(
        "/api/v1/quality-platform/jobs",
        json={
            "kind": "rewrite",
            "evaluation_id": finished["result"]["evaluation_id"],
            "use_llm": None,
        },
    )
    assert failed_job.status_code == 200, failed_job.text
    failed_id = failed_job.json()["job_id"]
    from app.infrastructure.db.models import NarrativeQualityJob as _NQJ

    with db_session() as session:
        pending_row = session.get(_NQJ, failed_id)
        assert pending_row is not None
        pending_row.available_at = pending_row.created_at
    retry = worker.run_once(worker_id="test-worker")
    assert retry is not None and retry["job_id"] == failed_id
    assert retry["status"] == "pending"
    assert retry["attempts"] == 1
    assert "NARRATIVE_REWRITE_UNAVAILABLE" in retry["last_error"] or "改写模型" in retry["last_error"]

    # 直接使用 max_attempts=1 的服务验证最终 failed 状态。
    with db_session() as session:
        from app.infrastructure.db.models import NarrativeQualityJob

        row = session.get(NarrativeQualityJob, failed_id)
        assert row is not None
        row.status = "pending"
        row.attempts = 0
        row.available_at = row.created_at
    final_worker = NarrativeQualityJobService(max_attempts=1)
    final = final_worker.run_once(worker_id="test-worker-final")
    assert final is not None and final["job_id"] == failed_id
    assert final["status"] == "failed"
    assert final["attempts"] == 1
    assert final["last_error"]

    bad = client.post(
        "/api/v1/quality-platform/jobs",
        json={"kind": "evaluate"},
    )
    assert bad.status_code == 422
    bad_kind = client.post(
        "/api/v1/quality-platform/jobs",
        json={"kind": "rewrite"},
    )
    assert bad_kind.status_code == 422


def test_subplatform_registry_supports_validated_extension() -> None:
    from app.domain.narrative_quality_platform import (
        list_subplatforms,
        register_subplatform,
        unregister_subplatform,
    )

    spec = {
        "id": "test_playtest_analytics",
        "name": "测试试玩分析子中台",
        "responsibility": "扩展验证",
        "api_prefix": "/api/v1/quality-platform/test",
        "capabilities": ["playtest_metrics"],
        "schema_version": "narrative_platform.v1",
    }
    registered = register_subplatform(spec)
    try:
        assert registered["id"] == "test_playtest_analytics"
        assert any(item["id"] == "test_playtest_analytics" for item in list_subplatforms())
        duplicate = copy.deepcopy(spec)
        try:
            register_subplatform(duplicate)
            assert False, "should reject duplicate subplatform"
        except ValueError:
            pass
        invalid = {"id": "bad", "name": "缺字段"}
        try:
            register_subplatform(invalid)
            assert False, "should reject invalid subplatform"
        except ValueError:
            pass
    finally:
        assert unregister_subplatform("test_playtest_analytics") is True


def test_active_experience_context_flows_into_generation_prompts(client: TestClient) -> None:
    from app.application.narrative_experience_service import NarrativeExperienceService
    from app.application.story_stage_llm_service import StoryStageLLM
    from app.domain.narrative_quality_platform import EXPERIENCE_STATUS_TRANSITIONS
    from app.infrastructure.db.models import NarrativeExperience
    from app.infrastructure.db.session import db_session

    from app.application.narrative_platform import NarrativeQualityPlatformService

    created_ctx_exp = NarrativeQualityPlatformService().create_experience(
        dimension="narrative_craft",
        pattern="ACTIVE_CTX_TEST 经验模式",
        principle="ACTIVE_CTX_TEST 经验原则",
        constraint_text="ACTIVE_CTX_TEST 经验约束",
        check_hint="ACTIVE_CTX_TEST 检查",
        status="candidate",
        source="test",
    )
    exp_id = int(created_ctx_exp["experience_id"])
    with db_session() as session:
        from sqlalchemy import select

        rows = list(
            session.scalars(
                select(NarrativeExperience).where(
                    NarrativeExperience.id == exp_id
                )
            ).all()
        )
        assert rows
        row = rows[0]
        row.status = "active"
    try:
        ctx = NarrativeExperienceService().generation_context()
        assert ctx["count"] >= 1
        assert ctx["fingerprint"]
        assert ctx["constraints"]
        assert "已验证叙事质量经验" in ctx["prompt"]

        payload = StoryStageLLM()._prompt_payload(
            "outline",
            {},
            {
                "quality_experiences": ctx["constraints"],
                "quality_experience_prompt": ctx["prompt"],
                "quality_experience_fingerprint": ctx["fingerprint"],
                "play_mode": "investigation",
            },
            {},
        )
        assert payload["quality_experience_constraints"] == ctx["constraints"]
        assert payload["quality_experience_fingerprint"] == ctx["fingerprint"]
        assert "已验证叙事质量经验" in payload["rules"]

        api_ctx = client.get("/api/v1/quality-platform/experiences/active-context").json()
        assert api_ctx["count"] >= 1
        assert api_ctx["prompt"]
    finally:
        with db_session() as session:
            row = session.get(NarrativeExperience, exp_id)
            if row is not None:
                row.status = "candidate"


def test_narrative_experience_regression_decision_and_api(client: TestClient) -> None:
    from app.application.narrative_platform import NarrativeQualityPlatformService
    from app.application.narrative_experience_service import NarrativeExperienceService

    service = NarrativeQualityPlatformService()
    baseline = service.evaluate_markdown(SAMPLE_MD, title="基线", use_llm=False)
    candidate = service.evaluate_markdown(
        REWRITTEN_MD, title="候选", use_llm=False
    )
    regression = NarrativeExperienceService().regression(
        [baseline["evaluation_id"]], [candidate["evaluation_id"]]
    )
    assert regression["schema_version"] == "narrative_regression.v1"
    assert regression["decision"] == "promote"
    assert regression["delta"]["score_delta"] > 0
    assert regression["baseline"]["samples"] == 1
    assert regression["candidate"]["samples"] == 1

    api = client.post(
        "/api/v1/quality-platform/regressions",
        json={
            "baseline_evaluation_ids": [baseline["evaluation_id"]],
            "candidate_evaluation_ids": [candidate["evaluation_id"]],
        },
    )
    assert api.status_code == 200, api.text
    assert api.json()["decision"] == "promote"

    same = NarrativeExperienceService().regression(
        [candidate["evaluation_id"]], [candidate["evaluation_id"]]
    )
    assert same["decision"] == "reject"
    rollback = NarrativeExperienceService().regression(
        [candidate["evaluation_id"]], [baseline["evaluation_id"]]
    )
    assert rollback["decision"] == "rollback"


def test_experience_rollout_promotes_and_rolls_back_with_audit(
    client: TestClient,
) -> None:
    from app.application.narrative_platform import NarrativeQualityPlatformService

    service = NarrativeQualityPlatformService()
    baseline = service.evaluate_markdown(SAMPLE_MD, title="基线", use_llm=False)
    candidate = service.evaluate_markdown(
        REWRITTEN_MD, title="候选", use_llm=False
    )
    candidate_items = client.get(
        "/api/v1/quality-platform/experiences",
        params={"status": "candidate", "limit": 50},
    ).json()["items"]
    assert candidate_items
    exp_id = candidate_items[0]["experience_id"]

    promoted = client.post(
        "/api/v1/quality-platform/experiences/rollout",
        json={
            "baseline_evaluation_ids": [baseline["evaluation_id"]],
            "candidate_evaluation_ids": [candidate["evaluation_id"]],
            "experience_ids": [exp_id],
            "apply": True,
        },
    )
    assert promoted.status_code == 200, promoted.text
    data = promoted.json()
    assert data["decision"] == "promote"
    assert data["rollout"]["updated"] == 1
    item = data["rollout"]["items"][0]
    assert item["before"] == "candidate"
    assert item["after"] == "active"
    assert item["applied_steps"] == ["validated", "active"]

    active = client.get(
        "/api/v1/quality-platform/experiences",
        params={"status": "active", "limit": 50},
    ).json()["items"]
    active_row = next(row for row in active if row["experience_id"] == exp_id)
    assert len(active_row["review_history"]) == 2
    assert "rollout promote" in active_row["review_history"][-1]["note"]
    context = client.get(
        "/api/v1/quality-platform/experiences/active-context"
    ).json()
    assert exp_id in [
        item.get("experience_id") for item in context.get("constraints") or []
    ]

    rolled_back = client.post(
        "/api/v1/quality-platform/experiences/rollout",
        json={
            "baseline_evaluation_ids": [candidate["evaluation_id"]],
            "candidate_evaluation_ids": [baseline["evaluation_id"]],
            "experience_ids": [exp_id],
            "apply": True,
        },
    )
    assert rolled_back.status_code == 200, rolled_back.text
    rb = rolled_back.json()
    assert rb["decision"] == "rollback"
    assert rb["rollout"]["items"][0]["after"] == "retired"
    retired = client.get(
        "/api/v1/quality-platform/experiences",
        params={"status": "retired", "limit": 50},
    ).json()["items"]
    retired_row = next(row for row in retired if row["experience_id"] == exp_id)
    assert retired_row["review_history"][-1]["to"] == "retired"

    # dry-run 不修改经验状态。
    dry = client.post(
        "/api/v1/quality-platform/experiences/rollout",
        json={
            "baseline_evaluation_ids": [baseline["evaluation_id"]],
            "candidate_evaluation_ids": [candidate["evaluation_id"]],
            "experience_ids": [exp_id],
            "apply": False,
        },
    ).json()
    assert dry["rollout"]["items"][0]["skipped_reason"] == "dry_run"


def test_calibration_export_includes_unique_story_samples(
    client: TestClient,
) -> None:
    created = client.post(
        "/api/v1/quality-platform/evaluations",
        json={"markdown": SAMPLE_MD, "title": "校准导出故事", "use_llm": False},
    )
    assert created.status_code == 200, created.text
    exported = client.get(
        "/api/v1/quality-platform/calibration/export",
        params={"limit": 20, "include_markdown": False, "unique_titles": True},
    )
    assert exported.status_code == 200
    data = exported.json()
    assert data["schema_version"] == "narrative_calibration_export.v1"
    assert data["items"]
    titles = [item["title"] for item in data["items"]]
    assert len(titles) == len(set(titles))
    first = data["items"][0]
    assert {
        "evaluation_id",
        "artifact_id",
        "title",
        "score",
        "passed",
        "rubric_version",
        "dimensions",
        "findings",
        "human_review",
    } <= set(first)
    assert "story_markdown" not in first
    assert first["human_review"]["quality_score"] is None

    with_markdown = client.get(
        "/api/v1/quality-platform/calibration/export",
        params={"limit": 5, "include_markdown": True, "unique_titles": False},
    ).json()
    assert with_markdown["items"]
    assert all(item.get("story_markdown") for item in with_markdown["items"])


def test_manual_curated_experience_creation_and_activation(client: TestClient) -> None:
    payload = {
        "dimension": "content_fidelity",
        "pattern_key": "manual_test_core_mechanism_payoff",
        "pattern": "人工沉淀测试：核心机制只被提及而未兑现",
        "principle": "核心机制必须在关键章节承担因果作用",
        "constraint_text": "标题暗示的机制须在真相、线索与结局中出现",
        "check_hint": "检查机制锚点",
        "source": "curated_test",
    }
    created = client.post("/api/v1/quality-platform/experiences", json=payload)
    assert created.status_code == 200, created.text
    row = created.json()
    assert row["source"] == "curated_test"
    assert row["status"] == "candidate"
    assert row["evaluation_id"] is None
    exp_id = row["experience_id"]
    duplicate = client.post("/api/v1/quality-platform/experiences", json=payload)
    assert duplicate.status_code == 200
    assert duplicate.json()["experience_id"] == exp_id
    assert duplicate.json()["created"] is False
    validated = client.patch(
        f"/api/v1/quality-platform/experiences/{exp_id}",
        json={"status": "validated", "note": "人工复核"},
    )
    assert validated.status_code == 200
    invalid = client.post(
        "/api/v1/quality-platform/experiences",
        json={**payload, "dimension": "invalid_dimension", "pattern_key": "x"},
    )
    assert invalid.status_code == 422
    # 清理使后续测试不被该 active 经验污染。
    client.patch(
        f"/api/v1/quality-platform/experiences/{exp_id}",
        json={"status": "retired", "note": "测试清理"},
    )


def test_other_evaluation_subplatform_aggregates_non_story_metrics(
    client: TestClient,
) -> None:
    response = client.get("/api/v1/quality-platform/other-evaluations")
    assert response.status_code == 200
    payload = response.json()
    assert payload["schema_version"] == "other_eval_platform.v1"
    assert payload["total_evaluators"] >= 5
    ids = {item["id"] for item in payload["items"]}
    assert {"kp_assist", "character_agent", "item_agent", "a2a"} <= ids
    by_id = {item["id"]: item for item in payload["items"]}
    assert by_id["kp_assist"]["status"] in {"pass", "attention", "no_artifact"}
    assert by_id["item_agent"]["status"] in {"pass", "attention", "no_artifact"}
    assert "metrics" in by_id["character_agent"]


def test_key_item_markdown_lines_lists_props_and_clue_links() -> None:
    from app.domain.narrative_quality_platform import key_item_markdown_lines

    sheet = {
        "key_nodes": [
            {
                "id": "kn_01",
                "key_items": [
                    {
                        "id": "item_key",
                        "name": "黄铜钥匙",
                        "key_item_provenance": {
                            "owner_type": "npc",
                            "owner": "老周",
                            "acquire_path": "对质后交出",
                            "setup_node": "kn_01",
                            "clue_id": "clue_01",
                        },
                    }
                ],
            }
        ],
        "clues": [
            {
                "id": "clue_01",
                "source_group": "testimony",
                "requires_item": "item_key",
            }
        ],
    }
    lines = key_item_markdown_lines(sheet)
    assert len(lines) == 1
    assert "黄铜钥匙" in lines[0]
    assert "持有者：npc / 老周" in lines[0]
    assert "获取方式：对质后交出" in lines[0]
    assert "关联线索：clue_01（testimony）" in lines[0]
