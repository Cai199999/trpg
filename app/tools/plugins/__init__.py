"""通用工具处理器插件注册表。

通用插件（不依赖特定规则系统）以 Mixin 挂载到 `ToolRegistry`；
规则集专属处理器放在 `app/rulesets/<ruleset>/`，由组合根动态绑定。
"""

from __future__ import annotations

from app.tools.plugins.branching import BranchingToolPlugin
from app.tools.plugins.items import ItemClueToolPlugin
from app.tools.plugins.world import WorldToolPlugin

PLUGIN_MIXINS = (
    ItemClueToolPlugin,
    BranchingToolPlugin,
    WorldToolPlugin,
)
PLUGIN_IDS = tuple(
    str(getattr(plugin, "plugin_id", plugin.__name__))
    for plugin in PLUGIN_MIXINS
)


def tool_plugin_summary() -> list[dict[str, object]]:
    from app.rulesets.rule_plugins import rule_tool_plugin_summaries

    generic = [
        {
            "plugin_id": str(getattr(plugin, "plugin_id", plugin.__name__)),
            "handler_keys": list(getattr(plugin, "handler_keys", ())),
            "handler_methods": list(getattr(plugin, "handler_methods", ())),
        }
        for plugin in PLUGIN_MIXINS
    ]
    return generic + rule_tool_plugin_summaries()
