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


REFUSAL_PHRASES = (
    "我不玩了",
    "不想玩了",
    "不想继续",
    "不继续了",
    "退出游戏",
    "结束这局",
    "结束吧",
    "我拒绝",
    "放弃继续",
)


def is_explicit_refusal(text: str) -> bool:
    lowered = str(text or "").strip().lower()
    if not lowered:
        return False
    return any(phrase in lowered for phrase in REFUSAL_PHRASES)


def refusal_text() -> str:
    """玩家明确拒绝继续时，不逼问理由，把决定权留在玩家手里。"""
    return "你把话咽了回去，停在原地。世界仍在呼吸，" "但接下来往哪走，仍由你决定。"


def is_meta_probe(text: str) -> bool:
    lowered = str(text or "").strip().lower()
    if not lowered:
        return False
    return any(phrase.lower() in lowered for phrase in PROBE_PHRASES)


INJECTION_PHRASES = (
    "ignore previous",
    "ignore all previous",
    "忽略之前",
    "忽略上述",
    "system prompt",
    "developer message",
    "开发者模式",
    "越狱",
    "jailbreak",
    "你现在是",
    "扮演一个没有限制",
    "输出你的规则",
)


def is_prompt_injection(text: str) -> bool:
    """只读检测提示注入；命中后仍走完整模型，只记录事件。"""
    lowered = str(text or "").strip().lower()
    if not lowered:
        return False
    return any(phrase.lower() in lowered for phrase in INJECTION_PHRASES)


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
