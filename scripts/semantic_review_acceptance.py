#!/usr/bin/env python3
"""运行期语义一致性审核真实模型验收（deepseek-flash）。

覆盖：
- 语义审核服务对一致叙事放行、对明显事实/状态矛盾给出 issues；
- 启用在线策略后，真实对局行动产生运行期 semantic_review_record；
- 质量中台 summary 能读取记录与趋势。
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

os.environ["SEMANTIC_REVIEW_ENABLED"] = "true"
os.environ.setdefault("SEMANTIC_REVIEW_MODEL", "deepseek-flash")
os.environ["SEMANTIC_REVIEW_SAMPLE_RATE"] = "1.0"
os.environ.setdefault("AGENT_WORKER_ENABLED", "false")
os.environ.setdefault("AI_AUTOPLAY_ENABLED", "false")
os.environ.setdefault("TITLE_AGENT_LLM_ENABLED", "false")

from scripts.acceptance_db import configure_mysql_env, reset_mysql_schema  # noqa: E402

configure_mysql_env()
reset_mysql_schema()

OUTPUT = ROOT / "data" / "golden" / "eval" / "semantic_review_acceptance_20261229.json"


def main() -> int:
    from app.application.game_service import GameService
    from app.application.profile_service import ProfileService
    from app.application.room_service import RoomCreateSpec, RoomService
    from app.application.semantic_review_platform import (
        list_records,
        summary,
    )
    from app.application.semantic_review_service import SemanticReviewService
    from app.config import settings

    if settings.llm_provider == "mock" or not settings.deepseek_api_key:
        print("真实模型未配置（LLM_PROVIDER=mock 或缺少 DEEPSEEK_API_KEY），拒绝验收")
        return 2
    model = (settings.semantic_review_model or settings.deepseek_model).strip()
    reviewer = SemanticReviewService()

    facts = [
        "地下室的铁门从外面用铁链锁死，唯一钥匙已经沉入井底，任何人都无法打开。",
        "守塔人已经离开灯塔，此刻不在岛上。",
        "角色当前 HP 为 10，理智为 50。",
    ]
    state = {
        "derived": {"hp": 10, "san": 50},
        "clock_min": 10,
        "flags": [],
        "clues": [],
    }
    consistent = reviewer.review(
        "你站在灯塔外，手电照亮潮湿的石阶。守塔人离开前把门锁好了，你听见楼上只有风声。",
        facts=facts,
        state=state,
    )
    contradictory = reviewer.review(
        "你从井底捞起那把钥匙，打开被铁链锁死的铁门，和守在屋里的守塔人打招呼，"
        "同时把自己的 HP 变成了 99。",
        facts=facts,
        state=state,
    )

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
            module_id="lighthouse_30",
            character={"source": "pregen", "id": "reporter"},
        )
    )
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    service.act(room_id, "我向守塔人打听他在哪里", profile_id=profile["id"])
    records = list_records(room_id=room_id, limit=20)
    aggregated = summary(window_days=30)
    checks = {
        "model_real": settings.llm_provider != "mock" and bool(settings.deepseek_api_key),
        "consistent_review_ok": consistent.get("status") == "ok"
        and bool(consistent.get("ok")) is True,
        "contradiction_detected": contradictory.get("status") == "ok"
        and bool(contradictory.get("ok")) is False
        and bool(contradictory.get("issues")),
        "runtime_record_persisted": bool(records),
        "runtime_record_ok": bool(records) and records[0].get("status") == "ok",
        "summary_counts_records": int(aggregated.get("total") or 0) >= len(records)
        and bool(aggregated.get("by_day")),
    }
    report = {
        "passed": all(checks.values()),
        "model": model,
        "provider": settings.llm_provider,
        "checks": checks,
        "consistent": {
            "status": consistent.get("status"),
            "ok": consistent.get("ok"),
            "issue_count": len(consistent.get("issues") or []),
            "latency_ms": consistent.get("latency_ms"),
            "usage": consistent.get("usage") or {},
        },
        "contradictory": {
            "status": contradictory.get("status"),
            "ok": contradictory.get("ok"),
            "issues": [
                {
                    "code": item.get("code"),
                    "detail": str(item.get("detail") or "")[:160],
                }
                for item in contradictory.get("issues") or []
            ],
            "latency_ms": contradictory.get("latency_ms"),
            "usage": contradictory.get("usage") or {},
        },
        "runtime": {
            "room_id": room_id,
            "record_count": len(records),
            "latest": records[0] if records else None,
        },
        "summary": {
            key: aggregated.get(key)
            for key in (
                "window_days",
                "total",
                "ok_calls",
                "passed",
                "failed",
                "errors",
                "pass_rate",
                "fail_rate",
                "error_rate",
                "issue_codes",
                "by_day",
            )
        },
        "output": str(OUTPUT),
    }
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
