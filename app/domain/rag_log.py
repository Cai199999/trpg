"""RAG 检索结构化日志领域模型、离线回放与评测纯函数。

安全边界：
- 日志只保存脱敏查询、规范化查询/哈希、事件 ID/类型/分数/来源与文本哈希；
- 不保存候选事件原文、暗线秘密原文或玩家行动原文；
- 回放完全基于已存储日志（不重新调用检索/模型），结果幂等。
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

SCHEMA_VERSION = "rag_log.v1"
REPLAY_SCHEMA_VERSION = "rag_replay.v1"
EVAL_SET_SCHEMA_VERSION = "rag_eval_set.v1"

QUERY_MAX_CHARS = 1000
CANDIDATE_MAX = 50
ENTITY_MAX = 12
_MASK = "……"


def clip_text(text: Any, limit: int = 1000) -> str:
    value = str(text or "")
    if limit <= 0 or len(value) <= limit:
        return value
    return value[:limit] + "…"


def sha256_text(text: Any, *, length: int = 32) -> str:
    raw = str(text or "").encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[: max(8, int(length or 32))]


def canonical_json(value: Any) -> str:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str
    )


def redact_text(text: Any, private_terms: list[str] | None) -> tuple[str, int]:
    """把暗线秘密/真相原文替换为省略号，返回（脱敏文本，替换次数）。"""
    value = str(text or "")
    terms = sorted(
        {
            str(term).strip()
            for term in (private_terms or [])
            if str(term).strip()
        },
        key=len,
        reverse=True,
    )
    count = 0
    for term in terms:
        if term and term in value:
            count += value.count(term)
            value = value.replace(term, _MASK)
    return value, count


def normalize_query(query: str) -> str:
    """规范化查询：折叠空白并去掉首尾标点；不做业务语义改写。"""
    text = re.sub(r"\s+", " ", str(query or "").strip())
    return text.strip("。？！?!.,，;；:：")[:QUERY_MAX_CHARS]


def extract_entities(
    query: str, terms: list[str] | None = None
) -> list[str]:
    """抽取确定性查询实体候选（来自检索词项，避免引入额外 NLP 依赖）。"""
    if terms:
        cleaned = sorted(
            {
                str(term).strip()
                for term in terms
                if str(term).strip()
            }
        )
        return cleaned[:ENTITY_MAX]
    tokens = re.findall(r"[a-zA-Z0-9_]{2,}|[一-鿿]{2,}", str(query or ""))
    return sorted({token for token in tokens if token} )[:ENTITY_MAX]


def matched_reference_phrases(
    query: str, phrases: list[str] | tuple[str, ...]
) -> list[str]:
    text = str(query or "")
    return [str(phrase) for phrase in (phrases or ()) if phrase and str(phrase) in text]


def sanitize_candidate(
    item: dict[str, Any], rank: int, *, max_text_hash: int = 32
) -> dict[str, Any]:
    """候选事件只保留元数据与哈希，绝不携带事件原文。"""
    data = item if isinstance(item, dict) else {}
    score = data.get("score")
    try:
        score_value = round(float(score or 0.0), 4)
    except (TypeError, ValueError):
        score_value = 0.0
    return {
        "event_id": data.get("event_id"),
        "seq": data.get("seq"),
        "type": str(data.get("type") or ""),
        "category": str(data.get("category") or ""),
        "score": score_value,
        "source": str(data.get("source") or "unknown"),
        "rank": int(rank),
        "text_hash": str(data.get("text_hash") or "")[:max_text_hash],
        "redacted": bool(data.get("redacted")),
    }


def build_usage_payload(
    evaluation: dict[str, Any] | None,
    injected_seqs: list[int],
    *,
    private_terms: list[str] | None = None,
) -> dict[str, Any]:
    """把 RagUsageService 判定结果整理为日志 usage 段。"""
    data = evaluation if isinstance(evaluation, dict) else {}
    injected = [seq for seq in (injected_seqs or []) if seq is not None]
    match_types = [
        {
            "seq": item.get("seq"),
            "match_type": str(item.get("match_type") or ""),
            "score": item.get("score"),
        }
        for item in (data.get("match_types") or [])
        if isinstance(item, dict)
    ]
    used_seqs: list[int] = []
    lexical_seqs: list[int] = []
    semantic_seqs: list[int] = []
    for item in match_types:
        seq = item.get("seq")
        if seq is None:
            continue
        if seq not in used_seqs:
            used_seqs.append(seq)
        if item.get("match_type") == "lexical" and seq not in lexical_seqs:
            lexical_seqs.append(seq)
        if item.get("match_type") == "semantic" and seq not in semantic_seqs:
            semantic_seqs.append(seq)
    injected_set = set(injected)
    unused_seqs = [seq for seq in injected if seq not in set(used_seqs)]
    semantic_error, _ = redact_text(
        clip_text(data.get("semantic_error") or "", 300), private_terms
    )
    return {
        "status": "used" if used_seqs else "unused",
        "used_count": len(used_seqs),
        "lexical_count": int(
            data.get("lexical_count")
            if data.get("lexical_count") is not None
            else len(lexical_seqs)
        ),
        "semantic_count": int(
            data.get("semantic_count")
            if data.get("semantic_count") is not None
            else len(semantic_seqs)
        ),
        "used_seqs": used_seqs,
        "lexical_used_seqs": lexical_seqs,
        "semantic_used_seqs": semantic_seqs,
        "unused_seqs": unused_seqs,
        "match_types": match_types,
        "semantic_status": str(data.get("semantic_status") or ""),
        "semantic_pending": bool(data.get("semantic_pending")),
        "semantic_pending_count": int(data.get("semantic_pending_count") or 0),
        "semantic_threshold": data.get("semantic_threshold"),
        "semantic_error": semantic_error,
        "injected_outside_used": added_outside(injected_set, used_seqs),
    }


def added_outside(injected: set[int], used: list[int]) -> list[int]:
    """模型使用判定里出现、但不在注入集合中的 seq（应为空，用于一致性检查）。"""
    return [seq for seq in used if seq not in injected]


def build_log_payload(
    *,
    room_id: int | None,
    turn_id: str = "",
    node_id: str = "",
    chain_id: str = "",
    branch_id: str = "",
    trace_id: str = "",
    phase: str = "action",
    scope: str = "gm",
    query: str = "",
    private_terms: list[str] | None = None,
    retrieval: dict[str, Any] | None = None,
    prompt_section: str = "retrieval",
    recent_messages: int = 0,
    evaluation: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """构造 rag_log.v1 payload：全部字段脱敏/哈希化，不含候选事件原文。"""
    ret = retrieval if isinstance(retrieval, dict) else {}
    terms = [str(term) for term in (ret.get("terms") or []) if str(term).strip()]
    redacted_query, query_redacted_count = redact_text(query, private_terms)
    redacted_query = clip_text(redacted_query, QUERY_MAX_CHARS)
    query_normalized = normalize_query(redacted_query)
    candidates_raw = [
        item for item in (ret.get("candidates") or []) if isinstance(item, dict)
    ]
    candidates = [
        sanitize_candidate(item, rank)
        for rank, item in enumerate(candidates_raw[:CANDIDATE_MAX], start=1)
    ]
    removed_raw = [
        item for item in (ret.get("removed_items") or []) if isinstance(item, dict)
    ]
    removed = [
        {
            "event_id": item.get("event_id"),
            "seq": item.get("seq"),
            "type": str(item.get("type") or ""),
            "text_hash": str(item.get("text_hash") or "")[:32],
            "reason": str(item.get("reason") or "recent_message"),
        }
        for item in removed_raw[:CANDIDATE_MAX]
    ]
    items = [item for item in (ret.get("items") or []) if isinstance(item, dict)]
    injected_seqs = [
        item.get("seq") for item in items if item.get("seq") is not None
    ]
    injected_hashes = [
        str(item.get("text_hash") or sha256_text(item.get("text") or ""))[:32]
        for item in items
    ]
    injected_chars = sum(len(str(item.get("text") or "")) for item in items)
    usage_source = evaluation if evaluation is not None else ret.get("usage")
    if usage_source is not None:
        usage = build_usage_payload(
            usage_source, injected_seqs, private_terms=private_terms
        )
    else:
        usage = {
            "status": "pending",
            "used_count": 0,
            "lexical_count": 0,
            "semantic_count": 0,
            "used_seqs": [],
            "lexical_used_seqs": [],
            "semantic_used_seqs": [],
            "unused_seqs": [],
            "match_types": [],
            "semantic_status": "",
            "semantic_pending": False,
            "semantic_pending_count": 0,
            "semantic_threshold": None,
            "semantic_error": "",
            "injected_outside_used": [],
        }
    embedding = (
        dict(ret.get("embedding"))
        if isinstance(ret.get("embedding"), dict)
        else {}
    )
    embedding_error, _ = redact_text(
        clip_text(embedding.get("error") or "", 200), private_terms
    )
    error_text, _ = redact_text(
        clip_text(ret.get("error") or "", 300), private_terms
    )
    filters = (
        dict(ret.get("filter_meta"))
        if isinstance(ret.get("filter_meta"), dict)
        else {}
    )
    filters.setdefault("scope", scope)
    filters.setdefault("event_types", [])
    filters.setdefault("visibility", "player_table_public" if scope == "player" else "gm_all")
    filters.setdefault("exclude_seq", None)
    filters.setdefault("seq_before", ret.get("exclude_seq"))
    filters.setdefault("time_range", "all_before_seq" if ret.get("exclude_seq") else "all")
    filters["node_id"] = node_id
    filters["chain_id"] = chain_id
    filters["branch_id"] = branch_id
    reference_phrases = [
        str(item)
        for item in (ret.get("reference_phrases") or [])
        if str(item).strip()
    ]
    candidate_redacted = sum(1 for item in candidates if item.get("redacted"))
    injected_redacted = sum(1 for item in items if item.get("redacted"))
    redacted_total = (
        query_redacted_count
        + int(ret.get("redacted") or 0)
        + max(0, int(ret.get("redacted_candidates") or 0))
    )
    latency_ms = round(float(ret.get("latency_ms") or 0.0), 2)
    payload = {
        "schema_version": SCHEMA_VERSION,
        "room_id": int(room_id) if room_id is not None else None,
        "turn_id": str(turn_id or "")[:32],
        "node_id": str(node_id or "")[:64],
        "chain_id": str(chain_id or "")[:64],
        "branch_id": str(branch_id or "")[:64],
        "trace_id": str(trace_id or "")[:80],
        "phase": str(phase or "")[:24],
        "scope": str(scope or "gm")[:16],
        "query": redacted_query,
        "query_normalized": query_normalized,
        "query_hash": sha256_text(query_normalized),
        "reference": {
            "is_reference": bool(ret.get("is_reference")),
            "phrases": reference_phrases,
            "terms": terms,
        },
        "entities": extract_entities(redacted_query, terms),
        "filters": filters,
        "candidates": candidates,
        "candidate_total": int(ret.get("candidate_total") or len(candidates)),
        "dedupe": {
            "count": int(ret.get("deduped") or len(removed)),
            "removed": removed,
            "recent_messages": int(recent_messages or 0),
        },
        "injection": {
            "prompt_section": str(prompt_section or "retrieval"),
            "count": len(items),
            "seqs": injected_seqs,
            "event_ids": [
                item.get("event_id")
                for item in items
                if item.get("event_id") is not None
            ],
            "text_hashes": injected_hashes,
            "chars": injected_chars,
            "char_budget": int(ret.get("char_budget") or 0),
            "top_k": int(ret.get("top_k") or 0),
            "fallback": bool(ret.get("fallback")),
            "sources": dict(ret.get("sources") or {}),
        },
        "usage": usage,
        "latency_ms": latency_ms,
        "embedding": {
            "enabled": bool(embedding.get("enabled")),
            "used": bool(embedding.get("used")),
            "tokens": int(embedding.get("tokens") or 0),
            "fallback": bool(embedding.get("fallback")),
            "model": str(embedding.get("model") or "")[:120],
            "error": embedding_error,
        },
        "error": error_text,
        "redaction": {
            "private_terms_count": int(
                len(private_terms) if private_terms is not None else 0
            ),
            "query_redacted_count": query_redacted_count,
            "injected_redacted_count": injected_redacted,
            "candidate_redacted_count": candidate_redacted,
            "total_count": redacted_total,
        },
        "counts": {
            "candidates": len(candidates),
            "deduped": int(ret.get("deduped") or len(removed)),
            "injected": len(items),
            "used": int(usage.get("used_count") or 0),
            "lexical_used": int(usage.get("lexical_count") or 0),
            "semantic_used": int(usage.get("semantic_count") or 0),
        },
    }
    return payload


def replay_log_payload(
    payload: dict[str, Any] | None,
    *,
    expected_seqs: list[int] | None = None,
    top_k: int | None = None,
) -> dict[str, Any]:
    """基于已存日志回放 hit/dedupe/inject/use 各环节；纯函数、幂等。"""
    data = payload if isinstance(payload, dict) else {}
    candidates = [
        item for item in (data.get("candidates") or []) if isinstance(item, dict)
    ]
    candidate_seqs = [
        item.get("seq") for item in candidates if item.get("seq") is not None
    ]
    dedupe = data.get("dedupe") if isinstance(data.get("dedupe"), dict) else {}
    removed = [
        item for item in (dedupe.get("removed") or []) if isinstance(item, dict)
    ]
    dedupe_seqs = [item.get("seq") for item in removed if item.get("seq") is not None]
    injection = (
        data.get("injection") if isinstance(data.get("injection"), dict) else {}
    )
    injected_seqs = [
        seq for seq in (injection.get("seqs") or []) if seq is not None
    ]
    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    used_seqs = [seq for seq in (usage.get("used_seqs") or []) if seq is not None]
    checks = {
        "injected_subset_of_candidates": set(injected_seqs).issubset(
            set(candidate_seqs)
        ),
        "dedupe_subset_of_candidates": set(dedupe_seqs).issubset(
            set(candidate_seqs)
        ),
        "used_subset_of_injected": set(used_seqs).issubset(set(injected_seqs)),
    }
    stages = {
        "hit": {
            "count": len(candidate_seqs),
            "seqs": candidate_seqs,
            "sources": dict(
                (data.get("injection") or {}).get("sources") or {}
            )
            if isinstance(data.get("injection"), dict)
            else {},
        },
        "dedupe": {
            "count": int(dedupe.get("count") or len(dedupe_seqs)),
            "removed_seqs": dedupe_seqs,
            "reasons": sorted(
                {
                    str(item.get("reason") or "recent_message")
                    for item in removed
                }
            ),
        },
        "injected": {
            "count": len(injected_seqs),
            "seqs": injected_seqs,
            "chars": int(injection.get("chars") or 0),
            "char_budget": int(injection.get("char_budget") or 0),
            "prompt_section": str(injection.get("prompt_section") or ""),
        },
        "used": {
            "count": len(used_seqs),
            "seqs": used_seqs,
            "status": str(usage.get("status") or ""),
            "lexical_seqs": list(usage.get("lexical_used_seqs") or []),
            "semantic_seqs": list(usage.get("semantic_used_seqs") or []),
            "semantic_status": str(usage.get("semantic_status") or ""),
            "semantic_threshold": usage.get("semantic_threshold"),
        },
    }
    expected = [
        int(seq)
        for seq in (expected_seqs or [])
        if str(seq).strip().lstrip("-").isdigit()
    ]
    metrics: dict[str, Any] | None = None
    if expected:
        k = max(1, int(top_k or len(candidate_seqs) or 1))
        top = candidate_seqs[:k]
        expected_set = set(expected)
        hits = len(expected_set & set(top))
        first_rank = next(
            (
                index + 1
                for index, seq in enumerate(candidate_seqs)
                if seq in expected_set
            ),
            None,
        )
        injected_hits = len(expected_set & set(injected_seqs))
        used_hits = len(expected_set & set(used_seqs))
        metrics = {
            "k": k,
            "expected_count": len(expected),
            "hits": hits,
            "recall_at_k": round(hits / max(1, len(expected)), 3),
            "precision_at_k": round(hits / max(1, len(top)), 3),
            "mrr": round(1.0 / first_rank, 3) if first_rank else 0.0,
            "injected_hits": injected_hits,
            "injected_recall": round(
                injected_hits / max(1, len(expected)), 3
            ),
            "used_hits": used_hits,
            "used_recall": round(used_hits / max(1, len(expected)), 3),
        }
    replay_core = {
        "schema_version": REPLAY_SCHEMA_VERSION,
        "room_id": data.get("room_id"),
        "turn_id": str(data.get("turn_id") or ""),
        "phase": str(data.get("phase") or ""),
        "scope": str(data.get("scope") or ""),
        "query_hash": str(data.get("query_hash") or ""),
        "query_normalized": str(data.get("query_normalized") or ""),
        "stages": stages,
        "checks": checks,
        "consistent": all(checks.values()),
        "expected_seqs": expected,
        "metrics": metrics,
    }
    replay_core["replay_signature"] = sha256_text(
        canonical_json(
            {
                "stages": stages,
                "checks": checks,
                "expected": expected,
                "metrics": metrics,
                "query_hash": replay_core["query_hash"],
            }
        )
    )
    return replay_core


def evaluate_eval_set(
    eval_set: dict[str, Any] | None,
    logs: list[dict[str, Any]] | None,
    *,
    default_top_k: int = 10,
) -> dict[str, Any]:
    """在标注评测集上评估已存日志候选/注入/使用效果（Recall@K/Precision/MRR）。"""
    data = eval_set if isinstance(eval_set, dict) else {}
    cases = [item for item in (data.get("cases") or []) if isinstance(item, dict)]
    rows: list[dict[str, Any]] = []
    labeled = 0
    unlabeled = 0
    matched_total = 0
    metrics_rows: list[dict[str, Any]] = []
    for case in cases:
        case_id = str(case.get("id") or "")
        expected = [
            int(seq)
            for seq in (case.get("expected_seqs") or [])
            if str(seq).strip().lstrip("-").isdigit()
        ]
        case_query = normalize_query(str(case.get("query") or ""))
        case_scope = str(case.get("scope") or "")
        case_room = case.get("room_id")
        case_log_id = case.get("log_id")
        matching: list[dict[str, Any]] = []
        for log in logs or []:
            if not isinstance(log, dict):
                continue
            payload = log.get("payload") if isinstance(log.get("payload"), dict) else log
            if case_log_id is not None and log.get("id") != case_log_id:
                continue
            if case_room is not None and payload.get("room_id") != case_room:
                continue
            if case_scope and str(payload.get("scope") or "") != case_scope:
                continue
            if case_log_id is None:
                log_query = str(
                    payload.get("query_normalized")
                    or log.get("query_normalized")
                    or normalize_query(str(payload.get("query") or ""))
                )
                if not case_query or log_query != case_query:
                    continue
            matching.append(log)
        if not expected:
            unlabeled += 1
            rows.append(
                {
                    "case_id": case_id,
                    "query": case_query,
                    "status": "unlabeled",
                    "matched_logs": [log.get("id") for log in matching],
                    "metrics": None,
                }
            )
            continue
        labeled += 1
        matched_total += len(matching)
        case_metrics: list[dict[str, Any]] = []
        replays: list[dict[str, Any]] = []
        for log in matching:
            payload = log.get("payload") if isinstance(log.get("payload"), dict) else log
            replay = replay_log_payload(
                payload,
                expected_seqs=expected,
                top_k=int(case.get("top_k") or default_top_k),
            )
            replays.append(
                {
                    "log_id": log.get("id"),
                    "consistent": replay["consistent"],
                    "replay_signature": replay["replay_signature"],
                }
            )
            if replay.get("metrics"):
                case_metrics.append(replay["metrics"])
                metrics_rows.append(replay["metrics"])
        if case_metrics:
            avg = {
                key: round(
                    sum(float(item.get(key) or 0) for item in case_metrics)
                    / len(case_metrics),
                    3,
                )
                for key in (
                    "recall_at_k",
                    "precision_at_k",
                    "mrr",
                    "injected_recall",
                    "used_recall",
                )
            }
            status = "matched"
        else:
            avg = None
            status = "no_matching_log"
        rows.append(
            {
                "case_id": case_id,
                "query": case_query,
                "status": status,
                "expected_seqs": expected,
                "matched_logs": [log.get("id") for log in matching],
                "metrics": avg,
                "replays": replays,
            }
        )
    aggregate = {
        key: (
            round(
                sum(float(item.get(key) or 0) for item in metrics_rows)
                / len(metrics_rows),
                3,
            )
            if metrics_rows
            else None
        )
        for key in (
            "recall_at_k",
            "precision_at_k",
            "mrr",
            "injected_recall",
            "used_recall",
        )
    }
    return {
        "schema_version": EVAL_SET_SCHEMA_VERSION,
        "cases_total": len(cases),
        "labeled": labeled,
        "unlabeled": unlabeled,
        "matched_logs": matched_total,
        "metrics": aggregate,
        "results": rows,
    }
