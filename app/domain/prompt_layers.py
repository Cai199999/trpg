"""Prompt 分层：统一冲突优先级与 RTCO 模板。

只放通用提示契约，不写死具体故事；各阶段/Prompt 模板按需引用，避免规则稀释。
"""

from __future__ import annotations

CONFLICT_PRIORITY = (
    ("已发生事件/已写正文事实", "最高优先级，任何阶段不得改写"),
    ("世界硬约束", "世界事实/时间线/物理规则"),
    ("项目边界锁定", "安全、内容评级、不可覆写约束"),
    ("当前场景蓝图/目标", "当前节点目标、scene_goal"),
    ("角色当前状态与知识边界", "信任、已有线索、不能知道的信息"),
    ("弧线/序列规划", "角色弧光、伏笔与事件图"),
    ("写作设置", "时长/节奏/压力"),
    ("文风偏好", "风格与口吻校准"),
)


def render_conflict_priority() -> str:
    lines = ["【冲突优先级（冲突时从上到下）】"]
    for index, (label, note) in enumerate(CONFLICT_PRIORITY, start=1):
        lines.append(f"{index}. {label}：{note}")
    return "\n".join(lines)


def render_rtco(*, role: str, task: str, context: str, output: str) -> str:
    parts = [str(role or "").strip()]
    if str(task or "").strip():
        parts.append("【任务】" + str(task).strip())
    if str(context or "").strip():
        parts.append("【上下文】" + str(context).strip())
    if str(output or "").strip():
        parts.append("【输出】" + str(output).strip())
    return "\n".join(part for part in parts if part)
