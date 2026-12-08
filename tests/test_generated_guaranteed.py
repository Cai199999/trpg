import copy

import pytest

from app.application.story_generator_service import StoryGeneratorService
from app.application.story_service import StoryService
from app.domain.story_graph import select_ending

CASES = [
    ("coc7e", "1.0", "1.0"),
    ("dnd5e_srd", "5.1", "5.1"),
    ("custom_d100", "0.1.0", "0.1"),
]


@pytest.mark.parametrize("ruleset_id,version,schema_version", CASES)
def test_generated_story_has_guaranteed_ending(
    ruleset_id: str, version: str, schema_version: str
) -> None:
    sheet = StoryGeneratorService().generate(
        ruleset_id=ruleset_id,
        ruleset_version=version,
        character_schema_version=schema_version,
        tags=[],
        difficulty="standard",
        duration_min=30,
        seed=7,
    )
    guaranteed = [ending for ending in sheet["endings"] if ending.get("guaranteed")]
    assert guaranteed

    fallback_sheet = copy.deepcopy(sheet)
    for ending in fallback_sheet["endings"]:
        ending["condition"] = "flag:never_happens"
        ending["keywords"] = []
        ending["default"] = False
    selected = select_ending(fallback_sheet, {}, "auto", "不存在")
    assert selected is not None
    assert selected.get("guaranteed") is True


def test_instantiate_preserves_guaranteed_ending() -> None:
    sheet = StoryGeneratorService().generate(
        ruleset_id="custom_d100",
        ruleset_version="0.1.0",
        character_schema_version="0.1",
        tags=[],
        difficulty="standard",
        duration_min=30,
        seed=7,
    )
    instance = StoryService().instantiate(sheet, seed=7)
    assert any(ending.get("guaranteed") for ending in instance["endings"])


def test_generate_puts_player_adventure_before_tags() -> None:
    sheet = StoryGeneratorService().generate(
        ruleset_id="coc7e",
        ruleset_version="1.0",
        character_schema_version="1.0",
        tags=["灯塔", "海雾"],
        difficulty="standard",
        duration_min=30,
        seed=7,
        adventure="我想在雨夜的灯塔里寻找失踪的守塔人",
    )
    assert "玩家的冒险设想：我想在雨夜的灯塔里寻找失踪的守塔人" in sheet["premise"]
    assert "在此前提下" in sheet["premise"]


def test_generated_story_nodes_declare_pacing_pressure() -> None:
    sheet = StoryGeneratorService().generate(
        ruleset_id="coc7e",
        ruleset_version="1.0",
        character_schema_version="1.0",
        tags=["灯塔", "海雾"],
        difficulty="standard",
        duration_min=30,
        seed=7,
    )
    pressures = {node.get("pressure") for node in sheet["key_nodes"]}
    assert {"low", "normal", "high"} <= pressures
