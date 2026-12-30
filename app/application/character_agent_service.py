"""角色创建 Agent：多轮对话，按规则引导角色卡与背景。

Mock 下用确定性多轮脚本；配置 DeepSeek 后走真实模型。
客户端每轮提交完整 messages 与当前 draft；房间内对话按房间+档案持久化，
用于保留故事推荐角色与多轮输出，避免关闭后重复生成。
"""

from __future__ import annotations

import base64
import copy
import hashlib
import json
import re
import time
from collections.abc import Iterator
from typing import Any

import httpx
from sqlalchemy import select

from app.application.character_service import CharacterService
from app.application.character_template_service import (
    BUILTIN_TEMPLATE_BELIEFS,
    CharacterTemplateService,
)
from app.domain.coc_skills import (
    COC_SKILL_IDS,
    COC_SKILL_LABELS,
    LOCKED_SKILLS,
    resolve_occupation,
    skill_base_values,
    skill_budget,
    skill_spending,
)
from app.application.llm_usage_service import record_llm_usage
from app.config import settings
from app.domain.character_readiness import is_pending_character_sheet
from app.domain.character_theme import ensure_theme_color, shade_hex
from app.domain.errors import GameError
from app.domain.play_mode import play_mode_label
from app.domain.token_budget import estimate_tokens
from app.infrastructure.db.models import Character, Room, RoomMember, RoomCharacter, utcnow
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session
from app.infrastructure.llm.base import reasoning_effort_param
from app.infrastructure.llm.json_stream import iter_openai_deltas, partial_string
from app.infrastructure.llm.openai_compat import _extract_json


def _sse_event(event: str, data: dict[str, Any]) -> str:
    """把事件编码成标准 SSE 帧；前端按空行切分。"""
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


# 角色卡骨架只发送模型需要修改的字段；标准技能由服务端重算，不再整表上送。
_DEFAULT_COC_NAMES = (
    "艾琳·布莱克",
    "詹姆斯·卡特",
    "索菲亚·罗兰",
    "威廉·哈珀",
    "艾米莉·沃森",
    "卢卡斯·格雷",
    "诺拉·芬奇",
    "亨利·莫里斯",
)

_CHARACTER_SHEET_KEYS = (
    "name",
    "gender",
    "occupation",
    "age",
    "characteristics",
    "luck",
    "background",
    "key_connections",
    "important_person",
    "meaningful_place",
    "precious_item",
    "secret_line",
    "attributes",
    "abilities",
    "story",
    "race",
    "class",
    "level",
)


class CharacterAgentService:
    def __init__(
        self,
        character_service: CharacterService | None = None,
        template_service: CharacterTemplateService | None = None,
    ) -> None:
        self.character_service = character_service or CharacterService()
        self.templates = template_service or CharacterTemplateService()
        self.repo = GameRepository()

    def chat(
        self,
        profile_id: int,
        messages: list[dict[str, str]],
        draft: dict[str, Any] | None = None,
        character_id: int | None = None,
        room_id: int | None = None,
        *,
        intent: str | None = None,
        story_context_override: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        ctx = self._prepare_chat(
            profile_id,
            messages,
            draft,
            character_id,
            room_id,
            intent=intent,
            story_context_override=story_context_override,
        )
        if self._use_mock_llm():
            result = self._mock_from_ctx(ctx)
        else:
            try:
                result = self._model_from_ctx(ctx)
            except Exception as exc:
                model_error = str(exc)[:300]
                result = self._mock_from_ctx(ctx)
                trace = result.setdefault("_trace", {})
                trace["source"] = "fallback_to_mock"
                trace["error"] = model_error
        final = self._finalize_chat(ctx, result)
        self._persist_chat_session(ctx, final)
        return final

    def open_stream(
        self,
        profile_id: int,
        messages: list[dict[str, str]],
        draft: dict[str, Any] | None = None,
        character_id: int | None = None,
        room_id: int | None = None,
    ) -> Iterator[str]:
        """返回角色 Agent 的 SSE 事件流。

        ``_prepare_chat`` 在调用方（HTTP 请求上下文）内同步执行：档案不存在、
        保留角色不可编辑等校验失败时仍返回普通 JSON 错误，而不是先建立
        200 的流再在流里报错。
        """
        ctx = self._prepare_chat(profile_id, messages, draft, character_id, room_id)
        return self._stream_events(ctx)

    def _prepare_chat(
        self,
        profile_id: int,
        messages: list[dict[str, str]],
        draft: dict[str, Any] | None,
        character_id: int | None,
        room_id: int | None,
        *,
        intent: str | None = None,
        story_context_override: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """集中完成档案/表单准备；同步版与流式版共用同一套规则。"""
        if character_id is not None:
            self._assert_agent_editable(profile_id, character_id)
        if room_id is not None:
            form_data = self.character_service.room_character_form(room_id, profile_id)
            default_sheet = form_data["base_sheet"]
        else:
            form_data = self.character_service.get_form(profile_id)
            default_sheet = form_data.get("base_sheet") or form_data["default_sheet"]
        if story_context_override is not None:
            form_data = dict(form_data)
            form_data["story_context"] = copy.deepcopy(story_context_override)
        requirements = form_data.get("requirements")
        # 大厅也允许 Agent 基于背景给出属性建议；规则集最低值与点数池仍然有效。
        slot = form_data["mode"]
        base = copy.deepcopy(draft or default_sheet)
        return {
            "profile_id": profile_id,
            "messages": messages,
            "draft": draft or {},
            "character_id": character_id,
            "room_id": room_id,
            "intent": intent,
            "form_data": form_data,
            "default_sheet": default_sheet,
            "requirements": requirements,
            "slot": slot,
            "sheet": base,
            "started_perf": time.perf_counter(),
        }

    def recommend_for_room(self, room_id: int, profile_id: int) -> dict[str, Any]:
        """根据故事生成得到的角色信息，为进入房间创建角色的玩家推荐角色。

        同一房间+档案只生成一次；结果连同对话保存在房间状态里，关闭再打开直接复用。
        """
        form_data = self.character_service.room_character_form(room_id, profile_id)
        story_context = (
            form_data.get("story_context")
            if isinstance(form_data.get("story_context"), dict)
            else None
        )
        if not story_context:
            return {
                "agent": "character_agent",
                "reply": "",
                "sheet": None,
                "ready": False,
                "warnings": [],
                "recommended": False,
                "story_context": None,
            }
        saved = (
            form_data.get("character_agent_session")
            if isinstance(form_data.get("character_agent_session"), dict)
            else None
        )
        if saved and saved.get("recommendation_generated"):
            messages = saved.get("messages")
            reply = ""
            if isinstance(messages, list):
                for message in reversed(messages):
                    if (
                        isinstance(message, dict)
                        and str(message.get("role") or "") == "assistant"
                        and str(message.get("content") or "").strip()
                    ):
                        reply = str(message.get("content") or "")
                        break
            if reply:
                return {
                    "agent": "character_agent",
                    "reply": reply,
                    "sheet": saved.get("agent_sheet"),
                    "ready": False,
                    "warnings": [],
                    "points": None,
                    "requirements": None,
                    "ruleset": None,
                    "recommended": True,
                    "cached": True,
                    "story_context": story_context,
                    "source": str(saved.get("recommendation_source") or ""),
                }
        result = self.chat(
            profile_id,
            [
                {
                    "role": "user",
                    "content": (
                        "请根据本局故事与已生成的角色信息，为我推荐适合扮演的角色方向"
                        "（1-3 个贴合故事的职业/身份方向），并给出一份可直接采用的推荐角色初稿。"
                        "角色不能与房间里已有角色重名或概念重复。"
                    ),
                }
            ],
            draft=None,
            room_id=room_id,
            intent="story_recommendation",
        )
        sheet = result.get("sheet")
        if isinstance(sheet, dict):
            forbidden = self._existing_character_names(form_data)
            for item in self._room_existing_characters(room_id):
                name = str(item.get("name") or "").strip()
                if name and name.casefold() not in {
                    existing.casefold() for existing in forbidden
                }:
                    forbidden.append(name)
            name = str(sheet.get("name") or "").strip()
            if not name or name.casefold() in {item.casefold() for item in forbidden}:
                sheet = copy.deepcopy(sheet)
                sheet["name"] = self._unique_character_name(
                    form_data.get("mode") or "custom", name, forbidden
                )
                result["sheet"] = sheet
        self._save_recommendation_session(room_id, profile_id, result)
        result["recommended"] = True
        result["cached"] = False
        result["story_context"] = story_context
        return result

    def create_ai_character_for_room(
        self,
        room_id: int,
        host_profile_id: int,
        *,
        exclude_member_id: int | None = None,
    ) -> dict[str, Any]:
        """交给角色 Agent 完整创建/重新生成一个 AI 玩家角色（对房主隐藏内容）。"""
        form_data = self.character_service.room_character_form(
            room_id, host_profile_id
        )
        story_context = (
            copy.deepcopy(form_data.get("story_context"))
            if isinstance(form_data.get("story_context"), dict)
            else None
        )
        existing = self._room_existing_characters(
            room_id, exclude_member_id=exclude_member_id
        )
        if story_context is None:
            with db_session() as session:
                room = session.get(Room, room_id)
                state = dict(room.state_json or {}) if room else {}
                run_sheet = dict(room.run_sheet_json or {}) if room else {}
                brief = state.get("story_brief")
                brief = brief if isinstance(brief, dict) else {}
                play_mode = str(state.get("play_mode") or "roleplay")
                story_context = {
                    "title": str(
                        run_sheet.get("title")
                        or (room.title if room is not None else "")
                    ),
                    "premise": str(
                        brief.get("synopsis") or run_sheet.get("premise") or ""
                    ),
                    "opening": str(run_sheet.get("opening") or ""),
                    "play_mode": play_mode,
                    "play_mode_label": play_mode_label(play_mode),
                }
        story_context["existing_characters"] = existing
        story_context["for_ai_player"] = True
        base_messages = [
            {
                "role": "user",
                "content": (
                    "请根据本局故事、角色要求与已有角色，为一名 AI 玩家完整创建一个原创角色"
                    "（姓名、职业、背景、暗线、属性与技能），不要与已有角色重名或概念重复。"
                ),
            }
        ]
        forbidden_names = [
            str(item.get("name") or "")
            for item in existing
            if str(item.get("name") or "").strip()
        ]
        result: dict[str, Any] = {}
        for attempt in range(2):
            messages = list(base_messages)
            if attempt > 0:
                messages.extend(
                    [
                        {"role": "assistant", "content": "上一个候选角色与已有角色重复。"},
                        {
                            "role": "user",
                            "content": "请换一个不与已有角色重复的姓名和角色概念，并保持完整角色卡。",
                        },
                    ]
                )
            result = self.chat(
                host_profile_id,
                messages,
                draft=None,
                room_id=room_id,
                intent="ai_character_creation",
                story_context_override=story_context,
            )
            sheet = result.get("sheet") if isinstance(result.get("sheet"), dict) else {}
            name = str(sheet.get("name") or "").strip()
            if name and name.casefold() not in {
                item.casefold() for item in forbidden_names
            }:
                break
        sheet = result.get("sheet") if isinstance(result.get("sheet"), dict) else {}
        name = str(sheet.get("name") or "").strip()
        if not name or name.casefold() in {
            item.casefold() for item in forbidden_names
        }:
            sheet = copy.deepcopy(sheet)
            sheet["name"] = self._unique_character_name(
                form_data.get("mode") or "custom", name, forbidden_names
            )
            result["sheet"] = sheet
        result["existing_characters"] = existing
        return result

    @staticmethod
    def _use_mock_llm() -> bool:
        return settings.llm_provider == "mock" or not settings.deepseek_api_key

    @staticmethod
    def _existing_theme_colors(form_data: dict[str, Any]) -> list[str]:
        colors: list[str] = []
        seen: set[str] = set()
        sources: list[Any] = []
        story_context = form_data.get("story_context")
        if isinstance(story_context, dict):
            sources.append(story_context.get("existing_characters"))
        sources.append(form_data.get("existing_characters"))
        for source in sources:
            if not isinstance(source, list):
                continue
            for item in source:
                if not isinstance(item, dict):
                    continue
                color = str(item.get("theme_color") or "").strip().lower()
                if not color.startswith("#") or len(color) != 7 or color in seen:
                    continue
                seen.add(color)
                colors.append(color)
        return colors

    @staticmethod
    def _existing_character_names(form_data: dict[str, Any]) -> list[str]:
        names: list[str] = []
        seen: set[str] = set()
        sources: list[Any] = []
        story_context = form_data.get("story_context")
        if isinstance(story_context, dict):
            sources.append(story_context.get("existing_characters"))
        sources.append(form_data.get("existing_characters"))
        for source in sources:
            if not isinstance(source, list):
                continue
            for item in source:
                if isinstance(item, dict):
                    name = str(item.get("name") or "").strip()
                elif isinstance(item, str):
                    name = item.strip()
                else:
                    name = ""
                if not name or name.casefold() in seen:
                    continue
                seen.add(name.casefold())
                names.append(name)
        return names

    @classmethod
    def _unique_character_name(
        cls, slot: str, preferred: str | None, forbidden_names: list[str]
    ) -> str:
        used = {
            str(name).strip().casefold()
            for name in forbidden_names
            if str(name or "").strip()
        }
        candidate = str(preferred or "").strip()
        if candidate and candidate.casefold() not in used:
            return candidate
        for default_name in _DEFAULT_COC_NAMES:
            if default_name.casefold() not in used:
                return default_name
        base = candidate or (
            "无名冒险者"
            if slot == "dnd"
            else "无名旅人"
            if slot == "custom"
            else _DEFAULT_COC_NAMES[0]
        )
        index = 2
        while f"{base}{index}".casefold() in used:
            index += 1
        return f"{base}{index}"

    def _room_existing_characters(
        self, room_id: int, *, exclude_member_id: int | None = None
    ) -> list[dict[str, str]]:
        existing: list[dict[str, str]] = []
        seen: set[str] = set()
        with db_session() as session:
            room = session.get(Room, room_id)
            if room is None:
                return existing
            state = dict(room.state_json or {})
            for row in session.scalars(
                select(RoomCharacter).where(RoomCharacter.room_id == room_id)
            ).all():
                if exclude_member_id is not None and row.member_id == exclude_member_id:
                    continue
                sheet = dict(row.state_json or row.snapshot_json or {})
                if is_pending_character_sheet(sheet):
                    continue
                name = str(sheet.get("name") or "").strip()
                if not name or name.casefold() in seen:
                    continue
                seen.add(name.casefold())
                existing.append(
                    {
                        "name": name,
                        "occupation": str(
                            sheet.get("occupation") or sheet.get("class") or ""
                        ).strip(),
                        "theme_color": str(sheet.get("theme_color") or ""),
                    }
                )
            sessions = state.get("character_agent_sessions")
            if isinstance(sessions, dict):
                for entry in sessions.values():
                    if not isinstance(entry, dict):
                        continue
                    agent_sheet = entry.get("agent_sheet")
                    if not isinstance(agent_sheet, dict):
                        continue
                    name = str(agent_sheet.get("name") or "").strip()
                    if not name or name.casefold() in seen:
                        continue
                    seen.add(name.casefold())
                    existing.append(
                        {
                            "name": name,
                            "occupation": str(
                                agent_sheet.get("occupation")
                                or agent_sheet.get("class")
                                or ""
                            ).strip(),
                            "theme_color": str(
                                agent_sheet.get("theme_color") or ""
                            ),
                        }
                    )
        return existing

    def _update_room_agent_session(
        self,
        room_id: int,
        profile_id: int,
        *,
        messages: list[dict[str, str]] | None = None,
        agent_sheet: dict[str, Any] | None = None,
        recommendation_generated: bool | None = None,
        recommendation_source: str | None = None,
    ) -> None:
        try:
            with db_session() as session:
                room = session.get(Room, room_id, with_for_update=True)
                if room is None:
                    return
                state = dict(room.state_json or {})
                sessions = (
                    dict(state.get("character_agent_sessions") or {})
                    if isinstance(state.get("character_agent_sessions"), dict)
                    else {}
                )
                key = str(profile_id)
                entry = (
                    dict(sessions.get(key) or {})
                    if isinstance(sessions.get(key), dict)
                    else {}
                )
                if messages is not None:
                    entry["messages"] = copy.deepcopy(messages)
                if isinstance(agent_sheet, dict):
                    entry["agent_sheet"] = copy.deepcopy(agent_sheet)
                if recommendation_generated is not None:
                    entry["recommendation_generated"] = bool(
                        recommendation_generated
                    )
                if recommendation_source is not None:
                    entry["recommendation_source"] = str(recommendation_source)
                entry["updated_at"] = utcnow().isoformat()
                sessions[key] = entry
                state["character_agent_sessions"] = sessions
                self.repo.update_state(session, room, state)
        except Exception:
            # 持久化失败不应阻断角色对话输出本身。
            return

    def _persist_chat_session(
        self, ctx: dict[str, Any], final: dict[str, Any]
    ) -> None:
        if not ctx.get("room_id") or ctx.get("intent") is not None:
            return
        messages: list[dict[str, str]] = []
        for message in ctx.get("messages") or []:
            role = str(message.get("role") or "user")
            content = str(message.get("content") or "")
            if content.strip():
                messages.append({"role": role, "content": content})
        reply = str(final.get("reply") or "").strip()
        if reply:
            messages.append({"role": "assistant", "content": reply})
        self._update_room_agent_session(
            int(ctx["room_id"]),
            int(ctx["profile_id"]),
            messages=messages[-30:],
            agent_sheet=(
                final.get("sheet") if isinstance(final.get("sheet"), dict) else None
            ),
        )

    def _save_recommendation_session(
        self, room_id: int, profile_id: int, final: dict[str, Any]
    ) -> None:
        reply = str(final.get("reply") or "").strip()
        trace = final.get("trace") if isinstance(final.get("trace"), dict) else {}
        self._update_room_agent_session(
            room_id,
            profile_id,
            messages=(
                [{"role": "assistant", "content": reply}] if reply else []
            ),
            agent_sheet=(
                final.get("sheet") if isinstance(final.get("sheet"), dict) else None
            ),
            recommendation_generated=True,
            recommendation_source=str(trace.get("source") or ""),
        )

    def _mock_from_ctx(self, ctx: dict[str, Any]) -> dict[str, Any]:
        return self._mock_reply(
            ctx["slot"],
            ctx["messages"],
            ctx["sheet"],
            ctx["default_sheet"],
            ctx["form_data"],
            requirements=ctx["requirements"],
            intent=ctx.get("intent"),
        )

    def _model_from_ctx(self, ctx: dict[str, Any]) -> dict[str, Any]:
        return self._deepseek_reply(
            ctx["slot"],
            ctx["messages"],
            ctx["sheet"],
            ctx["default_sheet"],
            ctx["form_data"],
            requirements=ctx["requirements"],
        )

    def _stream_events(self, ctx: dict[str, Any]) -> Iterator[str]:
        """流式生成：先推送 reply 文本增量，再推送最终角色卡。

        事件协议：
        - ``status``：阶段提示（thinking / fallback / finalizing）；
        - ``delta``：已经能确定的 reply 文本增量；
        - ``done``：与非流式 ``/me/characters/chat`` 完全一致的最终结果；
        - ``error``：流内不可恢复错误（当前降级路径不触发）。
        """
        yield _sse_event("status", {"stage": "thinking", "label": "正在理解你的设定…"})
        emitted = 0
        reasoning_started = False
        try:
            if self._use_mock_llm():
                result = self._mock_from_ctx(ctx)
            else:
                parts: list[str] = []
                usage: dict[str, Any] | None = None
                for chunk in self._iter_model_stream(ctx):
                    if chunk.get("usage"):
                        usage = chunk["usage"]
                        continue
                    if chunk.get("reasoning"):
                        if not reasoning_started:
                            reasoning_started = True
                            yield _sse_event(
                                "status",
                                {"stage": "reasoning", "label": "模型正在推理…"},
                            )
                        continue
                    text = str(chunk.get("text") or "")
                    if not text:
                        continue
                    parts.append(text)
                    # JSON 可能尚未闭合；只推送 reply 字段已经确定的部分。
                    reply = partial_string("".join(parts), "reply")
                    if len(reply) > emitted:
                        yield _sse_event("delta", {"text": reply[emitted:]})
                        emitted = len(reply)
                result = self._postprocess_model_output("".join(parts), usage, ctx)
        except Exception as exc:
            model_error = str(exc)[:300]
            result = self._mock_from_ctx(ctx)
            trace = result.setdefault("_trace", {})
            trace["source"] = "fallback_to_mock"
            trace["error"] = model_error
            yield _sse_event(
                "status",
                {"stage": "fallback", "label": "模型暂时不可用，已切换本地建议。"},
            )
        yield _sse_event("status", {"stage": "finalizing", "label": "正在整理角色卡…"})
        final = self._finalize_chat(ctx, result)
        self._persist_chat_session(ctx, final)
        if emitted == 0:
            # Mock/降级/模型未按格式输出时没有 token 增量，用一次 delta 补齐正文。
            yield _sse_event("delta", {"text": str(final.get("reply") or "")})
        yield _sse_event("done", final)

    def _finalize_chat(
        self, ctx: dict[str, Any], result: dict[str, Any]
    ) -> dict[str, Any]:
        """统一收尾：头像工具、姓名兜底、trace 字段与成本记录。"""
        profile_id = ctx["profile_id"]
        messages = ctx["messages"]
        draft = ctx["draft"]
        room_id = ctx["room_id"]
        character_id = ctx["character_id"]
        slot = ctx["slot"]
        base = ctx["sheet"]
        started_perf = ctx["started_perf"]
        trace = result.pop("_trace", {})
        if not trace:
            trace = {
                "source": "mock" if settings.llm_provider == "mock" else "model",
                "raw_output": {
                    "mock": True,
                    "reply": str(result.get("reply") or "")[:600],
                },
            }
        # 头像生成是角色 Agent 的一个工具，不是单独 Agent。
        existing_theme_colors = self._existing_theme_colors(ctx["form_data"])
        final = self._maybe_generate_avatar(
            result,
            messages,
            slot,
            exclude_theme_colors=existing_theme_colors,
        )
        sheet = final.get("sheet") or {}
        name_overridden = False
        # 推荐/自动创建的角色名由 Agent 生成并保证房间内唯一，不能再被默认名覆盖。
        if (
            slot == "coc"
            and not self._explicit_name(messages)
            and ctx.get("intent")
            not in {"story_recommendation", "ai_character_creation"}
        ):
            current_name = str(sheet.get("name") or "").strip()
            if current_name and "·" not in current_name:
                sheet["name"] = self._default_name(messages)
                name_overridden = True
        raw_sheet = (trace.get("raw_output") or {}).get("sheet") or {}
        trace["fallback_fields"] = trace.get("fallback_fields") or (
            self._fallback_fields(base, sheet, raw_sheet)
        )
        trace["field_sources"] = self._field_sources(
            base,
            sheet,
            raw_sheet,
            fallback_fields=list(trace.get("fallback_fields") or []),
            default_source=(
                "mock"
                if str(trace.get("source") or "") in {"mock", "fallback_to_mock"}
                else "model"
            ),
        )
        if name_overridden:
            trace["field_sources"]["name"] = "server"
        trace["server_skills"] = trace.get("server_skills") or (
            self._raised_skills(sheet) if slot == "coc" else []
        )
        usage = final.get("usage") or {}
        prompt_tokens = int(usage.get("prompt_tokens") or 0)
        completion_tokens = int(usage.get("completion_tokens") or 0)
        total_tokens = int(usage.get("total_tokens") or 0)
        cost_usd = (
            prompt_tokens / 1_000_000 * settings.llm_input_price_per_m_tokens
            + completion_tokens / 1_000_000 * settings.llm_output_price_per_m_tokens
        )
        record_llm_usage(
            purpose="character_agent",
            model=str(trace.get("model") or settings.deepseek_model or ""),
            usage=usage,
            room_id=room_id,
            profile_id=profile_id,
            metadata={
                "slot": slot,
                "character_id": character_id,
                "source": str(trace.get("source") or "model"),
            },
        )
        trace_summary = self._record_trace(
            profile_id,
            room_id=room_id,
            character_id=character_id,
            request={"messages": messages, "draft": draft or {}},
            trace=trace,
            result=final,
            latency_ms=int((time.perf_counter() - started_perf) * 1000),
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            cost_usd=cost_usd,
        )
        if trace_summary:
            final["trace"] = trace_summary
        return final

    @staticmethod
    def _latest_user_text(messages: list[dict[str, str]]) -> str:
        for message in reversed(messages):
            if str(message.get("role") or "") != "user":
                continue
            text = str(message.get("content") or "").strip()
            if text:
                return text
        return ""

    @staticmethod
    def _explicit_name(messages: list[dict[str, str]]) -> bool:
        text = " ".join(
            str(message.get("content") or "")
            for message in messages
            if message.get("role") == "user"
        )
        return bool(
            re.search(r"叫[^\s，。,.!?]{1,12}", text)
            or re.search(r"名字(?:是|叫)[^\s，。,.!?]{1,12}", text)
        )

    @staticmethod
    def _default_name(messages: list[dict[str, str]]) -> str:
        text = " ".join(
            str(message.get("content") or "")
            for message in messages
            if message.get("role") == "user"
        )
        seed = hashlib.sha256((text or "默认").encode("utf-8")).digest()
        return _DEFAULT_COC_NAMES[seed[0] % len(_DEFAULT_COC_NAMES)]

    @staticmethod
    def _fallback_fields(
        before: dict[str, Any],
        after: dict[str, Any],
        raw_sheet: dict[str, Any] | None = None,
    ) -> list[str]:
        """只标记“原本为空、模型没给、由服务端补全”的字段。"""
        fields = (
            "name",
            "gender",
            "occupation",
            "age",
            "background.personal_description",
            "background.ideology",
            "key_connections",
            "important_person",
            "meaningful_place",
            "precious_item",
            "secret_line",
        )

        def read(data: dict[str, Any], path: str) -> str:
            current: Any = data
            for part in path.split("."):
                current = current.get(part) if isinstance(current, dict) else None
            return str(current or "").strip()

        changed: list[str] = []
        for path in fields:
            if read(before, path) or not read(after, path):
                continue
            if raw_sheet and read(raw_sheet, path):
                continue
            changed.append(path)
        return changed

    @staticmethod
    def _field_sources(
        before: dict[str, Any],
        after: dict[str, Any],
        raw_sheet: dict[str, Any] | None,
        *,
        fallback_fields: list[str],
        default_source: str = "model",
    ) -> dict[str, str]:
        paths = (
            "name",
            "gender",
            "occupation",
            "age",
            "background.personal_description",
            "background.ideology",
            "key_connections",
            "important_person",
            "meaningful_place",
            "precious_item",
            "secret_line",
            "characteristics",
            "skills",
        )

        def read(data: dict[str, Any], path: str) -> Any:
            current: Any = data
            for part in path.split("."):
                current = current.get(part) if isinstance(current, dict) else None
            return current

        sources: dict[str, str] = {}
        fallback_set = set(fallback_fields)
        for path in paths:
            if raw_sheet and read(raw_sheet, path):
                sources[path] = default_source
            elif path in {"characteristics", "skills"}:
                sources[path] = "server" if read(after, path) else "empty"
            elif path in fallback_set:
                sources[path] = "fallback"
            elif read(after, path):
                sources[path] = "server"
            else:
                sources[path] = "empty"
        return sources

    @staticmethod
    def _raised_skills(sheet: dict[str, Any]) -> list[str]:
        try:
            bases = skill_budget(
                sheet.get("characteristics") or {},
                str(sheet.get("occupation") or ""),
            )["bases"]
        except Exception:
            return []
        return [
            skill_id
            for skill_id, value in (sheet.get("skills") or {}).items()
            if int(value) > int(bases.get(skill_id, 0))
        ]

    def _record_trace(
        self,
        profile_id: int,
        *,
        room_id: int | None,
        character_id: int | None,
        request: dict[str, Any],
        trace: dict[str, Any],
        result: dict[str, Any],
        latency_ms: int = 0,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        total_tokens: int = 0,
        cost_usd: float = 0.0,
    ) -> dict[str, Any] | None:
        """记录原始输出与 fallback 字段，失败不影响对话本身。"""
        try:
            raw_output = dict(trace.get("raw_output") or {})
            if trace.get("error"):
                raw_output["error"] = str(trace["error"])
            with db_session() as session:
                self.repo.create_character_agent_trace(
                    session,
                    profile_id=profile_id,
                    room_id=room_id,
                    character_id=character_id,
                    provider=settings.llm_provider,
                    model=str(trace.get("model") or settings.deepseek_model),
                    source=str(trace.get("source") or "model"),
                    request=request,
                    raw_output=raw_output,
                    sheet=result.get("sheet") or {},
                    fallback_fields=list(trace.get("fallback_fields") or []),
                    field_sources=dict(trace.get("field_sources") or {}),
                    server_skills=list(trace.get("server_skills") or []),
                    latency_ms=latency_ms,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    total_tokens=total_tokens,
                    cost_usd=cost_usd,
                    ready=bool(result.get("ready")),
                )
                self.repo.prune_character_agent_traces(
                    session, profile_id, keep=settings.character_trace_limit
                )
            return {
                "source": str(trace.get("source") or "model"),
                "latency_ms": latency_ms,
                "total_tokens": total_tokens,
                "cost_usd": round(cost_usd, 6),
                "fallback_fields": list(trace.get("fallback_fields") or []),
                "server_skills": list(trace.get("server_skills") or []),
            }
        except Exception:
            return None

    def list_traces(self, profile_id: int, limit: int = 20) -> list[dict[str, Any]]:
        with db_session() as session:
            return self.repo.list_character_agent_traces(session, profile_id, limit)

    def trace_metrics(self, profile_id: int, limit: int = 100) -> dict[str, Any]:
        """角色 Agent 生成质量指标：来源、fallback、签名技能数量。"""
        traces = self.list_traces(profile_id, limit)
        total = len(traces)
        sources: dict[str, int] = {}
        fallback_turns = 0
        fallback_fields = 0
        skill_counts: dict[str, int] = {}
        signature_hits = 0
        gender_filled = 0
        total_tokens = 0
        total_latency = 0
        total_cost = 0.0
        by_occupation: dict[str, dict[str, Any]] = {}
        for trace in traces:
            source = str(trace.get("source") or "unknown")
            sources[source] = sources.get(source, 0) + 1
            total_tokens += int(trace.get("total_tokens") or 0)
            total_latency += int(trace.get("latency_ms") or 0)
            total_cost += float(trace.get("cost_usd") or 0.0)
            fields = list(trace.get("fallback_fields") or [])
            if fields:
                fallback_turns += 1
                fallback_fields += len(fields)
            skills = list(trace.get("server_skills") or [])
            key = str(len(skills))
            skill_counts[key] = skill_counts.get(key, 0) + 1
            if 2 <= len(skills) <= 3:
                signature_hits += 1
            sheet = trace.get("sheet") or {}
            if str(sheet.get("gender") or "").strip():
                gender_filled += 1
            occupation = str(sheet.get("occupation") or "未填写").strip()
            bucket = by_occupation.setdefault(
                occupation,
                {"total": 0, "fallback_turns": 0, "signature_hits": 0},
            )
            bucket["total"] += 1
            if fields:
                bucket["fallback_turns"] += 1
            if 2 <= len(skills) <= 3:
                bucket["signature_hits"] += 1
        for bucket in by_occupation.values():
            total_bucket = bucket["total"] or 1
            bucket["fallback_rate"] = round(bucket["fallback_turns"] / total_bucket, 3)
            bucket["signature_2_3_rate"] = round(
                bucket["signature_hits"] / total_bucket, 3
            )
        fallback_rate = round(fallback_turns / total, 3) if total else 0.0
        signature_rate = round(signature_hits / total, 3) if total else 0.0
        model_rate = round(sources.get("model", 0) / total, 3) if total else 0.0
        alerts: list[str] = []
        if total >= 5 and fallback_rate > 0.3:
            alerts.append("fallback_rate_high")
        if total >= 5 and signature_rate < 0.7:
            alerts.append("signature_skill_rate_low")
        if total >= 5 and model_rate < 0.5:
            alerts.append("model_success_rate_low")
        return {
            "total": total,
            "sources": dict(sorted(sources.items())),
            "fallback_turns": fallback_turns,
            "fallback_rate": fallback_rate,
            "fallback_fields_avg": round(fallback_fields / total, 2) if total else 0.0,
            "signature_skill_counts": dict(sorted(skill_counts.items())),
            "signature_2_3_rate": signature_rate,
            "gender_filled_rate": round(gender_filled / total, 3) if total else 0.0,
            "avg_latency_ms": round(total_latency / total, 1) if total else 0.0,
            "total_tokens": total_tokens,
            "estimated_cost_usd": round(total_cost, 6),
            "alerts": alerts,
            "by_occupation": dict(sorted(by_occupation.items())),
        }

    def trace_metrics_all(self, limit: int = 500) -> dict[str, Any]:
        with db_session() as session:
            rows = self.repo.list_all_character_agent_traces(session, limit)
        profile_ids = sorted({int(row["profile_id"]) for row in rows})
        return {
            "profiles": {
                str(profile_id): self.trace_metrics(profile_id, limit)
                for profile_id in profile_ids
            }
        }

    def _maybe_generate_avatar(
        self,
        result: dict[str, Any],
        messages: list[dict[str, str]],
        slot: str,
        *,
        exclude_theme_colors: list[str] | None = None,
    ) -> dict[str, Any]:
        """角色 Agent 生成角色时同时生成头像，并确保角色拥有随机主题色。

        用户明确要求“生成/换头像”时重新生成头像并记录工具调用；
        角色卡没有头像时（推荐角色、AI 角色、首次对话）自动同时生成头像。
        """
        latest = next(
            (
                str(message.get("content", "")).strip()
                for message in reversed(messages)
                if message.get("role") == "user"
            ),
            "",
        )
        keywords = ("头像", "生成头像", "画个头像", "换张头像", "头像生成")
        avatar_requested = any(keyword in latest for keyword in keywords)
        sheet = result.get("sheet")
        if not isinstance(sheet, dict):
            return result
        theme_color = ensure_theme_color(
            sheet, exclude=exclude_theme_colors or []
        )
        has_avatar = bool(str(sheet.get("avatar") or "").strip())
        if not has_avatar or avatar_requested:
            sheet["avatar"] = self._generate_avatar(
                sheet, slot, theme_color=theme_color
            )
            if avatar_requested:
                result["tool_calls"] = list(result.get("tool_calls") or []) + [
                    {"tool": "generate_avatar", "args": {"slot": slot}}
                ]
                result["reply"] = (
                    str(result.get("reply", "")).rstrip()
                    + "\n\n（已调用角色 Agent 的头像工具生成头像，可在左侧预览。）"
                )
        return result

    def _generate_avatar(
        self,
        sheet: dict[str, Any],
        slot: str,
        *,
        theme_color: str | None = None,
    ) -> str:
        name = str(sheet.get("name") or "无名角色")
        occupation = str(sheet.get("occupation") or sheet.get("class") or "")
        seed = hashlib.sha256(f"{slot}:{name}:{occupation}".encode()).hexdigest()
        hue = int(seed[:4], 16) % 360
        accent = str(
            theme_color
            or sheet.get("theme_color")
            or ensure_theme_color(sheet)
        )
        dark = shade_hex(accent, 0.32)
        motif = {
            "coc": (
                f'<circle cx="62" cy="30" r="12" fill="none" '
                f'stroke="{accent}" stroke-width="2"/>'
            ),
            "dnd": (
                f'<path d="M66 26l8 8-8 8-8-8z" fill="none" '
                f'stroke="{accent}" stroke-width="2"/>'
            ),
        }.get(
            slot,
            f'<path d="M56 30l6-6 6 6-6 6z" fill="{accent}" opacity=".9"/>',
        )
        svg = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 96 96">
  <rect width="96" height="96" fill="{dark}"/>
  <circle cx="48" cy="42" r="18" fill="#e8c9a4"/>
  <path d="M28 82c3-16 11-24 20-24s17 8 20 24" fill="{accent}" opacity=".75"/>
  <path d="M30 40c2-13 9-20 18-20s16 7 18 20c-5-7-11-10-18-10s-13 3-18 10z"
        fill="hsl({(hue + 200) % 360}, 35%, 18%)"/>
  {motif}
</svg>"""
        encoded = base64.b64encode(svg.encode("utf-8")).decode("ascii")
        return f"data:image/svg+xml;base64,{encoded}"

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
        *,
        intent: str | None = None,
    ) -> dict[str, Any]:
        user_messages = [
            message["content"].strip()
            for message in messages
            if message.get("role") == "user" and message.get("content")
        ]
        if requirements:
            sheet = self._enforce_room_minimums(sheet, requirements)
        story_context = form_data.get("story_context")
        if (
            intent == "story_recommendation"
            and isinstance(story_context, dict)
            and story_context.get("recommended_roles")
        ):
            return self._mock_story_recommendation(
                slot, sheet, form_data, story_context, requirements
            )
        if intent == "ai_character_creation" and isinstance(story_context, dict):
            return self._mock_ai_character(
                slot, sheet, form_data, story_context, requirements
            )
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
        sheet = self._reset_concept_fields(sheet, messages)
        name_match = re.search(r"叫([^\s，。,.!?]{1,12})", first)
        if name_match:
            sheet["name"] = name_match.group(1)
        self._apply_background(slot, sheet, first)
        if requirements:
            sheet = self._apply_attribute_plan(sheet, requirements, first)
        sheet = self._fill_basic_fields(sheet, slot, messages)
        fitted = False
        if requirements:
            sheet, fitted = self._fit_room_points(sheet, requirements)
        if slot == "coc":
            sheet = self._suggest_skills(sheet, requirements, last)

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
            if fitted:
                warnings.insert(0, "属性点原方案超支，已自动压到预算内。")
            basic = self._describe_basic(sheet, slot)
            if basic:
                reply += f"\n{basic}"
            attributes = sheet.get(requirements["attribute_path"]) or {}
            attr_text = "、".join(
                f"{key.upper()} {value}" for key, value in attributes.items()
            )
            reply = (
                f"{reply}\n\n属性建议：{attr_text}"
                f"\n可追加属性点：已用 {points['spent']}/{points['total']}，"
                f"剩余 {points['remaining']}（在最低值之上，不要求全部用完）。"
            )
            if slot == "coc" and sheet.get("skills"):
                reply += "\n" + self._skill_points_text(sheet, requirements)
            if sheet.get("secret_line"):
                reply += f"\n暗线建议：{sheet['secret_line']}"
            if sheet.get("story") or sheet.get("background"):
                reply += "\n背景已填入左侧表单，可以直接修改。"
            if warnings:
                reply += "\n建议：" + "；".join(warnings)
            if requirements.get("source") == "ai_gm":
                ready = (
                    bool(str(sheet.get("name", "")).strip())
                    and points["remaining"] >= 0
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
        if slot == "coc" and sheet.get("skills"):
            reply += "\n" + self._skill_points_text(sheet, requirements)
        return self._result(reply, sheet, ready, form_data)

    def _mock_story_recommendation(
        self,
        slot: str,
        sheet: dict[str, Any],
        form_data: dict[str, Any],
        story_context: dict[str, Any],
        requirements: dict[str, Any] | None,
    ) -> dict[str, Any]:
        """Mock 下的故事角色推荐：所有语义内容来自故事生成的角色投影。"""
        sheet = copy.deepcopy(sheet)
        role = story_context["recommended_roles"][0]
        protagonist = story_context.get("protagonist") or {}
        seed_text = " ".join(
            [
                str(story_context.get("title") or ""),
                str(role.get("title") or ""),
            ]
        )
        if not str(sheet.get("name") or "").strip():
            preferred = str(role.get("name_hint") or "").strip()
            if not preferred:
                if slot == "coc":
                    digest = hashlib.sha256(seed_text.encode("utf-8")).digest()
                    preferred = _DEFAULT_COC_NAMES[
                        digest[0] % len(_DEFAULT_COC_NAMES)
                    ]
                else:
                    preferred = "无名冒险者" if slot == "dnd" else "无名旅人"
            sheet["name"] = self._unique_character_name(
                slot,
                preferred,
                self._existing_character_names(form_data),
            )
        occupation = str(
            role.get("title")
            or protagonist.get("occupation")
            or sheet.get("occupation")
            or ""
        ).strip()
        if occupation:
            sheet["occupation"] = occupation
            if slot == "dnd":
                sheet["class"] = occupation
        background_parts = [
            str(role.get("summary") or "").strip(),
            str(role.get("motivation") or "").strip(),
            str(role.get("story_hook") or "").strip(),
        ]
        background_text = "；".join(
            dict.fromkeys(item for item in background_parts if item)
        )
        if slot == "coc":
            background = sheet.get("background")
            if not isinstance(background, dict):
                background = {"personal_description": "", "ideology": ""}
            if not str(background.get("personal_description") or "").strip():
                background["personal_description"] = background_text[:240]
            if not str(background.get("ideology") or "").strip():
                background["ideology"] = str(
                    protagonist.get("belief") or ""
                )[:120]
            sheet["background"] = background
            hooks = protagonist.get("hooks") or {}
            for key in ("important_person", "meaningful_place", "precious_item"):
                value = str(hooks.get(key) or "").strip()
                if value and not str(sheet.get(key) or "").strip():
                    sheet[key] = value
        elif slot == "dnd":
            if not str(sheet.get("background") or "").strip():
                sheet["background"] = background_text[:240]
        else:
            if not str(sheet.get("story") or "").strip():
                sheet["story"] = background_text[:240]
        if requirements:
            sheet = self._apply_attribute_plan(sheet, requirements, seed_text)
            if slot == "coc" and occupation:
                sheet["occupation"] = occupation
            sheet, _fitted = self._fit_room_points(sheet, requirements)
            if slot == "coc":
                sheet = self._suggest_skills(sheet, requirements, seed_text)
            sheet = self._enforce_room_minimums(sheet, requirements)
        elif slot == "coc" and occupation:
            sheet["occupation"] = occupation
        reply = str(story_context.get("opening_message") or "").strip()
        reply += (
            "\n我已根据推荐方向准备好一份角色初稿，可点击“应用 Agent 建议”，"
            "也可以直接告诉我你想调整的职业、背景或与故事的关系。"
        )
        return self._room_result(
            reply, sheet, False, form_data, requirements
        )

    def _mock_ai_character(
        self,
        slot: str,
        sheet: dict[str, Any],
        form_data: dict[str, Any],
        story_context: dict[str, Any],
        requirements: dict[str, Any] | None,
    ) -> dict[str, Any]:
        """Mock 下由角色 Agent 完整创建 AI 玩家角色（房主侧不展示内容）。"""
        sheet = copy.deepcopy(sheet)
        roles = story_context.get("recommended_roles") or []
        role = roles[0] if roles and isinstance(roles[0], dict) else {}
        protagonist = (
            story_context.get("protagonist")
            if isinstance(story_context.get("protagonist"), dict)
            else {}
        )
        forbidden = self._existing_character_names(form_data)
        preferred = str(role.get("name_hint") or "").strip()
        if not preferred:
            if slot == "coc":
                seed_text = " ".join(
                    [
                        str(story_context.get("title") or ""),
                        str(len(forbidden)),
                    ]
                )
                digest = hashlib.sha256(seed_text.encode("utf-8")).digest()
                preferred = _DEFAULT_COC_NAMES[
                    digest[0] % len(_DEFAULT_COC_NAMES)
                ]
            else:
                preferred = "无名冒险者" if slot == "dnd" else "无名旅人"
        sheet["name"] = self._unique_character_name(slot, preferred, forbidden)
        occupation = str(
            role.get("title")
            or protagonist.get("occupation")
            or ""
        ).strip()
        if not occupation:
            occupation = {
                "coc": "调查者",
                "dnd": "冒险者",
            }.get(slot, "旅人")
        sheet["occupation"] = occupation
        if slot == "dnd":
            sheet["class"] = occupation
        background_parts = [
            str(role.get("summary") or "").strip(),
            str(role.get("motivation") or "").strip(),
            str(role.get("story_hook") or "").strip(),
        ]
        background_text = "；".join(
            dict.fromkeys(item for item in background_parts if item)
        )
        if not background_text:
            background_text = "；".join(
                item
                for item in (
                    str(story_context.get("premise") or "").strip(),
                    str(protagonist.get("desire") or "").strip(),
                )
                if item
            )
        if slot == "coc":
            background = sheet.get("background")
            if not isinstance(background, dict):
                background = {"personal_description": "", "ideology": ""}
            if not str(background.get("personal_description") or "").strip():
                background["personal_description"] = background_text[:240]
            if not str(background.get("ideology") or "").strip():
                background["ideology"] = str(
                    protagonist.get("belief") or ""
                )[:120]
            sheet["background"] = background
            hooks = protagonist.get("hooks") if isinstance(protagonist.get("hooks"), dict) else {}
            for key in ("important_person", "meaningful_place", "precious_item"):
                value = str(hooks.get(key) or "").strip()
                if value and not str(sheet.get(key) or "").strip():
                    sheet[key] = value
        elif slot == "dnd":
            if not str(sheet.get("background") or "").strip():
                sheet["background"] = background_text[:240]
        else:
            if not str(sheet.get("story") or "").strip():
                sheet["story"] = background_text[:240]
        self._suggest_secret(
            sheet,
            background_text or str(story_context.get("title") or ""),
            slot,
        )
        if requirements:
            sheet = self._apply_attribute_plan(
                sheet, requirements, background_text or occupation
            )
            if slot == "coc":
                sheet["occupation"] = occupation
            sheet, _fitted = self._fit_room_points(sheet, requirements)
            if slot == "coc":
                sheet = self._suggest_skills(
                    sheet, requirements, background_text or occupation
                )
            sheet = self._enforce_room_minimums(sheet, requirements)
        return self._room_result(
            "已由角色 Agent 为 AI 玩家完整创建角色。",
            sheet,
            True,
            form_data,
            requirements,
        )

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

    def _attribute_cost(self, value: int, requirements: dict[str, Any]) -> int:
        cost_map = requirements.get("cost_map")
        if cost_map:
            return int(cost_map.get(str(value), value))
        return int(value)

    def _apply_attribute_plan(
        self,
        sheet: dict[str, Any],
        requirements: dict[str, Any],
        text: str,
    ) -> dict[str, Any]:
        """按职业倾向在最低值之上分配追加点数。"""
        path = requirements["attribute_path"]
        minimums = {key: int(value) for key, value in requirements["minimums"].items()}
        maximums = {key: int(value) for key, value in requirements["maximums"].items()}
        keys = list(minimums)
        lowered = text or ""
        if any(word in lowered for word in ("打手", "战士", "力量", "格斗", "保镖")):
            primary, secondary = "str", "con"
        elif any(word in lowered for word in ("考古", "学者", "研究", "档案")):
            primary, secondary = "int", "edu"
        elif any(word in lowered for word in ("潜水", "水下", "搜救")):
            primary, secondary = "con", "dex"
        elif any(word in lowered for word in ("记者", "调查", "侦探")):
            primary, secondary = "int", "dex"
        elif any(word in lowered for word in ("医生", "护士", "急救")):
            primary, secondary = ("int", "edu" if "edu" in minimums else "wis")
        elif any(word in lowered for word in ("盗", "潜行", "敏捷", "游侠", "弓")):
            primary, secondary = "dex", "int"
        elif any(word in lowered for word in ("领袖", "社交", "谈判", "魅力")):
            primary, secondary = "cha", "int"
        else:
            primary, secondary = keys[0], keys[min(1, len(keys) - 1)]
        if primary not in minimums:
            primary = keys[0]
        if secondary not in minimums:
            secondary = keys[min(1, len(keys) - 1)]
        order = [primary, secondary] + [
            key for key in keys if key not in {primary, secondary}
        ]
        values = dict(minimums)
        total = int(requirements.get("points_total") or 0)
        remaining = total
        weights = {primary: 0.45, secondary: 0.25}
        for key in order:
            budget = int(total * weights.get(key, 0.3 / max(len(order) - 2, 1)))
            spent = 0
            while values[key] < maximums.get(key, values[key]):
                delta = self._attribute_cost(
                    values[key] + 1, requirements
                ) - self._attribute_cost(values[key], requirements)
                if delta <= 0 or spent + delta > budget or delta > remaining:
                    break
                values[key] += 1
                spent += delta
                remaining -= delta
        # 剩余点数按顺序继续加，保证不超预算。
        changed = True
        while remaining > 0 and changed:
            changed = False
            for key in order:
                if values[key] >= maximums.get(key, values[key]):
                    continue
                delta = self._attribute_cost(
                    values[key] + 1, requirements
                ) - self._attribute_cost(values[key], requirements)
                if delta <= 0 or delta > remaining:
                    continue
                values[key] += 1
                remaining -= delta
                changed = True
        sheet[path] = values
        return sheet

    @classmethod
    def _reset_concept_fields(
        cls, sheet: dict[str, Any], messages: list[dict[str, str]]
    ) -> dict[str, Any]:
        """用户明确换了职业时，丢弃旧稿的背景/信念/暗线，避免套用上一个模板。"""
        latest = cls._latest_user_text(messages)
        explicit = cls._infer_occupation_keywords(latest)
        current = str(sheet.get("occupation") or "").strip()
        if not explicit or explicit == current:
            return sheet
        result = copy.deepcopy(sheet)
        result["background"] = {}
        result["secret_line"] = ""
        return result

    @staticmethod
    def _infer_occupation_keywords(text: str) -> str:
        """按用户原话推断职业；新职业优先于泛“学者”。"""
        content = str(text or "")
        # 女巫/巫师是标准职业“神秘学家”的常见写法，保留玩家用词。
        for word in ("女巫", "巫师"):
            if word in content:
                return word
        if "巫术" in content:
            return "巫师"
        if any(word in content for word in ("神秘学", "禁忌", "仪式", "符文")):
            return "神秘学学者"
        if "考古" in content:
            return "考古学家"
        if "摄影" in content:
            return "摄影师"
        if "潜水" in content:
            return "潜水员"
        if "牧羊" in content or "牧场" in content:
            return "牧羊人"
        if "水手" in content:
            return "水手"
        if "打手" in content:
            return "地下打手"
        if "记者" in content:
            return "记者"
        if "护士" in content:
            return "护士"
        if "医生" in content:
            return "医生"
        if "侦探" in content:
            return "侦探"
        if any(word in content for word in ("教授", "学者", "研究员", "历史学家")):
            return "学者"
        if "作家" in content or "小说家" in content:
            return "作家"
        return ""

    def _fill_basic_fields(
        self,
        sheet: dict[str, Any],
        slot: str,
        messages: list[dict[str, str]],
    ) -> dict[str, Any]:
        """补全姓名、年龄、职业、背景、信念与暗线，保证应用建议后有完整卡片。"""
        sheet = copy.deepcopy(sheet)
        user_texts = [
            str(message.get("content") or "").strip()
            for message in messages
            if message.get("role") == "user"
            and str(message.get("content") or "").strip()
        ]
        text = " ".join(user_texts).strip()
        latest_text = user_texts[-1] if user_texts else text
        name = str(sheet.get("name") or "").strip()
        if not name:
            match = re.search(r"叫([^\s，。,.!?]{1,12})", text)
            name = match.group(1) if match else ""
        if name in {"待定", "未定", "未知", "无名", "无名调查员", "TBD", "tbd"}:
            name = ""
        if not name:
            if slot == "coc":
                seed = hashlib.sha256((text or "默认").encode("utf-8")).digest()
                name = _DEFAULT_COC_NAMES[seed[0] % len(_DEFAULT_COC_NAMES)]
            else:
                name = {"dnd": "无名冒险者"}.get(slot, "无名旅人")
        sheet["name"] = name
        occupation = str(sheet.get("occupation") or "").strip()
        template = None
        if slot == "coc":
            # 多轮改设定时以最后一条用户消息为准，避免第一条“侦探”一直生效。
            template = self.templates.match(latest_text) or self.templates.match(text)
        explicit = self._infer_occupation_keywords(latest_text)
        inferred = (
            explicit
            or (str(template.get("label") or "") if template else "")
            or self._infer_occupation_keywords(text)
        )
        # 最新消息明确给出职业时，直接覆盖模型/旧稿的职业。
        if explicit:
            occupation = explicit
        elif not occupation or (occupation in {"调查员", "地方记者"} and inferred):
            occupation = inferred or {
                "coc": "调查员",
                "dnd": "冒险者",
            }.get(slot, "旅人")
        if slot == "coc":
            sheet["occupation"] = occupation
            if not sheet.get("age"):
                sheet["age"] = 30
            background = sheet.get("background")
            if not isinstance(background, dict):
                background = {
                    "personal_description": str(background or ""),
                    "ideology": "",
                }
            if not str(background.get("personal_description") or "").strip():
                background["personal_description"] = (
                    latest_text[:160] or "一个带着秘密来到此地的人。"
                )
            current_belief = str(background.get("ideology") or "").strip()
            # 内置模板的信念是历史默认文案，不再注入；只有用户自建模板才沿用。
            custom_belief = ""
            if template and str(template.get("source") or "") != "builtin":
                custom_belief = str(template.get("belief") or "").strip()
            if custom_belief and (
                not current_belief or current_belief in BUILTIN_TEMPLATE_BELIEFS
            ):
                background["ideology"] = custom_belief
            elif current_belief in BUILTIN_TEMPLATE_BELIEFS:
                # 清掉旧模板句，让模型或玩家用一句自己的描述填写。
                background["ideology"] = ""
            # 信念允许为空：这是自由描述，不再用模板句占位。
            background.setdefault("ideology", "")
            sheet["background"] = background
            sheet = self._apply_custom_skill_request(sheet, latest_text or text)
        elif slot == "dnd":
            sheet.setdefault("race", "人类")
            sheet.setdefault("class", occupation)
            if not sheet.get("level"):
                sheet["level"] = 1
            if not str(sheet.get("background") or "").strip():
                sheet["background"] = latest_text[:160] or "边境来的冒险者。"
        else:
            sheet["occupation"] = occupation
            if not str(sheet.get("story") or "").strip():
                sheet["story"] = latest_text[:160] or "一个带着秘密的旅人。"
        self._suggest_secret(sheet, latest_text or text, slot)
        return sheet

    def _describe_basic(self, sheet: dict[str, Any], slot: str) -> str:
        parts = []
        if sheet.get("name"):
            parts.append(f"姓名：{sheet['name']}")
        if sheet.get("age"):
            parts.append(f"年龄：{sheet['age']}")
        if sheet.get("gender"):
            parts.append(f"性别：{sheet['gender']}")
        if sheet.get("occupation"):
            parts.append(f"职业：{sheet['occupation']}")
        if slot == "coc":
            background = sheet.get("background") or {}
            if isinstance(background, dict):
                if background.get("personal_description"):
                    parts.append(f"人物描述：{background['personal_description']}")
                if background.get("ideology"):
                    parts.append(f"信念：{background['ideology']}")
        elif sheet.get("background"):
            parts.append(f"背景：{sheet['background']}")
        elif sheet.get("story"):
            parts.append(f"背景：{sheet['story']}")
        if sheet.get("secret_line"):
            parts.append(f"暗线：{sheet['secret_line']}")
        return "\n".join(parts)

    def _fit_room_points(
        self, sheet: dict[str, Any], requirements: dict[str, Any]
    ) -> tuple[dict[str, Any], bool]:
        """把 LLM 给出的超支属性自动压回 points_total 以内。"""
        path = requirements["attribute_path"]
        minimums = {key: int(value) for key, value in requirements["minimums"].items()}
        maximums = {key: int(value) for key, value in requirements["maximums"].items()}
        values = dict(sheet.get(path) or {})
        changed = False
        for key, minimum in minimums.items():
            value = int(values.get(key, minimum))
            clipped = max(minimum, min(maximums.get(key, value), value))
            if clipped != value:
                values[key] = clipped
                changed = True
            else:
                values[key] = value
        guard = 0
        while guard < 1000:
            points = self.character_service.attribute_points(
                {path: values}, requirements
            )
            if points["remaining"] >= 0:
                break
            candidates = [key for key in values if values[key] > minimums.get(key, 0)]
            if not candidates:
                break
            key = max(
                candidates,
                key=lambda item: values[item] - minimums.get(item, 0),
            )
            values[key] -= 1
            changed = True
            guard += 1
        sheet[path] = values
        return sheet, changed

    def _skill_focus(self, text: str) -> str:
        lowered = text or ""
        # 神秘学/禁忌知识优先于泛“学者”，避免被调查模板吃掉。
        if any(
            word in lowered
            for word in (
                "神秘学",
                "神秘",
                "禁忌",
                "仪式",
                "符文",
                "咒文",
                "古神",
                "女巫",
                "巫师",
                "巫术",
                "occult",
            )
        ):
            return "occult"
        if any(word in lowered for word in ("考古", "遗迹", "古物", "历史", "文献")):
            return "archaeology"
        if any(word in lowered for word in ("摄影", "照片", "拍照")):
            return "photography"
        if any(word in lowered for word in ("潜水", "水下", "搜救")):
            return "diving"
        if any(
            word in lowered
            for word in ("牧羊", "牧场", "羊群", "动物", "野外", "生存", "猎人")
        ):
            return "outdoors"
        if any(
            word in lowered
            for word in ("战斗", "打手", "保镖", "枪", "格斗", "剑", "兵")
        ):
            return "combat"
        if any(word in lowered for word in ("潜行", "盗", "小偷", "犯罪")):
            return "stealth"
        if any(
            word in lowered
            for word in ("社交", "说服", "谈判", "魅惑", "话术", "医生", "护士")
        ):
            return "social"
        return "investigation"

    def _skill_priority(self, focus: str) -> list[str]:
        priorities = {
            "combat": [
                "fighting_brawl",
                "dodge",
                "firearms_handgun",
                "firearms_rifle_shotgun",
                "first_aid",
                "stealth",
                "spot_hidden",
                "listen",
            ],
            "stealth": [
                "stealth",
                "locksmith",
                "sleight_of_hand",
                "disguise",
                "spot_hidden",
                "listen",
                "dodge",
                "drive_auto",
            ],
            "social": [
                "persuade",
                "charm",
                "fast_talk",
                "psychology",
                "intimidate",
                "listen",
                "spot_hidden",
                "library_use",
            ],
            "investigation": [
                "spot_hidden",
                "library_use",
                "psychology",
                "listen",
                "occult",
                "photography",
                "history",
                "persuade",
            ],
            "archaeology": [
                "archaeology",
                "history",
                "library_use",
                "spot_hidden",
                "occult",
                "language_other",
            ],
            "photography": [
                "photography",
                "spot_hidden",
                "stealth",
                "psychology",
                "library_use",
            ],
            "diving": [
                "swim",
                "spot_hidden",
                "first_aid",
                "mechanical_repair",
                "stealth",
            ],
            "occult": [
                "occult",
                "library_use",
                "history",
                "language_other",
                "anthropology",
                "spot_hidden",
                "psychology",
            ],
            "outdoors": [
                "natural_world",
                "survival",
                "track",
                "listen",
                "spot_hidden",
                "navigate",
                "first_aid",
                "climb",
            ],
        }
        ordered = list(priorities.get(focus, priorities["investigation"]))
        for skill_id in COC_SKILL_IDS:
            if skill_id not in ordered and skill_id not in LOCKED_SKILLS:
                ordered.append(skill_id)
        return ordered

    def _add_skill_points(
        self,
        skills: dict[str, int],
        bases: dict[str, int],
        ordered: list[str],
        budget: int,
        *,
        cap: int = 80,
    ) -> int:
        """在给定技能上平均加点，返回实际花费点数。"""
        if budget <= 0:
            return 0
        candidates = [
            skill_id
            for skill_id in ordered
            if skill_id not in LOCKED_SKILLS and int(bases.get(skill_id, 0)) < cap
        ]
        # 每次只给角色 2~3 项有特点的技能，避免摊成“样样 1 点”。
        candidates = candidates[:3]
        spent = 0
        while budget > 0 and candidates:
            progressed = False
            for skill_id in candidates:
                if budget <= 0:
                    break
                current = int(skills.get(skill_id, bases.get(skill_id, 0)))
                if current >= cap:
                    continue
                skills[skill_id] = current + 1
                budget -= 1
                spent += 1
                progressed = True
            if not progressed:
                break
        return spent

    def _suggest_skills(
        self,
        sheet: dict[str, Any],
        requirements: dict[str, Any],
        text: str,
    ) -> dict[str, Any]:
        """按职业、职业点/兴趣点预算和玩家描述，给出可保存的技能分配。"""
        characteristics = dict(sheet.get("characteristics") or {})
        occupation_text = str(sheet.get("occupation") or "")
        budget = skill_budget(characteristics, occupation_text)
        bases = budget["bases"]
        incoming = dict(sheet.get("skills") or {})
        skills = {skill_id: int(bases.get(skill_id, 0)) for skill_id in COC_SKILL_IDS}
        # 保留玩家/模型新增的自定义技能；基础值按 0 计，占用兴趣点。
        custom_ids = [
            str(skill_id) for skill_id in incoming if str(skill_id) not in COC_SKILL_IDS
        ]
        for skill_id in custom_ids:
            try:
                value = max(0, min(99, int(incoming[skill_id])))
            except (TypeError, ValueError):
                value = 0
            # 新加的自定义技能默认 1；全部投入占用兴趣点。
            skills[skill_id] = value or 1
        labels = dict(sheet.get("skill_labels") or {})
        for skill_id in custom_ids:
            labels.setdefault(skill_id, skill_id)
        # 自定义技能名与标准技能重名时，合并到标准技能，避免摄影/摄影重复。
        for skill_id in list(custom_ids):
            label = str(labels.get(skill_id) or "")
            standard = next(
                (
                    standard_id
                    for standard_id, standard_label in COC_SKILL_LABELS.items()
                    if standard_label == label
                ),
                None,
            )
            if standard is None:
                continue
            skills[standard] = max(
                int(skills.get(standard, bases.get(standard, 0))),
                int(skills.get(skill_id, 1)),
            )
            skills.pop(skill_id, None)
            labels.pop(skill_id, None)
            custom_ids.remove(skill_id)
        # 只保留最多 1 项自建技能，避免模型额外添加导致签名技能超过 3。
        for extra in list(custom_ids[1:]):
            skills.pop(extra, None)
            labels.pop(extra, None)
            custom_ids.remove(extra)
        custom_spent = sum(skills[skill_id] for skill_id in custom_ids)
        occupation = resolve_occupation(occupation_text)
        occupation_skills = [
            skill_id
            for skill_id in occupation["skills"]
            if skill_id in skills and skill_id not in LOCKED_SKILLS
        ]
        focus = self._skill_focus(text)
        ordered = self._skill_priority(focus)
        # 自建技能保持默认 1；它占用一个签名技能名额，但不再分配标准点。
        signature_limit = max(0, 3 - min(1, len(custom_ids)))
        # 优先把签名技能落在职业技能上：否则职业点会被闲置，
        # 回复里出现“职业点 70/260”这种明显没按预算分配的结果。
        signature = [
            skill_id
            for skill_id in ordered
            if skill_id in occupation_skills and skill_id not in custom_ids
        ][:signature_limit]
        if len(signature) < signature_limit:
            signature += [
                skill_id
                for skill_id in ordered
                if skill_id not in LOCKED_SKILLS
                and skill_id not in custom_ids
                and skill_id not in signature
            ][: signature_limit - len(signature)]
        occupation_ordered = [
            skill_id for skill_id in signature if skill_id in occupation_skills
        ]

        occupation_budget = int(budget["occupation_points"])
        # 信用评级不自动分配：它是可选的职业资源，不计入 2-3 项签名技能。
        self._add_skill_points(
            skills,
            bases,
            occupation_ordered,
            int(occupation_budget * 0.85),
            cap=80,
        )

        personal_budget = max(0, int(budget["personal_points"]) - custom_spent)
        # 兴趣点优先投到非职业技能，避免出现“职业点 204/190”的展示歧义；
        # 若兴趣点还有剩余，再允许补到职业技能（CoC 规则允许）。
        personal_ordered = list(signature)
        self._add_skill_points(
            skills,
            bases,
            personal_ordered,
            int(personal_budget * 0.9),
            cap=80,
        )

        def current_spending() -> dict[str, Any]:
            return skill_spending(
                skills,
                bases=bases,
                occupation_skills=budget["occupation_skills"],
            )

        def trim(kind: str, limit: int) -> None:
            """按预算类别回收超出的点数，避免职业点/兴趣点互相挤占。"""
            spent_key = f"{kind}_spent"
            while True:
                spending = current_spending()
                if spending[spent_key] <= limit:
                    return
                candidates = [
                    skill_id
                    for skill_id, value in skills.items()
                    if int(value) > int(bases.get(skill_id, 0))
                    and (
                        (kind == "occupation")
                        == (skill_id in budget["occupation_skills"])
                    )
                ]
                if not candidates:
                    return
                skill_id = max(
                    candidates,
                    key=lambda item: skills[item] - int(bases.get(item, 0)),
                )
                skills[skill_id] -= 1

        # CoC 中职业点只能用于职业技能、兴趣点可用于任意技能；
        # 分别回收超支，保证回复里的“已用/剩余”不会出现负数。
        trim("occupation", int(budget["occupation_points"]))
        trim("interest", int(budget["personal_points"]))
        # 再兜底一次总花费（两类点数之和）。
        total_budget = int(budget["occupation_points"]) + int(budget["personal_points"])
        overflow = current_spending()["total_spent"] - total_budget
        while overflow > 0:
            candidates = [
                skill_id
                for skill_id, value in skills.items()
                if value > int(bases.get(skill_id, 0))
            ]
            if not candidates:
                break
            skill_id = max(
                candidates,
                key=lambda item: skills[item] - int(bases.get(item, 0)),
            )
            skills[skill_id] -= 1
            overflow -= 1
        sheet["skills"] = skills
        sheet["skill_labels"] = labels
        return sheet

    def _coc_skill_prompt(self) -> str:
        return (
            "CoC 7e 技能预算：职业点按职业公式，兴趣点=INT×2；"
            "信用评级按职业区间；创建阶段不能提升克苏鲁神话；技能上限 99。"
            "标准技能与基础值由服务端按预算自动分配，不需要你完整输出。"
            "只有玩家要求目录外技能时，才在 skills 里新增 "
            "`custom_<短英文/拼音>`，并在 skill_labels 写中文名。"
        )

    def _skill_points_text(
        self, sheet: dict[str, Any], requirements: dict[str, Any]
    ) -> str:
        characteristics = dict(sheet.get("characteristics") or {})
        budget = skill_budget(characteristics, str(sheet.get("occupation") or ""))
        spending = skill_spending(
            sheet.get("skills") or {},
            bases=budget["bases"],
            occupation_skills=budget["occupation_skills"],
        )
        total = int(budget["occupation_points"]) + int(budget["personal_points"])
        labels = dict(sheet.get("skill_labels") or {})
        custom = [
            f"{labels.get(skill_id, skill_id)} {value}"
            for skill_id, value in (sheet.get("skills") or {}).items()
            if skill_id not in COC_SKILL_IDS and int(value or 0) > 0
        ]
        text = (
            f"技能点：职业点 {spending['occupation_spent']}/"
            f"{budget['occupation_points']}，兴趣点 "
            f"{spending['interest_spent']}/{budget['personal_points']}，"
            f"总计 {spending['total_spent']}/{total}。"
        )
        if custom:
            text += " 自定义技能：" + "、".join(custom) + "。"
        return text

    def _apply_custom_skill_request(
        self, sheet: dict[str, Any], text: str
    ) -> dict[str, Any]:
        """从“添加自定义技能：X”这类指令中解析并写入自定义技能。"""
        patterns = (
            r"自定义技能[：: ]*[「“\"]?(?:叫|名为)?"
            r"([\u4e00-\u9fa5A-Za-z0-9·]{2,12})",
            r"(?:添加|新增|加)(?:一个|个)?技能[：: ]*[「“\"]?"
            r"(?:叫|名为)?([\u4e00-\u9fa5A-Za-z0-9·]{2,12})",
        )
        label = ""
        for pattern in patterns:
            match = re.search(pattern, text or "")
            if match:
                label = match.group(1).strip()
                break
        if not label:
            return sheet
        if label in set(COC_SKILL_LABELS.values()):
            return sheet
        labels = dict(sheet.get("skill_labels") or {})
        if label in labels.values():
            return sheet
        slug = re.sub(r"[^a-z0-9]+", "_", label.lower()).strip("_")
        if not slug:
            slug = hashlib.sha1(label.encode("utf-8")).hexdigest()[:8]
        skill_id = f"custom_{slug}"[:64]
        skills = dict(sheet.get("skills") or {})
        # 新创建技能默认值为 1；重复创建不覆盖已有投入。
        skills.setdefault(skill_id, 1)
        labels[skill_id] = label
        sheet["skills"] = skills
        sheet["skill_labels"] = labels
        removed = [
            str(item)
            for item in (sheet.get("removed_skills") or [])
            if str(item) != skill_id
        ]
        sheet["removed_skills"] = removed
        return sheet

    def _suggest_secret(
        self, sheet: dict[str, Any], text: str, slot: str = "coc"
    ) -> None:
        if str(sheet.get("secret_line") or "").strip():
            return
        template = self.templates.match(text) if slot == "coc" else None
        sheet["secret_line"] = (
            str(template.get("secret_line") or "")
            if template
            else "我隐瞒了一段与这件事有关的过去。"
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
        if requirements.get("skill_points") and sheet.get("skills"):
            budget = skill_budget(
                sheet.get("characteristics") or {},
                str(sheet.get("occupation") or ""),
            )
            spending = skill_spending(
                sheet.get("skills") or {},
                bases=budget["bases"],
                occupation_skills=budget["occupation_skills"],
            )
            total = int(budget["occupation_points"]) + int(budget["personal_points"])
            if spending["total_spent"] > total:
                warnings.append(f"技能点超出 {spending['total_spent'] - total} 点")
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
            # 职业留给 _fill_basic_fields 按用户描述推断，不能在这里提前写死“调查员”。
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

    @staticmethod
    def _slim_messages(messages: list[dict[str, str]]) -> list[dict[str, str]]:
        """限制多轮历史长度与单条长度，避免 A2A 会话越长越慢。"""
        limit = max(1, int(settings.llm_character_history_messages))
        max_chars = max(80, int(settings.llm_character_history_chars))
        slim = messages[-limit:]
        return [
            {
                "role": str(message.get("role") or "user"),
                "content": str(message.get("content") or "")[:max_chars],
            }
            for message in slim
        ]

    @staticmethod
    def _compact_sheet(sheet: dict[str, Any]) -> dict[str, Any]:
        """只发送模型需要改的字段；标准技能由服务端重算。"""
        return {key: sheet[key] for key in _CHARACTER_SHEET_KEYS if key in sheet}

    @staticmethod
    def _normalize_skill_map(value: Any) -> dict[str, int]:
        """把模型偶发返回的列表/嵌套技能结构统一为 {技能名: 数值}。"""
        result: dict[str, int] = {}
        if isinstance(value, dict):
            for key, item in value.items():
                name = str(key or "").strip()
                if not name:
                    continue
                raw = item
                if isinstance(item, dict):
                    raw = item.get(
                        "value",
                        item.get("target", item.get("score", item.get("level", 50))),
                    )
                try:
                    result[name] = int(raw)
                except (TypeError, ValueError):
                    continue
            return result
        if isinstance(value, list):
            for item in value:
                if isinstance(item, dict):
                    name = (
                        item.get("name")
                        or item.get("skill")
                        or item.get("id")
                        or item.get("label")
                        or ""
                    )
                    raw = item.get(
                        "value",
                        item.get("target", item.get("score", item.get("level", 50))),
                    )
                elif isinstance(item, str):
                    name = item
                    raw = 50
                else:
                    continue
                name = str(name or "").strip()
                if not name:
                    continue
                try:
                    result[name] = int(raw)
                except (TypeError, ValueError):
                    result[name] = 50
        return result

    @staticmethod
    def _normalize_skill_labels(value: Any) -> dict[str, str]:
        if isinstance(value, dict):
            return {
                str(key): str(label)
                for key, label in value.items()
                if str(key or "").strip()
            }
        result: dict[str, str] = {}
        if isinstance(value, list):
            for item in value:
                if isinstance(item, dict):
                    key = str(
                        item.get("id")
                        or item.get("skill_id")
                        or item.get("name")
                        or item.get("label")
                        or ""
                    ).strip()
                    label = str(
                        item.get("label") or item.get("name") or key
                    ).strip()
                elif isinstance(item, str):
                    key = item.strip()
                    label = key
                else:
                    continue
                if key:
                    result[key] = label or key
        return result

    @classmethod
    def _merge_sheet(
        cls, base: dict[str, Any], patch: dict[str, Any]
    ) -> dict[str, Any]:
        """递归合并模型返回的增量字段，避免缺字段时把默认卡清空。"""
        merged = copy.deepcopy(base)
        for key, value in patch.items():
            if key == "skills":
                normalized = cls._normalize_skill_map(value)
                if isinstance(merged.get(key), dict):
                    merged[key].update(normalized)
                else:
                    merged[key] = normalized
                continue
            if key == "skill_labels":
                normalized = cls._normalize_skill_labels(value)
                if isinstance(merged.get(key), dict):
                    merged[key].update(normalized)
                else:
                    merged[key] = normalized
                continue
            if isinstance(value, dict) and isinstance(merged.get(key), dict):
                merged[key] = cls._merge_sheet(merged[key], value)
            else:
                merged[key] = copy.deepcopy(value)
        return merged

    @staticmethod
    def _prompt_requirements(requirements: dict[str, Any] | None) -> dict[str, Any]:
        """只给模型规则/预算，不注入完整技能与职业目录。"""
        if not requirements:
            return {}
        skill = requirements.get("skill_points") or {}
        return {
            "source": requirements.get("source"),
            "attribute_path": requirements.get("attribute_path"),
            "minimums": requirements.get("minimums"),
            "maximums": requirements.get("maximums"),
            "points_total": requirements.get("points_total"),
            "points_semantics": requirements.get("points_semantics"),
            "skill_points": {
                "occupation_label": skill.get("occupation_label"),
                "formula": skill.get("formula"),
                "occupation_points": skill.get("occupation_points"),
                "personal_points": skill.get("personal_points"),
            },
            "notes": requirements.get("notes"),
        }

    def _build_system_prompt(
        self,
        slot: str,
        default_sheet: dict[str, Any],
        form_data: dict[str, Any],
        requirements: dict[str, Any] | None = None,
    ) -> str:
        requirement_text = ""
        if requirements:
            compact = self._prompt_requirements(requirements)
            requirement_text = (
                "\n本局硬性要求："
                f"{json.dumps(compact, ensure_ascii=False)}\n"
                "属性不得低于 minimums；points_total 是高于 minimums 的可追加点数。"
                "请直接给属性/技能/背景建议，不要让玩家从零逐项分配。"
            )
        story_text = ""
        story_context = (
            form_data.get("story_context")
            if isinstance(form_data, dict)
            else None
        )
        if isinstance(story_context, dict):
            compact_story = {
                key: story_context.get(key)
                for key in (
                    "title",
                    "premise",
                    "protagonist",
                    "npcs",
                    "recommended_roles",
                    "existing_characters",
                    "for_ai_player",
                )
                if story_context.get(key)
            }
            story_text = (
                "\n本局故事角色资料（来自故事生成，仅用于推荐贴合故事的角色与填写角色卡；"
                "不要泄露 gm_truth、隐藏真相或未公开的 NPC 秘密）："
                f"{json.dumps(compact_story, ensure_ascii=False)}\n"
                "玩家进入房间创建角色时，如尚未指定角色或询问推荐，先结合这些故事角色信息"
                "给出 1–3 个相应的角色方向（职业/身份、与故事的联系、玩法定位），"
                "再把玩家选定的方向写入 sheet；可以同时给出一份推荐角色初稿。"
                "不同角色之间不能重复：姓名必须与 existing_characters 中的角色不同，"
                "也不要复用已有角色的身份/背景概念；为 AI 玩家创建时必须返回完整角色卡。"
            )
        existing_names = self._existing_character_names(form_data)
        if existing_names and "existing_characters" not in story_text:
            story_text += (
                "\n房间内已有角色（新角色姓名与身份不得重复）："
                f"{json.dumps(existing_names, ensure_ascii=False)}"
            )
        return (
            "你是跑团角色创建助手。只用中文，只输出 JSON："
            '{"reply": "给玩家的回复", "sheet": {角色卡增量}, '
            '"warnings": ["需要提醒玩家的问题"], "ready": true/false}。\n'
            f"当前模式：{slot}；规则：{form_data['ruleset']['name']} "
            f"{form_data['ruleset']['version']}。\n"
            "按规则引导玩家补全角色，不编造规则外字段；信息足够时 ready=true。"
            "默认直接给出 name、age/occupation、background、secret_line 与属性/技能建议，"
            "只问 1–2 个真正缺失的关键信息，不要逐项询问八项属性。"
            "用户明确给出职业时，occupation 必须直接使用该职业，"
            "不要改写成“调查员”等默认职业。"
            "多轮修改设定时，以最后一条用户消息为当前角色设定，"
            "早期消息只作补充，不要沿用旧职业或旧暗线。"
            "用户没有给姓名时，直接使用常见现代外国全名，不要先问姓名；"
            "性别不确定时留空，不要追问。"
            "secret_line（暗线）只用于你和该玩家及主持人之间，不要公开。"
            f"{self._coc_skill_prompt() if slot == 'coc' else ''}\n"
            "sheet 只返回需要修改的字段；标准技能不要整表重复输出。\n"
            f"{requirement_text}\n"
            f"{story_text}\n"
            f"角色卡骨架：{json.dumps(self._compact_sheet(default_sheet), ensure_ascii=False)}\n"
            "可编辑顶层字段：name, gender, occupation, age, characteristics, "
            "background, key_connections, important_person, meaningful_place, "
            "precious_item, secret_line, skills（仅自定义技能）, skill_labels。"
            "key_connections/important_person/meaningful_place/precious_item 是剧情钩子，"
            "只在玩家提供或自然需要时填写，不要编造。"
        )

    def _build_deepseek_request(
        self,
        slot: str,
        messages: list[dict[str, str]],
        default_sheet: dict[str, Any],
        form_data: dict[str, Any],
        requirements: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any], str, list[dict[str, str]]]:
        """构造角色 Agent 请求；同步与流式共用同一份 prompt 与参数。"""
        system = self._build_system_prompt(slot, default_sheet, form_data, requirements)
        slim_messages = self._slim_messages(messages)
        payload = {
            "model": settings.character_agent_model or settings.deepseek_model,
            "temperature": 0.5,
            "max_tokens": settings.llm_character_max_tokens,
            "messages": [{"role": "system", "content": system}, *slim_messages],
            **reasoning_effort_param(),
        }
        return payload, system, slim_messages

    @staticmethod
    def _deepseek_headers() -> dict[str, str]:
        return {
            "Authorization": f"Bearer {settings.deepseek_api_key}",
            "Content-Type": "application/json",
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
        payload, system, slim_messages = self._build_deepseek_request(
            slot, messages, default_sheet, form_data, requirements
        )
        with httpx.Client(timeout=settings.llm_timeout_seconds) as client:
            response = client.post(
                f"{settings.deepseek_base_url.rstrip('/')}/chat/completions",
                json=payload,
                headers=self._deepseek_headers(),
            )
            response.raise_for_status()
            data = response.json()
        text = data["choices"][0]["message"]["content"]
        ctx = {
            "slot": slot,
            "messages": messages,
            "sheet": sheet,
            "default_sheet": default_sheet,
            "form_data": form_data,
            "requirements": requirements,
            "system": system,
            "slim_messages": slim_messages,
        }
        return self._postprocess_model_output(text, data.get("usage"), ctx)

    def _iter_model_stream(self, ctx: dict[str, Any]) -> Iterator[dict[str, Any]]:
        """逐块读取 OpenAI 兼容流；产出 ``{"text": ...}`` 与 ``{"usage": ...}``。"""
        payload, system, slim_messages = self._build_deepseek_request(
            ctx["slot"],
            ctx["messages"],
            ctx["default_sheet"],
            ctx["form_data"],
            ctx["requirements"],
        )
        ctx["system"] = system
        ctx["slim_messages"] = slim_messages
        payload["stream"] = True
        payload["stream_options"] = {"include_usage": True}
        with httpx.Client(timeout=settings.llm_timeout_seconds) as client:
            with client.stream(
                "POST",
                f"{settings.deepseek_base_url.rstrip('/')}/chat/completions",
                json=payload,
                headers=self._deepseek_headers(),
            ) as response:
                if response.status_code >= 400:
                    detail = response.read().decode("utf-8", "replace")[:300]
                    raise RuntimeError(
                        f"LLM 流式请求失败：{response.status_code} {detail}"
                    )
                # 解析逻辑保持纯函数，便于单测覆盖 reasoning_content 与 usage。
                yield from iter_openai_deltas(response.iter_lines())

    def _postprocess_model_output(
        self,
        text: str,
        usage: dict[str, Any] | None,
        ctx: dict[str, Any],
    ) -> dict[str, Any]:
        """把模型输出统一成最终结果；同步与流式走同一条后处理链。"""
        slot = ctx["slot"]
        messages = ctx["messages"]
        sheet = ctx["sheet"]
        form_data = ctx["form_data"]
        requirements = ctx["requirements"]
        parsed = _extract_json(text)
        reply = str(parsed.get("reply", "")).strip() or "继续告诉我你的想法。"
        # 明确换职业时先丢掉旧背景/暗线，再合并模型的新增量。
        sheet = self._reset_concept_fields(sheet, messages)
        candidate = parsed.get("sheet")
        if not isinstance(candidate, dict):
            # 兼容模型直接返回扁平角色字段（忘记包在 sheet 里）的情况：
            # 只取角色卡已知字段，避免把 reply/warnings 等混进角色卡。
            flat_keys = set(_CHARACTER_SHEET_KEYS) | {
                "skills",
                "skill_labels",
                "removed_skills",
                "inventory",
                "derived",
                "combat",
                "mythos",
                "equipment",
                "spells",
                "saves",
                "currency",
                "attacks",
            }
            flat = {
                key: value for key, value in parsed.items() if key in flat_keys
            }
            if flat:
                candidate = flat
        if isinstance(candidate, dict):
            # 允许模型只返回增量字段；缺省字段沿用默认卡，避免卡片被清空。
            sheet = self._merge_sheet(sheet, candidate)
        warnings = [
            str(item).strip()
            for item in parsed.get("warnings") or []
            if str(item).strip()
        ]
        sheet = self._fill_basic_fields(sheet, slot, messages)
        points = None
        fitted = False
        if requirements:
            sheet = self._enforce_room_minimums(sheet, requirements)
            sheet, fitted = self._fit_room_points(sheet, requirements)
            if fitted:
                warnings.insert(0, "属性点原方案超支，已自动压到预算内。")
            points = self.character_service.attribute_points(sheet, requirements)
            # 让 AI 回复也带上点数账本，玩家不用只盯着左侧表单猜。
            reply += (
                f"\n属性点：已用 {points['spent']}/{points['total']}，"
                f"剩余 {points['remaining']}（在最低值之上，不要求全部用完）。"
            )
        if slot == "coc":
            sheet = self._suggest_skills(
                sheet, requirements, self._latest_user_text(messages)
            )
            if sheet.get("skills"):
                reply += "\n" + self._skill_points_text(sheet, requirements)
        if requirements:
            warnings.extend(self._room_warnings(sheet, requirements, points))
        result = self._result(
            reply,
            sheet,
            bool(parsed.get("ready", False)),
            form_data,
            warnings=warnings,
            points=points,
            requirements=requirements,
        )
        system = str(ctx.get("system") or "")
        slim_messages = ctx.get("slim_messages") or []
        if usage:
            result["usage"] = usage
        else:
            # 部分兼容实现不回传 usage：用同一套估算口径补齐，避免 trace 缺数。
            prompt_tokens = estimate_tokens(system) + estimate_tokens(
                json.dumps(slim_messages, ensure_ascii=False)
            )
            completion_tokens = estimate_tokens(text)
            result["usage"] = {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": prompt_tokens + completion_tokens,
                "estimated": True,
            }
        result["meta"] = {
            "prompt_sections": {
                "system": estimate_tokens(system),
                "messages": estimate_tokens(
                    json.dumps(slim_messages, ensure_ascii=False)
                ),
            },
            "max_tokens": settings.llm_character_max_tokens,
        }
        result["_trace"] = {
            "source": "model",
            "model": settings.character_agent_model or settings.deepseek_model,
            "raw_output": parsed,
            "fallback_fields": [],
        }
        return result
