import pytest

from app.application.ruleset_registry import RuleSetRegistry
from app.domain.errors import GameError
from app.domain.rulesets.models import RuleSetDescriptor


class _FakeEngine:
    def __init__(self, descriptor: RuleSetDescriptor) -> None:
        self.descriptor = descriptor


def _descriptor(
    ruleset_id: str = "custom_d100",
    version: str = "1.0",
    engine_key: str = "custom_d100_v1",
) -> RuleSetDescriptor:
    return RuleSetDescriptor(
        id=ruleset_id,
        name="测试规则",
        version=version,
        engine_key=engine_key,
        family="custom",
        character_schema_version="1.0",
    )


def test_register_and_resolve() -> None:
    registry = RuleSetRegistry()
    engine = _FakeEngine(_descriptor())
    registry.register(engine)

    assert registry.resolve("custom_d100", "1.0") is engine
    assert registry.has("custom_d100", "1.0")


def test_alias_resolves_legacy_room() -> None:
    registry = RuleSetRegistry()
    engine = _FakeEngine(_descriptor())
    registry.register(engine)
    registry.register_alias("d100_core", "0.1.0", "custom_d100_v1")

    assert registry.resolve("d100_core", "0.1.0") is engine


def test_duplicate_engine_is_rejected() -> None:
    registry = RuleSetRegistry()
    registry.register(_FakeEngine(_descriptor()))

    with pytest.raises(GameError) as exc:
        registry.register(_FakeEngine(_descriptor()))
    assert exc.value.code == "RULESET_DUPLICATE"


def test_unknown_ruleset_is_rejected() -> None:
    registry = RuleSetRegistry()

    with pytest.raises(GameError) as exc:
        registry.resolve("nope", "9.9")
    assert exc.value.code == "RULESET_NOT_FOUND"
