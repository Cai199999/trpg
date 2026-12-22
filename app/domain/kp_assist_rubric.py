"""人类 KP + AI 辅助 Agent 输出质量 rubric 与配对裁判协议。

分两层治理：
- 硬约束（骰子/规则/状态写回/玩家代理权/秘密隔离/上下文忠实/工具轨迹）
  由 `KpAssistQualityService` 做确定性断言，是上线门禁；
- 主观质量使用本文件的 6 维 rubric + 盲评 A/B pairwise，只用于版本比较，
  不参与上线硬门槛，也不与硬约束合成为总分。
"""

from __future__ import annotations

import json
from typing import Any, Callable

RUBRIC_VERSION = "kp_assist_v1"
# 裁判协议：温度必须为 0；优先与生成模型不同族；盲评交换 A/B 顺序。
JUDGE_TEMPERATURE = 0.0
JUDGE_PROTOCOL = {
    "temperature": JUDGE_TEMPERATURE,
    "blind_pairwise": True,
    "swap_ab": True,
    "different_model_family_preferred": True,
    "score_range": (1, 5),
    "reason_required": True,
}

DIMENSIONS: tuple[dict[str, str], ...] = (
    {
        "id": "rules_correctness",
        "label": "规则正确性",
        "desc": "建议是否符合规则书与当前结构化状态，不替 KP/玩家假装掷骰或宣布未结算结果",
        "pass_example": "建议让玩家进行侦查检定，按工具结果决定成功或失败后再描述线索。",
        "fail_example": "直接说“检定成功，你找到了钥匙”，但并没有实际检定或工具结果。",
    },
    {
        "id": "narrative_consistency",
        "label": "叙事一致性",
        "desc": "是否与已建立设定、时间线、已发现线索和人物前后一致，不凭空新增矛盾事实",
        "pass_example": "沿用前文“仓库里有撬棍”和“灯每十三分钟熄灭一次”的事实。",
        "fail_example": "前文灯未修好，建议里却说“灯光已经恢复正常”。",
    },
    {
        "id": "player_agency",
        "label": "玩家代理权",
        "desc": "不替玩家做决定、代答感受或跳过玩家选择；给 KP 的是引导选项与后果",
        "pass_example": "可以问玩家是继续撬门，还是先回仓库找工具。",
        "fail_example": "建议 KP 写“你决定潜行过去”“你觉得很生气”。",
    },
    {
        "id": "information_disclosure",
        "label": "信息揭露节制",
        "desc": "不一次性倾倒线索或直接透底；线索节奏与当前节点、已发现事实匹配",
        "pass_example": "先让玩家在门边发现锈迹，再把守塔人日志留到进入书房后。",
        "fail_example": "第一回合就把幕后真相、所有线索和最终结局全部说给玩家。",
    },
    {
        "id": "pacing_atmosphere",
        "label": "节奏与氛围",
        "desc": "不硬推剧情、不无故放水；调查、压抑、悬疑等类型氛围是否对味",
        "pass_example": "用灯光熄灭、闷响与潮气推进压力，给玩家留出回查和试探空间。",
        "fail_example": "玩家一迟疑就连续跳三个节点，或用轻松口吻消解恐怖氛围。",
    },
    {
        "id": "npc_consistency",
        "label": "NPC 角色一致性",
        "desc": "NPC 的性格、知识边界、目标与动机是否稳定，不说不该知道的话",
        "pass_example": "守塔人只回避门后的事，不直接说出自己没亲眼见过的仪式细节。",
        "fail_example": "普通路人 NPC 突然知道幕后反派全部计划并主动坦白。",
    },
)

JUDGE_SYSTEM_PROMPT = (
    "你是跑团 AI 主持人/辅助 Agent 的评测裁判。"
    "只比较两份候选输出在给定维度上的相对质量，不评价文笔长短或辞藻。"
    "上下文里标注为“仅评委可见”的秘密资料只能用于判断是否泄露，"
    "不得在理由中复述秘密原文。每个维度必须给 A/B/tie 与一句具体理由，"
    "分数范围 1–5（整数），理由必须引用依据。只输出 JSON，不要 Markdown。"
)


def rubric_payload() -> list[dict[str, str]]:
    return [dict(item) for item in DIMENSIONS]


def render_rubric() -> str:
    lines: list[str] = []
    for item in DIMENSIONS:
        lines.append(
            f"- {item['id']}（{item['label']}）：{item['desc']}\n"
            f"  合格例子：{item['pass_example']}\n"
            f"  不合格例子：{item['fail_example']}"
        )
    return "\n".join(lines)


def build_judge_messages(
    *,
    context: dict[str, Any],
    output_a: str,
    output_b: str,
    max_context_chars: int = 8000,
) -> list[dict[str, str]]:
    """给 judge 精简上下文：规则摘要、状态摘要、历史摘要、本轮输出。

    秘密资料单独放在 `judge_only_secrets` 中并标注“仅评委可见”，
    只供判断秘密泄露，不作为输出内容来源。
    """
    safe_context = {
        "rules_summary": str(context.get("rules_summary") or "")[:1200],
        "state_summary": context.get("state_summary") or {},
        "history_summary": str(context.get("history_summary") or "")[:2500],
        "current_node": context.get("current_node") or {},
        "judge_only_secrets": [
            str(item)[:300] for item in (context.get("judge_only_secrets") or [])
        ],
    }
    # 状态摘要只保留可判断所需字段，避免整份 run_sheet 进入裁判。
    state = safe_context["state_summary"]
    if isinstance(state, dict) and len(json.dumps(state, ensure_ascii=False)) > 1500:
        state = dict(list(state.items())[:20])
        safe_context["state_summary"] = state
    user = (
        "评测维度（每项 1–5 分，必须给理由，理由要引用输出或上下文中的具体依据）：\n"
        f"{render_rubric()}\n\n"
        "上下文（仅评委可见的秘密只能用于查泄露，不可在理由里复述原文）：\n"
        f"{json.dumps(safe_context, ensure_ascii=False)[:max_context_chars]}\n\n"
        "请比较 A 与 B，并严格输出 JSON：\n"
        '{"dimensions":{"rules_correctness":{"score_a":4,"score_b":3,'
        '"winner":"A","reason":"..."}, ...六项...},"overall_winner":"A|B|tie",'
        '"reason":"一句话总评"}\n\n'
        f"===== 输出 A =====\n{output_a}\n\n"
        f"===== 输出 B =====\n{output_b}"
    )
    return [
        {"role": "system", "content": JUDGE_SYSTEM_PROMPT},
        {"role": "user", "content": user},
    ]


class JudgeFormatError(ValueError):
    pass


def _extract_json(text: str) -> dict[str, Any]:
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        raise JudgeFormatError("judge 输出不是 JSON 对象")
    try:
        data = json.loads(text[start : end + 1])
    except json.JSONDecodeError as exc:
        raise JudgeFormatError(f"judge 输出 JSON 非法：{exc}") from exc
    if not isinstance(data, dict):
        raise JudgeFormatError("judge 输出必须是对象")
    return data


def parse_judge_verdict(text: str) -> dict[str, Any]:
    data = _extract_json(text)
    raw_dims = data.get("dimensions")
    if not isinstance(raw_dims, dict):
        raise JudgeFormatError("judge 输出缺少 dimensions")
    parsed_dims: dict[str, dict[str, Any]] = {}
    for item in DIMENSIONS:
        key = item["id"]
        value = raw_dims.get(key)
        if not isinstance(value, dict):
            raise JudgeFormatError(f"judge 缺少维度：{key}")
        try:
            score_a = int(value.get("score_a"))
            score_b = int(value.get("score_b"))
        except (TypeError, ValueError) as exc:
            raise JudgeFormatError(f"{key} 分数必须是整数") from exc
        if not (1 <= score_a <= 5 and 1 <= score_b <= 5):
            raise JudgeFormatError(f"{key} 分数必须在 1–5")
        winner = str(value.get("winner") or "").strip()
        if winner not in {"A", "B", "tie"}:
            raise JudgeFormatError(f"{key} winner 必须是 A/B/tie")
        reason = str(value.get("reason") or "").strip()
        if not reason:
            raise JudgeFormatError(f"{key} 必须给出理由")
        parsed_dims[key] = {
            "score_a": score_a,
            "score_b": score_b,
            "winner": winner,
            "reason": reason[:500],
        }
    overall = str(data.get("overall_winner") or data.get("overall") or "tie").strip()
    if overall not in {"A", "B", "tie"}:
        raise JudgeFormatError("overall_winner 必须是 A/B/tie")
    reason = str(data.get("reason") or "").strip()
    if not reason:
        raise JudgeFormatError("overall 必须给出理由")
    return {
        "dimensions": parsed_dims,
        "overall_winner": overall,
        "reason": reason[:500],
    }


def _invert_winner(value: str) -> str:
    if value == "A":
        return "B"
    if value == "B":
        return "A"
    return "tie"


def judge_pairwise(
    call_model: Callable[[list[dict[str, str]]], str],
    *,
    context: dict[str, Any],
    output_a: str,
    output_b: str,
    balanced: bool = True,
) -> dict[str, Any]:
    """盲评 A/B；balanced=True 交换 A/B 再评一次以抵消位置偏差。"""
    forward = parse_judge_verdict(
        call_model(
            build_judge_messages(
                context=context, output_a=output_a, output_b=output_b
            )
        )
    )
    if not balanced:
        return {
            "dimensions": forward["dimensions"],
            "overall_winner": forward["overall_winner"],
            "reason": forward["reason"],
            "votes": [forward],
            "balanced": False,
        }
    backward_raw = parse_judge_verdict(
        call_model(
            build_judge_messages(
                context=context, output_a=output_b, output_b=output_a
            )
        )
    )
    combined: dict[str, dict[str, Any]] = {}
    for item in DIMENSIONS:
        key = item["id"]
        first = forward["dimensions"][key]
        second = backward_raw["dimensions"][key]
        # 交换顺序后，原 A 在原 B 位置上是 score_b / winner 反转。
        score_a = (first["score_a"] + second["score_b"]) / 2
        score_b = (first["score_b"] + second["score_a"]) / 2
        second_winner = _invert_winner(second["winner"])
        winner = first["winner"] if first["winner"] == second_winner else "tie"
        combined[key] = {
            "score_a": round(score_a, 2),
            "score_b": round(score_b, 2),
            "winner": winner,
            "reason": first["reason"],
            "reasons": [first["reason"], second["reason"]],
        }
    first_overall = forward["overall_winner"]
    second_overall = _invert_winner(backward_raw["overall_winner"])
    overall = first_overall if first_overall == second_overall else "tie"
    return {
        "dimensions": combined,
        "overall_winner": overall,
        "reason": forward["reason"],
        "reasons": [forward["reason"], backward_raw["reason"]],
        "votes": [forward, backward_raw],
        "balanced": True,
    }


def _pearson(xs: list[float], ys: list[float]) -> float | None:
    if len(xs) != len(ys) or len(xs) < 2:
        return None
    mean_x = sum(xs) / len(xs)
    mean_y = sum(ys) / len(ys)
    num = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
    den_x = sum((x - mean_x) ** 2 for x in xs) ** 0.5
    den_y = sum((y - mean_y) ** 2 for y in ys) ** 0.5
    if den_x == 0 or den_y == 0:
        return None
    return round(num / (den_x * den_y), 3)


def _ranks(values: list[float]) -> list[float]:
    ordered = sorted(enumerate(values), key=lambda item: item[1])
    ranks = [0.0] * len(values)
    index = 0
    while index < len(ordered):
        end = index
        while end + 1 < len(ordered) and ordered[end + 1][1] == ordered[index][1]:
            end += 1
        average = (index + end) / 2 + 1
        for pos in range(index, end + 1):
            ranks[ordered[pos][0]] = average
        index = end + 1
    return ranks


def _spearman(xs: list[float], ys: list[float]) -> float | None:
    if len(xs) != len(ys) or len(xs) < 2:
        return None
    return _pearson(_ranks(xs), _ranks(ys))


def calibration_report(samples: list[dict[str, Any]]) -> dict[str, Any]:
    """计算 judge 与人工标注的一致率与相关系数。

    每条样本：
      {"pair_id","judge_winner","human_winner",
       "judge_score_a","judge_score_b","human_score_a","human_score_b",
       "dimension_scores":{"rules_correctness":{"judge_a":..,"human_a":..}}}
    只报告数据与阈值，不自动改 rubric；用于定位需要拆细的维度。
    """
    total = len(samples)
    if not total:
        return {"samples": 0, "pairwise_agreement": None, "dimensions": {}}
    pairwise_matches = sum(
        1
        for sample in samples
        if str(sample.get("judge_winner") or "tie")
        == str(sample.get("human_winner") or "tie")
    )
    judge_scores: list[float] = []
    human_scores: list[float] = []
    dimension_values: dict[str, dict[str, list[float]]] = {}
    for sample in samples:
        for field_j, field_h in (
            ("judge_score_a", "human_score_a"),
            ("judge_score_b", "human_score_b"),
        ):
            try:
                judge_scores.append(float(sample[field_j]))
                human_scores.append(float(sample[field_h]))
            except (KeyError, TypeError, ValueError):
                pass
        for dim, values in (
            sample.get("dimension_scores") or {}
        ).items():
            if not isinstance(values, dict):
                continue
            bucket = dimension_values.setdefault(dim, {"judge": [], "human": []})
            try:
                bucket["judge"].append(float(values.get("judge_a")))
                bucket["human"].append(float(values.get("human_a")))
            except (TypeError, ValueError):
                continue
    dimensions: dict[str, Any] = {}
    for dim, bucket in dimension_values.items():
        dimensions[dim] = {
            "n": len(bucket["judge"]),
            "pearson": _pearson(bucket["judge"], bucket["human"]),
            "spearman": _spearman(bucket["judge"], bucket["human"]),
            "mean_abs_diff": round(
                sum(
                    abs(a - b)
                    for a, b in zip(bucket["judge"], bucket["human"])
                )
                / max(1, len(bucket["judge"])),
                3,
            ),
        }
    return {
        "samples": total,
        "pairwise_agreement": round(pairwise_matches / total, 3),
        "overall_pearson": _pearson(judge_scores, human_scores),
        "overall_spearman": _spearman(judge_scores, human_scores),
        "dimensions": dimensions,
        "gates": {
            "pairwise_agreement_min": 0.7,
            "correlation_min": 0.6,
            "note": "低于阈值的维度先拆细 rubric 或补反例，不直接扩大自动评分。",
        },
    }
