"""规则目录用例：给前端/建房流程提供规则、版本与许可信息。"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.domain.errors import GameError
from app.infrastructure.db.repositories.catalog import CatalogRepository
from app.infrastructure.db.session import db_session


class CatalogService:
    def __init__(self, repo: CatalogRepository | None = None) -> None:
        self.repo = repo or CatalogRepository()

    def list_rulesets(self) -> list[dict[str, Any]]:
        with db_session() as session:
            result = []
            for ruleset in self.repo.list_rulesets(session):
                versions = self.repo.list_versions(session, ruleset.id)
                result.append(
                    {
                        "id": ruleset.id,
                        "name": ruleset.name,
                        "family": ruleset.family,
                        "status": ruleset.status,
                        "description": ruleset.description,
                        "versions": [
                            self._version_dict(version) for version in versions
                        ],
                    }
                )
            return result

    def get_version(self, ruleset_id: str, version: str) -> dict[str, Any]:
        with db_session() as session:
            record = self.repo.get_version(session, ruleset_id, version)
            if record is None:
                raise GameError(
                    "RULESET_VERSION_NOT_SUPPORTED",
                    f"规则版本不存在：{ruleset_id}@{version}",
                    404,
                )
            return self._version_dict(record)

    def get_default_version(self, ruleset_id: str) -> dict[str, Any]:
        with db_session() as session:
            record = self.repo.get_default_version(session, ruleset_id)
            if record is None:
                raise GameError(
                    "RULESET_NOT_FOUND",
                    f"规则系统没有默认版本：{ruleset_id}",
                    404,
                )
            return self._version_dict(record)

    def resolve_pin(
        self, session: Session, ruleset_id: str, version: str | None
    ) -> dict[str, Any]:
        """供建房/角色校验使用：版本为空时取默认版本。"""
        if version:
            record = self.repo.get_version(session, ruleset_id, version)
        else:
            record = self.repo.get_default_version(session, ruleset_id)
        if record is None:
            raise GameError(
                "RULESET_VERSION_NOT_SUPPORTED",
                f"规则版本不存在：{ruleset_id}@{version or '(default)'}",
                404,
            )
        return self._version_dict(record)

    def _version_dict(self, version) -> dict[str, Any]:
        return {
            "ruleset_id": version.ruleset_id,
            "version": version.version,
            "engine_key": version.engine_key,
            "character_schema_version": version.character_schema_version,
            "status": version.status,
            "is_default": version.is_default,
            "capabilities": list(version.capabilities_json or []),
            "license": dict(version.license_json or {}),
        }
