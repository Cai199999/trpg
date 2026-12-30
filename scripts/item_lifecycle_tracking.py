#!/usr/bin/env python3
"""道具生命周期链路验证与追踪：带出 → 放入仓库 → 带入新对局 → 再带出。"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

OUTPUT = ROOT / "data" / "golden" / "eval" / "item_lifecycle_tracking_20261222.json"
from scripts.acceptance_db import configure_mysql_env, reset_mysql_schema

configure_mysql_env()
os.environ["DATABASE_URL"] = os.environ["MYSQL_TEST_URL"]
os.environ["LLM_PROVIDER"] = "mock"
os.environ["AGENT_WORKER_ENABLED"] = "false"
os.environ["AI_AUTOPLAY_ENABLED"] = "false"
os.environ["ANALYTICS_ENABLED"] = "false"
os.environ["TURN_TIMEOUT_ENABLED"] = "false"
os.environ["WORLD_CLOCK_ENABLED"] = "false"
reset_mysql_schema()


def main() -> int:
    from app.application.game_service import GameService
    from app.application.profile_service import ProfileService
    from app.application.room_service import RoomCreateSpec, RoomService
    from app.application.warehouse_service import WarehouseService
    from app.infrastructure.db.models import Room
    from app.infrastructure.db.repository import GameRepository
    from app.infrastructure.db.session import db_session, init_db

    init_db()
    profile = next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "coc"
    )
    profile_id = profile["id"]
    repo = GameRepository()
    warehouse = WarehouseService()
    game = GameService()

    def tracking(room_ids: list[int], warehouse_item_id: int | None = None) -> dict:
        with db_session() as session:
            user = repo.get_or_create_demo_user(session)
            rooms = {}
            for room_id in room_ids:
                room = session.get(Room, room_id)
                items = repo.list_items(
                    session,
                    room_id,
                    profile_id=profile_id,
                    include_public=True,
                    status=None,
                )
                events = repo.list_events(session, room_id)
                rooms[str(room_id)] = {
                    "title": room.title if room else "",
                    "status": room.status if room else "",
                    "items": [
                        repo.item_to_dict(item, include_internal=True)
                        for item in items
                    ],
                    "events": [
                        {
                            "seq": event["seq"],
                            "type": event["type"],
                            "payload": event.get("payload") or {},
                        }
                        for event in events
                        if event["type"]
                        in {
                            "item.created",
                            "item.used",
                            "item.expired",
                            "warehouse.withdrawn",
                            "warehouse.deposited",
                            "warehouse.returned",
                            "item.transferred",
                        }
                    ],
                }
            warehouse_item = (
                repo.get_warehouse_item(session, warehouse_item_id, user.id, profile_id)
                if warehouse_item_id
                else None
            )
            return {
                "rooms": rooms,
                "warehouse_item": (
                    repo.warehouse_item_to_dict(warehouse_item)
                    if warehouse_item
                    else None
                ),
                "warehouse_events": warehouse.history(profile_id, limit=50),
            }

    steps: list[dict] = []

    def record(step_id: str, data: dict, passed: bool) -> None:
        steps.append({"id": step_id, "passed": bool(passed), **data})

    # 房间 A：CoC 全预设《黑鸦堡的雨夜》开启 inventory_as_items，自带 4 件随身物品。
    room_a = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile_id,
            ruleset_id="coc7e",
            content_pack_id="core_coc7e",
            module_id="the_sleepless_castle",
            character={"source": "pregen", "id": "lucas_fenn"},
        )
    )
    game.start(room_a, profile_id=profile_id)
    initial = tracking([room_a])
    room_a_items = initial["rooms"][str(room_a)]["items"]
    selected = next(
        (
            item
            for item in room_a_items
            if item.get("status") == "active"
            and item.get("container") == "personal"
            and item.get("source_type") == "character_inventory"
        ),
        None,
    )
    if selected is None:
        raise SystemExit("房间 A 没有可带出的角色随身物品")
    item_name = selected["name"]
    record(
        "01_room_a_initial",
        {
            "room_id": room_a,
            "selected_item": {
                "id": selected["id"],
                "name": item_name,
                "uses_remaining": selected.get("uses_remaining"),
                "source_type": selected.get("source_type"),
            },
            "tracking": initial,
        },
        len(room_a_items) >= 1 and bool(item_name),
    )

    # 1) 带出：房间个人背包 → 账号背包（container=backpack，status=active）。
    deposited = warehouse.deposit(room_a, profile_id, selected["id"])
    wid = deposited["warehouse_item"]["id"]
    after_deposit = tracking([room_a], wid)
    deposit_ok = (
        after_deposit["warehouse_item"]["container"] == "backpack"
        and after_deposit["warehouse_item"]["status"] == "active"
        and after_deposit["warehouse_item"]["name"] == item_name
        and any(
            item["id"] == selected["id"] and item["status"] == "transferred"
            for item in after_deposit["rooms"][str(room_a)]["items"]
        )
        and any(
            event["action"] == "deposit"
            for event in after_deposit["warehouse_events"]
        )
    )
    record("02_take_out_to_account_backpack", {"warehouse_item_id": wid, "tracking": after_deposit}, deposit_ok)

    # 2) 放入仓库：账号背包 → 仓库（container=warehouse，status=active）。
    moved = warehouse.move_to_warehouse(wid, profile_id)
    after_move = tracking([room_a], wid)
    move_ok = (
        moved["container"] == "warehouse"
        and after_move["warehouse_item"]["container"] == "warehouse"
        and after_move["warehouse_item"]["status"] == "active"
        and any(
            event["action"] == "move_to_warehouse"
            for event in after_move["warehouse_events"]
        )
    )
    record("03_move_to_warehouse", {"warehouse_item_id": wid, "tracking": after_move}, move_ok)

    # 3) 带入新对局：新建房间 B 并开局，从仓库带入个人背包（status=in_room）。
    room_b = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile_id,
            ruleset_id="coc7e",
            content_pack_id="core_coc7e",
            module_id="the_sleepless_castle",
            character={"source": "pregen", "id": "william_harper"},
        )
    )
    game.start(room_b, profile_id=profile_id)
    withdrawn = warehouse.withdraw(wid, room_b, profile_id)
    new_room_item_id = withdrawn["item"]["id"]
    after_withdraw = tracking([room_a, room_b], wid)
    room_b_items = after_withdraw["rooms"][str(room_b)]["items"]
    withdraw_ok = (
        after_withdraw["warehouse_item"]["status"] == "in_room"
        and after_withdraw["warehouse_item"]["container"] == "warehouse"
        and any(
            item["id"] == new_room_item_id
            and item["name"] == item_name
            and item["status"] == "active"
            and item["source_type"] == "warehouse"
            and str(item.get("source_id")) == str(wid)
            for item in room_b_items
        )
        and any(
            event["action"] == "withdraw"
            for event in after_withdraw["warehouse_events"]
        )
        and any(
            event["type"] == "warehouse.withdrawn"
            for event in after_withdraw["rooms"][str(room_b)]["events"]
        )
    )
    record(
        "04_withdraw_into_room_b",
        {"room_id": room_b, "room_item_id": new_room_item_id, "tracking": after_withdraw},
        withdraw_ok,
    )

    # 4) 再带出：房间 B 道具归还到原仓库记录（status=active，container 保持 warehouse）。
    deposited_again = warehouse.deposit(room_b, profile_id, new_room_item_id)
    after_take_out_again = tracking([room_a, room_b], wid)
    return_ok = (
        after_take_out_again["warehouse_item"]["status"] == "active"
        and after_take_out_again["warehouse_item"]["container"] == "warehouse"
        and after_take_out_again["warehouse_item"]["uses_remaining"]
        == selected.get("uses_remaining")
        and any(
            item["id"] == new_room_item_id and item["status"] == "transferred"
            for item in after_take_out_again["rooms"][str(room_b)]["items"]
        )
        and any(
            event["action"] == "return"
            for event in after_take_out_again["warehouse_events"]
        )
        and any(
            event["type"] == "warehouse.returned"
            for event in after_take_out_again["rooms"][str(room_b)]["events"]
        )
    )
    record(
        "05_take_out_again_to_warehouse",
        {
            "deposit_response": deposited_again,
            "tracking": after_take_out_again,
        },
        return_ok,
    )

    # 5) 结束两个房间后，仓库记录仍为 active 且仍在仓库中（持久化追踪）。
    game.end(room_a, profile_id=profile_id)
    game.end(room_b, profile_id=profile_id)
    final_tracking = tracking([room_a, room_b], wid)
    final_ok = (
        final_tracking["warehouse_item"]["status"] == "active"
        and final_tracking["warehouse_item"]["container"] == "warehouse"
        and final_tracking["warehouse_item"]["name"] == item_name
        and any(
            item["id"] == wid
            for item in warehouse.list_items(profile_id)
        )
    )
    record(
        "06_after_rooms_ended",
        {"tracking": final_tracking},
        final_ok,
    )

    passed = all(step["passed"] for step in steps)
    report = {
        "scenario": "item_lifecycle_take_out_put_warehouse_withdraw_new_room_take_out",
        "note": "功能性状态链路验证（LLM_PROVIDER=mock 仅用于开局，不涉及模型输出质量验收）。",
        "item": {"name": item_name, "warehouse_item_id": wid},
        "steps": steps,
        "passed": passed,
    }
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps({"passed": passed, "steps": [{"id": s["id"], "passed": s["passed"]} for s in steps]}, ensure_ascii=False, indent=2))
    print(f"report: {OUTPUT}")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
