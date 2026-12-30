"""工具处理器插件注册表（P1-2）。

每个插件以 Mixin 形式挂载到 `ToolRegistry`，核心基础工具仍留在 registry；
后续新增工具域只需在同一目录新增插件并在 `PLUGIN_MIXINS` 注册。
"""

from __future__ import annotations

from app.tools.plugins.branching import BranchingToolPlugin
from app.tools.plugins.combat import CombatToolPlugin
from app.tools.plugins.items import ItemClueToolPlugin

PLUGIN_MIXINS = (
    CombatToolPlugin,
    ItemClueToolPlugin,
    BranchingToolPlugin,
)
PLUGIN_IDS = tuple(
    str(getattr(plugin, "plugin_id", plugin.__name__))
    for plugin in PLUGIN_MIXINS
)


def tool_plugin_summary() -> list[dict[str, object]]:
    return [
        {
            "plugin_id": str(getattr(plugin, "plugin_id", plugin.__name__)),
            "handler_keys": list(getattr(plugin, "handler_keys", ())),
            "handler_methods": list(getattr(plugin, "handler_methods", ())),
        }
        for plugin in PLUGIN_MIXINS
    ]
