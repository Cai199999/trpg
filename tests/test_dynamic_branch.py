"""动态分支 Agent：上下文裁剪、节点校验与 token 用量归集。"""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.application.dynamic_branch_service import (
    PLAN_PURPOSE,
    DynamicBranchService,
    build_branch_context_snapshot,
    normalize_branch_nodes,
)


def test_branch_context_snapshot_is_scoped_and_public_only() -> None:
    sheet = {
        "title": "盐仓测试",
        "premise": "盐仓夜航悬疑。",
        "gm_truth": "值班员涂改潮汐表。",
        "npcs": [
            {
                "id": "npc_a",
                "name": "陈伯",
                "role": "值班员",
                "secret": "陈伯涂改了潮汐表",
            }
        ],
        "clues": [
            {"id": "clue_1", "text": "潮汐表签名有涂改痕迹。"},
            {"id": "clue_hidden", "text": "尚未发现的线索。"},
        ],
    }
    state = {"clues": ["clue_1"], "clock_min": 12, "flags": ["f_open"]}
    snapshot = build_branch_context_snapshot(
        run_sheet=sheet,
        state=state,
        current_node={"id": "kn_01", "title": "旧码头", "summary": "潮声不断"},
        player_action="我想去码头外的仓库看看",
        anchor_node_id="kn_01",
        return_to="kn_02",
        branch_depth=1,
        room_title="盐仓房",
        max_nodes=2,
    )
    assert snapshot["anchor_node_id"] == "kn_01"
    assert snapshot["return_to"] == "kn_02"
    assert snapshot["max_nodes"] == 2
    assert [item["id"] for item in snapshot["known_clues"]] == ["clue_1"]
    assert all("secret" not in item for item in snapshot["known_npcs"])
    assert "陈伯涂改了潮汐表" not in str(snapshot["known_npcs"])
    assert snapshot["state"]["clock_min"] == 12
    assert snapshot["player_action"] == "我想去码头外的仓库看看"


def test_normalize_branch_nodes_filters_invalid_and_caps() -> None:
    nodes = normalize_branch_nodes(
        {
            "nodes": [
                {"title": "屋顶", "summary": "屋顶有脚印", "guidance": "查完回主线"},
                {"title": "", "summary": "缺少标题"},
                {"title": "后窗", "summary": "后窗锁着"},
                {"title": "第三处", "summary": "超出上限"},
            ]
        },
        max_nodes=2,
    )
    assert [item["title"] for item in nodes] == ["屋顶", "后窗"]
    assert nodes[0]["guidance"] == "查完回主线"
    assert nodes[1]["guidance"] == "后窗锁着"
    assert normalize_branch_nodes({"nodes": []}, max_nodes=2) == []


def test_branch_agent_plan_records_usage_with_branch_context(
    client: TestClient,
) -> None:
    from app.application.llm_usage_service import summarize_llm_usage

    calls: list[dict] = []

    def fake_call(snapshot: dict) -> dict:
        calls.append(snapshot)
        return {
            "nodes": [
                {"title": "码头仓库", "summary": "仓库门半掩，地上有新拖痕。", "guidance": "确认拖痕来源后回到旧码头。"}
            ],
            "return_note": "你们回到了旧码头。",
            "_model": "fake-branch-model",
            "_usage": {
                "prompt_tokens": 40,
                "completion_tokens": 20,
                "total_tokens": 60,
            },
            "_latency_ms": 123.0,
        }

    service = DynamicBranchService(llm_call=fake_call)
    picked = service.plan_branch(
        run_sheet={"title": "盐仓测试", "premise": "盐仓夜航悬疑。"},
        state={"clues": [], "clock_min": 5},
        current_node={"id": "kn_01", "title": "旧码头", "summary": "潮声不断"},
        player_action="我去码头外的仓库看看",
        anchor_node_id="kn_01",
        return_to="kn_02",
        branch_id="branch_test_001",
        depth=1,
        max_nodes=2,
        room_id=77,
    )
    assert picked["nodes"][0]["title"] == "码头仓库"
    assert calls and calls[0]["return_to"] == "kn_02"
    assert "陈伯" not in str(calls[0])
    summary = summarize_llm_usage(
        ref_type="dynamic_branch", ref_id="branch_test_001"
    )
    assert summary["records"] == 1
    assert summary["total_tokens"] == 60
    assert summary["by_purpose"][PLAN_PURPOSE]["records"] == 1
    assert summary["by_model"]["fake-branch-model"]["prompt_tokens"] == 40
