"""三个相似游戏的 Agent 配置。

共享同一套 GameService / ToolRegistry，但每个模式有显式的：
- prompt 背景
- 规则与内容包
- 调试开关
- 由规则引擎动态提供的工具目录

这样可以把 CoC / DnD / 自定义当成三个可独立检查、独立回归的 Agent。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.application.mode_config import (
    AGENT_BACKGROUNDS,
    MODE_BY_RULESET,
    MODE_CONFIG,
)
from app.config import settings
from app.domain.content import ContentPack
from app.domain.errors import GameError
from app.domain.rulesets.base import RuleSet
from app.infrastructure.db.models import Profile, Room


@dataclass(frozen=True)
class ModeAgentConfig:
    mode: str
    label: str
    ruleset_id: str
    content_pack_hint: str
    prompt_background: str
    debug_enabled: bool = True
    graveyard: bool = False
    default_tags: tuple[str, ...] = ()

    def describe(
        self,
        ruleset: RuleSet | None = None,
        pack: ContentPack | None = None,
    ) -> dict[str, Any]:
        """返回可 JSON 化的 Agent 配置；tool_catalog 来自当前规则引擎。"""
        tools: list[dict[str, str]] = []
        if ruleset is not None:
            for spec in ruleset.tool_specs(pack=pack):
                tools.append(
                    {
                        "name": spec.name,
                        "description": spec.description,
                    }
                )
        return {
            "mode": self.mode,
            "label": self.label,
            "ruleset_id": self.ruleset_id,
            "content_pack_hint": self.content_pack_hint,
            "prompt_background": self.prompt_background,
            "debug_enabled": self.debug_enabled,
            "graveyard": self.graveyard,
            "default_tags": list(self.default_tags),
            "tool_catalog": tools,
        }


def _build_config(mode: str) -> ModeAgentConfig:
    raw = MODE_CONFIG[mode]
    return ModeAgentConfig(
        mode=mode,
        label=str(raw.get("label") or mode),
        ruleset_id=str(raw["ruleset_id"]),
        content_pack_hint=str(raw.get("content_pack_hint") or ""),
        prompt_background=AGENT_BACKGROUNDS.get(mode, ""),
        debug_enabled=bool(settings.agent_debug_enabled),
        graveyard=bool(raw.get("graveyard", False)),
        default_tags=tuple(str(item) for item in raw.get("tags", [])),
    )


MODE_AGENT_CONFIGS: dict[str, ModeAgentConfig] = {
    mode: _build_config(mode) for mode in MODE_CONFIG
}


def ruleset_modes() -> dict[str, list[str]]:
    """规则 id -> 模式列表；供 worker / trace 过滤复用。"""
    mapping: dict[str, list[str]] = {}
    for ruleset_id, mode in MODE_BY_RULESET.items():
        mapping.setdefault(mode, []).append(ruleset_id)
    return mapping


def agent_config_for_mode(mode: str | None) -> ModeAgentConfig:
    return MODE_AGENT_CONFIGS.get(mode or "", MODE_AGENT_CONFIGS["custom"])


def agent_config_for_ruleset(ruleset_id: str | None) -> ModeAgentConfig:
    return agent_config_for_mode(MODE_BY_RULESET.get(ruleset_id or ""))


def agent_config_for_room(room: Room) -> ModeAgentConfig:
    return agent_config_for_ruleset(room.ruleset_id)


def deployment_mode() -> str | None:
    """当前进程服务的单一游戏模式；空字符串表示单进程全模式开发。"""
    mode = (settings.app_mode or "").strip().lower()
    if not mode:
        return None
    if mode not in MODE_AGENT_CONFIGS:
        raise GameError(
            "APP_MODE_INVALID",
            f"APP_MODE 必须是 coc/dnd/custom：{settings.app_mode}",
            500,
        )
    return mode


def ensure_profile_mode(
    profile: Profile,
    ruleset_id: str | None = None,
) -> None:
    """硬校验：档案 slot 与房间规则一致，且不能越过独立部署边界。"""
    mode = deployment_mode()
    if mode and profile.slot != mode:
        raise GameError(
            "PROFILE_MODE_MISMATCH",
            f"当前部署只服务 {mode}，不能使用 {profile.slot} 档案",
            409,
        )
    expected = MODE_BY_RULESET.get(ruleset_id or "")
    if mode and expected and expected != mode:
        raise GameError(
            "MODE_DEPLOYMENT_MISMATCH",
            f"当前部署只服务 {mode}，不能创建/加入 {expected} 房间",
            409,
        )
    if expected and profile.slot in MODE_AGENT_CONFIGS and profile.slot != expected:
        raise GameError(
            "PROFILE_MODE_MISMATCH",
            f"{profile.slot} 档案不能用于 {expected} 房间",
            409,
        )
