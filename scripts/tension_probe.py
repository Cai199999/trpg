"""100-Endings 张力探针：让模型预测 N 个可能结局，与真实结局比较。

用法：
    python scripts/tension_probe.py \
        --scene scene.txt --actual ending.txt --samples 20

默认 20 次调用，避免误消耗；需要完整 100 次时显式 --samples 100。
只做诊断，不做发布门槛。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.application.story_eval_service import tension_probe_score  # noqa: E402
from app.config import settings  # noqa: E402
from app.infrastructure.llm.base import reasoning_effort_param  # noqa: E402


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="100-Endings 张力探针")
    parser.add_argument("--scene", required=True)
    parser.add_argument("--actual", required=True)
    parser.add_argument("--samples", type=int, default=20)
    parser.add_argument("--model", default="")
    parser.add_argument("--out", default="")
    return parser.parse_args()


def _read(path: str) -> str:
    file = Path(path)
    if file.suffix.lower() == ".json":
        data = json.loads(file.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            turns = data.get("turns") or []
            return "\n".join(
                str(narration)
                for turn in turns
                for narration in (turn.get("narration") or [])
            )
    return file.read_text(encoding="utf-8")


def _predict(scene: str, model: str) -> str:
    payload = {
        "model": model,
        "temperature": 1.0,
        "max_tokens": 120,
        "messages": [
            {
                "role": "system",
                "content": (
                    "你在玩一个跑团故事。根据给出的场景，写一个可能的结局，"
                    "20 字以内，只写结局，不要解释。"
                ),
            },
            {"role": "user", "content": scene[-4000:]},
        ],
        **reasoning_effort_param(),
    }
    with httpx.Client(timeout=60) as client:
        response = client.post(
            f"{settings.deepseek_base_url.rstrip('/')}/chat/completions",
            json=payload,
            headers={
                "Authorization": f"Bearer {settings.deepseek_api_key}",
                "Content-Type": "application/json",
            },
        )
        response.raise_for_status()
        return str(response.json()["choices"][0]["message"]["content"]).strip()


args = parse_args()

if __name__ == "__main__":
    if not settings.deepseek_api_key:
        raise SystemExit("未配置 DEEPSEEK_API_KEY")
    scene = _read(args.scene)
    actual = _read(args.actual)
    model = args.model or settings.deepseek_model
    predictions = [_predict(scene, model) for _ in range(max(1, args.samples))]
    report = {
        "schema_version": "tension_probe.v1",
        "model": model,
        "samples": len(predictions),
        "score": tension_probe_score(actual, predictions),
    }
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
        print(f"[tension] {report['score']['hit_rate']} -> {out}")
    else:
        print(text)
