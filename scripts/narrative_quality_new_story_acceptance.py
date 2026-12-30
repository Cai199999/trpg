#!/usr/bin/env python3
"""用已生效脱敏经验生成一篇新故事，并用叙事质量中台真实模型评测。

用法：
  DATABASE_URL=mysql+pymysql://user:pass@127.0.0.1:3306/trpg_test \
    .venv/bin/python scripts/narrative_quality_new_story_acceptance.py \
      --title "雾港的逆潮钟" --adventure "..." --out-md docs/stories/new_story_雾港的逆潮钟.md \
      --out-report data/golden/eval/narrative_quality_new_story_20261222.json
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import traceback
from pathlib import Path
from types import SimpleNamespace
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.acceptance_db import configure_mysql_env, reset_mysql_schema

configure_mysql_env()


def _build_markdown(story: dict[str, Any], title: str) -> str:
    from scripts.export_room_story_markdown import _render_sheet

    story_for_export = dict(story)
    story_for_export["story_source"] = "generated"
    story_for_export.setdefault("title", title)
    room = SimpleNamespace(
        id=901,
        code="NEWQ01",
        title=title,
        story_source="generated",
        state_json={"play_mode": "investigation"},
    )
    return _render_sheet(room, story_for_export)


def run(
    *,
    title: str,
    adventure: str,
    tags: list[str],
    duration_min: int,
    out_md: Path,
    out_report: Path,
    baseline_evaluation_id: int | None,
) -> dict[str, Any]:
    from app.application.narrative_experience_service import NarrativeExperienceService
    from app.application.narrative_platform import NarrativeQualityPlatformService
    from app.application.story_generator_service import StoryGeneratorService

    started = time.perf_counter()
    context = NarrativeExperienceService().generation_context()
    print(
        f"[new-story] active experiences={context.get('count')} fingerprint={context.get('fingerprint')}",
        flush=True,
    )
    print("[new-story] generating layered story with real model...", flush=True)
    story_started = time.perf_counter()
    story = StoryGeneratorService().generate_layered_story(
        ruleset_id="coc7e",
        ruleset_version="1.0",
        character_schema_version="1.0",
        tags=tags,
        difficulty="standard",
        duration_min=duration_min,
        title=title,
        adventure=adventure,
        play_mode="investigation",
        instantiate=True,
        blueprint_version=1,
        force_layered=True,
    )
    generation_elapsed = round(time.perf_counter() - story_started, 1)
    print(f"[new-story] generated in {generation_elapsed}s", flush=True)
    markdown = _build_markdown(story, title)
    out_md.parent.mkdir(parents=True, exist_ok=True)
    out_md.write_text(markdown, encoding="utf-8")
    runsheet_path = out_report.with_name(out_report.stem + "_runsheet.json")
    runsheet_path.parent.mkdir(parents=True, exist_ok=True)
    runsheet_path.write_text(
        json.dumps(story, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"[new-story] wrote {out_md} ({len(markdown)} chars)", flush=True)

    platform = NarrativeQualityPlatformService()
    print("[new-story] evaluating with real model...", flush=True)
    evaluation_started = time.perf_counter()
    evaluation = platform.evaluate_markdown(
        markdown,
        title=title,
        source="new_story_acceptance",
        metadata={
            "acceptance": "phase4_active_experience_reflow",
            "story_title": title,
            "active_experience_fingerprint": context.get("fingerprint") or "",
            "active_experience_count": context.get("count") or 0,
            "duration_min": duration_min,
            "tags": tags,
            "adventure": adventure,
        },
        use_llm=True,
    )
    evaluation_elapsed = round(time.perf_counter() - evaluation_started, 1)

    baseline = None
    if baseline_evaluation_id:
        try:
            baseline = platform.get_evaluation(baseline_evaluation_id)
        except Exception:
            baseline = None
    report = evaluation.get("report") or {}
    overall = report.get("overall") or {}
    baseline_overall = (
        ((baseline or {}).get("report") or {}).get("overall") or {}
        if baseline
        else {}
    )
    dimensions = ((report.get("llm") or {}).get("dimensions") or {})
    baseline_dimensions = (
        (((baseline or {}).get("report") or {}).get("llm") or {}).get("dimensions") or {}
        if baseline
        else {}
    )
    dimension_deltas = {}
    for key in sorted(set(dimensions) | set(baseline_dimensions)):
        a = dimensions.get(key, {}).get("score") if isinstance(dimensions.get(key), dict) else None
        b = (
            baseline_dimensions.get(key, {}).get("score")
            if isinstance(baseline_dimensions.get(key), dict)
            else None
        )
        dimension_deltas[key] = {
            "baseline": b,
            "new": a,
            "delta": round(float(a) - float(b), 2)
            if isinstance(a, (int, float)) and isinstance(b, (int, float))
            else None,
        }
    pipeline = (story.get("blueprint") or {}).get("pipeline_trace") or []
    result = {
        "schema_version": "narrative_new_story_acceptance.v1",
        "generated_at": __import__("datetime").datetime.now(
            __import__("datetime").timezone.utc
        ).isoformat(timespec="seconds"),
        "title": title,
        "adventure": adventure,
        "tags": tags,
        "duration_min": duration_min,
        "models": {
            "story_generation": "deepseek-flash",
            "evaluation": (report.get("llm") or {}).get("model") or "",
            "rubric_version": report.get("rubric_version") or "",
            "prompt_version": report.get("prompt_version") or "",
        },
        "active_experience_context": {
            "count": context.get("count"),
            "fingerprint": context.get("fingerprint"),
            "constraints": context.get("constraints") or [],
        },
        "generation": {
            "elapsed_seconds": generation_elapsed,
            "markdown_path": str(out_md),
            "runsheet_path": str(runsheet_path),
            "markdown_chars": len(markdown),
            "pipeline_trace": pipeline,
        },
        "evaluation": evaluation,
        "baseline_evaluation": {
            "evaluation_id": baseline_evaluation_id,
            "score": baseline_overall.get("score"),
            "passed": baseline_overall.get("passed"),
            "hard_gate_failed": baseline_overall.get("hard_gate_failed"),
        }
        if baseline
        else None,
        "comparison": {
            "score_delta": round(
                float(overall.get("score")) - float(baseline_overall.get("score")),
                1,
            )
            if isinstance(overall.get("score"), (int, float))
            and isinstance(baseline_overall.get("score"), (int, float))
            else None,
            "dimension_deltas": dimension_deltas,
        },
        "timing": {
            "generation_seconds": generation_elapsed,
            "evaluation_seconds": evaluation_elapsed,
            "total_seconds": round(time.perf_counter() - started, 1),
        },
    }
    out_report.parent.mkdir(parents=True, exist_ok=True)
    out_report.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        f"[new-story] eval={evaluation.get('evaluation_id')} score={overall.get('score')} "
        f"passed={overall.get('passed')} baseline_delta={result['comparison']['score_delta']}",
        flush=True,
    )
    print(f"[new-story] report -> {out_report}", flush=True)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="新故事生成与叙事质量评测验收")
    parser.add_argument("--title", required=True)
    parser.add_argument("--adventure", required=True)
    parser.add_argument("--tag", action="append", default=None)
    parser.add_argument("--duration-min", type=int, default=30)
    parser.add_argument("--out-md", required=True)
    parser.add_argument("--out-report", required=True)
    parser.add_argument("--baseline-evaluation-id", type=int, default=1)
    args = parser.parse_args(argv)
    try:
        reset_mysql_schema()
        run(
            title=args.title,
            adventure=args.adventure,
            tags=args.tag or ["ocean", "investigation", "dark"],
            duration_min=args.duration_min,
            out_md=Path(args.out_md),
            out_report=Path(args.out_report),
            baseline_evaluation_id=args.baseline_evaluation_id,
        )
    except Exception:
        traceback.print_exc()
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
