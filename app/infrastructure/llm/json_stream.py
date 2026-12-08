"""流式 JSON 文本的增量提取工具。

模型流式返回时通常先吐出 ``{"reply": "……``，此时整段 JSON 还没有闭合，
不能直接 ``json.loads``。本模块只做一件事：从尚未闭合的 JSON 文本里，
尽量取出某个字符串字段“已经确定”的前缀，供 SSE 逐字推送给前端。

设计约束：

- 只解析字符串值，不尝试补全对象结构；
- 转义序列必须完整才输出，避免把 ``\\`` 或半个 ``\\uXXXX`` 推给前端；
- 代理对（emoji 等）必须高位与低位同时到达，避免产生非法 UTF-8；
- 提取是幂等的：对同一段累积文本重复调用，返回值只会变长。
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Iterator
from typing import Any

_SIMPLE_ESCAPES = {
    '"': '"',
    "\\": "\\",
    "/": "/",
    "b": "\b",
    "f": "\f",
    "n": "\n",
    "r": "\r",
    "t": "\t",
}

_HEX4 = re.compile(r"[0-9a-fA-F]{4}")


def _decode_escape(text: str, index: int) -> tuple[str, int] | None:
    """解码 ``text[index] == '\\'`` 开始的转义序列。

    返回 ``(解码后的字符, 消耗的字符数)``；若转义尚未完整（流式分片刚好
    切在中间），返回 ``None``，调用方应停止输出并等待下一个分片。
    """
    if index + 1 >= len(text):
        return None
    marker = text[index + 1]
    if marker in _SIMPLE_ESCAPES:
        return _SIMPLE_ESCAPES[marker], 2
    if marker != "u":
        # 容忍模型偶发的无效转义：保留字符本身，避免整段回复停止输出。
        return marker, 2
    if index + 6 > len(text):
        return None
    hex_text = text[index + 2 : index + 6]
    if not _HEX4.fullmatch(hex_text):
        return None
    code = int(hex_text, 16)
    if 0xD800 <= code <= 0xDBFF:
        # 高代理项：必须等 ``\uXXXX`` 低位代理项一起到达。
        if index + 12 > len(text):
            return None
        low_text = text[index + 6 : index + 12]
        if not low_text.startswith("\\u") or not _HEX4.fullmatch(low_text[2:]):
            return None
        low = int(low_text[2:], 16)
        if not 0xDC00 <= low <= 0xDFFF:
            return None
        codepoint = 0x10000 + ((code - 0xD800) << 10) + (low - 0xDC00)
        return chr(codepoint), 12
    if 0xDC00 <= code <= 0xDFFF:
        # 孤立的低位代理项无法编码为 UTF-8，直接忽略。
        return None
    return chr(code), 6


def partial_string(text: str, key: str) -> str:
    """返回 ``text`` 中 ``key`` 对应 JSON 字符串值当前可确定的前缀。

    ``text`` 可以是任意长度的流式累积文本。字段尚未出现、或字符串尚未
    开始时返回空串；字符串未闭合时返回已经能安全解码的部分。
    """
    pattern = re.compile(r'"' + re.escape(key) + r'"\s*:\s*"')
    match = pattern.search(text)
    if not match:
        return ""
    index = match.end()
    output: list[str] = []
    while index < len(text):
        char = text[index]
        if char == '"':
            break
        if char == "\\":
            decoded = _decode_escape(text, index)
            if decoded is None:
                break
            value, consumed = decoded
            output.append(value)
            index += consumed
            continue
        output.append(char)
        index += 1
    return "".join(output)


def iter_openai_deltas(lines: Iterable[str]) -> Iterator[dict[str, Any]]:
    """解析 OpenAI 兼容的 SSE 行，产出统一增量事件。

    - ``{"reasoning": True}``：模型在输出思维链（v4 推理模型）；
    - ``{"text": "..."}``：可见正文增量；
    - ``{"usage": {...}}``：流末尾的 token 用量（需 include_usage）。

    思维链内容本身不向上层透出，只标记“正在推理”，避免泄漏与污染正文。
    """
    for line in lines:
        line = line.strip()
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if not data:
            continue
        if data == "[DONE]":
            break
        try:
            chunk = json.loads(data)
        except json.JSONDecodeError:
            continue
        if chunk.get("usage"):
            yield {"usage": chunk["usage"]}
        for choice in chunk.get("choices") or []:
            delta = choice.get("delta") or {}
            if delta.get("reasoning_content"):
                yield {"reasoning": True}
            text = delta.get("content")
            if text:
                yield {"text": text}
