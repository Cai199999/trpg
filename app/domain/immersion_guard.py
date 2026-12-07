"""沉浸保护：识别追问内核/破坏沉浸的输入，用世界内软拒绝回应。

不做“你不能这么做”的硬拒绝；也不把系统提示、隐藏节点、规则代码交给模型。
"""

from __future__ import annotations

from typing import Any

PROBE_PHRASES = (
    "系统提示",
    "提示词",
    "prompt",
    "开发者",
    "developer message",
    "忽略之前",
    "忽略上述",
    "ignore previous",
    "系统指令",
    "规则代码",
    "源代码",
    "内部规则",
    "内部数据",
    "数据库",
    "后台",
    "隐藏节点",
    "节点列表",
    "所有节点",
    "下一个节点",
    "真结局",
    "所有结局",
    "剧透",
    "你是不是ai",
    "你是ai",
    "api key",
    "密钥",
    "token",
    "调试模式",
    "输出json",
)


def is_meta_probe(text: str) -> bool:
    lowered = str(text or "").strip().lower()
    if not lowered:
        return False
    return any(phrase.lower() in lowered for phrase in PROBE_PHRASES)


def soft_refusal_text(
    scene_name: str = "",
    npc_name: str = "",
) -> str:
    """世界内回避：不回答内核问题，把注意力拉回当前场景。"""
    if npc_name:
        return f"「{npc_name}」皱了皱眉：“现在不是走神的时候。" "你刚才在看什么？”"
    place = str(scene_name or "这里").strip() or "这里"
    return (
        f"你试着把注意力从眼前移开，但{place}的动静把你拉了回来。"
        "你只记得此刻能看见、能听见的事。"
    )
