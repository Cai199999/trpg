"""小 Agent prompt 预算基准：不发网络请求，只测 prompt token 与输出预算。

用法：
    python scripts/agent_bench.py
    python scripts/agent_bench.py --json

覆盖：
- character：角色创建 Agent（CoC 骨架 + 多轮历史裁剪）
- story.generator：故事 draft Agent
- secret.thread：暗线私聊 Agent（含私聊历史裁剪）

主 GM Agent 的分段预算请用 `scripts/prompt_budget.py` 读取真实 TurnSnapshot。
数值是启发式估算（中文约 1 token/字），用于找瓶颈，不作为计费依据。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.application.character_agent_service import CharacterAgentService
from app.application.character_service import CharacterService
from app.application.profile_service import ProfileService
from app.application.secret_thread_service import SecretThreadService
from app.application.story_generator_service import StoryGeneratorService
from app.config import settings
from app.domain.token_budget import estimate_tokens


def _response(request: httpx.Request, content: str) -> httpx.Response:
    return httpx.Response(
        200,
        request=request,
        json={
            "choices": [{"message": {"content": content}}],
            "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
        },
    )


def _capture(module, reply_json: str) -> tuple[list[dict], Any]:
    """把模块里的 httpx.Client 换成 MockTransport，捕获请求 payload。"""
    captured: list[dict] = []
    real_client = httpx.Client

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(json.loads(request.content))
        return _response(request, reply_json)

    def factory(*args: Any, **kwargs: Any) -> httpx.Client:
        kwargs.pop("timeout", None)
        return real_client(transport=httpx.MockTransport(handler))

    original = module.httpx.Client
    module.httpx.Client = factory
    return captured, original


def _tokens_for_chat(payload: dict) -> dict[str, int]:
    messages = payload.get("messages") or []
    system = str(messages[0].get("content", "")) if messages else ""
    user = json.dumps(messages[1:], ensure_ascii=False)
    return {
        "system_tokens": estimate_tokens(system),
        "user_tokens": estimate_tokens(user),
        "total_tokens": estimate_tokens(system) + estimate_tokens(user),
        "max_tokens": int(payload.get("max_tokens") or 0),
    }


def measure_character() -> dict[str, Any]:
    profiles = ProfileService().ensure_profiles()
    coc = next(profile for profile in profiles if profile["slot"] == "coc")
    form = CharacterService().get_form(coc["id"])
    service = CharacterAgentService()
    default_sheet = form.get("base_sheet") or form["default_sheet"]
    system = service._build_system_prompt("coc", default_sheet, form, requirements=None)
    # 模拟一段较长的多轮会话，验证历史裁剪生效。
    messages = [
        {
            "role": "user" if index % 2 else "assistant",
            "content": "我想再调整一下角色。" * 20,
        }
        for index in range(12)
    ]
    slim = service._slim_messages(messages)
    return {
        "agent": "character",
        **{
            "system_tokens": estimate_tokens(system),
            "user_tokens": estimate_tokens(json.dumps(slim, ensure_ascii=False)),
            "max_tokens": settings.llm_character_max_tokens,
        },
    } | {
        "total_tokens": estimate_tokens(system)
        + estimate_tokens(json.dumps(slim, ensure_ascii=False))
    }


def measure_story() -> dict[str, Any]:
    import app.application.story_generator_service as module

    captured, original = _capture(
        module,
        '{"title":"t","premise":"p","opening":"o","beats":["b"]}',
    )
    try:
        StoryGeneratorService().generate_draft(
            ruleset_id="coc7e",
            ruleset_version="1.0",
            character_schema_version="1",
            tags=["cosmic_horror", "dark", "investigation"],
            difficulty="standard",
            duration_min=30,
            seed=7,
        )
    finally:
        module.httpx.Client = original
    return {"agent": "story.generator", **_tokens_for_chat(captured[-1])}


class _FakeRepo:
    """只给 SecretThreadService._private_history 返回一段长私聊。"""

    def list_events(self, session, room_id):
        events = []
        for index in range(12):
            events.append(
                {
                    "type": "gm.message" if index % 2 else "gm.reply",
                    "payload": {
                        "thread_id": "thread_1",
                        "text": "这是一段很长的私聊历史。" * 20,
                    },
                }
            )
        return events


def measure_secret() -> dict[str, Any]:
    import app.application.secret_thread_service as module

    captured, original = _capture(module, '{"reply":"ok","resolved":false}')
    try:
        service = SecretThreadService(repo=_FakeRepo())
        thread = SimpleNamespace(
            public_id="thread_1",
            secret_line="我其实是被钟声选中的祭品，不能让守夜人知道。",
            reason="你听见钟声叫你的名字",
            public_summary="玩家听见钟声后神色异常",
            options_json=["承认", "隐瞒", "撒谎"],
            suggested="隐瞒",
        )
        history = service._private_history(None, SimpleNamespace(id=1), thread)
        service._call_llm(thread, history, "我选择隐瞒")
    finally:
        module.httpx.Client = original
    return {"agent": "secret.thread", **_tokens_for_chat(captured[-1])}


def run() -> list[dict[str, Any]]:
    return [measure_character(), measure_story(), measure_secret()]


def main() -> None:
    parser = argparse.ArgumentParser(description="小 Agent prompt 预算基准")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    args = parser.parse_args()
    rows = run()
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return
    print(f"{'agent':<18} {'system':>7} {'user':>7} {'total':>7} {'max':>6}")
    for row in rows:
        print(
            f"{row['agent']:<18} {row['system_tokens']:>7} "
            f"{row['user_tokens']:>7} {row['total_tokens']:>7} "
            f"{row['max_tokens']:>6}"
        )
    print("\n注：prompt_budget.py 读取主 GM Agent 的真实 TurnSnapshot 分段预算。")


if __name__ == "__main__":
    main()
