"""规则目录查询。"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.infrastructure.db.models import RuleSet, RuleSetVersion


class CatalogRepository:
    def list_rulesets(self, session: Session) -> list[RuleSet]:
        return list(
            session.scalars(select(RuleSet).order_by(RuleSet.family, RuleSet.id)).all()
        )

    def list_versions(self, session: Session, ruleset_id: str) -> list[RuleSetVersion]:
        return list(
            session.scalars(
                select(RuleSetVersion)
                .where(RuleSetVersion.ruleset_id == ruleset_id)
                .order_by(RuleSetVersion.id)
            ).all()
        )

    def get_version(
        self, session: Session, ruleset_id: str, version: str
    ) -> RuleSetVersion | None:
        return session.scalar(
            select(RuleSetVersion).where(
                RuleSetVersion.ruleset_id == ruleset_id,
                RuleSetVersion.version == version,
            )
        )

    def get_default_version(
        self, session: Session, ruleset_id: str
    ) -> RuleSetVersion | None:
        return session.scalar(
            select(RuleSetVersion)
            .where(
                RuleSetVersion.ruleset_id == ruleset_id,
                RuleSetVersion.is_default.is_(True),
            )
            .order_by(RuleSetVersion.id)
        )
