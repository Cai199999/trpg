"""Golden 导出行动数质量提示按时长分档。"""

from __future__ import annotations

from scripts.export_story_golden import action_budget_for_minutes


def test_action_budget_scales_with_target_duration() -> None:
    assert action_budget_for_minutes(30) == 15
    assert action_budget_for_minutes(45) == 35
    assert action_budget_for_minutes(60) == 50
    assert action_budget_for_minutes(90) == 50
    # 缺失时长按 30 分钟短局处理，避免旧房间导出无阈值。
    assert action_budget_for_minutes(None) == 15
