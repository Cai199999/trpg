"""故事结构评测：确定性硬门槛优先，主观评分后置。

本服务只读房间/事件/黄金集，不参与对局。输出 `story_eval.v1`：
- 节点图可达性、结局覆盖、关键线索/道具引用；
- 每回合检定数、每轮 AI 发言数、可见工具错误；
- 必需事实召回、校验问题、路由意图分布；
- 黄金集的观测值与回归目标差异。

LLM-as-Judge、VAD、张力探针属于后续诊断层，不在本服务里做硬门槛。
"""

from __future__ import annotations

import json
import re
import statistics
from collections import Counter
from pathlib import Path
from typing import Any

from app.application.debug_snapshot import DebugSnapshotService
from app.domain.story_depth import story_depth_report
from app.domain.story_foreshadow import foreshadow_state_report
from app.domain.story_planning import story_planning_report
from app.config import settings
from app.application.story_judge_service import structure_summary
from app.infrastructure.db.models import Room
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session

SCHEMA_VERSION = "story_eval.v1"


def _payload(event: dict[str, Any]) -> dict[str, Any]:
    payload = event.get("payload")
    return payload if isinstance(payload, dict) else {}


def _events_by_turn(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    turns: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for event in events:
        if event.get("type") == "action.declared":
            current = {
                "turn_id": str(_payload(event).get("turn_id") or ""),
                "action": str(_payload(event).get("text") or ""),
                "events": [event],
            }
            turns.append(current)
        elif current is not None:
            current["events"].append(event)
    return turns


def _ai_messages_per_narrative(events: list[dict[str, Any]]) -> list[int]:
    counts: list[int] = []
    current = 0
    for event in events:
        if event.get("type") == "narrative.completed":
            if current:
                counts.append(current)
            current = 0
        elif event.get("type") == "room.chat" and _payload(event).get("ai") is True:
            current += 1
    if current:
        counts.append(current)
    return counts


def _visible_tool_errors(events: list[dict[str, Any]]) -> int:
    total = 0
    for event in events:
        if event.get("type") != "system.message":
            continue
        text = str(_payload(event).get("text") or "")
        if (
            "工具 " in text
            and "失败" in text
            and event.get("visibility") in {"table", "public"}
        ):
            total += 1
    return total


def _cycles(nodes: dict[str, dict[str, Any]]) -> list[list[str]]:
    """返回检测到的环；用于提示，不默认判失败。"""
    visiting: set[str] = set()
    visited: set[str] = set()
    found: list[list[str]] = []

    def walk(node_id: str, stack: list[str]) -> None:
        if node_id in visiting:
            start = stack.index(node_id) if node_id in stack else 0
            found.append(stack[start:] + [node_id])
            return
        if node_id in visited:
            return
        visiting.add(node_id)
        stack.append(node_id)
        for link in nodes.get(node_id, {}).get("links") or []:
            if not isinstance(link, dict):
                continue
            target = str(link.get("to") or "")
            if target in nodes:
                walk(target, stack)
        stack.pop()
        visiting.discard(node_id)
        visited.add(node_id)

    for node_id in nodes:
        walk(node_id, [])
    return found


def module_graph_report(run_sheet: dict[str, Any]) -> dict[str, Any]:
    """关键节点图的结构检查：可达、无未知边、结局覆盖、引用完整。"""
    raw_nodes = [
        node
        for node in (run_sheet.get("key_nodes") or [])
        if isinstance(node, dict) and node.get("id")
    ]
    nodes = {str(node["id"]): node for node in raw_nodes}
    links: list[dict[str, Any]] = []
    incoming: Counter[str] = Counter()
    unknown_links: list[dict[str, str]] = []
    for source_id, node in nodes.items():
        for link in node.get("links") or []:
            if not isinstance(link, dict):
                continue
            target = str(link.get("to") or "")
            if not target:
                continue
            links.append(
                {
                    "from": source_id,
                    "to": target,
                    "kind": str(link.get("kind") or ""),
                    "condition": str(link.get("condition") or ""),
                }
            )
            if target not in nodes:
                unknown_links.append({"from": source_id, "to": target})
            else:
                incoming[target] += 1
    roots = [node_id for node_id in nodes if incoming[node_id] == 0] or list(nodes)
    reachable: set[str] = set()
    stack = list(roots)
    while stack:
        node_id = stack.pop()
        if node_id in reachable or node_id not in nodes:
            continue
        reachable.add(node_id)
        for link in nodes[node_id].get("links") or []:
            if isinstance(link, dict) and str(link.get("to") or "") in nodes:
                stack.append(str(link["to"]))
    unreachable = sorted(set(nodes) - reachable)
    terminal = sorted(
        node_id
        for node_id, node in nodes.items()
        if not any(
            isinstance(link, dict) and str(link.get("to") or "") in nodes
            for link in node.get("links") or []
        )
    )
    cycles = _cycles(nodes)
    ending_ids = [
        str(item.get("id"))
        for item in (run_sheet.get("endings") or [])
        if isinstance(item, dict) and item.get("id")
    ]
    guaranteed = [
        str(item.get("id"))
        for item in (run_sheet.get("endings") or [])
        if isinstance(item, dict) and item.get("guaranteed")
    ]
    default = [
        str(item.get("id"))
        for item in (run_sheet.get("endings") or [])
        if isinstance(item, dict) and item.get("default")
    ]
    clue_ids = {
        str(item.get("id"))
        for item in (run_sheet.get("clues") or [])
        if isinstance(item, dict) and item.get("id")
    }
    missing_clue_refs: list[dict[str, str]] = []
    for node_id, node in nodes.items():
        for item in node.get("key_items") or []:
            if not isinstance(item, dict):
                continue
            clue_id = str(item.get("clue_id") or "")
            if clue_id and clue_id not in clue_ids:
                missing_clue_refs.append({"node_id": node_id, "clue_id": clue_id})
    required_facts = sum(
        len(node.get("required_facts") or []) for node in nodes.values()
    )
    fail_reasons: list[str] = []
    warn_reasons: list[str] = []
    if not nodes:
        fail_reasons.append("没有关键节点")
    if unknown_links:
        fail_reasons.append(f"存在 {len(unknown_links)} 条未知节点连线")
    if not guaranteed:
        fail_reasons.append("缺少 guaranteed 结局")
    if unreachable:
        warn_reasons.append(f"存在不可达节点：{', '.join(unreachable)}")
    if cycles:
        warn_reasons.append(f"存在 {len(cycles)} 个环")
    if missing_clue_refs:
        warn_reasons.append(f"存在 {len(missing_clue_refs)} 个关键道具引用不存在的线索")
    status = "fail" if fail_reasons else "warn" if warn_reasons else "pass"
    return {
        "status": status,
        "fail_reasons": fail_reasons,
        "warn_reasons": warn_reasons,
        "node_count": len(nodes),
        "link_count": len(links),
        "roots": roots,
        "reachable_nodes": sorted(reachable),
        "unreachable_nodes": unreachable,
        "terminal_nodes": terminal,
        "cycles": cycles,
        "unknown_links": unknown_links,
        "ending_count": len(ending_ids),
        "ending_ids": ending_ids,
        "guaranteed_endings": guaranteed,
        "default_endings": default,
        "required_fact_count": required_facts,
        "missing_clue_refs": missing_clue_refs,
    }


def _snapshot_metrics(snapshots: list[dict[str, Any]]) -> dict[str, Any]:
    recalls = [
        float(payload["required_fact_recall"])
        for snapshot in snapshots
        if isinstance(
            (payload := (snapshot.get("payload") or {})).get("required_fact_recall"),
            (int, float),
        )
    ]
    missing = sum(
        len(payload.get("missing_required_facts") or [])
        for snapshot in snapshots
        if isinstance(payload := (snapshot.get("payload") or {}), dict)
    )
    validation_issues = 0
    blocked = 0
    for snapshot in snapshots:
        payload = snapshot.get("payload") or {}
        validation = payload.get("narration_validation") or {}
        validation_issues += len(validation.get("issues") or [])
        if validation.get("blocked"):
            blocked += 1
    intents = Counter(
        str((snapshot.get("payload") or {}).get("intent_label") or "unclassified")
        for snapshot in snapshots
    )
    rag_hits = sum(
        int((snapshot.get("payload") or {}).get("rag_hit_count") or 0)
        for snapshot in snapshots
    )
    rag_used = sum(
        int((snapshot.get("payload") or {}).get("rag_used_count") or 0)
        for snapshot in snapshots
    )
    rag_lexical_used = sum(
        int((snapshot.get("payload") or {}).get("rag_lexical_used_count") or 0)
        for snapshot in snapshots
    )
    rag_semantic_used = sum(
        int((snapshot.get("payload") or {}).get("rag_semantic_used_count") or 0)
        for snapshot in snapshots
    )
    clue_visibility_rates = [
        float(visibility["source_visible_rate"])
        for snapshot in snapshots
        if isinstance(
            (payload := (snapshot.get("payload") or {})).get(
                "clue_source_visibility"
            ),
            dict,
        )
        and isinstance(
            (visibility := payload.get("clue_source_visibility") or {}).get(
                "source_visible_rate"
            ),
            (int, float),
        )
    ]
    return {
        "snapshot_count": len(snapshots),
        "required_fact_recall_avg": (
            round(sum(recalls) / len(recalls), 3) if recalls else None
        ),
        "required_fact_samples": len(recalls),
        "clue_source_visibility_avg": (
            round(sum(clue_visibility_rates) / len(clue_visibility_rates), 3)
            if clue_visibility_rates
            else None
        ),
        "clue_source_visibility_samples": len(clue_visibility_rates),
        "missing_required_facts": missing,
        "validation_issues": validation_issues,
        "validation_blocked_turns": blocked,
        "intents": dict(sorted(intents.items())),
        "rag_hits": rag_hits,
        "rag_used": rag_used,
        "rag_lexical_used": rag_lexical_used,
        "rag_semantic_used": rag_semantic_used,
        "rag_used_rate": round(rag_used / rag_hits, 3) if rag_hits else None,
    }


_TEXT_EVENT_TYPES = {
    "narrative.completed",
    "room.chat",
    "gm.message",
    "system.message",
    "clue.discovered",
    "item.created",
    "item.used",
    "memory.highlight",
    "ending.reached",
    "npc.talk",
    "state.changed",
}


def _event_text(event: dict[str, Any]) -> str:
    payload = event.get("payload") or {}
    parts = [
        str(payload.get("text") or ""),
        str(payload.get("summary") or ""),
        str(payload.get("title") or ""),
        str(payload.get("description") or ""),
        (
            str((payload.get("clue") or {}).get("text") or "")
            if isinstance(payload.get("clue"), dict)
            else ""
        ),
        (
            str((payload.get("item") or {}).get("name") or "")
            if isinstance(payload.get("item"), dict)
            else ""
        ),
    ]
    return " ".join(part for part in parts if part)


_WORLD_RESPONSE_TYPES = {
    "npc.talk",
    "npc.event",
    "map.token_moved",
    "item.created",
    "item.used",
    "item.discarded",
    "state.changed",
    "system.message",
    "memory.highlight",
    "character.hook.followup",
    "trait.gained",
    "trait.removed",
    "trait.expired",
    "adventure.rollback_triggered",
    "world.change",
}


_VAD_CACHE: dict[str, dict[str, list[float]]] = {}


def _load_vad_lexicon(path: Path | str | None = None) -> dict[str, list[float]]:
    key = str(path or settings.vad_lexicon_path)
    if key in _VAD_CACHE:
        return _VAD_CACHE[key]
    file = Path(key)
    if not file.exists():
        _VAD_CACHE[key] = {}
        return {}
    data = json.loads(file.read_text(encoding="utf-8"))
    words = data.get("words") if isinstance(data, dict) else None
    lexicon: dict[str, list[float]] = {}
    if isinstance(words, dict):
        for word, value in words.items():
            if (
                isinstance(value, list)
                and len(value) >= 2
                and isinstance(value[0], (int, float))
                and isinstance(value[1], (int, float))
            ):
                lexicon[str(word)] = [float(value[0]), float(value[1])]
    _VAD_CACHE[key] = lexicon
    return lexicon


def _vad_sentences(text: str, lexicon: dict[str, list[float]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for sentence in re.split(r"[。！？!?；;\n]+", str(text or "")):
        sentence = sentence.strip()
        if not sentence:
            continue
        hits = [(word, lexicon[word]) for word in lexicon if word in sentence]
        if not hits:
            continue
        valence = sum(value[0] for _, value in hits) / len(hits)
        arousal = sum(value[1] for _, value in hits) / len(hits)
        rows.append(
            {
                "text": sentence[:120],
                "valence": round(valence, 3),
                "arousal": round(arousal, 3),
                "words": [word for word, _ in hits],
            }
        )
    return rows


def vad_arc_report(
    events: list[dict[str, Any]],
    *,
    lexicon_path: Path | str | None = None,
) -> dict[str, Any]:
    """基于可配置 VAD 词典的情感弧线；只做诊断。"""
    lexicon = _load_vad_lexicon(lexicon_path)
    if not lexicon:
        return {"available": False, "reason": "VAD 词典不可用"}
    narrations = [
        str((event.get("payload") or {}).get("text") or "")
        for event in events
        if event.get("type") == "narrative.completed"
    ]
    scenes: list[dict[str, Any]] = []
    all_sentences: list[dict[str, Any]] = []
    total_sentences = 0
    for text in narrations:
        raw = [
            item.strip() for item in re.split(r"[。！？!?；;\n]+", text) if item.strip()
        ]
        total_sentences += len(raw)
        sentences = _vad_sentences(text, lexicon)
        all_sentences.extend(sentences)
        if sentences:
            scenes.append(
                {
                    "valence": round(
                        sum(item["valence"] for item in sentences) / len(sentences),
                        3,
                    ),
                    "arousal": round(
                        sum(item["arousal"] for item in sentences) / len(sentences),
                        3,
                    ),
                    "sentences": len(sentences),
                }
            )
    if not all_sentences:
        return {"available": True, "scenes": [], "coverage": 0.0}
    valences = [item["valence"] for item in all_sentences]
    arousals = [item["arousal"] for item in all_sentences]
    return {
        "available": True,
        "scenes": scenes,
        "sentence_count": len(all_sentences),
        "coverage": (
            round(len(all_sentences) / total_sentences, 3) if total_sentences else 0
        ),
        "mean_valence": round(sum(valences) / len(valences), 3),
        "mean_arousal": round(sum(arousals) / len(arousals), 3),
        "arousal_std": round(
            statistics.pstdev(arousals) if len(arousals) > 1 else 0.0, 3
        ),
        "flat": (statistics.pstdev(arousals) < 0.08 if len(arousals) > 1 else True),
        "high_valence_low_arousal_rate": round(
            sum(
                1
                for item in all_sentences
                if item["valence"] > 0.2 and item["arousal"] < 0.3
            )
            / len(all_sentences),
            3,
        ),
    }


def _text_ngrams(text: str, size: int = 2) -> set[str]:
    chars = [char for char in str(text or "").lower() if char.isalnum()]
    if len(chars) < size:
        return {str(text or "")} if text else set()
    return {
        "".join(chars[index : index + size]) for index in range(len(chars) - size + 1)
    }


def tension_probe_score(
    actual_ending: str,
    predicted_endings: list[str],
    *,
    hit_threshold: float = 0.2,
) -> dict[str, Any]:
    """100-Endings 探针的确定性评分。

    预测结局与真实结局的字符二元组重合度达到阈值算命中；
    命中率越低，说明故事走向越难预测，张力越高。
    """
    actual_grams = _text_ngrams(actual_ending)
    predictions = [str(item) for item in predicted_endings if str(item).strip()]
    hits = 0
    rows = []
    for prediction in predictions:
        predicted = _text_ngrams(prediction)
        overlap = (
            len(actual_grams & predicted) / len(actual_grams) if actual_grams else 0.0
        )
        hit = overlap >= hit_threshold
        hits += 1 if hit else 0
        rows.append(
            {
                "prediction": prediction[:200],
                "overlap": round(overlap, 3),
                "hit": hit,
            }
        )
    total = len(predictions)
    hit_rate = round(hits / total, 3) if total else None
    return {
        "samples": total,
        "hit_threshold": hit_threshold,
        "hits": hits,
        "hit_rate": hit_rate,
        "tension": round(1 - hit_rate, 3) if hit_rate is not None else None,
        "rows": rows,
    }


def _percentile(values: list[int], ratio: float) -> int:
    if not values:
        return 0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(round((len(ordered) - 1) * ratio))))
    return ordered[index]


def _dialogue_chars(text: str) -> int:
    total = 0
    for left, right in (("「", "」"), ("“", "”"), ('"', '"')):
        start = 0
        while True:
            begin = text.find(left, start)
            if begin < 0:
                break
            end = text.find(right, begin + 1)
            if end < 0:
                break
            total += end - begin - 1
            start = end + 1
    return total


def case_fact_report(run_sheet: dict[str, Any]) -> dict[str, Any]:
    """生成式故事结构化事实覆盖率（非生成式/无 case_facts 时标记不可用）。"""
    facts = (run_sheet or {}).get("case_facts")
    if not isinstance(facts, dict) or not facts:
        return {"available": False}
    chain = [
        item
        for item in facts.get("causal_chain") or []
        if isinstance(item, dict)
    ]
    required_fields = ("who", "when", "where", "what", "why", "evidence")
    complete = sum(
        1
        for item in chain
        if all(str(item.get(field) or "").strip() for field in required_fields)
    )
    subject = str(facts.get("subject") or "")
    place = str(facts.get("place") or "")
    evidence_values = {
        str(item.get("evidence") or "")
        for item in chain
        if str(item.get("evidence") or "")
    }
    terms = {
        term
        for term in (
            subject,
            place,
            str(facts.get("item") or ""),
            str(facts.get("motive") or ""),
            str(facts.get("cause") or ""),
            *evidence_values,
        )
        if term
    }

    def _bigrams(text: str) -> set[str]:
        chars = [char for char in str(text or "").lower() if char.isalnum()]
        if len(chars) < 2:
            return set()
        return {
            "".join(chars[index : index + 2])
            for index in range(len(chars) - 1)
        }

    reference_text = json.dumps(facts, ensure_ascii=False)
    reference_grams = _bigrams(reference_text)

    def contains_any(text: str) -> bool:
        value = str(text or "")
        if any(term in value for term in terms):
            return True
        grams = _bigrams(value)
        if not grams or not reference_grams:
            return False
        # 模型生成的结构化事实常会用同义复述而非原词；用字符 bigram
        # 重合度作为诊断近似，避免把具体改写误判为“无具体事实”。
        return len(grams & reference_grams) / len(grams) >= 0.15

    clues = [c for c in run_sheet.get("clues") or [] if isinstance(c, dict)]
    clue_specific = sum(
        1
        for clue in clues
        if contains_any(str(clue.get("text") or ""))
        or contains_any(str(clue.get("critical_detail") or ""))
    )
    npc_knowledge = [
        str(item)
        for npc in run_sheet.get("npcs") or []
        if isinstance(npc, dict)
        for item in (npc.get("knowledge") or [])
    ]
    npc_specific = sum(1 for text in npc_knowledge if contains_any(text))
    worldbook = [
        str(item.get("text") or "")
        for item in run_sheet.get("worldbook") or []
        if isinstance(item, dict)
    ]
    worldbook_specific = sum(1 for text in worldbook if contains_any(text))
    conclusions = [
        str(item.get("text") or "")
        for item in run_sheet.get("conclusions") or []
        if isinstance(item, dict)
    ]
    conclusion_specific = sum(1 for text in conclusions if contains_any(text))
    return {
        "available": True,
        "causal_chain_length": len(chain),
        "complete_fact_count": complete,
        "complete_fact_rate": round(complete / len(chain), 3) if chain else None,
        "clue_specificity_rate": (
            round(clue_specific / len(clues), 3) if clues else None
        ),
        "npc_knowledge_specificity_rate": (
            round(npc_specific / len(npc_knowledge), 3) if npc_knowledge else None
        ),
        "worldbook_specificity_rate": (
            round(worldbook_specific / len(worldbook), 3) if worldbook else None
        ),
        "conclusion_specificity_rate": (
            round(conclusion_specific / len(conclusions), 3)
            if conclusions
            else None
        ),
        "method": "exact fact term or character-bigram overlap >= 0.15 with case_facts; diagnostic only",
    }


def narrative_depth_report(run_sheet: dict[str, Any]) -> dict[str, Any]:
    """P2 内容深度确定性统计：NPC 关系、误导线索、独立证据组、主题化结局。"""
    sheet = run_sheet if isinstance(run_sheet, dict) else {}
    npcs = [item for item in (sheet.get("npcs") or []) if isinstance(item, dict)]
    relation_edges = sum(
        len(item.get("relations") or [])
        for item in npcs
        if isinstance(item.get("relations"), list)
    )
    knowledge_tiers = sum(
        len(item.get("knowledge_tiers") or [])
        for item in npcs
        if isinstance(item.get("knowledge_tiers"), list)
    )
    clues = [item for item in (sheet.get("clues") or []) if isinstance(item, dict)]
    misleading = [
        item
        for item in clues
        if str(item.get("truth_status") or "true")
        in {"misleading", "forged"}
    ]
    conclusions = [
        item for item in (sheet.get("conclusions") or []) if isinstance(item, dict)
    ]
    evidence_group_counts = [
        len(item.get("evidence_groups") or [])
        for item in conclusions
        if isinstance(item.get("evidence_groups"), list)
    ]
    endings = [item for item in (sheet.get("endings") or []) if isinstance(item, dict)]
    theme_axes = sorted(
        {
            str(item.get("theme_axis") or "").strip()
            for item in endings
            if str(item.get("theme_axis") or "").strip()
        }
    )
    return {
        "npc_count": len(npcs),
        "npc_with_relations": sum(
            1 for item in npcs if item.get("relations")
        ),
        "npc_relation_edges": relation_edges,
        "npc_knowledge_tier_count": knowledge_tiers,
        "clue_count": len(clues),
        "misleading_clue_count": len(misleading),
        "misleading_clue_ids": [
            str(item.get("id") or "") for item in misleading
        ],
        "conclusion_count": len(conclusions),
        "conclusion_with_evidence_groups": sum(
            1 for count in evidence_group_counts if count > 0
        ),
        "max_evidence_groups": (
            max(evidence_group_counts) if evidence_group_counts else 0
        ),
        "ending_count": len(endings),
        "ending_theme_axes": theme_axes,
        "ending_theme_axis_count": len(theme_axes),
    }


def hook_lifecycle_report(events: list[dict[str, Any]]) -> dict[str, Any]:
    """钩子生命周期确定性统计：触发 / 延迟后果 / 已处理。"""
    triggered = sum(
        1 for event in events if event.get("type") == "character.hook"
    )
    followed_up = sum(
        1 for event in events if event.get("type") == "character.hook.followup"
    )
    resolved = sum(
        1 for event in events if event.get("type") == "character.hook.resolved"
    )
    return {
        "hooks_triggered": triggered,
        "hooks_followed_up": followed_up,
        "hooks_resolved": resolved,
        "followup_rate": (
            round(followed_up / triggered, 3) if triggered else None
        ),
        "resolution_rate": (
            round(resolved / triggered, 3) if triggered else None
        ),
    }


def terminal_wait_report(events: list[dict[str, Any]]) -> dict[str, Any]:
    """终局等待选择回合的信息增量/代价与重复选项统计。

    只看确定性的等待事件，不评价文案好坏；用于验证“等待选择不空转”。
    """
    wait_events = [
        event
        for event in events
        if event.get("type") == "node.choice_required"
    ]
    measured: list[dict[str, Any]] = []
    for event in wait_events:
        payload = _payload(event)
        wait = payload.get("terminal_wait")
        if not isinstance(wait, dict) or not wait:
            continue
        new_info = wait.get("new_info") or []
        consequence = wait.get("consequence") or {}
        has_delta = bool(new_info or consequence or payload.get("clues_gained"))
        wait_index = int(wait.get("wait_index") or 0)
        full_options = bool(payload.get("ending_choices"))
        options_changed = bool(wait.get("options_changed"))
        measured.append(
            {
                "wait_index": wait_index,
                "has_delta": has_delta,
                "full_options": full_options,
                "options_changed": options_changed,
                "repeated_full_options": (
                    wait_index > 1 and full_options and not options_changed
                ),
            }
        )
    total = len(measured)
    with_delta = sum(1 for item in measured if item["has_delta"])
    empty = [item for item in measured if not item["has_delta"]]
    return {
        "events": len(wait_events),
        "measured_events": total,
        "with_info_or_cost": with_delta,
        "info_or_cost_rate": round(with_delta / total, 3) if total else None,
        "empty_wait_events": len(empty),
        "repeated_full_option_events": sum(
            1 for item in measured if item["repeated_full_options"]
        ),
        "max_wait_index": max(
            (item["wait_index"] for item in measured), default=0
        ),
    }


def style_report(
    events: list[dict[str, Any]],
    run_sheet: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """风格/结构客观指标；只做诊断，不做质量硬门槛。"""
    narrations = [
        str((event.get("payload") or {}).get("text") or "")
        for event in events
        if event.get("type") == "narrative.completed"
    ]
    actions = [
        str((event.get("payload") or {}).get("text") or "")
        for event in events
        if event.get("type") == "action.declared"
    ]
    narration_chars = [len(text) for text in narrations]
    action_chars = [len(text) for text in actions]
    dialogue = sum(_dialogue_chars(text) for text in narrations)
    npc_names = [
        str(item.get("name"))
        for item in ((run_sheet or {}).get("npcs") or [])
        if isinstance(item, dict) and item.get("name")
    ]
    npc_mentions = {
        name: sum(text.count(name) for text in narrations) for name in npc_names
    }
    checks = sum(
        1 for event in events if event.get("type") in {"check.resolved", "check.hidden"}
    )
    transitions = sum(1 for event in events if event.get("type") == "map.token_moved")
    ending_summary = next(
        (
            str((event.get("payload") or {}).get("summary") or "")
            for event in reversed(events)
            if event.get("type") == "ending.reached"
        ),
        "",
    )
    return {
        "narrations": len(narrations),
        "actions": len(actions),
        "narration_chars_avg": (
            round(sum(narration_chars) / len(narration_chars), 1)
            if narration_chars
            else 0
        ),
        "narration_chars_p95": _percentile(narration_chars, 0.95),
        "narration_chars_max": max(narration_chars, default=0),
        "action_chars_avg": (
            round(sum(action_chars) / len(action_chars), 1) if action_chars else 0
        ),
        "dialogue_char_rate": (
            round(dialogue / sum(narration_chars), 3) if sum(narration_chars) else 0
        ),
        "npc_mentions": npc_mentions,
        "checks_per_action": (round(checks / len(actions), 2) if actions else 0),
        "scene_transitions": transitions,
        "ending_chars": len(ending_summary),
    }


def world_response_report(events: list[dict[str, Any]]) -> dict[str, Any]:
    """回合级世界回应：NPC、环境、时间或道具是否对行动产生后果。

    只统计事件，不判断文采；用于 A3 的确定性部分。
    """
    turns = _events_by_turn(events)
    rows: list[dict[str, Any]] = []
    for index, turn in enumerate(turns):
        response_events = [
            event
            for event in turn["events"][1:]
            if event.get("type") in _WORLD_RESPONSE_TYPES
        ]
        npc = [
            event
            for event in response_events
            if event.get("type") in {"npc.talk", "npc.event"}
        ]
        item = [
            event
            for event in response_events
            if str(event.get("type") or "").startswith("item.")
        ]
        map_changed = [
            event
            for event in response_events
            if event.get("type") in {"map.token_moved", "world.change"}
        ]
        time_advanced = False
        for event in response_events:
            payload = event.get("payload") or {}
            if event.get("type") == "state.changed" and payload.get("field") in {
                "clock_min",
                "world_clock_min",
            }:
                time_advanced = True
            if event.get("type") == "system.message" and (
                payload.get("world_clock_min") is not None
                or payload.get("hook_followup")
            ):
                time_advanced = True
        rows.append(
            {
                "index": index,
                "action": turn.get("action") or "",
                "response_events": [
                    {
                        "seq": event.get("seq"),
                        "type": event.get("type"),
                    }
                    for event in response_events
                ],
                "npc_responded": bool(npc),
                "environment_changed": bool(map_changed or item),
                "time_advanced": time_advanced,
                "responded": bool(response_events),
                "meaningful": bool(npc or map_changed or item or time_advanced),
            }
        )
    total = len(rows)
    return {
        "turns": rows,
        "summary": {
            "turns": total,
            "responded": sum(1 for row in rows if row["responded"]),
            "meaningful": sum(1 for row in rows if row["meaningful"]),
            "npc": sum(1 for row in rows if row["npc_responded"]),
            "environment": sum(1 for row in rows if row["environment_changed"]),
            "time": sum(1 for row in rows if row["time_advanced"]),
            "response_rate": (
                round(sum(1 for row in rows if row["responded"]) / total, 3)
                if total
                else None
            ),
            "meaningful_rate": (
                round(sum(1 for row in rows if row["meaningful"]) / total, 3)
                if total
                else None
            ),
        },
    }


def element_integration_report(
    events: list[dict[str, Any]],
    elements: list[str],
    *,
    start_seq: int = 0,
) -> dict[str, Any]:
    """检查注入元素在后续叙事/线索/道具/结局中的保留与整合。

    只做可观察文本匹配，不判断文采；用于 A2 次要节点创造力/一致性的
    确定性部分。
    """
    wanted = [str(item).strip() for item in elements if str(item).strip()]
    rows: list[dict[str, Any]] = []
    for element in wanted:
        mentions = []
        for event in events:
            if int(event.get("seq") or 0) <= start_seq:
                continue
            if event.get("type") not in _TEXT_EVENT_TYPES:
                continue
            text = _event_text(event)
            if element in text:
                mentions.append(
                    {
                        "seq": event.get("seq"),
                        "type": event.get("type"),
                        "visibility": event.get("visibility"),
                    }
                )
        narrative = [item for item in mentions if item["type"] == "narrative.completed"]
        non_narrative = [
            item for item in mentions if item["type"] != "narrative.completed"
        ]
        rows.append(
            {
                "element": element,
                "mentions": mentions,
                "mention_count": len(mentions),
                "retained": len(mentions) >= 2,
                "integrated": bool(narrative) and bool(non_narrative),
                "first_seq": mentions[0]["seq"] if mentions else None,
                "last_seq": mentions[-1]["seq"] if mentions else None,
            }
        )
    total = len(rows)
    return {
        "elements": rows,
        "summary": {
            "total": total,
            "retained": sum(1 for item in rows if item["retained"]),
            "integrated": sum(1 for item in rows if item["integrated"]),
            "retention_rate": (
                round(sum(1 for item in rows if item["retained"]) / total, 3)
                if total
                else None
            ),
            "integration_rate": (
                round(sum(1 for item in rows if item["integrated"]) / total, 3)
                if total
                else None
            ),
        },
    }


def room_report(
    room_id: int,
    *,
    snapshot_limit: int = 500,
    elements: list[str] | None = None,
) -> dict[str, Any]:
    """一局的结构报告；只读，不改变房间。"""
    repo = GameRepository()
    with db_session() as session:
        room = repo.get_room(session, room_id)
        if room is None:
            raise ValueError(f"房间不存在：{room_id}")
        events = repo.list_events(session, room.id)
        snapshots = DebugSnapshotService().list(session, room.id, limit=snapshot_limit)
        state = dict(room.state_json or {})
        run_sheet = dict(room.run_sheet_json or {})
        room_info = {
            "id": room.id,
            "code": room.code,
            "title": room.title,
            "module_id": room.module_id,
            "ruleset_id": room.ruleset_id,
            "status": room.status,
            "started_at": str(room.started_at or ""),
            "ended_at": str(room.ended_at or ""),
        }
    turns = _events_by_turn(events)
    checks_per_turn = [
        sum(
            1
            for event in turn["events"]
            if event.get("type") in {"check.resolved", "check.hidden"}
        )
        for turn in turns
    ]
    ai_per_narrative = _ai_messages_per_narrative(events)
    node_path = [
        {
            "node_id": _payload(event).get("node_id"),
            "next": _payload(event).get("next"),
            "outcome": _payload(event).get("outcome"),
            "ending_id": _payload(event).get("ending_id"),
        }
        for event in events
        if event.get("type") == "node.resolved"
    ]
    ending_event = next(
        (
            _payload(event)
            for event in reversed(events)
            if event.get("type") == "ending.reached"
        ),
        {},
    )
    resolved = {str(item) for item in (state.get("resolved_nodes") or [])}
    node_ids = [
        str(node.get("id"))
        for node in (run_sheet.get("key_nodes") or [])
        if isinstance(node, dict) and node.get("id")
    ]
    unresolved = [node_id for node_id in node_ids if node_id not in resolved]
    graph = module_graph_report(run_sheet)
    snapshot_metrics = _snapshot_metrics(snapshots)
    visible_errors = _visible_tool_errors(events)
    max_checks = max(checks_per_turn) if checks_per_turn else 0
    max_ai = max(ai_per_narrative) if ai_per_narrative else 0
    gates = {
        "graph": {
            "ok": graph["status"] != "fail",
            "status": graph["status"],
        },
        "single_public_check_per_turn": {
            "ok": max_checks <= 1,
            "max": max_checks,
        },
        "single_ai_message_per_narrative": {
            "ok": max_ai <= 1,
            "max": max_ai,
        },
        "no_visible_tool_errors": {
            "ok": visible_errors == 0,
            "count": visible_errors,
        },
        "required_fact_recall": {
            "ok": (
                snapshot_metrics["required_fact_recall_avg"] is None
                or snapshot_metrics["required_fact_recall_avg"] >= 0.95
            ),
            "value": snapshot_metrics["required_fact_recall_avg"],
        },
    }
    failed = [name for name, gate in gates.items() if not gate["ok"]]
    element_report = element_integration_report(events, elements) if elements else None
    return {
        "schema_version": SCHEMA_VERSION,
        "kind": "room",
        "room": room_info,
        "observed": {
            "actions": len(turns),
            "public_checks": sum(
                1 for event in events if event.get("type") == "check.resolved"
            ),
            "hidden_checks": sum(
                1 for event in events if event.get("type") == "check.hidden"
            ),
            "checks_per_turn": checks_per_turn,
            "ai_messages_per_narrative": ai_per_narrative,
            "visible_tool_errors": visible_errors,
            "items_created": sum(
                1 for event in events if event.get("type") == "item.created"
            ),
            "items_used": sum(
                1 for event in events if event.get("type") == "item.used"
            ),
            "clues": list(state.get("clues") or []),
            "resolved_nodes": sorted(resolved),
            "unresolved_nodes": unresolved,
            "node_path": node_path,
            "ending": ending_event,
            "terminal_wait": terminal_wait_report(events),
            "hook_lifecycle": hook_lifecycle_report(events),
            "case_fact_specificity": case_fact_report(run_sheet),
            "narrative_depth": narrative_depth_report(run_sheet),
            "story_depth": story_depth_report(run_sheet),
            "story_planning": story_planning_report(run_sheet),
            "story_review": {
                key: (run_sheet.get("story_review") or {}).get(key)
                for key in (
                    "ok",
                    "error_count",
                    "warning_count",
                    "revision_count",
                    "llm_review_used",
                    "llm_review_status",
                    "llm_issues",
                    "revision_diff",
                    "rubric",
                    "segmented_quality",
                )
                if isinstance(run_sheet.get("story_review"), dict)
            },
            "foreshadowing_lifecycle": foreshadow_state_report(
                run_sheet, state, events
            ),
            "item_usage_rate": (
                round(
                    sum(
                        1
                        for event in events
                        if event.get("type") == "item.used"
                    )
                    / max(
                        1,
                        sum(
                            1
                            for event in events
                            if event.get("type") == "item.created"
                        ),
                    ),
                    3,
                )
                if any(event.get("type") == "item.created" for event in events)
                else None
            ),
            **snapshot_metrics,
        },
        "element_integration": element_report,
        "world_response": world_response_report(events),
        "style": style_report(events, run_sheet),
        "vad": vad_arc_report(events),
        "graph": graph,
        "gates": gates,
        "failed_gates": failed,
        "status": "pass" if not failed else "fail",
    }


def golden_report(
    golden: dict[str, Any],
    *,
    elements: list[str] | None = None,
) -> dict[str, Any]:
    """黄金集报告：历史观测 vs 当前回归目标。"""
    observed = golden.get("observed") or {}
    expectations = golden.get("expectations") or {}
    checks = [int(item) for item in (observed.get("checks_per_turn") or [])]
    ai = [int(item) for item in (observed.get("ai_messages_per_narrative") or [])]
    observed_checks_max = max(checks) if checks else 0
    observed_ai_max = max(ai) if ai else 0
    gates = {
        "single_public_check_per_turn": {
            "ok": observed_checks_max
            <= int(expectations.get("public_checks_per_turn_max") or 1),
            "max": observed_checks_max,
            "target": int(expectations.get("public_checks_per_turn_max") or 1),
        },
        "single_ai_message_per_narrative": {
            "ok": observed_ai_max
            <= int(expectations.get("ai_messages_per_narrative_max") or 1),
            "max": observed_ai_max,
            "target": int(expectations.get("ai_messages_per_narrative_max") or 1),
        },
        "no_visible_tool_errors": {
            "ok": int(observed.get("visible_tool_errors") or 0) == 0,
            "count": int(observed.get("visible_tool_errors") or 0),
        },
        "completed": {
            "ok": bool(expectations.get("completed")),
            "expected": bool(expectations.get("completed")),
        },
        "ending_id": {
            "ok": bool((observed.get("ending") or {}).get("ending_id"))
            and (observed.get("ending") or {}).get("ending_id")
            == expectations.get("ending_id"),
            "observed": (observed.get("ending") or {}).get("ending_id"),
            "expected": expectations.get("ending_id"),
        },
    }
    failed = [name for name, gate in gates.items() if not gate["ok"]]
    return {
        "schema_version": SCHEMA_VERSION,
        "kind": "golden",
        "source": golden.get("source") or {},
        "observed": observed,
        "expectations": expectations,
        "review": golden.get("review") or {},
        "element_integration": (
            element_integration_report(golden.get("events") or [], elements)
            if elements
            else None
        ),
        "world_response": world_response_report(golden.get("events") or []),
        "style": style_report(golden.get("events") or []),
        "structure": structure_summary(golden),
        "vad": vad_arc_report(golden.get("events") or []),
        "gates": gates,
        "failed_gates": failed,
        "status": "pass" if not failed else "fail",
        "historical": True,
    }
