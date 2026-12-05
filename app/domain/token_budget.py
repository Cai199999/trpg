"""轻量 token 估算：不依赖具体模型分词器，用于 prompt 分段预算观测。

中文按约 1 token/字、非中文按约 4 字符/token 估算；
结果只用于定位“哪一段 prompt 最贵”，不作为计费或硬限制依据。
"""

from __future__ import annotations


def estimate_tokens(text: str) -> int:
    """启发式估算文本 token 数；空文本返回 0。"""
    if not text:
        return 0
    chinese = sum(1 for char in text if "一" <= char <= "鿿")
    other = len(text) - chinese
    return max(1, int(round(chinese + other / 4)))
