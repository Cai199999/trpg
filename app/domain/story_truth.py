"""生成式故事内部真相（gm_truth）的构造与校验。

生成式故事此前只把真相拆在 ``case_facts`` 各字段里；这里把它提升为
真正的 KP 内部真相文本，并校验线索是否锚定到同一真相，避免线索/NPC
知识/结局条件各自漂移。该文本只进入 GM 上下文，不得出现在公开叙事中。
"""

from __future__ import annotations

from typing import Any

GM_TRUTH_PREFIX = "【GM 内部真相·不得提前公开】"


def build_gm_truth(
    case_facts: dict[str, Any] | None,
    *,
    element_label: str = "",
    mechanic_label: str = "",
) -> str:
    """从结构化案件事实构造确定性的内部真相文本。

    规则数据来自 case_facts，不写死任何具体故事名/人物名；当分层 LLM
    提供了自己的 gm_truth 时优先保留模型版本。
    """
    facts = case_facts if isinstance(case_facts, dict) else {}
    subject = str(facts.get("subject") or "失踪者").strip()
    place = str(facts.get("place") or "主要现场").strip()
    item = str(facts.get("item") or "现场遗留物").strip()
    when = str(facts.get("time_anchor") or "最近几个夜晚的同一时段").strip()
    motive = str(facts.get("motive") or "有人刻意隐瞒与失踪有关的秘密").strip()
    cause = str(facts.get("cause") or "失踪者被转移，现场痕迹被人为整理过").strip()
    chain = [
        str(row.get("evidence") or row.get("what") or "").strip()
        for row in (facts.get("causal_chain") or [])
        if isinstance(row, dict)
    ]
    evidence = "、".join(dict.fromkeys(part for part in chain if part))
    flavor = "；".join(
        part
        for part in (
            f"题材基调：{element_label}" if element_label else "",
            f"核心玩法：{mechanic_label}" if mechanic_label else "",
        )
        if part
    )
    lines = [
        f"{GM_TRUTH_PREFIX}{when}，{subject}在{place}附近的失踪并非意外："
        f"{cause}。",
        f"幕后动因是：{motive}。现场与「{item}」相关的痕迹被刻意保留或整理，"
        "是调查者能够反推出真正源头的关键。",
    ]
    if evidence:
        lines.append(f"可交叉印证的关键物证包括：{evidence}。")
    lines.append(
        "调查者必须通过来自不同来源的线索与结论确认这一真相；"
        "在结论成立前，任何角色或 NPC 都不得直接说破全部真相。"
    )
    if flavor:
        lines.append(flavor + "。")
    return "".join(lines)


def validate_clues_against_gm_truth(run_sheet: dict[str, Any] | None) -> dict[str, Any]:
    """检查每条线索是否至少锚定一项 gm_truth/case_facts 的关键事实。

    只做确定性词项锚定，不判断文采；结果用于诊断和验收，不阻断运行时。
    """
    sheet = run_sheet if isinstance(run_sheet, dict) else {}
    truth = str(sheet.get("gm_truth") or "").strip()
    facts = sheet.get("case_facts") if isinstance(sheet.get("case_facts"), dict) else {}
    anchors: list[str] = []
    for key in ("subject", "place", "item", "motive", "cause", "time_anchor"):
        value = str(facts.get(key) or "").strip()
        if value:
            anchors.append(value)
    for row in facts.get("causal_chain") or []:
        if not isinstance(row, dict):
            continue
        for key in ("what", "why", "evidence"):
            value = str(row.get(key) or "").strip()
            if value:
                anchors.append(value)
    anchors = sorted(set(anchors), key=len, reverse=True)
    clues = [item for item in (sheet.get("clues") or []) if isinstance(item, dict)]
    unanchored: list[str] = []
    for clue in clues:
        combined = str(clue.get("text") or "") + str(clue.get("critical_detail") or "")
        if not anchors or not any(anchor in combined for anchor in anchors):
            unanchored.append(str(clue.get("id") or ""))
    total = len(clues)
    return {
        "gm_truth_present": bool(truth),
        "gm_truth_chars": len(truth),
        "clue_count": total,
        "anchored_clues": total - len(unanchored),
        "unanchored_clue_ids": unanchored,
        "anchor_rate": round((total - len(unanchored)) / total, 3) if total else None,
        "method": "exact case_facts anchor term in clue text/critical_detail",
    }
