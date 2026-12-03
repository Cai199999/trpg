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
