"""叙事关键帧：统一 schema、持久化与确定性校验回归。"""

from __future__ import annotations

import json

from app.application.diagnosis_service import diagnose_snapshots
from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.domain.narrative_keyframe import (
    KEYFRAME_SCHEMA_VERSION,
    KEYFRAME_VERSION,
    enrich_scene_keyframe,
    evaluate_keyframe,
    validate_keyframe,
)
from app.infrastructure.db.session import db_session
from app.infrastructure.llm.openai_compat import build_system_prompt


def _sleeper_room(
    pregen: str = "william_harper",
) -> tuple[int, dict]:
    profile = next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "coc"
    )
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="coc7e",
            content_pack_id="core_coc7e",
            module_id="the_sleepless_castle",
            character={"source": "pregen", "id": pregen},
        )
    )
    return room_id, profile


def _raw_keyframe() -> dict:
    return {
        "node_id": "kn_01",
        "location": "门厅",
        "scene_id": "hall",
        "clock_min": 0,
        "present_characters": ["威廉·哈珀"],
        "present_npcs": ["维尔太太"],
        "node_title": "门厅里的湿脚印",
        "objective": "确认湿脚印的新旧与走向",
        "beats": {"done": 0, "required": 2},
        "required_facts": ["门厅的湿脚印从大门延伸到塔楼，没有回程。"],
        "known_fact_texts": [],
        "san_triggers": [],
        "affordances": ["脚印绕过镜厅"],
        "ending_choices": [],
        "forbidden_reveals": ["gm_truth"],
        "pressure": "normal",
        "speakers": [],
        "closing_rule": "常规回合最后一句必须是开放问句，不列选项菜单",
        "style_guide": {},
    }


def test_keyframe_schema_allows_new_plot_and_keeps_no_overwrite() -> None:
    frame = enrich_scene_keyframe(
        _raw_keyframe(), phase="narrate", visibility="table", max_chars=180
    )
    assert frame["schema_version"] == KEYFRAME_SCHEMA_VERSION
    assert frame["keyframe_version"] == KEYFRAME_VERSION
    assert frame["constraints"]["no_overwrite"] is True
    assert frame["constraints"]["allow_new_plot"] is True
    assert "no_new_major_plot" not in frame["constraints"]
    assert frame["constraints"]["max_chars"] == 180
    assert frame["viewpoint"]["mode"] == "public"
    assert "你们" in frame["viewpoint"]["pronoun_rule"]
    assert frame["keyframe_hash"]
    assert validate_keyframe(frame) == []
    # 关键帧与 prompt 不应把“不许新增重大情节”作为控制约束注入。
    payload = json.dumps(frame, ensure_ascii=False)
    assert "不许新增重大情节" not in payload
    prompt = build_system_prompt(
        {"phase": "narrate", "scene_keyframe": frame, "ruleset": {}}
    )
    assert "【本回合场景关键帧】" in prompt
    assert "允许生成新情节" in prompt
    assert "不许新增重大情节" not in prompt


def test_keyframe_private_viewpoint_differs_from_public() -> None:
    frame = enrich_scene_keyframe(
        _raw_keyframe(), phase="narrate", visibility="player:7"
    )
    assert frame["viewpoint"]["mode"] == "private"
    assert "私密" in frame["viewpoint"]["pronoun_rule"]
    ending = enrich_scene_keyframe(
        _raw_keyframe(), phase="ending", visibility="table"
    )
    assert ending["viewpoint"]["mode"] == "ending"


def test_keyframe_evaluate_reports_length_closing_fact_pronoun_without_blocking() -> None:
    frame = enrich_scene_keyframe(
        _raw_keyframe(), phase="narrate", visibility="table", max_chars=20
    )
    issues = evaluate_keyframe(
        frame,
        "你看见门厅里很长的一段描述，雨声一直落在地毯上，脚印延伸到楼梯口。",
        missing_required_facts=["门厅的湿脚印从大门延伸到塔楼，没有回程。"],
        ending=False,
    )
    codes = {item["code"] for item in issues}
    assert "keyframe.length_exceeded" in codes
    assert "keyframe.closing_rule" in codes
    assert "keyframe.required_fact_missing" in codes
    assert "keyframe.pronoun_violation" in codes
    # 告警不修改文本，也不改变关键帧数据。
    assert frame["constraints"]["allow_new_plot"] is True

    clean = enrich_scene_keyframe(
        _raw_keyframe(), phase="narrate", visibility="table", max_chars=200
    )
    assert (
        evaluate_keyframe(
            clean,
            "你们听见雨声。接下来，你们准备怎么做？",
            ending=False,
        )
        == []
    )
    # 结局阶段不要求开放问句。
    assert (
        evaluate_keyframe(
            clean,
            "雨停了，古堡恢复安静。",
            ending=True,
        )
        == []
    )


def test_context_keyframe_has_schema_and_visibility() -> None:
    room_id, profile = _sleeper_room("lucas_fenn")
    service = GameService()
    with db_session() as session:
        room = service.repo.get_room(session, room_id)
        member = service.repo.get_member_by_profile(session, room_id, profile["id"])
        rc = service.repo.get_room_character_for_member(session, room.id, member.id)
        ruleset, pack = service._resolve_room_ruleset(session, room)
        public_ctx = service.context_service.build(
            session,
            room,
            "action",
            "我想找钥匙打开塔楼的门",
            ruleset=ruleset,
            pack=pack,
            phase="plan",
            actor_character=rc,
            viewer_profile_id=profile["id"],
            visibility="table",
        )
        private_ctx = service.context_service.build(
            session,
            room,
            "action",
            "我独自检查钥匙",
            ruleset=ruleset,
            pack=pack,
            phase="plan",
            actor_character=rc,
            viewer_profile_id=profile["id"],
            visibility="player:9",
        )
    frame = public_ctx["scene_keyframe"]
    assert frame["schema_version"] == KEYFRAME_SCHEMA_VERSION
    assert frame["keyframe_version"] == KEYFRAME_VERSION
    assert frame["constraints"]["allow_new_plot"] is True
    assert frame["constraints"]["max_chars"] == 180
    assert frame["viewpoint"]["mode"] == "public"
    assert frame["keyframe_hash"]
    assert private_ctx["scene_keyframe"]["viewpoint"]["mode"] == "private"


def test_action_and_start_snapshots_persist_keyframe() -> None:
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
        item
        for item in snapshots
        if item["payload"].get("entry_kind") == "action"
    )
    payload = action["payload"]
    assert payload["keyframe_version"] == KEYFRAME_VERSION
    keyframe = payload["narrative_keyframe"]
    assert keyframe["keyframe_version"] == KEYFRAME_VERSION
    assert keyframe["schema_version"] == KEYFRAME_SCHEMA_VERSION
    assert keyframe["hash"]
    assert keyframe["data"]["constraints"]["allow_new_plot"] is True
    assert isinstance(keyframe["violations"], list)
    start = next(
        item
        for item in snapshots
        if item["payload"].get("entry_kind") == "session_start"
    )
    assert start["payload"]["keyframe_version"] == KEYFRAME_VERSION
    assert start["payload"]["narrative_keyframe"]["data"]["location"]


def test_diagnosis_reports_keyframe_violations() -> None:
    payloads = [
        {
            "payload": {
                "turn_id": "t1",
                "entry_kind": "action",
                "intent_label": "investigate",
                "routing_decision": {"source": "no_resolution"},
                "narrative_keyframe": {
                    "keyframe_version": KEYFRAME_VERSION,
                    "violations": [
                        {
                            "code": "keyframe.length_exceeded",
                            "severity": "warning",
                            "detail": "超长",
                        }
                    ],
                },
            }
        }
    ]
    report = diagnose_snapshots(payloads, room_id=1, ruleset_mode="coc")
    assert any(
        finding["code"] == "keyframe.violation"
        for finding in report["findings"]
    )
    assert report["metrics"]["keyframe_violation_codes"] == {
        "keyframe.length_exceeded": 1
    }
