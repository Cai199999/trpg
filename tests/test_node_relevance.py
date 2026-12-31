from app.application.game_service import GameService
from app.rulesets.coc7e.ruleset import CoC7eRuleSet


def _relevant(service, node, results):
    return service._node_check_relevant(node, results, ruleset=CoC7eRuleSet())


def _result(kind: str, skill: str, intent: str = "") -> dict:
    result = {"kind": kind, "skill": skill, "state": "success"}
    if intent:
        result["intent"] = intent
    return {"tool": "coc_check", "ok": True, "result": result}


def _node(*, combat: bool = False, links: list | None = None) -> dict:
    return {
        "id": "kn_03",
        "combat": combat,
        "links": links if links is not None else [{"to": "kn_04"}],
        "recommended_capabilities": [
            {"any_of": [{"skill": "fighting_brawl", "gte": 45}]}
        ],
    }


def test_combat_node_accepts_physical_characteristic() -> None:
    service = GameService()

    assert _relevant(service,         _node(combat=True), [_result("characteristic", "str")]
    )
    assert _relevant(service,         _node(combat=True), [_result("characteristic", "dex")]
    )
    assert not _relevant(service,         _node(combat=True), [_result("characteristic", "app")]
    )


def test_final_node_accepts_characteristic() -> None:
    service = GameService()

    assert _relevant(service,         _node(links=[]), [_result("characteristic", "str")]
    )
    assert _relevant(service, _node(links=[]), [_result("skill", "listen")])


def test_intent_maps_characteristic_to_skill_family() -> None:
    service = GameService()

    assert _relevant(service,         _node(), [_result("characteristic", "app", intent="fight")]
    )
    assert not _relevant(service,         _node(), [_result("characteristic", "app", intent="social")]
    )
