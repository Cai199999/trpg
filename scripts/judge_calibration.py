"""LLM Judge 人类校准工具。

用法：
    # 1) 准备 pairs.json（见 data/golden/judge/pairs.example.json）
    python scripts/judge_calibration.py --export data/golden/judge/pairs.json \
        --out data/golden/judge/session-20261210 --seed 7

    # 2) 两名评审填写 session-.../ratings.csv 的 winner 列（A/B/tie）

    # 3) 统计人类一致性与（可选）LLM Judge 对齐度
    python scripts/judge_calibration.py --score data/golden/judge/session-20261210
    python scripts/judge_calibration.py --score ... --with-llm

目标：只校准相对排序，不做绝对分。
"""

from __future__ import annotations

import argparse
import csv
import json
import random
import sys
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.application.story_judge_service import (  # noqa: E402
    DIMENSIONS,
    judge_pairwise,
    render_story_for_judge,
)

CSV_FIELDS = [
    "pair_id",
    "rater",
    "winner",
    "suggestion",
    *[item["id"] for item in DIMENSIONS],
]
SCORE_FIELDS = ["overall", *[item["id"] for item in DIMENSIONS]]
SCORE_CSV_FIELDS = ["pair_id", "rater", "side", *SCORE_FIELDS]
RUBRIC_1TO5 = """# 人工盲评 1–5 分说明（仅盲评阶段使用）

请只阅读 `blind_pairs.json`（或 `review.html`）中的 A/B 故事，不要查看 `mapping.json`。
每对故事分别给 A 和 B 打分（1–5 整数），填写 `ratings_1to5.csv` 或另存为 `ratings_1to5_<rater>.csv`。

评分维度：

1. overall（整体故事质量）：1=难以成篇；3=可读但普通；5=完整、有吸引力、愿意继续读。
2. coherence（连贯性）：事件因果是否自洽、前后是否接得上。
3. consistency（一致性）：是否与已建立事实、角色、场景和世界规则一致，不跳戏。
4. relevance（相关性与指令遵循）：是否回应玩家行动与当前场景，不跑题。
5. engagement（吸引力）：是否让人想继续行动/继续读。
6. empathy（共情）：角色是否有可理解的动机与情感联结。
7. surprise（惊喜感）：转折是否合理但出乎意料。
8. complexity（复杂性）：情节与角色层次是否丰富而不混乱。
9. character_development（角色发展）：角色是否有选择、代价与变化。
10. surprise/character_development 之外的维度如不适用可留空，但 overall 必填。
11. world_atmosphere（世界与氛围）：设定是否可信，世界是否对行动有回应。

判分建议：
- 1=明显缺陷；2=较弱；3=合格；4=较好；5=很好；
- 不要因为篇幅长短、辞藻华丽或单个句子漂亮而忽略因果、一致性和沉浸感；
- 先完成相对偏好（`ratings.csv` 的 winner），再填分项分数。

注意：LLM Judge 只用于相对排序辅助，不替代人工评审；人工分项样本不足时只报告原始均分与样本数，不做可靠性结论。
"""


def _valid_score(value: Any) -> int | None:
    try:
        number = int(float(str(value).strip()))
    except (TypeError, ValueError):
        return None
    return number if 1 <= number <= 5 else None


def _read_score_rows(path: Path) -> list[dict[str, Any]]:
    files = [path] if path.exists() else []
    files.extend(
        item
        for item in sorted(path.parent.glob("ratings_1to5*.csv"))
        if item != path
    )
    rows: list[dict[str, Any]] = []
    for file in files:
        with file.open(encoding="utf-8", newline="") as handle:
            for row in csv.DictReader(handle):
                pair_id = str(row.get("pair_id") or "").strip()
                side = str(row.get("side") or "").strip().upper()
                if not pair_id or side not in {"A", "B"}:
                    continue
                scores = {
                    field: _valid_score(row.get(field))
                    for field in SCORE_FIELDS
                }
                if not any(value is not None for value in scores.values()):
                    continue
                rows.append(
                    {
                        "pair_id": pair_id,
                        "rater": str(row.get("rater") or "").strip(),
                        "side": side,
                        "scores": scores,
                    }
                )
    return rows


def _summarize_scores(rows: list[dict[str, Any]]) -> dict[str, Any]:
    summary: dict[str, Any] = {
        "rated_rows": len(rows),
        "pairs_with_scores": 0,
        "raters": sorted({row["rater"] for row in rows if row["rater"]}),
        "fields": {},
    }
    by_pair: dict[str, set[str]] = {}
    for row in rows:
        by_pair.setdefault(row["pair_id"], set()).add(row["side"])
    summary["pairs_with_scores"] = sum(
        1 for sides in by_pair.values() if {"A", "B"} <= sides
    )
    for field in SCORE_FIELDS:
        per_side: dict[str, list[int]] = {"A": [], "B": []}
        for row in rows:
            value = row["scores"].get(field)
            if value is not None:
                per_side[row["side"]].append(value)
        if per_side["A"] or per_side["B"]:
            summary["fields"][field] = {
                "A_mean": (
                    round(sum(per_side["A"]) / len(per_side["A"]), 2)
                    if per_side["A"]
                    else None
                ),
                "B_mean": (
                    round(sum(per_side["B"]) / len(per_side["B"]), 2)
                    if per_side["B"]
                    else None
                ),
                "A_n": len(per_side["A"]),
                "B_n": len(per_side["B"]),
            }
    return summary


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="LLM Judge 人类校准")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--export", metavar="PAIRS_JSON")
    action.add_argument("--score", metavar="SESSION_DIR")
    parser.add_argument("--out", default="")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--with-llm", action="store_true")
    return parser.parse_args()


def load_story(path: str) -> str:
    file = Path(path)
    text = file.read_text(encoding="utf-8")
    if file.suffix.lower() in {".json", ".jsonl"}:
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            return text
        return render_story_for_judge(data)
    return text


def export_pairs(pairs_path: str, out_dir: str, seed: int = 7) -> dict[str, Any]:
    """导出随机 A/B 顺序的盲评包；真实顺序只写 mapping.json。"""
    data = json.loads(Path(pairs_path).read_text(encoding="utf-8"))
    pairs = data.get("pairs") if isinstance(data, dict) else None
    if not isinstance(pairs, list) or not pairs:
        raise SystemExit("pairs.json 必须包含非空 pairs 数组")
    rng = random.Random(seed)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    blind: list[dict[str, Any]] = []
    mapping: dict[str, Any] = {}
    for index, item in enumerate(pairs):
        pair_id = str(item.get("id") or f"pair_{index + 1:02d}")
        context = str(item.get("context") or "")
        story_x = load_story(str(item["a"]))
        story_y = load_story(str(item["b"]))
        swap = rng.random() < 0.5
        story_a, story_b = (story_y, story_x) if swap else (story_x, story_y)
        blind.append(
            {
                "pair_id": pair_id,
                "context": context,
                "story_a": story_a,
                "story_b": story_b,
            }
        )
        mapping[pair_id] = {
            "a": str(item["b"] if swap else item["a"]),
            "b": str(item["a"] if swap else item["b"]),
            "source_a": str(item["a"]),
            "source_b": str(item["b"]),
            "context": context,
        }
    (out / "blind_pairs.json").write_text(
        json.dumps({"pairs": blind}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (out / "mapping.json").write_text(
        json.dumps(mapping, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    with (out / "ratings.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS)
        writer.writeheader()
        for row in blind:
            writer.writerow(
                {
                    "pair_id": row["pair_id"],
                    "rater": "",
                    "winner": "",
                    "suggestion": "",
                    **{item["id"]: "" for item in DIMENSIONS},
                }
            )
    with (out / "ratings_1to5.csv").open(
        "w", encoding="utf-8", newline=""
    ) as handle:
        writer = csv.DictWriter(handle, fieldnames=SCORE_CSV_FIELDS)
        writer.writeheader()
        for row in blind:
            for side in ("A", "B"):
                writer.writerow(
                    {
                        "pair_id": row["pair_id"],
                        "rater": "",
                        "side": side,
                        **{field: "" for field in SCORE_FIELDS},
                    }
                )
    (out / "rubric-1to5.md").write_text(RUBRIC_1TO5, encoding="utf-8")
    return {
        "pairs": len(blind),
        "out": str(out),
        "files": [
            "blind_pairs.json",
            "mapping.json",
            "ratings.csv",
            "ratings_1to5.csv",
            "rubric-1to5.md",
        ],
    }


def _read_ratings(path: Path) -> list[dict[str, str]]:
    """读取 ratings.csv 以及网页导出的 ratings_<rater>.csv。"""
    files = [path] if path.exists() else []
    files.extend(
        item for item in sorted(path.parent.glob("ratings*.csv")) if item != path
    )
    rows: dict[tuple[str, str], dict[str, str]] = {}
    for file in files:
        with file.open(encoding="utf-8", newline="") as handle:
            for row in csv.DictReader(handle):
                rater = str(row.get("rater") or "").strip()
                if rater:
                    rows[(str(row.get("pair_id") or ""), rater)] = dict(row)
    store_path = path.parent / "ratings_store.json"
    if store_path.exists():
        try:
            store = json.loads(store_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            store = {}
        if isinstance(store, dict):
            for pair_id, votes in store.items():
                if not isinstance(votes, dict):
                    continue
                for rater, value in votes.items():
                    if not isinstance(value, dict):
                        continue
                    rows[(str(pair_id), str(rater))] = {
                        "pair_id": str(pair_id),
                        "rater": str(rater),
                        "winner": str(value.get("winner") or ""),
                        "suggestion": str(value.get("suggestion") or ""),
                    }
    return list(rows.values())


def _majority(values: list[str]) -> str:
    counts = {key: values.count(key) for key in ("A", "B", "tie")}
    if not values:
        return "tie"
    best = max(counts.values())
    winners = [key for key, count in counts.items() if count == best]
    return winners[0] if len(winners) == 1 else "tie"


def _agreement(left: list[str], right: list[str]) -> float:
    if not left:
        return 0.0
    return round(
        sum(1 for a, b in zip(left, right) if a == b) / len(left),
        3,
    )


def _inter_rater_agreement(by_pair: dict[str, list[dict[str, str]]]) -> float:
    """同一对样本上，任意两名评审 winner 一致的比例。"""
    scores: list[float] = []
    for rows in by_pair.values():
        values = [
            str(row.get("winner") or "").strip()
            for row in rows
            if str(row.get("winner") or "").strip() in {"A", "B", "tie"}
        ]
        if len(values) < 2:
            continue
        pairs = 0
        same = 0
        for index, left in enumerate(values):
            for right in values[index + 1 :]:
                pairs += 1
                same += 1 if left == right else 0
        if pairs:
            scores.append(same / pairs)
    return round(sum(scores) / len(scores), 3) if scores else 0.0


def score_ratings(
    session_dir: str,
    *,
    judge: Callable[[list[dict[str, str]]], str] | None = None,
) -> dict[str, Any]:
    root = Path(session_dir)
    blind = json.loads((root / "blind_pairs.json").read_text(encoding="utf-8"))["pairs"]
    ratings = _read_ratings(root / "ratings.csv")
    by_pair: dict[str, list[dict[str, str]]] = {}
    for row in ratings:
        by_pair.setdefault(str(row["pair_id"]), []).append(row)

    human: list[str] = []
    llm: list[str] = []
    pair_rows = []
    for item in blind:
        pair_id = str(item["pair_id"])
        rows = by_pair.get(pair_id, [])
        values = [str(row.get("winner") or "").strip() for row in rows]
        values = [value for value in values if value in {"A", "B", "tie"}]
        human_winner = _majority(values)
        human.append(human_winner)
        row = {
            "pair_id": pair_id,
            "human": human_winner,
            "votes": values,
            "raters": len(values),
        }
        if judge is not None:
            verdict = judge_pairwise(
                judge,
                item["story_a"],
                item["story_b"],
                context=str(item.get("context") or ""),
                balanced=True,
            )
            llm.append(str(verdict["overall"]))
            row["llm"] = verdict["overall"]
        pair_rows.append(row)
    report = {
        "schema_version": "judge_calibration.v1",
        "pairs": len(blind),
        "human_votes": len(ratings),
        "human_agreement": _inter_rater_agreement(by_pair),
        "rows": pair_rows,
        "score_summary": _summarize_scores(
            _read_score_rows(root / "ratings_1to5.csv")
        ),
    }
    if judge is not None and llm:
        report["llm_agreement"] = _agreement(human, llm)
        report["llm_vs_human"] = [
            {"pair_id": row["pair_id"], "human": row["human"], "llm": row.get("llm")}
            for row in pair_rows
        ]
    return report


def _http_judge(messages: list[dict[str, str]]) -> str:
    import httpx

    from app.config import settings
    from app.infrastructure.llm.base import reasoning_effort_param

    if not settings.deepseek_api_key:
        raise SystemExit("未配置 DEEPSEEK_API_KEY")
    payload = {
        "model": settings.deepseek_model,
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


if __name__ == "__main__":
    args = parse_args()
    if args.export:
        out = args.out or str(Path(args.export).with_suffix(""))
        print(json.dumps(export_pairs(args.export, out, args.seed), ensure_ascii=False))
    else:
        report = score_ratings(
            args.score,
            judge=_http_judge if args.with_llm else None,
        )
        print(json.dumps(report, ensure_ascii=False, indent=2))
