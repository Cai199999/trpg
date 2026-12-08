"""粗粒度玩家意图标签（跨规则集通用）。

只作为软提示与统计口径；不参与路由、检定或拒绝判定。
"""

from __future__ import annotations

INTENT_LABELS = (
    "combat",
    "investigate",
    "social",
    "move",
    "skill",
    "item",
    "rest",
    "unclassified",
)

UNCLASSIFIED_LABEL = "unclassified"
