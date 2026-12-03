from types import SimpleNamespace

from app.application.check_service import CheckService
from app.domain.rulesets.dice import DiceRng
from app.domain.rulesets.models import CheckRequest
from app.infrastructure.content.loader import ContentPackLoader
from app.rulesets.coc7e.ruleset import CoC7eRuleSet, normalize_character
from app.rulesets.custom_d100.common import clone_default_character
from app.rulesets.custom_d100.v1 import CustomD100V1
from app.rulesets.custom_d100.v2 import CustomD100V2


def _coc_reporter() -> dict:
    return ContentPackLoader().get("core_coc7e", "1.0.0").pregen("reporter").sheet


def test_build_request_maps_tool_args() -> None:
    service = CheckService(CustomD100V1(), seed=7)
    request = service.build_request(
        {
            "kind": "attack",
            "attack": "shortsword",
            "dc": 13,
            "advantage": "advantage",
            "damage": "1d6",
        }
    )

    assert request.kind == "attack"
    assert request.target_key == "shortsword"
    assert request.dc == 13
    assert request.advantage == "advantage"
    assert request.extra["damage"] == "1d6"


def test_pack_mechanics_are_injected_into_request() -> None:
    pack = SimpleNamespace(mechanics={"difficulty_tiers": {"hard": 0.5}})
    service = CheckService(CustomD100V2(), pack, seed=7)

    request = service.build_request(
        {"kind": "skill", "skill": "athletics", "difficulty": "hard"}
    )
    outcome = service.resolve(
        clone_default_character(),
        {"kind": "skill", "skill": "athletics", "difficulty": "hard"},
    )

    assert request.extra["mechanics"] == pack.mechanics
    assert outcome.result.target == 48


def test_resolve_applies_sanity_effect() -> None:
    service = CheckService(CoC7eRuleSet(), seed=7)
    character = normalize_character(_coc_reporter())
    character["derived"]["san"] = 30
    character["derived"]["max_san"] = 99

    outcome = service.resolve(
        character,
        {"kind": "sanity", "success_loss": 0, "failure_loss": 5},
    )

    assert outcome.result.success is False
    assert outcome.effect_result is not None
    assert outcome.effect_result.actor["derived"]["san"] == 25
    assert outcome.to_payload()["effects"] == [
        {"field": "san", "before": 30, "after": 25}
    ]


def test_v1_failure_detail_explains_why_52_vs_42_fails() -> None:
    actor = {
        "name": "测试",
        "hp": 10,
        "max_hp": 10,
        "sanity": 10,
        "max_sanity": 10,
        "attributes": {},
        "skills": {"test_skill": 42},
        "inventory": [],
    }
    result = CustomD100V1().resolve_check(
        CheckRequest(kind="skill", target_key="test_skill", dc=50),
        actor,
        DiceRng(99),  # 该 seed 下 d100 掷出 52
    )

    assert result.rolls == (52,)
    assert result.target == 42
    assert result.success is False
    assert "52 > 目标 42" in result.detail
    assert "失败" in result.detail
    assert "≤" not in result.detail
