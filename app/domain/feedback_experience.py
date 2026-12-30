"""玩家/Agent 负反馈 → 叙事经验候选卡规则数据。

这里是结构化反馈到脱敏经验卡的规则表，而不是对故事内容的语义改写：
- 玩家反馈只使用显式的 1–5 星维度评分（低于阈值才触发），不读取评论原文；
- Agent 反馈只使用已校验的差评原因标签（rating=down），不做自由文本分类；
- 规则按维度/原因码可扩展，输出统一为经验卡字典，身份指纹由经验服务计算；
- 经验卡只生成 candidate，高频后自动 validated，真正 active 仍需归因回归。
"""

from __future__ import annotations

from typing import Any, Iterable

# 玩家赛后反馈维度 → 脱敏经验卡模板。
PLAYER_FEEDBACK_EXPERIENCE_RULES: dict[str, dict[str, str]] = {
    "overall": {
        "dimension": "narrative_craft",
        "pattern_key": "feedback.player.overall_low",
        "pattern": "玩家整体体验评分偏低",
        "principle": "整体体验需要因果连贯、节奏有效、玩家行动有可感知后果",
        "constraint_text": "生成与审查时确保核心冲突清楚、每回合有可感知推进与后果，避免空转、重复与无意义信息堆砌",
        "check_hint": "结合低分反馈所在房间的对局快照，复核重复/空转回合与推进率",
    },
    "coherence": {
        "dimension": "content_fidelity",
        "pattern_key": "feedback.player.coherence_low",
        "pattern": "玩家反馈故事连贯性或事实一致性不足",
        "principle": "前后事实、人物动机、线索与时间线必须因果一致",
        "constraint_text": "生成后校验核心事实、时间线与人物行为一致；出现矛盾或信息更新时必须在正文中交代原因",
        "check_hint": "抽查线索、NPC 证词与结局引用是否互相矛盾或缺少因果桥接",
    },
    "pacing": {
        "dimension": "pacing_playtest",
        "pattern_key": "feedback.player.pacing_imbalanced",
        "pattern": "玩家反馈对局节奏失衡（过快或过慢）",
        "principle": "回合推进节奏应与目标时长匹配，避免过早收束或长期停滞",
        "constraint_text": "按目标时长分配调查、验证与收束回合；每个回合提供新信息、压力变化或明确选择，避免连续空转",
        "check_hint": "比较目标时长、实际回合数与节点推进分布，定位节奏过快或停滞段",
    },
    "npc_consistency": {
        "dimension": "npc_specificity",
        "pattern_key": "feedback.player.npc_inconsistent",
        "pattern": "玩家反馈 NPC 言行前后不一致",
        "principle": "NPC 的口吻、知识边界、动机与隐瞒内容需要保持稳定",
        "constraint_text": "生成 NPC 档案时固定口吻、知道/不知道、隐瞒内容与信任条件，后续回合不得越过知识边界或改变口吻",
        "check_hint": "对照 NPC 档案逐回合检查口吻、知识边界与信任条件变化",
    },
    "agency": {
        "dimension": "narrative_craft",
        "pattern_key": "feedback.player.agency_low",
        "pattern": "玩家反馈行动缺少能动性或后果",
        "principle": "玩家行动必须产生可见后果或改变后续路径",
        "constraint_text": "每个玩家行动都要在叙事、状态、线索或关系上给出可验证后果，避免固定剧本忽略玩家选择",
        "check_hint": "检查行动回合是否返回状态/线索/关系变化，而非只复述场景",
    },
    "fairness": {
        "dimension": "clue_diversity",
        "pattern_key": "feedback.player.fairness_low",
        "pattern": "玩家反馈线索获取或检定判定不公平",
        "principle": "线索与检定结果应可预期、可验证且不依赖隐藏规则",
        "constraint_text": "线索来源、难度与检定条件在叙事中有前置提示；失败时给出明确代价与替代获取路径，不凭空封锁关键线索",
        "check_hint": "核对关键线索的提示、检定条件与失败后的替代路径是否可被玩家发现",
    },
    "atmosphere": {
        "dimension": "narrative_craft",
        "pattern_key": "feedback.player.atmosphere_low",
        "pattern": "玩家反馈场景氛围不足",
        "principle": "氛围描写应绑定核心机制、异常现象与调查选择，避免通用环境模板",
        "constraint_text": "用与核心机制绑定的感官细节、异常现象和人物反应营造氛围，避免堆砌通用天气/光线模板句",
        "check_hint": "抽查开场、节点与结局的氛围句是否服务核心机制且非模板复用",
    },
    "replay": {
        "dimension": "pacing_playtest",
        "pattern_key": "feedback.player.replay_low",
        "pattern": "玩家反馈重玩价值不足",
        "principle": "关键选择应导向不同风险、代价或结局路径",
        "constraint_text": "设计差异化的玩家选择后果与多结局路径，让不同调查顺序或价值选择产生可区分的结果",
        "check_hint": "比较不同结局与选择分支的风险/代价差异，检查是否单线唯一解",
    },
    "helpful": {
        "dimension": "narrative_craft",
        "pattern_key": "feedback.player.helpful_low",
        "pattern": "玩家反馈提示或辅助内容帮助有限",
        "principle": "提示与辅助内容应直接服务当前调查目标且不泄露真相",
        "constraint_text": "提示指向可执行的下一步与线索关系，控制信息量并避免泛泛而谈或泄露隐藏真相",
        "check_hint": "校验提示是否能映射到当前节点可执行动作且未泄露 GM 真相",
    },
}

# Agent 单条输出差评原因标签 → 脱敏经验卡模板。
AGENT_FEEDBACK_REASON_EXPERIENCE_RULES: dict[str, dict[str, str]] = {
    "off_character": {
        "dimension": "npc_specificity",
        "pattern_key": "feedback.agent.off_character",
        "pattern": "Agent 输出出现角色跳戏",
        "principle": "角色/NPC 的口吻、动机与知识边界必须保持稳定",
        "constraint_text": "生成与主持角色对话时保持既定口吻、身份认知与知识边界，不替角色说出其不知道的信息",
        "check_hint": "对照角色/NPC 档案检查差评消息是否越界或口吻漂移",
    },
    "repetitive": {
        "dimension": "style_originality",
        "pattern_key": "feedback.agent.repetitive",
        "pattern": "Agent 输出重复或模板化",
        "principle": "叙事与提示避免复读同类句式、信息或结构",
        "constraint_text": "同一场景/节点内避免重复句式与信息复述，每次输出引入新的可验证信息、压力或选择",
        "check_hint": "检查连续回合的最长公共子串与重复信息点",
    },
    "over_explaining": {
        "dimension": "style_originality",
        "pattern_key": "feedback.agent.over_explaining",
        "pattern": "Agent 输出解释腔过重",
        "principle": "叙事与提示应服务当下场景，避免长篇解释规则或动机",
        "constraint_text": "用可感知的场景细节、行动后果和简短线索呈现信息，避免解释腔与规则复述",
        "check_hint": "统计单回合解释性长句比例与规则术语密度",
    },
    "factual_error": {
        "dimension": "content_fidelity",
        "pattern_key": "feedback.agent.factual_error",
        "pattern": "Agent 输出出现事实或时间线错误",
        "principle": "输出必须与已确立事实、线索、时间线和角色知识一致",
        "constraint_text": "生成前注入世界事实与时间线；生成后核对关键事实、线索归属与时间顺序，冲突不得进入正文",
        "check_hint": "将差评消息与状态快照、线索表和时间线逐项比对",
    },
    "pacing_too_fast": {
        "dimension": "pacing_playtest",
        "pattern_key": "feedback.agent.pacing_too_fast",
        "pattern": "Agent 输出推进节奏过快",
        "principle": "节奏应与目标时长和调查/验证过程匹配，避免过早收束",
        "constraint_text": "在核心异常、关键线索与终局选择之间保留足够调查和验证回合，避免单回合跨过多阶段",
        "check_hint": "对比目标时长、回合数与节点推进速度",
    },
    "pacing_too_slow": {
        "dimension": "pacing_playtest",
        "pattern_key": "feedback.agent.pacing_too_slow",
        "pattern": "Agent 输出推进节奏过慢或停滞",
        "principle": "每个回合都应带来新信息、压力变化或明确选择",
        "constraint_text": "避免无新信息的重复描写；每回合至少推进线索、关系、资源或时间压力之一",
        "check_hint": "定位连续无状态/线索变化的空转回合",
    },
    "npc_inconsistent": {
        "dimension": "npc_specificity",
        "pattern_key": "feedback.agent.npc_inconsistent",
        "pattern": "Agent 输出的 NPC 表现前后不一致",
        "principle": "NPC 知识、隐瞒、信任条件与口吻需要跨回合稳定",
        "constraint_text": "维护 NPC 知识/隐瞒/信任状态，跨回合保持口吻与动机一致；信息变化必须有触发事件",
        "check_hint": "核对 NPC 跨回合的证词、口吻与信任变化记录",
    },
    "ai_overreach": {
        "dimension": "narrative_craft",
        "pattern_key": "feedback.agent.ai_overreach",
        "pattern": "Agent 输出越权替代玩家或主持人作决定",
        "principle": "Agent 只能补全自身职责内的内容，不得替玩家行动或泄露主持人秘密",
        "constraint_text": "输出只描述当前角色/GM 职责内的内容，保留玩家选择权，不替玩家宣布行动或结果",
        "check_hint": "检查输出是否包含玩家未声明的行动、检定结果或内部真相",
    },
}


def _card(spec: dict[str, str]) -> dict[str, Any]:
    return {
        "dimension": spec["dimension"],
        "pattern_key": spec["pattern_key"],
        "pattern": spec["pattern"],
        "principle": spec["principle"],
        "constraint_text": spec["constraint_text"],
        "check_hint": spec["check_hint"],
    }


def player_feedback_candidate_cards(
    dimension: str, score: int, *, low_score_max: int = 2
) -> list[dict[str, Any]]:
    """低分玩家反馈转候选卡；仅使用维度评分，不读取评论原文。"""
    if int(score) > int(low_score_max):
        return []
    spec = PLAYER_FEEDBACK_EXPERIENCE_RULES.get(str(dimension or ""))
    return [_card(spec)] if spec else []


def agent_feedback_candidate_cards(
    reason_tags: Iterable[str] | None,
) -> list[dict[str, Any]]:
    """差评原因标签转候选卡；未映射的标签忽略，保留扩展入口。"""
    cards: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in reason_tags or []:
        code = str(raw or "").strip()
        if not code or code in seen:
            continue
        spec = AGENT_FEEDBACK_REASON_EXPERIENCE_RULES.get(code)
        if not spec:
            continue
        seen.add(code)
        cards.append(_card(spec))
    return cards
