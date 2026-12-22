#!/usr/bin/env python3
"""叙事质量中台批量评测/改写入口（Phase 3 起步）。

用法：
  .venv/bin/python scripts/narrative_quality_batch.py \
    --input docs/stories --glob "*.md" \
    --out data/golden/eval/narrative_quality_batch.json [--use-llm] [--rewrite]

未传 --use-llm 时只做确定性快检；传 --use-llm 使用真实模型评测。
--rewrite 仅在 --use-llm 或已注入模型时执行完整“改写 → 复评”闭环。
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def collect_markdown_files(inputs: list[str], pattern: str = "*.md") -> list[Path]:
    files: list[Path] = []
    for raw in inputs:
        path = Path(raw)
        if path.is_dir():
            files.extend(
                sorted(
                    item
                    for item in path.rglob(pattern)
                    if item.is_file() and fnmatch.fnmatch(item.name, pattern)
                )
            )
        elif path.is_file():
            files.append(path)
    deduped: list[Path] = []
    seen: set[Path] = set()
    for item in files:
        resolved = item.resolve()
        if resolved in seen:
            continue
        seen.add(resolved)
        deduped.append(item)
    return deduped


def run_batch(
    files: list[Path],
    *,
    use_llm: bool = False,
    rewrite: bool = False,
) -> dict[str, Any]:
    from app.application.narrative_platform import NarrativeQualityPlatformService

    platform = NarrativeQualityPlatformService()
    rows: list[dict[str, Any]] = []
    for path in files:
        markdown = path.read_text(encoding="utf-8")
        title = path.stem
        try:
            evaluated = platform.evaluate_markdown(
                markdown,
                title=title,
                source="batch_markdown",
                metadata={"file": str(path)},
                use_llm=use_llm,
            )
            row: dict[str, Any] = {
                "file": str(path),
                "status": "ok",
                "evaluation_id": evaluated["evaluation_id"],
                "artifact_id": evaluated["artifact_id"],
                "score": evaluated.get("score"),
                "passed": evaluated.get("passed"),
                "llm_status": (evaluated.get("report") or {}).get("llm", {}).get("status"),
                "findings": len((evaluated.get("report") or {}).get("findings") or []),
                "revision_brief": len(
                    (evaluated.get("report") or {}).get("revision_brief") or []
                ),
                "experiences_stored": evaluated.get("experiences_stored", 0),
            }
            if rewrite:
                revised = platform.rewrite_evaluation(
                    int(evaluated["evaluation_id"]),
                    use_llm=True,
                    evaluation_use_llm=use_llm,
                )
                row["rewrite"] = {
                    "evaluation_id": revised["evaluation_id"],
                    "artifact_id": revised["artifact_id"],
                    "score": revised.get("score"),
                    "passed": revised.get("passed"),
                    "change_summary": (revised.get("rewrite") or {}).get(
                        "change_summary"
                    ),
                }
            rows.append(row)
            print(
                f"[ok] {path} -> eval={row['evaluation_id']} score={row['score']} passed={row['passed']}"
            )
        except Exception as exc:  # noqa: BLE001 - 批量CLI逐文件记录失败
            rows.append(
                {
                    "file": str(path),
                    "status": "error",
                    "error": str(exc)[:400],
                    "error_code": getattr(exc, "code", ""),
                }
            )
            print(f"[FAIL] {path}: {exc}")
    return {
        "phase": "narrative_quality_batch.v1",
        "use_llm": use_llm,
        "rewrite": rewrite,
        "total": len(rows),
        "ok": sum(1 for row in rows if row["status"] == "ok"),
        "failed": sum(1 for row in rows if row["status"] != "ok"),
        "items": rows,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="叙事质量中台批量评测/改写")
    parser.add_argument(
        "--input", action="append", required=True, help="Markdown 文件或目录（可多次）"
    )
    parser.add_argument("--glob", default="*.md", help="目录扫描模式，默认 *.md")
    parser.add_argument("--use-llm", action="store_true", help="调用真实评测模型")
    parser.add_argument("--rewrite", action="store_true", help="评测后执行自动改写并复评")
    parser.add_argument(
        "--out",
        default="data/golden/eval/narrative_quality_batch.json",
        help="汇总 JSON 输出路径",
    )
    args = parser.parse_args(argv)
    files = collect_markdown_files(args.input, args.glob)
    if not files:
        print("[batch] 未找到 Markdown 文件", file=sys.stderr)
        return 1
    report = run_batch(files, use_llm=args.use_llm, rewrite=args.rewrite)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        f"[batch] total={report['total']} ok={report['ok']} failed={report['failed']} -> {out}"
    )
    return 0 if report["failed"] == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
