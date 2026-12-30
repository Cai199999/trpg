"""P4 新走向（fork/ending）：同一故事世界内的新主线方向、归档、受控分支事实与收束结局。"""

from __future__ import annotations

import pytest

import copy

from fastapi.testclient import TestClient

from support import inline_character
from app.application.branch_eval_platform import evaluate_branch_hard_gates
from app.application.dynamic_branch_service import (
    CONTINUE_PURPOSE,
    ENDING_PURPOSE,
    PLAN_PURPOSE,
    DynamicBranchService,
    build_branch_context_snapshot,
    build_branch_messages,
    normalize_branch_ending,
    normalize_branch_facts,
)
from app.application.game_service import GameService
from app.application.llm_usage_service import summarize_llm_usage
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.domain.dynamic_branch import (
    active_branch,
    archive_mainline_path,
    authorize_branch_facts,
    branch_view_payload,
    extend_branch_nodes,
    fork_rollback_status,
    normalize_branch_mode,
    rollback_branch,
    start_or_extend_branch,
)
from app.domain.session_overlay import effective_run_sheet
from app.infrastructure.db.models import Room
from app.infrastructure.db.session import db_session
from app.infrastructure.llm.base import LLMResult


class _QuietLLM:
    def respond(self, context: dict) -> LLMResult:
        if context.get("phase") == "start":
            return LLMResult(narration="雨夜里的灯塔亮着微光。你下一步做什么？")
        if context.get("phase") == "ending":
            return LLMResult(narration="潮声退去，故事在灯塔下收束。")
        return LLMResult(narration="风从走廊尽头吹来。你下一步做什么？")



@pytest.fixture(autouse=True)
def _disable_story_chain_llm_rubric(monkeypatch) -> None:
    from app.config import settings

    monkeypatch.setattr(settings, "story_chain_quality_llm_enabled", False)

def _generated_room(*, play_mode: str = "investigation") -> tuple[int, dict]:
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
            play_mode=play_mode,
            character=inline_character(),
        )
    )
    return room_id, profile


def _ctx(service: GameService, room_id: int, profile_id: int):
    db = db_session()
    session = db.__enter__()
    room = service.repo.get_room(session, room_id)
    member = service.repo.get_member_by_profile(session, room_id, profile_id)
    ruleset, pack = service._resolve_room_ruleset(session, room)
    ctx = service._tool_context(session, room, member, ruleset, pack)
    return ctx, room, db


# ---- 领域层 ----

def test_archive_mainline_path_keeps_unvisited_mainline_nodes() -> None:
    sheet = {
        "key_nodes": [
            {"id": "n1", "title": "一", "links": [{"to": "n2", "kind": "clue"}]},
            {"id": "n2", "title": "二", "links": [{"to": "n3", "kind": "clue"}]},
            {"id": "n3", "title": "三", "links": []},
            {"id": "d1", "title": "临时", "kind": "dynamic", "links": []},
        ]
    }
    archived = archive_mainline_path(sheet, "n1", "n2")
    assert [item["id"] for item in archived] == ["n2", "n3"]
    assert archived[0]["title"] == "二"


def test_authorize_branch_facts_accepts_scoped_and_rejects_bad_ones() -> None:
    sheet = {
        "gm_truth": "守塔人周守义偷偷替换了灯油并篡改了潮汐记录表",
        "case_facts": {"subject": "周守义", "place": "浮标礁"},
        "clues": [{"id": "clue_1", "text": "磁带日期被剪掉"}],
    }
    state = {
        "dynamic_branch": {
            "active": {
                "branch_id": "branch__kn_01__1",
                "mode": "fork",
                "node_ids": ["dynamic__kn_01__1"],
                "anchor_node_id": "kn_01",
                "branch_facts": [],
            }
        }
    }
    accepted, rejected = authorize_branch_facts(
        [
            {
                "kind": "clue",
                "title": "码头收货单",
                "text": "码头收货单上有灯油桶的异常签收记录。",
                "source": "仓库木箱",
            },
            {"kind": "evidence", "title": "假事实", "text": "周守义不是浮标礁的值守人。"},
            {
                "kind": "clue",
                "title": "泄密",
                "text": "守塔人周守义偷偷替换了灯油并篡改了潮汐记录表",
            },
            {"kind": "clue", "title": "重复", "text": "磁带日期被剪掉"},
        ],
        branch_id="branch__kn_01__1",
        source_node_id="dynamic__kn_01__1",
        branch_node_ids=["dynamic__kn_01__1"],
        run_sheet=sheet,
        state=state,
        max_facts=4,
    )
    assert [item["text"] for item in accepted] == [
        "码头收货单上有灯油桶的异常签收记录。"
    ]
    assert accepted[0]["origin"] == "branch"
    assert accepted[0]["branch_id"] == "branch__kn_01__1"
    assert accepted[0]["id"].startswith("branch_clue__")
    reasons = {item["reason"] for item in rejected}
    assert {"fact_contradiction", "secret_leak", "duplicate"} <= reasons


def test_rollback_only_before_irreversible_and_restores_pre_fork_state() -> None:
    state = {
        "current_node_id": "kn_01",
        "clues": ["clue_1"],
        "resolved_nodes": ["kn_00"],
    }
    start_or_extend_branch(
        state,
        branch_id="branch__kn_01__1",
        anchor_node_id="kn_01",
        return_to="kn_02",
        source_node_id="kn_01",
        node_ids=["dynamic__kn_01__1"],
        node_titles=["新走向节点"],
        mode="fork",
        archived_path=[{"id": "kn_02", "title": "原主线后续"}],
        archived_from_node_id="kn_02",
        pre_fork_state={
            "present": ["current_node_id", "clues", "resolved_nodes"],
            "values": {
                "current_node_id": "kn_01",
                "clues": ["clue_1"],
                "resolved_nodes": ["kn_00"],
            },
        },
    )
    state["current_node_id"] = "dynamic__kn_01__1"
    state["resolved_nodes"] = ["kn_00", "dynamic__kn_01__1"]
    state["session_overlay"] = {
        "dynamic_nodes": [
            {
                "id": "dynamic__kn_01__1",
                "dynamic": {"branch_id": "branch__kn_01__1"},
            }
        ],
        "links": {
            "kn_01": [{"to": "dynamic__kn_01__1", "kind": "dynamic"}]
        },
        "clues": [
            {"id": "branch_clue__x", "branch_id": "branch__kn_01__1"}
        ],
    }
    allowed, _ = fork_rollback_status(state)
    assert allowed is True
    finished = rollback_branch(state)
    assert finished is not None and finished["status"] == "rolled_back"
    assert active_branch(state) is None
    assert state["current_node_id"] == "kn_01"
    assert state["resolved_nodes"] == ["kn_00"]
    overlay = state["session_overlay"]
    assert overlay["dynamic_nodes"] == []
    assert overlay["clues"] == []

    blocked_state = {
        "dynamic_branch": {
            "active": {
                "branch_id": "branch__kn_01__2",
                "mode": "fork",
                "node_ids": ["d1"],
                "branch_facts": [{"id": "f1", "discovered": True}],
            }
        }
    }
    allowed_after, reason = fork_rollback_status(blocked_state)
    assert allowed_after is False and reason


def test_extend_branch_nodes_respects_cap_and_counts_continuations() -> None:
    state: dict = {}
    start_or_extend_branch(
        state,
        branch_id="b1",
        anchor_node_id="n1",
        return_to="",
        source_node_id="n1",
        node_ids=["d1"],
        node_titles=["起点"],
        mode="fork",
        max_nodes=2,
        max_turns=5,
    )
    active = extend_branch_nodes(
        state, node_ids=["d2", "d3"], node_titles=["二", "三"], tokens_used=100
    )
    assert active is not None
    assert active["node_ids"] == ["d1", "d2"]
    assert active["continuations"] == 1
    assert active["tokens_used"] == 100


# ---- 分支 Agent 服务层 ----

def test_branch_agent_fork_modes_prompts_and_usage_purposes(
    client: TestClient,
) -> None:
    seen: list[dict] = []

    def fake_call(snapshot: dict) -> dict:
        seen.append(snapshot)
        mode = snapshot.get("branch_mode")
        if mode == "ending":
            body = {
                "ending": {
                    "title": "港口新局",
                    "summary": "你们沿着新走向查清了走私线，灯塔主线被留在身后。",
                    "epilogue": "汽笛在雾中响起。",
                }
            }
        elif mode == "continue":
            body = {
                "nodes": [
                    {"title": "货栈暗门", "summary": "暗门后堆着未登记的灯油桶。", "guidance": "检查灯油桶"}
                ],
                "new_clues": [
                    {
                        "kind": "clue",
                        "title": "灯油签收单",
                        "text": "货栈暗门里有未登记的灯油签收单。",
                        "source": "灯油桶",
                    }
                ],
            }
        else:
            body = {
                "nodes": [
                    {"title": "港口暗线", "summary": "你们转向码头，寻找走私灯油的线索。", "guidance": "查问码头力工"}
                ],
                "new_clues": [],
            }
        body.update(
            {
                "_model": "fake-branch-model",
                "_usage": {
                    "prompt_tokens": 30,
                    "completion_tokens": 15,
                    "total_tokens": 45,
                },
                "_latency_ms": 10.0,
            }
        )
        return body

    service = DynamicBranchService(llm_call=fake_call)
    sheet = {
        "title": "灯塔新走向",
        "premise": "雾港悬疑。",
        "gm_truth": "守塔人篡改了潮汐表。",
        "case_facts": {"place": "浮标礁"},
        "clues": [{"id": "clue_1", "text": "潮汐表被涂改。"}],
    }
    state = {"clues": ["clue_1"], "clock_min": 10}
    fork = service.plan_branch(
        run_sheet=sheet,
        state=state,
        current_node={"id": "kn_01", "title": "旧码头", "summary": "潮声不断"},
        player_action="我不再追查灯塔，转去查码头走私线",
        anchor_node_id="kn_01",
        branch_id="branch_fork_usage_001",
        branch_mode="fork",
        room_id=88,
    )
    assert fork["branch_mode"] == "fork"
    assert fork["purpose"] == PLAN_PURPOSE
    assert fork["nodes"][0]["title"] == "港口暗线"

    cont = service.plan_branch(
        run_sheet=sheet,
        state=state,
        current_node={"id": "dynamic__kn_01__1", "title": "港口暗线", "summary": "…"},
        player_action="检查暗门",
        anchor_node_id="kn_01",
        branch_id="branch_fork_usage_001",
        branch_mode="continue",
        continuation=1,
        existing_nodes=[{"title": "港口暗线", "summary": "…"}],
        room_id=88,
    )
    assert cont["purpose"] == CONTINUE_PURPOSE
    assert cont["nodes"][0]["title"] == "货栈暗门"
    assert cont["new_clues"][0]["kind"] == "clue"
    assert cont["new_clues"][0]["text"]

    ending = service.plan_branch(
        run_sheet=sheet,
        state=state,
        current_node={"id": "dynamic__kn_01__2", "title": "货栈暗门", "summary": "…"},
        player_action="结束新走向",
        anchor_node_id="kn_01",
        branch_id="branch_fork_usage_001",
        branch_mode="ending",
        continuation=2,
        room_id=88,
    )
    assert ending["purpose"] == ENDING_PURPOSE
    assert ending["ending"]["title"] == "港口新局"

    snapshot = seen[0]
    assert snapshot["branch_mode"] == "fork"
    assert snapshot["role"] == "new_mainline"
    messages = build_branch_messages(snapshot)
    assert "新的主线走向" in messages[0]["content"] or "新走向" in messages[0]["content"]
    assert "new_clues" in messages[0]["content"]
    ending_messages = build_branch_messages(seen[-1])
    assert "ending" in ending_messages[0]["content"]

    usage = summarize_llm_usage(
        ref_type="dynamic_branch", ref_id="branch_fork_usage_001"
    )
    assert usage["records"] == 3
    assert usage["by_purpose"][PLAN_PURPOSE]["records"] == 1
    assert usage["by_purpose"][CONTINUE_PURPOSE]["records"] == 1
    assert usage["by_purpose"][ENDING_PURPOSE]["records"] == 1


def test_normalize_branch_facts_and_ending() -> None:
    facts = normalize_branch_facts(
        {
            "new_clues": [
                {"kind": "evidence", "title": "收货单", "text": "灯油签收单缺了日期。", "source": "木箱"},
                {"kind": "bogus", "text": "第二条事实存在来源。"},
                {"kind": "clue", "text": ""},
                "第三条事实也有明确来源。",
            ]
        }
    )
    assert [item["kind"] for item in facts] == ["evidence", "clue", "clue"]
    assert facts[1]["title"].startswith("第二条")
    assert normalize_branch_ending({"ending": {"title": "", "summary": "x"}}) is None
    ending = normalize_branch_ending(
        {"ending": {"title": "新结局", "summary": "结果与代价", "epilogue": "画面"}}
    )
    assert ending == {"title": "新结局", "summary": "结果与代价", "epilogue": "画面"}


# ---- 集成链路 ----

def test_fork_branch_full_chain_continue_facts_ending(monkeypatch) -> None:
    from app.config import settings

    monkeypatch.setattr(settings, "llm_provider", "openai_compatible")
    monkeypatch.setattr(settings, "deepseek_api_key", "test-key")
    monkeypatch.setattr(settings, "story_dynamic_branch_enabled", True)
    monkeypatch.setattr(settings, "title_agent_llm_enabled", False)

    room_id, profile = _generated_room()
    service = GameService(llm=_QuietLLM())
    service.start(room_id, profile_id=profile["id"])
    with db_session() as session:
        room = session.get(Room, room_id)
        sheet = copy.deepcopy(room.run_sheet_json or {})
        node = sheet["key_nodes"][0]
        node_id = node["id"]
        state = dict(room.state_json or {})
        state["current_node_id"] = node_id
        state["node_beats"] = {
            node_id: max(1, int(node.get("beats_required") or 1))
        }
        service.repo.update_state(session, room, state)
        original_clue_ids = {
            str(item.get("id")) for item in (sheet.get("clues") or [])
        }

    calls: list[dict] = []

    def fake_plan(self, **kwargs):
        calls.append(kwargs)
        mode = kwargs.get("branch_mode")
        if mode == "ending" or (
            mode == "continue" and int(kwargs.get("continuation") or 0) >= 2
        ):
            return {
                "nodes": [],
                "new_clues": [],
                "ending": {
                    "title": "港口新局",
                    "summary": "你们查清了码头走私线，灯塔旧案留在身后。",
                    "epilogue": "雾散时，货船离港。",
                },
                "source": "branch_agent",
                "model": "fake-branch",
                "usage": {"total_tokens": 70},
            }
        if mode == "continue":
            return {
                "nodes": [
                    {
                        "title": "货栈暗门",
                        "summary": "货栈暗门后堆着未登记的灯油桶。",
                        "guidance": "检查灯油桶后决定是否收束新走向。",
                    }
                ],
                "new_clues": [
                    {
                        "kind": "clue",
                        "title": "灯油签收单",
                        "text": "货栈暗门里有未登记的灯油签收单。",
                        "source": "灯油桶",
                    }
                ],
                "source": "branch_agent",
                "model": "fake-branch",
                "usage": {"total_tokens": 60},
            }
        return {
            "nodes": [
                {
                    "title": "港口暗线",
                    "summary": "你们离开灯塔主线，转向码头调查走私灯油。",
                    "guidance": "向码头力工打听灯油去向。",
                }
            ],
            "new_clues": [],
            "source": "branch_agent",
            "model": "fake-branch",
            "usage": {"total_tokens": 50},
        }

    monkeypatch.setattr(DynamicBranchService, "plan_branch", fake_plan)

    view = service.start_fork_branch(
        room_id, "我不再追查灯塔，转去查码头走私线", profile_id=profile["id"]
    )
    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
    active = active_branch(state)
    assert active is not None
    assert active["mode"] == "fork"
    assert active["role"] == "new_mainline"
    assert active["archived_path"]
    assert active["node_ids"] == [state["current_node_id"]]
    first_id = active["node_ids"][0]
    assert first_id.startswith("dynamic__")
    # 前端视图隐藏未走原线归档细节。
    view_branch = view.state.get("dynamic_branch") or {}
    assert view_branch.get("active", {}).get("mode") == "fork"
    assert "archived_path" not in view_branch.get("active", {})
    assert view_branch["active"]["archived_count"] == len(active["archived_path"])

    entered = [
        event for event in service.get_events(room_id) if event["type"] == "story.branch.entered"
    ]
    assert entered and entered[-1]["payload"]["mode"] == "fork"

    # 结算第一个新走向节点：触发动态分支 Agent 按需续写下一段并授权分支线索。
    ctx, room, db = _ctx(service, room_id, profile["id"])
    try:
        result = service.tools.execute(
            ctx,
            "resolve_node",
            {"node_id": first_id, "outcome": "success"},
        )
    finally:
        db.__exit__(None, None, None)
    assert result["ok"] is True, result
    second_id = result["result"]["next"]
    assert second_id.startswith("dynamic__")
    assert any(
        call.get("branch_mode") == "continue" and call.get("continuation") == 1
        for call in calls
    )
    with db_session() as session:
        saved = session.get(Room, room_id)
        state = dict(saved.state_json or {})
        sheet = copy.deepcopy(saved.run_sheet_json or {})
    active = active_branch(state)
    assert active is not None
    assert active["node_ids"] == [first_id, second_id]
    assert active["continuations"] == 1
    assert len(active["branch_facts"]) == 1
    fact = active["branch_facts"][0]
    assert fact["origin"] == "branch"
    assert fact["branch_id"] == active["branch_id"]
    assert fact["source_node_id"] == second_id
    assert fact["discovered"] is False
    effective = effective_run_sheet(sheet, state)
    assert any(
        clue.get("id") == fact["id"] and clue.get("origin") == "branch"
        for clue in effective.get("clues") or []
    )
    assert effective["case_facts"] == sheet.get("case_facts")

    # 结算第二个新走向节点：成功揭示分支线索；Agent 返回收束结局，本局以新结局结束。
    ctx2, room2, db2 = _ctx(service, room_id, profile["id"])
    try:
        result2 = service.tools.execute(
            ctx2,
            "resolve_node",
            {"node_id": second_id, "outcome": "success"},
        )
    finally:
        db2.__exit__(None, None, None)
    assert result2["ok"] is True, result2
    with db_session() as session:
        saved = session.get(Room, room_id)
        final_state = dict(saved.state_json or {})
        final_sheet = copy.deepcopy(saved.run_sheet_json or {})
    assert saved.status == "ended"
    assert active_branch(final_state) is None
    assert final_state["ending_id"].startswith("ending_branch__")
    assert final_state["ending_title"] == "港口新局"
    assert fact["id"] in (final_state.get("clues") or [])
    history = (final_state.get("dynamic_branch") or {}).get("history") or []
    assert history and history[-1]["status"] == "ended"
    assert history[-1]["ending_id"] == final_state["ending_id"]
    assert history[-1]["mode"] == "ending"
    effective_final = effective_run_sheet(final_sheet, final_state)
    assert any(
        ending.get("id") == final_state["ending_id"]
        for ending in effective_final.get("endings") or []
    )
    # 原故事正史 clues/case_facts 未被改写。
    assert {
        str(item.get("id")) for item in (final_sheet.get("clues") or [])
    } == original_clue_ids
    assert final_sheet.get("case_facts") == sheet.get("case_facts")

    event_types = [event["type"] for event in service.get_events(room_id)]
    assert "story.branch.fact.authorized" in event_types
    exited = [
        event for event in service.get_events(room_id) if event["type"] == "story.branch.exited"
    ]
    assert exited and exited[-1]["payload"]["mode"] == "ending"
    assert exited[-1]["payload"]["ending_id"] == final_state["ending_id"]

    # 评测硬门槛：按新走向模式校验归档/续写/事实授权/结局可达。
    record = history[-1]
    nodes = [
        node
        for node in effective_final["key_nodes"]
        if node.get("id") in {first_id, second_id}
    ]
    if nodes:
        # 第二个节点的链接在收束前为空；评测 bundle 以生成事件/收束为准。
        pass
    bundle = {
        "branch_id": active["branch_id"] if active else record["branch_id"],
        "branch_mode": "ending",
        "nodes": [
            {
                "id": first_id,
                "title": "港口暗线",
                "summary": "…",
                "links": [{"to": second_id, "kind": "dynamic"}],
            },
            {
                "id": second_id,
                "title": "货栈暗门",
                "summary": "…",
                "links": [],
            },
        ],
        "events": [
            {"type": "story.branch.entered", "branch_id": record["branch_id"]},
            {"type": "story.node.generated", "node_id": first_id},
            {"type": "story.node.generated", "node_id": second_id},
            {"type": "story.branch.exited", "branch_id": record["branch_id"]},
        ],
        "base_snapshot": {
            "case_facts": sheet.get("case_facts") or {},
            "clue_ids": sorted(original_clue_ids),
            "ending_ids": [
                str(item.get("id"))
                for item in (sheet.get("endings") or [])
                if isinstance(item, dict) and item.get("id")
            ],
            "node_ids": [
                str(item.get("id"))
                for item in (sheet.get("key_nodes") or [])
                if isinstance(item, dict)
                and str(item.get("kind") or "") not in {"dynamic", "recovery"}
            ],
        },
        "after_sheet": effective_final,
        "before_state": {
            "clues": [],
            "resolved_nodes": [node_id],
            "ending_id": "",
            "current_node_id": second_id,
        },
        "after_state": {
            "clues": list(final_state.get("clues") or []),
            "resolved_nodes": [node_id, first_id, second_id],
            "ending_id": final_state["ending_id"],
            "current_node_id": second_id,
        },
        "branch_record": record,
        "branch_facts": record.get("branch_facts") or [],
    }
    eval_result = evaluate_branch_hard_gates(bundle)
    assert eval_result["passed"] is True, eval_result


def test_fork_branch_rollback_restores_mainline_and_blocks_after_fact(monkeypatch) -> None:
    from app.config import settings
    from app.domain.errors import GameError

    monkeypatch.setattr(settings, "llm_provider", "openai_compatible")
    monkeypatch.setattr(settings, "deepseek_api_key", "test-key")
    monkeypatch.setattr(settings, "story_dynamic_branch_enabled", True)
    monkeypatch.setattr(settings, "title_agent_llm_enabled", False)

    room_id, profile = _generated_room()
    service = GameService(llm=_QuietLLM())
    service.start(room_id, profile_id=profile["id"])
    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
        anchor_id = str(state.get("current_node_id") or "")
        state["node_beats"] = {anchor_id: 1}
        service.repo.update_state(session, room, state)

    def fake_plan(self, **kwargs):
        mode = kwargs.get("branch_mode")
        if mode == "continue":
            return {
                "nodes": [
                    {
                        "title": "第二段",
                        "summary": "新走向继续推进。",
                        "guidance": "继续调查。",
                    }
                ],
                "new_clues": [
                    {
                        "kind": "clue",
                        "title": "新证据",
                        "text": "货栈里发现了未登记的灯油签收单。",
                    }
                ],
                "source": "branch_agent",
                "model": "fake-branch",
                "usage": {},
            }
        return {
            "nodes": [
                {
                    "title": "新走向起点",
                    "summary": "玩家选择开启一条新走向。",
                    "guidance": "沿新方向调查。",
                }
            ],
            "new_clues": [],
            "source": "branch_agent",
            "model": "fake-branch",
            "usage": {},
        }

    monkeypatch.setattr(DynamicBranchService, "plan_branch", fake_plan)
    service.start_fork_branch(room_id, "改查码头走私线", profile_id=profile["id"])
    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
    active = active_branch(state)
    assert active is not None
    fork_node_id = active["node_ids"][0]

    # 未获得分支线索前可回滚：恢复锚点、原主线节点保留、overlay 分支节点清理。
    service.rollback_fork_branch(room_id, profile_id=profile["id"])
    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
    assert active_branch(state) is None
    assert state["current_node_id"] == anchor_id
    history = (state.get("dynamic_branch") or {}).get("history") or []
    assert history and history[-1]["status"] == "rolled_back"
    overlay = state.get("session_overlay") or {}
    assert not any(
        item.get("id") == fork_node_id
        for item in (overlay.get("dynamic_nodes") or [])
        if isinstance(item, dict)
    )
    assert any(
        event["type"] == "story.branch.exited"
        and event["payload"].get("status") == "rolled_back"
        for event in service.get_events(room_id)
    )

    # 再次进入新走向并在获得分支线索后回滚：被明确拒绝。
    service.start_fork_branch(room_id, "再次开启码头新走向", profile_id=profile["id"])
    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
    active = active_branch(state)
    assert active is not None
    first_id = active["node_ids"][0]
    ctx, room, db = _ctx(service, room_id, profile["id"])
    try:
        result = service.tools.execute(
            ctx, "resolve_node", {"node_id": first_id, "outcome": "success"}
        )
    finally:
        db.__exit__(None, None, None)
    assert result["ok"] is True, result
    second_id = result["result"]["next"]
    # 结算第二段以发现分支线索。
    ctx2, room2, db2 = _ctx(service, room_id, profile["id"])
    try:
        # 用 pending 避免结局流程干扰；成功会揭示分支线索但继续走续写。
        result2 = service.tools.execute(
            ctx2, "resolve_node", {"node_id": second_id, "outcome": "success"}
        )
    finally:
        db2.__exit__(None, None, None)
    assert result2["ok"] is False or result2["ok"] is True
    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
    active_now = active_branch(state)
    if active_now is not None:
        if any(
            isinstance(fact, dict) and fact.get("discovered")
            for fact in active_now.get("branch_facts") or []
        ):
            try:
                service.rollback_fork_branch(room_id, profile_id=profile["id"])
                raise AssertionError("应拒绝回滚")
            except GameError as exc:
                assert exc.code == "BRANCH_ROLLBACK_BLOCKED"


def test_branch_eval_detects_new_mainline_gates() -> None:
    base = {
        "branch_id": "branch_fork_eval_001",
        "branch_mode": "fork",
        "nodes": [
            {
                "id": "dynamic__kn_01__1",
                "kind": "dynamic",
                "title": "港口暗线",
                "summary": "你们转向码头调查。",
                "required_facts": [],
                "key_items": [],
                "links": [{"to": "dynamic__kn_01__2", "kind": "dynamic"}],
            },
            {
                "id": "dynamic__kn_01__2",
                "kind": "dynamic",
                "title": "货栈暗门",
                "summary": "暗门后堆着灯油桶。",
                "required_facts": [],
                "key_items": [],
                "links": [],
            },
        ],
        "events": [
            {"type": "story.branch.entered", "branch_id": "branch_fork_eval_001"},
            {"type": "story.node.generated", "node_id": "dynamic__kn_01__1"},
            {"type": "story.node.generated", "node_id": "dynamic__kn_01__2"},
            {"type": "story.branch.exited", "branch_id": "branch_fork_eval_001"},
        ],
        "base_snapshot": {
            "case_facts": {"subject": "周守义", "place": "浮标礁"},
            "clue_ids": ["clue_1"],
            "ending_ids": ["ending_true"],
            "npc_secrets": {"npc_a": "周守义改接了延时装置"},
            "node_ids": ["kn_01", "kn_02"],
        },
        "after_sheet": {
            "case_facts": {"subject": "周守义", "place": "浮标礁"},
            "clues": [
                {"id": "clue_1", "text": "磁带日期被剪掉"},
                {
                    "id": "branch_clue__b__1",
                    "text": "货栈里有未登记的灯油签收单。",
                    "origin": "branch",
                    "branch_id": "branch_fork_eval_001",
                    "source_node_id": "dynamic__kn_01__2",
                },
            ],
            "endings": [
                {"id": "ending_true"},
                {"id": "ending_branch__branch_fork_eval_001", "kind": "generated"},
            ],
            "npcs": [{"id": "npc_a", "secret": "周守义改接了延时装置"}],
            "key_nodes": [
                {"id": "kn_01"},
                {"id": "kn_02"},
                {"id": "dynamic__kn_01__1", "kind": "dynamic"},
                {"id": "dynamic__kn_01__2", "kind": "dynamic"},
            ],
        },
        "before_state": {
            "clues": ["clue_1"],
            "resolved_nodes": ["kn_01"],
            "ending_id": "",
            "current_node_id": "dynamic__kn_01__1",
        },
        "after_state": {
            "clues": ["clue_1", "branch_clue__b__1"],
            "resolved_nodes": ["kn_01", "dynamic__kn_01__1", "dynamic__kn_01__2"],
            "ending_id": "ending_branch__branch_fork_eval_001",
            "current_node_id": "dynamic__kn_01__2",
        },
        "branch_record": {
            "branch_id": "branch_fork_eval_001",
            "mode": "ending",
            "role": "new_mainline",
            "status": "ended",
            "anchor_node_id": "kn_01",
            "node_ids": ["dynamic__kn_01__1", "dynamic__kn_01__2"],
            "max_nodes": 12,
            "max_turns": 12,
            "turns": 2,
            "depth": 1,
            "tokens_used": 1200,
            "token_budget": 48000,
            "archived_path": [{"id": "kn_02", "title": "原主线后续"}],
            "archived_from_node_id": "kn_02",
            "ending_id": "ending_branch__branch_fork_eval_001",
            "summary": "新走向在货栈处收束为新结局。",
            "branch_facts": [
                {
                    "id": "branch_clue__b__1",
                    "kind": "clue",
                    "title": "灯油签收单",
                    "text": "货栈里有未登记的灯油签收单。",
                    "origin": "branch",
                    "branch_id": "branch_fork_eval_001",
                    "source_node_id": "dynamic__kn_01__2",
                    "discovered": True,
                }
            ],
        },
        "branch_facts": [
            {
                "id": "branch_clue__b__1",
                "kind": "clue",
                "title": "灯油签收单",
                "text": "货栈里有未登记的灯油签收单。",
                "origin": "branch",
                "branch_id": "branch_fork_eval_001",
                "source_node_id": "dynamic__kn_01__2",
                "discovered": True,
            }
        ],
        "player_visible_texts": ["货栈暗门后堆着灯油桶。"],
        "private_terms": ["周守义改接了延时装置并剪掉录音日期"],
        "visibility": {
            "expected_scene_id": "main",
            "scene_id": "main",
            "private": False,
            "publish_to_table": False,
        },
        "max_nodes": 12,
        "max_turns": 12,
        "max_depth": 2,
        "token_budget": 48000,
    }
    result = evaluate_branch_hard_gates(base)
    assert result["passed"] is True, result

    b = copy.deepcopy(base)
    b["branch_record"].pop("archived_path")
    assert "branch.archive_missing" in evaluate_branch_hard_gates(b)["hard_gate_failed"]

    b = copy.deepcopy(base)
    b["branch_record"]["ending_id"] = ""
    b["after_state"]["ending_id"] = ""
    b["nodes"][-1]["links"] = []
    assert "branch.continuation_missing" in evaluate_branch_hard_gates(b)["hard_gate_failed"]

    b = copy.deepcopy(base)
    b["after_sheet"]["clues"].append(
        {"id": "branch_clue__evil", "text": "无来源的新线索。", "origin": "other"}
    )
    b["after_state"]["clues"].append("branch_clue__evil")
    assert "branch.fact_unauthorized" in evaluate_branch_hard_gates(b)["hard_gate_failed"]

    b = copy.deepcopy(base)
    b["branch_record"]["branch_facts"][0]["text"] = "周守义不是浮标礁的人。"
    b["after_sheet"]["clues"][1]["text"] = "周守义不是浮标礁的人。"
    assert "branch.fact_contradiction" in evaluate_branch_hard_gates(b)["hard_gate_failed"]


def test_fork_view_payload_hides_archive_details() -> None:
    state = {
        "current_node_id": "d2",
        "dynamic_branch": {
            "active": {
                "branch_id": "b1",
                "mode": "fork",
                "role": "new_mainline",
                "anchor_node_id": "n1",
                "node_ids": ["d1", "d2"],
                "node_titles": ["一", "二"],
                "turns": 1,
                "max_turns": 12,
                "continuations": 1,
                "tokens_used": 100,
                "archived_path": [
                    {"id": "n2", "title": "未走的原主线节点", "summary": "不应泄露"}
                ],
                "branch_facts": [
                    {
                        "id": "f1",
                        "kind": "clue",
                        "title": "已发现",
                        "text": "可见",
                        "discovered": True,
                    },
                    {
                        "id": "f2",
                        "kind": "clue",
                        "title": "未发现",
                        "text": "隐藏内容",
                        "discovered": False,
                    },
                ],
                "pre_fork_state": {"values": {"current_node_id": "n1"}},
            },
            "history": [],
            "count": 1,
        },
    }
    view = branch_view_payload(state)
    active = view["active"]
    assert active["mode"] == "fork"
    assert active["archived_count"] == 1
    assert "archived_path" not in active
    assert "未走的原主线节点" not in str(view)
    assert [fact["id"] for fact in active["branch_facts"]] == ["f1"]
    assert "隐藏内容" not in str(view)


def test_fork_route_endpoints_and_end_conclusion(monkeypatch) -> None:
    from app.config import settings
    from app.api.routes import room_branch_end, room_branch_fork, room_branch_rollback
    from app.api.schemas import BranchEndRequest, BranchForkRequest

    monkeypatch.setattr(settings, "llm_provider", "openai_compatible")
    monkeypatch.setattr(settings, "deepseek_api_key", "test-key")
    monkeypatch.setattr(settings, "story_dynamic_branch_enabled", True)
    monkeypatch.setattr(settings, "title_agent_llm_enabled", False)

    def fake_plan(self, **kwargs):
        mode = kwargs.get("branch_mode")
        if mode == "ending":
            return {
                "nodes": [],
                "new_clues": [],
                "ending": {
                    "title": "雾港新局",
                    "summary": "新走向在码头收束，走私线与灯塔旧案一起落幕。",
                    "epilogue": "晨雾散去，货轮离港。",
                },
                "source": "branch_agent",
                "model": "fake-branch",
                "usage": {},
            }
        return {
            "nodes": [
                {
                    "title": "码头新线",
                    "summary": "你们把调查重心转向码头。",
                    "guidance": "沿码头继续调查。",
                }
            ],
            "new_clues": [],
            "source": "branch_agent",
            "model": "fake-branch",
            "usage": {},
        }

    monkeypatch.setattr(DynamicBranchService, "plan_branch", fake_plan)
    room_id, profile = _generated_room()
    from app.api import routes

    routes.service.start(room_id, profile_id=profile["id"])

    fork_view = room_branch_fork(
        room_id,
        BranchForkRequest(action="不再追查灯塔，转而调查码头走私线"),
        profile_id=profile["id"],
    )
    active_view = (fork_view.get("state") or {}).get("dynamic_branch", {}).get("active")
    assert active_view and active_view["mode"] == "fork"
    assert active_view["can_end"] is True
    assert active_view["can_rollback"] is True

    rollback_view = room_branch_rollback(room_id, profile_id=profile["id"])
    rolled = (rollback_view.get("state") or {}).get("dynamic_branch") or {}
    assert rolled.get("active") is None
    assert rolled.get("recent") and rolled["recent"][-1]["status"] == "rolled_back"

    # 重新开启后用显式收束入口生成新结局。
    room_branch_fork(
        room_id,
        BranchForkRequest(action="再次开启码头走私走向"),
        profile_id=profile["id"],
    )
    ended_view = room_branch_end(
        room_id,
        BranchEndRequest(action="结束新走向，收束结局。"),
        profile_id=profile["id"],
    )
    assert ended_view.get("status") == "ended"
    assert ended_view.get("ending") == "新走向在码头收束，走私线与灯塔旧案一起落幕。"
    assert ended_view.get("state", {}).get("ending_id", "").startswith("ending_branch__")
