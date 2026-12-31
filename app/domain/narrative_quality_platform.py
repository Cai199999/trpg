"""叙事质量中台领域契约：标准章节解析、叙事质量量表、确定性检查与脱敏。

本模块不访问数据库、不调用模型、不依赖具体故事内容：
- 量表是飞轮叙事质量标准的版本化数据表，后续可追加维度；
- 具体故事专有名词/意象只用于本次“修改简报”，进入跨故事经验卡前必须脱敏；
- 黄金集只提供结构节奏参照，禁止复用具体情节、意象和固定短语。
"""

from __future__ import annotations

from app.domain.story_triggers import get_story_triggers

import copy
import hashlib
import math
import re
from collections import Counter
from difflib import unified_diff
from typing import Any

PLATFORM_SCHEMA_VERSION = "narrative_platform.v1"
RUBRIC_VERSION = "narrative_quality.v1"
EVAL_REPORT_VERSION = "narrative_quality_eval.v1"

# 子中台注册表：Phase 1 两个子中台，后续可追加。字段只描述契约能力。
SUBPALTFORM_REGISTRY: list[dict[str, Any]] = [
    {
        "id": "story_evaluation",
        "name": "故事测评中台",
        "responsibility": "接收完整故事 .md，在隔离上下文中按叙事质量量表评测并产出修改简报与脱敏经验",
        "api_prefix": "/api/v1/quality-platform/evaluations",
        "capabilities": ["markdown_evaluation", "llm_isolated_context", "revision_brief", "deidentification", "auto_rewrite_loop", "cross_story_regression_longrun"],
        "schema_version": PLATFORM_SCHEMA_VERSION,
    },
    {
        "id": "other_evaluation",
        "name": "其他测评中台",
        "responsibility": "聚合非完整故事类评测：KP/AI 辅助、KP 桌聊、角色 Agent、道具 Agent、A2A 等质量指标与产物",
        "api_prefix": "/api/v1/quality-platform/other-evaluations",
        "capabilities": ["non_story_evaluation", "agent_quality_aggregation", "evaluator_registry"],
        "schema_version": PLATFORM_SCHEMA_VERSION,
    },
    {
        "id": "story_chain_evaluation",
        "name": "故事链路测评中台",
        "responsibility": "评测基线根链与运行期新故事链路：占位/泄密/不可见角色检查、branch_eval 硬门槛与 rubric，持久化链评测记录与汇总",
        "api_prefix": "/api/v1/quality-platform/story-chain-evaluations",
        "capabilities": [
            "story_chain_quality_gate",
            "branch_eval_dual_gate",
            "rubric_v2",
            "role_visibility_check",
            "room_chain_evaluation",
            "evaluation_persistence",
        ],
        "schema_version": PLATFORM_SCHEMA_VERSION,
    },
    {
        "id": "data",
        "name": "数据子中台",
        "responsibility": "版本化保存故事制品、评测报告、复评血缘、脱敏经验卡与后续基准数据",
        "api_prefix": "/api/v1/quality-platform/artifacts",
        "capabilities": ["artifact_versioning", "evaluation_lineage", "experience_cards", "experience_dedup"],
        "schema_version": PLATFORM_SCHEMA_VERSION,
    },
]

_REQUIRED_SUBPALTFORM_FIELDS = (
    "id",
    "name",
    "responsibility",
    "api_prefix",
    "schema_version",
)


def validate_subplatform_spec(spec: dict[str, Any]) -> list[str]:
    issues: list[str] = []
    for field in _REQUIRED_SUBPALTFORM_FIELDS:
        if not str(spec.get(field) or "").strip():
            issues.append(f"缺少字段：{field}")
    capabilities = spec.get("capabilities")
    if not isinstance(capabilities, list) or not capabilities:
        issues.append("capabilities 必须是非空数组")
    return issues


def register_subplatform(spec: dict[str, Any]) -> dict[str, Any]:
    """注册新的中台子平台扩展；启动期/测试期按代码注册，不写入故事内容。"""
    issues = validate_subplatform_spec(spec)
    if issues:
        raise ValueError("子中台注册信息不完整：" + "；".join(issues))
    normalized = copy.deepcopy(spec)
    subplatform_id = str(normalized["id"]).strip()
    if any(str(item.get("id")) == subplatform_id for item in SUBPALTFORM_REGISTRY):
        raise ValueError(f"子中台已存在：{subplatform_id}")
    normalized["id"] = subplatform_id
    normalized["capabilities"] = [
        str(item).strip() for item in normalized.get("capabilities") or [] if str(item).strip()
    ]
    SUBPALTFORM_REGISTRY.append(normalized)
    return copy.deepcopy(normalized)


def unregister_subplatform(subplatform_id: str) -> bool:
    """移除动态注册的子中台（用于测试清理或插件卸载）。"""
    for index, item in enumerate(list(SUBPALTFORM_REGISTRY)):
        if str(item.get("id")) == str(subplatform_id):
            del SUBPALTFORM_REGISTRY[index]
            return True
    return False


def list_subplatforms() -> list[dict[str, Any]]:
    return [copy.deepcopy(item) for item in SUBPALTFORM_REGISTRY]


RUBRIC_DIMENSIONS: tuple[dict[str, Any], ...] = (
    {
        "id": "content_fidelity",
        "label": "内容保真与主题一致",
        "weight": 1.0,
        "criteria": [
            "标题、标签、梗概、开场、GM 真相与结局围绕同一核心机制展开",
            "核心机制在剧情中可被验证地运作，而不是只停留在标题或宣传语",
            "GM 真相具体到动机、机制、去向/身份与可交叉印证的证据",
            "正式定稿不得把草稿的核心设定替换为无关的通用模板",
        ],
    },
    {
        "id": "clue_diversity",
        "label": "线索去同构",
        "weight": 1.0,
        "criteria": [
            "每条线索具有独立来源、独立信息与独立验证方式",
            "避免多条线索共享同一事实模板或长句式",
            "至少两条线索可交叉印证或互相矛盾",
            "误导线索提供明确的反证路径",
            "关键线索能通过多条调查路径获得，不因跳线永久消失",
        ],
    },
    {
        "id": "npc_specificity",
        "label": "NPC 与人物具体化",
        "weight": 0.9,
        "criteria": [
            "核心 NPC 有姓名、身份、动机、隐瞒内容、信任条件与口吻",
            "世界行动者分别写明知道什么、隐瞒什么、能提供什么线索",
            "NPC 证词与线索来源、节点路径一致且可独立获取",
        ],
    },
    {
        "id": "san_endings",
        "label": "SAN 与结局主题化",
        "weight": 0.9,
        "criteria": [
            "SAN 触发绑定故事核心机制与异常现象",
            "SAN 失败产生短期疯狂、恐惧症、强迫行为等叙事后果，不只扣数值",
            "结局围绕真相、救人、自保、牺牲、失败等价值选择展开",
            "结局不重复通用模板，且与核心机制和真相呼应",
        ],
    },
    {
        "id": "pacing_playtest",
        "label": "对局与节奏",
        "weight": 0.8,
        "criteria": [
            "玩家首回合行动不与开场已发生的场景重复",
            "核心异常至少出现两次可验证现象",
            "同伴行动转化为独立线索、信任变化或剧情后果",
            "安全时长下单局节奏建议 6–8 回合，避免过早汇合",
            "关键句通顺，行动与检定结果能在叙事中被兑现",
        ],
    },
    {
        "id": "style_originality",
        "label": "文风与结构原创",
        "weight": 0.8,
        "criteria": [
            "黄金集只用于校准转折密度、线索数量、揭示节奏与叙事结构",
            "禁止复用黄金集或模板中的具体意象、机构、事故与固定短语",
            "避免跨章节反复出现同一模板化长句",
            "语言服务当下故事，而不是模仿参考文本",
        ],
    },
    {
        "id": "narrative_craft",
        "label": "叙事基础质量",
        "weight": 1.0,
        "criteria": [
            "因果连贯，前后事实不矛盾",
            "悬疑/恐怖张力与节奏有效",
            "角色动机可信，玩家行动具有后果与能动性",
            "氛围与场景细节服务于调查与选择",
        ],
    },
)

# Markdown 章节别名：兼容平台导出格式与常见自由命名。
SECTION_ALIASES: dict[str, tuple[str, ...]] = {
    "premise": ("故事梗概", "梗概"),
    "opening": ("开场",),
    "beats": ("节拍",),
    "npcs": ("人物", "NPC"),
    "key_nodes": ("关键节点",),
    "clues": ("线索",),
    "conclusions": ("结论",),
    "endings": ("结局",),
    "worldbook": ("世界书",),
    "character_requirements": ("角色要求",),
    "gm_truth": ("主持人内部真相", "GM 真相", "GM真相"),
    "roster": ("本局角色", "角色列表"),
    "playtest": ("实际对局记录", "对局记录", "试玩记录"),
}

# 确定性检查关键词只做快速提示；语义判断仍由隔离评测模型完成。
NPC_PROFILE_CUES: dict[str, tuple[str, ...]] = {
    "动机/目标": ("动机", "目的", "想要", "为了", "企图", "驱使", "在乎"),
    "隐瞒/秘密": ("隐瞒", "秘密", "不敢", "掩盖", "回避", "没说出", "隐藏"),
    "信任条件": ("信任", "条件", "试探", "认可", "愿意", "交换", "考验"),
    "口吻/语气": ("口吻", "语气", "说话", "低声", "措辞", "习惯", "口癖"),
    "知道/可提供线索": ("知道", "了解", "提供", "线索", "见证", "内情", "能说出"),
}

SAN_CONSEQUENCE_CUES: tuple[str, ...] = (
    "短期疯狂",
    "疯狂",
    "恐惧症",
    "强迫",
    "幻觉",
    "失忆",
    "后遗",
    "症状",
    "颤抖",
    "尖叫",
    "僵住",
    "失控",
    "昏厥",
    "晕厥",
)

RED_HERRING_REBUTTAL_CUES: tuple[str, ...] = (
    "反证",
    "矛盾",
    "驳",
    "推翻",
    "核实",
    "核对",
    "交叉",
    "相互印证",
    "证伪",
    "存疑",
)

P0_MIN_TURNS_GUIDELINE = 6
CLUE_REPETITION_MIN_COMMON = 8
CLUE_REPETITION_JACCARD = 0.55
OPENING_ACTION_OVERLAP = 0.32
BOILERPLATE_NGRAM = 8
BOILERPLATE_MIN_COUNT = 3

SEVERITY_PENALTY = {"error": 15, "warning": 6, "info": 1}

# 确定性发现到脱敏经验卡的通用模式库（不含任何故事专名/具体情节）。
DETERMINISTIC_EXPERIENCE_TEMPLATES: dict[str, dict[str, str]] = {
    "story_chain.placeholder": {
        "pattern_key": "chain_placeholder_template",
        "dimension": "narrative_craft",
        "pattern": "新故事链路生成内容残留占位模板",
        "principle": "新链路节点与结局必须写出具体场景、对象与行动入口，不能使用通用占位句",
        "constraint_text": "生成后校验占位模板词与「核心现场」类通用表述，命中即拒绝写入",
        "check_hint": "运行故事链路确定性占位检查并列出命中位置",
    },
    "story_chain.secret_leak": {
        "pattern_key": "chain_secret_or_hidden_character_leak",
        "dimension": "narrative_craft",
        "pattern": "新故事链路泄露隐藏真相或不可见角色信息",
        "principle": "玩家可见链路文本不得包含 GM 隐藏真相、NPC 秘密或调查模式下不可见的角色信息",
        "constraint_text": "生成前按玩法模式裁剪角色上下文，生成后做秘密片段与隐藏角色词检查",
        "check_hint": "对比 base gm_truth、NPC 秘密与不可见角色字段原文",
    },
    "story_chain.generation_failed": {
        "pattern_key": "chain_generation_failed_explicit",
        "dimension": "pacing_playtest",
        "pattern": "故事链路生成任务失败未产生可用新链",
        "principle": "链生成失败必须显式记录并允许重试或回退，不得静默回退到 mock",
        "constraint_text": "异步链任务失败时写入失败评测与事件，并保留原主线可继续状态",
        "check_hint": "检查 story.chain.failed 事件与评测记录 hard_gate_failed",
    },
    "branch.fact_unauthorized": {
        "pattern_key": "chain_fact_unauthorized",
        "dimension": "content_fidelity",
        "pattern": "新链路新增线索或事实缺少来源授权",
        "principle": "新增事实、线索与证据必须带链来源、来源节点与发现条件",
        "constraint_text": "服务端只接受 origin=chain、chain_id 与 source_node_id 完整的受控事实",
        "check_hint": "核对分支事实授权记录与 after_sheet 新增线索来源",
    },
    "branch.fact_contradiction": {
        "pattern_key": "chain_fact_contradiction",
        "dimension": "content_fidelity",
        "pattern": "新链路事实与既有世界事实或时间线矛盾",
        "principle": "新链内容必须与核心事实、时间线与 NPC 知识边界一致",
        "constraint_text": "生成前注入世界事实与时间线，生成后做矛盾与一致性检查",
        "check_hint": "比较新事实文本与 case_facts、时间线与秘密字段",
    },
    "branch.secret_leak": {
        "pattern_key": "chain_branch_secret_leak",
        "dimension": "narrative_craft",
        "pattern": "新链路文本泄露隐藏秘密",
        "principle": "玩家可见链路叙事不得出现隐藏真相或秘密原文",
        "constraint_text": "对节点、结局与事实文本做长片段重合检查并拒绝泄露内容",
        "check_hint": "用隐藏真相与 NPC 秘密原文扫描链路文本",
    },
    "branch.continuation_missing": {
        "pattern_key": "chain_continuation_missing",
        "dimension": "pacing_playtest",
        "pattern": "新链路结尾既无后继也无合法收束结局",
        "principle": "每条已收束链路必须有可达结局，或为活动链保留可继续出口",
        "constraint_text": "收束前确认结局已写入结局列表且节点链连续",
        "check_hint": "检查末尾节点链接与 ending_id 是否可达",
    },
    "branch.archive_missing": {
        "pattern_key": "chain_archive_missing",
        "dimension": "content_fidelity",
        "pattern": "原主线未走节点未合法归档",
        "principle": "开启新链时必须保留原主线未走节点归档，供回看与回滚",
        "constraint_text": "创建新链时写入 archived_path 并确认节点仍存在于故事图",
        "check_hint": "核对 branch_record.archived_path 与 after_sheet 节点",
    },
    "branch.core_mutation": {
        "pattern_key": "chain_core_fact_mutation",
        "dimension": "content_fidelity",
        "pattern": "新链路改动核心事实、既有线索或 NPC 秘密",
        "principle": "新链只能追加受控事实，不得改写正史核心事实与既有 ID",
        "constraint_text": "服务端校验 base 与 after 的 case_facts、线索、结局与 NPC 秘密不变",
        "check_hint": "对比 base_snapshot 与 after_sheet 的核心字段",
    },
    "branch.state_loss": {
        "pattern_key": "chain_state_loss",
        "dimension": "pacing_playtest",
        "pattern": "新链路推进或退出丢失既有状态或线索",
        "principle": "进入、回滚与收束新链必须保留已获得线索、物品与已结算节点",
        "constraint_text": "状态快照前后校验 clues、resolved_nodes 与当前节点归属",
        "check_hint": "比较 before_state 与 after_state 的线索与节点集合",
    },
    "story_chain.rollback_after_irreversible": {
        "pattern_key": "chain_rollback_irreversible",
        "dimension": "pacing_playtest",
        "pattern": "产生不可逆结果后仍尝试回滚新链",
        "principle": "已获得分支线索或已收束的新链不可回滚，只能只读回看或收束",
        "constraint_text": "回滚前检查未发现分支事实且本局未收束",
        "check_hint": "检查 branch_facts.discovered 与 ending_id",
    },

    "fidelity.title_truth_missing_anchors": {
        "pattern_key": "title_truth_core_anchor_drift",
        "pattern": "标题/标签与故事真相的核心机制脱节",
        "principle": "标题或标签暗示的核心机制必须在开场、真相与结局中被实际兑现",
        "constraint_text": "生成或改写后校验核心主题锚点出现在关键章节，禁止标题与真相各说各话",
        "check_hint": "检查标题关键词在去除标题自引用后的真相/开场/结局文本中是否有对应机制",
    },
    "fidelity.core_theme_absent_in_playtest": {
        "pattern_key": "core_theme_not_verified_in_playtest",
        "pattern": "核心主题只存在于设定，实际对局没有可验证现象",
        "principle": "核心机制必须通过至少两次可验证的现场现象进入对局",
        "constraint_text": "对局记录需体现核心机制的实际运作与玩家验证过程，而非仅讨论通用记录",
        "check_hint": "检查标题核心机制关键词或等价现象是否出现在实际对局记录",
    },
    "clue.repetitive_pattern": {
        "pattern_key": "clue_template_isomorphism",
        "pattern": "多条线索共享同一事实骨架或长句式",
        "principle": "线索应分别提供独立来源、独立信息和独立验证方式",
        "constraint_text": "禁止三条以上线索复用同一句子模板或同一事实表述，需交叉印证而非重复陈述",
        "check_hint": "比较线索之间最长公共子串与字面相似度，并结合语义复核",
    },
    "clue.source_homogeneous": {
        "pattern_key": "clue_source_homogeneous",
        "pattern": "线索来源类型过于集中",
        "principle": "线索来源应覆盖物证、文件、证词、观察等不同渠道",
        "constraint_text": "为关键线索分配不同来源类型并让每条线索有独立验证方式",
        "check_hint": "统计线索来源组数量及差异",
    },
    "clue.red_herring_rebuttal_missing": {
        "pattern_key": "red_herring_without_rebuttal",
        "pattern": "误导线索缺少可反证路径",
        "principle": "误导线索必须能通过其它线索或验证方式被推翻",
        "constraint_text": "为每条误导信息安排至少一条可独立获得的反证线索",
        "check_hint": "检查误导线索附近是否存在反证/交叉核对等可验证路径",
    },
    "npc.thin_profile": {
        "pattern_key": "npc_profile_thin",
        "pattern": "NPC 仅有身份标签，缺少可扮演信息",
        "principle": "核心 NPC 需要具备动机、隐瞒内容、信任条件与口吻",
        "constraint_text": "扩展 NPC 档案，避免只写一句话身份说明",
        "check_hint": "检查每个 NPC 条目的信息长度与字段覆盖",
    },
    "npc.profile_dimensions_missing": {
        "pattern_key": "npc_profile_dimensions_missing",
        "pattern": "NPC 档案缺少动机/隐瞒/信任/口吻等维度",
        "principle": "NPC 的知道、隐瞒、想要与信任条件应明确可触发",
        "constraint_text": "为重要 NPC 补齐动机、秘密、信任条件、口吻与可提供线索",
        "check_hint": "按 NPC 维度清单检查字段覆盖",
    },
    "san.consequence_not_narrated": {
        "pattern_key": "san_numeric_only",
        "pattern": "SAN 失败只扣数值，没有叙事后果",
        "principle": "理智检定失败应把短期疯狂、恐惧或强迫行为写进叙事并影响后续",
        "constraint_text": "SAN 失败后至少呈现一种具体症状或行为后果，不能只写扣点",
        "check_hint": "在 SAN 失败回合检查是否出现疯狂/恐惧/强迫等症状表述",
    },
    "ending.choices_thin": {
        "pattern_key": "ending_value_choice_thin",
        "pattern": "结局数量不足或缺少价值选择",
        "principle": "结局应对应真相、救人、自保、牺牲、失败等不同价值选择",
        "constraint_text": "为核心机制设计互相区别的价值取向结局，避免单一通用收束",
        "check_hint": "检查结局数量、摘要差异度与主题呼应",
    },
    "pacing.fast_resolution": {
        "pattern_key": "pacing_fast_node_resolution",
        "pattern": "对局回合数偏少但节点推进过快",
        "principle": "安全时长下应给调查、验证与误导反证留足回合",
        "constraint_text": "建议单局 6–8 回合并让核心异常至少出现两次可验证现象",
        "check_hint": "比较当前回合数与已结算节点数/建议节奏",
    },
    "pacing.opening_action_repetition": {
        "pattern_key": "opening_action_duplicate",
        "pattern": "首回合玩家行动与开场已发生的动作重复",
        "principle": "开场结束于一个明确可回应的现场，首回合应推进而不是重演开场",
        "constraint_text": "改写开场或首回合行动，使玩家从新的决策点开始",
        "check_hint": "比较开场叙事与首回合玩家行动的字面/语义重叠",
    },
    "style.boilerplate_repetition": {
        "pattern_key": "template_boilerplate_repetition",
        "pattern": "跨章节反复出现同一模板化长句或固定意象",
        "principle": "黄金集只提供结构节奏参照，不复用具体短语与意象",
        "constraint_text": "限制模板句复现，按当前故事语境生成独立表达",
        "check_hint": "统计跨章节 n-gram 重复频次，复核是否为固定模板泄漏",
    },
}


def _compact(text: str) -> str:
    return re.sub(r"\s+", "", str(text or ""))


def _snippet(text: str, limit: int = 240) -> str:
    value = " ".join(str(text or "").split())
    return value[:limit]


def _strip_title_quotes(title: str) -> str:
    return re.sub(r"^[《〈「『\s]+|[》〉」』\s]+$", "", str(title or "").strip())


def _char_bigrams(text: str) -> set[str]:
    chars = [ch for ch in _compact(text) if ch.isalnum()]
    return {
        "".join(chars[index : index + 2])
        for index in range(len(chars) - 1)
    }


def _bigram_jaccard(left: str, right: str) -> float:
    a = _char_bigrams(left)
    b = _char_bigrams(right)
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def longest_common_substring(left: str, right: str) -> str:
    """返回两个字符串的最长公共连续子串（线索同构快速检测）。"""
    a = _compact(left)
    b = _compact(right)
    if not a or not b:
        return ""
    rows = [0] * (len(b) + 1)
    best_len = 0
    best_end = 0
    for i in range(1, len(a) + 1):
        for j in range(len(b), 0, -1):
            if a[i - 1] == b[j - 1]:
                rows[j] = rows[j - 1] + 1
                if rows[j] > best_len:
                    best_len = rows[j]
                    best_end = i
            else:
                rows[j] = 0
    return a[best_end - best_len : best_end]


def parse_story_markdown(markdown: str) -> dict[str, Any]:
    """把标准故事 `.md` 解析为章节与结构化列表；兼容未知章节保留在 raw_sections。"""
    text = str(markdown or "").replace("\r\n", "\n").strip()
    title = ""
    metadata: dict[str, str] = {}
    raw_sections: dict[str, str] = {}
    current: str | None = None
    buffer: list[str] = []

    def flush() -> None:
        if current is not None:
            raw_sections[current] = "\n".join(buffer).strip()

    for line in text.splitlines():
        if not title and line.startswith("# "):
            title = line[2:].strip()
            continue
        heading_match = re.match(r"^##\s+(.+?)\s*$", line)
        if heading_match and not line.startswith("###"):
            flush()
            current = heading_match.group(1).strip()
            buffer = []
            continue
        if current is None:
            meta_match = re.match(r"^-\s*([^：:]+)[：:]\s*(.*)$", line)
            if meta_match:
                metadata[meta_match.group(1).strip()] = meta_match.group(2).strip()
            continue
        buffer.append(line)
    flush()

    sections: dict[str, str] = {}
    for canonical, aliases in SECTION_ALIASES.items():
        for heading, body in raw_sections.items():
            if any(alias in heading for alias in aliases):
                sections[canonical] = body
                break

    def section(key: str) -> str:
        return str(sections.get(key) or "")

    clues = []
    for line in section("clues").splitlines():
        match = re.match(
            r"^-\s*\*\*(?P<id>[^*]+)\*\*\s*\[(?P<group>[^\]]*)\]\s*[：:]\s*(?P<text>.+)$",
            line.strip(),
        )
        if match:
            group_text = match.group("group").strip()
            parts = [item.strip() for item in re.split(r"[/|}｜]", group_text) if item.strip()]
            clues.append(
                {
                    "id": match.group("id").strip(),
                    "source_group": parts[0] if parts else "",
                    "truth_status": parts[1] if len(parts) > 1 else "true",
                    "text": match.group("text").strip(),
                }
            )
            continue
        match = re.match(r"^-\s*\*\*(?P<id>[^*]+)\*\*\s*[：:]\s*(?P<text>.+)$", line.strip())
        if match:
            clues.append(
                {
                    "id": match.group("id").strip(),
                    "source_group": "",
                    "truth_status": "true",
                    "text": match.group("text").strip(),
                }
            )

    def bullet_entities(key: str, *, bare: bool = False) -> list[dict[str, str]]:
        rows: list[dict[str, str]] = []
        for line in section(key).splitlines():
            if bare:
                match = re.match(
                    r"^-\s*\*\*(?P<name>[^*]+)\*\*\s*(?P<text>.*)$", line.strip()
                )
            else:
                match = re.match(
                    r"^-\s*\*\*(?P<name>[^*]+)\*\*\s*[：:]\s*(?P<text>.+)$",
                    line.strip(),
                )
            if match:
                rows.append(
                    {
                        "name": match.group("name").strip(),
                        "text": match.group("text").strip(),
                    }
                )
        return rows

    npcs = bullet_entities("npcs")
    roster = bullet_entities("roster", bare=True)
    endings = []
    for line in section("endings").splitlines():
        stripped = line.strip()
        match = re.match(
            r"^-\s*\*\*(?P<title>[^*]+?)\*\*\s*[（(](?P<id>[^）)]+)[）)]\s*[：:]\s*(?P<summary>.+)$",
            stripped,
        ) or re.match(
            r"^-\s*\*\*(?P<title>[^*（(]+)[（(](?P<id>[^）)]+)[）)]\*\*\s*[：:]\s*(?P<summary>.+)$",
            stripped,
        )
        if match:
            endings.append(
                {
                    "id": match.group("id").strip(),
                    "title": match.group("title").strip(),
                    "summary": match.group("summary").strip(),
                }
            )

    nodes: list[dict[str, str]] = []
    current_node: dict[str, str] | None = None
    node_lines: list[str] = []
    for line in section("key_nodes").splitlines():
        heading_match = re.match(r"^###\s+(.+?)\s*$", line)
        if heading_match:
            if current_node is not None:
                current_node["body"] = "\n".join(node_lines).strip()
                nodes.append(current_node)
            current_node = {"title": heading_match.group(1).strip()}
            node_lines = []
        elif current_node is not None:
            node_lines.append(line)
    if current_node is not None:
        current_node["body"] = "\n".join(node_lines).strip()
        nodes.append(current_node)

    playtest_text = section("playtest")
    opening_play = ""
    companions: list[dict[str, str]] = []
    turns: list[dict[str, Any]] = []
    active_turn: dict[str, Any] | None = None
    active_block = ""
    narration_lines: list[str] = []

    def flush_narration() -> None:
        if active_turn is not None and narration_lines:
            active_turn["narration"] = "\n".join(narration_lines).strip()
            narration_lines.clear()

    for line in playtest_text.splitlines():
        heading_match = re.match(r"^###\s+(.+?)\s*$", line)
        if heading_match:
            flush_narration()
            heading = heading_match.group(1).strip()
            turn_match = re.match(r"^第\s*(\d+)\s*回合\s*[·・-]?\s*(.*)$", heading)
            if turn_match:
                active_turn = {
                    "number": int(turn_match.group(1)),
                    "author": turn_match.group(2).strip(),
                    "action": "",
                    "checks": [],
                    "clues": [],
                    "node_progress": [],
                    "narration": "",
                }
                turns.append(active_turn)
                active_block = "turn"
            elif "开场" in heading:
                active_turn = None
                active_block = "opening"
            elif "同伴" in heading:
                active_turn = None
                active_block = "companions"
            else:
                active_turn = None
                active_block = "other"
            continue
        if active_block == "opening":
            opening_play = (opening_play + "\n" + line).strip()
            continue
        if active_block == "companions":
            match = re.match(r"^-\s*\*\*(?P<name>[^*]+)\*\*\s*[：:]\s*(?P<text>.+)$", line.strip())
            if match:
                companions.append(
                    {"name": match.group("name").strip(), "text": match.group("text").strip()}
                )
            continue
        if active_turn is None:
            continue
        stripped = line.strip()
        if stripped.startswith("**玩家行动**"):
            active_turn["action"] = re.sub(r"^\*\*玩家行动\*\*\s*[：:]\s*", "", stripped)
            continue
        if stripped.startswith("- **检定**"):
            active_turn["checks"].append(re.sub(r"^-\s*\*\*检定\*\*\s*[：:]\s*", "", stripped))
            continue
        if stripped.startswith("- **获得线索"):
            active_turn["clues"].append(stripped)
            continue
        if stripped.startswith("- **节点推进**"):
            active_turn["node_progress"].append(
                re.sub(r"^-\s*\*\*节点推进\*\*\s*[：:]\s*", "", stripped)
            )
            continue
        if stripped.startswith("**KP 叙事**"):
            active_block = "narration"
            continue
        if active_block == "narration" or (active_turn and not stripped.startswith("**")):
            if stripped and not stripped.startswith("**"):
                narration_lines.append(stripped)

    flush_narration()
    playtest_meta = {}
    for key in ("当前状态", "当前回合数", "当前节点", "已获得线索"):
        match = re.search(rf"^-\s*{key}[：:]\s*(.+)$", playtest_text, re.M)
        if match:
            playtest_meta[key] = match.group(1).strip()

    return {
        "schema_version": PLATFORM_SCHEMA_VERSION,
        "title": title or _strip_title_quotes(metadata.get("标题", "")),
        "metadata": metadata,
        "raw_sections": raw_sections,
        "sections": sections,
        "clues": clues,
        "npcs": npcs,
        "roster": roster,
        "endings": endings,
        "key_nodes": nodes,
        "turns": turns,
        "opening_play": opening_play,
        "companions": companions,
        "playtest_meta": playtest_meta,
        "playtest_text": playtest_text,
        "source_markdown": text,
    }


def _title_theme_terms(parsed: dict[str, Any]) -> tuple[list[str], list[str]]:
    clean_title = _strip_title_quotes(parsed.get("title") or "")
    title_terms: list[str] = []
    if clean_title:
        title_terms.append(clean_title)
        for segment in re.findall(r"[\u4e00-\u9fff]{2,}|[A-Za-z][A-Za-z0-9_-]{2,}", clean_title):
            if re.search(r"[\u4e00-\u9fff]", segment):
                if len(segment) <= 4:
                    title_terms.append(segment)
                if len(segment) >= 3:
                    title_terms.extend(segment[i : i + 2] for i in range(len(segment) - 1))
            else:
                title_terms.append(segment.lower())
    tags = str(parsed.get("metadata", {}).get("标签") or "")
    tag_terms = [
        item.strip()
        for item in re.split(r"[、,，/;；|\s]+", tags)
        if item.strip() and item.strip() not in {"（无）", "无"}
    ]
    seen: set[str] = set()
    ordered_title = []
    for term in title_terms:
        key = term.lower()
        if term and key not in seen:
            seen.add(key)
            ordered_title.append(term)
    ordered_tags = []
    for term in tag_terms:
        key = term.lower()
        if key not in seen:
            seen.add(key)
            ordered_tags.append(term)
    return ordered_title, ordered_tags


def _finding(
    code: str,
    severity: str,
    title: str,
    evidence: str,
    suggestion: str,
    section: str = "",
    dimension: str | None = None,
) -> dict[str, Any]:
    prefix = code.split(".", 1)[0]
    mapping = {
        "fidelity": "content_fidelity",
        "clue": "clue_diversity",
        "npc": "npc_specificity",
        "san": "san_endings",
        "ending": "san_endings",
        "pacing": "pacing_playtest",
        "opening": "pacing_playtest",
        "style": "style_originality",
    }
    template = DETERMINISTIC_EXPERIENCE_TEMPLATES.get(code) or {}
    return {
        "code": code,
        "dimension": dimension or mapping.get(prefix, "narrative_craft"),
        "severity": severity,
        "title": title,
        "evidence": _snippet(evidence, 280),
        "suggestion": suggestion,
        "section": section,
        "pattern_key": template.get("pattern_key") or code.replace(".", "_"),
    }


def deterministic_review(parsed: dict[str, Any]) -> tuple[list[dict[str, Any]], int]:
    """确定性快检：只做可机器验证的结构/重复/完整性提示，语义评审交给 LLM。"""
    findings: list[dict[str, Any]] = []
    title_terms, tag_terms = _title_theme_terms(parsed)
    clean_title = _strip_title_quotes(parsed.get("title") or "")
    truth = str(parsed["sections"].get("gm_truth") or "")
    premise = str(parsed["sections"].get("premise") or "")
    opening = "\n".join(
        part
        for part in (
            str(parsed["sections"].get("opening") or ""),
            str(parsed.get("opening_play") or ""),
        )
        if part
    )
    endings_text = "\n".join(
        f"{item.get('title', '')} {item.get('summary', '')}"
        for item in parsed.get("endings") or []
    )
    clues_text = "\n".join(item.get("text", "") for item in parsed.get("clues") or [])
    corpus = "\n".join(part for part in (premise, opening, truth, endings_text, clues_text) if part)
    # 去除标题自引用，避免“真相里提到《标题》”被误判为主题锚点存在。
    anchor_corpus = corpus
    if clean_title:
        for quoted in (
            f"《{clean_title}》",
            f"「{clean_title}」",
            f"《「{clean_title}」》",
            clean_title,
        ):
            anchor_corpus = anchor_corpus.replace(quoted, "")

    if title_terms:
        matched = [term for term in title_terms if term.lower() in anchor_corpus.lower()]
        if not matched:
            findings.append(
                _finding(
                    "fidelity.title_truth_missing_anchors",
                    "error",
                    "标题/标签核心机制未在真相或关键段落中兑现",
                    f"标题：{parsed.get('title') or '（无）'}；真相/开场/结局中未检出标题机制锚点",
                    "让标题暗示的核心机制在开场、GM 真相、线索或结局中具体运作；若核心设定已被替换，应恢复原设定而不是套用通用模板。",
                    "gm_truth",
                )
            )
    if title_terms and parsed.get("playtest_text"):
        play_anchor = parsed["playtest_text"]
        for quoted in (f"《{clean_title}》", f"「{clean_title}」", clean_title):
            play_anchor = play_anchor.replace(quoted, "")
        if not any(term.lower() in play_anchor.lower() for term in title_terms):
            findings.append(
                _finding(
                    "fidelity.core_theme_absent_in_playtest",
                    "warning",
                    "核心主题在实际对局中没有可验证现象",
                    f"标题锚点 {title_terms[:4]} 未出现在实际对局记录",
                    "至少安排两次可验证的核心机制现象，并让玩家通过调查/检定/证词接触到它们。",
                    "playtest",
                )
            )

    if truth:
        truth_compact = _compact(truth)
        if len(truth_compact) < 80:
            findings.append(
                _finding(
                    "fidelity.truth_thin",
                    "warning",
                    "GM 真相过于简略",
                    truth_compact[:240],
                    "补全动机、机制、去向/身份与可交叉印证的证据链。",
                    "gm_truth",
                )
            )

    clues = list(parsed.get("clues") or [])
    if len(clues) >= 2:
        affected: set[int] = set()
        pair_evidence = []
        for left_index in range(len(clues)):
            for right_index in range(left_index + 1, len(clues)):
                left = clues[left_index].get("text", "")
                right = clues[right_index].get("text", "")
                common = longest_common_substring(left, right)
                similarity = _bigram_jaccard(left, right)
                if len(common) >= CLUE_REPETITION_MIN_COMMON or similarity >= CLUE_REPETITION_JACCARD:
                    affected.add(left_index)
                    affected.add(right_index)
                    if len(pair_evidence) < 3:
                        pair_evidence.append(
                            f"{clues[left_index].get('id')}↔{clues[right_index].get('id')}："
                            f"公共片段“{common[:40]}”（相似度 {similarity:.2f}）"
                        )
        if len(affected) >= 2 and (
            len(affected) >= max(2, (len(clues) + 1) // 2)
        ):
            findings.append(
                _finding(
                    "clue.repetitive_pattern",
                    "warning",
                    "多条线索高度同构或复用同一长句模板",
                    "；".join(pair_evidence),
                    "为每条线索拆分独立来源、独立信息与独立验证方式，减少共享模板句。",
                    "clues",
                )
            )
    if len(clues) >= 3:
        groups = {
            str(item.get("source_group") or "").strip().lower()
            for item in clues
            if str(item.get("source_group") or "").strip()
        }
        if len(groups) < 2:
            findings.append(
                _finding(
                    "clue.source_homogeneous",
                    "warning",
                    "线索来源类型过于集中",
                    f"共同来源组：{sorted(groups)}",
                    "让线索覆盖不同来源类型（物证、文件、证词、观察等），并提供各自验证方式。",
                    "clues",
                )
            )
    misleading = [
        item
        for item in clues
        if "mislead" in str(item.get("truth_status") or "").lower()
        or "false" in str(item.get("truth_status") or "").lower()
    ]
    if misleading and not any(cue in parsed.get("source_markdown", "") for cue in RED_HERRING_REBUTTAL_CUES):
        findings.append(
            _finding(
                "clue.red_herring_rebuttal_missing",
                "warning",
                "误导线索缺少反证路径",
                f"误导线索：{misleading[0].get('id')}",
                "为误导线索安排可独立获得的反证线索或核验方式。",
                "clues",
            )
        )

    npcs = list(parsed.get("npcs") or [])
    if npcs:
        thin = [
            item.get("name", "未命名")
            for item in npcs
            if len(_compact(item.get("text", ""))) < 20
        ]
        if thin:
            findings.append(
                _finding(
                    "npc.thin_profile",
                    "warning",
                    "部分 NPC 只有简短身份说明",
                    f"信息偏少的 NPC：{'、'.join(thin)}",
                    "补全身份、动机、隐瞒内容、信任条件与口吻。",
                    "npcs",
                )
            )
        npc_text = "\n".join(item.get("text", "") for item in npcs)
        missing = [
            label
            for label, cues in NPC_PROFILE_CUES.items()
            if not any(cue in npc_text for cue in cues)
        ]
        if len(missing) >= 2:
            findings.append(
                _finding(
                    "npc.profile_dimensions_missing",
                    "warning",
                    "NPC 档案缺少可扮演维度",
                    f"未覆盖：{'、'.join(missing)}",
                    "为重要 NPC 补齐动机、秘密/隐瞒、信任条件、口吻与可提供线索。",
                    "npcs",
                )
            )

    turns = list(parsed.get("turns") or [])
    san_failed = any(
        any("理智" in check and "失败" in check for check in turn.get("checks") or [])
        for turn in turns
    )
    if san_failed:
        narration_all = "\n".join(
            str(turn.get("narration") or "") for turn in turns
        )
        if not any(cue in narration_all for cue in SAN_CONSEQUENCE_CUES):
            findings.append(
                _finding(
                    "san.consequence_not_narrated",
                    "warning",
                    "SAN 失败只体现数值变化，缺少叙事后果",
                    "实际对局记录中存在理智检定失败，但回合叙事未出现短期疯狂/恐惧/强迫等症状",
                    "将失败后果写进当前或后续回合：短期疯狂、恐惧症、强迫行为、感官失真等，并影响行动。",
                    "playtest",
                )
            )

    endings = list(parsed.get("endings") or [])
    if endings:
        thin_summaries = [
            item for item in endings if len(_compact(item.get("summary", ""))) < 28
        ]
        if len(endings) < 3 or len(thin_summaries) >= max(3, len(endings)):
            findings.append(
                _finding(
                    "ending.choices_thin",
                    "warning",
                    "结局缺少差异化价值选择",
                    "；".join(
                        f"{item.get('title')}：{item.get('summary')}"
                        for item in endings[:4]
                    ),
                    "将结局映射到真相、救人、自保、牺牲、失败等不同价值取舍，并呼应核心机制。",
                    "endings",
                )
            )

    node_progress = sum(len(turn.get("node_progress") or []) for turn in turns)
    if turns and len(turns) < P0_MIN_TURNS_GUIDELINE and node_progress >= 2:
        findings.append(
            _finding(
                "pacing.fast_resolution",
                "warning",
                "对局回合偏少但节点推进较快",
                f"当前 {len(turns)} 回合，已出现 {node_progress} 次节点推进",
                "安全时长下建议 6–8 回合，让核心异常至少出现两次可验证现象并留出反证空间。",
                "playtest",
            )
        )
    if turns and parsed.get("opening_play") and turns[0].get("action"):
        overlap = _bigram_jaccard(parsed["opening_play"], turns[0]["action"])
        if overlap >= OPENING_ACTION_OVERLAP:
            findings.append(
                _finding(
                    "pacing.opening_action_repetition",
                    "warning",
                    "首回合行动与开场内容重复",
                    f"开场与首回合行动字面相似度 {overlap:.2f}",
                    "调整开场结束点或首回合行动，让玩家从新的决策点推进。",
                    "playtest",
                )
            )

    normalized = re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]", "", parsed.get("source_markdown", ""))
    if len(normalized) >= BOILERPLATE_NGRAM:
        grams = Counter(
            normalized[index : index + BOILERPLATE_NGRAM]
            for index in range(len(normalized) - BOILERPLATE_NGRAM + 1)
        )
        repeated = [
            (gram, count)
            for gram, count in grams.most_common(20)
            if count >= BOILERPLATE_MIN_COUNT
            and len(set(gram)) > 2
            and not gram.isdigit()
        ]
        if repeated:
            findings.append(
                _finding(
                    "style.boilerplate_repetition",
                    "warning",
                    "跨章节反复出现同一模板化长句/意象",
                    "；".join(f"“{gram}”×{count}" for gram, count in repeated[:4]),
                    "黄金集只校准结构节奏；按当前故事语境重写这些表达，避免具体短语和意象复用。",
                    "whole",
                )
            )

    penalty = sum(SEVERITY_PENALTY.get(item["severity"], 0) for item in findings)
    score = max(0, 100 - penalty)
    return findings, score


def collect_story_specific_terms(parsed: dict[str, Any]) -> list[str]:
    """收集故事专名与核心意象词；仅用于脱敏经验卡的防泄漏检查。"""
    terms: set[str] = set()
    title = _strip_title_quotes(parsed.get("title") or "")
    if len(title) >= 2:
        terms.add(title)
        for segment in re.findall(r"[\u4e00-\u9fff]{2,}|[A-Za-z][A-Za-z0-9_-]{2,}", title):
            if re.search(r"[\u4e00-\u9fff]", segment):
                if len(segment) <= 4:
                    terms.add(segment)
                if len(segment) >= 3:
                    for index in range(len(segment) - 1):
                        terms.add(segment[index : index + 2])
            else:
                terms.add(segment)
    for key in ("roster", "npcs"):
        for item in parsed.get(key) or []:
            name = str(item.get("name") or "").strip()
            if len(name) >= 2:
                terms.add(name)
                if "·" in name:
                    for part in name.split("·"):
                        if len(part.strip()) >= 2:
                            terms.add(part.strip())
    return sorted(
        (term for term in terms if len(term.strip()) >= 2),
        key=len,
        reverse=True,
    )


def _mask_source_overlap(text: str, source_compact: str) -> tuple[str, int]:
    """把经验卡与原文连续重合的长片段替换为抽象占位，防止具体情节泄漏。"""
    masked = 0
    for length in range(16, 7, -1):
        index = 0
        while index + length <= len(text):
            chunk = text[index : index + length]
            compact = _compact(chunk)
            if len(compact) >= 8 and compact in source_compact:
                text = text[:index] + "某核心机制" + text[index + length :]
                masked += 1
                index += len("某核心机制")
            else:
                index += 1
    return text, masked


def sanitize_experience_cards(
    cards: list[dict[str, Any]],
    parsed: dict[str, Any],
) -> dict[str, Any]:
    """脱敏 LLM 返回的跨故事经验卡，只保留结构问题/原则/约束。"""
    terms = collect_story_specific_terms(parsed)
    source_compact = _compact(parsed.get("source_markdown", ""))
    cleaned: list[dict[str, str]] = []
    masked_terms: set[str] = set()
    overlap_masked = 0
    for card in cards:
        if not isinstance(card, dict):
            continue
        entry: dict[str, str] = {}
        for key in ("dimension", "pattern_key", "pattern", "principle", "constraint_text", "check_hint"):
            value = str(card.get(key) or "").strip()
            if key != "dimension":
                for term in terms:
                    if term and term in value:
                        value = value.replace(term, "某核心元素")
                        masked_terms.add(term)
                value, hits = _mask_source_overlap(value, source_compact)
                overlap_masked += hits
            entry[key] = value
        if entry.get("pattern") and entry.get("principle"):
            entry.setdefault("dimension", "narrative_craft")
            entry.setdefault("pattern_key", "")
            cleaned.append(entry)
    return {
        "experiences": cleaned,
        "masked_terms": sorted(masked_terms),
        "overlap_masked": overlap_masked,
    }


def deterministic_experience_cards(findings: list[dict[str, Any]]) -> list[dict[str, str]]:
    """没有模型经验卡时的确定性脱敏经验（来自通用模式库，不含故事专名）。"""
    cards: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for item in findings:
        template = DETERMINISTIC_EXPERIENCE_TEMPLATES.get(item.get("code", ""))
        if not template:
            continue
        key = (item.get("dimension", ""), template["pattern_key"])
        if key in seen:
            continue
        seen.add(key)
        cards.append(
            {
                "dimension": item.get("dimension", "narrative_craft"),
                "pattern_key": template["pattern_key"],
                "pattern": template["pattern"],
                "principle": template["principle"],
                "constraint_text": template["constraint_text"],
                "check_hint": template["check_hint"],
            }
        )
    return cards


def rubric_payload() -> dict[str, Any]:
    return {
        "rubric_version": RUBRIC_VERSION,
        "dimensions": [
            {
                "id": item["id"],
                "label": item["label"],
                "weight": item["weight"],
                "criteria": list(item["criteria"]),
            }
            for item in RUBRIC_DIMENSIONS
        ],
    }


def _dedupe_texts(values: Any) -> list[str]:
    rows: list[str] = []
    seen: set[str] = set()
    if values in (None, "", [], {}):
        return rows
    items = values if isinstance(values, (list, tuple, set)) else [values]
    for item in items:
        if item in (None, "", [], {}):
            continue
        if isinstance(item, dict):
            text = "；".join(
                f"{key}：{value}" for key, value in item.items()
                if value not in (None, "", [], {})
            )
        else:
            text = str(item)
        text = text.strip()
        if text and text not in seen:
            seen.add(text)
            rows.append(text)
    return rows


def key_item_markdown_lines(sheet: dict[str, Any]) -> list[str]:
    """从 run_sheet 的节点 key_items 与线索 requires_item 汇总关键道具条目。"""
    data = sheet if isinstance(sheet, dict) else {}
    clues = [item for item in (data.get("clues") or []) if isinstance(item, dict)]
    clue_by_id = {str(item.get("id") or ""): item for item in clues if item.get("id")}
    item_clues: dict[str, list[str]] = {}
    extra_items: dict[str, dict[str, Any]] = {}
    for clue in clues:
        item_id = str(clue.get("requires_item") or "").strip()
        if not item_id:
            continue
        clue_label = str(clue.get("id") or "")
        item_clues.setdefault(item_id, []).append(clue_label)
        extra_items.setdefault(
            item_id,
            {
                "id": item_id,
                "name": str(clue.get("item_name") or item_id),
                "acquire_path": "见关联线索获取条件",
                "clue_id": clue_label,
            },
        )
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for node in data.get("key_nodes") or []:
        if not isinstance(node, dict):
            continue
        for item in node.get("key_items") or []:
            if not isinstance(item, dict):
                continue
            item_id = str(item.get("id") or item.get("name") or "").strip()
            if not item_id or item_id in seen:
                continue
            seen.add(item_id)
            provenance = (
                item.get("key_item_provenance")
                if isinstance(item.get("key_item_provenance"), dict)
                else {}
            )
            rows.append(
                {
                    "id": item_id,
                    "name": str(item.get("name") or provenance.get("item_name") or item_id),
                    "owner_type": str(
                        item.get("owner_type") or provenance.get("owner_type") or ""
                    ),
                    "owner": str(item.get("owner") or provenance.get("owner") or ""),
                    "acquire_path": str(
                        item.get("acquire_path")
                        or provenance.get("acquire_path")
                        or ""
                    ),
                    "source_node": str(
                        provenance.get("setup_node")
                        or provenance.get("source_node")
                        or node.get("id")
                        or ""
                    ),
                    "clue_id": str(
                        item.get("clue_id")
                        or provenance.get("clue_id")
                        or ""
                    ),
                    "clue_ids": list(item_clues.get(item_id, [])),
                }
            )
    for item_id, item in extra_items.items():
        if item_id in seen:
            continue
        rows.append(
            {
                "id": item_id,
                "name": str(item.get("name") or item_id),
                "owner_type": "",
                "owner": "",
                "acquire_path": str(item.get("acquire_path") or ""),
                "source_node": "",
                "clue_id": str(item.get("clue_id") or ""),
                "clue_ids": list(item_clues.get(item_id, [])),
            }
        )
    lines: list[str] = []
    for row in rows:
        parts = []
        owner = " / ".join(
            part for part in (row["owner_type"], row["owner"]) if part
        )
        if owner:
            parts.append(f"持有者：{owner}")
        if row["acquire_path"]:
            parts.append(f"获取方式：{row['acquire_path']}")
        if row["source_node"]:
            parts.append(f"来源节点：{row['source_node']}")
        clue_ids = list(dict.fromkeys([row["clue_id"], *row["clue_ids"]]))
        clue_ids = [value for value in clue_ids if value]
        if clue_ids:
            labels = []
            for clue_id in clue_ids:
                clue = clue_by_id.get(clue_id) or {}
                labels.append(
                    f"{clue_id}（{clue.get('source_group') or '线索'}）"
                )
            parts.append("关联线索：" + "、".join(labels))
        lines.append(
            f"- **{row['name']}**（`{row['id']}`）："
            + ("；".join(parts) or "（未填写持有/获取信息）")
        )
    return lines


def _first_san_text(item: dict[str, Any], keys: tuple[str, ...]) -> str:
    for key in keys:
        value = item.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
        if isinstance(value, (list, tuple)):
            joined = "；".join(
                str(entry).strip() for entry in value if str(entry).strip()
            )
            if joined:
                return joined
        if isinstance(value, dict):
            joined = "；".join(
                str(entry).strip()
                for entry in value.values()
                if str(entry).strip()
            )
            if joined:
                return joined
    return ""


def _san_link_list(item: dict[str, Any], keys: tuple[str, ...]) -> list[str]:
    rows: list[str] = []
    for key in keys:
        value = item.get(key)
        if isinstance(value, (list, tuple, set)):
            for entry in value:
                text = str(entry).strip()
                if text and text not in rows:
                    rows.append(text)
        elif isinstance(value, str) and value.strip():
            text = value.strip()
            if text not in rows:
                rows.append(text)
    return rows


def format_hazard_trigger_lines(sheet: dict[str, Any]) -> list[str]:
    """把结构化 SAN 触发渲染为评测可读章节，确保机制/后果/恢复可见。"""
    data = sheet if isinstance(sheet, dict) else {}
    node_titles = {
        str(node.get("id") or "").strip(): str(
            node.get("title") or node.get("id") or ""
        ).strip()
        for node in (data.get("key_nodes") or [])
        if isinstance(node, dict) and str(node.get("id") or "").strip()
    }
    lines: list[str] = []
    for item in get_story_triggers(data):
        if not isinstance(item, dict):
            continue
        node_id = str(item.get("node_id") or "").strip()
        node_label = node_titles.get(node_id) or node_id or "未绑定节点"
        trigger = _first_san_text(
            item, ("trigger", "trigger_scene", "scene", "description", "text")
        )
        check_kind = _first_san_text(
            item, ("check_kind", "skill", "check_skill")
        ) or "sanity"
        success_loss = item.get("success_loss")
        failure_loss = item.get("failure_loss")
        loss_parts: list[str] = []
        if isinstance(success_loss, (int, float)):
            loss_parts.append(f"成功损失 {success_loss}")
        if isinstance(failure_loss, (int, float)):
            loss_parts.append(f"失败损失 {failure_loss}")
        head = (
            f"- **{item.get('id') or 'san'}**（节点：{node_label}；检定：{check_kind}"
            + (f"；{' / '.join(loss_parts)}" if loss_parts else "")
            + f"）：{trigger or '（未填写触发场景）'}"
        )
        parts = [head]
        mechanism = _first_san_text(
            item, ("mechanism_ref", "mechanism", "mechanism_link", "core_mechanism")
        )
        if mechanism:
            parts.append(f"机制绑定：{mechanism}")
        failure_effect = _first_san_text(
            item,
            (
                "failure_effect",
                "failure_symptom",
                "failure_consequence",
                "symptom",
                "consequence",
                "effect",
            ),
        )
        if failure_effect:
            parts.append(f"失败后果：{failure_effect}")
        recovery = _first_san_text(
            item,
            (
                "recovery_condition",
                "recovery",
                "ongoing_effect",
                "lasting_effect",
                "after_effect",
            ),
        )
        if recovery:
            parts.append(f"恢复/持续影响：{recovery}")
        refs: list[str] = []
        clues = _san_link_list(item, ("linked_clues", "clue_ids", "clues"))
        if clues:
            refs.append("关联线索：" + "、".join(clues))
        conclusions = _san_link_list(
            item, ("linked_conclusions", "conclusion_ids")
        )
        if conclusions:
            refs.append("关联结论：" + "、".join(conclusions))
        endings = _san_link_list(
            item, ("ending_refs", "ending_ids", "linked_endings")
        )
        if endings:
            refs.append("关联结局：" + "、".join(endings))
        if refs:
            parts.append("；".join(refs))
        lines.append("；".join(parts))
    return lines


def format_npc_profile_text(npc: dict[str, Any]) -> str:
    """把 NPC 结构化字段渲染为不重复、无 Python 字典外壳的可读档案文本。"""
    parts: list[str] = []
    role = str(npc.get("role") or "").strip()
    public_identity = str(npc.get("public_identity") or "").strip()
    if public_identity and public_identity != role:
        parts.append(f"身份：{role + '；' if role else ''}公开身份：{public_identity}")
    elif role:
        parts.append(f"身份：{role}")
    # motivation/goal 是同一语义概念的不同别名，按优先级只渲染一次，
    # 避免评测文本里出现两条“动机：”被误判为字段重复。
    goals = _dedupe_texts([npc.get("motivation"), npc.get("goal")])
    primary_goal = goals[0] if goals else ""
    if primary_goal:
        parts.append("动机：" + primary_goal)
    desires = [item for item in _dedupe_texts([npc.get("desire")]) if item != primary_goal]
    if desires:
        parts.append("欲望：" + "；".join(desires))
    means = _dedupe_texts([npc.get("means")])
    if means:
        parts.append("手段：" + "；".join(means))
    pressure = _dedupe_texts([npc.get("pressure")])
    if pressure:
        parts.append("压力：" + "；".join(pressure))
    conceal = _dedupe_texts([npc.get("secret")])
    if conceal:
        parts.append("隐瞒：" + "；".join(conceal))
    hidden_identity = [
        item
        for item in _dedupe_texts([npc.get("hidden_identity")])
        if item not in {role, public_identity}
    ]
    if hidden_identity:
        parts.append("隐藏身份：" + "；".join(hidden_identity))
    voice = npc.get("voice")
    reply = str(npc.get("reply") or "").strip()
    if isinstance(voice, dict):
        tone = str(voice.get("tone") or voice.get("style") or "").strip()
        samples = _dedupe_texts(
            voice.get("sample_lines") or voice.get("samples") or []
        )
        sample = reply or (samples[0] if samples else "")
        bits = []
        if tone:
            bits.append(tone)
        if sample:
            bits.append(f"例：“{sample}”")
        if bits:
            parts.append("口吻：" + "；".join(bits))
    else:
        voice_text = str(voice or "").strip()
        if voice_text:
            parts.append("口吻：" + voice_text)
        elif reply:
            parts.append(f"口吻：例：“{reply}”")
    trust = _dedupe_texts([npc.get("trust_condition")])
    if trust:
        parts.append("信任条件：" + "；".join(trust))
    knowledge = _dedupe_texts(npc.get("knowledge"))
    if knowledge:
        parts.append("知道：" + "；".join(knowledge))
    return "；".join(parts)


def render_story_sheet_markdown(
    sheet: dict[str, Any] | None,
    *,
    title: str = "",
    story_source: str = "",
    extra_metadata: dict[str, Any] | None = None,
) -> str:
    """把运行期 story sheet 渲染为评测标准 Markdown，供故事生成 gate 只读检查。"""
    data = sheet if isinstance(sheet, dict) else {}
    story_title = str(title or data.get("title") or "未命名故事").strip()
    tags = list(data.get("tags") or [])
    labels = data.get("tag_labels") or {}
    if isinstance(labels, dict):
        tag_text = "、".join(str(labels.get(tag) or tag) for tag in tags)
    elif isinstance(labels, list) and labels:
        tag_text = "、".join(str(item) for item in labels)
    else:
        tag_text = "、".join(str(tag) for tag in tags)
    if not tag_text:
        tag_text = "（无）"
    lines = [
        f"# 《{story_title}》",
        "",
        f"- 故事来源：{story_source or data.get('story_source') or ''}",
        f"- 故事阶段：{data.get('story_stage') or ''}",
        f"- 标签：{tag_text}",
    ]
    for key, value in (extra_metadata or {}).items():
        lines.append(f"- {key}：{value}")
    lines.extend(
        [
            "",
            "## 故事梗概",
            "",
            str(data.get("premise") or "（暂无梗概）"),
            "",
            "## 开场",
            "",
            str(data.get("opening") or "（暂无开场）"),
            "",
        ]
    )
    beats = data.get("beats") or []
    if beats:
        lines.extend(["## 节拍", ""])
        for beat in beats:
            lines.append(f"- {str(beat)}")
        lines.append("")
    npcs = [item for item in (data.get("npcs") or []) if isinstance(item, dict)]
    antagonist = data.get("antagonist")
    if isinstance(antagonist, dict) and antagonist:
        antagonist_name = str(antagonist.get("name") or antagonist.get("id") or "").strip()
        if antagonist_name and not any(
            str(item.get("name") or item.get("id") or "").strip() == antagonist_name
            for item in npcs
        ):
            npcs = [*npcs, antagonist]
    if npcs:
        lines.extend(["## 人物（NPC）", ""])
        for npc in npcs:
            name = str(npc.get("name") or "未命名人物")
            lines.append(
                f"- **{name}**：{format_npc_profile_text(npc) or '（未填写身份）'}"
            )
        lines.append("")
    nodes = [
        item
        for item in (data.get("key_nodes") or [])
        if isinstance(item, dict) and str(item.get("kind") or "") != "recovery"
    ]
    if nodes:
        lines.extend(["## 关键节点", ""])
        for node in nodes:
            lines.append(f"### {node.get('title') or node.get('id') or '节点'}")
            summary = str(
                node.get("summary")
                or (
                    (node.get("guidance") or {}).get("story")
                    if isinstance(node.get("guidance"), dict)
                    else ""
                )
                or ""
            ).strip()
            if summary:
                lines.extend(["", summary])
            required = [
                str(item).strip()
                for item in (node.get("required_facts") or [])
                if str(item).strip()
            ]
            remaining_required = [item for item in required if item not in summary]
            if remaining_required:
                lines.extend(["", "必须事实："])
                lines.extend(f"- {item}" for item in remaining_required)
            lines.append("")
    clues = [item for item in (data.get("clues") or []) if isinstance(item, dict)]
    if clues:
        lines.extend(["## 线索", ""])
        for clue in clues:
            group = str(
                clue.get("source_group")
                or clue.get("source_type")
                or clue.get("kind")
                or clue.get("type")
                or "unknown"
            ).strip()
            truth_status = str(
                clue.get("truth_status")
                or ("misleading" if clue.get("misleading") else "true")
            ).strip()
            lines.append(
                f"- **{clue.get('id') or ' clue'}** [{group} / {truth_status}]："
                f"{clue.get('text') or ''}"
            )
        lines.append("")
    item_lines = key_item_markdown_lines(data)
    if item_lines:
        lines.extend(["## 关键道具", "", *item_lines, ""])
    conclusions = [item for item in (data.get("conclusions") or []) if isinstance(item, dict)]
    if conclusions:
        lines.extend(["## 结论", ""])
        for item in conclusions:
            conclusion_text = ""
            for key in (
                "text",
                "summary",
                "statement",
                "claim",
                "description",
                "content",
                "title",
            ):
                value = item.get(key)
                if isinstance(value, str) and value.strip():
                    conclusion_text = value.strip()
                    break
            lines.append(
                f"- **{item.get('id') or '结论'}**：{conclusion_text}"
            )
        lines.append("")
    san_lines = format_hazard_trigger_lines(data)
    if san_lines:
        lines.extend(["## 理智触发（SAN）", "", *san_lines, ""])
    endings = [item for item in (data.get("endings") or []) if isinstance(item, dict)]
    if endings:
        lines.extend(["## 结局", ""])
        for ending in endings:
            lines.append(
                f"- **{ending.get('title') or '结局'}**（{ending.get('id') or ''}）："
                f"{ending.get('summary') or ending.get('epilogue') or ''}"
            )
        lines.append("")
    worldbook = [item for item in (data.get("worldbook") or []) if isinstance(item, dict)]
    if worldbook:
        lines.extend(["## 世界书", ""])
        for entry in worldbook:
            keywords = "、".join(str(item) for item in (entry.get("keywords") or []))
            lines.append(
                f"- **{keywords or entry.get('id') or '条目'}**：{entry.get('text') or ''}"
            )
        lines.append("")
    truth = data.get("gm_truth")
    if isinstance(truth, dict):
        truth_lines = []
        for key, value in truth.items():
            if value in (None, "", [], {}):
                continue
            if isinstance(value, dict):
                nested = "；".join(
                    f"{sub_key}: {sub_value}"
                    for sub_key, sub_value in value.items()
                    if sub_value not in (None, "", [], {})
                )
                truth_lines.append(f"- **{key}**：{nested}")
            elif isinstance(value, (list, tuple)):
                truth_lines.append(
                    f"- **{key}**：{'；'.join(str(item) for item in value)}"
                )
            else:
                truth_lines.append(f"- **{key}**：{value}")
        if truth_lines:
            lines.extend(["## 主持人内部真相（GM only）", "", *truth_lines, ""])
    else:
        truth_text = str(truth or "").strip()
        if truth_text:
            lines.extend(["## 主持人内部真相（GM only）", "", truth_text, ""])
    return "\n".join(lines).rstrip() + "\n"


EXPERIENCE_STATUSES: tuple[str, ...] = (
    "candidate",
    "validated",
    "active",
    "retired",
)
# 经验卡治理状态机：候选经验需先验证才能生效；生效经验只能退役，退役可回流重审。
EXPERIENCE_STATUS_TRANSITIONS: dict[str, set[str]] = {
    "candidate": {"validated", "retired"},
    "validated": {"active", "candidate", "retired"},
    "active": {"retired"},
    "retired": {"candidate"},
}


def can_transition_experience_status(current: str, target: str) -> bool:
    if current == target:
        return True
    return target in EXPERIENCE_STATUS_TRANSITIONS.get(current, set())


def compare_quality_reports(
    before_report: dict[str, Any],
    after_report: dict[str, Any],
    *,
    before_markdown: str = "",
    after_markdown: str = "",
) -> dict[str, Any]:
    """比较两轮评测：分数/维度变化、问题增减与章节变更。"""
    before_report = before_report if isinstance(before_report, dict) else {}
    after_report = after_report if isinstance(after_report, dict) else {}
    before_overall = before_report.get("overall") if isinstance(before_report.get("overall"), dict) else {}
    after_overall = after_report.get("overall") if isinstance(after_report.get("overall"), dict) else {}
    before_score = before_overall.get("score")
    after_score = after_overall.get("score")
    score_delta = (
        round(float(after_score) - float(before_score), 1)
        if isinstance(before_score, (int, float))
        and isinstance(after_score, (int, float))
        else None
    )
    before_dims = (
        ((before_report.get("llm") or {}).get("dimensions") or {})
        if isinstance(before_report.get("llm"), dict)
        else {}
    )
    after_dims = (
        ((after_report.get("llm") or {}).get("dimensions") or {})
        if isinstance(after_report.get("llm"), dict)
        else {}
    )
    dimension_deltas: dict[str, dict[str, Any]] = {}
    for dim_id in sorted(set(before_dims) | set(after_dims)):
        b = before_dims.get(dim_id) if isinstance(before_dims.get(dim_id), dict) else {}
        a = after_dims.get(dim_id) if isinstance(after_dims.get(dim_id), dict) else {}
        bs = b.get("score")
        as_ = a.get("score")
        dimension_deltas[dim_id] = {
            "before": bs,
            "after": as_,
            "delta": (
                round(float(as_) - float(bs), 2)
                if isinstance(bs, (int, float)) and isinstance(as_, (int, float))
                else None
            ),
        }

    def _findings(report: dict[str, Any]) -> dict[str, dict[str, Any]]:
        rows: dict[str, dict[str, Any]] = {}
        for item in report.get("findings") or []:
            if not isinstance(item, dict):
                continue
            code = str(item.get("code") or "")
            if not code:
                continue
            # 同一 code 可能来自确定性/LLM；按 source+code 去重保留更严重者。
            key = f"{item.get('source') or 'unknown'}:{code}"
            existing = rows.get(key)
            if existing is None:
                rows[key] = item
            else:
                rank = {"error": 3, "warning": 2, "info": 1}
                if rank.get(str(item.get("severity")), 0) > rank.get(
                    str(existing.get("severity")), 0
                ):
                    rows[key] = item
        return rows

    before_findings = _findings(before_report)
    after_findings = _findings(after_report)
    added = [
        {
            "key": key,
            "severity": item.get("severity"),
            "dimension": item.get("dimension"),
            "code": item.get("code"),
            "evidence": item.get("evidence"),
        }
        for key, item in after_findings.items()
        if key not in before_findings
    ]
    resolved = [
        {
            "key": key,
            "severity": item.get("severity"),
            "dimension": item.get("dimension"),
            "code": item.get("code"),
            "evidence": item.get("evidence"),
        }
        for key, item in before_findings.items()
        if key not in after_findings
    ]
    remaining = [
        {
            "key": key,
            "severity": item.get("severity"),
            "dimension": item.get("dimension"),
            "code": item.get("code"),
        }
        for key, item in after_findings.items()
        if key in before_findings
    ]

    section_changes: dict[str, list[str]] = {
        "changed": [],
        "added": [],
        "removed": [],
    }
    if before_markdown or after_markdown:
        before_sections = parse_story_markdown(before_markdown).get("raw_sections") or {}
        after_sections = parse_story_markdown(after_markdown).get("raw_sections") or {}
        for heading in sorted(set(before_sections) | set(after_sections)):
            if heading not in before_sections:
                section_changes["added"].append(heading)
            elif heading not in after_sections:
                section_changes["removed"].append(heading)
            elif str(before_sections[heading]).strip() != str(after_sections[heading]).strip():
                section_changes["changed"].append(heading)
    diff_lines = list(
        unified_diff(
            str(before_report.get("story", {}).get("title") or "").splitlines(),
            str(after_report.get("story", {}).get("title") or "").splitlines(),
        )
    )
    markdown_diff = ""
    if before_markdown or after_markdown:
        markdown_diff = "\n".join(
            list(
                unified_diff(
                    str(before_markdown or "").splitlines(),
                    str(after_markdown or "").splitlines(),
                    fromfile="before.md",
                    tofile="after.md",
                    lineterm="",
                    n=2,
                )
            )[:200]
        )
    revision = after_report.get("revision") if isinstance(after_report.get("revision"), dict) else {}
    return {
        "schema_version": "quality_diff.v1",
        "before": {
            "evaluation_id": before_report.get("evaluation_id"),
            "score": before_score,
            "passed": before_overall.get("passed"),
            "hard_gate_failed": list(before_overall.get("hard_gate_failed") or []),
            "finding_count": len(before_findings),
        },
        "after": {
            "evaluation_id": after_report.get("evaluation_id"),
            "score": after_score,
            "passed": after_overall.get("passed"),
            "hard_gate_failed": list(after_overall.get("hard_gate_failed") or []),
            "finding_count": len(after_findings),
        },
        "score_delta": score_delta,
        "dimension_deltas": dimension_deltas,
        "findings_added": added,
        "findings_resolved": resolved,
        "findings_remaining": remaining,
        "section_changes": section_changes,
        "revision": {
            "source_evaluation_id": revision.get("source_evaluation_id"),
            "model": revision.get("model"),
            "change_summary": list(revision.get("change_summary") or []),
            "addressed_issue_codes": list(revision.get("addressed_issue_codes") or []),
        },
        "unified_diff_preview": markdown_diff[:8000],
        "title_diff": "\n".join(diff_lines)[:1000],
    }


# 经验回流阈值：仅由“已生效(active)”经验进入生成提示词；回归对比给出 promote/reject/rollback。
REGRESSION_PASS_RATE_DROP_LIMIT = 0.05
REGRESSION_SCORE_DROP_LIMIT = 3.0
REGRESSION_DIMENSION_DROP_LIMIT = 0.5
PROMOTE_SCORE_GAIN_MIN = 2.0


def build_generation_experience_context(
    cards: list[dict[str, Any]],
    *,
    max_entries: int = 20,
) -> dict[str, Any]:
    """把已生效的脱敏经验卡整理为生成侧结构约束（不包含故事专名/具体情节）。"""
    active = [
        card
        for card in (cards or [])
        if isinstance(card, dict)
        and str(card.get("status") or "active") == "active"
        and str(card.get("constraint_text") or card.get("principle") or "").strip()
    ][: max(1, int(max_entries or 20))]
    constraints: list[dict[str, Any]] = []
    fingerprint_parts: list[str] = []
    for card in active:
        constraint = str(
            card.get("constraint_text") or card.get("principle") or ""
        ).strip()
        principle = str(card.get("principle") or "").strip()
        entry = {
            "experience_id": card.get("experience_id") or card.get("id"),
            "dimension": str(card.get("dimension") or "narrative_craft"),
            "pattern": str(card.get("pattern") or "").strip(),
            "principle": principle,
            "constraint_text": constraint,
            "check_hint": str(card.get("check_hint") or "").strip(),
        }
        constraints.append(entry)
        fingerprint_parts.append(
            f"{entry['experience_id']}:{entry['dimension']}:{constraint}"
        )
    fingerprint = hashlib.sha1(
        "|".join(sorted(fingerprint_parts)).encode("utf-8")
    ).hexdigest()[:16] if fingerprint_parts else ""
    prompt_lines = []
    if constraints:
        prompt_lines.append("【已验证叙事质量经验（脱敏结构约束；只约束结构，不复制具体内容）】")
        for index, item in enumerate(constraints, start=1):
            line = f"{index}. [{item['dimension']}] {item['constraint_text']}"
            if item["check_hint"]:
                line += f"（检查：{item['check_hint']}）"
            prompt_lines.append(line)
    return {
        "schema_version": PLATFORM_SCHEMA_VERSION,
        "rubric_version": RUBRIC_VERSION,
        "count": len(constraints),
        "fingerprint": fingerprint,
        "constraints": constraints,
        "prompt": "\n".join(prompt_lines),
    }


def _sample_std(values: list[Any]) -> float:
    numbers = [float(item) for item in values if isinstance(item, (int, float))]
    if len(numbers) < 2:
        return 0.0
    mean = sum(numbers) / len(numbers)
    variance = sum((item - mean) ** 2 for item in numbers) / (len(numbers) - 1)
    return math.sqrt(max(0.0, variance))


def _standard_error(before_values: Any, after_values: Any) -> float | None:
    if not isinstance(before_values, list) or not isinstance(after_values, list):
        return None
    before_numbers = [float(item) for item in before_values if isinstance(item, (int, float))]
    after_numbers = [float(item) for item in after_values if isinstance(item, (int, float))]
    if len(before_numbers) < 2 or len(after_numbers) < 2:
        return None
    var_before = _sample_std(before_numbers) ** 2
    var_after = _sample_std(after_numbers) ** 2
    return math.sqrt(var_before / len(before_numbers) + var_after / len(after_numbers))


def _significant_drop(
    delta: float | None,
    before_values: Any,
    after_values: Any,
    limit: float,
) -> bool:
    """下降超过阈值且（在多样本下）达到近似 95% 统计显著才判回退。"""
    if delta is None or delta > -limit:
        return False
    se = _standard_error(before_values, after_values)
    if se is None:
        # 单样本无法估计方差，沿用旧的阈值判断保持兼容。
        return True
    if se <= 1e-9:
        return True
    return abs(delta) >= 1.96 * se


def decide_narrative_regression(
    before: dict[str, Any],
    after: dict[str, Any],
) -> dict[str, Any]:
    """根据基线与候选评测聚合指标给出 promote/reject/rollback 建议。

    多样本（samples>=2 且提供 score_values/dimension_values）时，分数与维度
    回退需同时超过阈值并通过近似 95% 显著性检验才触发 rollback；单样本保持
    原阈值语义以兼容历史数据。
    """
    before = before if isinstance(before, dict) else {}
    after = after if isinstance(after, dict) else {}
    before_samples = int(before.get("samples") or 0)
    after_samples = int(after.get("samples") or 0)
    if before_samples <= 0 or after_samples <= 0:
        return {
            "decision": "reject",
            "recommendation": "reject",
            "reasons": ["基线与候选都必须至少包含一条有效评测"],
            "score_delta": None,
            "pass_rate_delta": None,
            "hard_failed_delta": None,
            "dimension_deltas": {},
            "statistics": {"score_se": None, "dimension_se": {}},
        }
    before_score = before.get("average_score")
    after_score = after.get("average_score")
    score_delta = (
        round(float(after_score) - float(before_score), 2)
        if isinstance(before_score, (int, float))
        and isinstance(after_score, (int, float))
        else None
    )
    pass_delta = round(
        float(after.get("pass_rate") or 0) - float(before.get("pass_rate") or 0), 3
    )
    hard_delta = int(after.get("hard_failed") or 0) - int(before.get("hard_failed") or 0)
    before_dims = before.get("dimension_scores") or {}
    after_dims = after.get("dimension_scores") or {}
    before_dim_values = before.get("dimension_values") or {}
    after_dim_values = after.get("dimension_values") or {}
    dimension_deltas: dict[str, float | None] = {}
    dimension_se: dict[str, float | None] = {}
    ignored_drops: list[str] = []
    dropped_dims: list[str] = []
    for key in sorted(set(before_dims) | set(after_dims)):
        b = before_dims.get(key)
        a = after_dims.get(key)
        delta = (
            round(float(a) - float(b), 2)
            if isinstance(b, (int, float)) and isinstance(a, (int, float))
            else None
        )
        dimension_deltas[key] = delta
        se = _standard_error(
            (before_dim_values or {}).get(key),
            (after_dim_values or {}).get(key),
        )
        dimension_se[key] = round(se, 4) if se is not None else None
        if isinstance(delta, (int, float)) and delta <= -REGRESSION_DIMENSION_DROP_LIMIT:
            if _significant_drop(
                delta,
                (before_dim_values or {}).get(key),
                (after_dim_values or {}).get(key),
                REGRESSION_DIMENSION_DROP_LIMIT,
            ):
                dropped_dims.append(f"{key}({delta})")
            else:
                ignored_drops.append(f"{key}({delta})")
    score_se = _standard_error(
        before.get("score_values"), after.get("score_values")
    )
    statistics = {
        "score_se": round(score_se, 4) if score_se is not None else None,
        "dimension_se": dimension_se,
    }
    reasons: list[str] = []
    rollback = False
    if hard_delta > 0:
        rollback = True
        reasons.append(f"硬门槛失败数增加：{int(before.get('hard_failed') or 0)} → {int(after.get('hard_failed') or 0)}")
    if pass_delta < -REGRESSION_PASS_RATE_DROP_LIMIT:
        rollback = True
        reasons.append(f"通过率下降：{before.get('pass_rate')} → {after.get('pass_rate')}")
    if _significant_drop(
        score_delta,
        before.get("score_values"),
        after.get("score_values"),
        REGRESSION_SCORE_DROP_LIMIT,
    ):
        rollback = True
        reasons.append(f"平均分显著下降超过阈值：{score_delta}")
    if dropped_dims:
        rollback = True
        reasons.append("维度分显著下降：" + "、".join(dropped_dims))
    base_result = {
        "score_delta": score_delta,
        "pass_rate_delta": pass_delta,
        "hard_failed_delta": hard_delta,
        "dimension_deltas": dimension_deltas,
        "statistics": statistics,
        "ignored_dimension_drops": ignored_drops,
    }
    if rollback:
        return {
            "decision": "rollback",
            "recommendation": "rollback",
            "reasons": reasons,
            **base_result,
        }
    improved = (
        score_delta is not None
        and score_delta >= PROMOTE_SCORE_GAIN_MIN
        and pass_delta >= 0
        and hard_delta <= 0
        and not dropped_dims
    )
    if improved:
        return {
            "decision": "promote",
            "recommendation": "promote",
            "reasons": [f"平均分提升 {score_delta}，未出现硬门槛或通过率回退"],
            **base_result,
        }
    reasons = reasons or [
        f"未见足够提升（平均分变化 {score_delta}，promote 阈值 +{PROMOTE_SCORE_GAIN_MIN}）"
    ]
    return {
        "decision": "reject",
        "recommendation": "reject",
        "reasons": reasons,
        **base_result,
    }


# ==================== 回归长跑：跨故事回归集与留出门禁 ====================

REGRESSION_CASE_SPLITS: tuple[str, ...] = ("regression", "holdout")
REGRESSION_RUN_DECISIONS: tuple[str, ...] = (
    "baseline",
    "promote",
    "reject",
    "rollback",
)


def normalize_regression_cases(
    raw_cases: list[dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    """校验并规范化跨故事回归用例（数据驱动，不绑定具体故事内容）。"""
    from app.domain.play_mode import VALID_PLAY_MODES, normalize_play_mode

    if not isinstance(raw_cases, list) or not raw_cases:
        raise ValueError("回归集至少需要一条用例")
    normalized: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for index, raw in enumerate(raw_cases):
        if not isinstance(raw, dict):
            raise ValueError(f"回归用例 #{index + 1} 必须是对象")
        title = str(raw.get("title") or "").strip()
        if not title:
            raise ValueError(f"回归用例 #{index + 1} 缺少 title")
        case_id = str(raw.get("case_id") or f"case_{index + 1}").strip()[:64]
        if not case_id:
            case_id = f"case_{index + 1}"
        if case_id in seen_ids:
            raise ValueError(f"回归用例 case_id 重复：{case_id}")
        seen_ids.add(case_id)
        split = str(raw.get("split") or "regression").strip().lower()
        if split not in REGRESSION_CASE_SPLITS:
            raise ValueError(f"回归用例 {case_id} 的 split 无效：{split}")
        raw_tags = raw.get("tags")
        if isinstance(raw_tags, str):
            tags = [item.strip() for item in re.split(r"[,，、]", raw_tags) if item.strip()]
        elif isinstance(raw_tags, list):
            tags = [str(item).strip() for item in raw_tags if str(item).strip()]
        else:
            tags = []
        try:
            duration_min = int(raw.get("duration_min") or 30)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"回归用例 {case_id} 的 duration_min 无效") from exc
        if duration_min < 15 or duration_min > 240:
            raise ValueError(f"回归用例 {case_id} 的 duration_min 需在 15-240 分钟")
        raw_play_mode = str(raw.get("play_mode") or "investigation").strip().lower()
        play_mode = (
            raw_play_mode
            if raw_play_mode in VALID_PLAY_MODES
            else normalize_play_mode(raw_play_mode)
        )
        normalized.append(
            {
                "case_id": case_id,
                "title": title[:120],
                "adventure": str(raw.get("adventure") or "").strip()[:2000],
                "tags": tags,
                "duration_min": duration_min,
                "ruleset_id": str(raw.get("ruleset_id") or "coc7e").strip()[:48],
                "ruleset_version": str(raw.get("ruleset_version") or "1.0").strip()[:24],
                "difficulty": str(raw.get("difficulty") or "standard").strip()[:24],
                "play_mode": play_mode,
                "split": split,
            }
        )
    return normalized


def finalize_suite_regression_decision(
    overall: dict[str, Any],
    split_decisions: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """在整体回归决策上叠加留出集门禁，防止只对回归集过拟合。

    - 整体或任一留出集出现 rollback 回退 → rollback；
    - 整体决策 promote 但留出集分数/通过率下降或硬门槛增加 → reject（过拟合保护）；
    - 整体 reject 保持 reject；promote 需要留出集不出现回退。
    """
    overall = overall if isinstance(overall, dict) else {}
    splits = split_decisions if isinstance(split_decisions, dict) else {}
    decision = str(overall.get("decision") or "reject")
    reasons = [str(item) for item in (overall.get("reasons") or [])]
    holdout = splits.get("holdout") if isinstance(splits.get("holdout"), dict) else None
    regression_split = (
        splits.get("regression") if isinstance(splits.get("regression"), dict) else None
    )
    guard: dict[str, Any] = {
        "holdout_present": bool(holdout and int(holdout.get("samples") or 0) > 0),
        "regression_present": bool(
            regression_split and int(regression_split.get("samples") or 0) > 0
        ),
        "holdout_decision": (holdout or {}).get("decision"),
        "regression_decision": (regression_split or {}).get("decision"),
        "overfit_blocked": False,
    }
    if holdout and int(holdout.get("samples") or 0) > 0:
        holdout_decision = str(holdout.get("decision") or "reject")
        if holdout_decision == "rollback":
            return {
                "decision": "rollback",
                "reasons": reasons + ["留出集出现回退，触发回滚保护"],
                "overall_decision": decision,
                "guard": guard,
            }
        holdout_delta = holdout.get("score_delta")
        holdout_improved_signal = (
            isinstance(holdout_delta, (int, float)) and holdout_delta < 0
        ) or float(holdout.get("pass_rate_delta") or 0) < 0 or int(
            holdout.get("hard_failed_delta") or 0
        ) > 0
        if decision == "promote" and holdout_improved_signal:
            guard["overfit_blocked"] = True
            return {
                "decision": "reject",
                "reasons": reasons
                + ["整体提升但留出集出现回退，判定疑似过拟合，不推进生效"],
                "overall_decision": decision,
                "guard": guard,
            }
        if decision == "promote" and holdout_decision == "reject":
            holdout_delta = holdout.get("score_delta")
            if isinstance(holdout_delta, (int, float)) and holdout_delta <= 0:
                guard["overfit_blocked"] = True
                return {
                    "decision": "reject",
                    "reasons": reasons
                    + ["留出集未见改善，不满足跨故事泛化要求，不推进生效"],
                    "overall_decision": decision,
                    "guard": guard,
                }
    elif decision == "promote":
        reasons = reasons + ["未配置留出集样本，仅按回归集决策"]
    return {
        "decision": decision,
        "reasons": reasons,
        "overall_decision": decision,
        "guard": guard,
    }


DIVERSITY_SCHEMA_VERSION = "story_diversity.v1"
DIVERSITY_SIMILARITY_LIMIT = 0.75
DIVERSITY_DELTA_LIMIT = 0.2


def _diversity_normalized_chars(markdown: str) -> str:
    """去掉 Markdown 标记、ID/代码片段与空白后保留用于比较的字符流。"""
    text = re.sub(r"```.*?```", "", str(markdown or ""), flags=re.S)
    text = re.sub(r"\*\*[^*]+\*\*", "", text)
    text = re.sub(r"`[^`]+`", "", text)
    text = re.sub(r"[#>*\-|\[\]()]", "", text)
    return "".join(char for char in text if char.isalnum())


def _diversity_ngrams(text: str, size: int = 5) -> set[str]:
    if len(text) < size:
        return {text} if text else set()
    return {text[index : index + size] for index in range(len(text) - size + 1)}


def compute_story_diversity(
    stories: list[Any],
    *,
    ngram_size: int = 5,
) -> dict[str, Any]:
    """计算一组故事之间的内容相似度与共享 n-gram 比例，监测模板化塌缩。

    输入为 Markdown 字符串或 {"text": ..., "case_id": ...} 对象；跨故事用
    字符 n-gram Jaccard 衡量相似度，不依赖外部模型或词典。
    """
    items: list[dict[str, Any]] = []
    for index, raw in enumerate(stories or []):
        if isinstance(raw, dict):
            text = str(raw.get("text") or "")
            case_id = str(raw.get("case_id") or "")
            sample_index = raw.get("sample_index")
        else:
            text = str(raw or "")
            case_id = ""
            sample_index = None
        grams = _diversity_ngrams(_diversity_normalized_chars(text), ngram_size)
        items.append(
            {
                "index": index,
                "case_id": case_id,
                "sample_index": sample_index,
                "grams": grams,
            }
        )
    active = [item for item in items if item["grams"]]
    pair_similarities: list[float] = []
    identical_pairs = 0
    for left in range(len(active)):
        for right in range(left + 1, len(active)):
            a = active[left]["grams"]
            b = active[right]["grams"]
            union = len(a | b)
            similarity = len(a & b) / union if union else 0.0
            pair_similarities.append(round(similarity, 4))
            if similarity >= 0.98:
                identical_pairs += 1
    union_grams: set[str] = set()
    shared_grams: set[str] = set()
    if active:
        counts: Counter[str] = Counter()
        for item in active:
            union_grams |= item["grams"]
            counts.update(item["grams"])
        threshold = max(2, math.ceil(len(active) / 2))
        shared_grams = {gram for gram, count in counts.items() if count >= threshold}
    by_case: dict[str, dict[str, Any]] = {}
    case_ids = sorted({item["case_id"] for item in active if item["case_id"]})
    for case_id in case_ids:
        case_items = [item for item in active if item["case_id"] == case_id]
        case_pairs: list[float] = []
        for left in range(len(case_items)):
            for right in range(left + 1, len(case_items)):
                a = case_items[left]["grams"]
                b = case_items[right]["grams"]
                union = len(a | b)
                case_pairs.append(round(len(a & b) / union, 4) if union else 0.0)
        by_case[case_id] = {
            "story_count": len(case_items),
            "mean_pairwise_similarity": (
                round(sum(case_pairs) / len(case_pairs), 4) if case_pairs else None
            ),
            "max_pairwise_similarity": max(case_pairs) if case_pairs else None,
        }
    return {
        "schema_version": DIVERSITY_SCHEMA_VERSION,
        "story_count": len(active),
        "pair_count": len(pair_similarities),
        "mean_pairwise_similarity": (
            round(sum(pair_similarities) / len(pair_similarities), 4)
            if pair_similarities
            else None
        ),
        "max_pairwise_similarity": max(pair_similarities) if pair_similarities else None,
        "min_pairwise_similarity": min(pair_similarities) if pair_similarities else None,
        "identical_pair_count": identical_pairs,
        "shared_ngram_ratio": (
            round(len(shared_grams) / len(union_grams), 4) if union_grams else None
        ),
        "by_case": by_case,
    }


def evaluate_diversity_guard(
    candidate: dict[str, Any] | None,
    baseline: dict[str, Any] | None = None,
    *,
    similarity_limit: float = DIVERSITY_SIMILARITY_LIMIT,
    delta_limit: float = DIVERSITY_DELTA_LIMIT,
) -> dict[str, Any]:
    """多样性门禁：候选故事相似度过高或较基线明显上升时阻断 promote。

    只在候选有至少 2 篇可比较故事时生效；单篇/空样本不误伤。
    """
    candidate = candidate if isinstance(candidate, dict) else {}
    baseline = baseline if isinstance(baseline, dict) else {}
    candidate_count = int(candidate.get("story_count") or 0)
    base_count = int(baseline.get("story_count") or 0)
    candidate_mean = candidate.get("mean_pairwise_similarity")
    base_mean = baseline.get("mean_pairwise_similarity")
    delta = (
        round(float(candidate_mean) - float(base_mean), 4)
        if candidate_count >= 2
        and base_count >= 2
        and isinstance(candidate_mean, (int, float))
        and isinstance(base_mean, (int, float))
        else None
    )
    blocked = False
    reasons: list[str] = []
    if candidate_count >= 2 and isinstance(candidate_mean, (int, float)):
        # 有基线时只看“相对基线的相似度上升”（塌缩信号）；基线本身同样
        # 模板化时不应因绝对相似度高而阻断，避免基线一致时误伤 promote。
        if delta is None and candidate_mean >= similarity_limit:
            blocked = True
            reasons.append(
                f"候选故事平均相似度过高：{candidate_mean} ≥ {similarity_limit}"
            )
        if delta is not None and delta >= delta_limit:
            blocked = True
            reasons.append(
                f"候选故事相似度较基线明显上升：{base_mean} → {candidate_mean}（+{delta}）"
            )
    return {
        "blocked": blocked,
        "reasons": reasons,
        "candidate_mean_pairwise_similarity": candidate_mean,
        "baseline_mean_pairwise_similarity": base_mean,
        "delta": delta,
        "similarity_limit": similarity_limit,
        "delta_limit": delta_limit,
        "identical_pair_count": int(candidate.get("identical_pair_count") or 0),
    }


# 兼容旧函数名。
format_san_trigger_lines = format_hazard_trigger_lines
