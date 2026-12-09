from app.application.game_service import GameService
from app.domain.narration_pacing import ENDING_INSTRUCTION
from app.infrastructure.db.session import db_session
from app.infrastructure.llm.openai_compat import SYSTEM_PROMPT, build_system_prompt


def test_system_prompt_uses_ruleset_tool_catalog() -> None:
    prompt = build_system_prompt(
        {
            "ruleset": {
                "system_prompt": "RULESET_FRAGMENT",
                "tool_catalog": [
                    {
                        "name": "check_skill",
                        "description": "d100 check",
                        "parameters": {"type": "object"},
                    }
                ],
            }
        }
    )

    assert "RULESET_FRAGMENT" in prompt
    assert "check_skill" in prompt
    assert "dnd_attack" not in prompt


def test_system_prompt_injects_mode_background_and_safety() -> None:
    prompt = build_system_prompt(
        {
            "ruleset": {
                "agent_background": "英雄奇幻冒险，不要默认写成悬疑",
                "tool_catalog": [],
            }
        }
    )

    assert "英雄奇幻冒险" in prompt
    assert "必须是虚构" in SYSTEM_PROMPT
    assert "不得提供现实伤害" in SYSTEM_PROMPT


def test_ending_phase_uses_closing_instruction_without_question_pressure() -> None:
    prompt = build_system_prompt(
        {
            "phase": "ending",
            "ending": {"summary": "你们把名字还给了钟。", "epilogue": "雨停了。"},
            "scene_pressure": "high",
            "ruleset": {"tool_catalog": []},
        }
    )
    assert ENDING_INSTRUCTION in prompt
    assert "你们把名字还给了钟" in prompt
    assert "场景压力：高" not in prompt


def test_context_contains_ruleset_and_mock_script() -> None:
    service = GameService()
    created = service.create_session()

    with db_session() as db:
        room = service.repo.get_room(db, created.session_id)
        assert room is not None
        ruleset, pack = service._resolve_room_ruleset(db, room)
        context = service.context_service.build(
            db, room, "start", "", ruleset=ruleset, pack=pack
        )

    assert context["ruleset"]["id"] == "custom_d100"
    assert context["ruleset"]["tool_catalog"]
    assert context["module"]["id"] == "lighthouse_30"
    assert context["module"]["mock_script"]["stages"]
    assert context["context_meta"]["ruleset_id"] == "custom_d100"
