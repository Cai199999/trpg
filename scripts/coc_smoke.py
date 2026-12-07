"""CoC 单模式冒烟：独立 SQLite、只暴露 CoC 档案/规则/内容包。

用法：
    .venv/bin/python scripts/coc_smoke.py

不启动端口、不连接共享中间件；用于把 CoC 链路从 DnD/自定义中单独拎出来调试。
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# 必须在导入 app.config / app.main 之前设置。
_TMP = tempfile.TemporaryDirectory(prefix="trpg-coc-smoke-")
os.environ["APP_MODE"] = "coc"
os.environ["MODE_DATABASE_URL"] = f"sqlite:///{Path(_TMP.name) / 'trpg_coc.db'}"
os.environ["LLM_PROVIDER"] = "mock"
os.environ["AGENT_WORKER_ENABLED"] = "false"
os.environ["ANALYTICS_ENABLED"] = "false"

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402


def check(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(f"[FAIL] {message}")
    print(f"[ok] {message}")


def main() -> None:
    with TestClient(app) as client:
        me = client.get("/api/v1/me").json()
        slots = [item["slot"] for item in me["profiles"]]
        check(slots == ["coc"], f"只暴露 CoC 档案：{slots}")
        profile = me["active_profile"]
        check(profile["slot"] == "coc", "活动档案是 CoC")
        profile_id = profile["id"]

        rulesets = client.get("/api/v1/rulesets").json()["items"]
        check(
            [item["id"] for item in rulesets] == ["coc7e"],
            "规则目录只暴露 coc7e",
        )

        packs = client.get("/api/v1/content-packs").json()["items"]
        check(bool(packs), "CoC 内容包可见")
        check(
            all(pack["ruleset_id"] == "coc7e" for pack in packs),
            "内容包目录只有 CoC",
        )

        rejected = client.post(
            "/api/v1/rooms",
            json={
                "profile_id": profile_id,
                "ruleset_id": "dnd5e_srd",
                "content_pack_id": "core_dnd5e_srd",
                "module_id": "the_grey_stone_oath",
                "character": {"source": "pregen", "id": "ranger"},
            },
        )
        check(
            rejected.status_code >= 400,
            f"CoC 进程拒绝 DnD 建房：{rejected.status_code}",
        )
        check(
            rejected.json()["error"]["code"]
            in {"PROFILE_MODE_MISMATCH", "MODE_DEPLOYMENT_MISMATCH"},
            f"拒绝原因是模式不匹配：{rejected.json()['error']['code']}",
        )

        created = client.post(
            "/api/v1/rooms",
            json={
                "profile_id": profile_id,
                "ruleset_id": "coc7e",
                "content_pack_id": "core_coc7e",
                "module_id": "the_thirteenth_bell",
                "character": {"source": "pregen", "id": "reporter"},
            },
        )
        check(created.status_code == 200, "CoC 建房成功")
        room_id = created.json()["session_id"]

        started = client.post(f"/api/v1/rooms/{room_id}/start?profile_id={profile_id}")
        check(started.status_code == 200, "CoC 开局成功")
        check(started.json()["status"] == "playing", "房间进入 playing")

        view = client.post(
            f"/api/v1/rooms/{room_id}/actions?profile_id={profile_id}",
            json={"text": "我检查钟楼的门"},
        )
        check(view.status_code == 200, "CoC 行动成功")
        body = view.json()
        check(bool(body.get("messages")), "行动返回叙事/事件消息")
        sections = {section["id"] for section in body["character_panel"]["sections"]}
        check({"vitals", "conditions", "traits"} <= sections, "面板含状态与特质分区")

        warehouse = client.get(f"/api/v1/me/warehouse?profile_id={profile_id}")
        check(warehouse.status_code == 200, "CoC 档案仓库可访问")
        foreign = client.get("/api/v1/me/warehouse?profile_id=999999")
        check(foreign.status_code == 404, "其他档案仓库被拒绝")

        ended = client.post(f"/api/v1/rooms/{room_id}/end?profile_id={profile_id}")
        check(ended.status_code == 200, "CoC 结束房间成功")
        retained = client.post(
            f"/api/v1/rooms/{room_id}/retain-character",
            json={"profile_id": profile_id},
        )
        check(retained.status_code == 200, "CoC 保留角色成功")
        check(retained.json()["adventure_count"] >= 1, "冒险次数已累计")

    print(
        "[PASS] CoC 单模式冒烟通过："
        + json.dumps({"profile": profile_id, "room": room_id}, ensure_ascii=False)
    )


if __name__ == "__main__":
    main()
