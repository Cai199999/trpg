"""StoryGeneratorService 切片：故事图构建。

从 story_generator_service.py 抽离关键节点图、线索/事实挂载与结局构建方法，
常量表随方法迁入并由原服务按需回引，保持唯一真源。
"""

from __future__ import annotations

from typing import Any

from app.domain.story_truth import build_gm_truth
from app.domain.ruleset_profiles import profile_for_ruleset
from app.domain.story_triggers import set_story_triggers

_CLUE_TEXT_TEMPLATES: dict[str, str] = {
    "physical": "在「{title}」的积尘和划痕之间，你找到一件实物：{detail}。",
    "observation": "你留意到「{title}」有一处细节与别处不同：{detail}。",
    "document": "在「{title}」找到的书面材料里夹着一条凭据：{detail}。",
    "testimony": "在「{title}」的追问里，有人低声说出证词：{detail}。",
}


_CASE_EVIDENCE_PIECES: tuple[str, ...] = (
    "沾着泥水的衣物碎片",
    "被撕去一角的纸页",
    "不该出现在这里的旧钥匙",
    "被反复描改的日期与签名",
    "半枚沾灰的鞋印",
    "一枚刻着记号的小铜片",
)


class StoryGraphBuilderMixin:
    def _build_graph(
        self,
        *,
        ruleset_id: str,
        node_budget: int,
        element_label: str,
        mechanic_label: str,
        style_label: str,
        element_id: str = "",
        case_facts: dict[str, Any] | None = None,
        character: dict[str, Any] | None = None,
        party: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """按时长预算构建“入口 + 若干单点/双线步骤 + 终局”的剧情图。

        双线步骤提供两条入口关键词不同的支线，并在下一步汇合；
        单点步骤作为中段汇合。单局只会经过每条双线中的一条。
        """
        # 1) 规划中间步骤：优先双线，剩余 1 个名额放单点汇合。
        middle = max(1, node_budget - 2)
        step_shapes: list[int] = []
        remaining = middle
        # 较长故事（定义节点数 >= 9）最多保留两组双线分支；其余用单点
        # 推进，避免“总节点数看似很多、单局路径却只有 6 个节点”的缩水。
        branch_groups = 0
        while remaining >= 2:
            if node_budget >= 9 and branch_groups >= 2:
                step_shapes.append(1)
                remaining -= 1
                continue
            step_shapes.append(2)
            remaining -= 2
            branch_groups += 1
        if remaining == 1:
            step_shapes.append(1)

        entry_id = "kn_01"
        specs: list[dict[str, Any]] = [
            {
                "id": entry_id,
                "title": f"引子：{element_label}",
                "zone": "start",
                "zone_name": "入口",
                # 引子解决后移动到第一个现场，揭示第一个隐藏区域。
                "move_zone": "clue",
                "skill_index": 0,
                "guidance": "先确认入口处留下的第一处痕迹。",
                "clue_detail": "入口处留下的痕迹被人刻意保留下来，指向下一个必须追查的现场",
                "pressure": "normal",
            }
        ]
        skill_index = 1
        step_nodes: list[list[str]] = []
        last_step_index = len(step_shapes)
        for step_index, width in enumerate(step_shapes, start=1):
            is_last = step_index == last_step_index
            if width == 2:
                for branch in range(2):
                    suffix = "a" if branch == 0 else "b"
                    node_id = f"kn_{step_index + 1:02d}{suffix}"
                    if branch == 0:
                        title = f"追查线：{mechanic_label}"
                        keywords = [
                            "调查",
                            "现场",
                            "线索",
                            "追踪",
                            "检查",
                            "查看",
                            "搜索",
                        ]
                        zone = "clue" if step_index == 1 else f"stage_{step_index + 1}"
                        zone_name = (
                            "现场" if step_index == 1 else f"第 {step_index + 1} 处"
                        )
                        guidance = (
                            f"追查线已逼近「{title}」的核心，再往前就没有退路了。"
                            if is_last and step_index > 1
                            else "沿着追查线确认这片现场留下的去向。"
                        )
                    else:
                        title = "人物线：知情者"
                        keywords = [
                            "问",
                            "打听",
                            "交谈",
                            "询问",
                            "知情",
                            "人物",
                            "对话",
                        ]
                        zone = (
                            "social" if step_index == 1 else f"stage_{step_index + 1}"
                        )
                        zone_name = (
                            "知情者所在"
                            if step_index == 1
                            else f"第 {step_index + 1} 处"
                        )
                        guidance = (
                            f"人物线已把「{title}」的真相推到面前，再往前就没有退路了。"
                            if is_last and step_index > 1
                            else "向知情者打听隐情，确认对方在回避什么。"
                        )
                    # 30 分钟只有一组双线，它本身就是终局前的最后一步，
                    # 仍保留“现场/知情者”区域，供地图揭示与行动关键词分流。
                    if is_last and step_index > 1:
                        title = (
                            f"深处：{element_label}的追查线"
                            if branch == 0
                            else f"深处：{element_label}的人物线"
                        )
                        zone = "deep"
                        zone_name = "深处"
                    spec: dict[str, Any] = {
                        "id": node_id,
                        "title": title,
                        "zone": zone,
                        "zone_name": zone_name,
                        "skill_index": skill_index,
                        "keywords": keywords,
                        "guidance": guidance,
                        "clue_detail": (
                            f"追查线在{zone_name}留下了与{mechanic_label}有关的新鲜痕迹，"
                            "这与入口处的痕迹属于同一来源"
                            if branch == 0
                            else "知情者在追问中说漏了事件的一角，"
                            "证词与其他现场的痕迹互相印证"
                        ),
                    }
                    # 节奏：终局前最后一步收紧；人物线允许更长的关系互动。
                    if is_last:
                        spec["pressure"] = "high"
                    elif step_index == 1 and branch == 1:
                        spec["pressure"] = "low"
                    else:
                        spec["pressure"] = "normal"
                    if step_index == 1 and branch == 1:
                        spec["flags_by_outcome"] = {
                            "success": ["route_ally"],
                            "critical_success": ["route_ally", "trusted_ally"],
                            "failure": ["route_ally_cost"],
                            "critical_failure": ["route_ally_cost"],
                        }
                    specs.append(spec)
                    skill_index += 1
                step_nodes.append(
                    [f"kn_{step_index + 1:02d}a", f"kn_{step_index + 1:02d}b"]
                )
            else:
                node_id = f"kn_{step_index + 1:02d}"
                zone = (
                    "clue"
                    if step_index == 1
                    else ("deep" if is_last else f"stage_{step_index + 1}")
                )
                zone_name = (
                    "现场"
                    if step_index == 1
                    else ("深处" if is_last else f"第 {step_index + 1} 处")
                )
                specs.append(
                    {
                        "id": node_id,
                        "title": f"汇合：{element_label}的阴影",
                        "zone": zone,
                        "zone_name": zone_name,
                        "skill_index": skill_index,
                        "guidance": "两条线索在这里汇合，事件的轮廓开始清晰。",
                        "clue_detail": f"两条线在{zone_name}汇合，留下的痕迹都指向同一处源头",
                        "pressure": "high" if is_last else "normal",
                    }
                )
                skill_index += 1
                step_nodes.append([node_id])

        finale_id = f"kn_{len(step_shapes) + 2:02d}"
        specs.append(
            {
                "id": finale_id,
                "title": f"终局：{element_label}的抉择",
                "zone": "final",
                "zone_name": "终局",
                "skill_index": skill_index,
                "guidance": "你必须决定如何结束这一切：封印、摧毁，还是离开。",
                "clue_detail": "终局现场就是源头的入口，所有线索在此闭合",
                "pressure": "high",
            }
        )

        # 把结构化案件事实挂到每个节点，驱动必需事实/线索/世界书/NPC 知识。
        case_facts = dict(case_facts or {})
        self._attach_case_facts(
            specs,
            case_facts,
            finale_id=finale_id,
            element_label=element_label,
            mechanic_label=mechanic_label,
        )
        gm_truth = build_gm_truth(
            case_facts,
            element_label=element_label,
            mechanic_label=mechanic_label,
        )

        # 2) 连线：每组节点指向下一组所有节点；下组为双线时附带关键词与默认回退。
        spec_by_id = {spec["id"]: spec for spec in specs}
        groups: list[list[str]] = [[entry_id], *step_nodes, [finale_id]]
        for group_index, group in enumerate(groups[:-1]):
            next_group = groups[group_index + 1]
            for node_id in group:
                node = spec_by_id[node_id]
                links: list[dict[str, Any]] = []
                for target_id in next_group:
                    target = spec_by_id[target_id]
                    link: dict[str, Any] = {
                        "to": target_id,
                        "kind": "clue",
                        "bridge": f"线索把你推向{target['title']}",
                        "condition": f"{node_id}_resolved",
                    }
                    if target.get("keywords"):
                        link["keywords"] = target["keywords"]
                    # 双线分支：主目标在关键词均未命中时作为默认回退边，
                    # 直接复用同一条 link，避免生成重复边。
                    if len(next_group) > 1 and target_id == next_group[0]:
                        link["fallback"] = True
                    links.append(link)
                node["links"] = links

        # 3) 线索与关键节点。
        clues = []
        primary_npc = "informant"
        key_item_name = "现场的物证"
        for index, spec in enumerate(specs):
            fact = spec.get("case_fact") or {}
            source_group = self._clue_source_group(
                spec, index=index, total=len(specs), finale_id=finale_id
            )
            detail = str(
                spec.get("clue_detail") or spec["guidance"]
            ).rstrip("。！？!? ")
            template = _CLUE_TEXT_TEMPLATES.get(
                source_group, _CLUE_TEXT_TEMPLATES["observation"]
            )
            why = str(fact.get("why") or "").strip()
            critical_detail = f"{detail}；" + (
                f"{why}。" if why else f"这一点可以与其他来源的线索互相印证。"
            )
            clue_id = f"clue_{spec['id'][3:]}"
            metadata = self._clue_source_metadata(
                source_group=source_group,
                spec=spec,
                case_facts=case_facts,
                fact=fact,
                primary_npc=primary_npc,
                key_item_name=key_item_name,
                is_entry=index == 0,
            )
            clues.append(
                {
                    "id": clue_id,
                    "text": template.format(
                        title=spec["title"],
                        element=element_label,
                        detail=detail,
                    ),
                    "critical_detail": critical_detail,
                    "node_id": spec["id"],
                    "tier": "core",
                    "source_group": source_group,
                    "truth_status": "true",
                    "clue_role": (
                        "corroborating" if index % 2 == 1 else "direct"
                    ),
                    **metadata,
                }
            )
        conclusions = []
        if len(clues) >= 3:
            source_ids = [clue["id"] for clue in clues]
            for clue in clues:
                if clue["id"] in source_ids:
                    clue["conclusion_ids"] = ["concl_generated_source"]
            conclusions.append(
                {
                    "id": "concl_generated_source",
                    "text": (
                        f"你确认了：{case_facts.get('time_anchor','最近几个夜晚')}，"
                        f"{case_facts.get('subject','失踪者')}在"
                        f"{case_facts.get('place','主要现场')}失踪并非意外；"
                        f"{case_facts.get('cause','现场痕迹被人为整理过')}，"
                        f"起因是{case_facts.get('motive','有人隐瞒了真相')}。"
                    ),
                    "core": True,
                    "min_evidence": 2,
                    "independent_groups": 2,
                    "evidence_pool": source_ids,
                    # 独立证据组：运行时形成结论必须跨越至少 2 组来源。
                    "evidence_groups": self._evidence_groups_for_clues(
                        clues, source_ids
                    ),
                    "unlocks": {"flags": ["knows_generated_source"]},
                    "hint": (
                        f"还缺一条能独立印证"
                        f"「{case_facts.get('place','主要现场')}」现场的证据。"
                    ),
                    "truth_ref": "gm_generated_truth",
                }
            )
        if len(clues) >= 6:
            accomplice_ids = [
                clue["id"] for clue in clues[3:6]
            ]
            for clue in clues:
                if clue["id"] in accomplice_ids:
                    clue["conclusion_ids"] = ["concl_generated_accomplice"]
            conclusions.append(
                {
                    "id": "concl_generated_accomplice",
                    "text": (
                        f"你确认了有人协助掩盖{case_facts.get('subject','失踪者')}"
                        f"失踪的真相：{case_facts.get('cause','现场痕迹被人为整理过')}。"
                    ),
                    "core": True,
                    "min_evidence": 2,
                    "independent_groups": 2,
                    "evidence_pool": accomplice_ids,
                    "evidence_groups": self._evidence_groups_for_clues(
                        clues, accomplice_ids
                    ),
                    "unlocks": {"flags": ["knows_generated_accomplice"]},
                    "hint": "你还缺一个能独立指向协助者的来源。",
                    "truth_ref": "gm_generated_truth",
                }
            )

        # 误导线索：放在终局前一个节点，由沉默的见证人转述的流言/半真说法；
        # 不进入真结局证据池，只作为可被核心证据反证的红鲱鱼。
        red_spec = specs[-2] if len(specs) >= 3 else specs[-1]
        red_piece = _CASE_EVIDENCE_PIECES[
            (len(specs) + 1) % len(_CASE_EVIDENCE_PIECES)
        ]
        red_id = "clue_red_herring"
        red_subject = str(case_facts.get("subject") or "失踪者")
        red_place = str(case_facts.get("place") or "主要现场")
        red_clue = {
            "id": red_id,
            "text": (
                f"在「{red_spec['title']}」附近流传着一种说法："
                f"{red_subject}在{red_place}的失踪只是一场意外，"
                f"与{red_piece}有关，而不是有人刻意为之。"
            ),
            "critical_detail": (
                f"这种说法刻意把{red_subject}的失踪解释为意外，"
                f"却解释不了{red_place}现场被整理过的痕迹。"
            ),
            "node_id": red_spec["id"],
            "tier": "reward",
            "source_group": "testimony",
            "source_npc": "witness",
            "source_note": (
                "来自沉默的见证人转述的流言；需要先与见证人成功交涉，"
                "并留意其说法与现场证据的矛盾。"
            ),
            "reveal_terms": list(
                dict.fromkeys(
                    term
                    for term in (red_piece, red_subject, red_place)
                    if term
                )
            )[:3],
            "trigger_keywords": [
                "传闻",
                "流言",
                "传闻说法",
                "见证人",
                "假线索",
                "误导",
            ],
            "truth_status": "misleading",
            "clue_role": "red_herring",
            "contradicts": ["concl_generated_source"],
            "disproof_clue_ids": [clue["id"] for clue in clues[:2]],
            "conclusion_ids": ["concl_generated_red_herring"],
        }
        clues.append(red_clue)
        conclusions.append(
            {
                "id": "concl_generated_red_herring",
                "text": (
                    f"你记录了一个传闻：{red_subject}在{red_place}的失踪被解释为意外；"
                    "但这条说法与现场核心证据并不一致，需要另行反证。"
                ),
                "core": False,
                "red_herring": True,
                "min_evidence": 1,
                "independent_groups": 1,
                "evidence_pool": [red_id],
                "evidence_groups": self._evidence_groups_for_clues(
                    clues, [red_id]
                ),
                "unlocks": {},
                "hint": "这条传闻还不能解释现场痕迹，需要找核心证据反驳。",
                "truth_ref": "gm_generated_truth",
            }
        )
        key_nodes = []
        for spec in specs:
            node_skill, threshold = self._node_skill(
                ruleset_id, min(spec["skill_index"], 4)
            )
            capability_options = [{"skill": node_skill, "gte": threshold}]
            for alt_skill, alt_threshold in profile_for_ruleset(
                ruleset_id
            ).general_investigation_skills:
                if any(item.get("skill") == alt_skill for item in capability_options):
                    continue
                capability_options.append(
                    {"skill": alt_skill, "gte": alt_threshold}
                )
            key_nodes.append(
                {
                    "id": spec["id"],
                    "title": spec["title"],
                    "scene_id": spec["zone"],
                    "recommended_capabilities": [
                        {"any_of": capability_options}
                    ],
                    "required_facts": [
                        spec.get("case_statement") or spec["guidance"]
                    ],
                    "links": spec.get("links", []),
                    "flags_by_outcome": spec.get("flags_by_outcome", {}),
                    "failure_effects": self._failure_effects(
                        ruleset_id, spec["id"] == finale_id
                    ),
                    # 剧情道具与可消耗品：让每局自然出现能拿、能用的物件，
                    # 而不是只靠模型临场发挥。关键道具绑定本节点线索。
                    "key_items": self._node_key_items(
                        spec, clue_id=f"clue_{spec['id'][3:]}"
                    ),
                    "session_items": self._node_session_items(
                        ruleset_id, spec, is_finale=spec["id"] == finale_id
                    ),
                    # 多拍场景：终局/高压节点 3 拍，其余 2 拍，避免一检定结束一幕。
                    "beats_required": (
                        3
                        if spec["id"] == finale_id
                        or spec.get("pressure") == "high"
                        else 2
                    ),
                    "pressure": spec.get("pressure", "normal"),
                    "guidance": {
                        "story": spec["guidance"],
                        "standard": (
                            str(spec.get("case_statement") or spec.get("clue_detail") or spec["guidance"]).rstrip(
                                "。！？!? "
                            )
                            + "。"
                        ),
                        "hardcore": "失败会带来资源或剧情代价。",
                    },
                    "scene_card": {
                        "narrative_direction": spec["guidance"],
                        "scene_setting": spec.get("zone", ""),
                        "key_points": [
                            str(spec.get("title") or ""),
                            str(spec["guidance"]),
                        ],
                        "tone": style_label,
                        "character_state_keyframe": {
                            "pressure": spec.get("pressure", "normal"),
                            "beats_required": (
                                3
                                if spec["id"] == finale_id
                                or spec.get("pressure") == "high"
                                else 2
                            ),
                        },
                    },
                }
            )

        # 4) 结局：单局路径越长，真相结局需要的线索越多。
        playthrough_length = 2 + len(step_shapes)
        truth_clues = max(2, playthrough_length - 1)
        # 终局显式选择：选择决定路线，检定成败作为代价记录；
        # guaranteed 失败结局保留为无显式选择/自动收束时的保底。
        endings = [
            {
                "id": "ending_true",
                "title": "揭开并封印源头",
                "choice": "seal",
                "choice_label": "直面源头，揭开并封印它",
                "choice_narrative": (
                    f"你们带着足够的线索直面{element_label}的源头，"
                    "决定在此把它封印。"
                ),
                # 真结局同时要求证据数量与形成真相结论：由 gm_truth 驱动的
                # 结论旗标确认调查者确实拼出了真相，而不是只捡够线索数量。
                "condition": {
                    "all": [
                        f"clues>={truth_clues}",
                        "flag:knows_generated_source",
                    ]
                },
                "truth_ref": "gm_generated_truth",
                "theme_axis": "truth",
                "value_tradeoff": "用公开真相换取安全，但必须承担知道真相的代价。",
                "choice_requirements": {
                    "truth_flag": "knows_generated_source",
                    "min_clues": truth_clues,
                    "evidence_groups": 2,
                },
                "keywords": ["真相", "源头", "封印", "揭开", "解决", "彻底"],
                "summary": "你揭开并封印了这起事件的源头。",
                "epilogue": f"{style_label}的余韵还在，但故事真正结束了。",
            },
            {
                "id": "ending_bond",
                "title": "先救出重要之人",
                "choice": "rescue",
                "choice_label": "先救出被卷入的人，再回头处理源头",
                "choice_narrative": (
                    f"你把被卷进{element_label}事件的人带到安全处，"
                    "然后再回头面对留下的东西。"
                ),
                "condition": {
                    "all": [
                        "flag:hook_person_endangered",
                        "flag:hook_rescued:important_person",
                    ]
                },
                "theme_axis": "bond",
                "value_tradeoff": "先保护具体的人，再回头处理更大的真相。",
                "choice_requirements": {
                    "hook_events": ["hook_generated_person"],
                    "flags": ["hook_rescued:important_person"],
                },
                "keywords": ["先救", "救出", "带她", "带他", "保护", "带离"],
                "summary": "你先把被卷入事件的人带离，再回头处理留下的东西。",
                "epilogue": "那个人活了下来；有些代价，你们都没有再提。",
            },
            {
                "id": "ending_ally",
                "title": "与知情者并肩",
                "choice": "ally",
                "choice_label": "与知情者并肩，一起控制局面",
                "choice_narrative": (
                    f"你选择信任知情者，与对方一起控制住{element_label}的蔓延。"
                ),
                "condition": {
                    "any": [
                        "flag:route_ally",
                        "trust:informant>=2",
                        "trust:witness>=2",
                        "flag:npc_ally:informant",
                    ]
                },
                "theme_axis": "alliance",
                "value_tradeoff": "选择信任知情者，用合作换取控制局面的力量。",
                "choice_requirements": {
                    "npc_relations": ["informant", "witness"],
                    "min_trust": 2,
                },
                "keywords": ["一起", "合作", "帮手", "并肩", "知情者", "见证人"],
                "summary": "在知情者的帮助下，你控制住了局面。",
                "epilogue": "你们一起走出阴影，但都清楚代价还在。",
            },
            {
                "id": "ending_escape",
                "title": "离开，把事件留在身后",
                "choice": "leave",
                "choice_label": "离开这里，把这件事留在身后",
                "choice_narrative": (
                    f"你决定不再深入，带着已有的见闻离开{element_label}的现场。"
                ),
                "condition": None,
                "theme_axis": "self_preservation",
                "value_tradeoff": "保住自己与队伍，但把未解决的真相留在身后。",
                "choice_requirements": {"no_truth_required": True},
                "keywords": ["逃", "离开", "撤退", "撤", "放弃", "退出"],
                "summary": "你选择离开，把这起事件留在身后。",
                "epilogue": "你活了下来，但有些夜晚仍会听见它的声音。",
            },
            {
                "id": "ending_cost",
                "title": "暂时稳住局面",
                "choice": "hold",
                "choice_label": "不再深入，按现有线索稳住局面",
                "choice_narrative": (
                    f"你没有继续追到根源，只把{element_label}的蔓延暂时挡在门外。"
                ),
                "condition": None,
                "default": True,
                "theme_axis": "containment",
                "value_tradeoff": "接受不完整的答案，先把危害挡在门外。",
                "choice_requirements": {"accept_partial_truth": True},
                "keywords": ["稳住", "按兵不动", "暂时", "自己的选择"],
                "summary": "你做出了自己的选择，局面暂时稳住了。",
                "epilogue": "你知道这件事还没有真正结束。",
            },
            {
                "id": "ending_doom",
                "title": "源头吞没一切",
                "theme_axis": "failure",
                "value_tradeoff": "代价压过选择，局面被更大的力量吞没。",
                "condition": "outcome:critical_failure",
                "summary": "你的尝试彻底失败，这里被吞没了。",
                "epilogue": "没有人知道最后一刻发生了什么。",
            },
            {
                "id": "ending_failure",
                "title": "没能解决事件",
                "theme_axis": "failure",
                "value_tradeoff": "未能形成有效选择，只能带着未完成的线索离场。",
                "condition": "outcome:failure",
                "guaranteed": True,
                "summary": "你没能解决这起事件，代价留了下来。",
                "epilogue": "你带着未完成的线索离开了这里。",
            },
        ]

        # 5) 地图区域：入口、现场/人物、各中间站点、深处与终局。
        zones: list[dict[str, Any]] = [
            {
                "id": "start",
                "name": "入口",
                "kind": "town",
                "visible": True,
                "detail": f"{element_label}故事的入口，线索从这里开始。",
            }
        ]
        seen_zones = {"start"}
        for spec in specs[1:]:
            zone = spec["zone"]
            if zone in seen_zones:
                continue
            seen_zones.add(zone)
            zones.append(
                {
                    "id": zone,
                    "name": spec["zone_name"],
                    "kind": "event",
                    "visible": False,
                    "detail": f"与{element_label}或{mechanic_label}有关的地点。",
                }
            )

        step_groups = [
            [spec["id"] for spec in specs if spec["id"].startswith(f"kn_{index:02d}")]
            for index in range(2, 1 + len(step_shapes))
        ]
        first_group = step_groups[0] if step_groups else [specs[0]["id"]]
        last_group = step_groups[-1] if step_groups else [specs[0]["id"]]
        hook_events = []
        if len(specs) >= 3:
            hook_events = [
                {
                    "id": "hook_generated_person",
                    "node_id": first_group[0],
                    "node_ids": first_group,
                    "field": "important_person",
                    "text": f"你在现场看见与「{{value}}」有关的痕迹，对方似乎也在这里。",
                    "flags": ["hook_person_endangered"],
                    "san_loss": "1",
                    "npc_id": "informant",
                    "npc_trust_delta": 1,
                    "trust_text": [
                        {
                            "min_trust": 2,
                            "text": (
                                "知情者看见你盯着那处痕迹，沉默了一会儿，"
                                "主动说出了与「{value}」有关的一个名字。"
                            ),
                        }
                    ],
                    "followup": {
                        "after_world_minutes": 3,
                        "text": (
                            "你听见「{value}」的声音从背后传来；"
                            "回头时，那里只有你自己的脚印。"
                        ),
                        "san_loss": "1d2",
                        "flags": ["hook_person_in_danger"],
                    },
                },
                {
                    "id": "hook_generated_item",
                    "node_id": last_group[0],
                    "node_ids": last_group,
                    "field": "precious_item",
                    "text": f"你发现「{{value}}」被动过，留下了一个不该出现的缺口。",
                    "flags": ["hook_item_at_risk"],
                },
                {
                    "id": "hook_generated_place",
                    "node_id": specs[-1]["id"],
                    "node_ids": [specs[-1]["id"]],
                    "field": "meaningful_place",
                    "text": f"终局所在的「{{value}}」与{element_label}的源头重合了。",
                    "flags": ["hook_place_claimed"],
                },
            ]
        worldbook = [
            {
                "id": "wb_generated_source",
                "keywords": [
                    str(case_facts.get("subject") or element_label),
                    str(case_facts.get("place") or element_label),
                    element_label,
                ],
                "text": (
                    f"{case_facts.get('time_anchor','最近几个夜晚')}，"
                    f"{case_facts.get('subject','失踪者')}在"
                    f"{case_facts.get('place','主要现场')}附近失踪；"
                    f"现场痕迹与「{case_facts.get('item','现场遗留物')}」的异常"
                    f"互相印证：{case_facts.get('cause','现场痕迹被人为整理过')}，"
                    f"起因是{case_facts.get('motive','有人隐瞒了真相')}。"
                ),
            },
            {
                "id": "wb_generated_mechanic",
                "keywords": [mechanic_label],
                "text": (
                    f"围绕{case_facts.get('place','主要现场')}的{mechanic_label}"
                    f"需要把现场时间线与「{case_facts.get('subject','失踪者')}」"
                    "相关人员的行踪对照，才能确认每一次痕迹出现的先后因果。"
                ),
            },
        ]
        san_triggers = []
        if profile_for_ruleset(ruleset_id).story_requires_san_triggers:
            san_subject = str(case_facts.get("subject") or "失踪者")
            san_place = str(case_facts.get("place") or "主要现场")
            san_item = str(case_facts.get("item") or "现场遗留物")
            san_cause = str(case_facts.get("cause") or "现场痕迹被人为整理过")
            san_motive = str(case_facts.get("motive") or "有人刻意隐瞒真相")
            san_mechanism = (
                f"{san_subject}在{san_place}失踪的核心异常与「{san_cause}」相关，"
                f"背后动因是「{san_motive}」"
            )
            san_triggers = [
                {
                    "id": f"san_{spec['id']}",
                    "node_id": spec["id"],
                    "beat": 2,
                    "trigger": (
                        f"在「{spec['title']}」直面与{san_subject}在{san_place}"
                        f"失踪相关的核心异常（{mechanic_label}）：{san_cause}"
                    ),
                    "check_kind": profile_for_ruleset(ruleset_id).story_trigger_check_kind,
                    "success_loss": 0,
                    "failure_loss": 1,
                    "failure_effect": (
                        f"理智检定失败后出现短期恐惧或强迫行为：反复回避与「{san_item}」"
                        "相关的线索，后续调查行动承受压力，需要核验后才能稳定。"
                    ),
                    "recovery_condition": (
                        "离开异常源并在安全场景与同伴核对证据、完成安抚后恢复；"
                        "否则持续影响后续调查行动与判断。"
                    ),
                    "mechanism_ref": san_mechanism,
                    "linked_clues": [],
                    "linked_conclusions": [],
                    "ending_refs": [],
                }
                for spec in specs
            ]
        graph = {
            "nodes": specs,
            "case_facts": case_facts,
            "gm_truth": gm_truth,
            "key_nodes": key_nodes,
            "clues": clues,
            "conclusions": conclusions,
            "hook_events": hook_events,
            "worldbook": worldbook,
            "endings": endings,
            "zones": zones,
            "playthrough_length": playthrough_length,
        }
        return set_story_triggers(graph, san_triggers)

