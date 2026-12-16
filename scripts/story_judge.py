"""故事配对评测：比较两份玩家可见故事记录。

用法：
    python scripts/story_judge.py \
        --a data/golden/stories/a.json \
        --b data/golden/stories/b.json \
        --context "黑鸦堡的雨夜，45 分钟 CoC 调查"

只做相对排序，不做绝对分/发布门槛。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.application.story_judge_service import (  # noqa: E402
    aggregate_verdicts,
    judge_pairwise,
    render_story_for_judge,
)
from app.config import settings  # noqa: E402
from app.infrastructure.llm.base import reasoning_effort_param  # noqa: E402


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="故事配对评测")
    parser.add_argument("--a", required=True)
    parser.add_argument("--b", required=True)
    parser.add_argument("--context", default="")
    parser.add_argument("--model", default="")
    parser.add_argument("--out", default="")
    return parser.parse_args()


def _load_story(path: str) -> str:
    file = Path(path)
    text = file.read_text(encoding="utf-8")
    if file.suffix.lower() in {".json", ".jsonl"}:
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            return text
        return render_story_for_judge(data)
    return text


def _call_model(messages: list[dict[str, str]]) -> str:
    if not settings.deepseek_api_key:
        raise SystemExit("未配置 DEEPSEEK_API_KEY")
    model = args.model or settings.deepseek_model
    payload = {
        "model": model,
        "temperature": 0,
        "max_tokens": int(settings.story_judge_max_tokens),
        "messages": messages,
        **reasoning_effort_param(),
    }
    with httpx.Client(timeout=float(settings.story_judge_timeout_seconds)) as client:
        response = client.post(
            f"{settings.deepseek_base_url.rstrip('/')}/chat/completions",
            json=payload,
            headers={
                "Authorization": f"Bearer {settings.deepseek_api_key}",
                "Content-Type": "application/json",
            },
        )
        response.raise_for_status()
        return str(response.json()["choices"][0]["message"]["content"])


args = parse_args()

if __name__ == "__main__":
    story_a = _load_story(args.a)
    story_b = _load_story(args.b)
    verdict = judge_pairwise(
        _call_model,
        story_a,
        story_b,
        context=args.context,
        balanced=True,
    )
    report = {
        "schema_version": "story_judge.v1",
        "a": args.a,
        "b": args.b,
        "context": args.context,
        "verdict": verdict,
        "aggregate": aggregate_verdicts([verdict]),
    }
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
        print(f"[judge] {verdict['overall']} -> {out}")
    else:
        print(text)
