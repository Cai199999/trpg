"""P4-1：真人 KP 的 AI 辅助（真实模型顾问路径、失败标注与知识边界）。"""

from __future__ import annotations

from sqlalchemy import select

from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.infrastructure.db.models import Event, Profile, Room
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session
from app.infrastructure.llm.base import LLMResult


class CapturingAssistLLM:
    def __init__(self, reply: str = "建议一：让 NPC 主动提供半条线索。", error: str = ""):
        self.reply = reply
        self.error = error
        self.contexts: list[dict] = []

    def respond(self, context: dict) -> LLMResult:
        self.contexts.append(context)
        if self.error:
            raise RuntimeError(self.error)
        return LLMResult(
            narration=self.reply,
            usage={"prompt_tokens": 120, "completion_tokens": 40, "total_tokens": 160},
        )


def _second_profile() -> int:
    with db_session() as session:
        user = GameRepository().get_or_create_demo_user(session)
        profile = session.scalar(
            select(Profile).where(Profile.user_id == user.id, Profile.slot == "kp_test2")
        )
        if profile is None:
            profile = Profile(
                user_id=user.id,
                slot="kp_test2",
                family="coc",
                display_name="玩家二",
                preferences_json={},
                status="active",
            )
            session.add(profile)
            session.flush()
        return profile.id


def _kp_room() -> tuple[int, int, int]:
    profiles = {
        item["slot"]: item for item in ProfileService().ensure_profiles()
    }
    gm = profiles["coc"]
    pr_id = _second_profile()
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=gm["id"],
            ruleset_id="coc7e",
            content_pack_id="core_coc7e",
            module_id="the_sleepless_castle",
            character={"source": "pregen", "id": "william_harper"},
            dm_mode=True,
            visibility="public",
        )
    )
    RoomService().join_room(
        room_id,
        pr_id,
        {"source": "pregen", "id": "ada_morrow"},
    )
    service = GameService()
    brief = service.story_chat(room_id, gm["id"], [])["brief"]
    service.publish_gm_room(room_id, gm["id"], brief)
    RoomService().set_room_character(
        room_id, pr_id, {"source": "pregen", "id": "ada_morrow"}
    )
    with db_session() as session:
        member = GameRepository().get_member_by_profile(session, room_id, pr_id)
        member_id = member.id
    service.decide_member_character(
        room_id,
        gm["id"],
        member_id,
        approve=True,
    )
    RoomService().set_ready(room_id, pr_id, True)
    service.start(room_id, profile_id=gm["id"])
    return room_id, gm["id"], pr_id


def test_gm_assist_uses_llm_context_and_records_source(monkeypatch) -> None:
    from app.config import settings

    monkeypatch.setattr(settings, "gm_assist_llm_enabled", True)
    monkeypatch.setattr(settings, "llm_provider", "openai_compatible")
    room_id, gm_id, _ = _kp_room()
    fake = CapturingAssistLLM(reply="建议一：让管家先给出半条线索。\n建议二：提醒玩家潮水时间。")
    service = GameService(llm=fake)
    messages = [
        {"role": "assistant", "content": "我可以帮你梳理当前节点、后续节点、NPC 动机和暗线。"},
        {"role": "user", "content": "玩家接下来该查什么？"},
    ]
    result = service.gm_assist(room_id, gm_id, messages)
    assert result["source"] == "llm_kp_assist"
    assert result["reply"].startswith("建议一")
    assert len(fake.contexts) == 1
    context = fake.contexts[0]
    assert context["phase"] == "gm_assist"
    assert context["room"]["ruleset_id"] == "coc7e"
    assert context["world"]["current_node"]["title"]
    assert context["world"]["npcs"]
    assert context["gm_assist"]["question"] == "玩家接下来该查什么？"
    assert context["gm_assist"]["basis"]
    assert len(context["gm_assist"]["history"]) >= 1
    assert "system_prompt" in context["ruleset"]
    with db_session() as session:
        events = list(
            session.scalars(
                select(Event).where(
                    Event.room_id == room_id, Event.type == "gm.assist"
                )
            ).all()
        )
    assert events
    payload = dict(events[-1].payload_json or {})
    assert payload["from"] == "llm_kp_assist"
    assert payload["usage"]["total_tokens"] == 160
    assert events[-1].channel == "dm"


def test_gm_assist_llm_failure_labels_rule_summary_fallback(monkeypatch) -> None:
    from app.config import settings

    monkeypatch.setattr(settings, "gm_assist_llm_enabled", True)
    monkeypatch.setattr(settings, "llm_provider", "openai_compatible")
    room_id, gm_id, _ = _kp_room()
    fake = CapturingAssistLLM(error="quota exceeded")
    service = GameService(llm=fake)
    result = service.gm_assist(
        room_id, gm_id, [{"role": "user", "content": "下一个节点？"}]
    )
    assert result["source"] == "story_assist_fallback"
    assert "AI 辅助模型暂不可用" in result["reply"]
    assert "当前节点" in result["reply"]
    with db_session() as session:
        event = session.scalar(
            select(Event)
            .where(Event.room_id == room_id, Event.type == "gm.assist")
            .order_by(Event.seq.desc())
            .limit(1)
        )
    payload = dict(event.payload_json or {})
    assert payload["from"] == "story_assist_fallback"
    assert "quota" in payload["llm_error"]


def test_gm_assist_prompt_and_token_budget(monkeypatch) -> None:
    from app.config import settings
    from app.infrastructure.llm.openai_compat import (
        OpenAICompatibleClient,
        _phase_max_tokens,
        build_system_prompt,
    )

    prompt = build_system_prompt(
        {"phase": "gm_assist", "ruleset": {"id": "coc7e"}}
    )
    assert "真人 KP 的 AI 辅助阶段" in prompt
    assert "只输出 JSON" in prompt
    assert _phase_max_tokens("gm_assist") == settings.gm_assist_max_tokens
    monkeypatch.setattr(settings, "gm_assist_model", "assist-model")
    client = OpenAICompatibleClient()
    assert client._model_for_phase("gm_assist") == "assist-model"


def test_coc_labels_use_kp_across_messages_prompts_and_forms() -> None:
    from app.application.character_service import CharacterService
    from app.domain.mode_labels import (
        master_label_for_ruleset,
        master_label_for_slot,
    )
    from app.infrastructure.llm.openai_compat import build_system_prompt

    assert master_label_for_ruleset("coc7e") == "KP"
    assert master_label_for_ruleset("dnd5e_srd") == "DM"
    assert master_label_for_ruleset("custom_d100") == "GM"
    assert master_label_for_slot("coc") == "KP"
    coc_prompt = build_system_prompt(
        {"phase": "narrate", "ruleset": {"id": "coc7e"}, "module": {}, "world": {}}
    )
    assert "KP" in coc_prompt
    assert "GM" not in coc_prompt
    assert "DM" not in coc_prompt

    profile = next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "coc"
    )
    form = CharacterService().get_form(profile["id"])
    secret_field = next(
        field
        for section in form["form"]["sections"]
        for field in section["fields"]
        if field["id"] == "secret_line"
    )
    assert "KP" in secret_field["label"]
    assert "GM" not in secret_field["label"]

    room_id, gm_id, player_id = _kp_room()
    service = GameService()
    view = service.get_session(room_id, profile_id=player_id)
    roles = {message.role for message in view.messages}
    assert "KP" in roles
    assert "GM" not in roles
