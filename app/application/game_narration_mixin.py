"""GameService 切片：叙事重掷（swipe）。

从 game_service.py 抽离末条叙事重掷与校验后处理流程，通过 Mixin 复用原服务依赖。
"""

from __future__ import annotations

from sqlalchemy import select

from app.domain.errors import GameError
from app.domain.views import SessionView
from app.infrastructure.db.models import Event
from app.infrastructure.db.session import db_session
from app.domain.rulesets.spi import active_sheet_for as active_sheet


class GameNarrationMixin:
    def swipe_last_narration(
        self,
        session_id: int,
        profile_id: int,
        instruction: str = "",
    ) -> SessionView:
        """为最近一回合生成正文变体（Swipe）；不改变已结算状态。"""
        with db_session() as session:
            room = self._require_room(session, session_id)
            member = self.repo.get_member_by_profile(session, room.id, profile_id)
            if member is None:
                raise GameError("MEMBER_NOT_FOUND", "你不在这个房间", 404)
            if room.status not in {"playing", "paused", "ended"}:
                raise GameError("ROOM_STATE_INVALID", "当前状态不能重写叙事", 409)
            latest = session.scalar(
                select(Event)
                .where(
                    Event.room_id == room.id,
                    Event.type == "narrative.completed",
                    Event.visibility == "table",
                )
                .order_by(Event.seq.desc())
                .limit(1)
            )
            if latest is None:
                raise GameError("NARRATION_NOT_FOUND", "没有可重写的叙事", 404)
            latest_seq = int(latest.seq)
            latest_event_id = int(latest.id)
            newer_action = session.scalar(
                select(Event)
                .where(
                    Event.room_id == room.id,
                    Event.type == "action.declared",
                    Event.seq > latest.seq,
                )
                .limit(1)
            )
            if newer_action is not None:
                raise GameError(
                    "SWIPE_NOT_LATEST",
                    "只能重写最近一回合的叙事；后续已有新行动",
                    409,
                )
            last_action = session.scalar(
                select(Event)
                .where(
                    Event.room_id == room.id,
                    Event.type == "action.declared",
                    Event.seq < latest.seq,
                )
                .order_by(Event.seq.desc())
                .limit(1)
            )
            last_action_payload = (
                dict(last_action.payload_json or {}) if last_action is not None else {}
            )
            action_text = str(last_action_payload.get("text") or "")
            payload = dict(latest.payload_json or {})
            base_text = str(payload.get("text") or "")
            is_ending = bool(payload.get("ending"))
            ruleset, pack = self._resolve_room_ruleset(session, room)
            room_character = self.repo.get_room_character_for_member(
                session, room.id, member.id
            )
            swipe_context = self.context_service.build(
                session,
                room,
                "action",
                action_text,
                ruleset=ruleset,
                pack=pack,
                phase="narrate",
                actor_character=room_character,
                viewer_profile_id=profile_id,
                turn_id=str(payload.get("turn_id") or ""),
            )
            swipe_context["narration_swipe"] = {
                "base": base_text,
                "action": action_text,
                "instruction": instruction,
            }
            secret_line = str(
                active_sheet(room_character).get("secret_line") or ""
            ) if room_character else ""
            run_sheet = room.run_sheet_json or {}
            state = dict(room.state_json or {})
        result, error = self._safe_respond(swipe_context, base_text)
        if error or not result.narration.strip():
            raise GameError("NARRATION_SWIPE_FAILED", "叙事换写失败", 503)
        text, trailing_hint, guard_issues = self._postprocess_narration(
            result.narration.strip(),
            run_sheet=run_sheet,
            secret_line=secret_line,
            ending_meta={"summary": ""} if is_ending else None,
            scene_pressure=swipe_context.get("scene_pressure"),
        )
        known_swipe_text = "\n".join(
            str(item.get("text") or "")
            for item in (swipe_context.get("messages") or [])
            if isinstance(item, dict)
        )
        validation = self.narration_validator.inspect(
            text,
            sheet=active_sheet(room_character) if room_character else {},
            state=state,
            run_sheet=run_sheet,
            clock_min=int(state.get("clock_min", 0)),
            ending=bool(is_ending),
            known_text=known_swipe_text,
            ruleset=ruleset,
        )
        if validation.hard:
            raise GameError(
                "NARRATION_SWIPE_INVALID",
                "; ".join(str(issue.get("detail")) for issue in validation.issues[:2]),
                422,
            )
        if is_ending:
            text = text.strip()
        elif trailing_hint and str(trailing_hint).rstrip().endswith(("？", "?")):
            text = self.narration_guard.ensure_question(f"{text}\n\n{trailing_hint}")
        elif not text.rstrip().endswith(("？", "?")):
            text = self.narration_guard.ensure_question(text)
        with db_session() as session:
            room = self._require_room(session, session_id)
            latest = session.get(Event, latest_event_id)
            if latest is None:
                raise GameError("NARRATION_NOT_FOUND", "没有可重写的叙事", 404)
            payload = dict(latest.payload_json or {})
            variants = list(payload.get("variants") or [])
            state_version = str(payload.get("turn_id") or "")
            if not variants:
                variants.append(
                    {
                        "id": "v0",
                        "text": base_text,
                        "state_version": state_version,
                    }
                )
            variant_id = f"v{len(variants)}"
            variants.append(
                {
                    "id": variant_id,
                    "text": text,
                    "state_version": state_version,
                }
            )
            payload["variants"] = variants
            payload["selected_variant_id"] = variant_id
            payload["text"] = text
            payload["flagged"] = sorted(
                set(payload.get("flagged") or []) | set(guard_issues)
            )
            latest.payload_json = payload
            session.add(latest)
            self.repo.append_event(
                session,
                room,
                "narration.swiped",
                "dm",
                "dm",
                "ai",
                None,
                {
                    "narrative_seq": latest_seq,
                    "variant_id": variant_id,
                    "turn_id": state_version,
                },
                canon=False,
            )
            return self._build_view(session, room, profile_id=profile_id)

