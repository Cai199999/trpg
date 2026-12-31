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

from app.application.ai_director_agent import AIDirectorAgent
from app.application.llm_usage_service import record_llm_usage
from app.config import settings
from app.infrastructure.db.models import Event, Room
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session
from app.infrastructure.llm.base import reasoning_effort_param

_FALLBACK_ACTIONS = (
    "我举灯环顾四周，检查离我最近的痕迹。",
    "我放轻脚步，靠近声音传来的方向观察。",
    "我先听一会儿周围的动静，再决定往哪走。",
)


def _text_bigrams(text: str) -> set[str]:
    chars = [char for char in str(text or "").lower() if char.isalnum()]
    if len(chars) < 2:
        return {str(text or "")} if text else set()
    return {"".join(chars[index : index + 2]) for index in range(len(chars) - 1)}


def public_party_members(session, room_id: int, members) -> list[dict[str, Any]]:
    """AI 同伴的公开资料；不把暗线原文交给调度 Agent。"""
    from app.infrastructure.db.models import RoomCharacter
    from app.domain.rulesets.spi import active_sheet_for as active_sheet

    party: list[dict[str, Any]] = []
    for member in members:
        room_character = session.scalar(
            select(RoomCharacter).where(
                RoomCharacter.room_id == room_id,
                RoomCharacter.member_id == member.id,
            )
        )
        if room_character is None:
            continue
        sheet = active_sheet(room_character)
        profile = AIPlayerService.public_character_profile(sheet)
        party.append(
            {
                "member_id": member.id,
                "name": profile["name"],
                "occupation": profile["occupation"],
                "age": profile["age"],
                "gender": profile["gender"],
                "background": profile["background"],
            }
        )
    return party


def _record_ai_player_usage(
    payload: dict[str, Any],
    data: dict[str, Any],
    action: str,
    **metadata: Any,
) -> None:
    record_llm_usage(
        purpose="ai_player",
        model=str(payload.get("model") or ""),
        usage=(data or {}).get("usage"),
        metadata={"action": action, **metadata},
    )


class AIPlayerService:
    @staticmethod
    def _speaker_party(session, room_id: int, members) -> list[dict[str, Any]]:
        return public_party_members(session, room_id, members)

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
            discussion = " ".join(str(data.get("discussion") or "").split()).strip()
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

    def choose_table_speaker(
        self,
        *,
        room_title: str,
        node: dict[str, Any] | None,
        narrative: str,
        party: list[dict[str, Any]],
        recent_chat: list[str] | None = None,
        player_action: str = "",
        exclude_member_ids: set[int] | None = None,
    ) -> int | None:
        """只选一名与当前叙事最有具体关系的 AI 同伴发言。

        返回 member_id；没有相关角色时返回 None。真实模型失败时用
        角色公开钩子与叙事的词面重合做保守兜底，仍然最多选一人。
        """
        excluded = {int(item) for item in (exclude_member_ids or set())}
        candidates = [
            item for item in party if int(item.get("member_id") or 0) not in excluded
        ]
        if not candidates:
            return None
        if (
            settings.ai_speaker_relevance_enabled
            and settings.llm_provider != "mock"
            and settings.deepseek_api_key
        ):
            try:
                member_id = self._generate_speaker(
                    room_title=room_title,
                    node=node,
                    narrative=narrative,
                    party=candidates,
                    recent_chat=recent_chat or [],
                    player_action=player_action,
                )
                ids = {int(item["member_id"]) for item in candidates}
                if member_id in ids:
                    return member_id
                if member_id is None:
                    return None
            except Exception:
                pass
        return self._fallback_speaker(
            narrative=narrative,
            party=candidates,
            recent_chat=recent_chat or [],
            player_action=player_action,
        )

    def _generate_speaker(
        self,
        *,
        room_title: str,
        node: dict[str, Any] | None,
        narrative: str,
        party: list[dict[str, Any]],
        recent_chat: list[str],
        player_action: str,
    ) -> int | None:
        system = (
            "你是桌游桌上的发言调度，只判断谁最有具体理由说一句话。"
            "根据当前公开叙事、玩家行动和同伴的公开背景，选择一名角色；"
            "不要因为轮值、公平或每个人都该发言而选择。"
            "如果没有角色与当前场景、线索、NPC 或玩家行动有明确关系，输出 null。"
            '只输出 JSON：{"member_id": 数字或null, "reason": "一句话"}。'
        )
        user = {
            "room": room_title,
            "current_node": {
                "title": str((node or {}).get("title") or ""),
                "objective": str(
                    ((node or {}).get("guidance") or {}).get("story") or ""
                ),
            },
            "narrative": str(narrative or "")[:800],
            "player_action": str(player_action or "")[:300],
            "recent_chat": [str(item)[:160] for item in recent_chat[-6:]],
            "party": [
                {
                    "member_id": item.get("member_id"),
                    "name": item.get("name", ""),
                    "occupation": item.get("occupation", ""),
                    "background": str(item.get("background") or "")[:300],
                    "important_person": item.get("important_person", ""),
                    "precious_item": item.get("precious_item", ""),
                    "meaningful_place": item.get("meaningful_place", ""),
                }
                for item in party
            ],
        }
        payload = {
            "model": settings.ai_player_model or settings.deepseek_model,
            "temperature": 0,
            "max_tokens": 200,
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
        with httpx.Client(timeout=20) as client:
            response = client.post(
                f"{settings.deepseek_base_url.rstrip('/')}/chat/completions",
                json=payload,
                headers=headers,
            )
            response.raise_for_status()
            data = response.json()
            _record_ai_player_usage(
                payload, data, "speaker", room=str(payload.get("room") or "")[:120]
            )
            content = str(data["choices"][0]["message"]["content"])
        start = content.find("{")
        end = content.rfind("}")
        if start < 0 or end <= start:
            return None
        data = json.loads(content[start : end + 1])
        raw = data.get("member_id")
        if raw is None:
            return None
        try:
            return int(raw)
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _fallback_speaker(
        *,
        narrative: str,
        party: list[dict[str, Any]],
        recent_chat: list[str],
        player_action: str,
    ) -> int | None:
        text = " ".join(
            [
                str(narrative or ""),
                *[str(item or "") for item in recent_chat[-6:]],
                str(player_action or ""),
            ]
        )
        text_grams = _text_bigrams(text)
        best_id: int | None = None
        best_score = 0
        for item in party:
            score = 0
            for key in (
                "name",
                "occupation",
                "important_person",
                "precious_item",
                "meaningful_place",
            ):
                value = str(item.get(key) or "").strip()
                if value and value in text:
                    score += 3
            background = str(item.get("background") or "")
            if background:
                overlap = len(_text_bigrams(background) & text_grams)
                score += min(5, overlap)
            if score > best_score:
                best_score = score
                best_id = int(item.get("member_id") or 0)
        return best_id if best_score > 0 else None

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
            data = response.json()
            _record_ai_player_usage(
                payload, data, "vote", room=str(payload.get("room") or "")[:120]
            )
            content = data["choices"][0]["message"]["content"]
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

    @staticmethod
    def public_character_profile(character: dict[str, Any]) -> dict[str, Any]:
        """角色 Agent 可用的公开档案：只含姓名、职业与公开背景/目的。

        暗线、私密钩子、属性技能和其他角色信息都不在公开档案里。
        """
        background = character.get("background")
        if isinstance(background, dict):
            background_text = str(
                background.get("personal_description")
                or background.get("ideology")
                or ""
            )
        else:
            background_text = str(background or "")
        return {
            "name": str(character.get("name") or "同伴")[:60],
            "occupation": str(character.get("occupation") or "")[:60],
            "age": str(character.get("age") or "")[:20],
            "gender": str(character.get("gender") or "")[:20],
            "background": background_text[:300],
        }

    def introduce(
        self,
        *,
        room_title: str,
        premise: str,
        profile: dict[str, Any],
    ) -> str:
        """开局简短自我介绍：只使用该角色的公开档案，不读取暗线。"""
        clean_profile = {
            "name": str(profile.get("name") or "同伴")[:60],
            "occupation": str(profile.get("occupation") or "")[:60],
            "age": str(profile.get("age") or "")[:20],
            "gender": str(profile.get("gender") or "")[:20],
            "background": str(profile.get("background") or "")[:300],
        }
        if settings.llm_provider != "mock" and settings.deepseek_api_key:
            try:
                text = self._generate_intro(
                    room_title=room_title,
                    premise=premise,
                    profile=clean_profile,
                )
                text = " ".join(str(text or "").split()).strip().strip('"“”')
                if text:
                    return text[:160]
            except Exception:
                pass
        return self._fallback_intro(clean_profile)

    @staticmethod
    def _fallback_intro(profile: dict[str, Any]) -> str:
        """无模型/模型失败时的兜底：只用公开档案拼一句介绍。"""
        name = str(profile.get("name") or "同伴")
        occupation = str(profile.get("occupation") or "").strip()
        background = str(profile.get("background") or "").strip()
        head = f"我是{name}" + (f"，{occupation}" if occupation else "") + "。"
        if background:
            return (head + background)[:160]
        return head

    def _generate_intro(
        self,
        *,
        room_title: str,
        premise: str,
        profile: dict[str, Any],
    ) -> str:
        system = (
            "你在桌上角色扮演游戏里扮演一名调查员，现在队伍刚集合，"
            "轮到你用这个角色的口吻做一句简短自我介绍。"
            "只能使用提供的公开信息（姓名、职业、公开背景与自己的工作/目的）。"
            "不得透露、猜测或编造自己的暗线、秘密、主持人信息或其他角色的信息。"
            "第一人称，20–60 个中文字；只输出介绍文本，不要 JSON、引号或解释。"
        )
        user = {
            "room": room_title,
            "premise": str(premise or "")[:300],
            "character": profile,
        }
        payload = {
            "model": settings.ai_player_model or settings.deepseek_model,
            "temperature": 0.7,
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
            data = response.json()
            _record_ai_player_usage(
                payload, data, "intro", room=str(payload.get("room") or "")[:120]
            )
            content = data["choices"][0]["message"]["content"]
        return " ".join(str(content or "").split()).strip()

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
            "你只能知道自己的角色资料，不能知道其他角色的暗线或私密信息；"
            "只能使用普通玩家也能看到的公开叙事与讨论信息；"
            "不得看到主持人私密、暗骰或其他玩家私密消息；"
            "不得向其他玩家透露自己的暗线或任务，除非对局主持 Agent 明确要求。"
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
            data = response.json()
            _record_ai_player_usage(
                payload, data, "reply", room=str(payload.get("room") or "")[:120]
            )
            content = data["choices"][0]["message"]["content"]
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
            data = response.json()
            _record_ai_player_usage(
                payload, data, "simple_action", room=str(payload.get("room") or "")[:120]
            )
            content = data["choices"][0]["message"]["content"]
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
            "你只能知道自己的角色资料，不能知道其他角色的暗线或私密信息；"
            "只能使用普通玩家也能看到的公开叙事与讨论信息；"
            "不得看到主持人私密、暗骰或其他玩家的私密消息；"
            "不得向其他玩家透露自己的暗线或任务，除非对局主持 Agent 明确要求。"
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
            data = response.json()
            _record_ai_player_usage(
                payload, data, "turn", room=str(payload.get("room") or "")[:120]
            )
            content = data["choices"][0]["message"]["content"]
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
        self.timeout = settings.turn_timeout_seconds if timeout is None else timeout
        self.tick = settings.turn_timeout_tick_seconds if tick is None else tick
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
                                    and int(proposal.get("member_id") or 0)
                                    == old_member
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
                    s_index = int(scene.get("turn_index", 0) or 0) % len(scene_order)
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
                    GameRepository().update_state(session, room, state)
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
            candidate: dict[str, Any] | None = None
            intro_room_id: int | None = None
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
                if (state.get("ai_intro") or {}).get("complete") is not True:
                    intro_room_id = room.id
                    break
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
                    # 对局主持 Agent 还没有输出开场，AI 不提议。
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
                max_speakers = max(1, int(settings.ai_autoplay_max_speakers))
                spoken = dict(state.get("ai_autoplay_spoken") or {})
                if int(spoken.get("seq") or -1) != narrative_seq:
                    spoken = {"seq": narrative_seq, "members": [], "closed": False}
                spoken_members = {int(item) for item in (spoken.get("members") or [])}
                spoken_members |= proposed_ids
                if spoken.get("closed") or len(spoken_members) >= max_speakers:
                    # 已 closed 的同一叙事轮次不再回写整行房间 JSON；否则每个
                    # autoplay interval 都会产生无意义 UPDATE（row binlog 含完整
                    # run_sheet/state 行镜像），长期空转放大 binlog。
                    if not spoken.get("closed"):
                        state["ai_autoplay_last_at"] = now
                        state["ai_autoplay_spoken"] = {
                            **spoken,
                            "members": sorted(spoken_members),
                            "closed": True,
                        }
                        GameRepository().update_state(session, room, state)
                    continue
                party = self._speaker_party(session, room.id, members)
                node = self._current_node(room, state)
                action_payload = (
                    last_action.payload_json if last_action is not None else {}
                )
                candidate = {
                    "room_id": room.id,
                    "title": room.title,
                    "node": node,
                    "premise": str((room.run_sheet_json or {}).get("premise") or ""),
                    "narrative": str(
                        (last_narrative.payload_json or {}).get("text") or ""
                    ),
                    "recent_chat": [
                        str((event.payload_json or {}).get("text") or "")
                        for event in recent_chats
                    ][-6:],
                    "party": party,
                    "player_action": str((action_payload or {}).get("text") or ""),
                    "narrative_seq": narrative_seq,
                    "spoken": spoken,
                    "spoken_members": sorted(spoken_members),
                    "max_speakers": max_speakers,
                }
                state["ai_autoplay_last_at"] = now
                GameRepository().update_state(session, room, state)
                break
        if intro_room_id is not None:
            from app.application.game_service import GameService

            try:
                GameService().ensure_ai_introductions(intro_room_id)
            except Exception:
                pass
            return None
        if candidate is None:
            return None
        # 调度 Agent 只接收公开叙事/讨论和公开角色档案；必须在数据库事务外执行，
        # 避免长事务拖住其他写请求。
        plan = AIDirectorAgent().choose_speakers(
            stage="opinion",
            room_title=candidate["title"],
            premise=candidate.get("premise", ""),
            narrative=candidate["narrative"],
            discussion=candidate.get("recent_chat", []),
            party=candidate["party"],
            player_message=candidate.get("player_action", ""),
            exclude_member_ids=set(candidate["spoken_members"]),
            limit=1,
        )
        speaker_ids = plan.get("speaker_ids") or []
        speaker_id = int(speaker_ids[0]) if speaker_ids else None
        spoken = dict(candidate["spoken"])
        spoken_members = set(candidate["spoken_members"])
        if speaker_id is not None:
            spoken_members.add(int(speaker_id))
        spoken["seq"] = int(candidate["narrative_seq"])
        spoken["members"] = sorted(spoken_members)
        spoken["closed"] = speaker_id is None or len(spoken_members) >= int(
            candidate["max_speakers"]
        )
        with db_session() as session:
            room = GameRepository().patch_state(
                session,
                int(candidate["room_id"]),
                {
                    "ai_autoplay_spoken": spoken,
                    "ai_autoplay_last_at": now,
                },
            )
            if room is None:
                return None
        if speaker_id is None:
            return None
        from app.application.game_service import GameService

        try:
            GameService().ai_player_action(
                candidate["room_id"],
                host_profile_id=None,
                member_id=int(speaker_id),
            )
        except Exception:
            pass
        return int(candidate["room_id"])

    @staticmethod
    def _current_node(room: Room, state: dict[str, Any]) -> dict[str, Any] | None:
        node_id = str(state.get("current_node_id") or "")
        if not node_id:
            return None
        for node in (room.run_sheet_json or {}).get("key_nodes") or []:
            if isinstance(node, dict) and node.get("id") == node_id:
                return node
        return None

    @staticmethod
    def _speaker_party(session, room_id: int, members) -> list[dict[str, Any]]:
        """AI 同伴的公开资料；不把暗线原文交给发言调度。"""
        return public_party_members(session, room_id, members)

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
