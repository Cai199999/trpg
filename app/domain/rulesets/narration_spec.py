"""叙事状态断言的规则集声明（资源字段别名与硬矛盾声明）。

通用 Narrator 校验器只负责匹配与比较；资源叫 hp/san/冷静值等、以及是否存在
“永久疯狂”这类断言，均由规则集通过 `narration_validation_spec` 声明。
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class NarrationResourceSpec:
    key: str
    aliases: tuple[str, ...]
    paths: tuple[tuple[str, ...], ...]


@dataclass(frozen=True)
class NarrationClaimSpec:
    code: str
    type: str
    patterns: tuple[str, ...]
    field_key: str
    detail_template: str


@dataclass(frozen=True)
class NarrationValidationSpec:
    resources: tuple[NarrationResourceSpec, ...] = ()
    claims: tuple[NarrationClaimSpec, ...] = ()
    death_field: str = "hp"
    death_detail: str = "叙事声称死亡，但 {field}={value}"


DEFAULT_NARRATION_SPEC = NarrationValidationSpec(
    resources=(
        NarrationResourceSpec(
            key="hp",
            aliases=("hp", "生命", "生命值"),
            paths=(("derived", "hp"), ("hp",)),
        ),
    ),
    claims=(),
    death_field="hp",
)


def _resource(key: str, aliases: tuple[str, ...], paths: tuple[tuple[str, ...], ...]) -> NarrationResourceSpec:
    return NarrationResourceSpec(key=key, aliases=aliases, paths=paths)


COC_NARRATION_SPEC = NarrationValidationSpec(
    resources=(
        _resource("hp", ("hp", "生命", "生命值"), (("derived", "hp"), ("hp",))),
        _resource("mp", ("mp",), (("derived", "mp"), ("mp",))),
        _resource(
            "san",
            ("san", "sanity", "理智"),
            (("derived", "san"), ("sanity",), ("san",)),
        ),
        _resource("luck", ("幸运", "luck"), (("luck",),)),
    ),
    claims=(
        NarrationClaimSpec(
            code="state.insanity_mismatch",
            type="permanent_madness",
            patterns=(
                r"你(?:已经)?(?:彻底疯了|陷入永久疯狂|永久疯狂)",
            ),
            field_key="san",
            detail_template="叙事声称永久疯狂，但 SAN={value}",
        ),
    ),
)

DND_NARRATION_SPEC = NarrationValidationSpec(
    resources=(
        _resource("hp", ("hp", "生命", "生命值"), (("derived", "hp"), ("hp",))),
        _resource(
            "temp_hp",
            ("临时生命", "临时生命值", "temp_hp"),
            (("derived", "temp_hp"), ("temp_hp",)),
        ),
    ),
    claims=(),
)

CUSTOM_NARRATION_SPEC = NarrationValidationSpec(
    resources=(
        _resource("hp", ("hp", "生命", "生命值"), (("derived", "hp"), ("hp",))),
        _resource("sanity", ("san", "理智", "sanity"), (("sanity",), ("derived", "san"), ("san",))),
    ),
    claims=(
        NarrationClaimSpec(
            code="state.insanity_mismatch",
            type="permanent_madness",
            patterns=(
                r"你(?:已经)?(?:彻底疯了|陷入永久疯狂|永久疯狂)",
            ),
            field_key="sanity",
            detail_template="叙事声称永久疯狂，但 理智={value}",
        ),
    ),
)
