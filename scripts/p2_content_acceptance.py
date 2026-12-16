#!/usr/bin/env python3
"""P2 内容深度真实模型验收（新房间，deepseek-flash）。

验证真实开局生成的故事具备：
- 多 NPC 关系网与知识分层；
- 误导线索（不进入真结论证据池）与独立证据组；
- 主题化结局轴；
- 尝试让真实模型在局中提议 dynamic 节点（不强制夹具，如实记录是否触发）。
"""

from __future__ import annotations

import copy
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main() -> int:
    from app.application.game_service import GameService
    from app.application.profile_service import ProfileService
    from app.application.room_service import RoomCreateSpec, RoomService
    from app.application.story_eval_service import narrative_depth_report
    from app.config import settings
    from app.domain.story_truth import validate_clues_against_gm_truth
    from app.infrastructure.db.models import Room
    from app.infrastructure.db.session import db_session
    from app.infrastructure.db.session import init_db

    if settings.llm_provider == "mock" or not settings.deepseek_api_key:
        print("必须使用真实模型（非 mock）且配置 DEEPSEEK_API_KEY")
        return 2
    init_db()
    profile = next(
        item
        for item in ProfileService().ensure_profiles()
        if item["slot"] == "custom"
    )
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            story_source="generated",
            tags=["ocean", "investigation", "dark"],
            adventure="潮水涨满前的旧码头连续有人失踪，调查者必须查清真相",
            character={"source": "pregen", "id": "reporter"},
        )
    )
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    with db_session() as session:
        room = session.get(Room, room_id)
        sheet = copy.deepcopy(room.run_sheet_json or {})
        first_node = copy.deepcopy(sheet["key_nodes"][0])
        title = str(sheet.get("title") or "")
    depth = narrative_depth_report(sheet)
    validation = validate_clues_against_gm_truth(sheet)

    actions = [
        (
            f"我检查「{first_node.get('title','')}」现场，并想暂时转入灯塔屋顶查看新出现的湿脚印，"
            "把这当作主线外的新场景来调查"
        ),
        "我向沉默的见证人打听现场流传的说法，核实这是否是误导人的传闻",
    ]
    action_results = []
    for action in actions:
        try:
            service.act(room_id, action, profile_id=profile["id"])
        except Exception as exc:
            action_results.append({"action": action, "error": str(exc)})
            continue
        events = service.get_events(room_id)
        generated = [e for e in events if e["type"] == "story.node.generated"]
        narrations = [
            str((e.get("payload") or {}).get("text") or "")
            for e in events
            if e["type"] == "narrative.completed"
        ]
        action_results.append(
            {
                "action": action,
                "dynamic_node_triggered": bool(generated),
                "dynamic_node_events": [e["payload"] for e in generated],
                "narrative_tail": narrations[-1][-240:] if narrations else "",
            }
        )
        if generated:
            break

    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
        final_sheet = dict(room.run_sheet_json or {})
    report = {
        "model": settings.deepseek_model,
        "provider": settings.llm_provider,
        "database_url": os.environ.get("DATABASE_URL", ""),
        "room_id": room_id,
        "title": title,
        "depth": depth,
        "gm_truth_present": bool(final_sheet.get("gm_truth")),
        "gm_truth_validation": validation,
        "dynamic_nodes_created": state.get("dynamic_nodes_created") or [],
        "actions": action_results,
        "story_eval_export_hint": f"room_id={room_id}",
    }
    out = (
        ROOT
        / "data"
        / "golden"
        / "eval"
        / "p2_content_acceptance_20261216.json"
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"[saved] {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
