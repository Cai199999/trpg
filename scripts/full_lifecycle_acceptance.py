#!/usr/bin/env python3
"""完整故事生命周期验收：创建房间→保存/使用角色→道具带出—带入→故事测评→经验回流→下一局。

分阶段运行（每阶段可单独重试；状态保存在 data/golden/eval/full_lifecycle_state_20261222.json）：
  DATABASE_URL=mysql+pymysql://user:pass@127.0.0.1:3306/trpg_test \
    .venv/bin/python scripts/full_lifecycle_acceptance.py --stage room1_create_start
  ... --stage room1_play_items
  ... --stage eval_room1
  ... --stage improve
  ... --stage room2_create_start
  ... --stage room2_play_eval
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
BASE = "http://127.0.0.1:8904"
STATE_PATH = ROOT / "data" / "golden" / "eval" / "full_lifecycle_state_20261222.json"
ROOM1_MD = ROOT / "docs" / "stories" / "flow_room1_潮汐钟楼的回声.md"
ROOM2_MD = ROOT / "docs" / "stories" / "flow_room2_停摆渡口的湿脚印.md"
ROOM1_REPORT = ROOT / "data" / "golden" / "eval" / "full_flow_room1_eval_20261222.json"
ROOM2_REPORT = ROOT / "data" / "golden" / "eval" / "full_flow_room2_eval_20261222.json"
FINAL_REPORT = ROOT / "data" / "golden" / "eval" / "full_lifecycle_acceptance_20261222.json"

ROOM1_TITLE = "潮汐钟楼的回声"
ROOM1_ADVENTURE = (
    "退潮后的旧港钟楼每到深夜会自己敲响十三下，守钟人的工具箱留在塔顶却人不见了；"
    "调查者要赶在涨潮封路前查明钟声与失踪案的关系。"
)
ROOM2_TITLE = "停摆渡口的湿脚印"
ROOM2_ADVENTURE = (
    "停摆多年的渡口在退潮后出现一串不属于潮水的湿脚印，摆渡人和一只停在三点十七分的怀表同时失踪；"
    "调查者要在下一班船来前查清脚印通向哪里。"
)


def load_state() -> dict[str, Any]:
    if STATE_PATH.exists():
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    return {}


def save_state(state: dict[str, Any]) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def _client_headers(state: dict[str, Any]) -> dict[str, str]:
    token = str(state.get("token") or "")
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def api(
    state: dict[str, Any],
    method: str,
    path: str,
    *,
    body: Any = None,
    timeout: float = 120.0,
) -> Any:
    with httpx.Client(timeout=timeout) as client:
        resp = client.request(
            method,
            BASE + path,
            headers=_client_headers(state),
            json=body if body is not None else None,
        )
    if resp.status_code >= 400:
        raise RuntimeError(f"{method} {path} -> {resp.status_code}: {resp.text[:800]}")
    if not resp.content:
        return {}
    return resp.json()


def export_markdown(room_id: int, out: Path) -> str:
    out.parent.mkdir(parents=True, exist_ok=True)
    env = dict(**__import__("os").environ)
    if "DATABASE_URL" not in env:
        from scripts.acceptance_db import runtime_mysql_url

        env["DATABASE_URL"] = runtime_mysql_url()
    result = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "export_room_story_markdown.py"),
            "--room-id",
            str(room_id),
            "--out",
            str(out),
        ],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    if result.returncode != 0:
        raise RuntimeError(f"export failed: {result.stderr[-800:]}")
    return out.read_text(encoding="utf-8")


def _member_character_name(view: dict[str, Any], profile_id: int) -> str:
    member = next(
        (m for m in view.get("members", []) if m.get("profile_id") == profile_id),
        {},
    )
    return str(member.get("character_name") or "")


def stage_room1_create_start(state: dict[str, Any]) -> dict[str, Any]:
    if not state.get("token"):
        email = f"lifecycle-{int(time.time())}@example.com"
        registered = api(
            state,
            "POST",
            "/api/v1/auth/register",
            body={
                "email": email,
                "password": "password123",
                "display_name": "完整流程验收",
            },
        )
        profiles = registered.get("profiles") or []
        profile = next(
            (item for item in profiles if item.get("slot") == "coc"),
            profiles[0] if profiles else None,
        )
        if profile is None:
            raise RuntimeError("register returned no profiles")
        state.update(
            {
                "email": email,
                "token": registered.get("token"),
                "user_id": (registered.get("user") or {}).get("id"),
                "profile_id": profile["id"],
                "profile_slot": profile.get("slot"),
            }
        )
        save_state(state)
    profile_id = int(state["profile_id"])
    print(f"[room1] create room for profile {profile_id}...", flush=True)
    started = time.perf_counter()
    created = api(
        state,
        "POST",
        "/api/v1/rooms",
        body={
            "profile_id": profile_id,
            "ruleset_id": "coc7e",
            "content_pack_id": "core_coc7e",
            "story_source": "generated",
            "tags": ["ocean", "investigation", "dark", "sanity"],
            "difficulty": "standard",
            "time_target_min": 30,
            "title": ROOM1_TITLE,
            "adventure": ROOM1_ADVENTURE,
            "play_mode": "investigation",
            "story_pipeline_llm": True,
            "visibility": "public",
        },
        timeout=180,
    )
    room_id = int(created["session_id"])
    state["room1_id"] = room_id
    save_state(state)
    print(f"[room1] room {room_id} created in {time.perf_counter()-started:.1f}s", flush=True)

    form = api(
        state,
        "GET",
        f"/api/v1/rooms/{room_id}/character-form?profile_id={profile_id}",
    )
    sheet = dict(form.get("base_sheet") or {})
    sheet.update(
        {
            "name": "林潮生",
            "occupation": "海事调查员",
            "story": "受雇调查旧港异常的海事调查员，随身带着一只校准过的潮汐怀表。",
            "secret_line": "他曾在同一条潮线上失去过一位同伴，因此对异常钟声格外执着。",
            "inventory": ["潮汐怀表", "防水笔记"],
        }
    )
    saved_char = api(
        state,
        "POST",
        f"/api/v1/rooms/{room_id}/characters",
        body={"profile_id": profile_id, "sheet": sheet},
    )
    char_id = saved_char.get("created_character_id")
    if not char_id:
        listed = api(
            state, "GET", f"/api/v1/me/characters?profile_id={profile_id}"
        ).get("items", [])
        match = next((item for item in listed if item.get("name") == "林潮生"), None)
        char_id = match.get("id") if match else None
    state["room1_character_id"] = char_id
    save_state(state)
    print(f"[room1] character created id={char_id}", flush=True)

    api(
        state,
        "POST",
        f"/api/v1/rooms/{room_id}/ready",
        body={"profile_id": profile_id, "ready": True},
    )
    print("[room1] ready; starting layered generation with real model...", flush=True)
    started = time.perf_counter()
    started_view = api(
        state,
        "POST",
        f"/api/v1/rooms/{room_id}/start?profile_id={profile_id}",
        timeout=600.0,
    )
    elapsed = round(time.perf_counter() - started, 1)
    state["room1_start"] = {
        "status": started_view.get("status"),
        "title": started_view.get("title"),
        "elapsed_seconds": elapsed,
        "character_name": _member_character_name(started_view, profile_id),
    }
    save_state(state)
    print(f"[room1] started in {elapsed}s status={started_view.get('status')}", flush=True)
    return state


def stage_room1_play_items(state: dict[str, Any]) -> dict[str, Any]:
    room_id = int(state["room1_id"])
    profile_id = int(state["profile_id"])
    actions = [
        "我检查钟楼入口的潮痕与门锁，向守钟人的学徒询问昨夜十三下钟声出现时他在哪里。",
        "我登上塔顶查看守钟人的工具箱与钟绳磨损，寻找最近被人调试过的痕迹。",
    ]
    narration_previews: list[str] = []
    for index, text in enumerate(actions, start=1):
        print(f"[room1] action {index}...", flush=True)
        result = api(
            state,
            "POST",
            f"/api/v1/rooms/{room_id}/actions?profile_id={profile_id}",
            body={"text": text},
            timeout=180.0,
        )
        messages = result.get("messages") or []
        narration = next(
            (
                m.get("text")
                for m in reversed(messages)
                if m.get("role") in {"GM", "KP", "DM"}
                and str(m.get("text") or "").strip()
            ),
            "",
        )
        narration_previews.append(str(narration)[:600])
    state["room1_actions"] = actions
    state["room1_narrations"] = narration_previews
    save_state(state)

    from app.infrastructure.db.models import Room
    from app.infrastructure.db.repository import GameRepository
    from app.infrastructure.db.session import db_session

    with db_session() as session:
        repo = GameRepository()
        room = session.get(Room, room_id)
        if room is None:
            raise RuntimeError("room1 missing for item creation")
        run_sheet = dict(room.run_sheet_json or {})
        key_items = []
        for node in run_sheet.get("key_nodes") or []:
            for item in node.get("key_items") or []:
                if isinstance(item, dict):
                    key_items.append((node, item))
        node, key_item = key_items[0] if key_items else (None, {})
        item_name = str(key_item.get("name") or "校准过的潮汐怀表")
        description = str(
            key_item.get("description")
            or "本局关键道具，表面刻着与钟声同步的潮位刻度。"
        )
        item = repo.create_item(
            session,
            room,
            owner_profile_id=profile_id,
            container="personal",
            item_type="session_item",
            name=item_name,
            description=description,
            uses_remaining=2,
            effects=[],
            visibility="personal",
            node_id=str(node.get("id") or "") if node else None,
            clue_id=str((key_item.get("key_item_provenance") or {}).get("clue_id") or "") or None,
            source_type="story_key_item",
            source_id=str(key_item.get("id") or "flow_item"),
        )
        item_id = item.id
        repo.append_event(
            session,
            room,
            "item.created",
            "table",
            f"player:{profile_id}",
            "player",
            None,
            {"item": repo.item_to_dict(item, include_internal=True)},
            canon=True,
        )
    state["room1_item"] = {"id": item_id, "name": item_name}
    save_state(state)
    print(f"[room1] item created #{item_id} {item_name}", flush=True)

    deposited = api(
        state,
        "POST",
        "/api/v1/me/warehouse/deposit",
        body={"room_id": room_id, "profile_id": profile_id, "item_id": item_id},
        timeout=60.0,
    )
    warehouse_item = deposited.get("warehouse_item") or {}
    warehouse_item_id = int(warehouse_item["id"])
    state["warehouse_item_id"] = warehouse_item_id
    state["warehouse_item_container_after_deposit"] = warehouse_item.get("container")
    save_state(state)
    moved = api(
        state,
        "POST",
        f"/api/v1/me/backpack/{warehouse_item_id}/to-warehouse?profile_id={profile_id}",
        timeout=60.0,
    )
    state["warehouse_item_container_after_move"] = (moved.get("item") or {}).get(
        "container"
    )
    save_state(state)
    print(
        f"[room1] item -> warehouse #{warehouse_item_id} container={(moved.get('item') or {}).get('container')}; ending room...",
        flush=True,
    )
    ended = api(
        state,
        "POST",
        f"/api/v1/rooms/{room_id}/end?profile_id={profile_id}",
        timeout=120.0,
    )
    state["room1_end"] = {"status": ended.get("status")}
    save_state(state)
    retained = api(
        state,
        "POST",
        f"/api/v1/rooms/{room_id}/retain-character",
        body={"profile_id": profile_id},
        timeout=60.0,
    )
    state["retained_character"] = {
        "id": retained.get("id"),
        "name": retained.get("name"),
        "origin": retained.get("origin"),
        "tags": retained.get("tags"),
        "adventure_count": retained.get("adventure_count"),
    }
    state["retained_character_id"] = retained.get("id")
    save_state(state)
    print(
        f"[room1] ended; item -> warehouse #{warehouse_item_id}; retained character #{retained.get('id')}",
        flush=True,
    )
    return state


def stage_eval_room1(state: dict[str, Any]) -> dict[str, Any]:
    room_id = int(state["room1_id"])
    markdown = export_markdown(room_id, ROOM1_MD)
    print(f"[eval1] exported {ROOM1_MD} ({len(markdown)} chars)", flush=True)
    started = time.perf_counter()
    evaluation = api(
        state,
        "POST",
        "/api/v1/quality-platform/evaluations",
        body={
            "markdown": markdown,
            "title": ROOM1_TITLE,
            "source": "full_flow_room1",
            "metadata": {"room_id": room_id, "flow": "full_lifecycle", "stage": "room1"},
            "use_llm": True,
        },
        timeout=300.0,
    )
    ROOM1_REPORT.write_text(
        json.dumps(evaluation, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    report = evaluation.get("report") or {}
    state["room1_evaluation"] = {
        "evaluation_id": evaluation.get("evaluation_id"),
        "artifact_id": evaluation.get("artifact_id"),
        "score": (report.get("overall") or {}).get("score"),
        "passed": (report.get("overall") or {}).get("passed"),
        "findings": [
            item.get("code") for item in report.get("findings") or [] if isinstance(item, dict)
        ],
        "deidentified_experience_count": len(report.get("deidentified_experiences") or []),
        "markdown_path": str(ROOM1_MD),
        "report_path": str(ROOM1_REPORT),
    }
    save_state(state)
    print(
        f"[eval1] eval={state['room1_evaluation']['evaluation_id']} score={state['room1_evaluation']['score']} passed={state['room1_evaluation']['passed']} elapsed={time.perf_counter()-started:.1f}s",
        flush=True,
    )
    return state


def stage_improve(state: dict[str, Any]) -> dict[str, Any]:
    before = api(state, "GET", "/api/v1/quality-platform/experiences/active-context")
    evaluation_id = int(state["room1_evaluation"]["evaluation_id"])
    detail = api(state, "GET", f"/api/v1/quality-platform/evaluations/{evaluation_id}")
    report = detail.get("report") or {}
    cards = report.get("deidentified_experiences") or []
    activated: list[dict[str, Any]] = []
    for card in cards:
        if not isinstance(card, dict):
            continue
        created = api(
            state,
            "POST",
            "/api/v1/quality-platform/experiences",
            body={
                "dimension": card.get("dimension") or "narrative_craft",
                "pattern_key": card.get("pattern_key") or "",
                "pattern": card.get("pattern") or "",
                "principle": card.get("principle") or "",
                "constraint_text": card.get("constraint_text") or "",
                "check_hint": card.get("check_hint") or "",
                "source": "full_flow_feedback",
            },
        )
        exp_id = int(created["experience_id"])
        status = str(created.get("status") or "candidate")
        if status == "candidate":
            api(
                state,
                "PATCH",
                f"/api/v1/quality-platform/experiences/{exp_id}",
                body={"status": "validated", "note": "完整流程：来自第一局故事测评反馈"},
            )
            status = "validated"
        if status == "validated":
            api(
                state,
                "PATCH",
                f"/api/v1/quality-platform/experiences/{exp_id}",
                body={"status": "active", "note": "完整流程：进入第二局生成提示词"},
            )
            status = "active"
        activated.append(
            {
                "experience_id": exp_id,
                "pattern_key": card.get("pattern_key"),
                "dimension": card.get("dimension"),
                "status": status,
                "created": bool(created.get("created")),
            }
        )
    after = api(state, "GET", "/api/v1/quality-platform/experiences/active-context")
    state["improvement"] = {
        "source_evaluation_id": evaluation_id,
        "before_active_count": before.get("count"),
        "before_fingerprint": before.get("fingerprint"),
        "after_active_count": after.get("count"),
        "after_fingerprint": after.get("fingerprint"),
        "activated": activated,
    }
    save_state(state)
    print(
        f"[improve] active {before.get('count')} -> {after.get('count')} fingerprint {before.get('fingerprint')} -> {after.get('fingerprint')}; cards={len(activated)}",
        flush=True,
    )
    return state


def stage_room2_create_start(state: dict[str, Any]) -> dict[str, Any]:
    profile_id = int(state["profile_id"])
    print("[room2] create room...", flush=True)
    created = api(
        state,
        "POST",
        "/api/v1/rooms",
        body={
            "profile_id": profile_id,
            "ruleset_id": "coc7e",
            "content_pack_id": "core_coc7e",
            "story_source": "generated",
            "tags": ["ocean", "mystery", "investigation", "dark"],
            "difficulty": "standard",
            "time_target_min": 30,
            "title": ROOM2_TITLE,
            "adventure": ROOM2_ADVENTURE,
            "play_mode": "investigation",
            "story_pipeline_llm": True,
            "visibility": "public",
        },
        timeout=180,
    )
    room_id = int(created["session_id"])
    state["room2_id"] = room_id
    save_state(state)

    retained_id = int(state["retained_character_id"])
    carried = api(
        state,
        "PUT",
        f"/api/v1/rooms/{room_id}/character",
        body={
            "profile_id": profile_id,
            "character": {"source": "library", "character_id": retained_id},
        },
        timeout=60.0,
    )
    state["room2_character_carried"] = {
        "character_id": retained_id,
        "character_name": _member_character_name(carried, profile_id),
    }
    save_state(state)
    print(
        f"[room2] room {room_id} created; carried character #{retained_id} name={state['room2_character_carried']['character_name']}",
        flush=True,
    )
    api(
        state,
        "POST",
        f"/api/v1/rooms/{room_id}/ready",
        body={"profile_id": profile_id, "ready": True},
    )
    print("[room2] ready; starting layered generation...", flush=True)
    started = time.perf_counter()
    started_view = api(
        state,
        "POST",
        f"/api/v1/rooms/{room_id}/start?profile_id={profile_id}",
        timeout=600.0,
    )
    elapsed = round(time.perf_counter() - started, 1)
    warehouse_item_id = int(state["warehouse_item_id"])
    withdrawn = api(
        state,
        "POST",
        f"/api/v1/me/warehouse/{warehouse_item_id}/withdraw",
        body={"room_id": room_id, "profile_id": profile_id},
        timeout=60.0,
    )
    state["room2_start"] = {
        "status": started_view.get("status"),
        "title": started_view.get("title"),
        "elapsed_seconds": elapsed,
        "character_name": _member_character_name(started_view, profile_id),
    }
    state["room2_item_withdrawn"] = {
        "warehouse_item_id": warehouse_item_id,
        "room_item_id": (withdrawn.get("item") or {}).get("id"),
        "item_name": (withdrawn.get("item") or {}).get("name"),
        "container": (withdrawn.get("item") or {}).get("container"),
    }
    save_state(state)
    print(
        f"[room2] started in {elapsed}s; carried item #{state['room2_item_withdrawn']['room_item_id']}",
        flush=True,
    )
    return state


def stage_room2_play_eval(state: dict[str, Any]) -> dict[str, Any]:
    room_id = int(state["room2_id"])
    profile_id = int(state["profile_id"])
    actions = [
        "我检查渡口石阶上湿脚印的朝向与潮线高度，向船工询问摆渡人失踪前最后接待的乘客。",
        "我沿着湿脚印走到旧候船棚，寻找那只停在三点十七分的怀表并查看墙上的班次表。",
    ]
    narrations: list[str] = []
    for index, text in enumerate(actions, start=1):
        print(f"[room2] action {index}...", flush=True)
        result = api(
            state,
            "POST",
            f"/api/v1/rooms/{room_id}/actions?profile_id={profile_id}",
            body={"text": text},
            timeout=180.0,
        )
        messages = result.get("messages") or []
        narration = next(
            (
                m.get("text")
                for m in reversed(messages)
                if m.get("role") in {"GM", "KP", "DM"}
                and str(m.get("text") or "").strip()
            ),
            "",
        )
        narrations.append(str(narration)[:600])
    state["room2_actions"] = actions
    state["room2_narrations"] = narrations
    save_state(state)

    pre_markdown = export_markdown(room_id, ROOM2_MD)
    print(f"[room2] exported pre-eval md {len(pre_markdown)} chars", flush=True)
    evaluation = api(
        state,
        "POST",
        "/api/v1/quality-platform/evaluations",
        body={
            "markdown": pre_markdown,
            "title": ROOM2_TITLE,
            "source": "full_flow_room2",
            "metadata": {"room_id": room_id, "flow": "full_lifecycle", "stage": "room2"},
            "use_llm": True,
        },
        timeout=300.0,
    )
    ROOM2_REPORT.write_text(
        json.dumps(evaluation, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    report = evaluation.get("report") or {}
    state["room2_evaluation"] = {
        "evaluation_id": evaluation.get("evaluation_id"),
        "artifact_id": evaluation.get("artifact_id"),
        "score": (report.get("overall") or {}).get("score"),
        "passed": (report.get("overall") or {}).get("passed"),
        "findings": [
            item.get("code") for item in report.get("findings") or [] if isinstance(item, dict)
        ],
        "markdown_path": str(ROOM2_MD),
        "report_path": str(ROOM2_REPORT),
    }
    save_state(state)
    # 复评后重新导出，让 md 的“全流程记录”包含两局测评与改进链。
    final_md = export_markdown(room_id, ROOM2_MD)
    # 让第一局 md 也包含后续测评链（同一角色/道具谱系）。
    export_markdown(int(state["room1_id"]), ROOM1_MD)
    other_eval = api(state, "GET", "/api/v1/quality-platform/other-evaluations")
    active_ctx = api(state, "GET", "/api/v1/quality-platform/experiences/active-context")
    final = {
        "schema_version": "full_lifecycle_acceptance.v1",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "profile": {
            "id": state.get("profile_id"),
            "slot": state.get("profile_slot"),
            "email": state.get("email"),
        },
        "room1": {
            "id": state.get("room1_id"),
            "title": ROOM1_TITLE,
            "markdown_path": str(ROOM1_MD),
            "character_id": state.get("room1_character_id"),
            "item": state.get("room1_item"),
            "warehouse_item_id": state.get("warehouse_item_id"),
            "retained_character": state.get("retained_character"),
            "evaluation": state.get("room1_evaluation"),
            "actions": state.get("room1_actions"),
            "narrations": state.get("room1_narrations"),
        },
        "improvement": state.get("improvement"),
        "room2": {
            "id": state.get("room2_id"),
            "title": ROOM2_TITLE,
            "markdown_path": str(ROOM2_MD),
            "carried_character": state.get("room2_character_carried"),
            "carried_item": state.get("room2_item_withdrawn"),
            "evaluation": state.get("room2_evaluation"),
            "actions": state.get("room2_actions"),
            "narrations": state.get("room2_narrations"),
        },
        "active_experience_context": {
            "count": active_ctx.get("count"),
            "fingerprint": active_ctx.get("fingerprint"),
        },
        "other_evaluation_subplatform": {
            "available_evaluators": other_eval.get("available_evaluators"),
            "total_evaluators": other_eval.get("total_evaluators"),
            "items": [
                {
                    "id": item.get("id"),
                    "name": item.get("name"),
                    "status": item.get("status"),
                    "metrics": item.get("metrics"),
                }
                for item in other_eval.get("items") or []
            ],
        },
        "final_markdown_chars": len(final_md),
        "score_delta_room2_minus_room1": (
            float(state["room2_evaluation"]["score"])
            - float(state["room1_evaluation"]["score"])
            if isinstance(state.get("room2_evaluation", {}).get("score"), (int, float))
            and isinstance(state.get("room1_evaluation", {}).get("score"), (int, float))
            else None
        ),
    }
    FINAL_REPORT.write_text(json.dumps(final, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        f"[room2] final md={ROOM2_MD} chars={len(final_md)}; room1 score={state['room1_evaluation']['score']} room2 score={state['room2_evaluation']['score']} delta={final['score_delta_room2_minus_room1']}",
        flush=True,
    )
    print(f"[final] report -> {FINAL_REPORT}", flush=True)
    return state


STAGES = {
    "room1_create_start": stage_room1_create_start,
    "room1_play_items": stage_room1_play_items,
    "eval_room1": stage_eval_room1,
    "improve": stage_improve,
    "room2_create_start": stage_room2_create_start,
    "room2_play_eval": stage_room2_play_eval,
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="完整故事生命周期验收")
    parser.add_argument("--stage", required=True, choices=sorted(STAGES))
    args = parser.parse_args(argv)
    state = load_state()
    STAGES[args.stage](state)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
