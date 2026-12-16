"""故事量化代理指标：文本基础层 + 结构/节奏/情绪 + 人物一致性。

只做分层观测与经验沉淀，不输出单一“故事总分”。硬指标复用
``story_eval_service`` 的确定性报告，软指标（人工评分/读者行为）仅
在数据存在时输出，缺失则明确标记不适用。

用法：
    .venv/bin/python scripts/story_quant_metrics.py \
        --module app/content/packs/core_coc7e/modules/the_sleepless_castle.json \
        --golden data/golden/stories/the_sleepless_castle_room3.json \
        --golden data/golden/stories/the_sleepless_castle_room5.json \
        --golden data/golden/stories/the_sleepless_castle_room104.json \
        --out data/golden/eval/the_sleepless_castle_quant_20261216.json
"""

from __future__ import annotations

import argparse
import collections
import json
import math
import re
import statistics
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.application.story_eval_service import (  # noqa: E402
    _dialogue_chars,
    golden_report,
    module_graph_report,
    _load_vad_lexicon,
    _vad_sentences,
)

CJK_RE = re.compile(r"[一-鿿]")
SENTENCE_SPLIT = re.compile(r"[。！？!?；;\n]+")
QUOTE_PAIRS = (("「", "」"), ("“", "”"), ('"', '"'))

# 透明度说明：以下是启发式词表，只用于拆“叙述/动作/心理/对话”配比，
# 没有绝对好坏，也不是语言学精确分词。
PSYCH_WORDS = (
    "觉得",
    "感到",
    "心里",
    "心头",
    "意识",
    "记得",
    "忘了",
    "害怕",
    "紧张",
    "犹豫",
    "怀疑",
    "担心",
    "恐惧",
    "希望",
    "以为",
    "仿佛",
    "似乎",
    "判断",
    "隐瞒",
    "秘密",
    "不安",
    "冷静",
    "克制",
    "疲惫",
)
ACTION_WORDS = (
    "走",
    "跑",
    "推",
    "拉",
    "拿",
    "握",
    "抬",
    "转",
    "看",
    "望",
    "听",
    "翻",
    "查",
    "按",
    "割",
    "刻",
    "写",
    "开",
    "关",
    "撞",
    "退",
    "停",
    "伸",
    "蹲",
    "抓",
    "碰",
    "敲",
    "响",
    "动",
    "离开",
    "转身",
    "进入",
    "站",
    "坐",
    "举",
    "放",
    "递",
    "接",
    "打开",
    "合上",
    "摸索",
    "检查",
    "观察",
    "询问",
    "喊",
    "叫",
)

ENTITY_LEXICON = [
    "威廉·哈珀",
    "威廉",
    "艾达·莫罗",
    "艾达",
    "卢卡斯·费恩",
    "卢卡斯",
    "玛拉·沃斯",
    "玛拉",
    "维尔太太",
    "艾德蒙·维尔",
    "艾德蒙",
    "黑鸦堡",
    "门厅",
    "镜厅",
    "地窖",
    "塔楼卧室",
    "塔楼",
    "钟楼",
    "档案馆",
    "录音带",
    "旧日记",
    "怀表",
    "镇静剂",
    "钥匙",
    "钟绳",
    "钟锤",
    "灵魂之书",
    "日记页",
    "纸页",
    "铜片",
    "拓片",
    "名字",
]


def _gb2312_level_chars(lead_start: int, lead_end: int) -> set[str]:
    chars: set[str] = set()
    for first in range(lead_start, lead_end + 1):
        for second in range(0xA1, 0xFF):
            try:
                char = bytes([first, second]).decode("gb2312")
            except UnicodeDecodeError:
                continue
            if CJK_RE.match(char):
                chars.add(char)
    return chars


GB2312_LEVEL1 = _gb2312_level_chars(0xB0, 0xD7)
GB2312_LEVEL2 = _gb2312_level_chars(0xD8, 0xF7)


def _sentences(text: str) -> list[str]:
    items = []
    for raw in SENTENCE_SPLIT.split(str(text or "")):
        item = raw.strip()
        if item:
            items.append(item)
    return items


def _quote_spans(text: str) -> list[str]:
    spans: list[str] = []
    for left, right in QUOTE_PAIRS:
        start = 0
        while True:
            begin = text.find(left, start)
            if begin < 0:
                break
            end = text.find(right, begin + 1)
            if end < 0:
                break
            spans.append(text[begin + 1 : end])
            start = end + 1
    return spans


def _mattr(tokens: list[str], window: int = 100) -> float:
    if not tokens:
        return 0.0
    if len(tokens) <= window:
        return round(len(set(tokens)) / len(tokens), 3)
    values = [
        len(set(tokens[i : i + window])) / window
        for i in range(0, len(tokens) - window + 1)
    ]
    return round(sum(values) / len(values), 3)


def _mtld_one(tokens: list[str], threshold: float = 0.72) -> float:
    if not tokens:
        return 0.0
    factors = 0.0
    types: set[str] = set()
    count = 0
    for token in tokens:
        types.add(token)
        count += 1
        if count % 10 == 0 or count == len(tokens):
            ttr = len(types) / count
            if ttr <= threshold:
                factors += 1.0
                types = set()
                count = 0
    if count > 0:
        ttr = len(types) / count
        factors += (1 - ttr) / (1 - threshold)
    return len(tokens) / factors if factors else float(len(tokens))


def _mtld(tokens: list[str]) -> float:
    if not tokens:
        return 0.0
    forward = _mtld_one(tokens)
    backward = _mtld_one(list(reversed(tokens)))
    return round((forward + backward) / 2, 2)


def _char_bigrams(text: str) -> list[str]:
    chars = [c for c in text if CJK_RE.match(c)]
    return ["".join(chars[i : i + 2]) for i in range(max(0, len(chars) - 1))]


def _ngram_repetition(text: str, size: int = 5) -> dict[str, Any]:
    # 只看中文连续 5-gram，避免模板占位符（如 {value}）干扰。
    chars = [c for c in text if CJK_RE.match(c)]
    total = max(0, len(chars) - size + 1)
    grams = ["".join(chars[i : i + size]) for i in range(total)]
    counter = collections.Counter(grams)
    repeated_occurrences = sum(v for v in counter.values() if v > 1)
    repeated_unique = sum(1 for v in counter.values() if v > 1)
    top = [
        {"gram": gram, "count": count}
        for gram, count in counter.most_common(8)
        if count > 1
    ]
    return {
        "n": size,
        "total": total,
        "unique": len(counter),
        f"repeated_occurrence_rate_{size}gram": (
            round(repeated_occurrences / total, 3) if total else 0.0
        ),
        f"repeated_unique_rate_{size}gram": (
            round(repeated_unique / max(1, len(counter)), 3) if total else 0.0
        ),
        "top_repeated": top,
    }


def _entropy(text: str) -> float:
    chars = [c for c in text if CJK_RE.match(c)]
    if not chars:
        return 0.0
    counter = collections.Counter(chars)
    total = len(chars)
    return round(
        -sum((n / total) * math.log2(n / total) for n in counter.values()), 3
    )


def _mix_profile(text: str) -> dict[str, Any]:
    sentences = _sentences(text)
    counts = {"dialogue": 0, "psychological": 0, "action": 0, "description": 0}
    for sentence in sentences:
        spans = _quote_spans(sentence)
        if spans and sum(len(s) for s in spans) >= max(1, len(sentence) // 4):
            counts["dialogue"] += len(sentence)
        elif any(word in sentence for word in PSYCH_WORDS):
            counts["psychological"] += len(sentence)
        elif any(word in sentence for word in ACTION_WORDS):
            counts["action"] += len(sentence)
        else:
            counts["description"] += len(sentence)
    total = sum(counts.values()) or 1
    return {
        "sentence_count": len(sentences),
        "proportions": {
            key: round(value / total, 3) for key, value in counts.items()
        },
        "note": "启发式句级分类；只观察配比，不做质量高下判断。",
    }


def _common_char_profile(text: str) -> dict[str, Any]:
    chars = [c for c in text if CJK_RE.match(c)]
    total = len(chars) or 1
    level1 = sum(1 for c in chars if c in GB2312_LEVEL1)
    level2 = sum(1 for c in chars if c in GB2312_LEVEL2)
    outside = total - level1 - level2
    return {
        "common_char_count": total,
        "gb2312_level1_coverage": round(level1 / total, 3),
        "gb2312_level2_rate": round(level2 / total, 3),
        "outside_gb2312_rate": round(outside / total, 3),
        "note": (
            "仓库不含常用 1500/2500/3500 频率表；以 GB2312 一级字库(3755字)"
            "覆盖率与二级/字库外字符占比作为可读性代理。"
        ),
    }


def _entity_density(text: str) -> dict[str, Any]:
    cjk_count = len(CJK_RE.findall(text)) or 1
    counts = {
        name: text.count(name)
        for name in ENTITY_LEXICON
        if text.count(name)
    }
    total_mentions = sum(counts.values())
    return {
        "entity_mentions": total_mentions,
        "unique_entities": len(counts),
        "entity_mentions_per_1000_cjk": round(total_mentions / cjk_count * 1000, 2),
        "top_entities": [
            [name, count]
            for name, count in sorted(counts.items(), key=lambda x: -x[1])[:8]
        ],
    }


def text_metrics(
    text: str, *, dialogue_units: list[str] | None = None
) -> dict[str, Any]:
    text = str(text or "")
    cjk = [c for c in text if CJK_RE.match(c)]
    sentences = _sentences(text)
    lengths = [len(sentence) for sentence in sentences]
    # 按单条叙事/条目分别配对引号，避免未闭合引号跨回合吞并整段文本。
    units = dialogue_units if dialogue_units is not None else text.split("\n\n")
    dialogue_chars = sum(_dialogue_chars(unit) for unit in units)
    bigrams = _char_bigrams(text)
    bigram_counter = collections.Counter(bigrams)
    hapax_bigrams = sum(1 for v in bigram_counter.values() if v == 1)
    char_counter = collections.Counter(cjk)
    hapax_chars = sum(1 for v in char_counter.values() if v == 1)
    quote_spans = _quote_spans(text)
    start_counter = collections.Counter(
        "".join(c for c in sentence if CJK_RE.match(c))[:2]
        for sentence in sentences
        if "".join(c for c in sentence if CJK_RE.match(c))
    )
    repeated_starts = sum(v for v in start_counter.values() if v > 1)
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    return {
        "chars_total": len(text),
        "cjk_chars": len(cjk),
        "sentence_count": len(sentences),
        "paragraph_count": len(paragraphs),
        "avg_sentence_chars": (
            round(statistics.mean(lengths), 2) if lengths else 0
        ),
        "sentence_stdev": (
            round(statistics.pstdev(lengths), 2) if len(lengths) > 1 else 0
        ),
        "long_sentence_ratio_gt40": (
            round(sum(1 for n in lengths if n > 40) / len(lengths), 3)
            if lengths
            else 0
        ),
        "max_sentence_chars": max(lengths, default=0),
        "mattr_char_w100": _mattr(cjk, 100),
        "mtld_char": _mtld(cjk),
        "hapax_char_ratio": round(hapax_chars / max(1, len(char_counter)), 3),
        "hapax_bigram_ratio": round(
            hapax_bigrams / max(1, len(bigram_counter)), 3
        ),
        "char_entropy_bits": _entropy(text),
        "repetition_5gram": _ngram_repetition(text, 5),
        "sentence_start_repeated_rate": (
            round(repeated_starts / len(sentences), 3) if sentences else 0
        ),
        "dialogue_ratio": (
            round(dialogue_chars / max(1, len(text)), 3) if text else 0
        ),
        "dialogue_spans": len(quote_spans),
        "mix_profile": _mix_profile(text),
        "common_chars": _common_char_profile(text),
        "entity_density": _entity_density(text),
    }


def module_public_corpus(module: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """抽取玩家可见的模组公开文本（排除 gm_truth / NPC secret / 暗线）。"""
    entries: list[tuple[str, str]] = []

    def add(kind: str, value: Any) -> None:
        text = str(value or "").strip()
        if text:
            entries.append((kind, text))

    add("title", module.get("title"))
    add("premise", module.get("premise"))
    add("opening", module.get("opening"))
    for item in module.get("worldbook") or []:
        add("worldbook", item.get("text"))
    for node in module.get("key_nodes") or []:
        add("node_title", node.get("title"))
        for fact in node.get("required_facts") or []:
            add("node_fact", fact)
        for link in node.get("links") or []:
            add("node_bridge", link.get("bridge"))
        for value in (node.get("guidance") or {}).values():
            add("node_guidance", value)
    for clue in module.get("clues") or []:
        add("clue", clue.get("text"))
        add("clue_critical_detail", clue.get("critical_detail"))
    for ending in module.get("endings") or []:
        add("ending_title", ending.get("title"))
        add("ending_summary", ending.get("summary"))
        add("ending_epilogue", ending.get("epilogue"))
        add("ending_choice_label", ending.get("choice_label"))
        add("ending_choice_narrative", ending.get("choice_narrative"))
    for npc in module.get("npcs") or []:
        add("npc_reply", npc.get("reply"))
        for item in npc.get("knowledge") or []:
            add("npc_knowledge", item)
        for tier in npc.get("knowledge_tiers") or []:
            if isinstance(tier, list):
                for item in tier:
                    add("npc_knowledge_tier", item)
            else:
                add("npc_knowledge_tier", tier)
    for event in module.get("world_events") or []:
        add("world_event", event.get("text"))
    for hook in module.get("hook_events") or []:
        add("hook", hook.get("text"))
        add("hook_followup", (hook.get("followup") or {}).get("text"))
    for event in module.get("npc_events") or []:
        add("npc_event", event.get("text"))

    # 去重但保留首次出现顺序；记录被合并的重复条目数（世界书/线索冗余）。
    seen: set[str] = set()
    unique: list[tuple[str, str]] = []
    duplicates = 0
    for kind, text in entries:
        if text in seen:
            duplicates += 1
            continue
        seen.add(text)
        unique.append((kind, text))
    corpus = "\n\n".join(text for _, text in unique)
    meta = {
        "entry_count": len(entries),
        "unique_entry_count": len(unique),
        "duplicate_entry_count": duplicates,
        "kinds": dict(collections.Counter(kind for kind, _ in unique)),
        "excluded_private_fields": [
            "gm_truth",
            "npcs[].secret",
            "pregens[].secret_line",
            "conclusions(内部映射)",
            "key_nodes[].flags_by_outcome(内部状态)",
        ],
    }
    meta["dialogue_units"] = [text for _, text in unique]
    return corpus, meta


def module_structure_metrics(module: dict[str, Any]) -> dict[str, Any]:
    graph = module_graph_report(module)
    clues = module.get("clues") or []
    conclusions = module.get("conclusions") or []
    endings = module.get("endings") or []
    clue_by_id = {str(c.get("id")): c for c in clues if isinstance(c, dict)}
    referenced: set[str] = set()
    conclusion_rows = []
    for conclusion in conclusions:
        pool = [
            str(item)
            for item in (conclusion.get("evidence_pool") or [])
            if str(item) in clue_by_id
        ]
        referenced.update(pool)
        groups = {
            str((clue_by_id.get(clue_id) or {}).get("source_group") or "")
            for clue_id in pool
        }
        groups.discard("")
        conclusion_rows.append(
            {
                "id": conclusion.get("id"),
                "evidence_pool": len(pool),
                "independent_source_groups": len(groups),
                "min_evidence": conclusion.get("min_evidence"),
                "independent_groups_required": conclusion.get(
                    "independent_groups"
                ),
            }
        )
    node_beats = sum(
        max(1, int(node.get("beats_required") or 1))
        for node in (module.get("key_nodes") or [])
        if isinstance(node, dict)
    )
    return {
        "graph_status": graph["status"],
        "node_count": graph["node_count"],
        "link_count": graph["link_count"],
        "reachable_nodes": len(graph["reachable_nodes"]),
        "cycles": len(graph["cycles"]),
        "unknown_links": len(graph["unknown_links"]),
        "terminal_nodes": graph["terminal_nodes"],
        "required_facts": graph["required_fact_count"],
        "clue_count": len(clues),
        "clue_tiers": dict(
            collections.Counter(str(c.get("tier") or "core") for c in clues)
        ),
        "clue_source_groups": dict(
            collections.Counter(
                str(c.get("source_group") or "unknown") for c in clues
            )
        ),
        "clue_to_conclusion_recovery": {
            "referenced_clues": len(referenced),
            "total_clues": len(clues),
            "rate": round(len(referenced) / max(1, len(clues)), 3),
            "unreferenced": sorted(set(clue_by_id) - referenced),
        },
        "conclusions": conclusion_rows,
        "ending_count": len(endings),
        "ending_choice_count": sum(
            1 for e in endings if isinstance(e, dict) and e.get("choice")
        ),
        "ending_guaranteed": [
            e.get("id") for e in endings if e.get("guaranteed")
        ],
        "ending_default": [e.get("id") for e in endings if e.get("default")],
        "hook_event_count": len(module.get("hook_events") or []),
        "world_event_count": len(module.get("world_events") or []),
        "worldbook_entry_count": len(module.get("worldbook") or []),
        "san_trigger_count": len(module.get("san_triggers") or []),
        "npc_count": len(module.get("npcs") or []),
        "npc_knowledge_count": len(
            ((module.get("npcs") or [{}])[0]).get("knowledge") or []
        ),
        "npc_knowledge_tier_count": len(
            ((module.get("npcs") or [{}])[0]).get("knowledge_tiers") or []
        ),
        "total_beats_required": node_beats,
        "average_beats_per_node": round(
            node_beats / max(1, graph["node_count"]), 2
        ),
        "target_duration_min": (module.get("duration") or {}).get("target_min"),
        "hard_max_min": (module.get("duration") or {}).get("hard_max_min"),
        "preset_tier": module.get("preset_tier"),
    }


def _check_outcome_distribution(events: list[dict[str, Any]]) -> dict[str, int]:
    counter: collections.Counter[str] = collections.Counter()
    for event in events:
        if event.get("type") != "check.resolved":
            continue
        state = str((event.get("payload") or {}).get("state") or "unknown")
        counter[state] += 1
    return dict(counter)


def _character_share(
    narrations: list[str],
    turns: list[dict[str, Any]],
) -> dict[str, Any]:
    combined = "\n".join(narrations)
    names = {
        "威廉·哈珀": ["威廉·哈珀", "威廉"],
        "艾达·莫罗": ["艾达·莫罗", "艾达"],
        "卢卡斯·费恩": ["卢卡斯·费恩", "卢卡斯"],
        "玛拉·沃斯": ["玛拉·沃斯", "玛拉"],
        "维尔太太": ["维尔太太"],
    }
    narration_mentions = {}
    for canonical, aliases in names.items():
        narration_mentions[canonical] = sum(combined.count(alias) for alias in aliases)
    ai_lines: collections.Counter[str] = collections.Counter()
    for turn in turns:
        for item in turn.get("ai_chat") or []:
            author = str(item.get("author_name") or "未知")
            ai_lines[author] += len(str(item.get("text") or ""))
    total_mentions = sum(narration_mentions.values()) or 1
    shares = {
        name: round(value / total_mentions, 3)
        for name, value in narration_mentions.items()
    }
    # Gini 仅看叙事提及分布，越接近 0 越均衡。
    values = sorted(narration_mentions.values())
    n = len(values)
    gini = (
        (
            sum((2 * (i + 1) - n - 1) * value for i, value in enumerate(values))
            / (n * sum(values))
        )
        if n and sum(values)
        else 0.0
    )
    total_ai_chars = sum(ai_lines.values()) or 1
    return {
        "narration_mentions": narration_mentions,
        "narration_mention_shares": shares,
        "narration_mention_gini": round(gini, 3),
        "ai_dialogue_chars": dict(ai_lines),
        "ai_dialogue_shares": {
            name: round(chars / total_ai_chars, 3)
            for name, chars in ai_lines.items()
        },
    }


def _vad_extra(golden: dict[str, Any]) -> dict[str, Any]:
    """: 在既有 VAD 报告之外补充逐回合曲线统计。"""
    lexicon = _load_vad_lexicon()
    events = golden.get("events") or []
    narrations = [
        str((event.get("payload") or {}).get("text") or "")
        for event in events
        if event.get("type") == "narrative.completed"
    ]
    turn_valence: list[float] = []
    turn_arousal: list[float] = []
    valid_turn_indexes: list[int] = []
    covered_sentences = 0
    total_sentences = 0
    for index, text in enumerate(narrations):
        raw = [s.strip() for s in SENTENCE_SPLIT.split(text) if s.strip()]
        total_sentences += len(raw)
        rows = _vad_sentences(text, lexicon)
        covered_sentences += len(rows)
        if rows:
            turn_valence.append(
                round(sum(r["valence"] for r in rows) / len(rows), 3)
            )
            turn_arousal.append(
                round(sum(r["arousal"] for r in rows) / len(rows), 3)
            )
            valid_turn_indexes.append(index)
        else:
            turn_valence.append(None)  # type: ignore[arg-type]
            turn_arousal.append(None)  # type: ignore[arg-type]
    valid = [v for v in turn_arousal if v is not None]
    peak_index = (
        valid_turn_indexes[max(range(len(valid)), key=lambda i: valid[i])]
        if valid
        else None
    )
    first_third = (
        statistics.mean(valid[: max(1, len(valid) // 3)]) if valid else None
    )
    last_third = (
        statistics.mean(valid[-max(1, len(valid) // 3) :]) if valid else None
    )
    slope_label = "insufficient_coverage"
    if valid and first_third is not None and last_third is not None:
        delta = last_third - first_third
        if abs(delta) < 0.05:
            slope_label = "flat"
        elif delta > 0:
            slope_label = "late_rising"
        else:
            slope_label = "early_peaking_or_falling"
    return {
        "lexicon_size": len(lexicon),
        "sentence_coverage": (
            round(covered_sentences / total_sentences, 3)
            if total_sentences
            else 0
        ),
        "turn_valence": turn_valence,
        "turn_arousal": turn_arousal,
        "valid_turn_count": len(valid),
        "peak_turn_index": peak_index,
        "first_third_arousal": (
            round(first_third, 3) if first_third is not None else None
        ),
        "last_third_arousal": (
            round(last_third, 3) if last_third is not None else None
        ),
        "curve_label_heuristic": slope_label,
        "note": "起步 VAD 词典覆盖有限，只做诊断，不下强质量结论。",
    }


def _module_vad_profile(text: str) -> dict[str, Any]:
    lexicon = _load_vad_lexicon()
    sentences = _sentences(text)
    hits = _vad_sentences(text, lexicon)
    if not sentences:
        return {"available": False}
    valences = [item["valence"] for item in hits]
    arousals = [item["arousal"] for item in hits]
    return {
        "available": bool(hits),
        "lexicon_size": len(lexicon),
        "sentence_count": len(sentences),
        "covered_sentence_rate": round(len(hits) / len(sentences), 3),
        "mean_valence": (
            round(sum(valences) / len(valences), 3) if valences else None
        ),
        "mean_arousal": (
            round(sum(arousals) / len(arousals), 3) if arousals else None
        ),
        "arousal_std": (
            round(statistics.pstdev(arousals), 3)
            if len(arousals) > 1
            else 0.0
        ),
        "note": "只覆盖词典命中的句子；词典覆盖低时仅作诊断。",
    }


def _golden_foreshadowing(events: list[dict[str, Any]]) -> dict[str, Any]:
    fired: set[str] = set()
    followups: set[str] = set()
    resolved: set[str] = set()
    premature = 0
    for event in events:
        payload = event.get("payload") or {}
        if event.get("type") == "character.hook":
            event_id = str(payload.get("event_id") or "")
            if event_id:
                fired.add(event_id)
        elif event.get("type") == "character.hook.followup":
            event_id = str(payload.get("event_id") or "")
            if event_id:
                followups.add(event_id)
        elif event.get("type") == "character.hook.resolved":
            event_id = str(payload.get("event_id") or "")
            if event_id and event_id in fired:
                resolved.add(event_id)
            elif event_id:
                premature += 1
    paid_off = len(resolved & fired)
    return {
        "hooks_triggered": len(fired),
        "hooks_followed_up": len(followups),
        "hooks_resolved": paid_off,
        "foreshadowing_payoff_rate": (
            round(paid_off / len(fired), 3) if fired else None
        ),
        "premature_payoff_count": premature,
        "overdue_open_count": None,
        "note": "来自事件流；overdue_open_count 需要运行时状态，黄金集静态事件不推断。",
    }


def golden_metrics(
    golden: dict[str, Any],
    *,
    total_clues: int | None = None,
    total_nodes: int | None = None,
) -> dict[str, Any]:
    report = golden_report(golden)
    events = golden.get("events") or []
    turns = golden.get("turns") or []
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
    corpus = "\n\n".join(narrations)
    turn_lengths = [len("".join(item.get("narration") or [])) for item in turns]
    open_question_turns = sum(
        1
        for item in turns
        if "".join(item.get("narration") or []).rstrip().endswith(("？", "?"))
    )
    failure_cost_events = sum(
        1
        for event in events
        if event.get("type") == "state.changed"
        and (event.get("payload") or {}).get("reason")
        in {"failure_cost", "hook_cost", "check_effect"}
    )
    node_outcomes = dict(
        collections.Counter(
            str((event.get("payload") or {}).get("outcome") or "")
            for event in events
            if event.get("type") == "node.resolved"
        )
    )
    total_chars = len(CJK_RE.findall(corpus)) or 1
    return {
        "source": golden.get("source") or {},
        "observed": {
            "actions": len(actions),
            "public_checks": report["observed"].get("public_checks"),
            "hidden_checks": report["observed"].get("hidden_checks"),
            "checks_per_turn_max": max(
                report["observed"].get("checks_per_turn") or [0]
            ),
            "ai_messages_per_narrative_max": max(
                report["observed"].get("ai_messages_per_narrative") or [0]
            ),
            "ai_messages": report["observed"].get("ai_messages"),
            "ai_proposals": report["observed"].get("ai_proposals"),
            "event_counts": report["observed"].get("event_counts") or {},
            "clues_discovered": len(report["observed"].get("clues") or []),
            "resolved_nodes": len(report["observed"].get("resolved_nodes") or []),
            "unresolved_nodes": report["observed"].get("unresolved_nodes") or [],
            "ending": report["observed"].get("ending") or {},
            "status": report.get("status"),
            "failed_gates": report.get("failed_gates") or [],
            "quality_flags": report["observed"].get("quality_flags") or [],
        },
        "text": text_metrics(corpus, dialogue_units=narrations),
        "structure": {
            "event_count": len(events),
            "events_per_1000_cjk": round(len(events) / total_chars * 1000, 2),
            "turn_narration_chars": turn_lengths,
            "turn_narration_mean": (
                round(statistics.mean(turn_lengths), 1) if turn_lengths else 0
            ),
            "turn_narration_stdev": (
                round(statistics.pstdev(turn_lengths), 1)
                if len(turn_lengths) > 1
                else 0
            ),
            "turn_narration_cv": (
                round(statistics.pstdev(turn_lengths) / statistics.mean(turn_lengths), 3)
                if len(turn_lengths) > 1 and statistics.mean(turn_lengths)
                else 0
            ),
            "open_question_turn_rate": (
                round(open_question_turns / len(turns), 3) if turns else 0
            ),
            "check_state_distribution": _check_outcome_distribution(events),
            "node_outcome_distribution": node_outcomes,
            "failure_and_hook_cost_events": failure_cost_events,
            "foreshadowing": _golden_foreshadowing(events),
            "clue_discovery_rate": round(
                len(report["observed"].get("clues") or [])
                / max(
                    1,
                    int(total_clues)
                    if total_clues
                    else 12,
                ),
                3,
            ),
            "node_resolution_rate": round(
                len(report["observed"].get("resolved_nodes") or [])
                / max(
                    1,
                    int(total_nodes)
                    if total_nodes
                    else (
                        len(report["observed"].get("resolved_nodes") or [])
                        + len(report["observed"].get("unresolved_nodes") or [])
                    )
                    or 5,
                ),
                3,
            ),
            "world_response": report.get("world_response", {}).get("summary", {}),
            "style": report.get("style") or {},
            "vad": report.get("vad") or {},
            "vad_extra": _vad_extra(golden),
            "character": _character_share(narrations, turns),
            "transcript_public_actions_chars": (
                round(statistics.mean([len(a) for a in actions]), 1)
                if actions
                else 0
            ),
        },
        "review": golden.get("review") or {},
        "expectations": golden.get("expectations") or {},
    }


def build_report(
    module_path: Path, golden_paths: list[Path]
) -> dict[str, Any]:
    """构建某故事的量化代理指标报告（不写文件，便于测试与 CLI 复用）。"""
    module = json.loads(module_path.read_text(encoding="utf-8"))
    corpus, corpus_meta = module_public_corpus(module)
    dialogue_units = corpus_meta.pop("dialogue_units", None)
    module_structure = module_structure_metrics(module)
    report: dict[str, Any] = {
        "schema_version": "story_quant.v1",
        "module": {
            "path": str(module_path),
            "id": module.get("id"),
            "title": module.get("title"),
            "corpus_meta": corpus_meta,
            "text": text_metrics(corpus, dialogue_units=dialogue_units),
            "structure": module_structure,
            "vad_profile": _module_vad_profile(corpus),
        },
        "golden_runs": {},
        "quality_layer": {
            "human_pairwise": {
                "available": True,
                "recorded": [
                    {
                        "pair": "room3 vs room104",
                        "preference": "room3",
                        "source": "docs/memory/2026-12-10_room3_preferred_baseline.md",
                    },
                    {
                        "pair": "room3 vs room5",
                        "preference": "room3（候选未明显优于基线，不替代）",
                        "source": "docs/memory/2026-12-10_room3_preferred_baseline.md",
                    },
                ],
                "numeric_dimension_ratings": "未采集（ratings.csv 为空）",
                "inter_rater_reliability": "不可计算（仅 1 位评审/无分项评分）",
                "note": "只有相对偏好，没有 1-5/1-10 维度分与 Elo 聚合。",
            },
            "llm_judge": {
                "available": False,
                "note": "已有配对裁判与盲评工具，但本仓库未保存可核对的 LLM Judge 结果。",
            },
        },
        "reader_behavior_layer": {
            "available": False,
            "note": (
                "未公开发表，无完读率/留存/阅读时长/互动数据；"
                "仅可用历史跑团完成情况作为内部代理。"
            ),
            "internal_proxies": {},
        },
    }
    completed = []
    for path in golden_paths:
        golden = json.loads(path.read_text(encoding="utf-8"))
        name = path.stem
        report["golden_runs"][name] = golden_metrics(
            golden,
            total_clues=int(module_structure.get("clue_count") or 0),
            total_nodes=int(module_structure.get("node_count") or 0),
        )
        ending_id = (
            (report["golden_runs"][name].get("observed", {}).get("ending") or {})
            .get("ending_id")
        )
        if ending_id:
            completed.append(name)
    total_runs = len(golden_paths)
    report["reader_behavior_layer"]["internal_proxies"] = {
        "historical_runs_completed": (
            f"{len(completed)}/{total_runs}（{', '.join(completed)} 到达结局）"
            if total_runs
            else "无历史跑团样本"
        )
    }
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="故事量化代理指标")
    parser.add_argument("--module", default="")
    parser.add_argument(
        "--golden-set",
        default="",
        help="黄金集 manifest.json（读取 golden_story.module_path 与 items 全部对局）",
    )
    parser.add_argument("--golden", action="append", default=[])
    parser.add_argument("--out", default="")
    args = parser.parse_args()
    if not args.module and not args.golden_set:
        parser.error("至少提供 --module 或 --golden-set")
    module_path: Path | None = None
    golden_paths: list[Path] = []
    if args.golden_set:
        manifest_path = Path(args.golden_set)
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        golden_story = manifest.get("golden_story") or {}
        module_str = str(golden_story.get("module_path") or "").strip()
        if module_str:
            module_path = Path(module_str)
            if not module_path.exists() and not module_path.is_absolute():
                module_path = ROOT / module_path
        base_dir = manifest_path.parent
        for item in manifest.get("items") or []:
            path = Path(str(item.get("path") or ""))
            golden_paths.append(path if path.is_absolute() else base_dir / path)
    if args.module:
        module_path = Path(args.module)
    if module_path is None:
        parser.error("黄金集 manifest 缺少 golden_story.module_path，且未提供 --module")
    for path_str in args.golden:
        golden_paths.append(Path(path_str))
    report = build_report(module_path, golden_paths)
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text + "\n", encoding="utf-8")
        print(f"[story_quant] -> {out}")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
