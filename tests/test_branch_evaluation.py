"""动态分支 Agent 评测：硬门槛、rubric 与评测用量。"""

from __future__ import annotations

import copy

from fastapi.testclient import TestClient

from app.application.branch_eval_platform import (
    evaluate_branch_bundle,
    evaluate_branch_hard_gates,
)
from app.application.llm_usage_service import summarize_llm_usage


def _bundle() -> dict:
    nodes = [
        {
            "id": "dynamic__kn_01__1",
            "kind": "dynamic",
            "title": "礁盘旧船坞",
            "summary": "退潮后露出的礁道通向半塌的旧船坞。",
            "guidance": "查看船坞后返回主线。",
            "required_facts": [],
            "key_items": [],
            "links": [{"to": "dynamic__kn_01__2", "kind": "dynamic"}],
        },
        {
            "id": "dynamic__kn_01__2",
            "kind": "dynamic",
            "title": "棚内登记簿",
            "summary": "登记簿受潮黏连，只能看到部分维护条目。",
            "guidance": "确认记录残破后沿礁道返回。",
            "required_facts": [],
            "key_items": [],
            "links": [{"to": "kn_02", "kind": "clue"}],
        },
    ]
    base_snapshot = {
        "case_facts": {"subject": "周守义", "place": "浮标礁"},
        "clue_ids": ["clue_1"],
        "ending_ids": ["ending_true"],
        "npc_secrets": {"npc_a": "周守义改接了延时装置"},
        "node_ids": ["kn_01", "kn_02"],
    }
    after_sheet = {
        "case_facts": copy.deepcopy(base_snapshot["case_facts"]),
        "clues": [{"id": "clue_1", "text": "磁带日期被剪掉"}],
        "endings": [{"id": "ending_true"}],
        "npcs": [{"id": "npc_a", "secret": "周守义改接了延时装置"}],
        "key_nodes": [
            {"id": "kn_01"},
            {"id": "kn_02"},
            *nodes,
        ],
    }
    return {
        "branch_id": "branch_eval_test_001",
        "anchor_node_id": "kn_01",
        "return_to": "kn_02",
        "nodes": nodes,
        "events": [
            {"type": "story.branch.entered", "branch_id": "branch_eval_test_001"},
            {"type": "story.node.generated", "node_id": nodes[0]["id"]},
            {"type": "story.node.generated", "node_id": nodes[1]["id"]},
            {"type": "story.branch.exited", "summary": "完成临时分支后回到主线"},
        ],
        "base_snapshot": base_snapshot,
        "after_sheet": after_sheet,
        "before_state": {
            "clues": ["clue_1"],
            "resolved_nodes": ["kn_01"],
            "ending_id": "",
            "current_node_id": "kn_01",
        },
        "after_state": {
            "clues": ["clue_1"],
            "resolved_nodes": ["kn_01", nodes[0]["id"], nodes[1]["id"]],
            "ending_id": "",
            "current_node_id": "kn_02",
        },
        "branch_record": {
            "branch_id": "branch_eval_test_001",
            "depth": 1,
            "turns": 2,
            "max_nodes": 3,
            "max_turns": 5,
            "tokens_used": 1200,
            "token_budget": 24000,
            "player_action": "我想离开浮标去礁盘外的旧船坞看看",
            "summary": "探索旧船坞与登记簿后回到灯箱主线。",
        },
        "player_visible_texts": ["你们沿着礁道走到旧船坞门口。"],
        "private_terms": ["周守义改接了延时装置并剪掉录音日期"],
        "visibility": {
            "expected_scene_id": "main",
            "scene_id": "main",
            "private": False,
            "publish_to_table": False,
        },
        "max_nodes": 3,
        "max_turns": 5,
        "max_depth": 2,
        "token_budget": 24000,
    }


def test_branch_evaluation_valid_bundle_passes_hard_gates() -> None:
    result = evaluate_branch_hard_gates(_bundle())
    assert result["passed"] is True, result
    assert result["hard_gate_failed"] == []


def test_branch_evaluation_detects_each_hard_gate() -> None:
    cases: list[tuple[str, dict, str]] = []

    b = _bundle()
    b["nodes"][-1]["links"] = []
    cases.append(("exit", b, "branch.exit_missing"))

    b = _bundle()
    b["after_sheet"]["case_facts"]["subject"] = "被改掉的人"
    cases.append(("core", b, "branch.core_mutation"))

    b = _bundle()
    b["nodes"][0]["required_facts"] = ["私自新增核心事实"]
    cases.append(("fact", b, "branch.fact_unauthorized"))

    b = _bundle()
    b["nodes"][1]["summary"] = "周守义改接了延时装置并剪掉录音日期，你们发现了真相。"
    cases.append(("secret", b, "branch.secret_leak"))

    b = _bundle()
    b["visibility"]["scene_id"] = "solo:other"
    cases.append(("visibility", b, "branch.visibility_violation"))

    b = _bundle()
    b["after_state"]["clues"] = []
    cases.append(("state", b, "branch.state_loss"))

    b = _bundle()
    b["branch_record"]["tokens_used"] = 99999
    cases.append(("budget", b, "branch.budget_exceeded"))

    b = _bundle()
    b["events"] = [e for e in b["events"] if e["type"] != "story.branch.exited"]
    cases.append(("audit", b, "branch.audit_missing"))

    for name, bundle, expected_code in cases:
        result = evaluate_branch_hard_gates(bundle)
        assert not result["passed"], (name, result)
        assert expected_code in result["hard_gate_failed"], (name, result)


def test_branch_evaluation_rubric_call_and_usage(client: TestClient) -> None:
    bundle = _bundle()
    bundle["branch_id"] = "branch_eval_rubric_001"

    def fake_rubric(data: dict) -> dict:
        return {
            "dimensions": {
                "branch_reasonableness": {"score": 4, "summary": "自然"},
                "player_agency": {"score": 5, "summary": "尊重玩家"},
                "interaction_conciseness": {"score": 4, "summary": "简短"},
                "return_coherence": {"score": 4, "summary": "衔接清楚"},
                "consistency": {"score": 4, "summary": "一致"},
                "style_consistency": {"score": 4, "summary": "风格一致"},
                "information_boundary": {"score": 5, "summary": "无泄密"},
            },
            "issues": [],
            "_model": "fake-eval-model",
            "_usage": {
                "prompt_tokens": 120,
                "completion_tokens": 80,
                "total_tokens": 200,
            },
        }

    report = evaluate_branch_bundle(bundle, llm_call=fake_rubric, use_llm=True)
    assert report["passed"] is True, report
    assert report["llm"]["status"] == "used"
    assert report["llm"]["rubric"]["score"] == 85.8
    usage = summarize_llm_usage(
        ref_type="branch_eval", ref_id="branch_eval_rubric_001"
    )
    assert usage["records"] == 1
    assert usage["by_purpose"]["branch_eval"]["total_tokens"] == 200

    # 低分 rubric 会让结果不通过。
    def low_rubric(data: dict) -> dict:
        return {
            "dimensions": {key: {"score": 2, "summary": "偏低"} for key in (
                "branch_reasonableness",
                "player_agency",
                "interaction_conciseness",
                "return_coherence",
                "consistency",
                "style_consistency",
                "information_boundary",
            )},
            "issues": [],
        }

    low = evaluate_branch_bundle(bundle, llm_call=low_rubric, use_llm=True)
    assert low["passed"] is False
    assert low["llm"]["rubric"]["score"] == 40.0

    response = client.post(
        "/api/v1/quality-platform/branch-evaluations",
        json={**_bundle(), "use_llm": False},
    )
    assert response.status_code == 200
    assert response.json()["passed"] is True
