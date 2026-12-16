"""生成式故事的输入截断口径（单一来源）。

阶段 C 的输入会经过三条不同通道，长度上限必须区分并保持可解释：

- 房间持久化 ``adventure_prompt``：最多 1000 字，保留完整玩家意图；
- 草稿/分层 LLM 提示：最多 500 字，控制提示预算；
- 故事 premise 摘要：最多 300 字，避免把整段设想直接抄进故事梗概。

所有调用方统一引用这里的常量和 ``clip_adventure``，不要在流程里散落魔法数字。
"""

from __future__ import annotations

ADVENTURE_STORAGE_MAX_CHARS = 1000
ADVENTURE_LLM_PROMPT_MAX_CHARS = 500
ADVENTURE_PREMISE_MAX_CHARS = 300


def clip_adventure(value: object, *, limit: int) -> str:
    """统一裁剪玩家冒险设想：去首尾空白后按字符数截断。"""
    text = str(value or "").strip()
    if limit <= 0:
        return ""
    return text[:limit]
