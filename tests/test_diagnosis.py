from app.application.diagnosis_service import diagnose_snapshots
from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.config import settings


def _profile() -> dict:
    return next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "custom"
    )


def _room() -> tuple[int, dict]:
    profile = _profile()
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            module_id="lighthouse_30",
            character={"source": "pregen", "id": "reporter"},
        )
    )
    return room_id, profile


def test_hint_strategy_is_archived_and_escalates(monkeypatch) -> None:
    monkeypatch.setattr(settings, "hint_idle_seconds", 0)
    monkeypatch.setattr(settings, "hint_turns", 1)
    room_id, profile = _room()
    service = GameService()
    service.start(room_id)

    for text in (
        "我向守塔人打听他在哪",
        "我在原地等待",
        "我仔细观察四周",
        "我思考下一步",
    ):
        service.act(room_id, text, profile_id=profile["id"])

    snapshots = service.list_turn_snapshots(room_id, profile["id"])
    actions = [
        item["payload"]
        for item in snapshots
        if item["payload"].get("entry_kind") == "action"
    ]
    assert [item["guide_strategy"] for item in actions] == [
        "standard",
        "story",
        "spotlight",
        "escalate",
    ]
    assert [item["guide_attempt_count"] for item in actions] == [1, 2, 3, 4]
    assert actions[-1]["extra"]["guide"]["exhausted"] is True

    events = service.get_events(room_id)
    hints = [event for event in events if event["type"] == "hint.offered"]
    exhausted = [event for event in events if event["type"] == "guide.exhausted"]
    assert len(hints) == 4
    assert hints[0]["payload"]["guide_strategy"] == "standard"
    assert hints[-1]["payload"]["guide_strategy"] == "escalate"
    # 同一节点只在首次达到阈值时告警。
    assert len(exhausted) == 1


def test_room_diagnosis_reports_routing_and_guide_loops(monkeypatch) -> None:
    monkeypatch.setattr(settings, "hint_idle_seconds", 0)
    monkeypatch.setattr(settings, "hint_turns", 1)
    room_id, profile = _room()
    service = GameService()
    service.start(room_id)
    for text in ("我向守塔人打听他在哪", "我在原地等待", "我仔细观察四周"):
        service.act(room_id, text, profile_id=profile["id"])

    report = service.diagnose_room(room_id, profile["id"])
    assert report["generated_from"] == "turn_snapshot"
    assert report["snapshot_count"] >= 4
    assert report["status"] in {"attention", "critical"}
    codes = {finding["code"] for finding in report["findings"]}
    assert "routing.no_resolution" in codes
    assert "guide.loop" in codes
    assert report["metrics"]["max_guide_attempt"] >= 3
    assert report["metrics"]["entry_kinds"]["action"] == 3


def test_diagnose_snapshots_detects_fallback_and_graph_issues() -> None:
    snapshots = [
        {
            "payload": {
                "turn_id": "t1",
                "entry_kind": "action",
                "intent_label": "investigate",
                "routing_decision": {"source": "no_resolution"},
                "rag_recalled_items": [],
                "tool_calls": [{"tool": "check", "ok": False, "error": "非法参数"}],
                "guide_attempt_count": 3,
                "progress": {"status": "clue"},
                "extra": {
                    "fallback": True,
                    "guide": {"exhausted": True},
                    "usage": {
                        "calls": 2,
                        "prompt_tokens": 1000,
                        "completion_tokens": 200,
                        "total_tokens": 1200,
                    },
                },
                "ending_reachability_check": {
                    "current_node": "a",
                    "unreachable_nodes": ["c"],
                    "cycles": [["a", "b", "a"]],
                    "ending_count": 0,
                },
            }
        },
        {
            "payload": {
                "turn_id": "t2",
                "entry_kind": "action",
                "intent_label": "social",
                "routing_decision": {"source": "no_resolution"},
                "rag_recalled_items": [],
                "tool_calls": [],
                "guide_attempt_count": 1,
                "progress": {"status": "flavor"},
                "extra": {},
                "ending_reachability_check": {
                    "current_node": "a",
                    "unreachable_nodes": ["c"],
                    "cycles": [["a", "b", "a"]],
                    "ending_count": 0,
                },
            }
        },
    ]
    report = diagnose_snapshots(snapshots, room_id=1, ruleset_mode="coc")
    codes = {finding["code"] for finding in report["findings"]}
    assert {
        "llm.fallback",
        "llm.tool_failure",
        "routing.no_resolution",
        "guide.loop",
        "graph.unreachable_nodes",
        "graph.cycles",
        "graph.no_endings",
    } <= codes
    assert report["status"] == "attention"
    assert report["metrics"]["llm"]["total_tokens"] == 1200
    assert report["metrics"]["llm"]["estimated_cost_usd"] > 0
    # 无节点推进的回合要区分“有收获”和“纯氛围”，避免把调查误报成卡关。
    assert report["metrics"]["no_resolution_breakdown"] == {
        "productive": 1,
        "stalled": 1,
        "fallback": 0,
        "unknown": 0,
    }
    assert report["metrics"]["turn_progress"] == {"clue": 1, "flavor": 1}


def test_diagnosis_reads_progress_from_extra_and_ignores_post_ending_graph() -> None:
    """新快照把进度写在 extra.progress；结局后的不可达节点不应再报警。"""
    report = diagnose_snapshots(
        [
            {
                "payload": {
                    "turn_id": "t1",
                    "entry_kind": "action",
                    "intent_label": "investigate",
                    "routing_decision": {"source": "no_resolution"},
                    "rag_recalled_items": [],
                    "tool_calls": [{"tool": "npc_talk", "ok": True}],
                    "guide_attempt_count": 1,
                    "extra": {"progress": {"status": "npc"}},
                    "ending_reachability_check": {
                        "current_node": "kn_01",
                        "unreachable_nodes": [],
                        "cycles": [],
                        "ending_count": 1,
                    },
                }
            },
            {
                "payload": {
                    "turn_id": "t2",
                    "entry_kind": "action",
                    "intent_label": "other",
                    "routing_decision": {
                        "source": "llm",
                        "ending_id": "ending_silence",
                    },
                    "rag_recalled_items": [],
                    "tool_calls": [],
                    "guide_attempt_count": 0,
                    "extra": {"progress": {"status": "ending"}},
                    "ending_reachability_check": {
                        "current_node": "kn_05",
                        "unreachable_nodes": ["kn_01", "kn_02"],
                        "cycles": [],
                        "ending_count": 1,
                        "semantic_reachable_ending_ids": ["ending_silence"],
                        "semantic_blocked_ending_ids": [],
                    },
                }
            },
        ],
        room_id=1,
        ruleset_mode="coc",
    )
    assert report["metrics"]["turn_progress"] == {"npc": 1, "ending": 1}
    assert report["metrics"]["no_resolution_breakdown"]["productive"] == 1
    codes = {finding["code"] for finding in report["findings"]}
    assert "graph.unreachable_nodes" not in codes
    assert "graph.no_reachable_ending" not in codes


def test_diagnosis_counts_deduped_retrieval_as_hit() -> None:
    """检索项被最近消息覆盖时 items 为空，但 raw 命中数说明 RAG 已命中。"""
    report = diagnose_snapshots(
        [
            {
                "payload": {
                    "turn_id": "t1",
                    "entry_kind": "action",
                    "intent_label": "investigate",
                    "routing_decision": {"source": "no_resolution"},
                    "rag_recalled_items": [],
                    "rag_hit_count": 2,
                    "rag_deduped": 2,
                    "tool_calls": [],
                    "guide_attempt_count": 0,
                    "extra": {"progress": {"status": "flavor"}},
                }
            }
        ],
        room_id=1,
        ruleset_mode="coc",
    )
    assert report["metrics"]["rag_empty_turns"] == 0
    assert report["metrics"]["rag_hit_turns"] == 1
    assert report["metrics"]["rag_covered_turns"] == 1


def test_diagnose_reports_intent_stats_and_unclassified_rate() -> None:
    report = diagnose_snapshots(
        [
            {
                "payload": {
                    "turn_id": "t1",
                    "entry_kind": "action",
                    "intent_label": "investigate",
                    "intent_source": "llm",
                    "tool_calls": [],
                    "routing_decision": {"source": "llm"},
                    "extra": {
                        "usage": {"total_tokens": 100},
                        "progress": {"status": "node"},
                        "intent_pre": {
                            "used": True,
                            "source": "llm_pre",
                            "latency_ms": 20.0,
                            "total_tokens": 30,
                        },
                    },
                }
            },
            {
                "payload": {
                    "turn_id": "t2",
                    "entry_kind": "action",
                    "intent_label": "unclassified",
                    "intent_source": "rule",
                    "tool_calls": [{"tool": "x", "ok": False}],
                    "routing_decision": {"source": "llm"},
                    "extra": {
                        "usage": {"total_tokens": 50},
                        "progress": {"status": "flavor"},
                    },
                }
            },
        ],
        room_id=1,
    )

    stats = report["metrics"]["intent_stats"]
    assert stats["investigate"]["calls"] == 1
    assert stats["investigate"]["share"] == 0.5
    assert stats["investigate"]["productive_turns"] == 1
    assert stats["unclassified"]["tool_failures"] == 1
    assert report["metrics"]["unclassified_rate"] == 0.5
    assert report["metrics"]["intent_sources"] == {"llm": 1, "rule": 1}
    assert report["metrics"]["llm_intent_rate"] == 0.5
    assert report["metrics"]["intent_pre"]["used"] == 1
    assert report["metrics"]["intent_pre"]["total_tokens"] == 30


def test_intent_metrics_endpoint(client) -> None:
    created = client.post("/api/v1/demo/sessions").json()
    session_id = created["session_id"]
    client.post(f"/api/v1/sessions/{session_id}/start")
    client.post(f"/api/v1/sessions/{session_id}/actions", json={"text": "我调查四周"})

    response = client.get(f"/api/v1/rooms/{session_id}/intent-metrics")

    assert response.status_code == 200
    body = response.json()
    assert body["snapshot_count"] >= 1
    assert "intent_stats" in body
    assert 0.0 <= body["unclassified_rate"] <= 1.0


def test_diagnose_empty_snapshots_is_ok() -> None:
    report = diagnose_snapshots([], room_id=1, ruleset_mode="dnd")
    assert report["status"] == "ok"
    assert report["snapshot_count"] == 0
    assert report["findings"] == []
