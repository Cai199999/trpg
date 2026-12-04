"""角色创建 Agent：多轮对话，按规则引导角色卡与背景。

Mock 下用确定性多轮脚本；配置 DeepSeek 后走真实模型。
客户端每轮提交完整 messages 与当前 draft，服务端不保存会话状态（A2A 风格）。
"""

from __future__ import annotations

import copy
import json
import re
from typing import Any

import httpx

from app.application.character_service import CharacterService
from app.config import settings
from app.domain.errors import GameError
from app.infrastructure.db.models import Character
from app.infrastructure.db.session import db_session
from app.infrastructure.llm.openai_compat import _extract_json


class CharacterAgentService:
    def __init__(self, character_service: CharacterService | None = None) -> None:
        self.character_service = character_service or CharacterService()

    def chat(
        self,
        profile_id: int,
        messages: list[dict[str, str]],
        draft: dict[str, Any] | None = None,
        character_id: int | None = None,
        room_id: int | None = None,
    ) -> dict[str, Any]:
        if character_id is not None:
            self._assert_agent_editable(profile_id, character_id)
        if room_id is not None:
            form_data = self.character_service.room_character_form(room_id, profile_id)
            default_sheet = form_data["base_sheet"]
        else:
            form_data = self.character_service.get_form(profile_id)
            default_sheet = form_data.get("base_sheet") or form_data["default_sheet"]
        requirements = form_data.get("requirements")
        # 大厅只校验规则集最低值，不把故事点数池套进 Agent 建议。
        if requirements and requirements.get("source") != "ai_gm":
            requirements = None
        slot = form_data["mode"]
        base = copy.deepcopy(draft or default_sheet)
        if settings.llm_provider == "mock" or not settings.deepseek_api_key:
            return self._mock_reply(
                slot,
                messages,
                base,
                default_sheet,
                form_data,
                requirements=requirements,
            )
        try:
            return self._deepseek_reply(
                slot,
                messages,
                base,
                default_sheet,
                form_data,
                requirements=requirements,
            )
        except Exception:
            return self._mock_reply(
                slot,
                messages,
                base,
                default_sheet,
                form_data,
                requirements=requirements,
            )

    def _assert_agent_editable(self, profile_id: int, character_id: int) -> None:
        """保留角色是赛后归档结果，不允许再用角色 Agent 改写。"""
        with db_session() as session:
            character = session.get(Character, character_id)
            if character is None or character.profile_id != profile_id:
                raise GameError(
                    "CHARACTER_NOT_FOUND", f"角色不存在：{character_id}", 404
                )
            if character.origin == "retained" or "retained" in set(
                character.tags_json or []
            ):
                raise GameError(
                    "CHARACTER_RETAINED_LOCKED",
                    "保留角色不能再通过角色 Agent 修改",
                    409,
                )

    def _mock_reply(
        self,
        slot: str,
        messages: list[dict[str, str]],
        sheet: dict[str, Any],
        default_sheet: dict[str, Any],
        form_data: dict[str, Any],
        requirements: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        user_messages = [
            message["content"].strip()
            for message in messages
            if message.get("role") == "user" and message.get("content")
        ]
        if requirements:
            sheet = self._enforce_room_minimums(sheet, requirements)
        if not user_messages:
            return self._room_result(
                self._first_question(slot),
                sheet,
                False,
                form_data,
                requirements,
            )

        first = user_messages[0]
        last = user_messages[-1]
        name_match = re.search(r"叫([^\s，。,.!?]{1,12})", first)
        if name_match:
            sheet["name"] = name_match.group(1)
        self._apply_background(slot, sheet, first)

        turn = len(user_messages)
        if turn == 1:
            reply = self._second_question(slot)
            ready = False
        else:
            self._apply_background(slot, sheet, last)
            reply = self._summary(slot, sheet)
            ready = True
        if requirements:
            sheet = self._enforce_room_minimums(sheet, requirements)
            points = self.character_service.attribute_points(sheet, requirements)
            warnings = self._room_warnings(sheet, requirements, points)
            reply = (
                f"{reply}\n\n属性点：已用 {points['spent']}/{points['total']}，"
                f"剩余 {points['remaining']}（不要求全部用完）。"
            )
            if warnings:
                reply += "\n建议：" + "；".join(warnings)
            ready = (
                bool(str(sheet.get("name", "")).strip()) and points["remaining"] >= 0
            )
            return self._result(
                reply,
                sheet,
                ready,
                form_data,
                warnings=warnings,
                points=points,
                requirements=requirements,
            )
        return self._result(reply, sheet, ready, form_data)

    def _room_result(
        self,
        reply: str,
        sheet: dict[str, Any],
        ready: bool,
        form_data: dict[str, Any],
        requirements: dict[str, Any] | None,
    ) -> dict[str, Any]:
        if not requirements:
            return self._result(reply, sheet, ready, form_data)
        points = self.character_service.attribute_points(sheet, requirements)
        warnings = self._room_warnings(sheet, requirements, points)
        return self._result(
            reply,
            sheet,
            ready,
            form_data,
            warnings=warnings,
            points=points,
            requirements=requirements,
        )

    def _enforce_room_minimums(
        self, sheet: dict[str, Any], requirements: dict[str, Any]
    ) -> dict[str, Any]:
        sheet = copy.deepcopy(sheet)
        path = requirements["attribute_path"]
        attributes = dict(sheet.get(path) or {})
        for key, minimum in requirements["minimums"].items():
            try:
                value = int(attributes.get(key, minimum))
            except (TypeError, ValueError):
                value = int(minimum)
            attributes[key] = max(value, int(minimum))
        sheet[path] = attributes
        return sheet

    def _room_warnings(
        self,
        sheet: dict[str, Any],
        requirements: dict[str, Any],
        points: dict[str, int],
    ) -> list[str]:
        warnings: list[str] = []
        if not str(sheet.get("name", "")).strip():
            warnings.append("还需要一个角色名")
        if points["remaining"] < 0:
            warnings.append(f"属性点超出 {-points['remaining']} 点，需要调低")
        path = requirements["attribute_path"]
        attributes = sheet.get(path) or {}
        for key, maximum in requirements["maximums"].items():
            try:
                value = int(attributes.get(key, 0))
            except (TypeError, ValueError):
                continue
            if value > int(maximum):
                warnings.append(f"{key} 超过上限 {maximum}")
        return warnings

    def _first_question(self, slot: str) -> str:
        if slot == "coc":
            return "先说说你想扮演什么人：职业、性格，或者一句人物概念都可以。"
        if slot == "dnd":
            return "先说说你想玩的角色：种族、职业、等级，或者一个概念（比如“半精灵游侠”）。"
        return "先说说你想扮演谁：名字、性格，或者一句背景概念都可以。"

    def _second_question(self, slot: str) -> str:
        if slot == "coc":
            return "很好。你更偏向调查、战斗，还是社交？我会据此调整技能和背景。"
        if slot == "dnd":
            return (
                "很好。你希望这个角色偏近战、远程，还是施法？我会据此调整属性与技能。"
            )
        return "很好。你希望这个角色擅长调查、战斗，还是与人打交道？"

    def _apply_background(self, slot: str, sheet: dict[str, Any], text: str) -> None:
        if not text:
            return
        if slot == "coc":
            background = sheet.setdefault("background", {})
            if isinstance(background, dict):
                background["personal_description"] = text
            sheet.setdefault("occupation", "调查员")
        elif slot == "dnd":
            sheet["background"] = text
        else:
            sheet["story"] = text

    def _summary(self, slot: str, sheet: dict[str, Any]) -> str:
        name = sheet.get("name", "这个角色")
        if slot == "coc":
            return (
                f"我整理好了 {name} 的初稿：属性、技能与背景已经填入右侧表单。"
                "你可以继续告诉我想调整的地方，或直接保存。"
            )
        if slot == "dnd":
            return (
                f"我整理好了 {name} 的初稿：种族/职业、属性、技能熟练与背景已填入。"
                "你可以继续调整，或直接保存。"
            )
        return (
            f"我整理好了 {name} 的初稿：属性、技能与背景已填入。"
            "你可以继续调整，或直接保存。"
        )

    def _result(
        self,
        reply: str,
        sheet: dict[str, Any],
        ready: bool,
        form_data: dict[str, Any],
        *,
        warnings: list[str] | None = None,
        points: dict[str, int] | None = None,
        requirements: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return {
            "agent": "character_agent",
            "reply": reply,
            "sheet": sheet,
            "ready": ready,
            "ruleset": form_data["ruleset"],
            "warnings": warnings or [],
            "points": points,
            "requirements": requirements,
        }

    def _deepseek_reply(
        self,
        slot: str,
        messages: list[dict[str, str]],
        sheet: dict[str, Any],
        default_sheet: dict[str, Any],
        form_data: dict[str, Any],
        requirements: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        requirement_text = ""
        if requirements:
            requirement_text = (
                "\n本局主 Agent 的硬性要求："
                f"{json.dumps(requirements, ensure_ascii=False)}\n"
                "属性不得低于 minimums；属性点不得超过 points_total，"
                "但允许剩余点数不为 0；请主动检查玩家输入并返回 warnings。"
            )
        system = (
            "你是跑团角色创建助手。只用中文，只输出 JSON："
            '{"reply": "给玩家的回复", "sheet": {角色卡}, '
            '"warnings": ["需要提醒玩家的问题"], "ready": true/false}。\n'
            f"当前模式：{slot}；规则：{form_data['ruleset']['name']} "
            f"{form_data['ruleset']['version']}。\n"
            "按规则引导玩家补全角色，不编造规则外字段；信息足够时 ready=true。"
            f"{requirement_text}\n"
            f"默认角色卡：{json.dumps(default_sheet, ensure_ascii=False)}\n"
            f"可编辑字段：{json.dumps(form_data['form'], ensure_ascii=False)}"
        )
        payload = {
            "model": settings.deepseek_model,
            "temperature": 0.5,
            "messages": [{"role": "system", "content": system}, *messages],
        }
        headers = {
            "Authorization": f"Bearer {settings.deepseek_api_key}",
            "Content-Type": "application/json",
        }
        with httpx.Client(timeout=60) as client:
            response = client.post(
                f"{settings.deepseek_base_url.rstrip('/')}/chat/completions",
                json=payload,
                headers=headers,
            )
            response.raise_for_status()
            data = response.json()
        text = data["choices"][0]["message"]["content"]
        parsed = _extract_json(text)
        reply = str(parsed.get("reply", "")).strip() or "继续告诉我你的想法。"
        candidate = parsed.get("sheet")
        if isinstance(candidate, dict):
            sheet = candidate
        warnings = [
            str(item).strip()
            for item in parsed.get("warnings") or []
            if str(item).strip()
        ]
        points = None
        if requirements:
            sheet = self._enforce_room_minimums(sheet, requirements)
            points = self.character_service.attribute_points(sheet, requirements)
            warnings.extend(self._room_warnings(sheet, requirements, points))
            if points["remaining"] < 0:
                warnings.append("属性点已超支，请调低后再保存")
        return self._result(
            reply,
            sheet,
            bool(parsed.get("ready", False)),
            form_data,
            warnings=warnings,
            points=points,
            requirements=requirements,
        )
