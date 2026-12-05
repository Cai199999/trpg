"""把真实 CoC 跑团字幕整理成故事 Agent 的黄金数据集。

用法：
    python scripts/build_coc_golden.py --raw-dir data/golden/coc/raw

输入：SRT 字幕文件（本地保存，不随仓库分发）。
输出：
- normalized/<bvid>.jsonl：逐段对话，含时间、启发式角色/类型；
- stats/<bvid>.json：结构统计，可用于与 AI GM 的生成结果对比；
- manifest.json：来源、时长、统计摘要与版权说明。

说明：字幕来自公开视频，版权归原作者；原始字幕与逐段全文仅本地使用，
不提交到 Git。仓库只提交脚本、manifest 与结构统计。
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any

SOURCE_META = {
    "BV11AUdYFECD": {
        "title": "【冷杉下的低语】COC 真人跑团 01",
        "up": "二蛋和二妞",
        "duration_s": 1752,
        "url": "https://www.bilibili.com/video/BV11AUdYFECD",
    },
    "BV1V24y177sX": {
        "title": "【COC跑团】低电【路易斯安那系列·上篇·完结合集】",
        "up": "歌味觉死",
        "duration_s": 10077,
        "url": "https://www.bilibili.com/video/BV1V24y177sX",
    },
    "BV14yxk6YEd2": {
        "title": "【coc跑团replay】大幕山 民俗微恐 已完结",
        "up": "凉拌西红柿上面撒糖",
        "duration_s": 8128,
        "url": "https://www.bilibili.com/video/BV14yxk6YEd2",
    },
}

TIME_RE = re.compile(r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)")
CHECK_WORDS = ("检定", "掷", "投", "骰", "大成功", "大失败", "理智", "SAN")
NPC_WORDS = ("说道", "说：", "低声", "回答", "喊道", "问道", "笑了笑")
HOOK_WORDS = ("突然", "就在这时", "门外", "身后", "远处", "你听见", "你看到")


def parse_srt(path: Path) -> list[dict[str, Any]]:
    text = path.read_text(encoding="utf-8", errors="ignore").replace("\r\n", "\n")
    cues: list[dict[str, Any]] = []
    for block in re.split(r"\n\s*\n", text):
        lines = [line.strip() for line in block.split("\n") if line.strip()]
        if not lines:
            continue
        time_match = None
        time_index = -1
        for index, line in enumerate(lines):
            match = TIME_RE.search(line)
            if match:
                time_match = match
                time_index = index
                break
        if time_match is None:
            continue
        start = (
            int(time_match.group(1)) * 3600
            + int(time_match.group(2)) * 60
            + int(time_match.group(3))
            + int(time_match.group(4)) / 1000
        )
        end = (
            int(time_match.group(5)) * 3600
            + int(time_match.group(6)) * 60
            + int(time_match.group(7))
            + int(time_match.group(8)) / 1000
        )
        body = "".join(lines[time_index + 1 :]).strip()
        if body:
            cues.append({"start": start, "end": end, "text": body})
    return cues


def classify(text: str) -> str:
    if any(word in text for word in CHECK_WORDS):
        return "check"
    if any(word in text for word in NPC_WORDS):
        return "npc"
    if text.startswith(("我", "我们", "咱们")):
        return "player"
    if text.startswith(("你", "你们")):
        return "gm"
    if "？" in text or "?" in text:
        return "question"
    return "other"


def group_segments(
    cues: list[dict[str, Any]], *, gap_s: float = 2.0, max_chars: int = 80
) -> list[dict[str, Any]]:
    segments: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for cue in cues:
        if current is None:
            current = {
                "start": cue["start"],
                "end": cue["end"],
                "text": cue["text"],
            }
            continue
        gap = cue["start"] - current["end"]
        if gap > gap_s or len(current["text"]) + len(cue["text"]) > max_chars:
            segments.append(current)
            current = {
                "start": cue["start"],
                "end": cue["end"],
                "text": cue["text"],
            }
        else:
            current["end"] = cue["end"]
            current["text"] += cue["text"]
    if current is not None:
        segments.append(current)
    for index, segment in enumerate(segments):
        segment["index"] = index
        segment["kind"] = classify(segment["text"])
    return segments


def build_stats(segments: list[dict[str, Any]], duration_s: float) -> dict[str, Any]:
    counts: dict[str, int] = {}
    for segment in segments:
        counts[segment["kind"]] = counts.get(segment["kind"], 0) + 1
    total = len(segments) or 1
    checks = counts.get("check", 0)
    return {
        "duration_s": round(duration_s, 1),
        "duration_min": round(duration_s / 60, 1),
        "segments": len(segments),
        "chars": sum(len(segment["text"]) for segment in segments),
        "kind_counts": counts,
        "kind_ratio": {
            key: round(value / total, 3) for key, value in sorted(counts.items())
        },
        "checks": checks,
        "checks_per_10min": round(checks / max(duration_s / 600, 1), 2),
        "question_rate": round(
            sum(
                1
                for segment in segments
                if "？" in segment["text"] or "?" in segment["text"]
            )
            / total,
            3,
        ),
        "hook_rate": round(
            sum(
                1
                for segment in segments
                if any(word in segment["text"] for word in HOOK_WORDS)
            )
            / total,
            3,
        ),
        "avg_segment_chars": round(
            sum(len(segment["text"]) for segment in segments) / total, 1
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--raw-dir",
        default="data/golden/coc/raw",
        help="存放 BVID.srt 的目录",
    )
    parser.add_argument(
        "--output-dir",
        default="data/golden/coc",
        help="输出目录",
    )
    args = parser.parse_args()

    raw_dir = Path(args.raw_dir)
    output_dir = Path(args.output_dir)
    normalized_dir = output_dir / "normalized"
    stats_dir = output_dir / "stats"
    normalized_dir.mkdir(parents=True, exist_ok=True)
    stats_dir.mkdir(parents=True, exist_ok=True)

    manifest: dict[str, Any] = {
        "dataset": "coc-real-play-golden",
        "version": 1,
        "license_note": (
            "字幕来自公开 B 站视频，版权归原作者；"
            "raw/normalized 仅本地研究使用，不随仓库分发。"
        ),
        "sources": [],
    }

    for srt_path in sorted(raw_dir.glob("*.srt")):
        bvid = srt_path.stem
        meta = SOURCE_META.get(
            bvid,
            {
                "title": bvid,
                "up": "",
                "duration_s": 0,
                "url": f"https://www.bilibili.com/video/{bvid}",
            },
        )
        cues = parse_srt(srt_path)
        if not cues:
            print(f"[skip] no cues: {srt_path}")
            continue
        segments = group_segments(cues)
        duration_s = meta["duration_s"] or cues[-1]["end"]
        stats = build_stats(segments, duration_s)

        with (normalized_dir / f"{bvid}.jsonl").open("w", encoding="utf-8") as handle:
            for segment in segments:
                handle.write(
                    json.dumps(
                        {
                            "source": bvid,
                            "index": segment["index"],
                            "start_s": round(segment["start"], 2),
                            "end_s": round(segment["end"], 2),
                            "kind": segment["kind"],
                            "text": segment["text"],
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )
        (stats_dir / f"{bvid}.json").write_text(
            json.dumps(stats, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        manifest["sources"].append(
            {
                "bvid": bvid,
                "title": meta["title"],
                "up": meta["up"],
                "duration_s": meta["duration_s"],
                "url": meta["url"],
                "stats_file": f"stats/{bvid}.json",
                "normalized_file": f"normalized/{bvid}.jsonl",
                "stats": stats,
            }
        )
        print(
            f"[ok] {bvid}: {len(cues)} cues -> {len(segments)} segments, "
            f"{stats['checks']} checks"
        )

    (output_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"[done] {output_dir / 'manifest.json'}")


if __name__ == "__main__":
    main()
