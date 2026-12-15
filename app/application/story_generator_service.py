"""标签驱动故事生成：没有官方预设时，用元素/风格/机制标签生成 3 节点短局。

生成结果是标准 run sheet，后续可被 StoryService 实例化、被 Agent 用作锚点。
"""

from __future__ import annotations

import json
import random
import re
import secrets
from typing import Any

import httpx

from app.config import settings
from app.domain.tags import TAG_LOOKUP, tag_labels, tags_by_category
from app.infrastructure.llm.base import reasoning_effort_param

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
    "sanity": ["幻听", "噩梦", "镜中人"],
    "resource": ["账本", "库存", "欠条"],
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
    "关于{thing}的{adj}记录",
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


class StoryGeneratorService:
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
        story_brief: dict[str, Any] | None = None,
        seed: int | None = None,
    ) -> dict[str, Any]:
        seed = seed if seed is not None else secrets.randbelow(1_000_000)
        selected = [tag for tag in tags if tag in TAG_LOOKUP]
        defaults = {
            "coc7e": ("cosmic_horror", "dark", "investigation"),
            "dnd5e_srd": ("fantasy", "epic", "combat"),
        }.get(ruleset_id, ("mystery", "dark", "investigation"))
        elements = tags_by_category(selected, "element") or [TAG_LOOKUP[defaults[0]]]
        styles = tags_by_category(selected, "style") or [TAG_LOOKUP[defaults[1]]]
        mechanics = tags_by_category(selected, "mechanic") or [TAG_LOOKUP[defaults[2]]]
        element_label = elements[0]["label"]
        style_label = styles[0]["label"]
        mechanic_label = mechanics[0]["label"]
        element_prompt = elements[0].get("prompt", element_label)
        mechanic_prompt = mechanics[0].get("prompt", mechanic_label)

        story_title = title or self._generate_title(
            elements[0], styles[0], mechanics[0], seed
        )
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
        premise = (
            f"一场{element_label}风格的故事：{element_prompt}。"
            f"核心玩法围绕{mechanic_label}展开（{mechanic_prompt}），"
            f"整体基调{style_label}。"
        )
        adventure_text = str(adventure or "").strip()
        if adventure_text:
            # 玩家文字优先于标签：先写入冒险设想，再补充标签方向。
            premise = (
                f"玩家的冒险设想：{adventure_text[:300]}。" f"在此前提下，{premise}"
            )
        if character_name:
            premise += f" 本局故事与角色「{character_name}」的过去有关。"
        if character_background:
            premise += f" 角色背景：{character_background[:120]}"
        if character_hooks:
            premise += f" 角色剧情钩子：{character_hooks}"
        if isinstance(story_brief, dict):
            synopsis = str(story_brief.get("synopsis") or "").strip()
            notes = [
                str(note).strip()
                for note in story_brief.get("notes") or []
                if str(note).strip()
            ]
            if synopsis:
                premise += f" GM 确认方向：{synopsis[:160]}"
            if notes:
                premise += f" GM 修改意见：{'；'.join(notes[-3:])[:160]}"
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
        )
        node_specs = graph["nodes"]
        key_nodes = graph["key_nodes"]
        clues = graph["clues"]
        conclusions = graph.get("conclusions") or []
        hook_events = graph.get("hook_events") or []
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

        if ruleset_id == "dnd5e_srd":
            # DnD 使用网格地图占位；后续接入 FVTT 风格格式导入。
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
        return {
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
            "npcs": [
                {
                    "id": "informant",
                    "name": "知情者",
                    "role": f"了解{element_label}内情的人",
                    "avatar": "/static/images/avatar-informant.svg",
                    "goal": f"保护{element_label}的秘密，同时试探调查者是否可信。",
                    "attitude": "警惕、谨慎，愿意用半真半假的信息交换安全。",
                    "knowledge": [
                        f"这件事和{element_label}有关。",
                        f"想推进就必须面对{mechanic_label}。",
                        (
                            f"知情者似乎认识「{character_name}」，"
                            "知道一些与角色过去有关的隐情。"
                            if character_name
                            else "知情者知道一些与调查者过去有关的隐情。"
                        ),
                    ],
                    "secret": f"知情者隐瞒了{element_label}最关键的一部分。",
                    "reply": f"知情者低声说：别急着下结论。{element_label}的线索不会自己说话。",
                }
            ],
            "key_nodes": key_nodes,
            "clues": clues,
            "conclusions": conclusions,
            "hook_events": hook_events,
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
        seed: int | None = None,
    ) -> dict[str, Any]:
        """生成故事 draft：只给方向、梗概与候选节拍，不含完整判定图。

        真实模型下用 `STORY_DRAFT_MODEL` 生成梗概；无模型/失败时回退到
        标签驱动的确定性 draft。
        """
        seed = seed if seed is not None else secrets.randbelow(1_000_000)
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
            seed=seed,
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
        }
        if settings.llm_provider != "mock" and settings.deepseek_api_key:
            try:
                polished = self._draft_with_llm(
                    ruleset_id=ruleset_id,
                    tags=draft["tags"],
                    duration_min=duration_min,
                    adventure=adventure,
                    base=draft,
                )
                draft.update(
                    {
                        key: polished[key]
                        for key in ("title", "premise", "opening", "beats")
                        if polished.get(key)
                    }
                )
            except Exception:
                pass
        hook_text = self._character_hook_text(character)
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
                    "story": "故事仍在筹备中，角色与 GM 确认后生成正式节点。",
                    "standard": "等待 GM 确认与玩家角色。",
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

    def _draft_with_llm(
        self,
        *,
        ruleset_id: str,
        tags: list[str],
        duration_min: int,
        adventure: str = "",
        base: dict[str, Any],
    ) -> dict[str, Any]:
        system = (
            "你是跑团故事策划。只输出 JSON："
            '{"title":"标题","premise":"一句话梗概","opening":"开场白",'
            '"beats":["候选节拍1","候选节拍2","候选节拍3"]}。'
            "玩家冒险设想优先于标签：先满足玩家的具体想法，再用标签补足氛围。"
            "标题像真实跑团模组：用具体地点、物件或人物加一个简短氛围短语，"
            "例如《死光》《黑水溪》《雾中灯塔》《最后一封信》；"
            "不要用“第X个/第X声/第X夜”这类序号式命名，也不要堆砌数字。"
            "不要输出完整规则节点、骰子或结局。"
        )
        payload = {
            "model": settings.story_draft_model,
            "temperature": 0.8,
            "max_tokens": settings.llm_story_draft_max_tokens,
            "messages": [
                {"role": "system", "content": system},
                {
                    "role": "user",
                    "content": json.dumps(
                        {
                            "ruleset_id": ruleset_id,
                            "player_adventure": str(adventure or "")[:500],
                            "tags": tags,
                            "duration_min": duration_min,
                            "fallback_title": base.get("title", ""),
                            "fallback_premise": base.get("premise", ""),
                        },
                        ensure_ascii=False,
                    ),
                },
            ],
            **reasoning_effort_param(),
        }
        headers = {
            "Authorization": f"Bearer {settings.deepseek_api_key}",
            "Content-Type": "application/json",
        }
        with httpx.Client(timeout=30) as client:
            response = client.post(
                f"{settings.deepseek_base_url.rstrip('/')}/chat/completions",
                json=payload,
                headers=headers,
            )
            response.raise_for_status()
            content = response.json()["choices"][0]["message"]["content"]
        start = content.find("{")
        end = content.rfind("}")
        if start < 0 or end <= start:
            return {}
        parsed = json.loads(content[start : end + 1])
        beats = [str(item) for item in parsed.get("beats") or [] if str(item).strip()]
        title = str(parsed.get("title") or "").strip()
        # 用户要求标题少用序号式数字；模型仍写出“第X个/第X声”时丢弃，
        # 回退到模板标题，避免整局标题变成系列编号。
        if _SEQUENCE_TITLE_RE.search(title):
            title = ""
        return {
            "title": title,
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

    def _build_graph(
        self,
        *,
        ruleset_id: str,
        node_budget: int,
        element_label: str,
        mechanic_label: str,
        style_label: str,
    ) -> dict[str, Any]:
        """按时长预算构建“入口 + 若干单点/双线步骤 + 终局”的剧情图。

        双线步骤提供两条入口关键词不同的支线，并在下一步汇合；
        单点步骤作为中段汇合。单局只会经过每条双线中的一条。
        """
        # 1) 规划中间步骤：优先双线，剩余 1 个名额放单点汇合。
        middle = max(1, node_budget - 2)
        step_shapes: list[int] = []
        remaining = middle
        while remaining >= 2:
            step_shapes.append(2)
            remaining -= 2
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
                "guidance": f"先确认{element_label}留下的第一处痕迹。",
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
                    # 30 分钟只有一组双线，它本身就是终局前的最后一步，
                    # 仍保留“现场/知情者”区域，供地图揭示与行动关键词分流。
                    if is_last and step_index > 1:
                        title = f"深处：{element_label}的源头"
                        zone = "deep"
                        zone_name = "深处"
                    spec: dict[str, Any] = {
                        "id": node_id,
                        "title": title,
                        "zone": zone,
                        "zone_name": zone_name,
                        "skill_index": skill_index,
                        "keywords": keywords,
                        "guidance": (
                            "再往前就没有退路了，源头就在下面。"
                            if is_last
                            else f"沿着{element_label}的线索继续追查。"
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
                        "guidance": f"两条线索在这里汇合，{element_label}的轮廓开始清晰。",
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
                "pressure": "high",
            }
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
                    links.append(link)
                if len(next_group) > 1:
                    links.append(
                        {
                            "to": next_group[0],
                            "kind": "clue",
                            "bridge": "线索把你推向下一处",
                            "condition": f"{node_id}_resolved",
                        }
                    )
                node["links"] = links

        # 3) 线索与关键节点。
        clues = [
            {
                "id": f"clue_{spec['id'][3:]}",
                "text": f"在「{spec['title']}」，你找到了与{element_label}有关的线索。",
                "node_id": spec["id"],
                "tier": "core",
                "source_group": (
                    "physical",
                    "observation",
                    "document",
                    "testimony",
                )[index % 4],
            }
            for index, spec in enumerate(specs)
        ]
        conclusions = []
        if len(clues) >= 3:
            source_ids = [
                clue["id"] for clue in clues[:3]
            ]
            for clue in clues:
                if clue["id"] in source_ids:
                    clue["conclusion_ids"] = ["concl_generated_source"]
            conclusions.append(
                {
                    "id": "concl_generated_source",
                    "text": f"你确认了{element_label}事件背后的源头。",
                    "core": True,
                    "min_evidence": 2,
                    "independent_groups": 2,
                    "evidence_pool": source_ids,
                    "unlocks": {"flags": ["knows_generated_source"]},
                    "hint": "你还缺一个来自不同来源的线索。",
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
                    "text": f"你确认了有人在暗中协助{element_label}事件。",
                    "core": True,
                    "min_evidence": 2,
                    "independent_groups": 2,
                    "evidence_pool": accomplice_ids,
                    "unlocks": {"flags": ["knows_generated_accomplice"]},
                    "hint": "你还缺一个能独立指向协助者的来源。",
                }
            )
        key_nodes = []
        for spec in specs:
            node_skill, threshold = self._node_skill(
                ruleset_id, min(spec["skill_index"], 4)
            )
            key_nodes.append(
                {
                    "id": spec["id"],
                    "title": spec["title"],
                    "scene_id": spec["zone"],
                    "recommended_capabilities": [
                        {"any_of": [{"skill": node_skill, "gte": threshold}]}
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
                        "standard": f"需要{mechanic_label}或调查能力推进。",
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
        endings = [
            {
                "id": "ending_escape",
                "condition": "outcome:success",
                "keywords": ["逃", "离开", "撤退", "放弃", "退出"],
                "summary": f"你选择离开，把{element_label}留在身后。",
                "epilogue": "你活了下来，但有些夜晚仍会听见它的声音。",
            },
            {
                "id": "ending_doom",
                "condition": "outcome:critical_failure",
                "summary": f"你的尝试彻底失败，{element_label}吞没了这里。",
                "epilogue": "没有人知道最后一刻发生了什么。",
            },
            {
                "id": "ending_ally",
                "condition": {
                    "any": [
                        {"all": ["outcome:success", "flag:route_ally"]},
                        {"all": ["outcome:success", "trust:informant>=2"]},
                        {
                            "all": [
                                "outcome:success",
                                "flag:npc_ally:informant",
                            ]
                        },
                    ]
                },
                "keywords": ["一起", "合作", "帮手"],
                "summary": f"在知情者的帮助下，你控制住了{element_label}。",
                "epilogue": "你们一起走出阴影，但都清楚代价还在。",
            },
            {
                "id": "ending_bond",
                "condition": {
                    "all": [
                        "outcome:success",
                        "flag:hook_person_endangered",
                        "flag:hook_rescued:important_person",
                    ]
                },
                "keywords": ["先救", "救出", "带她", "带他", "保护"],
                "summary": f"你先把被卷进{element_label}的人带离，再回头处理留下的东西。",
                "epilogue": "那个人活了下来；有些代价，你们都没有再提。",
            },
            {
                "id": "ending_true",
                "condition": {"all": ["outcome:success", f"clues>={truth_clues}"]},
                "summary": f"你揭开并封印了{element_label}的源头。",
                "epilogue": f"{style_label}的余韵还在，但故事真正结束了。",
            },
            {
                "id": "ending_cost",
                "condition": "outcome:success",
                "default": True,
                "summary": f"你做出了自己的选择，{element_label}暂时退去。",
                "epilogue": "你知道这件事还没有真正结束。",
            },
            {
                "id": "ending_failure",
                "condition": "outcome:failure",
                "guaranteed": True,
                "summary": f"你没能解决{element_label}，代价留了下来。",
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

        hook_events = []
        if len(specs) >= 3:
            hook_events = [
                {
                    "id": "hook_generated_person",
                    "node_id": specs[len(specs) // 2]["id"],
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
                    "node_id": specs[-2]["id"],
                    "field": "precious_item",
                    "text": f"你发现「{{value}}」被动过，留下了一个不该出现的缺口。",
                    "flags": ["hook_item_at_risk"],
                },
                {
                    "id": "hook_generated_place",
                    "node_id": specs[-1]["id"],
                    "field": "meaningful_place",
                    "text": f"终局所在的「{{value}}」与{element_label}的源头重合了。",
                    "flags": ["hook_place_claimed"],
                },
            ]
        return {
            "nodes": specs,
            "key_nodes": key_nodes,
            "clues": clues,
            "conclusions": conclusions,
            "hook_events": hook_events,
            "endings": endings,
            "zones": zones,
            "playthrough_length": playthrough_length,
        }

    def _node_key_items(
        self, spec: dict[str, Any], *, clue_id: str
    ) -> list[dict[str, Any]]:
        """引子节点给一件与现场有关的公共关键道具，后续可以拿来追问。"""
        if spec["id"] != "kn_01":
            return []
        return [
            {
                "name": "现场的物证",
                "description": (
                    f"在「{spec['title']}」里找到的物件，也许能拿给知情者看。"
                ),
                "clue_id": clue_id,
            }
        ]

    def _node_session_items(
        self, ruleset_id: str, spec: dict[str, Any], *, is_finale: bool
    ) -> list[dict[str, Any]]:
        """进入终局前的最后一个普通节点给一件可消耗的救急道具。"""
        if spec.get("pressure") != "high" or is_finale:
            return []
        if ruleset_id == "dnd5e_srd":
            return [
                {
                    "name": "治疗药水",
                    "description": "一瓶还带着药草味的红色液体，能在危急时稳住伤口。",
                    "uses": 1,
                    "effects": [
                        {"path": "derived.hp", "op": "add", "value_expr": "1d4+1"}
                    ],
                }
            ]
        return [
            {
                "name": "镇静剂",
                "description": "一支用旧的注射剂，能让发抖的手暂时停下来。",
                "uses": 1,
                "effects": [
                    {"path": "derived.san", "op": "add", "value_expr": "1d3"}
                ],
            }
        ]

    def _failure_effects(self, ruleset_id: str, is_finale: bool) -> dict[str, int]:
        """失败前进的代价：不卡剧情，但消耗资源。"""
        amount = 2 if is_finale else 1
        if ruleset_id == "dnd5e_srd":
            return {"hp": -amount}
        return {"sanity": -amount}

    def _character_requirements(
        self, ruleset_id: str, node_specs: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """故事完成后，由故事 Agent 给出角色属性最低值与推荐值。

        - minimums：所有角色都必须满足的硬下限；
        - recommended：建议达到的数值，用于提示；
        - party：队伍条件，例如“至少 1 人某属性 ≥ N”。
        """
        skill_attributes = {
            "coc7e": {
                "spot_hidden": "int",
                "psychology": "pow",
                "library_use": "edu",
                "occult": "int",
                "fighting_brawl": "str",
                "athletics": "str",
                "dodge": "dex",
                "listen": "int",
            },
            "dnd5e_srd": {
                "investigation": "int",
                "insight": "wis",
                "perception": "wis",
                "arcana": "int",
                "athletics": "str",
                "persuasion": "cha",
                "stealth": "dex",
                "survival": "wis",
                "history": "int",
            },
        }.get(
            ruleset_id,
            {
                "investigation": "int",
                "athletics": "str",
                "psychology": "int",
                "occult": "int",
                "spot_hidden": "int",
                "listen": "int",
            },
        )
        key_attributes: list[str] = []
        for spec in node_specs:
            skill, _ = self._node_skill(ruleset_id, spec["skill_index"])
            attribute = skill_attributes.get(skill)
            if attribute and attribute not in key_attributes:
                key_attributes.append(attribute)
        key_attributes = key_attributes[:2] or ["int"]

        if ruleset_id == "coc7e":
            keys = ("str", "con", "siz", "dex", "app", "int", "pow", "edu")
            base, key_min, recommended_value = 40, 45, 50
        elif ruleset_id == "dnd5e_srd":
            keys = ("str", "dex", "con", "int", "wis", "cha")
            base, key_min, recommended_value = 8, 10, 12
        else:
            keys = ("str", "dex", "int", "con", "cha")
            base, key_min, recommended_value = 8, 10, 12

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
        table = {
            "coc7e": [
                ("spot_hidden", 50),
                ("psychology", 45),
                ("library_use", 50),
                ("occult", 40),
                ("fighting_brawl", 45),
            ],
            "dnd5e_srd": [
                ("investigation", 12),
                ("insight", 12),
                ("perception", 13),
                ("arcana", 13),
                ("athletics", 13),
            ],
        }.get(
            ruleset_id,
            [
                ("investigation", 50),
                ("athletics", 50),
                ("psychology", 50),
                ("occult", 40),
                ("spot_hidden", 50),
            ],
        )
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
            if ruleset_id == "coc7e":
                check = {
                    "tool": "coc_check",
                    "args": {
                        "kind": "skill",
                        "skill": node_skill,
                        "difficulty": "regular",
                    },
                }
            elif ruleset_id == "dnd5e_srd":
                check = {
                    "tool": "dnd_check",
                    "args": {
                        "kind": "skill",
                        "skill": node_skill,
                        "dc": threshold,
                    },
                }
            else:
                check = {
                    "tool": "check_skill",
                    "args": {
                        "skill": node_skill,
                        "dc": threshold,
                    },
                }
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
