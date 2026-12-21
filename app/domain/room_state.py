"""房间状态机。

P0 先打通 lobby → playing → paused/ended/cancelled；
voting/starting/wrapping 预留，后续补投票与赛后流程。
"""

from __future__ import annotations

from app.domain.errors import GameError

ROOM_STATES = (
    "lobby",
    "voting",
    "starting",
    "playing",
    "paused",
    "wrapping",
    "ended",
    "closed",
    "cancelled",
)

ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    "lobby": {"voting", "starting", "playing", "cancelled"},
    "voting": {"starting", "playing", "cancelled"},
    "starting": {"playing", "lobby"},
    "playing": {"paused", "wrapping", "ended", "cancelled"},
    "paused": {"playing", "ended", "cancelled"},
    "wrapping": {"ended"},
    "ended": {"closed"},
    "closed": set(),
    "cancelled": set(),
}


def assert_transition(current: str, target: str) -> None:
    if target not in ALLOWED_TRANSITIONS.get(current, set()):
        raise GameError(
            "ROOM_STATE_INVALID",
            f"房间状态 {current} 不能转到 {target}",
            409,
        )


def should_skip_story_prep(story_source: str | None, dm_mode: bool) -> bool:
    """预设故事 + 房主主持人（人类 KP + AI 辅助）直接跳过故事筹备阶段。

    预设故事开局前已完成定稿；该组合不再进入筹备对话、发布流程，
    也不再向对局主持/故事生成上下文注入筹备阶段的 story_brief 文本。
    """
    source = str(story_source or "preset").strip().lower()
    return bool(dm_mode) and source == "preset"


def story_prep_enabled(story_source: str | None, dm_mode: bool) -> bool:
    """当前房间是否需要故事筹备阶段。"""
    return bool(dm_mode) and not should_skip_story_prep(story_source, dm_mode)
