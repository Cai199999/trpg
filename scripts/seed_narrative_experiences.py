#!/usr/bin/env python3
"""沉淀并激活一组合成式故事质量经验（脱敏、无具体故事专名/意象）。

用法：
  DATABASE_URL=mysql+pymysql://user:pass@127.0.0.1:3306/trpg_test \
    .venv/bin/python scripts/seed_narrative_experiences.py [--candidate-only]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.acceptance_db import configure_mysql_env

configure_mysql_env()

# 全部为跨故事结构约束：不包含具体人名、地点、机构、物件、事故或固定意象。
CURATED_EXPERIENCES: list[dict[str, str]] = [
    {
        "dimension": "content_fidelity",
        "pattern_key": "title_core_mechanism_must_payoff",
        "pattern": "标题或标签暗示的核心机制在正文中只作装饰，没有成为真相与选择的因果核心",
        "principle": "标题、标签、开场、GM 真相、线索、理智触发与结局必须围绕同一核心机制展开",
        "constraint_text": "标题或标签暗示的核心机制必须在开场、GM 真相、至少两条线索、一次理智触发和至少两个结局中承担因果作用，不得只作环境提及",
        "check_hint": "去除标题自引用后，检查核心机制锚点是否出现在真相、线索、理智触发与结局",
    },
    {
        "dimension": "content_fidelity",
        "pattern_key": "gm_truth_concrete_chain",
        "pattern": "GM 真相停留在抽象泛称，缺少可推理的动机、机制、去向与证据链",
        "principle": "GM 真相必须具体可验证，能支撑线索推理与终局选择",
        "constraint_text": "GM 真相必须明确写出主要人物的动机、核心机制的运作规则、受影响对象的去向或身份真伪，以及至少两类可交叉印证的证据",
        "check_hint": "检查真相是否同时回答动机、机制、去向/身份、证据四个问题",
    },
    {
        "dimension": "content_fidelity",
        "pattern_key": "final_preserve_draft_core",
        "pattern": "正式定稿覆盖草稿核心设定，退化为与标题无关的题材通用模板",
        "principle": "定稿应继承草稿已经确立的核心机制、人物关系与因果骨架",
        "constraint_text": "正式生成必须继承草稿的核心设定与因果方向；补全节点和线索时不得用通用题材模板替换已确立的核心机制",
        "check_hint": "比较 draft 与 final 的核心机制、主要冲突和结局方向是否一致",
    },
    {
        "dimension": "clue_diversity",
        "pattern_key": "clue_independent_source_info_check",
        "pattern": "多条线索共享同一事实骨架、时间状语或长句式，只是替换物品或来源标签",
        "principle": "每条线索应提供独立来源、独有信息与独立验证方式",
        "constraint_text": "每条线索必须同时具备独立来源、至少两个独有信息点与玩家可执行的验证方式；禁止三条以上线索复用同一事实骨架或长句模板",
        "check_hint": "比较线索之间最长公共子串与字面相似度，并逐条检查来源/信息/验证字段",
    },
    {
        "dimension": "clue_diversity",
        "pattern_key": "cross_check_and_red_herring_rebuttal",
        "pattern": "线索之间只有重复陈述，没有交叉印证或可执行的误导反证路径",
        "principle": "证据链通过交叉印证与反证形成，而不是靠重复信息堆叠",
        "constraint_text": "至少两条线索需要互相矛盾或必须交叉印证；每条误导线索必须绑定可由玩家独立获得的反证线索、验证动作与获得路径",
        "check_hint": "检查误导线索是否有对应反证线索，以及真结论是否引用多个独立证据组",
    },
    {
        "dimension": "clue_diversity",
        "pattern_key": "clue_multiple_paths_not_path_locked",
        "pattern": "关键线索只绑定单一人情线或单节点路径，玩家跳过支线后信息永久缺失",
        "principle": "关键信息应有冗余获取路径，避免单线失败导致推理断链",
        "constraint_text": "关键线索不能只依赖单一人情线或单节点；必须存在第二条可发现路径或替代证据，跳线时仍能通过其他来源获得核心信息",
        "check_hint": "沿不同节点路径检查关键结论所需事实是否都可持续获得",
    },
    {
        "dimension": "npc_specificity",
        "pattern_key": "npc_profile_six_dimensions",
        "pattern": "核心 NPC 只有功能标签与一句身份说明，缺少可扮演信息",
        "principle": "核心 NPC 需要姓名、身份、动机、隐瞒内容、信任条件与稳定口吻",
        "constraint_text": "重要 NPC 档案必须包含姓名或稳定称谓、身份、动机、隐瞒内容、信任条件与口吻；正文证词必须与档案一致",
        "check_hint": "逐一检查核心 NPC 的六个档案维度及正文证词一致性",
    },
    {
        "dimension": "npc_specificity",
        "pattern_key": "world_actors_know_hide_offer",
        "pattern": "世界行动者或一次性线索提供者未写入人物档案，信息边界不可追踪",
        "principle": "每个能提供信息或阻碍调查的行动者都应具备知道、隐瞒与提供线索的边界",
        "constraint_text": "反派、协助者、旁观者等世界行动者各自写明知道什么、隐瞒什么、在什么条件下提供什么线索；提供线索的一次性角色也必须进入可追踪档案",
        "check_hint": "检查所有提供线索或阻挠调查的角色是否都有知识/隐瞒/条件三项",
    },
    {
        "dimension": "san_endings",
        "pattern_key": "san_trigger_bound_to_core_mechanism",
        "pattern": "理智检定触发随机或只与通用氛围有关，失败只扣数值没有叙事后果",
        "principle": "SAN 应绑定故事核心异常机制，失败必须改变角色的行动与叙事",
        "constraint_text": "SAN 触发必须绑定故事核心机制或异常现象；失败后写出短期疯狂、恐惧症、强迫行为或感官失真等具体症状，并影响后续行动或检定成本",
        "check_hint": "检查 SAN 触发理由是否来自核心机制，以及失败回合/后续是否出现具体症状",
    },
    {
        "dimension": "san_endings",
        "pattern_key": "ending_value_tradeoff_specific",
        "pattern": "结局只按通用价值标签排列，未绑定核心机制、具体选择与代价",
        "principle": "结局应体现真相、救人、自保、牺牲、失败等不同价值选择并说明代价",
        "constraint_text": "每个结局必须写明玩家的具体选择、核心机制后果与付出的代价；至少两个结局体现相反价值取向，禁止只替换标题或套用通用收尾句",
        "check_hint": "检查结局是否各有独立选择、机制后果与价值取向，而非通用文案",
    },
    {
        "dimension": "pacing_playtest",
        "pattern_key": "opening_and_turn_no_duplicate_phenomena",
        "pattern": "首回合重复开场已完成的动作，核心异常缺少可验证现象",
        "principle": "开场应停在新的决策点，核心异常需要通过可验证现象反复进入对局",
        "constraint_text": "开场应结束在可回应的新决策点，首回合不得重复开场已发生的进入动作；核心异常在全篇至少出现两次可由玩家观察、验证或反证的现象",
        "check_hint": "比较开场与首回合行动重叠度，并统计核心异常的可验证现象次数",
    },
    {
        "dimension": "pacing_playtest",
        "pattern_key": "companion_actions_consequential_pacing",
        "pattern": "同伴行动只汇总成笼统结果，且单局过早汇合、前后段重复汇总",
        "principle": "同伴行动应产生独立线索或信任变化，节奏需留出调查与反证空间",
        "constraint_text": "同伴行动必须分别转化为独立线索、信任变化或额外成本；安全时长建议 6–8 回合，正式汇合前不得提前使用全员汇总式推进，汇合节点必须给出新增整合产出",
        "check_hint": "检查每个同伴行动是否产生独立后果，并核对回合数与节点推进节奏",
    },
    {
        "dimension": "content_fidelity",
        "pattern_key": "global_fact_consistency_ledger",
        "pattern": "时间尺度、设备/媒介类型、内容容量、地点位置与信任条件在不同章节出现互斥设定",
        "principle": "跨章节事实需要单一设定源，同一事实在所有引用处保持一致",
        "constraint_text": "为故事建立全局事实清单（时间尺度、设备/媒介、内容容量、地点位置、人物信任条件），正文各章节引用同一版本；修改任一项时同步更新全部引用",
        "check_hint": "抽查梗概、开场、节点、线索、世界书与真相中的时间/设备/容量/地点/信任条件是否一致",
    },
    {
        "dimension": "npc_specificity",
        "pattern_key": "npc_roster_includes_all_key_actors",
        "pattern": "主要反派或核心行动者只出现在世界书/真相，未进入人物（NPC）章节",
        "principle": "人物章节应是全部核心行动者的可扮演档案入口",
        "constraint_text": "人物（NPC）章节必须列出所有核心 NPC 与主要反派，不能只在世界书或 GM 真相中出现；每名核心角色都补齐身份、动机、隐瞒、信任条件、口吻与可提供线索",
        "check_hint": "核对人物章节名单是否覆盖所有提供线索、阻挠调查或推动冲突的核心行动者",
    },
    {
        "dimension": "style_originality",
        "pattern_key": "key_fact_exposition_once",
        "pattern": "同一关键事实在多章节被逐字重复讲完，形成模板化长句",
        "principle": "关键信息完整说明一次，其他章节只做指代或推进新增信息",
        "constraint_text": "同一关键事实只在最合适的章节完整说明一次，其他章节用短指代或补充新信息，禁止跨章节逐字复述同一长句",
        "check_hint": "统计跨章节重复长句，并检查同一事实是否被多次完整复述",
    },
    {
        "dimension": "style_originality",
        "pattern_key": "structure_reference_no_imagery_copy",
        "pattern": "不同故事跨章节复用同一模板长句、固定起句或高频意象",
        "principle": "参考样本只提供结构节奏参照，具体表达必须服务当下故事",
        "constraint_text": "参考样本仅用于校准转折密度、线索数量与揭示节奏；禁止复用具体短语、固定起句和高频模板意象，每次改写给表达绑定当前场景独有的事实",
        "check_hint": "统计跨章节 8 字以上重复片段，并检查是否出现固定模板化表达",
    },
]


def seed(*, activate: bool = True) -> dict:
    from app.application.narrative_experience_service import NarrativeExperienceService
    from app.application.narrative_platform import NarrativeQualityPlatformService

    platform = NarrativeQualityPlatformService()
    rows = []
    for item in CURATED_EXPERIENCES:
        created = platform.create_experience(
            dimension=item["dimension"],
            pattern_key=item["pattern_key"],
            pattern=item["pattern"],
            principle=item["principle"],
            constraint_text=item["constraint_text"],
            check_hint=item["check_hint"],
            status="candidate",
            source="curated_priority_v1",
        )
        experience_id = int(created["experience_id"])
        status = str(created.get("status") or "candidate")
        if activate:
            if status == "candidate":
                updated = platform.update_experience_status(
                    experience_id,
                    "validated",
                    note="结构化质量经验沉淀：经人工确认进入验证态",
                )
                status = updated["status"]
            if status == "validated":
                updated = platform.update_experience_status(
                    experience_id,
                    "active",
                    note="结构约束验证通过：进入生成/审查提示词",
                )
                status = updated["status"]
        rows.append(
            {
                "experience_id": experience_id,
                "pattern_key": item["pattern_key"],
                "dimension": item["dimension"],
                "status": status,
                "created": bool(created.get("created")),
            }
        )
    context = NarrativeExperienceService().generation_context()
    return {
        "seeded": len(rows),
        "items": rows,
        "active_context_count": context.get("count"),
        "active_context_fingerprint": context.get("fingerprint"),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="沉淀并激活脱敏叙事质量经验")
    parser.add_argument("--candidate-only", action="store_true")
    args = parser.parse_args(argv)
    result = seed(activate=not args.candidate_only)
    print(f"[seed] seeded={result['seeded']} active={result['active_context_count']} fingerprint={result['active_context_fingerprint']}")
    for item in result["items"]:
        print(
            f"[seed] #{item['experience_id']} {item['dimension']} {item['pattern_key']} -> {item['status']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
