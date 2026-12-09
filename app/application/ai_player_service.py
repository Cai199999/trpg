"""AI 玩家行动 Agent：为 AI 座位生成一句可执行的玩家行动。

边界：
- 只生成“玩家想做什么”，不生成 GM 叙事、不掷骰、不改状态；
- 只使用该 AI 角色可见的公开信息与自己的角色卡；
- 真实模型失败时回退到确定性的保守行动，保证房间不卡住。
"""

from __future__ import annotations

import json
import threading
import time
from typing import Any

import httpx
from sqlalchemy import select

from app.config import settings
from app.infrastructure.db.models import Event, Room
from app.infrastructure.db.session import db_session
from app.infrastructure.llm.base import reasoning_effort_param

_FALLBACK_ACTIONS = (
    "我举灯环顾四周，检查离我最近的痕迹。",
    "我放轻脚步，靠近声音传来的方向观察。",
    "我先听一会儿周围的动静，再决定往哪走。",
)


class AIPlayerService:
    def choose_action(
        self,
        *,
        room_title: str,
        premise: str,
        node: dict[str, Any] | None,
        character: dict[str, Any],
        recent: list[str],
    ) -> str:
        return self.choose_turn(
            room_title=room_title,
            premise=premise,
            node=node,
            character=character,
            recent=recent,
        )["action"]

    def choose_turn(
        self,
        *,
        room_title: str,
        premise: str,
        node: dict[str, Any] | None,
        character: dict[str, Any],
        recent: list[str],
        companions: list[str] | None = None,
    ) -> dict[str, Any]:
        """返回 {"discussion", "messages", "vote", "action"}。"""
        action = ""
        discussion = ""
        messages: list[dict[str, str]] = []
        vote: dict[str, str] | None = None
        if settings.llm_provider != "mock" and settings.deepseek_api_key:
            data: dict[str, Any] = {}
            try:
                data = self._generate_turn(
                    room_title=room_title,
                    premise=premise,
                    node=node,
                    character=character,
                    recent=recent,
                    companions=companions or [],
                )
            except Exception:
                data = {}
            action = " ".join(str(data.get("action") or "").split()).strip()
            discussion = " ".join(
                str(data.get("discussion") or "").split()
            ).strip()
            for item in data.get("messages") or []:
                if not isinstance(item, dict):
                    continue
                text = " ".join(str(item.get("text") or "").split()).strip()
                speaker = str(item.get("speaker") or "").strip()
                if text:
                    messages.append({"speaker": speaker, "text": text[:120]})
            raw_vote = data.get("vote")
            if isinstance(raw_vote, dict):
                vote = {
                    "topic": str(raw_vote.get("topic") or "")[:60],
                    "result": str(raw_vote.get("result") or "")[:60],
                }
                if not vote["topic"] and not vote["result"]:
                    vote = None
            if not action:
                # 多轮 JSON 失败时，再单独生成一次纯行动，避免固定模板。
                try:
                    action = self._generate_simple_action(
                        room_title=room_title,
                        premise=premise,
                        node=node,
                        character=character,
                        recent=recent,
                    )
                except Exception:
                    action = ""
        if action:
            if not messages and discussion:
                messages = [{"speaker": "", "text": discussion[:120]}]
            return {
                "discussion": discussion[:80],
                "messages": messages[:4],
                "vote": vote,
                "action": action[:160],
            }
        return {
            "discussion": "",
            "messages": [],
            "vote": None,
            "action": self._fallback(node),
        }

    def vote_on_proposal(
        self,
        *,
        room_title: str,
        proposal: str,
        character: dict[str, Any],
        node: dict[str, Any] | None,
        recent: list[str],
        companions: list[str] | None = None,
    ) -> dict[str, str]:
        """独立 AI 对当前方案投票；失败时默认支持。"""
        if settings.llm_provider != "mock" and settings.deepseek_api_key:
            try:
                data = self._generate_vote(
                    room_title=room_title,
                    proposal=proposal,
                    character=character,
                    node=node,
                    recent=recent,
                    companions=companions or [],
                )
                vote = str(data.get("vote") or "").lower()
                if vote not in {"support", "oppose"}:
                    vote = "support"
                return {
                    "vote": vote,
                    "reason": str(data.get("reason") or "")[:80],
                    "alternative": str(data.get("alternative") or "")[:120],
                }
            except Exception:
                pass
        return {"vote": "support", "reason": "", "alternative": ""}

    def _generate_vote(
        self,
        *,
        room_title: str,
        proposal: str,
        character: dict[str, Any],
        node: dict[str, Any] | None,
        recent: list[str],
        companions: list[str],
    ) -> dict[str, Any]:
        background = character.get("background")
        background_text = (
            str(
                background.get("personal_description")
                or background.get("ideology")
                or ""
            )
            if isinstance(background, dict)
            else str(background or "")
        )
        system = (
            "你在桌上角色扮演游戏里扮演一名调查员，现在同伴提出了一个方案。"
            "用你的角色立场投票，只输出 JSON："
            '{"vote":"support|oppose","reason":"20 字内理由",'
            '"alternative":"如果反对，给出一个更具体的替代行动，20-50 字"}。'
            "不要泄露暗线或任务，不要替其他玩家行动，不要写系统用语；"
            "只能依据普通玩家也能看到的公开信息投票。"
        )
        user = {
            "room": room_title,
            "proposal": str(proposal or "")[:200],
            "character": {
                "name": character.get("name", ""),
                "occupation": character.get("occupation", ""),
                "background": background_text[:300],
                "secret_line": str(character.get("secret_line") or "")[:200],
            },
            "current_node": {
                "title": str((node or {}).get("title") or ""),
                "objective": str(
                    ((node or {}).get("guidance") or {}).get("story") or ""
                ),
            },
            "companions": [str(item) for item in companions[:6]],
            "recent_narration": [str(item)[:200] for item in recent[-2:]],
        }
        payload = {
            "model": settings.ai_player_model or settings.deepseek_model,
            "temperature": 0.6,
            "max_tokens": settings.ai_player_vote_max_tokens,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": json.dumps(user, ensure_ascii=False)},
            ],
            **reasoning_effort_param(),
        }
        headers = {
            "Authorization": f"Bearer {settings.deepseek_api_key}",
            "Content-Type": "application/json",
        }
        with httpx.Client(timeout=30) as client:
            response = client.post(
                f"{settings.deepseek_base_url.rstrip('/')}/chat/completions",
                json=payload,
                headers=headers,
            )
            response.raise_for_status()
            content = response.json()["choices"][0]["message"]["content"]
        text = str(content or "").strip()
        start = text.find("{")
        end = text.rfind("}")
        if start < 0 or end <= start:
            return {}
        data = json.loads(text[start : end + 1])
        return data if isinstance(data, dict) else {}

    @staticmethod
    def _fallback(node: dict[str, Any] | None) -> str:
        title = str((node or {}).get("title") or "")
        if title:
            return f"我压低声音，先检查「{title}」附近最明显的痕迹。"
        index = int((node or {}).get("_fallback_index") or 0) % len(_FALLBACK_ACTIONS)
        return _FALLBACK_ACTIONS[index]

    def reply_to_player(
        self,
        *,
        room_title: str,
        premise: str,
        node: dict[str, Any] | None,
        character: dict[str, Any],
        recent_narration: list[str],
        recent_chat: list[str],
        message: str,
    ) -> str:
        """AI 同伴在讨论区回应人类玩家；不得泄露暗线或私密信息。"""
        if settings.llm_provider != "mock" and settings.deepseek_api_key:
            try:
                text = self._generate_reply(
                    room_title=room_title,
                    premise=premise,
                    node=node,
                    character=character,
                    recent_narration=recent_narration,
                    recent_chat=recent_chat,
                    message=message,
                )
                text = " ".join(str(text or "").split()).strip()
                if text:
                    return text[:160]
            except Exception:
                pass
        return "我听见了。你先说说你看到了什么，我再判断。"

    def _generate_reply(
        self,
        *,
        room_title: str,
        premise: str,
        node: dict[str, Any] | None,
        character: dict[str, Any],
        recent_narration: list[str],
        recent_chat: list[str],
        message: str,
    ) -> str:
        background = character.get("background")
        background_text = (
            str(
                background.get("personal_description")
                or background.get("ideology")
                or ""
            )
            if isinstance(background, dict)
            else str(background or "")
        )
        system = (
            "你在桌上角色扮演游戏里扮演一名调查员，正在和同伴在桌边讨论。"
            "用这个角色的姓名、职业、性格和说话方式，回一句话给同伴。"
            "20–60 个中文字；只写对话，不写行动结果、不掷骰、不写系统用语。"
            "只能使用普通玩家也能看到的公开叙事与讨论信息；"
            "不得看到 DM 私密、暗骰或其他玩家私密消息；"
            "不得向其他玩家透露自己的暗线或任务，除非故事 Agent 明确要求。"
            "只输出回复文本，不要 JSON、引号或解释。"
        )
        user = {
            "room": room_title,
            "premise": str(premise or "")[:300],
            "character": {
                "name": character.get("name", ""),
                "occupation": character.get("occupation", ""),
                "background": background_text[:300],
                "secret_line": str(character.get("secret_line") or "")[:200],
            },
            "current_node": {
                "title": str((node or {}).get("title") or ""),
                "objective": str(
                    ((node or {}).get("guidance") or {}).get("story") or ""
                ),
            },
            "recent_narration": [str(item)[:200] for item in recent_narration[-2:]],
            "recent_chat": [str(item)[:160] for item in recent_chat[-6:]],
            "player_message": str(message or "")[:200],
        }
        payload = {
            "model": settings.ai_player_model or settings.deepseek_model,
            "temperature": 0.8,
            "max_tokens": settings.ai_player_action_max_tokens,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": json.dumps(user, ensure_ascii=False)},
            ],
            **reasoning_effort_param(),
        }
        headers = {
            "Authorization": f"Bearer {settings.deepseek_api_key}",
            "Content-Type": "application/json",
        }
        with httpx.Client(timeout=30) as client:
            response = client.post(
                f"{settings.deepseek_base_url.rstrip('/')}/chat/completions",
                json=payload,
                headers=headers,
            )
            response.raise_for_status()
            content = response.json()["choices"][0]["message"]["content"]
        return " ".join(str(content or "").split()).strip()

    def _generate_simple_action(
        self,
        *,
        room_title: str,
        premise: str,
        node: dict[str, Any] | None,
        character: dict[str, Any],
        recent: list[str],
    ) -> str:
        """多轮 JSON 失败时的纯行动兜底，避免固定模板反复。"""
        background = character.get("background")
        background_text = (
            str(
                background.get("personal_description")
                or background.get("ideology")
                or ""
            )
            if isinstance(background, dict)
            else str(background or "")
        )
        system = (
            "你在一场桌上角色扮演游戏里扮演一名调查员。"
            "根据场景、角色背景和最近发生的事，写一句你接下来要做的具体行动。"
            "第一人称、20–60 个中文字；只写行动，不写结果、不掷骰、"
            "不替其他玩家行动。只能使用公开信息；不得透露自己的暗线/任务，"
            "不得看到其他玩家看不到的信息。只输出行动文本。"
        )
        node_info = {
            "title": str((node or {}).get("title") or ""),
            "objective": str(((node or {}).get("guidance") or {}).get("story") or ""),
        }
        user = {
            "room": room_title,
            "premise": str(premise or "")[:300],
            "character": {
                "name": character.get("name", ""),
                "occupation": character.get("occupation", ""),
                "background": background_text[:300],
                "secret_line": str(character.get("secret_line") or "")[:200],
            },
            "current_node": node_info,
            "recent_narration": [str(item)[:200] for item in recent[-2:]],
        }
        payload = {
            "model": settings.ai_player_model or settings.deepseek_model,
            "temperature": 0.8,
            "max_tokens": settings.ai_player_action_max_tokens,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": json.dumps(user, ensure_ascii=False)},
            ],
            **reasoning_effort_param(),
        }
        headers = {
            "Authorization": f"Bearer {settings.deepseek_api_key}",
            "Content-Type": "application/json",
        }
        with httpx.Client(timeout=30) as client:
            response = client.post(
                f"{settings.deepseek_base_url.rstrip('/')}/chat/completions",
                json=payload,
                headers=headers,
            )
            response.raise_for_status()
            content = response.json()["choices"][0]["message"]["content"]
        return " ".join(str(content or "").split()).strip()[:160]

    def _generate_turn(
        self,
        *,
        room_title: str,
        premise: str,
        node: dict[str, Any] | None,
        character: dict[str, Any],
        recent: list[str],
        companions: list[str],
    ) -> dict[str, Any]:
        background = character.get("background")
        if isinstance(background, dict):
            background_text = str(
                background.get("personal_description")
                or background.get("ideology")
                or ""
            )
        else:
            background_text = str(background or "")
        system = (
            "你在一场桌上角色扮演游戏里扮演一名调查员，"
            "必须完全以这个角色的姓名、职业、性格和说话方式发言。"
            "根据场景、角色背景、同伴和最近发生的事，输出 JSON："
            '{"discussion":"以角色口吻对同伴说的一句话",'
            '"action":"你提议的具体行动"}。'
            "discussion 10–30 字，像角色本人在桌边开口，不要用 AI/系统口吻；"
            "action 第一人称、20–60 字；"
            "不写结果、不掷骰、不替其他玩家行动、不写系统或规则用语。"
            "只能使用普通玩家也能看到的公开叙事与讨论信息；"
            "不得看到 DM 私密、暗骰或其他玩家的私密消息；"
            "不得向其他玩家透露自己的暗线或任务，除非故事 Agent 明确要求。"
        )
        node_info = {
            "title": str((node or {}).get("title") or ""),
            "scene": str((node or {}).get("scene_id") or ""),
            "objective": str(((node or {}).get("guidance") or {}).get("story") or ""),
            "beats_done": int((node or {}).get("beats_done") or 0),
            "beats_required": int((node or {}).get("beats_required") or 1),
        }
        user = {
            "room": room_title,
            "premise": str(premise or "")[:300],
            "character": {
                "name": character.get("name", ""),
                "occupation": character.get("occupation", ""),
                "background": background_text[:300],
                "secret_line": str(character.get("secret_line") or "")[:200],
            },
            "companions": [str(item) for item in companions[:6]],
            "current_node": node_info,
            "recent_narration": [str(item)[:300] for item in recent[-3:]],
        }
        payload = {
            "model": settings.ai_player_model or settings.deepseek_model,
            "temperature": 0.8,
            "max_tokens": settings.ai_player_max_tokens,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": json.dumps(user, ensure_ascii=False)},
            ],
            **reasoning_effort_param(),
        }
        headers = {
            "Authorization": f"Bearer {settings.deepseek_api_key}",
            "Content-Type": "application/json",
        }
        with httpx.Client(timeout=30) as client:
            response = client.post(
                f"{settings.deepseek_base_url.rstrip('/')}/chat/completions",
                json=payload,
                headers=headers,
            )
            response.raise_for_status()
            content = response.json()["choices"][0]["message"]["content"]
        text = str(content or "").strip()
        start = text.find("{")
        end = text.rfind("}")
        if start < 0 or end <= start:
            return {}
        data = json.loads(text[start : end + 1])
        return data if isinstance(data, dict) else {}


class TurnTimeoutWorker:
    """严格轮转超时：主场景与分头场景都会自动跳过超时行动者。"""

    def __init__(
        self,
        timeout: float | None = None,
        tick: float | None = None,
    ) -> None:
        self.timeout = (
            settings.turn_timeout_seconds if timeout is None else timeout
        )
        self.tick = (
            settings.turn_timeout_tick_seconds if tick is None else tick
        )
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._loop, name="turn-timeout-worker", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=3)

    def _loop(self) -> None:
        while not self._stop.wait(self.tick):
            self.run_once()

    def run_once(self) -> int:
        """返回本次跳过的回合数。"""
        now = time.time()
        skipped = 0
        with db_session() as session:
            rooms = list(
                session.scalars(
                    select(Room).where(Room.status == "playing").order_by(Room.id)
                ).all()
            )
            for room in rooms:
                state = dict(room.state_json or {})
                changed = False
                order = [int(item) for item in (state.get("turn_order") or [])]
                if order:
                    index = int(state.get("turn_index", 0) or 0) % len(order)
                    started = float(state.get("turn_started_at", 0) or 0)
                    extended = bool(state.get("turn_timeout_extended"))
                    threshold = (
                        settings.turn_timeout_extend_seconds
                        if extended
                        else self.timeout
                    )
                    if not started:
                        state["turn_started_at"] = now
                        changed = True
                    elif now - started >= threshold:
                        if not extended:
                            # 第一次超时：只提醒并延长，不跳过。
                            state["turn_timeout_extended"] = True
                            state["turn_started_at"] = now
                            changed = True
                            self._announce(
                                session,
                                room,
                                order[index],
                                order[index],
                                visibility="table",
                                scene_id=None,
                                reminder=True,
                            )
                        else:
                            old_member = order[index]
                            index = (index + 1) % len(order)
                            state["turn_index"] = index
                            state["turn_member_id"] = order[index]
                            state["turn_started_at"] = now
                            state["turn_timeout_extended"] = False
                            proposals = dict(state.get("ai_proposals") or {})
                            for pid, proposal in proposals.items():
                                if (
                                    isinstance(proposal, dict)
                                    and proposal.get("status") == "pending"
                                    and int(proposal.get("member_id") or 0) == old_member
                                ):
                                    proposal["status"] = "expired"
                                    proposals[pid] = proposal
                            state["ai_proposals"] = proposals
                            changed = True
                            self._announce(
                                session,
                                room,
                                old_member,
                                order[index],
                                visibility="table",
                                scene_id=None,
                            )
                            skipped += 1
                scenes = dict(state.get("scene_states") or {})
                scene_changed = False
                for scene_id, scene in list(scenes.items()):
                    if not isinstance(scene, dict):
                        continue
                    scene_order = [
                        int(item) for item in (scene.get("turn_order") or [])
                    ]
                    if not scene_order:
                        continue
                    s_index = int(scene.get("turn_index", 0) or 0) % len(
                        scene_order
                    )
                    s_started = float(scene.get("turn_started_at", 0) or 0)
                    s_extended = bool(scene.get("turn_timeout_extended"))
                    s_threshold = (
                        settings.turn_timeout_extend_seconds
                        if s_extended
                        else self.timeout
                    )
                    if not s_started:
                        scene["turn_started_at"] = now
                        scenes[scene_id] = scene
                        scene_changed = True
                    elif now - s_started >= s_threshold:
                        participants = [
                            int(item) for item in (scene.get("participants") or [])
                        ]
                        visibility = (
                            f"scene:{scene_id}"
                            if len(participants) > 1
                            else f"player:{scene_order[s_index]}"
                        )
                        if not s_extended:
                            scene["turn_timeout_extended"] = True
                            scene["turn_started_at"] = now
                            scenes[scene_id] = scene
                            scene_changed = True
                            self._announce(
                                session,
                                room,
                                scene_order[s_index],
                                scene_order[s_index],
                                visibility=visibility,
                                scene_id=scene_id,
                                reminder=True,
                            )
                        else:
                            old_profile = scene_order[s_index]
                            s_index = (s_index + 1) % len(scene_order)
                            scene["turn_index"] = s_index
                            scene["turn_started_at"] = now
                            scene["turn_timeout_extended"] = False
                            scenes[scene_id] = scene
                            scene_changed = True
                            self._announce(
                                session,
                                room,
                                old_profile,
                                scene_order[s_index],
                                visibility=visibility,
                                scene_id=scene_id,
                            )
                            skipped += 1
                if scene_changed:
                    state["scene_states"] = scenes
                    changed = True
                if changed:
                    room.state_json = state
        return skipped

    @staticmethod
    def _member_name(session, room_id: int, member_id: int) -> str:
        from app.infrastructure.db.models import RoomCharacter, RoomMember

        member = session.get(RoomMember, member_id)
        if member is None:
            return "同伴"
        character = session.scalar(
            select(RoomCharacter).where(
                RoomCharacter.room_id == room_id,
                RoomCharacter.member_id == member.id,
            )
        )
        if character is not None:
            return str((character.state_json or {}).get("name") or "同伴")
        return "同伴"

    def _announce(
        self,
        session,
        room: Room,
        old_id: int,
        next_id: int,
        *,
        visibility: str,
        scene_id: str | None,
        reminder: bool = False,
    ) -> None:
        from app.application.game_service import GameService

        old_name = self._member_name(session, room.id, old_id)
        next_name = self._member_name(session, room.id, next_id)
        if reminder:
            text = (
                f"⏳ {old_name} 行动即将超时，已延长 "
                f"{int(settings.turn_timeout_extend_seconds)} 秒。"
                if old_name != "同伴"
                else f"⏳ 行动即将超时，已延长 "
                f"{int(settings.turn_timeout_extend_seconds)} 秒。"
            )
        else:
            text = (
                f"⌛ {old_name} 行动超时，轮到「{next_name}」。"
                if old_name != "同伴"
                else f"⌛ 行动超时，轮到「{next_name}」。"
            )
        GameService().repo.append_event(
            session,
            room,
            "system.message",
            "system",
            visibility,
            "system",
            None,
            {
                "text": text,
                "turn_skipped_from": None if reminder else old_id,
                "turn_skipped_to": None if reminder else next_id,
                "turn_timeout_reminder": reminder,
                "scene_id": scene_id,
            },
        )


class AIPlayerWorker:
    """后台让 AI 座位自主轮转：每个间隔最多执行一次 AI 行动。"""

    def __init__(
        self,
        interval: float | None = None,
        tick: float | None = None,
    ) -> None:
        import socket

        self.interval = interval or settings.ai_autoplay_interval_seconds
        self.tick = tick or settings.ai_autoplay_tick_seconds
        self.worker_id = f"{socket.gethostname()}:{id(self)}"
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._loop, name="ai-player-worker", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=3)

    def run_forever(self) -> None:
        while not self._stop.wait(self.tick):
            self.run_once()

    def _loop(self) -> None:
        self.run_forever()

    def run_once(self) -> int | None:
        """返回本 tick 生成了 AI 提议的 room_id；没有则 None。"""
        now = time.time()
        with db_session() as session:
            rooms = list(
                session.scalars(
                    select(Room).where(Room.status == "playing").order_by(Room.id)
                ).all()
            )
            target: int | None = None
            target_member: int | None = None
            for room in rooms:
                state = dict(room.state_json or {})
                if state.get("ai_autoplay") is not True:
                    continue
                if (state.get("settings") or {}).get("ai_auto_proposal") is False:
                    continue
                last_at = float(state.get("ai_autoplay_last_at", 0) or 0)
                if now - last_at < self.interval:
                    continue
                members = self._ai_members(session, room.id)
                if not members:
                    continue
                pending = state.get("pending_question")
                if isinstance(pending, dict):
                    pending_member = int(pending.get("member_id") or 0)
                    if pending_member in {member.id for member in members}:
                        continue
                last_narrative = session.scalar(
                    select(Event)
                    .where(
                        Event.room_id == room.id,
                        Event.type == "narrative.completed",
                    )
                    .order_by(Event.seq.desc())
                    .limit(1)
                )
                if last_narrative is None:
                    # 故事 Agent 还没有输出开场，AI 不提议。
                    continue
                narrative_seq = int(last_narrative.seq)
                last_action = session.scalar(
                    select(Event)
                    .where(
                        Event.room_id == room.id,
                        Event.type == "action.declared",
                    )
                    .order_by(Event.seq.desc())
                    .limit(1)
                )
                if last_action is not None and int(last_action.seq) > narrative_seq:
                    # 玩家行动已提交、GM 还没输出：AI 不插话。
                    continue
                # 以事件为准判断本轮是否已提议，避免状态被轮询/提示更新覆盖。
                recent_chats = session.scalars(
                    select(Event).where(
                        Event.room_id == room.id,
                        Event.type == "room.chat",
                        Event.seq > narrative_seq,
                    )
                ).all()
                proposed_ids = {
                    int((event.payload_json or {}).get("proposal_member_id") or 0)
                    for event in recent_chats
                    if (event.payload_json or {}).get("proposal_id")
                }
                candidates = [
                    item for item in members if item.id not in proposed_ids
                ]
                if not candidates:
                    # 本轮故事输出后所有 AI 都已提议；等新的 GM 叙事。
                    continue
                cursor = int(state.get("ai_proposal_cursor", 0) or 0)
                member = candidates[cursor % len(candidates)]
                state["ai_proposal_cursor"] = cursor + 1
                state["ai_autoplay_last_at"] = now
                room.state_json = state
                target = room.id
                target_member = member.id
                break
        if target is None or target_member is None:
            return None
        from app.application.game_service import GameService

        try:
            GameService().ai_player_action(
                target, host_profile_id=None, member_id=target_member
            )
        except Exception:
            pass
        return target

    @staticmethod
    def _ai_members(session, room_id: int):
        from app.infrastructure.db.models import RoomMember

        return list(
            session.scalars(
                select(RoomMember).where(
                    RoomMember.room_id == room_id, RoomMember.is_ai.is_(True)
                )
            ).all()
        )
