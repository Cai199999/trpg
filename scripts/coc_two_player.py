"""CoC 单模式双人回归：两个账号、两套 CoC 档案、公共道具与重连。

用法：
    .venv/bin/python scripts/coc_two_player.py
"""

from __future__ import annotations

import os
import sys
import tempfile
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

_TMP = tempfile.TemporaryDirectory(prefix="trpg-coc-two-")
os.environ["APP_MODE"] = "coc"
os.environ["MODE_DATABASE_URL"] = f"sqlite:///{Path(_TMP.name) / 'trpg_coc.db'}"
os.environ["LLM_PROVIDER"] = "mock"
os.environ["AGENT_WORKER_ENABLED"] = "false"
os.environ["ANALYTICS_ENABLED"] = "false"
os.environ["DICE_SEED"] = "7"

from fastapi.testclient import TestClient  # noqa: E402

from app.infrastructure.db.repository import GameRepository  # noqa: E402
from app.infrastructure.db.session import db_session  # noqa: E402
from app.main import app  # noqa: E402


def check(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(f"[FAIL] {message}")
    print(f"[ok] {message}")


def _register(client: TestClient, name: str) -> tuple[dict, dict]:
    email = f"coc-{name}-{uuid.uuid4().hex[:8]}@example.com"
    response = client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "password123", "display_name": name},
    )
    check(response.status_code == 200, f"{name} 注册成功")
    account = response.json()
    profiles = account["profiles"]
    check(
        [item["slot"] for item in profiles] == ["coc"],
        f"{name} 只暴露 CoC 档案",
    )
    return account, profiles[0]


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _create_public_item(room_id: int, name: str, *, node_id: str | None = None) -> int:
    with db_session() as session:
        repo = GameRepository()
        room = repo.get_room(session, room_id)
        assert room is not None
        item = repo.create_item(
            session,
            room,
            owner_profile_id=None,
            container="public",
            item_type="key_item",
            name=name,
            description="双人回归用公共关键道具",
            uses_remaining=None,
            effects=[{"path": "san", "op": "add", "value": -1}],
            visibility="public",
            node_id=node_id,
        )
        return item.id


def main() -> None:
    with TestClient(app) as client:
        host, host_profile = _register(client, "房主")
        guest, guest_profile = _register(client, "玩家二")
        host_headers = _headers(host["token"])
        guest_headers = _headers(guest["token"])

        created = client.post(
            "/api/v1/rooms",
            headers=host_headers,
            json={
                "profile_id": host_profile["id"],
                "ruleset_id": "coc7e",
                "content_pack_id": "core_coc7e",
                "module_id": "the_thirteenth_bell",
                "character": {"source": "pregen", "id": "reporter"},
            },
        )
        check(created.status_code == 200, "房主创建 CoC 房间")
        room_id = created.json()["session_id"]

        joined = client.post(
            f"/api/v1/rooms/{room_id}/join",
            headers=guest_headers,
            json={
                "profile_id": guest_profile["id"],
                "character": {"source": "pregen", "id": "reporter"},
            },
        )
        check(joined.status_code == 200, "玩家二加入房间")
        check(len(joined.json()["members"]) == 2, "房间内有两名成员")

        ready = client.post(
            f"/api/v1/rooms/{room_id}/ready",
            headers=guest_headers,
            json={"profile_id": guest_profile["id"], "ready": True},
        )
        check(ready.status_code == 200, "玩家二准备完成")

        started = client.post(
            f"/api/v1/rooms/{room_id}/start",
            headers=host_headers,
            params={"profile_id": host_profile["id"]},
        )
        check(started.status_code == 200, "房主开局成功")
        check(started.json()["status"] == "playing", "房间进入 playing")

        last_seq = client.get(
            f"/api/v1/rooms/{room_id}/events",
            headers=guest_headers,
            params={"profile_id": guest_profile["id"]},
        ).json()[-1]["seq"]
        with client.websocket_connect(
            f"/ws/rooms/{room_id}?profile_id={guest_profile['id']}"
            f"&last_seq={last_seq}"
        ) as websocket:
            client.post(
                f"/api/v1/rooms/{room_id}/actions",
                headers=host_headers,
                params={"profile_id": host_profile["id"]},
                json={"text": "我检查钟楼门口"},
            )
            pushed = websocket.receive_json()
        check(pushed["kind"] == "event", "WebSocket 推送事件")
        check(pushed["seq"] > last_seq, "WebSocket 只推送新事件")
        check(pushed["channel"] != "dm", "WebSocket 不推送 DM 频道")

        acted = client.post(
            f"/api/v1/rooms/{room_id}/actions",
            headers=guest_headers,
            params={"profile_id": guest_profile["id"]},
            json={"text": "我检查钟楼门口"},
        )
        check(acted.status_code == 200, "玩家二行动成功")
        check(acted.json()["current_member_id"], "行动返回当前成员")

        public_id = _create_public_item(room_id, "钟锤碎片")
        host_items = client.get(
            f"/api/v1/rooms/{room_id}/items",
            headers=host_headers,
            params={"profile_id": host_profile["id"]},
        ).json()["items"]
        guest_items = client.get(
            f"/api/v1/rooms/{room_id}/items",
            headers=guest_headers,
            params={"profile_id": guest_profile["id"]},
        ).json()["items"]
        check(
            any(item["id"] == public_id for item in host_items),
            "房主可见公共关键道具",
        )
        check(
            any(item["id"] == public_id for item in guest_items),
            "玩家二可见公共关键道具",
        )

        used = client.post(
            f"/api/v1/rooms/{room_id}/items/{public_id}/use",
            headers=guest_headers,
            params={"profile_id": guest_profile["id"]},
        )
        check(used.status_code == 200, "玩家二可使用公共关键道具")

        related_id = _create_public_item(room_id, "守夜人的钥匙", node_id="kn_01")
        with db_session() as session:
            repo = GameRepository()
            room = repo.get_room(session, room_id)
            assert room is not None
            state = dict(room.state_json or {})
            state["node_participants"] = {"kn_01": [guest_profile["id"]]}
            repo.update_state(session, room, state)

        host_items = client.get(
            f"/api/v1/rooms/{room_id}/items",
            headers=host_headers,
            params={"profile_id": host_profile["id"]},
        ).json()["items"]
        guest_items = client.get(
            f"/api/v1/rooms/{room_id}/items",
            headers=guest_headers,
            params={"profile_id": guest_profile["id"]},
        ).json()["items"]
        check(
            all(item["id"] != related_id for item in host_items),
            "未参与节点的房主不可见关联道具",
        )
        check(
            any(item["id"] == related_id for item in guest_items),
            "参与节点的玩家二可见关联道具",
        )
        host_use = client.post(
            f"/api/v1/rooms/{room_id}/items/{related_id}/use",
            headers=host_headers,
            params={"profile_id": host_profile["id"]},
        )
        check(host_use.status_code >= 400, "未参与节点的房主不可使用关联道具")
        guest_use = client.post(
            f"/api/v1/rooms/{room_id}/items/{related_id}/use",
            headers=guest_headers,
            params={"profile_id": guest_profile["id"]},
        )
        check(guest_use.status_code == 200, "参与节点的玩家二可使用关联道具")

        events = client.get(
            f"/api/v1/sessions/{room_id}/events", headers=host_headers
        ).json()
        check(
            any(
                event["type"] == "item.used"
                and int((event.get("payload") or {}).get("item_id") or 0) == public_id
                for event in events
            ),
            "公共道具使用写入事件账本",
        )

        reconnected = client.post(
            f"/api/v1/rooms/{room_id}/reconnect",
            headers=guest_headers,
            json={"profile_id": guest_profile["id"]},
        )
        check(reconnected.status_code == 200, "玩家二重连成功")
        check(
            reconnected.json()["view"]["session_id"] == room_id,
            "重连返回同一房间",
        )

        foreign_warehouse = client.get(
            "/api/v1/me/warehouse",
            headers=guest_headers,
            params={"profile_id": host_profile["id"]},
        )
        check(
            foreign_warehouse.status_code == 404,
            "玩家二不能读取房主档案仓库",
        )

        ended = client.post(
            f"/api/v1/rooms/{room_id}/end",
            headers=host_headers,
            params={"profile_id": host_profile["id"]},
        )
        check(ended.status_code == 200, "房主结束房间")
        check(ended.json()["status"] == "ended", "房间状态 ended")

    print("[PASS] CoC 单模式双人回归通过")


if __name__ == "__main__":
    main()
