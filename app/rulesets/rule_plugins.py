"""规则集专属工具处理器插件注册表（组合根，不在通用内核中写规则集名词）。

规则实现放在对应 `app/rulesets/<ruleset>/` 包内；ToolRegistry 在初始化时按本表
动态绑定方法，使通用内核只保留“工具调用/权限/事件/状态”协议。
"""

from __future__ import annotations

from typing import Any

from app.rulesets.coc7e.combat_tools import CocCombatToolPlugin
from app.rulesets.coc7e.npc_tools import CocNpcToolPlugin
from app.rulesets.coc7e.tool_hooks import CocToolHooksPlugin

RULE_TOOL_PLUGIN_MIXINS = (
    CocCombatToolPlugin,
    CocNpcToolPlugin,
    CocToolHooksPlugin,
)
RULE_TOOL_PLUGINS_BY_RULESET: dict[str, tuple[type, ...]] = {
    "coc7e": RULE_TOOL_PLUGIN_MIXINS,
}


def rule_tool_plugin_summaries() -> list[dict[str, object]]:
    return [
        {
            "plugin_id": str(getattr(plugin, "plugin_id", plugin.__name__)),
            "handler_keys": list(getattr(plugin, "handler_keys", ())),
            "handler_methods": list(getattr(plugin, "handler_methods", ())),
        }
        for plugin in RULE_TOOL_PLUGIN_MIXINS
    ]


def bind_rule_tool_plugins(registry: Any) -> None:
    """把规则插件方法绑定到 ToolRegistry 实例；方法仍以规则集包为归属。"""
    for plugin in RULE_TOOL_PLUGIN_MIXINS:
        for name, raw in vars(plugin).items():
            if name.startswith("__"):
                continue
            if isinstance(raw, staticmethod):
                setattr(registry, name, raw.__func__)
            elif isinstance(raw, classmethod):
                setattr(registry, name, raw.__get__(None, type(registry)))
            elif callable(raw):
                setattr(registry, name, raw.__get__(registry, type(registry)))
