"""情节对话检索：回答“刚才/之前”指代，并为 GM 提供过去事件证据。

MVP 采用“中文 bigram 关键词 + 元数据过滤”，不引入 FTS/Kiwi/向量：
- 房间内事件量小，逐条打分足够快；
- 中文用 bigram 切分，避免 FTS 默认分词器无法切中文的问题；
- 只检索“情节对话”类型，节点/地图等内部事件不当作对话证据；
- 玩家视角强制过滤 DM 频道与 dm 可见性，避免秘密泄露。
"""

from __future__ import annotations

import re
import time
from typing import Any, Protocol

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.application.llm_usage_service import record_llm_usage
from app.config import settings
from app.domain.mode_labels import master_label_for_ruleset
from app.domain.rag_log import sha256_text
from app.domain.rag_tuning import resolve_tuning_profile
from app.infrastructure.db.models import Event, Room, SessionArchive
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
    "clue.discovered",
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
    clue = payload.get("clue")
    if isinstance(clue, dict) and isinstance(clue.get("text"), str):
        parts.append(clue["text"])
    return " ".join(parts).strip()


def _event_category(event: Event) -> str:
    """检索类别：npc / clue / system / narrative（通用、非内容硬编码）。"""
    if event.type.startswith("npc."):
        return "npc"
    if event.type == "clue.discovered":
        return "clue"
    if event.type in {"check.resolved", "system.message"}:
        return "system"
    return "narrative"


def _event_role(event: Event, master_label: str = "GM") -> str:
    if event.type == "action.declared":
        return "玩家"
    if event.type == "narrative.completed":
        return master_label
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


class LocalHashingVectorRetriever:
    """最小本地向量检索实现：中文 bigram 哈希到固定维度做余弦相似度。

    不依赖外部 embedding 服务；默认关闭，只在 retrieval_vector_enabled 时接入。
    仅作为 BM25 的补充召回来源，仍受 scope/可见性过滤。
    """

    def __init__(self, repo: GameRepository, dimensions: int = 256) -> None:
        self.repo = repo
        self.dimensions = max(8, int(dimensions))

    def _vector(self, text: str) -> dict[int, float]:
        vector: dict[int, float] = {}
        for token in _tokenize(text):
            bucket = hash(token) % self.dimensions
            vector[bucket] = vector.get(bucket, 0.0) + 1.0
        norm = sum(value * value for value in vector.values()) ** 0.5
        if norm:
            vector = {key: value / norm for key, value in vector.items()}
        return vector

    @staticmethod
    def _cosine(left: dict[int, float], right: dict[int, float]) -> float:
        if not left or not right:
            return 0.0
        if len(left) > len(right):
            left, right = right, left
        return sum(value * right.get(key, 0.0) for key, value in left.items())

    def search(
        self,
        session: Session,
        room: Room,
        query: str,
        scope: str,
        top_k: int,
    ) -> list[dict[str, Any]]:
        if not str(query or "").strip():
            return []
        statement = select(Event).where(
            Event.room_id == room.id, Event.type.in_(DIALOGUE_EVENT_TYPES)
        )
        if scope != "player":
            viewer = None
        if scope == "player":
            statement = statement.where(
                Event.channel != "dm",
                Event.visibility.in_(("table", "public")),
            )
        events = list(session.scalars(statement.order_by(Event.seq)).all())
        query_vector = self._vector(query)
        scored: list[tuple[float, Event]] = []
        for event in events:
            text = _event_text(event)
            if not text:
                continue
            score = self._cosine(query_vector, self._vector(text))
            if score > 0:
                scored.append((score, event))
        scored.sort(key=lambda item: (item[0], item[1].seq), reverse=True)
        return [
            {"seq": event.seq, "score": round(score, 4)}
            for score, event in scored[: max(1, int(top_k))]
        ]


class OpenAIEmbeddingVectorRetriever:
    """OpenAI 兼容 embeddings 接口适配器；失败时回退本地哈希向量。"""

    def __init__(
        self,
        repo: GameRepository,
        *,
        base_url: str,
        api_key: str,
        model: str,
        timeout: float = 15.0,
        fallback: Any | None = None,
    ) -> None:
        self.repo = repo
        self.base_url = str(base_url or "").rstrip("/")
        self.api_key = str(api_key or "")
        self.model = str(model or "")
        self.timeout = float(timeout or 15.0)
        self.fallback = fallback
        self._cache: dict[str, list[float]] = {}
        self.last_usage_tokens = 0
        self.last_error = ""
        self.last_fallback = False

    def _embed(self, texts: list[str]) -> list[list[float]]:
        import httpx

        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        endpoint = (
            self.base_url
            if self.base_url.endswith("/embeddings")
            else f"{self.base_url}/embeddings"
        )
        started = time.perf_counter()
        with httpx.Client(timeout=self.timeout) as client:
            response = client.post(
                endpoint,
                json={"model": self.model, "input": texts},
                headers=headers,
            )
            response.raise_for_status()
            data = response.json()
        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        self.last_usage_tokens += int(
            usage.get("total_tokens")
            or usage.get("prompt_tokens")
            or 0
        )
        record_llm_usage(
            purpose="embedding_retrieval",
            provider="embedding",
            model=self.model,
            usage=data.get("usage"),
            latency_ms=(time.perf_counter() - started) * 1000,
            metadata={"inputs": len(texts)},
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
        return vectors

    def _query_vector(self, text: str) -> list[float]:
        if text not in self._cache:
            self._cache[text] = self._embed([text])[0]
        return self._cache[text]

    @staticmethod
    def _cosine(left: list[float], right: list[float]) -> float:
        if not left or not right or len(left) != len(right):
            return 0.0
        norm_left = sum(value * value for value in left) ** 0.5
        norm_right = sum(value * value for value in right) ** 0.5
        if not norm_left or not norm_right:
            return 0.0
        return sum(a * b for a, b in zip(left, right)) / (norm_left * norm_right)

    def search(
        self,
        session: Session,
        room: Room,
        query: str,
        scope: str,
        top_k: int,
    ) -> list[dict[str, Any]]:
        self.last_usage_tokens = 0
        self.last_error = ""
        self.last_fallback = False
        try:
            statement = select(Event).where(
                Event.room_id == room.id, Event.type.in_(DIALOGUE_EVENT_TYPES)
            )
            if scope == "player":
                statement = statement.where(
                    Event.channel != "dm",
                    Event.visibility.in_(("table", "public")),
                )
            events = list(session.scalars(statement.order_by(Event.seq)).all())
            texts = [_event_text(event) for event in events]
            pairs = [
                (index, event, text)
                for index, (event, text) in enumerate(zip(events, texts))
                if text
            ]
            if not pairs or not str(query or "").strip():
                return []
            query_vector = self._query_vector(query)
            vectors = self._embed([text for _, _, text in pairs])
            scored: list[tuple[float, Event]] = []
            for (_, event, _), vector in zip(pairs, vectors):
                score = self._cosine(query_vector, vector)
                if score > 0:
                    scored.append((score, event))
            scored.sort(key=lambda item: (item[0], item[1].seq), reverse=True)
            return [
                {"seq": event.seq, "score": round(score, 4)}
                for score, event in scored[: max(1, int(top_k))]
            ]
        except Exception as exc:  # noqa: BLE001 - 失败回退/视为无向量候选
            self.last_error = str(exc)[:200]
            if self.fallback is not None:
                self.last_fallback = True
                return self.fallback.search(
                    session, room, query, scope=scope, top_k=top_k
                )
            return []


class RetrievalService:
    """按房间检索过去事件；scope 控制可见性隔离。"""

    def __init__(
        self,
        repo: GameRepository,
        top_k: int | None = None,
        char_budget: int | None = None,
        vector_retriever: VectorRetriever | None = None,
        profile: str | None = None,
    ) -> None:
        self.repo = repo
        self.tuning = resolve_tuning_profile(
            profile
            if profile is not None
            else getattr(settings, "rag_retrieval_profile", "baseline")
        )
        # 显式传入 top_k 时固定；否则按查询词量在 base±1 内动态调整。
        self.top_k = top_k
        self.base_top_k = settings.retrieval_top_k
        self.dynamic_top_k = bool(settings.retrieval_dynamic_top_k) and top_k is None
        self.char_budget = char_budget or settings.retrieval_context_budget
        if vector_retriever is None and settings.retrieval_vector_enabled:
            fallback = LocalHashingVectorRetriever(repo)
            if settings.embedding_api_url and settings.embedding_model:
                vector_retriever = OpenAIEmbeddingVectorRetriever(
                    repo,
                    base_url=settings.embedding_api_url,
                    api_key=settings.embedding_api_key or settings.deepseek_api_key,
                    model=settings.embedding_model,
                    timeout=settings.embedding_timeout_seconds,
                    fallback=fallback,
                )
            else:
                vector_retriever = fallback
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
        started = time.perf_counter()
        query = (query or "").strip()
        is_reference = self.is_reference(query)
        terms = _tokenize(query)
        phrase = _strip_reference(query)
        top_k = self._resolve_top_k(terms, is_reference)
        membership = dict(((room.state_json or {}).get("scene_membership") or {}))
        viewer_scene_id = (
            str(membership.get(str(viewer_profile_id)) or "")
            if viewer_profile_id is not None
            else ""
        )
        filter_meta = {
            "scope": scope,
            "event_types": list(DIALOGUE_EVENT_TYPES),
            "exclude_seq": exclude_seq,
            "seq_before": exclude_seq,
            "time_range": "all_before_seq" if exclude_seq is not None else "all",
            "visibility": (
                "player_table_public"
                if scope == "player"
                else ("gm_viewer_scoped" if viewer_profile_id is not None else "gm_all")
            ),
            "viewer_profile_id": viewer_profile_id,
            "scene_id": viewer_scene_id,
            "room_id": room.id,
            "gm_action_echo_filtered": bool(scope == "gm" and not is_reference),
        }
        reference_phrases = [
            phrase_text
            for phrase_text in REFERENCE_PHRASES
            if phrase_text in query
        ]
        embedding_meta: dict[str, Any] = {
            "enabled": bool(settings.retrieval_vector_enabled),
            "used": False,
            "tokens": 0,
            "error": "",
            "fallback": False,
            "model": str(getattr(self.vector_retriever, "model", "") or ""),
        }

        def with_meta(result: dict[str, Any]) -> dict[str, Any]:
            result["filter_meta"] = filter_meta
            result["reference_phrases"] = reference_phrases
            result["embedding"] = dict(embedding_meta)
            result["latency_ms"] = round(
                (time.perf_counter() - started) * 1000, 2
            )
            result["char_budget"] = int(self.char_budget)
            result["tuning_profile"] = str(
                self.tuning.get("name") or "baseline"
            )
            result.setdefault("candidates", [])
            result["candidate_total"] = len(result.get("candidates") or [])
            return result

        if not bool(getattr(settings, "retrieval_enabled", True)):
            empty = self._empty(query, scope, is_reference, top_k)
            empty["disabled"] = True
            return with_meta(empty)

        if not query:
            return with_meta(self._empty(query, scope, is_reference, top_k))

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
        if scope == "gm" and not is_reference:
            # GM 上下文检索过滤掉重复的玩家行动声明：自动/模板化行动文本
            # 常与当前行动高度相似，会挤占真正有用的叙事/线索摘录；
            # 最近行动仍在 messages 中，明确回指过去时（is_reference）仍保留。
            events = [
                event for event in events if event.type != "action.declared"
            ]

        tuning = self.tuning
        keyword_weight = float(tuning.get("keyword_weight", 1.0))
        bm25_weight = float(tuning.get("bm25_weight", 1.0))
        phrase_bonus = float(tuning.get("phrase_bonus", 5.0))
        event_type_weights = {
            str(key): float(value)
            for key, value in (tuning.get("event_type_weights") or {}).items()
        }
        source_weights = {
            str(key): float(value)
            for key, value in (tuning.get("source_weights") or {}).items()
        }
        single_char_min = max(1, int(tuning.get("single_char_min_matches") or 2))
        single_char_weight = float(tuning.get("single_char_weight", 1.0))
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
                keyword_score += phrase_bonus
            # 关键词保底 + BM25 词频/文档频率加权，兼顾精确命中与长文档。
            score = (
                keyword_score * keyword_weight * source_weights.get("keyword", 1.0)
                + bm25.get(event.seq, 0.0)
                * bm25_weight
                * source_weights.get("bm25", 1.0)
            )
            score *= event_type_weights.get(event.type, 1.0)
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
                    if matched < single_char_min:
                        continue
                    score = (
                        float(matched)
                        * single_char_weight
                        * source_weights.get("single_char", 1.0)
                        + single_bm25.get(event.seq, 0.0) * bm25_weight
                    ) * event_type_weights.get(event.type, 1.0)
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
                    embedding_meta["used"] = bool(candidates)
                    embedding_meta["tokens"] = int(
                        getattr(self.vector_retriever, "last_usage_tokens", 0) or 0
                    )
                    embedding_meta["error"] = str(
                        getattr(self.vector_retriever, "last_error", "") or ""
                    )[:200]
                    embedding_meta["fallback"] = bool(
                        getattr(self.vector_retriever, "last_fallback", False)
                    )
                except Exception as exc:  # noqa: BLE001 - 向量失败不阻断主检索
                    embedding_meta["error"] = str(exc)[:200]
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
                    vector_score = (
                        float(candidate.get("score") or 0.0)
                        * source_weights.get("vector", 1.0)
                        * event_type_weights.get(event.type, 1.0)
                    )
                    selected.append((vector_score, event))
                    sources[seq] = "vector"
                    chosen.add(seq)
                    added += 1

        if is_reference:
            selected = self._merge_recent(selected, events, top_k, sources)
        limit = int(settings.retrieval_category_limit or 0)
        if limit > 0 and len(selected) > limit:
            balanced: list[tuple[float, Event]] = []
            overflow: list[tuple[float, Event]] = []
            counts: dict[str, int] = {}
            for entry in selected:
                category = _event_category(entry[1])
                if counts.get(category, 0) < limit:
                    balanced.append(entry)
                    counts[category] = counts.get(category, 0) + 1
                else:
                    overflow.append(entry)
            remaining = max(0, top_k - len(balanced))
            selected = balanced + overflow[:remaining]

        max_candidates = max(1, min(50, int(settings.rag_log_max_candidates or 50)))
        ranked_selected = sorted(
            selected, key=lambda item: (item[0], item[1].seq), reverse=True
        )
        candidates_meta = [
            {
                "event_id": getattr(event, "id", None),
                "seq": event.seq,
                "type": event.type,
                "category": _event_category(event),
                "score": round(score, 2),
                "source": sources.get(event.seq, "unknown"),
                "text_hash": sha256_text(_event_text(event)),
                "redacted": False,
            }
            for score, event in ranked_selected[:max_candidates]
        ]
        items = self._fit_items(
            selected, sources, master_label=master_label_for_ruleset(room.ruleset_id)
        )
        source_counts: dict[str, int] = {}
        for item in items:
            key = str(item.get("source") or "unknown")
            source_counts[key] = source_counts.get(key, 0) + 1
        result = {
            "query": query,
            "scope": scope,
            "is_reference": is_reference,
            "terms": sorted(terms),
            "fallback": fallback,
            "top_k": top_k,
            "sources": source_counts,
            "count": len(items),
            "items": items,
            "candidates": candidates_meta,
            "candidate_total": len(candidates_meta),
        }
        return with_meta(result)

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
        configured_recent = self.tuning.get("recent_quota")
        recent_quota = max(
            0,
            int(
                settings.retrieval_recent_quota
                if configured_recent is None
                else configured_recent
            ),
        )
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

    def retrieve_cold_archives(
        self,
        session: Session,
        room: Room,
        query: str,
        profile_id: int | None,
        *,
        top_k: int | None = None,
    ) -> list[dict[str, Any]]:
        """跨局冷档案检索：同档案、同内容包的已结束对局摘要。"""
        if (
            not settings.cold_archive_enabled
            or not bool(getattr(settings, "retrieval_enabled", True))
            or profile_id is None
            or not str(query or "").strip()
        ):
            return []
        terms = _tokenize(query)
        if not terms:
            return []
        limit = max(1, int(top_k or settings.cold_archive_context_limit))
        statement = select(SessionArchive).where(
            SessionArchive.profile_id == profile_id,
            SessionArchive.room_id != room.id,
            SessionArchive.status == "active",
        )
        if room.content_pack_id:
            statement = statement.where(
                SessionArchive.content_pack_id == room.content_pack_id
            )
        archives = list(
            session.scalars(
                statement.order_by(SessionArchive.ended_at.desc()).limit(30)
            ).all()
        )
        scored: list[tuple[float, SessionArchive]] = []
        for archive in archives:
            text = f"{archive.title} {archive.summary}".lower()
            matched = [term for term in terms if term in text]
            if not matched:
                continue
            score = float(sum(len(term) for term in matched))
            scored.append((score, archive))
        scored.sort(key=lambda item: item[0], reverse=True)
        return [
            {
                "room_id": archive.room_id,
                "title": archive.title,
                "summary": archive.summary[:600],
                "score": round(score, 2),
                "ended_at": archive.ended_at.isoformat() if archive.ended_at else "",
            }
            for score, archive in scored[:limit]
        ]

    def _fit_items(
        self,
        hits: list[tuple[float, Event]],
        sources: dict[int, str],
        *,
        master_label: str = "GM",
    ) -> list[dict[str, Any]]:
        """按字符预算裁剪，再按时间顺序输出，方便模型理解先后关系。"""
        items: list[dict[str, Any]] = []
        used = 0
        for score, event in hits:
            raw_text = _event_text(event)
            text = raw_text
            if len(text) > 220:
                text = text[:220] + "…"
            if items and used + len(text) > self.char_budget:
                continue
            items.append(
                {
                    "seq": event.seq,
                    "event_id": getattr(event, "id", None),
                    "type": event.type,
                    "role": _event_role(event, master_label),
                    "category": _event_category(event),
                    "text": text,
                    "text_hash": sha256_text(raw_text),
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
            "candidates": [],
            "candidate_total": 0,
        }
