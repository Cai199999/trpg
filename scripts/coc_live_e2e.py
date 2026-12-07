"""CoC 真实端口回归：HTTP + WebSocket。

前置：
    单模式服务已在 127.0.0.1:8901 运行。

用法：
    .venv/bin/python scripts/coc_live_e2e.py
"""

from __future__ import annotations

import asyncio
import json
import os
import uuid

import httpx
import websockets

BASE_URL = os.environ.get("COC_BASE_URL", "http://127.0.0.1:8901")
WS_URL = os.environ.get("COC_WS_URL", "ws://127.0.0.1:8901")


def check(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(f"[FAIL] {message}")
    print(f"[ok] {message}")


def _register(client: httpx.Client, name: str) -> dict:
    email = f"live-{name}-{uuid.uuid4().hex[:8]}@example.com"
    response = client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "password123", "display_name": name},
    )
    check(response.status_code == 200, f"{name} 注册成功")
    account = response.json()
    check(
        [item["slot"] for item in account["profiles"]] == ["coc"],
        f"{name} 只有 CoC 档案",
    )
    return account


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def _ws_once(
    room_id: int,
    profile_id: int,
    token: str,
    last_seq: int,
    on_ready,
) -> dict:
    url = (
        f"{WS_URL}/ws/rooms/{room_id}?profile_id={profile_id}"
        f"&token={token}&last_seq={last_seq}"
    )
    async with websockets.connect(url) as websocket:
        await on_ready()
        message = json.loads(await asyncio.wait_for(websocket.recv(), timeout=8))
        return message


def main() -> None:
    with httpx.Client(base_url=BASE_URL, timeout=20.0) as client:
        health = client.get("/health")
        check(health.status_code == 200, "健康检查通过")

        me = client.get("/api/v1/me").json()
        check([item["slot"] for item in me["profiles"]] == ["coc"], "只暴露 CoC 档案")

        rulesets = client.get("/api/v1/rulesets").json()["items"]
        check([item["id"] for item in rulesets] == ["coc7e"], "规则只有 coc7e")

        host = _register(client, "房主")
        guest = _register(client, "玩家二")
        host_profile = host["profiles"][0]
        guest_profile = guest["profiles"][0]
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
        check(created.status_code == 200, "真实端口建房成功")
        room_id = created.json()["session_id"]

        joined = client.post(
            f"/api/v1/rooms/{room_id}/join",
            headers=guest_headers,
            json={
                "profile_id": guest_profile["id"],
                "character": {"source": "pregen", "id": "reporter"},
            },
        )
        check(joined.status_code == 200, "玩家二加入成功")
        check(len(joined.json()["members"]) == 2, "房间内两人")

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
        check(started.status_code == 200, "真实端口开局成功")
        check(started.json()["status"] == "playing", "房间进入 playing")

        visible = client.get(
            f"/api/v1/rooms/{room_id}/events",
            headers=guest_headers,
            params={"profile_id": guest_profile["id"]},
        ).json()
        last_seq = visible[-1]["seq"] if visible else 0

        async def trigger_action() -> None:
            response = client.post(
                f"/api/v1/rooms/{room_id}/actions",
                headers=host_headers,
                params={"profile_id": host_profile["id"]},
                json={"text": "我检查钟楼门口"},
            )
            check(response.status_code == 200, "房主真实端口行动成功")

        message = asyncio.run(
            _ws_once(
                room_id,
                guest_profile["id"],
                guest["token"],
                last_seq,
                trigger_action,
            )
        )
        check(message["kind"] == "event", "真实 WebSocket 推送事件")
        check(message["seq"] > last_seq, "真实 WebSocket 只推新事件")
        check(message["channel"] != "dm", "真实 WebSocket 不推 DM 频道")

        reconnected = client.post(
            f"/api/v1/rooms/{room_id}/reconnect",
            headers=guest_headers,
            json={"profile_id": guest_profile["id"]},
        )
        check(reconnected.status_code == 200, "真实端口重连成功")

        own_warehouse = client.get(
            "/api/v1/me/warehouse",
            headers=guest_headers,
            params={"profile_id": guest_profile["id"]},
        )
        check(own_warehouse.status_code == 200, "玩家二读取自己仓库")
        foreign_warehouse = client.get(
            "/api/v1/me/warehouse",
            headers=guest_headers,
            params={"profile_id": host_profile["id"]},
        )
        check(foreign_warehouse.status_code == 404, "玩家二不能读取房主仓库")

        ended = client.post(
            f"/api/v1/rooms/{room_id}/end",
            headers=host_headers,
            params={"profile_id": host_profile["id"]},
        )
        check(ended.status_code == 200, "真实端口结束房间")
        check(ended.json()["status"] == "ended", "房间状态 ended")

    print("[PASS] CoC 真实端口回归通过")


if __name__ == "__main__":
    main()
