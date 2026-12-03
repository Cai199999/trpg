"""规则引擎注册表。

- 代码引擎是行为真源；
- 房间只保存 ruleset_id + ruleset_version；
- 旧规则集可以通过别名映射到新引擎，保证旧局回放。

本模块不读内容包，也不访问数据库；目录同步由 catalog_service 负责。
"""

from __future__ import annotations

from app.domain.errors import GameError
from app.domain.rulesets.base import RuleSet
from app.domain.rulesets.models import RuleSetDescriptor


class RuleSetRegistry:
    def __init__(self) -> None:
        self._engines: dict[str, RuleSet] = {}
        self._by_version: dict[tuple[str, str], RuleSet] = {}
        self._aliases: dict[tuple[str, str], str] = {}

    def register(
        self,
        engine: RuleSet,
        *,
        ruleset_id: str | None = None,
        version: str | None = None,
    ) -> RuleSet:
        descriptor = engine.descriptor
        if descriptor.engine_key in self._engines:
            raise GameError(
                "RULESET_DUPLICATE",
                f"规则引擎重复注册：{descriptor.engine_key}",
                500,
            )
        key = (ruleset_id or descriptor.id, version or descriptor.version)
        if key in self._by_version:
            raise GameError(
                "RULESET_DUPLICATE",
                f"规则版本重复注册：{key[0]}@{key[1]}",
                500,
            )
        self._engines[descriptor.engine_key] = engine
        self._by_version[key] = engine
        return engine

    def register_alias(self, ruleset_id: str, version: str, engine_key: str) -> None:
        """把旧规则标识映射到已注册引擎，例如 d100_core@0.1.0。"""
        self._aliases[(ruleset_id, version)] = engine_key

    def resolve(self, ruleset_id: str, version: str) -> RuleSet:
        engine = self._by_version.get((ruleset_id, version))
        if engine is not None:
            return engine
        engine_key = self._aliases.get((ruleset_id, version))
        if engine_key and engine_key in self._engines:
            return self._engines[engine_key]
        raise GameError(
            "RULESET_NOT_FOUND",
            f"规则系统不存在或版本不受支持：{ruleset_id}@{version}",
            404,
        )

    def has(self, ruleset_id: str, version: str) -> bool:
        return (ruleset_id, version) in self._by_version or (
            ruleset_id,
            version,
        ) in self._aliases

    def descriptors(self) -> list[RuleSetDescriptor]:
        return [engine.descriptor for engine in self._engines.values()]

    def engine_by_key(self, engine_key: str) -> RuleSet:
        try:
            return self._engines[engine_key]
        except KeyError as exc:
            raise GameError(
                "RULESET_ENGINE_NOT_FOUND",
                f"规则引擎未注册：{engine_key}",
                500,
            ) from exc
