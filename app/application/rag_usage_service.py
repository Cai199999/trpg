"""RAG 使用判定：确定性关键词/短语匹配 + 语义相似度判定。

判定两级：
1. 词面级（确定性）：去掉玩家行动已有 n-gram，要求至少两个新 bigram 且共享一个
   trigram，说明检索项的具体短语被叙事复用；
2. 语义级（可选）：对词面未命中的检索项，用 embedding 余弦相似度判断叙事是否
   在语义上重述了该证据（默认阈值 0.60，可通过配置调整）；
   mock/未配置 embedding/调用失败时只跳过语义级，不阻断主流程。
"""

from __future__ import annotations

import copy
import math
import threading
import time
from collections import OrderedDict
from typing import Any, Callable

import httpx

from app.application.llm_usage_service import record_llm_usage
from app.config import settings

Embedder = Callable[[list[str]], list[list[float]]]

_EMBED_CACHE: "OrderedDict[str, list[float]]" = OrderedDict()
_CACHE_LOCK = threading.Lock()
_CACHE_MAX = 512


def _ngrams(text: str, size: int) -> set[str]:
    chars = [char for char in str(text or "").lower() if char.isalnum()]
    return {
        "".join(chars[index : index + size]) for index in range(len(chars) - size + 1)
    }


def lexical_used_indices(
    items: list[dict[str, Any]], narrative: str, action: str
) -> set[int]:
    """原有确定性关键词/短语级判定（保持与历史指标口径一致）。"""
    narrative_bi = _ngrams(narrative, 2)
    if not narrative_bi:
        return set()
    narrative_tri = _ngrams(narrative, 3)
    action_bi = _ngrams(action, 2)
    action_tri = _ngrams(action, 3)
    matched: set[int] = set()
    for index, item in enumerate(items):
        text = str(item.get("text") or "")
        bi = _ngrams(text, 2) - action_bi
        tri = _ngrams(text, 3) - action_tri
        if len(bi & narrative_bi) >= 2 and (tri & narrative_tri):
            matched.add(index)
    return matched


def _cosine(left: list[float], right: list[float]) -> float:
    if not left or not right or len(left) != len(right):
        return 0.0
    dot = sum(a * b for a, b in zip(left, right))
    norm_left = math.sqrt(sum(a * a for a in left))
    norm_right = math.sqrt(sum(b * b for b in right))
    if not norm_left or not norm_right:
        return 0.0
    return dot / (norm_left * norm_right)


def default_embedder(texts: list[str]) -> list[list[float]]:
    """按配置调用 OpenAI 兼容 embeddings 接口；带进程内 LRU 缓存。"""
    from app.config import settings as current_settings

    base_url = str(current_settings.embedding_api_url or "").rstrip("/")
    model = str(
        current_settings.rag_usage_semantic_model
        or current_settings.embedding_model
        or ""
    )
    if not base_url or not model:
        raise RuntimeError("未配置 embedding_api_url / embedding_model")
    missing: list[str] = []
    result: dict[str, list[float]] = {}
    with _CACHE_LOCK:
        for text in texts:
            cached = _EMBED_CACHE.get(text)
            if cached is not None:
                _EMBED_CACHE.move_to_end(text)
                result[text] = cached
            elif text not in missing:
                missing.append(text)
    if missing:
        endpoint = (
            base_url if base_url.endswith("/embeddings") else f"{base_url}/embeddings"
        )
        headers = {"Content-Type": "application/json"}
        api_key = str(current_settings.embedding_api_key or "")
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        started = time.perf_counter()
        with httpx.Client(
            timeout=float(current_settings.rag_usage_semantic_timeout_seconds or 8.0)
        ) as client:
            response = client.post(
                endpoint,
                json={"model": model, "input": missing},
                headers=headers,
            )
            response.raise_for_status()
            data = response.json()
        record_llm_usage(
            purpose="embedding_rag_usage",
            provider="embedding",
            model=model,
            usage=data.get("usage"),
            latency_ms=(time.perf_counter() - started) * 1000,
            metadata={"inputs": len(missing)},
        )
        rows = data.get("data")
        if not isinstance(rows, list):
            raise ValueError("embedding 响应缺少 data")
        ordered = sorted(rows, key=lambda item: int(item.get("index", 0)))
        vectors = []
        for row in ordered:
            vector = row.get("embedding")
            if not isinstance(vector, list) or not vector:
                raise ValueError("embedding 响应缺少向量")
            vectors.append([float(value) for value in vector])
        if len(vectors) != len(missing):
            raise ValueError("embedding 返回数量与输入不一致")
        with _CACHE_LOCK:
            for text, vector in zip(missing, vectors):
                _EMBED_CACHE[text] = vector
                result[text] = vector
                _EMBED_CACHE.move_to_end(text)
            while len(_EMBED_CACHE) > _CACHE_MAX:
                _EMBED_CACHE.popitem(last=False)
    return [result[text] for text in texts]


class RagUsageService:
    def __init__(
        self,
        *,
        embedder: Embedder | None = None,
        threshold: float | None = None,
    ) -> None:
        self.embedder = embedder
        self.threshold = float(
            threshold
            if threshold is not None
            else settings.rag_usage_semantic_threshold
        )

    def _resolve_embedder(self) -> tuple[Embedder | None, str]:
        if self.embedder is not None:
            return self.embedder, "ok"
        if not bool(settings.rag_usage_semantic_enabled):
            return None, "disabled"
        if settings.llm_provider == "mock":
            # 确定性测试不走外部网络；语义判定由注入 embedder 的用例覆盖。
            return None, "skipped_mock"
        if not (
            str(settings.embedding_api_url or "").strip()
            and str(
                settings.rag_usage_semantic_model or settings.embedding_model or ""
            ).strip()
        ):
            return None, "unconfigured"
        return default_embedder, "ok"

    def evaluate(
        self,
        items: list[dict[str, Any]],
        narrative: str,
        action: str,
        *,
        defer_semantic: bool = False,
    ) -> dict[str, Any]:
        items = [item for item in (items or []) if isinstance(item, dict)]
        lexical = lexical_used_indices(items, narrative, action)
        semantic_indices: dict[int, float] = {}
        embedder, semantic_status = self._resolve_embedder()
        semantic_error = ""
        pending = [
            index
            for index, item in enumerate(items)
            if index not in lexical
            and len(str(item.get("text") or "").strip()) >= 4
        ]
        semantic_pending = False
        semantic_pending_count = 0
        if defer_semantic:
            if embedder is not None and pending and narrative.strip():
                semantic_pending = True
                semantic_pending_count = len(pending)
                semantic_status = "pending"
        elif embedder is not None and narrative.strip() and pending:
            texts = [narrative.strip()] + [
                str(items[index].get("text") or "").strip() for index in pending
            ]
            try:
                vectors = embedder(texts)
                if not isinstance(vectors, list) or len(vectors) != len(texts):
                    raise ValueError("embedding 返回数量与输入不一致")
                narrative_vector = vectors[0]
                for index, vector in zip(pending, vectors[1:]):
                    score = _cosine(narrative_vector, vector)
                    if score >= self.threshold:
                        semantic_indices[index] = round(score, 3)
            except Exception as exc:  # noqa: BLE001 - 语义判定失败不阻断主流程
                semantic_status = "failed"
                semantic_error = str(exc)[:200]
        used_items: list[dict[str, Any]] = []
        methods: list[dict[str, Any]] = []
        for index, item in enumerate(items):
            if index in lexical:
                used_items.append(copy.deepcopy(item))
                methods.append(
                    {
                        "seq": item.get("seq"),
                        "match_type": "lexical",
                        "score": None,
                    }
                )
            elif index in semantic_indices:
                used_items.append(copy.deepcopy(item))
                methods.append(
                    {
                        "seq": item.get("seq"),
                        "match_type": "semantic",
                        "score": semantic_indices[index],
                    }
                )
        return {
            "used": used_items,
            "lexical_count": len(lexical),
            "semantic_count": len(semantic_indices),
            "used_count": len(used_items),
            "match_types": methods,
            "semantic_status": semantic_status,
            "semantic_pending": semantic_pending,
            "semantic_pending_count": semantic_pending_count,
            "semantic_threshold": self.threshold,
            "semantic_error": semantic_error,
        }


def evaluate_rag_usage(
    items: list[dict[str, Any]],
    narrative: str,
    action: str,
    *,
    embedder: Embedder | None = None,
    threshold: float | None = None,
    defer_semantic: bool = False,
) -> dict[str, Any]:
    return RagUsageService(embedder=embedder, threshold=threshold).evaluate(
        items, narrative, action, defer_semantic=defer_semantic
    )
