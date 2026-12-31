"""按模式/规则系统统一主持人称呼：CoC=KP，DnD=DM，自定义=GM。"""

from __future__ import annotations

from typing import Any

RULESET_MASTER_LABELS: dict[str, str] = {
    "coc7e": "KP",
    "dnd5e_srd": "DM",
    "custom_d100": "GM",
    "d100_core": "GM",
}
MODE_MASTER_LABELS: dict[str, str] = {
    "coc": "KP",
    "dnd": "DM",
    "custom": "GM",
}


def master_label_for_ruleset(ruleset_id: str | None) -> str:
    from app.domain.ruleset_profiles import profile_for_ruleset

    return profile_for_ruleset(ruleset_id).host_label


def master_label_for_slot(slot: str | None) -> str:
    return MODE_MASTER_LABELS.get(str(slot or "").strip(), "GM")


def master_label_for_room(room: Any) -> str:
    return master_label_for_ruleset(getattr(room, "ruleset_id", ""))
