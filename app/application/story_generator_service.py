"""标签驱动故事生成：没有官方预设时，用元素/风格/机制标签生成 3 节点短局。

生成结果是标准 run sheet，后续可被 StoryService 实例化、被 Agent 用作锚点。
"""

from __future__ import annotations

import copy
import json
import random
import re
import secrets
import time
from typing import Any

import httpx

from app.application.story_pipeline_service import (
    StageCache,
    StoryPipelineService,
    build_stage_cache,
)
from app.application.story_stage_llm_service import StoryStageLLM
from app.domain.narrative_signals import default_narrative_signals
from app.domain.play_mode import (
    normalize_play_mode,
    story_generation_guidance,
)
from app.domain.story_blueprint import (
    create_story_blueprint,
    project_blueprint_to_run_sheet,
)
from app.domain.story_triggers import get_story_triggers, set_story_triggers
from app.domain.ruleset_profiles import (
    profile_for_ruleset,
    story_check_action_for,
)
from app.domain.story_inputs import (
    ADVENTURE_LLM_PROMPT_MAX_CHARS,
    ADVENTURE_PREMISE_MAX_CHARS,
    clip_adventure,
)
from app.application.story_review_service import review_and_revise_story
from app.domain.story_depth import ensure_story_depth
from app.domain.story_planning import ensure_story_planning
from app.domain.story_truth import build_gm_truth, validate_clues_against_gm_truth
from app.application.title_agent_service import TITLE_PLACEHOLDER
from app.application.llm_usage_service import record_llm_usage
from app.config import settings
from app.domain.mode_labels import master_label_for_ruleset
from app.domain.tags import TAG_LOOKUP, tag_labels, tags_by_category
from app.infrastructure.llm.base import reasoning_effort_param
from app.application.story_graph_builder_mixin import (
    StoryGraphBuilderMixin,
    _CASE_EVIDENCE_PIECES,
)

_TITLE_PLACES = {
    "cosmic_horror": ["雾港", "黑水镇", "旧钟楼", "沉没的教堂", "月蚀湾"],
    "mystery": ["旧宅", "雨夜车站", "档案馆", "无灯旅馆"],
    "occult": ["灰石修道院", "无名祭坛", "旧图书馆"],
    "cult": ["海边村落", "地下礼拜堂", "封闭社区"],
    "asylum": ["白墙疗养院", "旧病栋", "封闭病房"],
    "ancient_relic": ["荒原遗址", "沉船", "古墓"],
    "dreamlands": ["梦中的城", "没有出口的走廊", "倒悬的花园"],
    "1920s": ["爵士酒馆", "旧报社", "码头仓库"],
    "sea": ["孤岛", "潮汐洞窟", "废弃灯塔"],
    "snow": ["雪原哨站", "封山旅馆", "冰湖"],
    "castle": ["山间古堡", "旧宅邸", "家族墓室"],
    "dungeon": ["地下遗迹", "废弃矿坑", "石砌回廊"],
    "fantasy": ["灰石村", "边境驿站", "古老森林"],
    "default": [
        "雾中的小镇",
        "旧车站",
        "边缘地带",
        "盐碱滩",
        "空港旅馆",
        "废弃剧院",
        "山腰疗养院",
        "北岸防波堤",
        "旧矿区",
        "无名渡口",
        "断电的街区",
        "深处的研究站",
    ],
}

_TITLE_THINGS = {
    "investigation": ["证词", "档案", "最后一封信", "线索"],
    "combat": ["断刃", "余烬", "战场"],
    "puzzle": ["机关", "密码", "钥匙"],
    "social": ["宴会", "密谈", "请柬"],
    "stealth": ["夜行", "脚印", "暗门"],
    "survival": ["补给", "避难所", "余粮"],
    "chase": ["足迹", "末班车", "追捕"],
    "horror": ["尖叫", "低语", "阴影"],
    "madness": ["幻听", "噩梦", "镜中人"],
    "resource": ["凭据", "库存", "欠条"],
    "default": [
        "记录",
        "回声",
        "秘密",
        "名单",
        "灯塔",
        "最后一班船",
        "未接来电",
        "旧照片",
        "失踪者",
        "地下室",
        "潮汐表",
        "无名信",
    ],
}

_TITLE_ADJECTIVES = {
    "dark": ["无声", "潮湿", "破碎", "失落"],
    "light": ["明亮", "轻快", "温暖"],
    "epic": ["最后的", "远方的", "失落的"],
    "fast": ["急促的", "短暂的"],
    "slow": ["漫长的", "缓慢的"],
    "character_driven": ["未寄出的", "私人的"],
    "sandbox": ["无名的", "多岔路的"],
    "default": [
        "未完成的",
        "沉默的",
        "雨夜的",
        "无人认领的",
        "没有回音的",
        "被遗忘的",
        "凌晨的",
        "潮湿的",
    ],
}

# 序号式标题（第X个梦/第X声钟/第X夜）不像真实跑团模组的常见命名。
_SEQUENCE_TITLE_RE = re.compile(r"第\s*[0-9一二三四五六七八九十百]+\s*[个声夜次天封场季回]")

_TITLE_TEMPLATES = (
    "{place}的{thing}",
    "关于{thing}的{adj}传闻",
    "{adj}{place}",
    "在{place}醒来",
    "最后一封{thing}",
    "{thing}之后",
    "没有人记得的{thing}",
    "{place}，{thing}之前",
    "写给{thing}的{adj}信",
    "{adj}的{thing}",
    "{place}没有{thing}",
    "当{thing}再次响起",
)

# 每个规则通用可接受的调查能力：生成节点除了主技能外，还接受这些
# 调查相关技能，避免玩家用同一类合理调查行动却因节点只认单一技能而卡关。
# 这是规则适配数据，不是流程分支。

# 线索正文按来源组生成不同句式，避免所有线索共用同一模板句。
_CLUE_CRITICAL_TEMPLATES: dict[str, str] = {
    "physical": "{detail}；实物边缘的磨损与现场痕迹吻合，说明它被留在这里并不久。",
    "observation": "{detail}；这些细节与入口处的发现互为补充，并非偶然。",
    "document": "{detail}；凭据上的记号与现场实景可以相互印证，缺了哪一处都拼不完整。",
    "testimony": "{detail}；证词里的犹豫与现场痕迹吻合，说明对方隐瞒了关键的一环。",
}

# 结构化案件事实数据表：按题材标签给出具体时间锚点、动机与因果，
# 让线索/结论/世界书/NPC 知识从“抽象源头”落到可推理的事实上。
_CASE_TIME_ANCHORS: dict[str, str] = {
    "urban_legend": "最近七个夜晚的同一时段",
    "mystery": "最近三次案发前后的半小时内",
    "castle": "暴雨封路后的第一个夜晚",
    "train": "末班列车熄灯后的半小时内",
    "snow": "暴风雪封路后的第一夜",
    "ocean": "潮水涨满前的半小时内",
    "cosmic_horror": "午夜前后的同一时刻",
    "occult": "最近一次仪式前后的夜里",
    "asylum": "最近三轮查房之间",
    "ancient_relic": "遗物被重新取出后的第三天夜里",
    "1920s": "最近三个雨夜的午夜前后",
    "default": "最近几个夜晚的同一时段",
}
_CASE_MOTIVES: dict[str, str] = {
    "urban_legend": "有人借都市传闻转移视线，掩盖一桩真实的人口失踪",
    "mystery": "有人为掩盖旧案中的错误判断而继续制造失踪",
    "castle": "家族中有人为保住继承秘密而把知情者带走",
    "train": "车上有人冒用他人身份，并带走可能识破自己的人",
    "snow": "被困者中有人为独占补给而隐瞒真相",
    "ocean": "有人利用潮汐和孤岛地形隐藏见不得光的交易",
    "cosmic_horror": "有人相信完成仪式才能阻止更大的灾祸",
    "occult": "有人按禁忌记载收集见证者以完成仪式",
    "asylum": "院内有人篡改病历以掩盖一次失控事故",
    "ancient_relic": "有人想把遗物重新交回给它原本的守护者",
    "default": "有人刻意隐瞒与失踪直接相关的秘密",
}
_CASE_CAUSES: dict[str, str] = {
    "urban_legend": "失踪者先被诱导到封闭地点，再从那里被转移走",
    "mystery": "失踪者都在同一处旧案现场出现过，随后被人约走",
    "castle": "失踪者被带入旧宅深处，随后有人清理了沿途痕迹",
    "train": "失踪者被带进停驶列车的行李车厢，随后门窗被从外锁死",
    "snow": "失踪者被引到补给仓附近，脚印随后被人为扫乱",
    "ocean": "失踪者被带入潮线以下的暗道，潮水掩盖了进出痕迹",
    "cosmic_horror": "失踪者被带到同一处仪式现场，留下被刻意整理的痕迹",
    "occult": "失踪者被逐一带到仪式地点，现场只留下经过筛选的证物",
    "asylum": "失踪者被转进封闭病栋，记录随后被改写",
    "ancient_relic": "失踪者被遗物引到同一处密室，随后从侧门离开",
    "default": "失踪者先被引到封闭地点，随后被转移，现场痕迹被人为整理过",
}
_CASE_ANTAGONISTS: dict[str, str] = {
    "urban_legend": "借传闻散布假消息的知情者",
    "mystery": "旧案经办人中的隐瞒者",
    "castle": "掌管旧宅钥匙的家族代理人",
    "train": "冒用身份的包厢乘客",
    "snow": "掌握补给仓钥匙的被困者",
    "ocean": "熟悉潮汐暗道的联络人",
    "cosmic_horror": "主持秘密仪式的召集人",
    "occult": "按禁忌记载行事的守护者",
    "asylum": "改写病历的值班医师",
    "ancient_relic": "负责转移遗物的守物人",
    "default": "幕后主使",
}
_ENTRY_KEY_ITEM_NAME = "现场的物证"
_ENTRY_KEY_ITEM_OWNER = "调查者"



def should_use_layered_story(
    duration_min: int | float | None,
    *,
    user_choice: bool | None = None,
    llm_call: Any = None,
) -> bool:
    """P2 默认策略：分层 LLM 仅用于长故事或用户显式选择。

    - 默认 30 分钟短局继续确定性 fallback；
    - 长故事（默认 >=45 分钟）在全局开关开启且真实模型可用时走分层 LLM；
    - 房间级 `user_choice=True/False` 显式覆盖；显式 llm_call 仅供内部/测试调用。
    """
    if llm_call is not None:
        return True
    if not (
        settings.story_pipeline_llm_enabled
        and settings.llm_provider != "mock"
        and settings.deepseek_api_key
    ):
        return False
    if user_choice is True:
        return True
    if user_choice is False:
        return False
    if bool(settings.story_pipeline_llm_short_story_override):
        return True
    try:
        minutes = int(duration_min or 30)
    except (TypeError, ValueError):
        minutes = 30
    return minutes >= int(settings.story_pipeline_llm_min_duration_min or 45)


class StoryGeneratorService(StoryGraphBuilderMixin):
    def generate(
        self,
        *,
        ruleset_id: str,
        ruleset_version: str,
        character_schema_version: str,
        tags: list[str],
        difficulty: str,
        duration_min: int,
        title: str | None = None,
        adventure: str = "",
        character: dict[str, Any] | None = None,
        party: list[dict[str, Any]] | None = None,
        story_brief: dict[str, Any] | None = None,
        seed: int | None = None,
        play_mode: str = "roleplay",
    ) -> dict[str, Any]:
        seed = seed if seed is not None else secrets.randbelow(1_000_000)
        normalized_mode = normalize_play_mode(play_mode)
        # 调查模式剥离具体玩家角色：不把角色背景/钩子写进故事主线。
        if normalized_mode == "investigation":
            character = None
            party = None
        selected = [tag for tag in tags if tag in TAG_LOOKUP]
        defaults = profile_for_ruleset(ruleset_id).story_default_tags
        elements = tags_by_category(selected, "element") or [TAG_LOOKUP[defaults[0]]]
        styles = tags_by_category(selected, "style") or [TAG_LOOKUP[defaults[1]]]
        mechanics = tags_by_category(selected, "mechanic") or [TAG_LOOKUP[defaults[2]]]
        element_label = elements[0]["label"]
        style_label = styles[0]["label"]
        mechanic_label = mechanics[0]["label"]
        element_prompt = elements[0].get("prompt", element_label)
        mechanic_prompt = mechanics[0].get("prompt", mechanic_label)

        # 故事生成 Agent 不再负责起标题；标题由用户输入或独立的标题 Agent 负责。
        story_title = str(title or TITLE_PLACEHOLDER)
        # 多人房间的 party 注入策略：
        # - 第一玩家完整卡保留为 character（兼容单人流程与案件锚点主来源）；
        # - party 传入所有玩家的当前角色卡，共同决定案件事实、钩子群与
        #   premise/世界书；不是“只取第一玩家，忽略其他人”。
        party_sheets = self._normalize_party(character, party)
        primary = dict(party_sheets[0]) if party_sheets else {}
        character = primary or character
        character_name = ""
        character_background = ""
        if character:
            character_name = str(character.get("name", "") or "")
            background = character.get("background")
            if isinstance(background, dict):
                character_background = str(
                    background.get("personal_description")
                    or background.get("ideology")
                    or ""
                )
            elif isinstance(background, str):
                character_background = background
            character_background = character_background or str(
                character.get("story", "") or ""
            )

        # 角色背景钩子：让重要之人/地点/物品进入故事，而不是只当车卡装饰。
        hook_parts = []
        for key, label in (
            ("important_person", "重要之人"),
            ("meaningful_place", "意义深长之地"),
            ("precious_item", "珍贵之物"),
            ("key_connections", "关键连接"),
        ):
            value = str((character or {}).get(key) or "").strip()
            if value:
                hook_parts.append(f"{label}：{value[:80]}")
        character_hooks = "；".join(hook_parts)
        party_summary = self._party_summary(party_sheets)
        case_facts = self._case_facts(
            element_id=str(elements[0].get("id") or ""),
            element_label=element_label,
            mechanic_label=mechanic_label,
            title=story_title,
            character=character,
            party=party_sheets,
        )
        premise = (
            f"一场{element_label}风格的故事：{element_prompt}。"
            f"核心玩法围绕{mechanic_label}展开（{mechanic_prompt}），"
            f"整体基调{style_label}。"
        )
        adventure_text = clip_adventure(
            adventure, limit=ADVENTURE_PREMISE_MAX_CHARS
        )
        if adventure_text:
            # 玩家文字优先于标签：先写入冒险设想，再补充标签方向。
            premise = (
                f"玩家的冒险设想：{adventure_text}。"
                f"在此前提下，{premise}"
            )
        if character_name:
            premise += f" 本局故事与角色「{character_name}」的过去有关。"
        if character_background:
            premise += f" 角色背景：{character_background[:120]}"
        if character_hooks:
            premise += f" 角色剧情钩子：{character_hooks}"
        extra_members = party_summary[1:]
        if extra_members:
            # 多玩家房间：其余玩家角色以摘要进入 premise，确保所有角色
            # 都在开局前被注入，而不是只使用第一玩家的完整卡。
            other_parts = []
            for member in extra_members[:5]:
                parts = [str(member.get("name") or "一名调查者")]
                if member.get("background"):
                    parts.append(f"背景：{str(member['background'])[:80]}")
                hook_text = str(member.get("hooks_text") or "").strip()
                if hook_text:
                    parts.append(hook_text[:160])
                other_parts.append("（" + "；".join(parts) + "）")
            premise += " 同行调查者：" + "、".join(other_parts) + "。"
        master_label = master_label_for_ruleset(ruleset_id)
        if isinstance(story_brief, dict):
            synopsis = str(story_brief.get("synopsis") or "").strip()
            notes = [
                str(note).strip()
                for note in story_brief.get("notes") or []
                if str(note).strip()
            ]
            if synopsis:
                premise += f" {master_label} 确认方向：{synopsis[:160]}"
            if notes:
                premise += f" {master_label} 修改意见：{'；'.join(notes[-3:])[:160]}"
        opening = (
            f"{premise} 你站在故事的入口，周围的一切都在暗示这里发生过什么。"
            "你下一步做什么？"
        )

        # 按时长构建剧情图：30 分钟 3-5、45 分钟 10-12、60 分钟 12-15 个节点。
        graph = self._build_graph(
            ruleset_id=ruleset_id,
            node_budget=self._node_budget(duration_min, seed),
            element_label=element_label,
            mechanic_label=mechanic_label,
            style_label=style_label,
            element_id=str(elements[0].get("id") or ""),
            case_facts=case_facts,
            character=character,
            party=party_sheets,
        )
        node_specs = graph["nodes"]
        case_facts = graph.get("case_facts") or case_facts
        key_nodes = graph["key_nodes"]
        clues = graph["clues"]
        conclusions = graph.get("conclusions") or []
        hook_events = graph.get("hook_events") or []
        worldbook = list(graph.get("worldbook") or [])
        hook_worldbook_texts = {
            "important_person": "与「{value}」有关的线索会牵动角色动机，并成为推进事件的代价。",
            "meaningful_place": "「{value}」会在调查后段被卷入，成为终局前的关键地点。",
            "precious_item": "「{value}」的缺口或异常会成为线索，提醒角色它并不安全。",
        }
        seen_hooks: dict[str, set[str]] = {
            "important_person": set(),
            "meaningful_place": set(),
            "precious_item": set(),
        }
        for sheet_index, member_sheet in enumerate(party_sheets or [character or {}]):
            for key in ("important_person", "meaningful_place", "precious_item"):
                text_value = str((member_sheet or {}).get(key) or "").strip()
                if not text_value or text_value in seen_hooks[key]:
                    continue
                seen_hooks[key].add(text_value)
                entry_id = (
                    f"wb_generated_{key}"
                    if len(seen_hooks[key]) == 1 and sheet_index == 0
                    else f"wb_generated_{key}_{sheet_index + 1}_{len(seen_hooks[key])}"
                )
                worldbook.append(
                    {
                        "id": entry_id,
                        "keywords": [text_value],
                        "text": hook_worldbook_texts[key].format(value=text_value),
                    }
                )
        gm_truth = str(graph.get("gm_truth") or "").strip() or build_gm_truth(
            case_facts,
            element_label=element_label,
            mechanic_label=mechanic_label,
        )
        san_triggers = get_story_triggers(graph)
        endings = graph["endings"]
        character_requirements = self._character_requirements(ruleset_id, node_specs)
        scene = {
            "id": f"generated_{seed:06d}",
            "name": f"{element_label}的故事",
            "map_mode": "zone",
            "zones": graph["zones"],
            "tokens": [
                {
                    "id": "player",
                    "name": "你",
                    "position": "start",
                    "visible": True,
                }
            ],
        }

        if profile_for_ruleset(ruleset_id).story_grid_map:
            # 网格地图占位（由规则集档案声明）；后续接入 FVTT 风格格式导入。
            scene["map_mode"] = "grid"
            scene["grid"] = {"width": 12, "height": 9, "cell_ft": 5}
            for token in scene.get("tokens", []):
                token["x"] = 2
                token["y"] = 7

        mock_script = self._mock_script(
            ruleset_id,
            node_specs,
            opening,
            element_label,
            mechanic_label,
            style_label,
        )
        story = {
            "schema_version": "1.0",
            "id": f"generated_{seed:06d}",
            "title": story_title,
            "genre": element_label,
            "tone": style_label,
            "content_rating": "teen",
            "difficulty": difficulty,
            "ruleset": {
                "id": ruleset_id,
                "version": ruleset_version,
                "character_schema_version": character_schema_version,
            },
            "duration": {
                "target_min": duration_min,
                "hard_max_min": duration_min + 15,
                "acts": [
                    {"id": "act1", "budget_min": max(5, duration_min // 4)},
                    {"id": "act2", "budget_min": max(5, duration_min // 2)},
                    {"id": "act3", "budget_min": max(5, duration_min // 4)},
                ],
            },
            "players": {"min": 1, "recommended": 2, "max": 4},
            "premise": premise,
            "opening": opening,
            "npc_events": [
                {
                    "id": "informant_ally_help",
                    "npc_id": "informant",
                    "min_trust": 3,
                    "at_world_minutes": 15,
                    "text": "知情者在拐角等你，塞给你一张写着地址的纸条。",
                    "flags": ["informant_helped"],
                    "grant_item": {
                        "item_type": "session_item",
                        "target_container": "personal",
                        "name": "地址纸条",
                        "description": "知情者塞给你的纸条，上面写着一个地址。",
                        "uses": 1,
                    },
                    "reveal_zones": ["start"],
                }
            ],
            "npc_trust_policy": {
                "decay_after_world_minutes": 20,
                "decay_amount": 1,
                "repair_trust": 2,
                "decay_text": "「{npc}」对你的态度比之前冷淡了一些。",
                "betrayal": {
                    "on_abandon_hook": True,
                    "on_critical_failure": True,
                    "on_trust_zero": True,
                },
                "social_modifiers": {
                    "high_trust_at": 3,
                    "bonus_dice": 1,
                    "low_trust_at": 0,
                    "penalty_dice": 1,
                },
                "behaviors": [
                    {
                        "id": "ally",
                        "min_trust": 3,
                        "text": "「{npc}」开始主动替你留意四周。",
                        "flags": ["npc_ally"],
                    },
                    {
                        "id": "cold",
                        "max_trust": 0,
                        "text": "「{npc}」不再主动和你说话。",
                        "flags": ["npc_hostile"],
                    },
                ],
                "repair_actions": {
                    "apologize": {"trust_delta": 1, "requires_betrayed": True},
                    "compensate": {
                        "trust_delta": 2,
                        "requires_betrayed": True,
                        "consume_item": True,
                    },
                    "favor": {"trust_delta": 1},
                },
            },
            "npcs": self._generated_npcs(case_facts, character_name),
            "case_facts": case_facts,
            "gm_truth": gm_truth,
            "party_members": party_summary,
            "gm_truth_validation": validate_clues_against_gm_truth(
                {"gm_truth": gm_truth, "case_facts": case_facts, "clues": clues}
            ),
            "key_nodes": key_nodes,
            "clues": clues,
            "conclusions": conclusions,
            "hook_events": hook_events,
            "worldbook": worldbook,
            "hazard_triggers": san_triggers,
            "san_triggers": san_triggers,
            "narrative_signals": default_narrative_signals(
                element_label=element_label,
                mechanic_label=mechanic_label,
                duration_min=duration_min,
                case_facts=case_facts,
            ),
            # 世界独立推进：不依赖玩家行动的时间节点。
            "world_events": [
                {
                    "id": "we_1",
                    "at_min": max(5, duration_min // 3),
                    "text": f"天色进一步暗下去，{element_label}的迹象变得更明显。",
                },
                {
                    "id": "we_2",
                    "at_min": max(10, (duration_min * 2) // 3),
                    "text": f"你听见远处传来与{element_label}有关的动静，时间不多了。",
                },
                {
                    "id": "we_3",
                    "at_min": max(15, duration_min - 5),
                    "text": f"{element_label}的源头开始收拢，局势即将失控。",
                },
            ],
            "endings": endings,
            "character_requirements": character_requirements,
            "scene": scene,
            "mock_script": mock_script,
            "tags": selected,
            "tag_labels": tag_labels(selected),
        }
        ensure_story_depth(
            story,
            element_label=element_label,
            mechanic_label=mechanic_label,
            style_label=style_label,
            character=character,
        )
        ensure_story_planning(story)
        story = review_and_revise_story(story)
        from app.domain.story_graph import repair_story_quality_contract

        story = repair_story_quality_contract(story, ruleset_id=ruleset_id)
        return story

    def generate_draft(
        self,
        *,
        ruleset_id: str,
        ruleset_version: str,
        character_schema_version: str,
        tags: list[str],
        difficulty: str,
        duration_min: int,
        title: str | None = None,
        adventure: str = "",
        character: dict[str, Any] | None = None,
        party: list[dict[str, Any]] | None = None,
        seed: int | None = None,
        play_mode: str = "roleplay",
    ) -> dict[str, Any]:
        """生成故事 draft：只给方向、梗概与候选节拍，不含完整判定图。

        真实模型下用 `STORY_DRAFT_MODEL` 生成梗概；无模型/失败时回退到
        标签驱动的确定性 draft。
        """
        seed = seed if seed is not None else secrets.randbelow(1_000_000)
        normalized_mode = normalize_play_mode(play_mode)
        if normalized_mode == "investigation":
            character = None
            party = None
        full = self.generate(
            ruleset_id=ruleset_id,
            ruleset_version=ruleset_version,
            character_schema_version=character_schema_version,
            tags=tags,
            difficulty=difficulty,
            duration_min=duration_min,
            title=title,
            adventure=adventure,
            character=character,
            party=party,
            seed=seed,
            play_mode=normalized_mode,
        )
        draft = {
            "schema_version": full.get("schema_version", "1.0"),
            "id": full["id"],
            "title": full["title"],
            "genre": full.get("genre", ""),
            "tone": full.get("tone", ""),
            "content_rating": full.get("content_rating", "teen"),
            "difficulty": difficulty,
            "ruleset": full["ruleset"],
            "duration": full["duration"],
            "players": full["players"],
            "premise": full["premise"],
            "opening": full["opening"],
            "npcs": full.get("npcs", []),
            "tags": full.get("tags", []),
            "tag_labels": full.get("tag_labels", {}),
            "story_stage": "draft",
            "beats": [node["title"] for node in full.get("key_nodes", [])][:6],
            "narrative_signals": full.get("narrative_signals")
            or default_narrative_signals(duration_min=duration_min),
        }
        draft["draft_source"] = "deterministic"
        if normalized_mode == "roleplay":
            # 饰演模式：保留故事生成得到的角色资料，供准备阶段角色 Agent
            # 在玩家创建角色时读取并结合故事推荐角色。
            for key in ("protagonist_profile", "character_arcs"):
                value = full.get(key)
                if value:
                    draft[key] = copy.deepcopy(value)
        if settings.llm_provider != "mock" and settings.deepseek_api_key:
            try:
                polished = self._draft_with_llm(
                    ruleset_id=ruleset_id,
                    tags=draft["tags"],
                    duration_min=duration_min,
                    adventure=adventure,
                    base=draft,
                    party=self._party_summary(
                        self._normalize_party(character, party)
                    ),
                    play_mode=normalized_mode,
                )
                draft.update(
                    {
                        key: polished[key]
                        for key in ("premise", "opening", "beats")
                        if polished.get(key)
                    }
                )
                # 标题不由故事生成 Agent 产生：保留调用方传入的用户标题或占位标题。
                draft["title"] = str(title or TITLE_PLACEHOLDER)
                # 显式记录本次 draft 是否真正来自模型，避免验收把兜底误当模型结果。
                draft["draft_source"] = "llm"
                draft["draft_model"] = str(
                    settings.story_generation_model
                    or settings.story_draft_model
                    or settings.deepseek_model
                )
            except Exception as exc:  # noqa: BLE001 - 显式记录失败但不阻断建房
                draft["draft_source"] = "deterministic_fallback"
                draft["draft_error"] = str(exc)[:300]
        hook_text = (
            self._character_hook_text(character)
            if normalized_mode == "roleplay"
            else ""
        )
        if hook_text and hook_text not in str(draft.get("premise") or ""):
            draft["premise"] = f"{draft.get('premise') or ''} {hook_text}".strip()
        scene = full.get("scene") or {}
        zones = scene.get("zones") or [{"id": "start", "name": "入口"}]
        scene = {
            **scene,
            "zones": zones,
        }
        draft["scene"] = scene
        first_zone = zones[0].get("id", "start")
        draft["key_nodes"] = [
            {
                "id": "kn_draft",
                "title": "故事筹备",
                "scene_id": first_zone,
                "recommended_capabilities": [],
                "links": [],
                "guidance": {
                    "story": f"故事仍在筹备中，角色与 {master_label_for_ruleset(ruleset_id)} 确认后生成正式节点。",
                    "standard": f"等待 {master_label_for_ruleset(ruleset_id)} 确认与玩家角色。",
                    "hardcore": "尚未锁定。",
                },
            }
        ]
        draft["clues"] = []
        draft["endings"] = []
        draft["mock_script"] = {
            "stages": [
                {
                    "id": "start",
                    "when": {"mode": "start"},
                    "narration": draft["opening"],
                }
            ],
            "fallback": "故事仍在筹备中。",
        }
        return draft

    def generate_layered_story(
        self,
        *,
        llm_call: Any = None,
        model: str = "",
        instantiate: bool = False,
        blueprint_version: int = 1,
        force_layered: bool = False,
        use_stage_cache: bool | None = None,
        stage_cache: StageCache | None = None,
        quality_experience_context: dict[str, Any] | None = None,
        consistency_review: bool | None = None,
        consistency_llm_call: Any = None,
        **generate_kwargs: Any,
    ) -> dict[str, Any]:
        """分层生成正式故事：默认确定性投影，长局/显式选择时逐阶段调用模型。

        `quality_experience_context` 允许调用方显式提供/关闭经验约束上下文
        （回归长跑的无经验基线传空上下文），省略时读取当前 active 经验。
        """
        play_mode = normalize_play_mode(generate_kwargs.get("play_mode"))
        generate_kwargs = dict(generate_kwargs)
        generate_kwargs["play_mode"] = play_mode
        quality_experiment = generate_kwargs.pop("quality_experiment", None)
        if play_mode == "investigation":
            # 调查模式剥离具体玩家角色，故事与角色背景/钩子解耦。
            generate_kwargs["character"] = None
            generate_kwargs["party"] = None
        base = self.generate(**generate_kwargs)
        if instantiate:
            from app.application.story_service import StoryService

            base = StoryService().instantiate(base)
        base_blueprint = create_story_blueprint(
            base, source="generated", status="approved"
        )
        fallbacks = {
            stage: artifact["content"]
            for stage, artifact in (base_blueprint.get("stages") or {}).items()
        }
        use_llm = (
            llm_call is not None
            or force_layered
            or should_use_layered_story(generate_kwargs.get("duration_min"))
        )
        stage_llm: StoryStageLLM | None = None
        handlers = None
        if use_llm:
            stage_llm = StoryStageLLM(
                call_llm=llm_call,
                model=model
                or settings.story_generation_model
                or settings.story_pipeline_model
                or settings.story_draft_model
                or settings.deepseek_model,
            )
            handlers = stage_llm.handlers(fallbacks)
        active_cache = stage_cache
        if active_cache is None and use_llm:
            cache_enabled = (
                bool(settings.story_pipeline_cache_enabled)
                if use_stage_cache is None
                else bool(use_stage_cache)
            )
            # 注入测试 llm_call 时不默认落盘；如需验证缓存由测试显式传 stage_cache/use_stage_cache。
            if use_stage_cache is None and llm_call is not None:
                cache_enabled = False
            if cache_enabled:
                active_cache = build_stage_cache(
                    backend=str(settings.story_pipeline_cache_backend or "file"),
                    path=settings.story_pipeline_cache_path,
                    max_entries=int(settings.story_pipeline_cache_max_entries or 256),
                    redis_url=settings.story_pipeline_cache_redis_url,
                    redis_prefix=settings.story_pipeline_cache_redis_prefix,
                    ttl_seconds=int(settings.story_pipeline_cache_ttl_seconds or 86400),
                )
        pipeline = StoryPipelineService(
            max_attempts=int(settings.story_pipeline_max_attempts or 2),
            cache=active_cache,
        )
        party_summary = self._party_summary(
            self._normalize_party(
                generate_kwargs.get("character"),
                generate_kwargs.get("party"),
            )
        )
        # 缓存签名只保留角色公开摘要，剔除跨房间不稳定的 profile/member id。
        party_signature = [
            {
                key: value
                for key, value in item.items()
                if key not in {"profile_id", "member_id"}
            }
            for item in party_summary
            if isinstance(item, dict)
        ]
        quality_context = (
            quality_experience_context
            if isinstance(quality_experience_context, dict)
            else self._quality_experience_context()
        )
        if (
            isinstance(quality_experiment, dict)
            and quality_experiment.get("enabled")
            and str(quality_experiment.get("constraint") or "").strip()
        ):
            experiment_constraint = str(
                quality_experiment.get("constraint") or ""
            ).strip()
            base_prompt = str(quality_context.get("prompt") or "").strip()
            quality_context = {
                **quality_context,
                "prompt": (
                    f"{base_prompt}\n{experiment_constraint}".strip()
                ),
                "constraints": [
                    *(quality_context.get("constraints") or []),
                    {
                        "pattern": (
                            f"A/B 实验 {quality_experiment.get('experiment_id')} "
                            f"变体 {quality_experiment.get('variant')}"
                        ),
                        "principle": experiment_constraint,
                        "constraint_text": experiment_constraint,
                        "experiment_variant": quality_experiment.get("variant"),
                    },
                ],
                "experiment": quality_experiment,
            }
        blueprint = pipeline.run(
            run_sheet=base,
            source="generated",
            status="approved",
            version=int(blueprint_version or 1),
            handlers=handlers,
            request_extra={
                "adventure": str(generate_kwargs.get("adventure") or ""),
                "title": str(generate_kwargs.get("title") or ""),
                "quality_experiences": list(quality_context.get("constraints") or []),
                "quality_experience_prompt": str(quality_context.get("prompt") or ""),
                "quality_experience_fingerprint": str(
                    quality_context.get("fingerprint") or ""
                ),
                "play_mode": play_mode,
                "party": party_signature,
                "tags": list(generate_kwargs.get("tags") or []),
                "ruleset_id": str(generate_kwargs.get("ruleset_id") or ""),
                "difficulty": generate_kwargs.get("difficulty"),
                "story_brief": generate_kwargs.get("story_brief") or {},
                "available_tools": self._ruleset_tool_names(
                    str(generate_kwargs.get("ruleset_id") or ""),
                    str(generate_kwargs.get("ruleset_version") or ""),
                ),
                "duration_min": generate_kwargs.get("duration_min"),
                "model": model
                or settings.story_generation_model
                or settings.story_pipeline_model
                or settings.story_draft_model
                or settings.deepseek_model,
            },
        )
        if stage_llm is not None and isinstance(blueprint.get("pipeline_trace"), list):
            for entry in blueprint["pipeline_trace"]:
                stats = stage_llm.stage_stats.get(str(entry.get("stage") or ""))
                if stats:
                    entry["llm_fields"] = copy.deepcopy(stats)
        story = project_blueprint_to_run_sheet(blueprint)
        ensure_story_planning(story)
        story = review_and_revise_story(story)
        from app.domain.story_graph import repair_story_quality_contract

        story = repair_story_quality_contract(
            story,
            ruleset_id=str((story.get("ruleset") or {}).get("id") or ""),
        )
        consistency_enabled = (
            bool(consistency_review)
            if consistency_review is not None
            else bool(settings.story_consistency_llm_enabled)
        )
        if consistency_enabled:
            from app.application.story_consistency_service import (
                StoryConsistencyService,
            )

            story = StoryConsistencyService().revise(
                story,
                llm_call=consistency_llm_call,
                use_llm=True,
            )
            story = repair_story_quality_contract(
                story,
                ruleset_id=str((story.get("ruleset") or {}).get("id") or ""),
            )
        from app.domain.story_generation_gate import (
            StoryGenerationGateError,
            evaluate_story_generation_gate,
        )
        from app.domain.story_blueprint import sync_outline_content_from_run_sheet

        gate = evaluate_story_generation_gate(story)
        story["generation_gate"] = gate
        if (
            not gate["passed"]
            and use_llm
            and llm_call is None
            and settings.llm_provider != "mock"
        ):
            # 真实模型路径：占位模板/缺具体事实不静默产出，交由上层显式报错/重试。
            raise StoryGenerationGateError(gate)
        blueprint = sync_outline_content_from_run_sheet(blueprint, story)
        story["blueprint"] = blueprint
        return story

    @staticmethod
    def _ruleset_tool_names(ruleset_id: str, ruleset_version: str = "") -> list[str]:
        if not ruleset_id:
            return []
        try:
            from app.rulesets.factory import default_registry

            ruleset = default_registry().resolve(ruleset_id, ruleset_version or "0.1.0")
            return [str(spec.name) for spec in ruleset.tool_specs()]
        except Exception:
            return []

    @staticmethod
    def _character_hook_text(character: dict[str, Any] | None) -> str:
        if not character:
            return ""
        parts = []
        for key, label in (
            ("important_person", "重要之人"),
            ("meaningful_place", "意义深长之地"),
            ("precious_item", "珍贵之物"),
            ("key_connections", "关键连接"),
        ):
            value = str(character.get(key) or "").strip()
            if value:
                parts.append(f"{label}：{value[:80]}")
        return "角色剧情钩子：" + "；".join(parts) if parts else ""

    @staticmethod
    def _quality_experience_context() -> dict[str, Any]:
        """读取已生效脱敏经验；读取失败时返回空上下文，不阻断故事生成。"""
        try:
            from app.application.narrative_experience_service import (
                NarrativeExperienceService,
            )

            return NarrativeExperienceService().generation_context()
        except Exception:  # noqa: BLE001
            return {
                "count": 0,
                "fingerprint": "",
                "constraints": [],
                "prompt": "",
            }

    def _draft_with_llm(
        self,
        *,
        ruleset_id: str,
        tags: list[str],
        duration_min: int,
        adventure: str = "",
        base: dict[str, Any],
        party: list[dict[str, Any]] | None = None,
        play_mode: str = "roleplay",
    ) -> dict[str, Any]:
        normalized_mode = normalize_play_mode(play_mode)
        quality_context = self._quality_experience_context()
        from app.domain.prompt_registry import prompt_call_metadata, render_prompt_template
        from app.domain.token_budget import estimate_tokens

        system = render_prompt_template(
            "story_generation.draft",
            MODE_GUIDANCE=story_generation_guidance(normalized_mode),
            QUALITY_PROMPT=(quality_context.get("prompt") or ""),
        )
        user_content = json.dumps(
            {
                "ruleset_id": ruleset_id,
                "player_adventure": clip_adventure(
                    adventure, limit=ADVENTURE_LLM_PROMPT_MAX_CHARS
                ),
                "tags": tags,
                "duration_min": duration_min,
                "play_mode": normalized_mode,
                "party": (
                    [] if normalized_mode == "investigation" else list(party or [])
                ),
                "fallback_title": base.get("title", ""),
                "fallback_premise": base.get("premise", ""),
                "quality_experience_constraints": list(
                    quality_context.get("constraints") or []
                ),
            },
            ensure_ascii=False,
        )
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": user_content},
        ]
        draft_model = (
            settings.story_generation_model or settings.story_draft_model
        )
        draft_max_tokens = int(settings.llm_story_draft_max_tokens)
        from app.application.budget_service import enforce_llm_budget

        budget_decision = enforce_llm_budget(
            agent="story_generation_agent",
            phase="story_draft",
            model=str(draft_model or ""),
            requested_max_tokens=draft_max_tokens,
        )
        draft_max_tokens = int(
            budget_decision.effective_max_tokens or draft_max_tokens
        )
        payload = {
            "model": draft_model,
            "temperature": 0.8,
            "max_tokens": draft_max_tokens,
            "messages": messages,
            **reasoning_effort_param(),
        }
        prompt_meta = prompt_call_metadata(
            template_id="story_generation.draft",
            messages=messages,
            agent="story_generation_agent",
            phase="story_draft",
            model=str(draft_model or ""),
            budget={
                "max_tokens": draft_max_tokens,
                "estimated_prompt_tokens": estimate_tokens(
                    system + "\n" + user_content
                ),
            },
        )
        if budget_decision.action != "allow":
            prompt_meta["budget_action"] = budget_decision.action
            prompt_meta["budget_hits"] = budget_decision.hits
        headers = {
            "Authorization": f"Bearer {settings.deepseek_api_key}",
            "Content-Type": "application/json",
        }
        started_at = time.perf_counter()
        with httpx.Client(timeout=30) as client:
            response = client.post(
                f"{settings.deepseek_base_url.rstrip('/')}/chat/completions",
                json=payload,
                headers=headers,
            )
            response.raise_for_status()
            data = response.json()
            content = data["choices"][0]["message"]["content"]
        record_llm_usage(
            purpose="story_draft",
            model=str(payload.get("model") or ""),
            usage=data.get("usage"),
            latency_ms=(time.perf_counter() - started_at) * 1000,
            metadata={
                "play_mode": normalized_mode,
                "duration_min": duration_min,
                "tags": list(tags or []),
                **prompt_meta,
            },
        )
        start = content.find("{")
        end = content.rfind("}")
        if start < 0 or end <= start:
            return {}
        parsed = json.loads(content[start : end + 1])
        beats = [str(item) for item in parsed.get("beats") or [] if str(item).strip()]
        return {
            "premise": str(parsed.get("premise") or "").strip(),
            "opening": str(parsed.get("opening") or "").strip(),
            "beats": beats[:6],
        }

    def _node_budget(self, duration_min: int, seed: int) -> int:
        """按时长区间 + 本局种子确定定义节点数。

        - 30 分钟：3–5 个；
        - 45 分钟：10–12 个；
        - 60 分钟及以上：12–15 个。

        同一种子 + 同一时长结果稳定，便于回放与测试；不同种子得到不同规模。
        """
        if duration_min <= 30:
            low, high = 3, 5
        elif duration_min <= 45:
            low, high = 10, 12
        else:
            low, high = 12, 15
        # 独立随机源：不和标题、本局细节共用序列。
        rng = random.Random(f"{seed}:{duration_min}")
        return rng.randint(low, high)


    @staticmethod
    def _character_background(character: dict[str, Any] | None) -> str:
        if not isinstance(character, dict):
            return ""
        background = character.get("background")
        if isinstance(background, dict):
            text = (
                background.get("personal_description")
                or background.get("ideology")
                or ""
            )
        elif isinstance(background, str):
            text = background
        else:
            text = ""
        return str(text or character.get("story") or "").strip()

    @classmethod
    def _hooks_text(cls, character: dict[str, Any] | None) -> str:
        if not isinstance(character, dict):
            return ""
        parts = []
        for key, label in (
            ("important_person", "重要之人"),
            ("meaningful_place", "意义深长之地"),
            ("precious_item", "珍贵之物"),
            ("key_connections", "关键连接"),
        ):
            value = str(character.get(key) or "").strip()
            if value:
                parts.append(f"{label}：{value[:80]}")
        return "；".join(parts)

    @classmethod
    def _normalize_party(
        cls,
        character: dict[str, Any] | None,
        party: list[dict[str, Any]] | None,
    ) -> list[dict[str, Any]]:
        """整理所有玩家角色卡：character 优先，其次 party，按角色去重。"""
        candidates: list[dict[str, Any]] = []
        if isinstance(character, dict) and character:
            candidates.append(dict(character))
        if isinstance(party, list):
            candidates.extend(dict(item) for item in party if isinstance(item, dict))
        sheets: list[dict[str, Any]] = []
        seen: set[str] = set()
        for sheet in candidates:
            if not sheet:
                continue
            key = "|".join(
                part
                for part in (
                    str(sheet.get("_profile_id") or ""),
                    str(sheet.get("_member_id") or ""),
                    str(sheet.get("_pregen_id") or ""),
                    str(sheet.get("name") or ""),
                )
                if part
            )
            if not key:
                key = f"sheet:{len(sheets)}"
            if key in seen:
                continue
            seen.add(key)
            sheets.append(sheet)
        return sheets

    @classmethod
    def _party_summary(
        cls, party_sheets: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        summary: list[dict[str, Any]] = []
        for sheet in party_sheets:
            if not isinstance(sheet, dict):
                continue
            summary.append(
                {
                    "name": str(sheet.get("name") or "").strip(),
                    "background": cls._character_background(sheet)[:120],
                    "hooks_text": cls._hooks_text(sheet),
                    "profile_id": sheet.get("_profile_id"),
                    "member_id": sheet.get("_member_id"),
                }
            )
        return summary

    @staticmethod
    def _generated_npcs(
        case_facts: dict[str, Any], character_name: str = ""
    ) -> list[dict[str, Any]]:
        """生成至少两名有关系的 NPC，避免生成故事长期只有单个知情者。

        第一位知情者承接证词与证物线；第二位见证人承接隐瞒与关系冲突线。
        两人的知识分层、隐瞒秘密与互相关系都从同一组 case_facts/gm_truth
        派生，口吻和隐瞒方式不同，后续可按信任逐层解锁。
        """
        subject = str(case_facts.get("subject") or "失踪者")
        place = str(case_facts.get("place") or "主要现场")
        item = str(case_facts.get("item") or "现场遗留物")
        when = str(case_facts.get("time_anchor") or "最近几个夜晚")
        motive = str(case_facts.get("motive") or "有人刻意隐瞒真相")
        cause = str(case_facts.get("cause") or "现场痕迹被人为整理过")
        informant_knowledge = [
            f"{when}，{subject}最后一次出现在{place}附近。",
            f"现场留下的{item}被人动过；{cause}。",
            (
                f"知情者似乎认识「{character_name}」，"
                f"知道一些与「{motive}」有关的隐情。"
                if character_name
                else f"知情者知道一些与「{motive}」有关的隐情。"
            ),
            f"只有把现场痕迹与其他来源的证词交叉印证，才能确认：{cause}。",
        ]
        witness_knowledge = [
            f"{when}之前，{place}附近有人提前出现过，像是在等{subject}。",
            f"关于{item}被移动过的事，见证人一直回避细节；这与「{motive}」有关。",
            f"见证人知道{subject}的失踪并非意外，也清楚有人希望它被当成意外。",
            f"只有让见证人放下戒心，才能把「{cause}」与证词里的隐瞒对上。",
        ]
        return [
            {
                "id": "informant",
                "name": "知情者",
                "role": f"了解「{subject}」事件内情的人",
                "avatar": "/static/images/avatar-informant.svg",
                "goal": (
                    f"保护与{place}有关的秘密，同时试探调查者是否可信。"
                ),
                "attitude": "警惕、谨慎，愿意用半真半假的信息交换安全。",
                "knowledge": informant_knowledge,
                # 显式知识分层：trust=1 给第一层，trust=2 给前两层，trust=3 给全部。
                "knowledge_tiers": [
                    informant_knowledge[:1],
                    informant_knowledge[1:3],
                    informant_knowledge[3:],
                ],
                # 秘密从内部 gm_truth 派生，保持未公开状态。
                "secret": (
                    f"知情者知道「{subject}」的失踪并非意外，"
                    f"真正原因是：{motive}；"
                    f"但不敢说出「{cause}」这一环。"
                ),
                "reply": (
                    f"知情者低声说：别急着下结论。「{subject}」的事，"
                    f"要先从{place}留下的具体痕迹查起。"
                ),
                "reluctance": [
                    "不愿意在公开场合直接点名另一个人",
                    "担心说出全部隐情会把自己也拖进去",
                ],
                "relations": [
                    {
                        "npc_id": "witness",
                        "type": "conflict",
                        "public": "知情者与沉默的见证人对旧案的说法互相矛盾。",
                        "secret": (
                            "知情者知道见证人见过更早的现场痕迹，"
                            "却一直替对方隐瞒这一点。"
                        ),
                    }
                ],
                "truth_ref": "gm_generated_truth",
            },
            {
                "id": "witness",
                "name": "沉默的见证人",
                "role": f"在「{subject}」事件前后见过异常却回避作证的人",
                "avatar": "/static/images/avatar-informant.svg",
                "goal": (
                    "避免自己与旧案扯上关系，同时观察调查者是否值得托付真相。"
                ),
                "attitude": "戒备、回避，常用含糊和转移话题保护自己。",
                "knowledge": witness_knowledge,
                "knowledge_tiers": [
                    witness_knowledge[:1],
                    witness_knowledge[1:3],
                    witness_knowledge[3:],
                ],
                "secret": (
                    f"见证人更早就在{place}附近见过{subject}，"
                    f"也猜到了{subject}的失踪并非意外，"
                    f"但害怕承认自己当时没有出手阻止。"
                ),
                "reply": (
                    "见证人避开目光低声说：有些事不是意外，"
                    "但你们得先证明自己不是来替人封口的。"
                ),
                "reluctance": [
                    "没有建立基本信任前只谈传闻，不谈亲眼所见",
                    "不愿承认自己与旧案有牵连",
                ],
                "relations": [
                    {
                        "npc_id": "informant",
                        "type": "conflict",
                        "public": "见证人指责知情者把旧案说成了另一套版本。",
                        "secret": (
                            "见证人知道知情者隐瞒了部分真相，"
                            "但两人都不愿先开口。"
                        ),
                    }
                ],
                "truth_ref": "gm_generated_truth",
            },
        ]

    @staticmethod
    def _evidence_groups_for_clues(
        clues: list[dict[str, Any]], pool_ids: list[str]
    ) -> list[dict[str, Any]]:
        """按 source_group 把证据池拆成独立证据组，供结论校验使用。"""
        pool = set(str(item) for item in pool_ids)
        grouped: dict[str, list[str]] = {}
        for clue in clues:
            clue_id = str(clue.get("id") or "")
            if clue_id not in pool:
                continue
            group = str(clue.get("source_group") or "unknown")
            grouped.setdefault(group, []).append(clue_id)
        labels = {
            "physical": "现场实物",
            "observation": "现场观察",
            "document": "书面记录",
            "testimony": "人物证词",
            "unknown": "其他来源",
        }
        return [
            {
                "id": f"gp_{group}",
                "label": labels.get(group, group),
                "source_groups": [group],
                "clue_ids": ids,
            }
            for group, ids in grouped.items()
        ]

    @staticmethod
    def _clue_source_group(
        spec: dict[str, Any],
        *,
        index: int,
        total: int,
        finale_id: str,
    ) -> str:
        """按节点性质选择线索来源组，确保生成故事覆盖多种来源类型。"""
        node_id = str(spec.get("id") or "")
        title = str(spec.get("title") or "")
        zone = str(spec.get("zone") or "")
        if index == 0:
            return "physical"
        if node_id == finale_id:
            return "document"
        if "人物线" in title or zone == "social":
            return "testimony"
        # 30 分钟 3 节点：中段作为人物证词线，避免来源组退化。
        if total <= 3:
            return "testimony"
        return ("observation", "document", "physical")[index % 3]

    @staticmethod
    def _clue_source_metadata(
        *,
        source_group: str,
        spec: dict[str, Any],
        case_facts: dict[str, Any],
        fact: dict[str, Any],
        primary_npc: str,
        key_item_name: str,
        is_entry: bool,
    ) -> dict[str, Any]:
        """生成线索来源元数据，供运行时来源校验与叙事泄密防护消费。"""
        node_title = str(spec.get("title") or "")
        source_note_templates = {
            "physical": (
                f"来自「{node_title}」现场遗留的实物与痕迹；"
                "需要检查现场并成功完成对应调查检定。"
            ),
            "observation": (
                f"来自调查者对「{node_title}」现场细节的直接观察；"
                "不需要额外道具，但需要成功完成调查检定。"
            ),
            "document": (
                f"来自「{node_title}」可查阅的书面材料；"
                f"需要先取得「{key_item_name}」并成功完成调查检定。"
            ),
            "testimony": (
                f"来自知情者对「{node_title}」的证词；"
                "需要先与知情者成功交涉或当面询问后才能取得。"
            ),
        }
        evidence = str(fact.get("evidence") or "").strip()
        item = str(case_facts.get("item") or "").strip()
        subject = str(case_facts.get("subject") or "").strip()
        terms = [term for term in (evidence, item, subject) if term]
        terms = list(dict.fromkeys(terms))[:3]
        if len(terms) < 2:
            cause = str(case_facts.get("cause") or "").strip()
            if cause:
                terms.append(cause[:16])
        metadata: dict[str, Any] = {
            "source_note": source_note_templates.get(
                source_group, source_note_templates["observation"]
            ),
            "reveal_terms": terms,
        }
        if source_group == "testimony":
            metadata["source_npc"] = primary_npc
        if source_group == "document" and not is_entry:
            metadata["requires_item"] = key_item_name
        return metadata

    @staticmethod
    def _case_facts(
        *,
        element_id: str,
        element_label: str,
        mechanic_label: str,
        title: str,
        character: dict[str, Any] | None = None,
        party: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """生成结构化案件事实（谁/何时/何地/何物/动机/因果）。

        多人房间按角色顺序取非空钩子：第一玩家优先，缺失时由其他玩家补位，
        不让第二玩家的重要之人/地点/物品在生成阶段被静默忽略。
        """
        sheets = [item for item in (party or [character] or []) if isinstance(item, dict)]
        if not sheets and isinstance(character, dict):
            sheets = [character]

        def first_hook(key: str) -> str:
            for sheet in sheets:
                value = str(sheet.get(key) or "").strip()
                if value:
                    return value
            return ""

        subject = first_hook("important_person") or "失踪者"
        place = first_hook("meaningful_place") or f"「{title}」中的主要现场"
        item = first_hook("precious_item") or "一件现场遗留物"
        return {
            "id": "case_generated",
            "subject": subject,
            "place": place,
            "item": item,
            "time_anchor": _CASE_TIME_ANCHORS.get(
                element_id, _CASE_TIME_ANCHORS["default"]
            ),
            "motive": _CASE_MOTIVES.get(element_id, _CASE_MOTIVES["default"]),
            "cause": _CASE_CAUSES.get(element_id, _CASE_CAUSES["default"]),
            "antagonist": _CASE_ANTAGONISTS.get(
                element_id, _CASE_ANTAGONISTS["default"]
            ),
            "element": element_label,
            "mechanic": mechanic_label,
            "causal_chain": [],
        }

    @staticmethod
    def _attach_case_facts(
        specs: list[dict[str, Any]],
        case_facts: dict[str, Any],
        *,
        finale_id: str,
        element_label: str,
        mechanic_label: str,
    ) -> None:
        """给每个节点挂载具体事实，并让 required_facts/线索复用同一事实。"""
        subject = str(case_facts.get("subject") or "失踪者")
        place = str(case_facts.get("place") or "主要现场")
        time_anchor = str(
            case_facts.get("time_anchor") or "最近几个夜晚的同一时段"
        )
        motive = str(case_facts.get("motive") or "有人刻意隐瞒与失踪有关的秘密")
        cause = str(case_facts.get("cause") or "失踪者先被引到封闭地点，随后被转移")
        chain: list[dict[str, Any]] = []
        for index, spec in enumerate(specs):
            is_entry = index == 0
            is_finale = str(spec.get("id") or "") == finale_id
            piece = _CASE_EVIDENCE_PIECES[index % len(_CASE_EVIDENCE_PIECES)]
            if is_entry:
                what = f"{subject}在{place}附近失踪，现场痕迹被人刻意保留"
                why = "有人想让调查者看到其中一部分线索"
            elif is_finale:
                what = (
                    f"{subject}的失踪并非意外，所有痕迹都指向"
                    f"{place}的同一处入口"
                )
                why = motive
            elif index % 2 == 1:
                what = cause
                why = motive
            else:
                what = (
                    f"有人看见{subject}失踪前被带到{place}附近，"
                    f"并提到「{motive}」"
                )
                why = motive
            detail = (
                f"{time_anchor}，{subject}在{place}附近留下{piece}；{what}"
            )
            if is_entry:
                statement = (
                    f"{time_anchor}，{subject}与「{spec.get('title','')}」发现的"
                    f"{piece}有关：{what}；调查者可在此取得并持有"
                    f"「{_ENTRY_KEY_ITEM_NAME}」。"
                )
            else:
                statement = (
                    f"{time_anchor}，{subject}与「{spec.get('title','')}」发现的"
                    f"{piece}有关：{what}；调查者可在现场取得并核对相关痕迹。"
                )
            fact = {
                "id": f"fact_{spec.get('id','')}",
                "node_id": spec.get("id"),
                "who": subject,
                "when": time_anchor,
                "where": place,
                "what": what,
                "why": why,
                "evidence": piece,
            }
            spec["case_fact"] = fact
            spec["case_statement"] = statement
            spec["clue_detail"] = detail
            spec["guidance"] = (
                f"{statement} 先确认「{spec.get('title','')}」里的具体痕迹。"
            )
            chain.append(fact)
        case_facts["causal_chain"] = chain

    def _node_key_items(
        self, spec: dict[str, Any], *, clue_id: str
    ) -> list[dict[str, Any]]:
        """引子节点给一件与现场有关的公共关键道具，后续可以拿来追问。"""
        if spec["id"] != "kn_01":
            return []
        node_title = str(spec.get("title") or "入口")
        return [
            {
                "name": _ENTRY_KEY_ITEM_NAME,
                "description": (
                    f"在「{node_title}」里找到的物件，也许能拿给知情者看。"
                ),
                "clue_id": clue_id,
                "owner_type": "node",
                "owner": f"节点「{node_title}」现场",
                "acquire_path": f"在「{node_title}」调查或检定后取得并持有",
                "key_item_provenance": {
                    "item_name": _ENTRY_KEY_ITEM_NAME,
                    "setup_node": spec["id"],
                    "source_node": spec["id"],
                    "clue_id": clue_id,
                    "owner_type": "node",
                    "owner": f"节点「{node_title}」现场",
                    "acquire_path": f"在「{node_title}」调查或检定后取得并持有",
                    "source_note": (
                        f"由节点「{node_title}」的现场线索或调查取得，"
                        f"取得后由{_ENTRY_KEY_ITEM_OWNER}携带保管。"
                    ),
                },
            }
        ]

    def _node_session_items(
        self, ruleset_id: str, spec: dict[str, Any], *, is_finale: bool
    ) -> list[dict[str, Any]]:
        """进入终局前的最后一个普通节点给一件可消耗的救急道具。"""
        if spec.get("pressure") != "high" or is_finale:
            return []
        rescue = profile_for_ruleset(ruleset_id).story_rescue_item
        return [copy.deepcopy(rescue)] if rescue else []

    def _failure_effects(self, ruleset_id: str, is_finale: bool) -> dict[str, int]:
        """失败前进的代价：不卡剧情，但消耗资源。"""
        amount = 2 if is_finale else 1
        field = profile_for_ruleset(ruleset_id).story_failure_effect
        return {field: -amount}

    def _character_requirements(
        self, ruleset_id: str, node_specs: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """故事完成后，由故事 Agent 给出角色属性最低值与推荐值。

        - minimums：所有角色都必须满足的硬下限；
        - recommended：建议达到的数值，用于提示；
        - party：队伍条件，例如“至少 1 人某属性 ≥ N”。
        """
        profile = profile_for_ruleset(ruleset_id)
        skill_attributes = profile.story_skill_attributes
        key_attributes: list[str] = []
        for spec in node_specs:
            skill, _ = self._node_skill(ruleset_id, spec["skill_index"])
            attribute = skill_attributes.get(skill)
            if attribute and attribute not in key_attributes:
                key_attributes.append(attribute)
        key_attributes = key_attributes[:2] or ["int"]

        keys = profile.story_attribute_keys
        base = profile.story_attribute_base
        key_min = profile.story_attribute_key_min
        recommended_value = profile.story_attribute_recommended

        minimums = {key: base for key in keys}
        recommended = {key: base for key in keys}
        for attribute in key_attributes:
            minimums[attribute] = key_min
            recommended[attribute] = recommended_value
        party = [
            {
                "attribute": attribute,
                "min": recommended_value,
                "at_least": 1,
            }
            for attribute in key_attributes
        ]
        notes = "；".join(
            [
                "所有人 "
                + "、".join(
                    f"{attribute.upper()} ≥ {minimums[attribute]}"
                    for attribute in key_attributes
                ),
                "队伍中至少 "
                + "、".join(
                    f"{item['at_least']} 人 {item['attribute'].upper()} "
                    f"≥ {item['min']}"
                    for item in party
                ),
            ]
        )
        return {
            "minimums": minimums,
            "recommended": recommended,
            "party": party,
            "notes": notes,
        }

    def _generate_title(
        self,
        element: dict[str, str],
        style: dict[str, str],
        mechanic: dict[str, str],
        seed: int,
    ) -> str:
        rng = random.Random(seed)
        element_id = element.get("id", "default")
        style_id = style.get("id", "default")
        mechanic_id = mechanic.get("id", "default")
        places = _TITLE_PLACES.get(element_id, _TITLE_PLACES["default"])
        things = _TITLE_THINGS.get(mechanic_id, _TITLE_THINGS["default"])
        adjectives = _TITLE_ADJECTIVES.get(style_id, _TITLE_ADJECTIVES["default"])
        template = rng.choice(_TITLE_TEMPLATES)
        return template.format(
            place=rng.choice(places),
            thing=rng.choice(things),
            adj=rng.choice(adjectives),
        )

    def _node_skill(self, ruleset_id: str, index: int) -> tuple[str, int]:
        """生成节点推荐能力与 Mock 检定共用同一份技能表，避免节点跳关。"""
        table = profile_for_ruleset(ruleset_id).story_skill_table
        return table[min(index, len(table) - 1)]

    def _mock_script(
        self,
        ruleset_id: str,
        node_specs: list[dict[str, Any]],
        opening: str,
        element: str,
        mechanic: str,
        style: str,
    ) -> dict[str, Any]:
        stages: list[dict[str, Any]] = [
            {
                "id": "start",
                "when": {"mode": "start"},
                "narration": opening,
            }
        ]
        for spec in node_specs:
            node_id = spec["id"]
            node_skill, threshold = self._node_skill(ruleset_id, spec["skill_index"])
            check = story_check_action_for(ruleset_id, node_skill, threshold)
            stages.append(
                {
                    "id": node_id,
                    "when": {"current_node_id": node_id},
                    "narration": (
                        f"你沿着{mechanic}的线索推进，{element}的轮廓更清楚了。"
                    ),
                    "narration_by_state": {
                        "success": (
                            f"你沿着{mechanic}的线索推进，{element}的轮廓更清楚了。"
                        ),
                        "critical_success": (
                            f"你不仅解开了眼前的{mechanic}问题，还发现了{element}更深的秘密。"
                        ),
                        "failure": (
                            f"你没能立刻解决眼前的{mechanic}问题，"
                            f"但{style}的氛围推着你继续。"
                        ),
                        "critical_failure": (
                            f"你的尝试引来了{element}的反噬，"
                            f"{style}的压力骤然加重。"
                        ),
                    },
                    "tool_calls": [
                        check,
                        {
                            "tool": "move_token",
                            "args": {
                                "token_id": "player",
                                "to": spec.get("move_zone", spec["zone"]),
                            },
                        },
                        {
                            "tool": "resolve_node",
                            "args": {"node_id": node_id, "outcome": "pending"},
                        },
                    ],
                }
            )
        return {
            "stages": stages,
            "fallback": f"{element}的线索还在暗处。你可以继续{mechanic}，或向知情者提问。",
        }
