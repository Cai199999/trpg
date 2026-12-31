"""状态/记忆对账：StoryMemory 摘要、legacy summary、RAG 引用与终局归档。"""

from __future__ import annotations

import copy

from sqlalchemy import select

from app.application.game_service import GameService
from app.application.memory_reconciliation_service import (
    MemoryReconciliationService,
    reconcile_room_memory,
)
from app.application.memory_service import MemoryService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.application.story_memory_service import collect_privacy_terms
from app.infrastructure.db.models import (
    RagRetrievalLog,
    Room,
    RoomCharacter,
    SessionArchive,
    StoryMemorySummary,
)
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session


def _coc_room(*, end: bool = False) -> tuple[GameService, int, dict]:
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
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    service.act(room_id, "我调查门厅里的湿脚印", profile_id=profile["id"])
    if end:
        service.end(room_id, profile_id=profile["id"])
    return service, room_id, profile


def test_memory_reconciliation_repairs_stale_llm_secret_duplicate_and_missing_stage() -> None:
    service, room_id, profile = _coc_room()
    reconciler = MemoryReconciliationService(service.repo)
    clean = reconciler.inspect(room_id)
    assert clean["ok"] is True, clean["issues"]
    assert clean["checked"]["story_memory_active"] >= 1

    secret = "只有我知道的灯塔暗号"
    with db_session() as session:
        room = session.get(Room, room_id)
        character = session.scalar(
            select(RoomCharacter).where(RoomCharacter.room_id == room_id)
        )
        assert room is not None and character is not None
        sheet = dict(character.state_json or {})
        sheet["secret_line"] = secret
        character.state_json = sheet
        private_terms, _hidden = collect_privacy_terms(session, room)
        assert secret in private_terms
        active_all = list(
            session.scalars(
                select(StoryMemorySummary)
                .where(
                    StoryMemorySummary.room_id == room_id,
                    StoryMemorySummary.status == "active",
                )
                .order_by(StoryMemorySummary.id)
            ).all()
        )
        rows = [row for row in active_all if row.level == "small"]
        assert rows
        victim = rows[0]
        victim.source = "llm"
        victim.text = f"我记下了{secret}，并且线索是 clue_999。"
        victim.clue_ids_json = ["clue_999"]
        victim.evidence_json = {
            **dict(victim.evidence_json or {}),
            "clue_ids": ["clue_999"],
        }
        # 同一阶段额外插入 active 重复行（版本更高，用于验证保留最新/降级旧行）。
        duplicate = StoryMemorySummary(
            room_id=room_id,
            level=victim.level,
            stage_id=victim.stage_id,
            node_id=victim.node_id,
            act_id=victim.act_id,
            chain_id=victim.chain_id,
            branch_id=victim.branch_id,
            version=int(victim.version or 1) + 20,
            source="llm",
            status="active",
            text=f"重复摘要：{secret}",
            summary_json=copy.deepcopy(victim.summary_json or {}),
            evidence_json=copy.deepcopy(victim.evidence_json or {}),
            source_event_ids_json=[],
            clue_ids_json=[],
            created_at=victim.created_at,
        )
        session.add(duplicate)
        # 删除另一个 active 阶段，制造缺失阶段。
        victim2 = next(row for row in active_all if row.id != victim.id)
        victim2.status = "superseded"
    report = reconciler.inspect(room_id)
    codes = {item["code"] for item in report["issues"]}
    assert "story_memory_private_term_leak" in codes
    assert "story_memory_stale_clue_ref" in codes
    assert "story_memory_duplicate_active" in codes
    assert "story_memory_missing_stage" in codes

    repaired = reconciler.reconcile(room_id, repair=True)
    assert repaired["repaired"] is True
    assert repaired["repair_count"] >= 1
    assert repaired["post_issues"] == [], repaired["post_issues"]
    assert repaired["ok"] is True

    after = reconciler.inspect(room_id)
    assert after["ok"] is True, after["issues"]
    with db_session() as session:
        active = list(
            session.scalars(
                select(StoryMemorySummary).where(
                    StoryMemorySummary.room_id == room_id,
                    StoryMemorySummary.status == "active",
                )
            ).all()
        )
        assert active
        assert all(row.source == "deterministic" for row in active)
        assert all(secret not in row.text for row in active)
        keys = [(row.level, row.stage_id, row.chain_id, row.branch_id) for row in active]
        assert len(keys) == len(set(keys))


def test_memory_reconciliation_reports_legacy_and_rag_drift_without_mutating_audit() -> None:
    service, room_id, _profile = _coc_room()
    repo = service.repo
    with db_session() as session:
        room = session.get(Room, room_id)
        assert room is not None
        repo.append_event(
            session,
            room,
            "memory.summary",
            "system",
            "dm",
            "system",
            None,
            {
                "text": "错误摘要",
                "clue_ids": ["clue_missing"],
                "resolved_nodes": ["kn_missing"],
                "turn_from": 1,
                "turn_to": 1,
            },
        )
        session.add(
            RagRetrievalLog(
                room_id=room_id,
                payload_json={
                    "candidates": [{"seq": 99999, "event_id": 99999}],
                    "injection": {"seqs": [99999], "event_ids": [99999]},
                    "usage": {"used_seqs": [99999]},
                },
            )
        )
    report = reconcile_room_memory(room_id)
    assert report["ok"] is False
    codes = {item["code"] for item in report["issues"]}
    assert "legacy_summary_ledger_mismatch" in codes
    assert "rag_log_ref_mismatch" in codes
    assert all(
        item["repairable"] is False
        for item in report["issues"]
        if item["code"] in {"legacy_summary_ledger_mismatch", "rag_log_ref_mismatch"}
    )
    repaired = reconcile_room_memory(room_id, repair=True)
    # 审计事件/RAG 日志不可变：修复不会删除问题，会如实保持未通过。
    assert repaired["ok"] is False
    assert repaired["post_issue_count"] == report["issue_count"]
    assert repaired["repairs"] == []


def test_memory_reconciliation_syncs_stale_end_archive() -> None:
    service, room_id, _profile = _coc_room(end=True)
    reconciler = MemoryReconciliationService(service.repo)
    assert reconciler.inspect(room_id)["ok"] is True
    with db_session() as session:
        room = session.get(Room, room_id)
        archive = session.scalar(
            select(SessionArchive).where(SessionArchive.room_id == room_id)
        )
        assert room is not None and archive is not None
        state = dict(room.state_json or {})
        state["world_clock_min"] = int(state.get("world_clock_min") or 0) + 7
        state["clues"] = [*(state.get("clues") or []), "clue_archive_drift"]
        room.state_json = state
        # 同时让归档里的 transcript 与状态不一致。
        transcript = dict(archive.transcript_json or {})
        transcript["turn_count"] = 999
        archive.transcript_json = transcript
    report = reconciler.inspect(room_id)
    assert any(item["code"] == "session_archive_stale" for item in report["issues"])
    repaired = reconciler.reconcile(room_id, repair=True)
    # 修归档后还需修记忆摘要（state.clues 出现未发现线索）；两者都应可修复。
    assert "session_archive_stale" not in {
        item["code"] for item in repaired["post_issues"]
    }
    with db_session() as session:
        archive = session.scalar(
            select(SessionArchive).where(SessionArchive.room_id == room_id)
        )
        assert archive is not None
        assert int((archive.transcript_json or {}).get("turn_count") or 0) == int(
            (session.get(Room, room_id).state_json or {}).get("turn_count") or 0
        )


def test_memory_reconciliation_generic_custom_room_clean() -> None:
    service = GameService()
    created = service.create_session()
    service.start(created.session_id)
    service.act(created.session_id, "我撬开地下室铁门")
    report = reconcile_room_memory(created.session_id)
    assert report["ok"] is True, report["issues"]
