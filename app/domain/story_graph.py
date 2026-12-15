"""剧情图：节点链接条件、玩家选择与多结局判定。

设计目标：
- 节点 `links` 可以带条件与关键词，按“越具体越优先”挑选下一节点；
- 结局 `endings` 按条件与玩家最终行动选择，而不是固定取 `endings[0]`；
- 兼容旧数据：`kn_01_resolved` / `kn_01_failed` 仍然有效。

条件表达式（字符串）：
- `kn_01_resolved` / `resolved:kn_01`：节点已结算；
- `kn_01_failed` / `failed:kn_01`：节点以失败结算；
- `outcome:success` / `outcome:failure`：本回合检定四态；
- `clue:clue_02`：已获得指定线索；
- `conclusion:concl_x`：已形成指定结论；
- `clues>=3`：已获得线索数量；
- `flag:saved_keeper`：节点结算时写入的标记。

复合条件（对象）：
- `{"all": [条件, ...]}`：全部满足；
- `{"any": [条件, ...]}`：任一满足；
- `{"not": 条件}`：取反。
"""

from __future__ import annotations

import re
from typing import Any

from app.domain.rulesets.states import aggregate_states

_SUCCESS_STATES = {"success", "critical_success", "auto"}
_FAILURE_STATES = {"failure", "critical_failure"}
_KNOWN_STATES = _SUCCESS_STATES | _FAILURE_STATES


def normalize_outcome(outcome: Any) -> str:
    """把工具参数/检定结果归一成 success / failure / auto 一类。"""
    value = str(outcome or "").strip().lower()
    if value in _KNOWN_STATES:
        return value
    # LLM 规划阶段常传 pending；具体成败由本轮检定结果决定。
    return "auto"


def is_failure(outcome: str) -> bool:
    return outcome in _FAILURE_STATES


def is_success(outcome: str) -> bool:
    return outcome in _SUCCESS_STATES


def resolve_outcome(
    *,
    requested: Any = None,
    check_states: list[str] | None = None,
) -> str:
    """优先使用本轮真实检定结果；没有检定时才采用调用方传入的 outcome。"""
    aggregate = aggregate_states(list(check_states or []))
    if aggregate:
        return normalize_outcome(aggregate)
    return normalize_outcome(requested)


def condition_matches(
    condition: Any,
    state: dict[str, Any],
    outcome: str = "auto",
    *,
    ignore_outcome: bool = False,
) -> bool:
    """判断单个条件是否成立；空条件视为成立。

    ``ignore_outcome=True`` 用于显式终局选择：玩家选了哪条路就得到哪个
    结局，检定成败只作为代价，不参与结局资格判断。
    """
    if condition is None or condition == "":
        return True
    if isinstance(condition, (list, tuple)):
        return all(
            condition_matches(item, state, outcome, ignore_outcome=ignore_outcome)
            for item in condition
        )
    if isinstance(condition, dict):
        if "all" in condition:
            return all(
                condition_matches(item, state, outcome, ignore_outcome=ignore_outcome)
                for item in condition.get("all") or []
            )
        if "any" in condition:
            return any(
                condition_matches(item, state, outcome, ignore_outcome=ignore_outcome)
                for item in condition.get("any") or []
            )
        if "not" in condition:
            return not condition_matches(
                condition.get("not"), state, outcome, ignore_outcome=ignore_outcome
            )
        return False

    text = str(condition).strip()
    if not text:
        return True

    resolved = set(state.get("resolved_nodes") or [])
    failed = set(state.get("failed_nodes") or [])
    clues = set(state.get("clues") or [])
    flags = set(state.get("flags") or [])
    outcomes = state.get("node_outcomes") or {}

    if text.startswith("resolved:"):
        return text.split(":", 1)[1] in resolved
    if text.startswith("failed:"):
        return text.split(":", 1)[1] in failed
    if text.startswith("clue:"):
        return text.split(":", 1)[1] in clues
    if text.startswith("conclusion:"):
        conclusions = state.get("conclusions") or {}
        return text.split(":", 1)[1] in conclusions
    if text.startswith("flag:"):
        return text.split(":", 1)[1] in flags
    if text.startswith("trust:"):
        # NPC 信任条件：trust:<npc_id>>=2 / trust:<npc_id><1 / trust:<npc_id>
        match = re.fullmatch(
            r"trust:([^<>=!\s]+)\s*(>=|<=|==|>|<|=)?\s*(-?\d+)?", text
        )
        if not match:
            return False
        npc_id, operator, raw = match.groups()
        current = int((state.get("npc_trust") or {}).get(npc_id) or 0)
        target = int(raw) if raw is not None else 1
        operator = operator or ">="
        return {
            ">=": current >= target,
            "<=": current <= target,
            ">": current > target,
            "<": current < target,
            "=": current == target,
            "==": current == target,
        }[operator]
    if text.startswith("outcome:"):
        if ignore_outcome:
            return True
        expected = text.split(":", 1)[1]
        if expected == "success":
            return is_success(outcome)
        if expected == "failure":
            return is_failure(outcome)
        return outcome == expected
    if text.startswith("node:"):
        parts = text.split(":")
        if len(parts) == 3:
            node_id, kind = parts[1], parts[2]
            if kind == "resolved":
                return node_id in resolved
            if kind == "failed":
                return node_id in failed
            if kind == "outcome":
                return normalize_outcome(outcomes.get(node_id)) == "success"
        return False

    clue_count = re.fullmatch(r"clues\s*>=\s*(\d+)", text)
    if clue_count:
        return len(clues) >= int(clue_count.group(1))

    # 旧格式：<node_id>_resolved / <node_id>_failed。
    if text.endswith("_resolved"):
        return text[: -len("_resolved")] in resolved
    if text.endswith("_failed"):
        return text[: -len("_failed")] in failed
    return False


def _keywords_match(keywords: list[str] | None, action: str) -> bool:
    if not keywords:
        return True
    return any(str(keyword) in action for keyword in keywords)


def _excluded(exclude_keywords: list[str] | None, action: str) -> bool:
    if not exclude_keywords:
        return False
    return any(str(keyword) in action for keyword in exclude_keywords)


def link_eligible(
    link: dict[str, Any],
    state: dict[str, Any],
    outcome: str,
    action: str,
) -> bool:
    """链接条件 + 关键词都满足才可选。"""
    if not condition_matches(link.get("condition"), state, outcome):
        return False
    if not _keywords_match(link.get("keywords"), action):
        return False
    if _excluded(link.get("exclude_keywords"), action):
        return False
    return True


def select_next_link(
    node: dict[str, Any],
    state: dict[str, Any],
    outcome: str,
    action: str,
) -> dict[str, Any] | None:
    """从当前节点的 links 里选出最具体的一条；没有则返回 None（终局）。"""
    scored: list[tuple[int, int, dict[str, Any]]] = []
    for index, link in enumerate(node.get("links") or []):
        if not link.get("to"):
            continue
        if not link_eligible(link, state, outcome, action):
            continue
        score = 0
        if link.get("keywords"):
            score += 6
        if link.get("exclude_keywords"):
            score += 2
        if link.get("condition") is not None:
            score += 2
        condition = str(link.get("condition") or "")
        if condition.startswith("outcome:"):
            score += 3
        if condition.startswith("flag:"):
            score += 2
        scored.append((score, -index, link))
    if not scored:
        return None
    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return scored[0][2]


def ending_eligible(
    ending: dict[str, Any],
    state: dict[str, Any],
    outcome: str,
    action: str,
) -> bool:
    if not condition_matches(ending.get("condition"), state, outcome):
        return False
    if not _keywords_match(ending.get("keywords"), action):
        return False
    if _excluded(ending.get("exclude_keywords"), action):
        return False
    return True


def ending_kind(ending: dict[str, Any]) -> str:
    """结局来源：预设结局（故事图中原有）或生成结局（运行时补出的收束节点）。"""
    raw = str(ending.get("kind") or "").strip().lower()
    if raw in {"generated", "preset"}:
        return raw
    return "generated" if ending.get("generated") else "preset"


def ending_title(ending: dict[str, Any]) -> str:
    return str(
        ending.get("title")
        or ending.get("choice_label")
        or ending.get("summary")
        or ending.get("id")
        or "结局"
    )


def ending_choice_options(
    run_sheet: dict[str, Any], state: dict[str, Any]
) -> list[dict[str, Any]]:
    """终局节点展示用的全部显式选择（含未满足条件项与原因）。

    与 available_ending_choices 不同：本函数用于玩家界面呈现“有四条终局路线”，
    未掌握的路线保留但标记不可选，避免玩家误以为只有当前能点的那一条。
    """
    result: list[dict[str, Any]] = []
    for ending in run_sheet.get("endings") or []:
        choice = str(ending.get("choice") or "").strip()
        if not choice:
            continue
        available = condition_matches(
            ending.get("condition"), state, "auto", ignore_outcome=True
        )
        label = str(
            ending.get("choice_label")
            or ending.get("title")
            or ending.get("summary")
            or choice
        )
        if not available:
            # 未解锁时只显示行动文本，不提前暴露结果倾向/标题/结局叙事。
            label = str(ending.get("choice_locked_label") or label)
        result.append(
            {
                "choice": choice,
                "label": label,
                "narrative": (
                    str(
                        ending.get("choice_narrative")
                        or ending.get("choice_label")
                        or ending.get("summary")
                        or ""
                    )
                    if available
                    else ""
                ),
                "ending_id": str(ending.get("id") or ""),
                "title": ending_title(ending) if available else "",
                "available": available,
                "reason": (
                    ""
                    if available
                    else "尚未掌握足够的线索或条件"
                ),
            }
        )
    return result


def available_ending_choices(
    run_sheet: dict[str, Any], state: dict[str, Any]
) -> list[dict[str, str]]:
    """终局节点可选的显式选择，供规划上下文与提示使用。

    只返回声明了 ``choice`` 且前置条件已满足的结局；条件里的
    ``outcome:*`` 不参与判断，因为选择由玩家决定，检定结果只影响代价。
    """
    result: list[dict[str, str]] = []
    for ending in run_sheet.get("endings") or []:
        choice = str(ending.get("choice") or "").strip()
        if not choice:
            continue
        if not condition_matches(
            ending.get("condition"), state, "auto", ignore_outcome=True
        ):
            continue
        result.append(
            {
                "choice": choice,
                "label": str(
                    ending.get("choice_label") or ending.get("summary") or choice
                ),
                "narrative": str(
                    ending.get("choice_narrative")
                    or ending.get("choice_label")
                    or ending.get("summary")
                    or ""
                ),
                "ending_id": str(ending.get("id") or ""),
            }
        )
    return result


def infer_ending_choice(
    run_sheet: dict[str, Any],
    state: dict[str, Any],
    action: str,
) -> str | None:
    """从玩家行动中推断显式终局选择，作为 LLM 漏传 choice 时的兜底。

    只在可用的 choice 结局里按关键词匹配，取最长的命中词，避免
    “钟声走完”与“降临”同时出现时选错。真正的首选路径仍是规划器
    显式传入 choice。
    """
    text = str(action or "").strip()
    if not text:
        return None
    # 提问、比较“之前还是之后”、否定句不能当成玩家做出终局选择。
    stripped = text.rstrip("？?。.!！ ")
    if (
        "还是" in stripped
        or "哪一个" in stripped
        or "哪种" in stripped
        or "是否" in stripped
        or stripped.endswith(("吗", "呢", "么"))
        or "？" in text
        or "?" in text
    ):
        return None
    best_by_choice: dict[str, int] = {}
    for ending in run_sheet.get("endings") or []:
        choice = str(ending.get("choice") or "").strip()
        if not choice:
            continue
        if not condition_matches(
            ending.get("condition"), state, "auto", ignore_outcome=True
        ):
            continue
        matched_length = 0
        for raw in ending.get("keywords") or []:
            keyword = str(raw)
            if keyword and keyword in text:
                matched_length = max(matched_length, len(keyword))
        if matched_length:
            best_by_choice[choice] = matched_length
    if len(best_by_choice) != 1:
        return None
    return next(iter(best_by_choice))


def select_ending(
    run_sheet: dict[str, Any],
    state: dict[str, Any],
    outcome: str,
    action: str,
    choice: str | None = None,
) -> dict[str, Any] | None:
    """按玩家最终选择与状态选择结局；没有匹配时回退到默认/兜底结局。

    显式 ``choice`` 是第一优先级：终局结果由玩家的选择决定，检定成败
    只体现为代价，不再把“等到钟声后落笔”因一次失败翻转成“提前落笔”。
    只有未提供 choice 时才退回旧的关键词匹配。
    """
    endings = list(run_sheet.get("endings") or [])
    if not endings:
        return None

    normalized_choice = str(choice or "").strip()
    if normalized_choice:
        for ending in endings:
            if str(ending.get("choice") or "").strip() != normalized_choice:
                continue
            if condition_matches(
                ending.get("condition"),
                state,
                outcome,
                ignore_outcome=True,
            ):
                return ending

    scored: list[tuple[int, int, dict[str, Any]]] = []
    for index, ending in enumerate(endings):
        if not ending_eligible(ending, state, outcome, action):
            continue
        score = 0
        matched_keywords = [
            str(keyword)
            for keyword in (ending.get("keywords") or [])
            if str(keyword) in action
        ]
        if ending.get("keywords"):
            # 命中越多/越长的关键词优先级越高，避免“离开…名字”被带“名字”
            # 关键词的回应钟声结局抢走。
            score += sum(len(keyword) for keyword in matched_keywords) * 10
            score += len(matched_keywords) * 3
        if ending.get("condition") is not None:
            score += 3
        if isinstance(ending.get("condition"), dict):
            score += 2
        scored.append((score, -index, ending))
    if scored:
        scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
        return scored[0][2]

    # 保底逻辑：default / guaranteed 也必须满足其条件，不能把失败结局当成功兜底。
    for ending in endings:
        if ending.get("default") and condition_matches(
            ending.get("condition"), state, outcome
        ):
            return ending
    # guaranteed 是“无论如何都必须收束”的最后保底，不要求 condition 成立；
    # default 仍优先且必须满足条件（避免失败被默认成功结局吞掉）。
    for ending in endings:
        if ending.get("guaranteed"):
            return ending
    for ending in endings:
        if ending.get("condition") is None and not ending.get("keywords"):
            return ending
    return endings[-1]


def record_resolution(
    state: dict[str, Any],
    node: dict[str, Any],
    outcome: str,
) -> dict[str, Any]:
    """把节点结算写入状态：已解决、失败、逐节点结果与剧情标记。"""
    node_id = str(node.get("id") or "")
    resolved = list(state.get("resolved_nodes") or [])
    if node_id and node_id not in resolved:
        resolved.append(node_id)
    state["resolved_nodes"] = resolved

    outcomes = dict(state.get("node_outcomes") or {})
    if node_id:
        outcomes[node_id] = outcome
    state["node_outcomes"] = outcomes

    failed = list(state.get("failed_nodes") or [])
    if node_id and is_failure(outcome) and node_id not in failed:
        failed.append(node_id)
    state["failed_nodes"] = failed
    # 显式区分“已结算”（含失败推进）与“成功结算”，避免调试页把失败算成成功。
    settled = list(state.get("settled_nodes") or resolved)
    if node_id and node_id not in settled:
        settled.append(node_id)
    state["settled_nodes"] = settled
    state["succeeded_nodes"] = [
        item
        for item in settled
        if not is_failure(str(outcomes.get(item) or "auto"))
    ]

    flags = set(state.get("flags") or [])
    flags.update(str(flag) for flag in node.get("flags") or [])
    by_outcome = node.get("flags_by_outcome") or {}
    if isinstance(by_outcome, dict):
        bucket = "failure" if is_failure(outcome) else "success"
        flags.update(str(flag) for flag in by_outcome.get(outcome) or [])
        flags.update(str(flag) for flag in by_outcome.get(bucket) or [])
    state["flags"] = sorted(flags)
    return state
