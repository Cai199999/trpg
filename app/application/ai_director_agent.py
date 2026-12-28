"""AI 同伴调度 Agent：对接对局主持 Agent 与各角色 Agent。

职责边界：
- 只读取公开桌面信息：公开叙事、公开讨论、玩家对全体的发言，
  以及每个 AI 角色的公开档案（姓名、职业、公开背景/目的）；
- 不读取、不转述任何角色的暗线原文、GM 真相或其他私密信息；
- 开局自我介绍阶段按席位顺序调度全部 AI 同伴；
- 故事输出后的意见/提议和讨论区对全体的发言，由本 Agent 决定
  是否发言以及由哪个公开档案相关的角色 Agent 发言。
"""

from __future__ import annotations

import json
import time
from typing import Any

import httpx

from app.application.llm_usage_service import record_llm_usage
from app.config import settings
from app.infrastructure.llm.base import reasoning_effort_param

_PUBLIC_PARTY_FIELDS = ("name", "occupation", "age", "gender", "background")


def _text_bigrams(text: str) -> set[str]:
    chars = [char for char in str(text or "").lower() if char.isalnum()]
    if len(chars) < 2:
        return {str(text or "")} if text else set()
    return {
        "".join(chars[index : index + 2]) for index in range(len(chars) - 1)
    }


def _safe_public_party(
    party: list[dict[str, Any]], exclude_member_ids: set[int]
) -> list[dict[str, Any]]:
    """只保留公开角色字段，防御性丢弃调用方误传的任何私密字段。"""
    clean: list[dict[str, Any]] = []
    seen: set[int] = set()
    for item in party or []:
        if not isinstance(item, dict):
            continue
        try:
            member_id = int(item.get("member_id") or 0)
        except (TypeError, ValueError):
            member_id = 0
        if not member_id or member_id in exclude_member_ids or member_id in seen:
            continue
        seen.add(member_id)
        entry: dict[str, Any] = {"member_id": member_id}
        for key in _PUBLIC_PARTY_FIELDS:
            value = item.get(key)
            if value is not None and value != "":
                entry[key] = str(value)[:300]
        clean.append(entry)
    return clean


class AIDirectorAgent:
    """上层调度 Agent；只做公开信息上的发言编排。"""

    _safe_public_party = staticmethod(_safe_public_party)

    @staticmethod
    def plan_intro(members: list[dict[str, Any]]) -> list[int]:
        """开局介绍：按传入的席位顺序让全部 AI 同伴各介绍一次。"""
        ids: list[int] = []
        for item in members or []:
            try:
                member_id = int(item.get("member_id") or 0)
            except (TypeError, ValueError):
                member_id = 0
            if member_id and member_id not in ids:
                ids.append(member_id)
        return ids

    def choose_speakers(
        self,
        *,
        stage: str,
        room_title: str,
        premise: str,
        narrative: str,
        discussion: list[str],
        party: list[dict[str, Any]],
        player_message: str = "",
        exclude_member_ids: set[int] | None = None,
        limit: int = 1,
    ) -> dict[str, Any]:
        """返回 {"speaker_ids": [...], "reason": "...", "source": "llm|fallback"}。"""
        excluded = {int(item) for item in (exclude_member_ids or set())}
        candidates = _safe_public_party(party, excluded)
        cap = max(1, int(limit or 1))
        if not candidates:
            return {"speaker_ids": [], "reason": "没有可调度的 AI 角色", "source": "fallback"}
        if (
            settings.llm_provider != "mock"
            and settings.deepseek_api_key
            and settings.ai_speaker_relevance_enabled
        ):
            try:
                result = self._llm_choose(
                    stage=stage,
                    room_title=room_title,
                    premise=premise,
                    narrative=narrative,
                    discussion=discussion,
                    party=candidates,
                    player_message=player_message,
                    limit=cap,
                )
                if result is not None:
                    return result
            except Exception:
                pass
        return self._fallback_choose(
            stage=stage,
            narrative=narrative,
            discussion=discussion,
            party=candidates,
            player_message=player_message,
            limit=cap,
        )

    def _llm_choose(
        self,
        *,
        stage: str,
        room_title: str,
        premise: str,
        narrative: str,
        discussion: list[str],
        party: list[dict[str, Any]],
        player_message: str,
        limit: int,
    ) -> dict[str, Any] | None:
        if stage == "opinion":
            task = (
                "对局主持 Agent 刚输出了一段公开叙事。只选择与当前场景、线索、NPC "
                "或玩家行动有明确具体关系的角色发言；不要为了轮值或公平让每个人说话。"
            )
        else:
            task = (
                "玩家在讨论区对全体发言。选择有具体理由回应的角色；"
                "不要默认让所有角色都附和。"
            )
        system = (
            "你是桌上角色扮演游戏的 AI 同伴调度 Agent，只负责决定此刻由哪些"
            "角色 Agent 发言。你只能依据公开信息：公开叙事、公开讨论、玩家对全体"
            "说的话，以及每个角色的公开姓名、职业和公开背景。"
            "你不知道任何角色的暗线、秘密、私密角色卡或主持人隐藏信息，也不要猜测。"
            f"{task}"
            f"最多选择 {limit} 名角色；没有合适角色时 speaker_ids 为空。"
            "speaker_ids 只能使用名单中的 member_id。"
            '只输出 JSON：{"speaker_ids":[数字],"reason":"一句话"}。'
        )
        user = {
            "stage": stage,
            "room": room_title,
            "premise": str(premise or "")[:300],
            "narrative": str(narrative or "")[:800],
            "discussion": [str(item)[:160] for item in (discussion or [])[-8:]],
            "player_message": str(player_message or "")[:300],
            "party": [
                {
                    "member_id": item["member_id"],
                    "name": item.get("name", ""),
                    "occupation": item.get("occupation", ""),
                    "background": item.get("background", ""),
                }
                for item in party
            ],
        }
        payload = {
            "model": settings.ai_director_model or settings.deepseek_model,
            "temperature": 0,
            "max_tokens": settings.ai_director_max_tokens,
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
        started = time.perf_counter()
        with httpx.Client(timeout=20) as client:
            response = client.post(
                f"{settings.deepseek_base_url.rstrip('/')}/chat/completions",
                json=payload,
                headers=headers,
            )
            response.raise_for_status()
            data = response.json()
            content = str(data["choices"][0]["message"]["content"])
        record_llm_usage(
            purpose="ai_director",
            model=str(payload.get("model") or ""),
            usage=data.get("usage"),
            latency_ms=(time.perf_counter() - started) * 1000,
            metadata={"stage": stage, "room_title": str(room_title or "")[:120]},
        )
        start = content.find("{")
        end = content.rfind("}")
        if start < 0 or end <= start:
            return None
        data = json.loads(content[start : end + 1])
        if not isinstance(data, dict) or not isinstance(data.get("speaker_ids"), list):
            return None
        valid_ids = {int(item["member_id"]) for item in party}
        picked: list[int] = []
        for raw in data.get("speaker_ids") or []:
            try:
                member_id = int(raw)
            except (TypeError, ValueError):
                continue
            if member_id in valid_ids and member_id not in picked:
                picked.append(member_id)
            if len(picked) >= limit:
                break
        raw_ids = data.get("speaker_ids") or []
        if raw_ids and not picked:
            # 模型给了不存在的成员 ID，按解析失败处理，走保守兜底。
            return None
        return {
            "speaker_ids": picked,
            "reason": str(data.get("reason") or "")[:120],
            "source": "llm",
        }

    def _fallback_choose(
        self,
        *,
        stage: str,
        narrative: str,
        discussion: list[str],
        party: list[dict[str, Any]],
        player_message: str,
        limit: int,
    ) -> dict[str, Any]:
        """无模型或模型失败时的保守公开信息匹配兜底。"""
        text = " ".join(
            [
                str(narrative or ""),
                *[str(item or "") for item in (discussion or [])[-6:]],
                str(player_message or ""),
            ]
        )
        grams = _text_bigrams(text)
        scored: list[tuple[int, int, int]] = []
        for index, item in enumerate(party):
            score = 0
            for key in ("name", "occupation"):
                value = str(item.get(key) or "").strip()
                if value and value in text:
                    score += 3
            background = str(item.get("background") or "")
            if background:
                score += min(5, len(_text_bigrams(background) & grams))
            if score > 0:
                scored.append((score, -index, int(item["member_id"])))
        if not scored and stage == "discussion" and player_message.strip():
            # 对全体的讨论在无模型兜底时至少让一名角色回应，避免完全沉默。
            first = party[0]
            return {
                "speaker_ids": [int(first["member_id"])],
                "reason": "讨论向全体发言，兜底由首位可发言同伴回应",
                "source": "fallback",
            }
        scored.sort(reverse=True)
        picked = [member_id for _, _, member_id in scored[:limit]]
        return {
            "speaker_ids": picked,
            "reason": "公开信息匹配兜底" if picked else "无相关公开发言理由",
            "source": "fallback",
        }


__all__ = ["AIDirectorAgent"]
