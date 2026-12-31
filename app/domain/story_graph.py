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

from app.domain.ruleset_profiles import profile_for_ruleset
from app.domain.story_triggers import (
    HAZARD_TRIGGERS_FIELD,
    get_story_triggers,
    has_story_triggers,
    set_story_triggers,
)

import copy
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
    """从当前节点的 links 里选出最具体的一条；没有则返回 None（终局）。

    ``fallback: true`` 的链接在关键词未命中时仍可作为默认回退边，
    但优先级低于任何关键词命中的链接；这样无需为回退目标重复生成同一条边。
    """
    matched: list[tuple[int, int, dict[str, Any]]] = []
    fallbacks: list[tuple[int, int, dict[str, Any]]] = []
    for index, link in enumerate(node.get("links") or []):
        if not link.get("to"):
            continue
        if not condition_matches(link.get("condition"), state, outcome):
            continue
        if _excluded(link.get("exclude_keywords"), action):
            continue
        score = 0
        keyword_hit = _keywords_match(link.get("keywords"), action)
        if keyword_hit and link.get("keywords"):
            score += 6
        elif not keyword_hit and not link.get("fallback"):
            continue
        if link.get("exclude_keywords"):
            score += 2
        if link.get("condition") is not None:
            score += 2
        condition = str(link.get("condition") or "")
        if condition.startswith("outcome:"):
            score += 3
        if condition.startswith("flag:"):
            score += 2
        entry = (score, -index, link)
        if keyword_hit or not link.get("keywords"):
            matched.append(entry)
        else:
            fallbacks.append(entry)
    scored = matched or fallbacks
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


def _outline_known_flags(outline: dict[str, Any], *, available_tools: set[str] | None = None) -> set[str]:
    flags: set[str] = set()
    for conclusion in outline.get("conclusions") or []:
        if isinstance(conclusion, dict):
            unlocks = conclusion.get("unlocks")
            if isinstance(unlocks, dict):
                flags.update(
                    str(item)
                    for item in unlocks.get("flags") or []
                    if str(item)
                )
            elif isinstance(unlocks, list):
                flags.update(str(item) for item in unlocks if str(item))
    for node in outline.get("key_nodes") or []:
        if not isinstance(node, dict):
            continue
        for values in (node.get("flags_by_outcome") or {}).values():
            for item in values or []:
                if str(item):
                    flags.add(str(item))
    for event in outline.get("hook_events") or []:
        if not isinstance(event, dict):
            continue
        flags.update(str(item) for item in event.get("flags") or [] if str(item))
        followup = event.get("followup")
        if isinstance(followup, dict):
            flags.update(
                str(item)
                for item in followup.get("flags") or []
                if str(item)
            )
        if available_tools is None or "hook_action" in available_tools:
            field = str(event.get("field") or "")
            if field:
                flags.add(f"hook_rescued:{field}")
                flags.add(f"hook_abandoned:{field}")
    policy = outline.get("npc_trust_policy")
    if isinstance(policy, dict):
        for behavior in policy.get("behaviors") or []:
            if not isinstance(behavior, dict):
                continue
            for item in behavior.get("flags") or []:
                if str(item):
                    flags.add(str(item))
    return flags


def _condition_leaf_valid(
    leaf: str,
    *,
    known_flags: set[str],
    clue_ids: set[str],
    conclusion_ids: set[str],
    node_ids: set[str],
    npc_ids: set[str],
    available_tools: set[str] | None,
) -> bool:
    text = str(leaf or "").strip()
    if not text:
        return True
    if text.startswith("flag:"):
        flag = text.split(":", 1)[1]
        if flag in known_flags:
            return True
        if flag.startswith("npc_") and ":" in flag:
            base, npc_id = flag.split(":", 1)
            return base in known_flags and npc_id in npc_ids
        return False
    if text.startswith("clue:"):
        return text.split(":", 1)[1] in clue_ids
    if text.startswith("conclusion:"):
        return text.split(":", 1)[1] in conclusion_ids
    if text.startswith("node:"):
        parts = text.split(":")
        return len(parts) >= 2 and parts[1] in node_ids
    if text.startswith("trust:"):
        match = re.fullmatch(
            r"trust:([^<>=!\s]+)\s*(>=|<=|==|>|<|=)?\s*(-?\d+)?",
            text,
        )
        return bool(match and match.group(1) in npc_ids)
    if text.startswith("outcome:"):
        return text.split(":", 1)[1] in {"success", "failure", "auto", "critical_success", "critical_failure"}
    if re.fullmatch(r"clues\s*>=\s*\d+", text):
        return True
    if text.endswith("_resolved") or text.endswith("_failed"):
        return text.rsplit("_", 1)[0] in node_ids
    # 其他未知条件无法在运行时匹配，视为不可达分支。
    return False


def _prune_condition(
    condition: Any,
    check_leaf: Any,
) -> Any:
    if condition is None or condition == "":
        return None
    if isinstance(condition, (list, tuple)):
        items = [_prune_condition(item, check_leaf) for item in condition]
        items = [item for item in items if item not in (None, "")]
        if not items:
            return None
        return items[0] if len(items) == 1 else items
    if isinstance(condition, dict):
        if "all" in condition:
            items = []
            for item in condition.get("all") or []:
                pruned = _prune_condition(item, check_leaf)
                if pruned not in (None, ""):
                    items.append(pruned)
            if not items:
                return None
            return {"all": items} if len(items) > 1 else items[0]
        if "any" in condition:
            items = []
            for item in condition.get("any") or []:
                pruned = _prune_condition(item, check_leaf)
                if pruned not in (None, ""):
                    items.append(pruned)
            if not items:
                return None
            return {"any": items} if len(items) > 1 else items[0]
        if "not" in condition:
            pruned = _prune_condition(condition.get("not"), check_leaf)
            if pruned in (None, ""):
                return None
            return {"not": pruned}
        return None
    if isinstance(condition, str):
        return condition if check_leaf(condition) else None
    return None


def normalize_ending_conditions(
    outline: dict[str, Any],
    *,
    available_tools: set[str] | None = None,
) -> list[dict[str, Any]]:
    """清理生成大纲中运行时不可满足的结局条件，并保证至少一条显式路线可选。

    分阶段 LLM 可能写出没有解锁来源的 flag 条件（如 flag:leave_library），
    或假设规则集提供不存在的工具；这里只按 run_sheet 中真实存在的结论/节点/
    钩子/信任/NPC/线索引用做确定性条件裁剪，不改变可满足条件的原意。
    """
    endings = [
        copy.deepcopy(item)
        for item in (outline.get("endings") or [])
        if isinstance(item, dict)
    ]
    known_flags = _outline_known_flags(outline, available_tools=available_tools)
    clue_ids = {
        str(item.get("id"))
        for item in outline.get("clues") or []
        if isinstance(item, dict) and item.get("id")
    }
    conclusion_ids = {
        str(item.get("id"))
        for item in outline.get("conclusions") or []
        if isinstance(item, dict) and item.get("id")
    }
    node_ids = {
        str(item.get("id"))
        for item in outline.get("key_nodes") or []
        if isinstance(item, dict) and item.get("id")
    }
    npc_ids = {
        str(item.get("id"))
        for item in outline.get("npcs") or []
        if isinstance(item, dict) and item.get("id")
    }

    def check_leaf(leaf: str) -> bool:
        return _condition_leaf_valid(
            leaf,
            known_flags=known_flags,
            clue_ids=clue_ids,
            conclusion_ids=conclusion_ids,
            node_ids=node_ids,
            npc_ids=npc_ids,
            available_tools=available_tools,
        )

    for ending in endings:
        if "condition" in ending:
            ending["condition"] = _prune_condition(ending.get("condition"), check_leaf)

    choice_endings = [
        item for item in endings if str(item.get("choice") or "").strip()
    ]
    if choice_endings and not any(
        item.get("condition") in (None, "") for item in choice_endings
    ):
        # 保证至少有一条无条件显式路线，避免 UI 只有锁定按钮导致终局无法收束。
        target = next(
            (item for item in choice_endings if item.get("default")),
            next(
                (
                    item
                    for item in choice_endings
                    if _keywords_match(item.get("keywords"), "离开")
                ),
                choice_endings[-1],
            ),
        )
        target["condition"] = None
    return endings


_CAPABILITY_SKILL_ALIASES: dict[str, str] = {
    "调查": "investigation",
    "侦查": "investigation",
    "搜查": "investigation",
    "搜索": "investigation",
    "查证": "investigation",
    "观察": "spot_hidden",
    "察觉": "spot_hidden",
    "发现": "spot_hidden",
    "审视": "spot_hidden",
    "聆听": "listen",
    "倾听": "listen",
    "心理": "psychology",
    "心理学": "psychology",
    "察言观色": "psychology",
    "说服": "persuasion",
    "交涉": "persuasion",
    "游说": "persuasion",
    "谈判": "persuasion",
    "洞察": "insight",
    "图书馆": "library_use",
    "查阅": "library_use",
    "文献": "library_use",
    "档案": "library_use",
    "运动": "athletics",
    "体力": "athletics",
    "攀爬": "athletics",
    "神秘学": "occult",
    "神秘": "occult",
    "潜行": "stealth",
    "隐匿": "stealth",
    "感知": "perception",
}
_PRESSURE_HIGH_HINTS = ("高", "倒计时", "满潮", "危险", "围堵", "封港", "终局", "灌水", "逼近")
_PRESSURE_LOW_HINTS = ("低", "平缓", "安全", "轻松")


def _normalize_beats_required(value: Any) -> int:
    if isinstance(value, (list, tuple, dict)):
        return max(1, len(value))
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return max(1, int(value))
    if isinstance(value, str) and value.strip().isdigit():
        return max(1, int(value.strip()))
    return 1


def _normalize_pressure(value: Any) -> str:
    text = str(value or "").strip().lower()
    if text in {"high", "normal", "low"}:
        return text
    if any(hint in text for hint in _PRESSURE_HIGH_HINTS):
        return "high"
    if any(hint in text for hint in _PRESSURE_LOW_HINTS):
        return "low"
    return "normal"


def _normalize_capabilities(raw: Any, ruleset_id: str = "") -> list[dict[str, Any]]:
    items = raw if isinstance(raw, (list, tuple)) else ([raw] if raw else [])
    result: list[dict[str, Any]] = []
    seen_skills: set[str] = set()
    profile = profile_for_ruleset(ruleset_id)
    for item in items:
        if isinstance(item, dict):
            any_of = item.get("any_of")
            if isinstance(any_of, list) and any(
                isinstance(entry, dict) and entry.get("skill") for entry in any_of
            ):
                result.append(copy.deepcopy(item))
                continue
            skill = str(item.get("skill") or "").strip()
            if skill:
                if skill not in seen_skills:
                    seen_skills.add(skill)
                    result.append(
                        {
                            "any_of": [
                                {"skill": skill, "gte": int(item.get("gte") or 50)}
                            ]
                        }
                    )
                continue
            label = str(item.get("label") or item.get("name") or "").strip()
        elif isinstance(item, str):
            label = item.strip()
        else:
            continue
        mapped = _CAPABILITY_SKILL_ALIASES.get(label)
        if not mapped:
            continue
        mapped = profile.skill_alias_overrides.get(mapped, mapped)
        if mapped in seen_skills:
            continue
        seen_skills.add(mapped)
        result.append({"any_of": [{"skill": mapped, "gte": 50}]})
    if not result:
        default_skill = profile.default_skill
        result.append({"any_of": [{"skill": default_skill, "gte": 50}]})
    return result


def normalize_generated_links(
    outline: dict[str, Any], ruleset_id: str = ""
) -> list[dict[str, Any]]:
    """为生成大纲补默认回退边。

    分阶段 LLM 可能给唯一出边也写关键词，玩家合理调查却未命中关键词时
    `select_next_link` 会返回 None，导致在仍有后续节点时提前落入 guaranteed
    失败结局。这里给每组还没有回退边的节点标记第一条 link 为 fallback。
    """
    nodes = [
        copy.deepcopy(item)
        for item in (outline.get("key_nodes") or [])
        if isinstance(item, dict)
    ]
    for node in nodes:
        # 模型生成的 required_facts 也同步进 guidance，让上下文可见的事实证据
        # 与必需事实一致（否则 context required_fact_recall 会低报）。
        raw_facts = node.get("required_facts")
        if isinstance(raw_facts, str):
            raw_facts = [raw_facts]
        facts = [
            str(item).strip()
            for item in (raw_facts or [])
            if str(item).strip()
        ]
        if facts:
            raw_guidance = node.get("guidance")
            if isinstance(raw_guidance, dict):
                guidance = dict(raw_guidance)
            elif isinstance(raw_guidance, str) and raw_guidance.strip():
                guidance = {
                    "story": raw_guidance.strip(),
                    "standard": raw_guidance.strip(),
                }
            else:
                guidance = {}
            existing = " ".join(str(value) for value in guidance.values())
            missing = [fact for fact in facts if fact not in existing]
            if missing:
                story = str(guidance.get("story") or "").strip()
                suffix = "必须兑现的事实：" + "；".join(missing)
                guidance["story"] = f"{story} {suffix}".strip() if story else suffix
            node["guidance"] = guidance
        raw_links = node.get("links")
        if isinstance(raw_links, dict):
            raw_links = [raw_links]
        links = [
            copy.deepcopy(link)
            for link in (raw_links or [])
            if isinstance(link, dict)
        ]
        if not links:
            node["links"] = []
        elif any(link.get("fallback") for link in links):
            node["links"] = links
        elif any(
            not link.get("keywords") and not link.get("exclude_keywords")
            for link in links
        ):
            node["links"] = links
        else:
            links[0]["fallback"] = True
            node["links"] = links
        node["beats_required"] = _normalize_beats_required(
            node.get("beats_required")
        )
        node["pressure"] = _normalize_pressure(node.get("pressure"))
        node["recommended_capabilities"] = _normalize_capabilities(
            node.get("recommended_capabilities"), ruleset_id
        )
        if not str(node.get("scene_id") or "").strip():
            position = nodes.index(node)
            node["scene_id"] = (
                "start"
                if position == 0
                else ("final" if position == len(nodes) - 1 else "clue")
            )
    if len(nodes) > 1 and not any(node.get("links") for node in nodes):
        # 紧凑模型输出漏写 links 时退化为线性推进，避免所有节点被当成终局。
        for current, following in zip(nodes, nodes[1:]):
            target = str(following.get("id") or "").strip()
            if target:
                current["links"] = [{"to": target, "kind": "clue", "fallback": True}]
    return nodes


def _normalize_generated_clues(outline: dict[str, Any]) -> list[dict[str, Any]]:
    """补齐生成线索的来源说明与泄密关键词，保证运行时防护可用。

    LLM 可能漏写 source_note/reveal_terms；这里只补这两项弱字段，
    不凭空添加 source_npc/requires_item（否则可能制造无法满足的来源门槛）。
    """
    facts = outline.get("case_facts") if isinstance(outline.get("case_facts"), dict) else {}
    anchors = [
        str(facts.get(key) or "").strip()
        for key in ("subject", "place", "item", "motive", "cause")
    ]
    anchors = [item for item in anchors if item]
    source_notes = {
        "physical": "来自现场遗留的实物与痕迹，需要检查现场后取得。",
        "observation": "来自调查者对现场细节的观察，需要成功完成调查检定。",
        "document": "来自现场可翻阅的纸页与记录，需要查找对应文件后取得。",
        "testimony": "来自知情人或证人的证词，需要先与对方成功交涉。",
    }
    clues: list[dict[str, Any]] = []
    for raw in outline.get("clues") or []:
        if not isinstance(raw, dict):
            continue
        clue = copy.deepcopy(raw)
        group = str(clue.get("source_group") or "observation")
        if not str(clue.get("source_note") or "").strip():
            clue["source_note"] = source_notes.get(group, source_notes["observation"])
        terms = [
            str(item).strip()
            for item in (clue.get("reveal_terms") or [])
            if str(item).strip()
        ]
        if not terms:
            clue_text = str(clue.get("text") or "") + str(
                clue.get("critical_detail") or ""
            )
            terms = [item for item in anchors if item in clue_text][:3]
            if len(terms) < 2:
                terms = anchors[:2] or [str(clue.get("id") or "线索")]
        clue["reveal_terms"] = list(dict.fromkeys(terms))
        if not str(clue.get("truth_status") or "").strip():
            clue["truth_status"] = "true"
        if not str(clue.get("clue_role") or "").strip():
            clue["clue_role"] = (
                "red_herring"
                if str(clue.get("truth_status")) in {"misleading", "forged"}
                else "direct"
            )
        clues.append(clue)
    return clues


def _normalize_generated_conclusions(
    outline: dict[str, Any],
) -> list[dict[str, Any]]:
    """给结论补独立证据组：按 source_group 从 evidence_pool 推导。"""
    clues = [
        item for item in (outline.get("clues") or []) if isinstance(item, dict)
    ]
    by_id = {str(item.get("id") or ""): item for item in clues if item.get("id")}
    labels = {
        "physical": "现场实物",
        "observation": "现场观察",
        "document": "书面记录",
        "testimony": "人物证词",
    }
    conclusions: list[dict[str, Any]] = []
    for raw in outline.get("conclusions") or []:
        if not isinstance(raw, dict):
            continue
        conclusion = copy.deepcopy(raw)
        # 模型有时用 statement/claim/summary/title 表达结论正文；统一落回 text，
        # 供运行期结论账本与评测 Markdown 读取，避免渲染出空结论。
        if not str(conclusion.get("text") or "").strip():
            for alias in (
                "summary",
                "statement",
                "claim",
                "description",
                "content",
                "title",
            ):
                value = conclusion.get(alias)
                if isinstance(value, str) and value.strip():
                    conclusion["text"] = value.strip()
                    break
        # unlocks 结构在模型输出里可能是 list/str/dict，统一为 {"flags": [...]}，
        # 避免下游按 dict 读取时崩溃（如 _outline_known_flags / 结论工具）。
        unlocks = conclusion.get("unlocks")
        if isinstance(unlocks, list):
            flags = [str(item).strip() for item in unlocks if str(item).strip()]
            conclusion["unlocks"] = {"flags": flags}
        elif isinstance(unlocks, str):
            text = unlocks.strip()
            conclusion["unlocks"] = {"flags": [text]} if text else {}
        elif isinstance(unlocks, dict):
            raw_flags = unlocks.get("flags")
            if isinstance(raw_flags, str):
                unlocks = {**unlocks, "flags": [raw_flags.strip()] if raw_flags.strip() else []}
            elif not isinstance(raw_flags, list):
                unlocks = {**unlocks, "flags": []}
            conclusion["unlocks"] = unlocks
        else:
            conclusion["unlocks"] = {}
        if not isinstance(conclusion.get("evidence_groups"), list) or not conclusion.get("evidence_groups"):
            pool = [
                str(item)
                for item in (
                    conclusion.get("evidence_pool")
                    or conclusion.get("clue_ids")
                    or []
                )
                if str(item) in by_id
            ]
            grouped: dict[str, list[str]] = {}
            for clue_id in pool:
                group = str(by_id[clue_id].get("source_group") or "unknown")
                grouped.setdefault(group, []).append(clue_id)
            conclusion["evidence_groups"] = [
                {
                    "id": f"gp_{group}",
                    "label": labels.get(group, group),
                    "source_groups": [group],
                    "clue_ids": ids,
                }
                for group, ids in grouped.items()
            ]
        conclusions.append(conclusion)
    return conclusions


def _first_text_field(item: dict[str, Any], keys: tuple[str, ...]) -> str:
    for key in keys:
        value = item.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
        if isinstance(value, (list, tuple)):
            joined = "；".join(str(entry).strip() for entry in value if str(entry).strip())
            if joined:
                return joined
        if isinstance(value, dict):
            joined = "；".join(
                str(entry).strip()
                for entry in value.values()
                if str(entry).strip()
            )
            if joined:
                return joined
    return ""


def _as_text_list(value: Any) -> list[str]:
    if value in (None, "", [], {}):
        return []
    if isinstance(value, (list, tuple, set)):
        return [str(entry).strip() for entry in value if str(entry).strip()]
    if isinstance(value, dict):
        return [
            str(entry).strip()
            for entry in value.values()
            if str(entry).strip()
        ]
    return [str(value).strip()] if str(value).strip() else []


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def normalize_generated_hazard_triggers(
    outline: dict[str, Any],
    *,
    ruleset_id: str = "",
) -> list[dict[str, Any]]:
    """归一/补全异常/压力触发（兼容旧字段名），确保绑定节点、机制与失败后果。"""
    data = outline if isinstance(outline, dict) else {}
    facts = data.get("case_facts") if isinstance(data.get("case_facts"), dict) else {}
    subject = str(facts.get("subject") or "失踪者").strip()
    place = str(facts.get("place") or "主要现场").strip()
    item_name = str(facts.get("item") or "现场遗留物").strip()
    cause = str(facts.get("cause") or "现场痕迹被人为整理过").strip()
    motive = str(facts.get("motive") or "有人刻意隐瞒真相").strip()
    nodes = [
        node
        for node in (data.get("key_nodes") or [])
        if isinstance(node, dict) and str(node.get("id") or "").strip()
    ]
    node_by_id = {
        str(node.get("id")).strip(): str(node.get("title") or node.get("id")).strip()
        for node in nodes
    }
    clue_nodes = {
        str(clue.get("id")).strip(): str(clue.get("node_id") or "").strip()
        for clue in (data.get("clues") or [])
        if isinstance(clue, dict) and str(clue.get("id") or "").strip()
    }
    valid_clue_ids = set(clue_nodes)
    valid_conclusion_ids = {
        str(item.get("id")).strip()
        for item in (data.get("conclusions") or [])
        if isinstance(item, dict) and str(item.get("id") or "").strip()
    }
    valid_ending_ids = {
        str(item.get("id")).strip()
        for item in (data.get("endings") or [])
        if isinstance(item, dict) and str(item.get("id") or "").strip()
    }
    raw_items = get_story_triggers(data)
    resolved_ruleset = str(ruleset_id or "")
    should_have = profile_for_ruleset(resolved_ruleset).story_requires_san_triggers
    if not raw_items and should_have and nodes:
        # 规则集要求时至少保留一条绑定核心异常的触发（rubric 硬要求）。
        chosen = nodes[len(nodes) // 2]
        raw_items = [
            {
                "id": f"san_{str(chosen.get('id') or '').strip()}",
                "node_id": str(chosen.get("id") or "").strip(),
            }
        ]
    normalized: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for index, raw_item in enumerate(raw_items):
        item = copy.deepcopy(raw_item)
        node_id = str(item.get("node_id") or "").strip()
        if node_id not in node_by_id:
            node_id = (
                str(nodes[min(index, len(nodes) - 1)].get("id") or "").strip()
                if nodes
                else node_id
            )
        node_title = node_by_id.get(node_id, node_id or "核心节点")
        trigger = _first_text_field(
            item,
            ("trigger", "trigger_scene", "scene", "description", "text"),
        )
        if not trigger:
            trigger = f"在「{node_title}」直面异常：{cause[:72]}"
        mechanism_ref = _first_text_field(
            item,
            ("mechanism_ref", "mechanism", "mechanism_link", "core_mechanism"),
        )
        if not mechanism_ref:
            mechanism_ref = (
                f"「{node_title}」中的异常与「{cause[:56]}」相关，"
                f"背后动因是「{motive[:56]}」"
            )
        failure_effect = _first_text_field(
            item,
            (
                "failure_effect",
                "failure_symptom",
                "failure_consequence",
                "symptom",
                "consequence",
                "effect",
            ),
        )
        if not failure_effect:
            failure_effect = (
                f"理智检定失败后对「{node_title}」相关的异常产生强烈回避或强迫复核，"
                "需同伴核对证据后才能继续调查。"
            )
        recovery = _first_text_field(
            item,
            (
                "recovery_condition",
                "recovery",
                "ongoing_effect",
                "lasting_effect",
                "after_effect",
            ),
        )
        if not recovery:
            recovery = (
                "离开异常源并在安全场景与同伴核对证据、完成安抚后恢复；"
                "否则持续影响后续调查行动与判断。"
            )
        linked_clues = list(
            dict.fromkeys(
                _as_text_list(item.get("linked_clues"))
                + _as_text_list(item.get("clue_ids"))
                + _as_text_list(item.get("clues"))
            )
        )
        linked_conclusions = list(
            dict.fromkeys(
                _as_text_list(item.get("linked_conclusions"))
                + _as_text_list(item.get("conclusion_ids"))
            )
        )
        ending_refs = list(
            dict.fromkeys(
                _as_text_list(item.get("ending_refs"))
                + _as_text_list(item.get("ending_ids"))
                + _as_text_list(item.get("linked_endings"))
            )
        )
        # 过滤无效引用，避免评测发现悬空线索/结论/结局引用。
        if valid_clue_ids:
            linked_clues = [entry for entry in linked_clues if entry in valid_clue_ids]
        if valid_conclusion_ids:
            linked_conclusions = [
                entry for entry in linked_conclusions if entry in valid_conclusion_ids
            ]
        if valid_ending_ids:
            ending_refs = [entry for entry in ending_refs if entry in valid_ending_ids]
        # 若触发关联的线索全部属于另一个节点，则把触发对齐到该节点，
        # 避免“标注节点与触发内容不符”。
        mapped_nodes = [
            clue_nodes.get(clue_id, "")
            for clue_id in linked_clues
            if clue_nodes.get(clue_id, "")
        ]
        if mapped_nodes and node_id not in set(mapped_nodes):
            counts: dict[str, int] = {}
            for mapped in mapped_nodes:
                counts[mapped] = counts.get(mapped, 0) + 1
            node_id = max(counts.items(), key=lambda pair: (pair[1], pair[0]))[0]
            item["node_id"] = node_id
        elif not linked_clues and node_by_id:
            matched_titles = [
                candidate_id
                for candidate_id, title in node_by_id.items()
                if len(title) >= 2 and title in trigger
            ]
            if len(matched_titles) == 1 and matched_titles[0] != node_id:
                node_id = matched_titles[0]
                item["node_id"] = node_id
        key = (node_id, trigger)
        if key in seen:
            continue
        seen.add(key)
        item.update(
            {
                "id": str(item.get("id") or f"trigger_{node_id or index + 1}").strip(),
                "node_id": node_id,
                "trigger": trigger,
                "check_kind": str(
                    item.get("check_kind")
                    or item.get("skill")
                    or item.get("check_skill")
                    or profile_for_ruleset(ruleset_id).story_trigger_check_kind
                ).strip(),
                "success_loss": max(0, _safe_int(item.get("success_loss"), 0)),
                "failure_loss": max(1, _safe_int(item.get("failure_loss"), 1)),
                "failure_effect": failure_effect,
                "recovery_condition": recovery,
                "mechanism_ref": mechanism_ref,
                "linked_clues": linked_clues,
                "linked_conclusions": linked_conclusions,
                "ending_refs": ending_refs,
            }
        )
        normalized.append(item)
    return normalized


def _compact_overlap_text(value: Any) -> str:
    return re.sub(
        r"[\s，。！？、；：,.!?;:'\"“”‘’（）()《》【】\[\]—\-]+", "", str(value or "")
    )


def _text_bigrams(text: str) -> set[str]:
    return {text[index : index + 2] for index in range(max(0, len(text) - 1))}


def _fact_covered_by_opening(fact: str, opening: str) -> bool:
    compact_fact = _compact_overlap_text(fact)
    compact_opening = _compact_overlap_text(opening)
    if len(compact_fact) < 8 or not compact_opening:
        return False
    if compact_fact in compact_opening:
        return True
    fact_grams = _text_bigrams(compact_fact)
    if not fact_grams:
        return False
    sentences = [
        item for item in re.split(r"[。！？!?；;\n]", opening) if item.strip()
    ]
    for sentence in sentences:
        sentence_grams = _text_bigrams(_compact_overlap_text(sentence))
        if sentence_grams and len(fact_grams & sentence_grams) / len(fact_grams) >= 0.7:
            return True
    return False


def _repair_opening_node_duplication(story: dict[str, Any]) -> list[dict[str, Any]]:
    opening = str(story.get("opening") or "").strip()
    if not opening:
        return []
    nodes = [
        node
        for node in (story.get("key_nodes") or [])
        if isinstance(node, dict)
    ]
    if not nodes:
        return []
    first = nodes[0]
    facts = [
        str(item).strip()
        for item in (first.get("required_facts") or [])
        if str(item).strip()
    ]
    if not facts:
        return []
    kept = [fact for fact in facts if not _fact_covered_by_opening(fact, opening)]
    if len(kept) == len(facts):
        return []
    if not kept:
        title = str(first.get("title") or first.get("id") or "首个节点").strip()
        kept = [
            f"在「{title}」完成现场检查，获取开场尚未出现的新信息或可验证线索。"
        ]
    first["required_facts"] = kept
    return [
        {
            "field": "key_nodes.required_facts",
            "action": "trimmed_opening_duplicate",
            "node_id": str(first.get("id") or ""),
            "removed_count": len(facts) - len(kept),
        }
    ]


def repair_story_quality_contract(
    story: dict[str, Any],
    *,
    ruleset_id: str = "",
) -> dict[str, Any]:
    """生成后结构修复：补齐触发/NPC 契约并记录修复血缘，不改核心事实。"""
    if not isinstance(story, dict):
        return story
    data = copy.deepcopy(story)
    repairs: list[dict[str, Any]] = []
    resolved_ruleset = str(
        ruleset_id
        or (
            (data.get("ruleset") or {}).get("id")
            if isinstance(data.get("ruleset"), dict)
            else ""
        )
        or ""
    )
    from app.domain.story_generation_gate import normalize_case_facts

    data["case_facts"] = normalize_case_facts(
        data.get("case_facts"), story=data
    )
    before_triggers = get_story_triggers(data)
    normalized_triggers = normalize_generated_hazard_triggers(
        data, ruleset_id=resolved_ruleset
    )
    if normalized_triggers and normalized_triggers != before_triggers:
        set_story_triggers(data, normalized_triggers)
        repairs.append(
            {
                "field": HAZARD_TRIGGERS_FIELD,
                "action": "normalized",
                "count": len(normalized_triggers),
            }
        )
    from app.domain.story_depth import (
        enrich_character_profile,
        normalize_npc_consistency,
        repair_item_custody_conflicts,
    )

    facts = (
        data.get("case_facts")
        if isinstance(data.get("case_facts"), dict)
        else {}
    )
    raw_npcs = data.get("npcs")
    if isinstance(raw_npcs, list):
        enriched_npcs = [
            enrich_character_profile(npc, facts, index=index)
            for index, npc in enumerate(raw_npcs)
            if isinstance(npc, dict)
        ]
        if enriched_npcs != raw_npcs:
            data["npcs"] = enriched_npcs
            repairs.append({"field": "npcs.profile", "action": "normalized"})
    if isinstance(data.get("antagonist"), dict) and data["antagonist"]:
        before_antagonist = copy.deepcopy(data["antagonist"])
        data["antagonist"] = enrich_character_profile(
            data["antagonist"], facts, index=3
        )
        if data["antagonist"] != before_antagonist:
            repairs.append(
                {"field": "antagonist.profile", "action": "normalized"}
            )
    repairs.extend(normalize_npc_consistency(data))
    repairs.extend(repair_item_custody_conflicts(data))
    repairs.extend(_repair_opening_node_duplication(data))
    from app.domain.story_generation_gate import repair_story_placeholder_residues

    data = repair_story_placeholder_residues(data)
    if repairs:
        existing = list(data.get("quality_repairs") or [])
        merged: list[dict[str, Any]] = []
        seen: set[str] = set()
        for entry in [*existing, *repairs]:
            key = str(sorted(entry.items(), key=lambda pair: pair[0]))
            if key not in seen:
                seen.add(key)
                merged.append(entry)
        data["quality_repairs"] = merged
    return data


def _normalize_generated_foreshadowing(outline: dict[str, Any]) -> None:
    """兼容紧凑模型输出的伏笔字段（plant_node/payoff_node/advance_nodes）。"""
    nodes = [
        node for node in (outline.get("key_nodes") or []) if isinstance(node, dict)
    ]
    node_ids = [str(node.get("id") or "") for node in nodes if node.get("id")]
    if not node_ids:
        return
    node_id_set = set(node_ids)
    default_setup = node_ids[0]
    default_payoff = node_ids[-1]
    records = [
        item
        for item in (outline.get("foreshadowing_records") or [])
        if isinstance(item, dict)
    ]
    if not records:
        return
    normalized: list[dict[str, Any]] = []
    for index, raw in enumerate(records):
        record = copy.deepcopy(raw)
        fid = str(record.get("id") or f"fs_{index + 1}").strip()
        setup = str(
            record.get("setup_node")
            or record.get("plant_node")
            or default_setup
        ).strip()
        payoff = str(
            record.get("expected_payoff_node")
            or record.get("payoff_node")
            or default_payoff
        ).strip()
        if setup not in node_id_set:
            setup = default_setup
        if payoff not in node_id_set:
            payoff = default_payoff
        advance_raw = record.get("advance_nodes") or record.get("advance_node") or []
        if isinstance(advance_raw, str):
            advance_raw = [advance_raw]
        advance_nodes = [
            str(item).strip() for item in advance_raw if str(item).strip() in node_id_set
        ]
        content = (
            record.get("content")
            or record.get("signal")
            or record.get("expected_payoff")
            or record.get("description")
            or fid
        )
        tier = str(record.get("tier") or "").strip()
        status = str(record.get("status") or "").strip()
        operations = record.get("operations") if isinstance(record.get("operations"), list) else []
        if not operations:
            ops: list[dict[str, str]] = [{"node_id": setup, "op": "plant"}]
            for advance in advance_nodes:
                if advance not in {setup, payoff}:
                    ops.append({"node_id": advance, "op": "advance"})
            if payoff != setup:
                ops.append({"node_id": payoff, "op": "reveal"})
            else:
                ops.append({"node_id": payoff, "op": "reveal"})
            operations = ops
        record.update(
            {
                "id": fid,
                "content": str(content),
                "hint_level": str(record.get("hint_level") or "线索"),
                "tier": tier if tier in {"strategic", "tactical"} else "tactical",
                "setup_node": setup,
                "expected_payoff_node": payoff,
                "expected_payoff_act": str(record.get("expected_payoff_act") or "final"),
                "status": status if status in {"planned", "planted", "paid"} else "planned",
                "linked_characters": list(record.get("linked_characters") or []),
                "linked_clues": list(record.get("linked_clues") or []),
                "linked_conclusions": list(record.get("linked_conclusions") or []),
                "weight": str(
                    record.get("weight")
                    or ("heavy" if index == 0 else "light")
                ),
                "plant_count": int(record.get("plant_count") or 0),
                "advance_count": int(record.get("advance_count") or 0),
                "payoff_count": int(record.get("payoff_count") or 0),
                "operations": operations,
            }
        )
        normalized.append(record)
    outline["foreshadowing_records"] = normalized
    record_ids = {str(item.get("id") or "") for item in normalized}
    raw_plan = outline.get("foreshadowing_plan")
    plan = [
        item
        for item in (raw_plan if isinstance(raw_plan, list) else [])
        if isinstance(item, dict)
        and str(item.get("node_id") or "") in node_id_set
        and isinstance(item.get("ops"), list)
    ]
    has_record_ops = any(
        isinstance(op, dict) and str(op.get("foreshadow_id") or "") in record_ids
        for item in plan
        for op in item.get("ops") or []
    )
    if not has_record_ops:
        plan_by_node: dict[str, list[dict[str, str]]] = {}
        for record in normalized:
            for op in record.get("operations") or []:
                if not isinstance(op, dict):
                    continue
                node_id = str(op.get("node_id") or "")
                op_name = str(op.get("op") or "")
                if node_id in node_id_set and op_name:
                    plan_by_node.setdefault(node_id, []).append(
                        {"foreshadow_id": str(record.get("id") or ""), "op": op_name}
                    )
        plan = [
            {"node_id": node_id, "ops": ops}
            for node_id, ops in plan_by_node.items()
            if ops
        ]
    outline["foreshadowing_plan"] = plan


def _normalize_case_facts_aliases(raw: Any) -> dict[str, Any]:
    """把模型常见 who/when/where/why/how 键名映射到领域规范 case_facts。"""
    if not isinstance(raw, dict):
        return {}
    facts = copy.deepcopy(raw)
    aliases = (
        ("subject", ("who", "person", "victim", "missing_person", "核心人物")),
        ("time_anchor", ("when", "time", "时间")),
        ("place", ("where", "location", "site", "地点")),
        ("motive", ("why", "motive_reason", "动机")),
        ("cause", ("how", "cause_detail", "经过", "原因")),
        ("item", ("key_item", "object", "artifact", "关键物品")),
    )
    for canonical, keys in aliases:
        current = facts.get(canonical)
        if isinstance(current, str) and current.strip():
            continue
        if current not in (None, "", [], {}):
            continue
        for key in keys:
            value = facts.get(key)
            if isinstance(value, str) and value.strip():
                facts[canonical] = value.strip()
                break
            if isinstance(value, dict):
                for nested_key in ("text", "name", "value", "description"):
                    nested = value.get(nested_key)
                    if isinstance(nested, str) and nested.strip():
                        facts[canonical] = nested.strip()
                        break
                if facts.get(canonical):
                    break
    return facts


def normalize_generated_outline(
    outline: dict[str, Any],
    *,
    available_tools: set[str] | None = None,
    ruleset_id: str = "",
) -> dict[str, Any]:
    """生成大纲进入蓝图前的确定性归一：gm_truth + 链接回退边 + 结局条件。"""
    from app.domain.story_truth import build_gm_truth

    result = copy.deepcopy(outline or {})
    from app.domain.story_generation_gate import normalize_case_facts

    result["case_facts"] = normalize_case_facts(
        result.get("case_facts"), story=result
    )
    if not str(result.get("gm_truth") or "").strip():
        result["gm_truth"] = build_gm_truth(
            result.get("case_facts") if isinstance(result.get("case_facts"), dict) else None
        )
    if "key_nodes" in result:
        result["key_nodes"] = normalize_generated_links(result, ruleset_id=ruleset_id)
    if "clues" in result:
        result["clues"] = _normalize_generated_clues(result)
    if "conclusions" in result:
        result["conclusions"] = _normalize_generated_conclusions(result)
    if (
        has_story_triggers(result)
        or profile_for_ruleset(ruleset_id).story_requires_san_triggers
    ):
        set_story_triggers(
            result,
            normalize_generated_hazard_triggers(result, ruleset_id=ruleset_id),
        )
    if "endings" in result:
        result["endings"] = normalize_ending_conditions(
            result, available_tools=available_tools
        )
    _normalize_generated_foreshadowing(result)
    from app.domain.story_depth import ensure_story_depth
    from app.domain.story_planning import ensure_story_planning

    # 归一后再从完整大纲事实派生缺失/占位字段（模型可能用别名或空值）。
    result["case_facts"] = normalize_case_facts(
        result.get("case_facts"), story=result
    )
    result = ensure_story_depth(result)
    result = ensure_story_planning(result)
    return result


# 兼容旧函数名（旧调用方/脚本仍可 import；实现已通用化）。
normalize_generated_san_triggers = normalize_generated_hazard_triggers
