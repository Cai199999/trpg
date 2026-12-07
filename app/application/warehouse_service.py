"""故事外仓库：账号级持久道具的只读查询与搜索。

边界：
- 仓库不绑定角色；
- 只返回当前账号的 active 道具；
- 搜索同时匹配名称与描述；
- P0 只读；存入/带出在后续批次接入。
"""

from __future__ import annotations

from typing import Any

from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session


class WarehouseService:
    def __init__(self, repo: GameRepository | None = None) -> None:
        self.repo = repo or GameRepository()

    def list_items(self, query: str = "") -> list[dict[str, Any]]:
        with db_session() as session:
            user = self.repo.get_or_create_demo_user(session)
            items = self.repo.list_warehouse_items(session, user.id, query)
            return [self.repo.warehouse_item_to_dict(item) for item in items]
