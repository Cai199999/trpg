"""情节对话检索：回答“刚才/之前”指代，并为 GM 提供过去事件证据。

MVP 采用“中文 bigram 关键词 + 元数据过滤”，不引入 FTS/Kiwi/向量：
- 房间内事件量小，逐条打分足够快；
- 中文用 bigram 切分，避免 FTS 默认分词器无法切中文的问题；
- 只检索“情节对话”类型，节点/地图等内部事件不当作对话证据；
- 玩家视角强制过滤 DM 频道与 dm 可见性，避免秘密泄露。
"""

from __future__ import annotations

import re
from typing import Any, Protocol

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.config import settings
from app.infrastructure.db.models import Event, Room
from app.infrastructure.db.repository import GameRepository

# 指代触发词：命中后说明玩家在回指过去对话，需要优先回看事件日志。
REFERENCE_PHRASES = (
    "你刚才说",
    "刚刚说",
    "刚才说",
    "之前说",
    "你说过",
    "之前提",
    "刚才",
    "刚刚",
    "之前",
    "上次",
    "前面",
    "还记得",
    "记不记得",
)

# 只把情节对话层纳入检索，避免节点、地图等内部事件被当成“说过的话”。
DIALOGUE_EVENT_TYPES = (
    "action.declared",
    "narrative.completed",
    "check.resolved",
    "npc.response",
    "system.message",
)

# 分词前先剔除的指代、疑问和虚词短语；长短语放前面，避免被短词先拆掉。
_QUERY_STOP_PHRASES = (
    "你刚才说",
    "刚才说",
    "刚刚说",
    "之前说",
    "你说过",
    "之前提",
    "刚才",
    "刚刚",
    "之前",
    "上次",
    "前面",
    "还记得",
    "记不记得",
    "什么",
    "怎么",
    "如何",
    "为什么",
    "是不是",
    "有没有",
    "能不能",
    "我们",
    "你们",
    "他们",
    "你说",
    "我说",
    "他说",
    "这个",
    "那个",
    "这里",
    "那里",
    "现在",
    "然后",
    "还是",
    "就是",
    "可以",
    "应该",
    "一个",
    "的话",
    "吗",
    "呢",
    "吧",
    "啊",
)

# 无信息量的单字/双字词，避免“的了是在”拉高所有事件分数。
_STOP_TERMS = frozenset(
    {
        "的",
        "了",
        "是",
        "有",
        "和",
        "与",
        "在",
        "我",
        "你",
        "他",
        "她",
        "它",
        "们",
        "这",
        "那",
        "么",
        "着",
        "过",
        "就",
        "都",
        "也",
        "很",
        "会",
        "要",
        "把",
        "被",
        "对",
        "从",
        "到",
        "说",
        "看",
    }
)

# payload 中可能承载可检索文本的字段。
_TEXT_KEYS = (
    "text",
    "detail",
    "reply",
    "summary",
    "title",
    "ending",
    "description",
    "desc",
)

_CJK_RUN = re.compile(r"[一-鿿]+")
_ASCII_WORD = re.compile(r"[a-zA-Z0-9_]{2,}")


def _event_text(event: Event) -> str:
    """把事件 payload 中所有可读文本拼起来，作为检索与展示文本。"""
    payload = event.payload_json or {}
    parts = [
        str(payload[key])
        for key in _TEXT_KEYS
        if isinstance(payload.get(key), str) and payload[key]
    ]
    return " ".join(parts).strip()


def _event_role(event: Event) -> str:
    if event.type == "action.declared":
        return "玩家"
    if event.type == "narrative.completed":
        return "GM"
    if event.type == "check.resolved":
        return "系统"
    if event.type == "npc.response":
        return "NPC"
    return "系统"


def _tokenize(text: str) -> set[str]:
    """中文按 bigram、英文按单词切分；剔除指代与虚词，保留信息词。"""
    lowered = text.lower()
    terms: set[str] = set(_ASCII_WORD.findall(lowered))

    for run in _CJK_RUN.findall(lowered):
        cleaned = run
        # 先剔除“刚才/你说/什么”等短语，避免它们参与 bigram 打分。
        for phrase in _QUERY_STOP_PHRASES:
            cleaned = cleaned.replace(phrase, " ")
        for segment in cleaned.split():
            if len(segment) == 1:
                terms.add(segment)
            else:
                terms.update(
                    segment[index : index + 2] for index in range(len(segment) - 1)
                )

    return {term for term in terms if term not in _STOP_TERMS}


def _strip_reference(text: str) -> str:
    """去掉指代短语后剩下的查询正文，用于短语命中加分。"""
    cleaned = text.strip()
    for phrase in REFERENCE_PHRASES:
        cleaned = cleaned.replace(phrase, "")
    return cleaned.strip()


def _single_char_terms(text: str) -> set[str]:
    """单字兜底词项：只在 bigram 完全没命中时使用。

    中文 bigram 对“钟室 vs 钟楼”这类近义/词形差异会漏召回；
    退到单字可以救回共享信息字的旧事件，但要求至少命中两个字，
    避免“的/了/是”之类的噪声。
    """
    return {
        char
        for char in (text or "")
        if "一" <= char <= "鿿" and char not in _STOP_TERMS
    }


class VectorRetriever(Protocol):
    """向量检索接口占位：默认不接入，候选必须带事件 seq。"""

    def search(
        self,
        session: Session,
        room: Room,
        query: str,
        scope: str,
        top_k: int,
    ) -> list[dict[str, Any]]: ...


class RetrievalService:
    """按房间检索过去事件；scope 控制可见性隔离。"""

    def __init__(
        self,
        repo: GameRepository,
        top_k: int | None = None,
        char_budget: int | None = None,
        vector_retriever: VectorRetriever | None = None,
    ) -> None:
        self.repo = repo
        # 显式传入 top_k 时固定；否则按查询词量在 base±1 内动态调整。
        self.top_k = top_k
        self.base_top_k = settings.retrieval_top_k
        self.dynamic_top_k = bool(settings.retrieval_dynamic_top_k) and top_k is None
        self.char_budget = char_budget or settings.retrieval_context_budget
        self.vector_retriever = vector_retriever

    def _resolve_top_k(self, terms: set[str], is_reference: bool) -> int:
        """动态 top_k：短查询少召回，长查询多召回，指代查询不额外扩张。"""
        if self.top_k:
            return int(self.top_k)
        if not self.dynamic_top_k:
            return int(self.base_top_k)
        signal = len(terms)
        delta = -1 if signal <= 2 else (1 if signal >= 6 else 0)
        if is_reference:
            delta = min(delta, 0)
        return max(1, min(self.base_top_k + 1, self.base_top_k + delta))

    def is_reference(self, query: str) -> bool:
        """查询是否在回指过去对话（“刚才/之前/你说过”）。"""
        return any(phrase in query for phrase in REFERENCE_PHRASES)

    def retrieve(
        self,
        session: Session,
        room: Room,
        query: str,
        scope: str = "gm",
        exclude_seq: int | None = None,
        viewer_profile_id: int | None = None,
    ) -> dict[str, Any]:
        """返回与 query 相关的过去事件。

        - scope="player"：只读玩家可见事件（非 DM 频道、visibility=table/public）；
        - scope="gm"：AI GM 可读房间内全部情节事件；
        - exclude_seq：排除当前刚写入的行动事件，避免检索到自己。
        """
        query = (query or "").strip()
        is_reference = self.is_reference(query)
        terms = _tokenize(query)
        phrase = _strip_reference(query)
        top_k = self._resolve_top_k(terms, is_reference)

        if not query:
            return self._empty(query, scope, is_reference, top_k)

        statement = select(Event).where(
            Event.room_id == room.id, Event.type.in_(DIALOGUE_EVENT_TYPES)
        )
        if exclude_seq is not None:
            statement = statement.where(Event.seq < exclude_seq)
        if scope == "player":
            # 玩家视角：DM 频道直接排除；只保留 table/public 可见性。
            statement = statement.where(
                Event.channel != "dm",
                Event.visibility.in_(("table", "public")),
            )
        elif viewer_profile_id is not None:
            # GM 视角也要隔离别人的单独行动/分头场景：保留 table/public/dm，
            # 但排除其他玩家的 player:<id> 与 scene:<id> 可见事件。
            membership = dict(
                ((room.state_json or {}).get("scene_membership") or {})
            )
            scene_id = membership.get(str(viewer_profile_id))
            allowed = [
                Event.visibility.not_like("player:%"),
                Event.visibility == f"player:{viewer_profile_id}",
            ]
            allowed.append(Event.visibility.not_like("scene:%"))
            if scene_id:
                allowed.append(Event.visibility == f"scene:{scene_id}")
            statement = statement.where(or_(*allowed))
        events = list(session.scalars(statement.order_by(Event.seq)).all())

        bm25 = self._bm25_scores(events, terms)
        scored: list[tuple[float, Event]] = []
        sources: dict[int, str] = {}
        weak_filtered = False
        for event in events:
            text = _event_text(event)
            if not text:
                continue
            lowered = text.lower()
            matched = [term for term in terms if term in lowered]
            phrase_hit = len(phrase) >= 2 and phrase.lower() in lowered
            # 长查询至少命中两个词项，避免“最后/不是”这类公共 bigram
            # 把无关旧事件带进上下文；单/双词短查询允许一个精确命中。
            enough = (
                (len(terms) <= 2 and bool(matched)) or len(matched) >= 2 or phrase_hit
            )
            if not enough:
                if matched:
                    weak_filtered = True
                continue
            # 词越长信息量越大：bigram 记 2 分，英文词按长度加分。
            keyword_score = float(sum(len(term) for term in matched))
            if phrase_hit:
                keyword_score += 5.0
            # 关键词保底 + BM25 词频/文档频率加权，兼顾精确命中与长文档。
            score = keyword_score + bm25.get(event.seq, 0.0)
            if score > 0:
                scored.append((score, event))
                sources[event.seq] = "keyword" if keyword_score > 0 else "bm25"

        # 高分优先；同分时越新越靠前。
        scored.sort(key=lambda item: (item[0], item[1].seq), reverse=True)
        selected = scored[:top_k]

        # bigram 零命中时退到单字兜底；只救“共享至少两个信息字”的事件。
        fallback = False
        if not selected and not weak_filtered:
            single_terms = _single_char_terms(query)
            if single_terms:
                single_bm25 = self._bm25_scores(events, single_terms)
                fallback_hits: list[tuple[float, Event]] = []
                for event in events:
                    text = _event_text(event)
                    if not text:
                        continue
                    lowered = text.lower()
                    matched = sum(1 for term in single_terms if term in lowered)
                    if matched < 2:
                        continue
                    score = float(matched) + single_bm25.get(event.seq, 0.0)
                    if score > 0:
                        fallback_hits.append((score, event))
                if fallback_hits:
                    fallback_hits.sort(
                        key=lambda item: (item[0], item[1].seq), reverse=True
                    )
                    selected = fallback_hits[:top_k]
                    for _, event in selected:
                        sources[event.seq] = "single_char"
                    fallback = True

        # 向量接口：默认关闭；启用后单独配额，只接受带事件 seq 的候选。
        if settings.retrieval_vector_enabled and self.vector_retriever:
            quota = max(0, int(settings.retrieval_vector_quota))
            if quota:
                try:
                    candidates = self.vector_retriever.search(
                        session, room, query, scope=scope, top_k=quota
                    )
                except Exception:
                    candidates = []
                by_seq = {event.seq: event for event in events}
                chosen = {event.seq for _, event in selected}
                added = 0
                for candidate in candidates:
                    if added >= quota:
                        break
                    seq = candidate.get("seq")
                    event = by_seq.get(seq)
                    if event is None or seq in chosen:
                        continue
                    selected.append((float(candidate.get("score") or 0.0), event))
                    sources[seq] = "vector"
                    chosen.add(seq)
                    added += 1

        if is_reference:
            selected = self._merge_recent(selected, events, top_k, sources)

        items = self._fit_items(selected, sources)
        source_counts: dict[str, int] = {}
        for item in items:
            key = str(item.get("source") or "unknown")
            source_counts[key] = source_counts.get(key, 0) + 1
        return {
            "query": query,
            "scope": scope,
            "is_reference": is_reference,
            "terms": sorted(terms),
            "fallback": fallback,
            "top_k": top_k,
            "sources": source_counts,
            "count": len(items),
            "items": items,
        }

    def _bm25_scores(self, events: list[Event], terms: set[str]) -> dict[int, float]:
        """轻量 BM25：中文 bigram 作为词项，不引入额外检索依赖。"""
        if not terms or not events:
            return {}
        documents: list[tuple[int, dict[str, int], int]] = []
        document_frequency: dict[str, int] = {}
        for event in events:
            text = _event_text(event)
            if not text:
                continue
            tokens = _tokenize(text)
            counts: dict[str, int] = {}
            for token in tokens:
                counts[token] = counts.get(token, 0) + 1
            documents.append((event.seq, counts, len(tokens)))
            for token in tokens:
                document_frequency[token] = document_frequency.get(token, 0) + 1
        if not documents:
            return {}

        total = len(documents)
        average_length = sum(length for _, _, length in documents) / total or 1.0
        k1, b = 1.5, 0.75
        scores: dict[int, float] = {}
        for seq, counts, length in documents:
            score = 0.0
            for term in terms:
                frequency = counts.get(term, 0)
                if not frequency:
                    continue
                df = document_frequency.get(term, 0)
                idf = max(0.0, ((total - df + 0.5) / (df + 0.5)) + 1.0)
                denominator = frequency + k1 * (1 - b + b * (length / average_length))
                score += idf * (frequency * (k1 + 1)) / denominator
            if score:
                scores[seq] = round(score, 4)
        return scores

    def _merge_recent(
        self,
        selected: list[tuple[float, Event]],
        events: list[Event],
        top_k: int,
        sources: dict[int, str],
    ) -> list[tuple[float, Event]]:
        """指代查询补足最近对话：避免“刚才你说什么”这种无信息词查不到东西。

        优先补叙事、行动和 NPC 台词；检定/系统行只在数量不足时兜底。
        最近对话单独限额，避免把 BM25 命中挤出上下文。
        """
        chosen_ids = {id(event) for _, event in selected}
        merged = list(selected)
        recent_quota = max(0, int(settings.retrieval_recent_quota))
        added = 0
        preferred_types = ("narrative.completed", "action.declared", "npc.response")
        recent = [event for event in reversed(events) if _event_text(event)]
        ordered = [event for event in recent if event.type in preferred_types] + [
            event for event in recent if event.type not in preferred_types
        ]
        # 从最新往前补，最多补到 top_k，且 recent 不超过配额。
        for event in ordered:
            if len(merged) >= top_k or added >= recent_quota:
                break
            if id(event) in chosen_ids:
                continue
            merged.append((0.0, event))
            sources[event.seq] = "recent"
            chosen_ids.add(id(event))
            added += 1
        return merged

    def _fit_items(
        self, hits: list[tuple[float, Event]], sources: dict[int, str]
    ) -> list[dict[str, Any]]:
        """按字符预算裁剪，再按时间顺序输出，方便模型理解先后关系。"""
        items: list[dict[str, Any]] = []
        used = 0
        for score, event in hits:
            text = _event_text(event)
            if len(text) > 220:
                text = text[:220] + "…"
            if items and used + len(text) > self.char_budget:
                continue
            items.append(
                {
                    "seq": event.seq,
                    "type": event.type,
                    "role": _event_role(event),
                    "text": text,
                    "score": round(score, 2),
                    "source": sources.get(event.seq, "unknown"),
                }
            )
            used += len(text)
        items.sort(key=lambda item: item["seq"])
        return items

    def _empty(
        self, query: str, scope: str, is_reference: bool, top_k: int = 0
    ) -> dict[str, Any]:
        return {
            "query": query,
            "scope": scope,
            "is_reference": is_reference,
            "terms": [],
            "fallback": False,
            "top_k": top_k,
            "sources": {},
            "count": 0,
            "items": [],
        }
