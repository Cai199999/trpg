"""世界时钟：不依赖玩家行动，按真实时间独立推进世界并触发世界事件。"""

from __future__ import annotations

import threading
import time
from typing import Any

from sqlalchemy import select

from app.application.madness_service import MadnessService
from app.config import settings
from app.infrastructure.db.models import Room, RoomActionLock, utcnow
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session


class WorldClockWorker:
    """后台推进世界时间；玩家行动只看到当前节点的时间切片。"""

    def __init__(
        self,
        tick_seconds: float | None = None,
        minutes_per_tick: int | None = None,
    ) -> None:
        self.tick_seconds = (
            settings.world_clock_tick_seconds
            if tick_seconds is None
            else tick_seconds
        )
        self.minutes_per_tick = (
            settings.world_clock_minutes_per_tick
            if minutes_per_tick is None
            else minutes_per_tick
        )
        self.repo = GameRepository()
        self.madness = MadnessService(self.repo)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._loop, name="world-clock-worker", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=3)

    def _loop(self) -> None:
        while not self._stop.wait(self.tick_seconds):
            self.run_once()

    def run_once(self) -> int:
        """推进所有进行中房间的世界时钟；返回触发的世界事件数。"""
        fired = 0
        now = time.time()
        tick_seconds = max(0.001, float(self.tick_seconds))
        with db_session() as session:
            room_ids = list(
                session.scalars(
                    select(Room.id).where(Room.status == "playing").order_by(Room.id)
                ).all()
            )
            now_utc = utcnow()
            for room_id in room_ids:
                # 行动进行中（持有数据库租约）不推进世界时钟；无效回合也不会
                # 因后台 tick 而被记入世界时间。
                lock = session.get(RoomActionLock, int(room_id))
                if lock is not None and lock.expires_at is not None:
                    expires = lock.expires_at
                    if expires.tzinfo is None:
                        from datetime import timezone

                        expires = expires.replace(tzinfo=timezone.utc)
                    if expires > now_utc:
                        continue
                room = session.scalar(
                    select(Room).where(Room.id == int(room_id)).with_for_update()
                )
                if room is None:
                    continue
                state = dict(room.state_json or {})
                last_tick = state.get("world_clock_last_tick_at")
                if last_tick is None:
                    # 旧房间/新房间首个 tick 立即推进一次并记录时间锚点。
                    steps = 1
                else:
                    elapsed = now - float(last_tick or 0)
                    # 多个进程同时运行时，用时间锚点与行锁保证总速率仍为 1 tick。
                    steps = 1 if elapsed >= tick_seconds else 0
                if steps <= 0:
                    continue
                state["world_clock_last_tick_at"] = now
                before_clock = int(state.get("world_clock_min", 0) or 0)
                clock = before_clock + int(self.minutes_per_tick) * steps
                state["world_clock_min"] = clock
                # 短暂疯狂按世界时钟到期：先结算再写事件与状态。
                self.madness.expire_for_room(session, room, state)
                # 后台推进也必须写入世界时钟账本，调试和概览才能解释每次变化。
                self.repo.append_event(
                    session,
                    room,
                    "state.changed",
                    "table",
                    "table",
                    "system",
                    None,
                    {
                        "field": "world_clock_min",
                        "before": before_clock,
                        "after": clock,
                        "reason": "world_clock_tick",
                    },
                    canon=True,
                )
                fired_keys = {
                    str(item) for item in (state.get("world_events_fired") or [])
                }
                for event in (room.run_sheet_json or {}).get("world_events") or []:
                    if not isinstance(event, dict):
                        continue
                    key = str(event.get("id") or event.get("at_min") or "")
                    at_min = int(event.get("at_min") or 0)
                    if not key or key in fired_keys or at_min > clock:
                        continue
                    fired_keys.add(key)
                    fired += 1
                    text = str(
                        event.get("text")
                        or f"世界时间推进到 {clock} 分钟。"
                    )
                    self.repo.append_event(
                        session,
                        room,
                        "system.message",
                        "system",
                        "table",
                        "system",
                        None,
                        {
                            "text": text,
                            "world_clock_min": clock,
                            "world_event_id": key,
                        },
                    )
                state["world_events_fired"] = sorted(fired_keys)
                self.repo.update_state(session, room, state)
        return fired

    def preview(self, room: Room) -> dict[str, Any]:
        """只读预览：当前世界时钟与尚未触发的事件。"""
        state = dict(room.state_json or {})
        fired = set(state.get("world_events_fired") or [])
        pending = [
            event
            for event in (room.run_sheet_json or {}).get("world_events") or []
            if isinstance(event, dict)
            and str(event.get("id") or event.get("at_min") or "") not in fired
        ]
        return {
            "world_clock_min": int(state.get("world_clock_min", 0) or 0),
            "pending_world_events": pending,
        }
