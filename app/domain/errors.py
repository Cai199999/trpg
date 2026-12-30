class GameError(Exception):
    """领域错误，API 层统一映射为结构化响应。"""

    def __init__(self, code: str, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


class StaleRoomStateError(GameError):
    """乐观并发冲突：基于旧快照的写入与已提交的并发修改相互冲突。"""

    def __init__(
        self,
        room_id: int,
        *,
        expected: int,
        current: int,
        keys: list[str] | None = None,
    ) -> None:
        detail = f"（冲突字段：{'、'.join(keys)}）" if keys else ""
        super().__init__(
            "ROOM_STATE_CONFLICT",
            f"房间状态已被其他并发写入更新，请重试{detail}",
            409,
        )
        self.room_id = room_id
        self.expected = expected
        self.current = current
        self.keys = keys or []
