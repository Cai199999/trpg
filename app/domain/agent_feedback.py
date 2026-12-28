"""单条 Agent 输出反馈的原因标签与备注编解码。

- 原因标签是规则数据，前端通过接口读取，不在页面脚本里另写一份；
- 为兼容现有 `Feedback` 表（不改表结构），标签以结构化前缀写入
  `Feedback.comment`，其余内容保留为玩家的一句话备注；
- 本模块只做纯数据处理，不访问数据库。
"""

from __future__ import annotations

from typing import Any, Iterable

# 原因标签：code 稳定存入 comment，label 用于展示，ratings 限制适用赞/踩。
AGENT_FEEDBACK_REASONS: tuple[dict[str, Any], ...] = (
    {"code": "off_character", "label": "跳戏", "ratings": ("down",)},
    {"code": "repetitive", "label": "重复", "ratings": ("down",)},
    {"code": "over_explaining", "label": "解释腔", "ratings": ("down",)},
    {"code": "factual_error", "label": "事实错误", "ratings": ("down",)},
    {"code": "pacing_too_fast", "label": "节奏太快", "ratings": ("down",)},
    {"code": "pacing_too_slow", "label": "节奏太慢", "ratings": ("down",)},
    {"code": "npc_inconsistent", "label": "NPC 不一致", "ratings": ("down",)},
    {"code": "ai_overreach", "label": "AI 越权", "ratings": ("down",)},
    {"code": "helpful", "label": "有帮助", "ratings": ("up",)},
)

_REASON_BY_CODE = {item["code"]: item for item in AGENT_FEEDBACK_REASONS}
_TAGS_PREFIX = "[agent-feedback:tags="
_MAX_TAGS = 8

# 单条 Agent 反馈的归因主体。
# - host_agent：对局主持 Agent（开局后 narration/gm/hint 消息）；
# - story_agent：故事生成 Agent（筹备助手/生成输出）；
# - kp_agent：旧版对局主持消息反馈命名，保留为 host_agent 的兼容别名读取；
# - ai_player_agent / character_agent / branch_agent：独立子飞轮。
AGENT_FEEDBACK_TYPES: tuple[str, ...] = (
    "host_agent",
    "story_agent",
    "kp_agent",
    "ai_player_agent",
    "character_agent",
    "branch_agent",
)
AGENT_FEEDBACK_ALIASES: dict[str, str] = {"kp_agent": "host_agent"}


def normalize_feedback_agent_type(agent_type: str) -> str:
    """把反馈主体归一到当前命名；旧 kp_agent 作为 host_agent 兼容别名。"""
    raw = str(agent_type or "").strip()
    return AGENT_FEEDBACK_ALIASES.get(raw, raw)


def agent_type_from_target_id(target_id: str) -> tuple[str, str]:
    """从 `agent:<agent_type>:<message_id>` 解出原始主体与消息 id。"""
    text = str(target_id or "")
    if not text.startswith("agent:"):
        return "", ""
    parts = text.split(":", 2)
    if len(parts) < 2:
        return "", ""
    return parts[1], (parts[2] if len(parts) > 2 else "")


def list_agent_feedback_reasons(rating: str | None = None) -> list[dict[str, Any]]:
    """返回可选原因标签；传 rating 时只返回该赞/踩适用的标签。"""
    normalized = str(rating or "").strip().lower()
    rows = []
    for item in AGENT_FEEDBACK_REASONS:
        if normalized and normalized not in item["ratings"]:
            continue
        rows.append(
            {
                "code": item["code"],
                "label": item["label"],
                "ratings": list(item["ratings"]),
            }
        )
    return rows


def is_known_reason(code: str) -> bool:
    return str(code or "") in _REASON_BY_CODE


def is_reason_allowed(code: str, rating: str) -> bool:
    item = _REASON_BY_CODE.get(str(code or ""))
    if item is None:
        return False
    return str(rating or "").strip().lower() in item["ratings"]


def normalize_reason_tags(
    tags: Iterable[str] | None, rating: str
) -> tuple[list[str], str | None]:
    """校验并规范化原因标签。

    返回 `(tags, error_code)`；error_code 为 `FEEDBACK_REASON_INVALID` 或
    `FEEDBACK_REASON_RATING_MISMATCH`，正常时为 None。
    """
    normalized: list[str] = []
    raw_items = tags if isinstance(tags, (list, tuple, set)) else []
    for raw in raw_items:
        code = str(raw or "").strip()
        if not code:
            continue
        if code not in _REASON_BY_CODE:
            return [], "FEEDBACK_REASON_INVALID"
        if not is_reason_allowed(code, rating):
            return [], "FEEDBACK_REASON_RATING_MISMATCH"
        if code not in normalized:
            normalized.append(code)
    if len(normalized) > _MAX_TAGS:
        return [], "FEEDBACK_REASON_TOO_MANY"
    return normalized, None


def encode_agent_feedback_comment(reason_tags: Iterable[str] | None, note: str = "") -> str:
    """把原因标签与备注编码进 `Feedback.comment`。

    无标签时原样保留备注，兼容旧数据与普通文本；有标签时使用固定前缀：
    `[agent-feedback:tags=code1,code2]\\n备注`。
    """
    cleaned_note = str(note or "").strip()
    tags: list[str] = []
    for raw in reason_tags or []:
        code = str(raw or "").strip()
        if not code or code in tags:
            continue
        if not is_known_reason(code):
            raise ValueError(f"unknown feedback reason: {code}")
        tags.append(code)
    if not tags:
        return cleaned_note
    prefix = f"{_TAGS_PREFIX}{','.join(tags)}]"
    return f"{prefix}\n{cleaned_note}" if cleaned_note else prefix


def decode_agent_feedback_comment(comment: str | None) -> dict[str, Any]:
    """解析 `Feedback.comment` 中的原因标签与备注；旧纯文本视为无标签备注。"""
    raw = str(comment or "")
    if not raw.startswith(_TAGS_PREFIX):
        return {"reason_tags": [], "note": raw.strip(), "raw": raw}
    closing = raw.find("]")
    if closing < 0:
        return {"reason_tags": [], "note": raw.strip(), "raw": raw}
    tag_part = raw[len(_TAGS_PREFIX) : closing]
    rest = raw[closing + 1 :]
    if rest.startswith("\n"):
        rest = rest[1:]
    tags: list[str] = []
    for code in tag_part.split(","):
        code = code.strip()
        if code and is_known_reason(code) and code not in tags:
            tags.append(code)
    return {"reason_tags": tags, "note": rest.strip(), "raw": raw}


def summarize_reason_tags(comments: Iterable[str | None]) -> dict[str, int]:
    """按原因 code 统计出现次数（同一条多标签各计一次）。"""
    counts: dict[str, int] = {}
    for comment in comments:
        for code in decode_agent_feedback_comment(comment)["reason_tags"]:
            counts[code] = counts.get(code, 0) + 1
    return counts
