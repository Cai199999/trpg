"""地图区域详情：按当前时间、故事标签与已发现线索实时生成描述。"""

from __future__ import annotations

from typing import Any

from app.domain.errors import GameError
from app.domain.tags import tag_labels
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session


class MapService:
    def __init__(self, repo: GameRepository | None = None) -> None:
        self.repo = repo or GameRepository()

    def zone_detail(
        self, room_id: int, zone_id: str, profile_id: int | None = None
    ) -> dict[str, Any]:
        with db_session() as session:
            room = self.repo.get_room(session, room_id)
            if room is None:
                raise GameError("ROOM_NOT_FOUND", "房间不存在", 404)
            member = (
                self.repo.get_member_by_profile(session, room.id, profile_id)
                if profile_id is not None
                else self.repo.get_member(session, room.id)
            )
            if member is None:
                raise GameError("NOT_MEMBER", "你不是这个房间的成员", 403)
            scene = self.repo.get_scene(session, room.id)
            if scene is None:
                raise GameError("SCENE_NOT_FOUND", "场景不存在", 404)
            scene_json = scene.scene_json or {}
            zone = next(
                (
                    item
                    for item in scene_json.get("zones", [])
                    if item.get("id") == zone_id
                ),
                None,
            )
            if zone is None:
                raise GameError("ZONE_NOT_FOUND", "区域不存在", 404)

            state = dict(room.state_json or {})
            # 分头场景使用自己的地图与场景状态。
            membership = dict(state.get("scene_membership") or {})
            scene_id = (
                membership.get(str(profile_id)) if profile_id is not None else None
            )
            if scene_id:
                scene_entity = (state.get("scene_states") or {}).get(scene_id) or {}
                scene_state = dict(scene_entity.get("state") or {})
                state = {**state, **scene_state}
                if isinstance(scene_entity.get("map"), dict):
                    scene_json = scene_entity["map"]
                    zone = next(
                        (
                            item
                            for item in scene_json.get("zones", [])
                            if item.get("id") == zone_id
                        ),
                        None,
                    )
                    if zone is None:
                        raise GameError("ZONE_NOT_FOUND", "区域不存在", 404)
            run_sheet = room.run_sheet_json or {}
            visible = bool(zone.get("visible", True))
            if not visible:
                detail = "这里仍被迷雾笼罩，尚未探索。"
            else:
                base = (
                    zone.get("detail")
                    or f"{zone.get('name', zone_id)}是当前场景的一部分。"
                )
                labels = tag_labels(state.get("tags", []))
                clue_ids = set(state.get("clues", []))
                clue_texts = [
                    clue.get("text", "")
                    for clue in run_sheet.get("clues", [])
                    if clue.get("id") in clue_ids
                ]
                parts = [base]
                if labels:
                    parts.append(f"故事元素：{'、'.join(labels)}。")
                parts.append(f"当前时间：{int(state.get('clock_min', 0))} 分钟。")
                if clue_texts:
                    parts.append(f"已发现线索：{'；'.join(clue_texts)}")
                else:
                    parts.append("尚未发现明确线索。")
                detail = " ".join(parts)

            return {
                "zone_id": zone_id,
                "name": zone.get("name", zone_id),
                "kind": zone.get("kind", ""),
                "visible": visible,
                "detail": detail,
                "tags": tag_labels(state.get("tags", [])),
                "clock_min": int(state.get("clock_min", 0)),
            }
