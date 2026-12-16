"""四本台账：人物 / 事实 / 世界观 / 伏笔 + 一致性审计回归。"""

from __future__ import annotations

import json

from app.application.diagnosis_service import diagnose_snapshots
from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.domain.story_ledgers import audit_story_ledgers, build_story_ledgers
from app.infrastructure.db.session import db_session


def _sample_inputs() -> dict:
    run_sheet = {
        "clues": [
            {
                "id": "clue_01",
                "text": "门厅的湿脚印从大门延伸到塔楼，没有回程。",
                "node_id": "kn_01",
                "tier": "core",
                "source_group": "physical",
            },
            {
                "id": "clue_02",
                "text": "镜厅里只有一面镜子没有翻过去，镜中的威廉慢半拍。",
                "node_id": "kn_02",
                "tier": "core",
                "source_group": "observation",
            },
        ],
        "conclusions": [
            {
                "id": "concl_test",
                "text": "威廉夜里被驱使。",
            }
        ],
        "key_nodes": [
            {
                "id": "kn_01",
                "title": "门厅里的湿脚印",
                "scene_id": "hall",
                "required_facts": ["门厅的湿脚印从大门延伸到塔楼，没有回程。"],
            },
            {
                "id": "kn_02",
                "title": "镜厅",
                "scene_id": "mirror_gallery",
                "required_facts": ["镜厅里只有一面镜子没有翻过去，镜中的威廉慢半拍。"],
            },
        ],
        "hook_events": [
            {"id": "hook_a", "field": "important_person", "node_id": "kn_01"},
            {"id": "hook_b", "field": "precious_item", "node_id": "kn_02"},
        ],
        "world_events": [
            {"id": "we_1", "at_min": 10, "text": "雨势骤然变大，门厅的水痕开始重新泛光。"},
            {"id": "we_2", "at_min": 20, "text": "钟楼敲过十一下，脚步声忽然停了。"},
        ],
    }
    state = {
        "current_node_id": "kn_01",
        "resolved_nodes": ["kn_01"],
        "clues": ["clue_01"],
        "clue_participants": {"clue_01": [10]},
        "conclusions": {
            "concl_test": {"status": "inferred", "evidence": ["clue_01"]}
        },
        "world_events_fired": ["we_1"],
        "world_changes": [
            {"kind": "door", "zone_id": "hall", "description": "门被推开了。", "turn_id": "t1"}
        ],
        "visible_zones": ["hall"],
        "hook_events_fired": ["hook_a"],
        "hook_resolutions": {"hook_a": {"status": "rescued"}},
        "hook_pending": [
            {
                "id": "hook_a:followup",
                "event_id": "hook_a",
                "field": "important_person",
                "due_turn": 5,
                "due_world_clock_min": None,
            }
        ],
        "turn_count": 6,
    }
    return {
        "run_sheet": run_sheet,
        "state": state,
        "discovered_clues": [run_sheet["clues"][0]],
        "hook_events": [
            {
                "id": "hook_a",
                "field": "important_person",
                "value": "艾达",
                "status": "rescued",
                "resolved": "rescued",
                "text": "录音里出现艾达的名字。",
            }
        ],
        "node_ids": ["kn_01", "kn_02"],
        "resolved": ["kn_01"],
        "members": [
            {
                "profile_id": 10,
                "member_id": 1,
                "name": "威廉·哈珀",
                "occupation": "侦探",
                "is_ai": False,
                "conditions": [],
                "items": ["怀表"],
            },
            {
                "profile_id": 11,
                "member_id": 2,
                "name": "艾达·莫罗",
                "occupation": "医生",
                "is_ai": True,
                "conditions": [],
                "items": ["镇静剂"],
            },
        ],
        "npcs": [
            {
                "id": "mrs_vale",
                "name": "维尔太太",
                "role": "管家",
                "goal": "让弟弟回来",
                "attitude": "回避",
                "trust": 1,
                "secret": "她每晚开塔楼的门。",
            }
        ],
        "scene_json": {
            "zones": [
                {"id": "gate", "name": "堡门", "kind": "town", "visible": True},
                {"id": "hall", "name": "门厅", "kind": "event", "visible": False},
                {"id": "mirror_gallery", "name": "镜厅", "kind": "event", "visible": False},
            ]
        },
        "worldbook": [{"id": "wb_1", "text": "塔楼门的钥匙由维尔太太保管。"}],
    }


def test_build_story_ledgers_separates_confirmed_planned_and_known() -> None:
    inputs = _sample_inputs()
    ledgers = build_story_ledgers(**inputs)
    facts = ledgers["facts"]
    confirmed = {item["id"]: item for item in facts["confirmed"]}
    assert "clue_01" in confirmed
    assert "clue_02" not in confirmed
    assert confirmed["clue_01"]["status"] == "confirmed"
    assert confirmed["clue_01"]["known_by"] == ["威廉·哈珀"]
    planned = facts["planned"]
    planned_ids = {item["id"] for item in planned}
    assert "planned:clue_02" in planned_ids
    assert "planned:kn_02:fact:0" in planned_ids
    assert "planned:we_2" in planned_ids
    # planned 只带元数据，不泄露未发现线索/未来事实/未触发事件的原文。
    planned_json = json.dumps(planned, ensure_ascii=False)
    assert "镜中的威廉慢半拍" not in planned_json
    assert "钟楼敲过十一下" not in planned_json
    assert all(item.get("text_visible") is False for item in planned)

    characters = ledgers["characters"]
    by_name = {item["name"]: item for item in characters["members"]}
    assert "clue_01" in by_name["威廉·哈珀"]["known_fact_ids"]
    assert "clue_01" not in by_name["艾达·莫罗"]["known_fact_ids"]
    assert characters["npcs"][0]["has_secret"] is True
    assert "secret" not in characters["npcs"][0]

    world = ledgers["world"]
    zone_ids = {item["id"] for item in world["locations"]}
    assert "hall" in zone_ids
    assert "mirror_gallery" not in zone_ids
    events = {item["id"]: item for item in world["world_events"]}
    assert events["we_1"]["status"] == "confirmed"
    assert events["we_1"]["text"]
    assert events["we_2"]["status"] == "planned"
    assert events["we_2"]["text"] == ""

    foreshadowing = ledgers["foreshadowing"]
    assert foreshadowing["summary"]["clues_paid_off"] == 1
    assert foreshadowing["summary"]["clues_open"] == 1
    hook_a = next(item for item in foreshadowing["items"] if item["id"] == "hook_a")
    hook_b = next(item for item in foreshadowing["items"] if item["id"] == "hook_b")
    assert hook_a["status"] == "paid_off"
    assert hook_b["status"] == "planned"
    assert foreshadowing["pending_followups"][0]["status"] == "planned"
    assert ledgers["knowledge"]["public_facts"]


def test_audit_story_ledgers_detects_planned_as_fact_and_leaks() -> None:
    inputs = _sample_inputs()
    ledgers = build_story_ledgers(**inputs)
    narrative = (
        "镜厅里只有一面镜子没有翻过去，镜中的威廉慢半拍。"
        "门厅的湿脚印从大门延伸到塔楼，没有回程。"
        "钟楼敲过十一下，脚步声忽然停了。"
    )
    issues = audit_story_ledgers(
        ledgers,
        run_sheet=inputs["run_sheet"],
        state=inputs["state"],
        narrative=narrative,
        viewer_profile_id=11,
        ending=False,
    )
    codes = {item["code"] for item in issues}
    assert "ledger.planned_as_fact" in codes
    assert "ledger.future_clue_leak" in codes
    assert "ledger.planned_world_event_used" in codes
    assert "ledger.fact_not_known_by_viewer" in codes
    # 结局阶段不做“未来事实泄露”判定。
    ending_issues = audit_story_ledgers(
        ledgers,
        run_sheet=inputs["run_sheet"],
        state=inputs["state"],
        narrative=narrative,
        viewer_profile_id=11,
        ending=True,
    )
    ending_codes = {item["code"] for item in ending_issues}
    assert "ledger.planned_as_fact" not in ending_codes
    assert "ledger.future_clue_leak" not in ending_codes


def test_audit_story_ledgers_detects_foreshadowing_anomalies() -> None:
    inputs = _sample_inputs()
    state = dict(inputs["state"])
    state["hook_resolutions"] = {
        "missing_hook": {"status": "rescued"},
        "hook_b": {"status": "protected"},
    }
    state["turn_count"] = 10
    inputs["state"] = state
    ledgers = build_story_ledgers(**inputs)
    issues = audit_story_ledgers(
        ledgers, run_sheet=inputs["run_sheet"], state=state
    )
    codes = {item["code"] for item in issues}
    assert "foreshadowing.orphan_resolution" in codes
    assert "foreshadowing.unplanted_payoff" in codes
    assert "foreshadowing.overdue" in codes
    # 证据缺失结论：直接构造一个坏结论确认审计仍能发现。
    bad_ledgers = json.loads(json.dumps(ledgers))
    next(
        item
        for item in bad_ledgers["facts"]["confirmed"]
        if item["kind"] == "conclusion"
    )["source"]["evidence"] = ["clue_02"]
    bad_issues = audit_story_ledgers(
        bad_ledgers, run_sheet=inputs["run_sheet"], state=state
    )
    assert any(
        item["code"] == "foreshadowing.unplanted_evidence"
        for item in bad_issues
    )
    # confirmed 与 planned 同 id：状态冲突。
    conflict_ledgers = json.loads(json.dumps(ledgers))
    conflict_ledgers["facts"]["planned"].append(
        {"id": "clue_01", "kind": "planned_clue", "status": "planned"}
    )
    conflict_issues = audit_story_ledgers(
        conflict_ledgers, run_sheet=inputs["run_sheet"], state=state
    )
    assert any(
        item["code"] == "ledger.fact_status_conflict"
        for item in conflict_issues
    )


def _sleeper_room() -> tuple[int, dict]:
    profile = next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "coc"
    )
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="coc7e",
            content_pack_id="core_coc7e",
            module_id="the_sleepless_castle",
            character={"source": "pregen", "id": "william_harper"},
        )
    )
    return room_id, profile


def test_context_exposes_four_ledgers_without_leaking_secrets() -> None:
    room_id, profile = _sleeper_room()
    service = GameService()
    with db_session() as session:
        room = service.repo.get_room(session, room_id)
        member = service.repo.get_member_by_profile(session, room_id, profile["id"])
        rc = service.repo.get_room_character_for_member(session, room.id, member.id)
        ruleset, pack = service._resolve_room_ruleset(session, room)
        ctx = service.context_service.build(
            session,
            room,
            "action",
            "我看看门厅的湿脚印",
            ruleset=ruleset,
            pack=pack,
            phase="plan",
            actor_character=rc,
            viewer_profile_id=profile["id"],
        )
    assert ctx["character_ledger"]["members"]
    assert ctx["fact_ledger"]["confirmed"] == []
    planned_json = json.dumps(ctx["fact_ledger"]["planned"], ensure_ascii=False)
    assert "镜厅" not in planned_json  # planned 不包括原文
    assert ctx["world_ledger"]["locations"]
    assert ctx["foreshadowing_ledger"]["summary"]["clues_open"] >= 1
    ledger_json = json.dumps(
        {
            "character": ctx["character_ledger"],
            "fact": ctx["fact_ledger"],
            "world": ctx["world_ledger"],
            "foreshadowing": ctx["foreshadowing_ledger"],
        },
        ensure_ascii=False,
    )
    module = json.loads(
        (
            __import__("pathlib").Path(
                "app/content/packs/core_coc7e/modules/the_sleepless_castle.json"
            )
        ).read_text(encoding="utf-8")
    )
    assert "她每晚用自己保管的钥匙打开塔楼的门" not in ledger_json
    assert module["gm_truth"][:20] not in ledger_json


def test_snapshot_contains_ledger_summary_and_audit() -> None:
    room_id, profile = _sleeper_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    service.act(
        room_id,
        "我观察门厅地毯上的湿脚印，看看有没有回程。",
        profile_id=profile["id"],
    )
    snapshots = service.list_turn_snapshots(room_id, profile["id"])
    action = next(
        item for item in snapshots if item["payload"].get("entry_kind") == "action"
    )
    payload = action["payload"]
    assert payload["ledger_summary"]["characters"] >= 1
    assert "facts_confirmed" in payload["ledger_summary"]
    assert isinstance(payload["ledger_audit"], list)


def test_diagnosis_reports_ledger_audit_codes() -> None:
    payloads = [
        {
            "payload": {
                "turn_id": "t1",
                "entry_kind": "action",
                "intent_label": "investigate",
                "routing_decision": {"source": "no_resolution"},
                "ledger_audit": [
                    {
                        "code": "foreshadowing.overdue",
                        "severity": "warning",
                        "detail": "到期未结算",
                    }
                ],
            }
        }
    ]
    report = diagnose_snapshots(payloads, room_id=1, ruleset_mode="coc")
    assert any(
        finding["code"] == "foreshadowing.overdue"
        for finding in report["findings"]
    )
    assert report["metrics"]["ledger_audit_codes"] == {
        "foreshadowing.overdue": 1
    }


def test_foreshadowing_lifecycle_reinforced_and_metrics() -> None:
    inputs = _sample_inputs()
    state = dict(inputs["state"])
    state["hook_events_fired"] = ["hook_a", "hook_b"]
    state["hook_followups_fired"] = ["hook_a:followup"]
    state["hook_resolutions"] = {}
    state["hook_status"] = {"hook_b": "escalated"}
    state["hook_pending"] = [
        {
            "id": "hook_b:followup",
            "event_id": "hook_b",
            "field": "precious_item",
            "due_turn": 5,
            "due_world_clock_min": None,
        }
    ]
    inputs["state"] = state
    ledgers = build_story_ledgers(**inputs)
    foreshadowing = ledgers["foreshadowing"]
    items = {item["id"]: item for item in foreshadowing["items"]}
    assert items["hook_a"]["status"] == "reinforced"
    assert items["hook_b"]["status"] == "reinforced"
    metrics = foreshadowing["metrics"]
    assert metrics["hooks_total"] == 2
    assert metrics["hooks_reinforced"] == 2
    assert metrics["foreshadowing_payoff_rate"] == 0.0
    assert metrics["premature_payoff_count"] == 0
    assert metrics["overdue_open_count"] == 1
