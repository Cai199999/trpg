"""标签驱动故事生成：没有官方预设时，用元素/风格/机制标签生成 3 节点短局。

生成结果是标准 run sheet，后续可被 StoryService 实例化、被 Agent 用作锚点。
"""

from __future__ import annotations

import random
import secrets
from typing import Any

from app.domain.tags import TAG_LOOKUP, tag_labels, tags_by_category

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
    "default": ["雾中的小镇", "旧车站", "边缘地带"],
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
    "default": ["记录", "回声", "秘密"],
}

_TITLE_ADJECTIVES = {
    "dark": ["无声", "潮湿", "破碎", "失落"],
    "light": ["明亮", "轻快", "温暖"],
    "epic": ["最后的", "远方的", "失落的"],
    "fast": ["急促的", "短暂的"],
    "slow": ["漫长的", "缓慢的"],
    "character_driven": ["未寄出的", "私人的"],
    "sandbox": ["无名的", "多岔路的"],
    "default": ["未完成的", "沉默的"],
}

_TITLE_TEMPLATES = (
    "{place}的{thing}",
    "关于{thing}的{adj}记录",
    "{adj}{place}",
    "在{place}醒来",
    "最后一封{thing}",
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
        character: dict[str, Any] | None = None,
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

        premise = (
            f"一场{element_label}风格的故事：{element_prompt}。"
            f"核心玩法围绕{mechanic_label}展开（{mechanic_prompt}），"
            f"整体基调{style_label}。"
        )
        if character_name:
            premise += f" 本局故事与角色「{character_name}」的过去有关。"
        if character_background:
            premise += f" 角色背景：{character_background[:120]}"
        opening = (
            f"{premise} 你站在故事的入口，周围的一切都在暗示这里发生过什么。"
            "你下一步做什么？"
        )

        node_ids = ["kn_01", "kn_02", "kn_03"]
        node_titles = [
            f"引子：{element_label}",
            f"线索：{mechanic_label}",
            f"终局：{element_label}",
        ]
        zones = ["start", "clue", "final"]
        clues = [
            {
                "id": "clue_01",
                "text": f"现场的痕迹指向{element_label}的核心秘密。",
                "node_id": "kn_01",
            },
            {
                "id": "clue_02",
                "text": f"通过{mechanic_label}，你拿到了一条关键证据。",
                "node_id": "kn_02",
            },
            {
                "id": "clue_03",
                "text": f"真相与{element_label}的起源有关，必须在终局做出选择。",
                "node_id": "kn_03",
            },
        ]
        key_nodes = []
        for index, node_id in enumerate(node_ids):
            node_skill, threshold = self._node_skill(ruleset_id, index)
            key_nodes.append(
                {
                    "id": node_id,
                    "title": node_titles[index],
                    "scene_id": zones[index],
                    "recommended_capabilities": [
                        {
                            "any_of": [
                                {"skill": node_skill, "gte": threshold},
                            ]
                        }
                    ],
                    "links": (
                        [
                            {
                                "to": node_ids[index + 1],
                                "kind": "clue",
                                "bridge": f"线索把你推向{node_titles[index + 1]}",
                                "condition": f"{node_id}_resolved",
                            }
                        ]
                        if index + 1 < len(node_ids)
                        else []
                    ),
                    "guidance": {
                        "story": f"围绕{element_label}展开，重点是{mechanic_label}。",
                        "standard": f"需要{mechanic_label}或调查能力推进。",
                        "hardcore": "失败会带来资源或剧情代价。",
                    },
                }
            )

        scene = {
            "id": f"generated_{seed:06d}",
            "name": f"{element_label}的故事",
            "map_mode": "zone",
            "zones": [
                {
                    "id": "start",
                    "name": "入口",
                    "kind": "town",
                    "visible": True,
                    "detail": f"{element_label}故事的入口，线索从这里开始。",
                },
                {
                    "id": "clue",
                    "name": "线索点",
                    "kind": "event",
                    "visible": False,
                    "detail": f"与{mechanic_label}有关的关键地点。",
                },
                {
                    "id": "final",
                    "name": "终局",
                    "kind": "event",
                    "visible": False,
                    "detail": f"{element_label}的终局所在。",
                },
            ],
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
            node_ids,
            zones,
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
            "npcs": [
                {
                    "id": "informant",
                    "name": "知情者",
                    "role": f"了解{element_label}内情的人",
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
            "endings": [
                {
                    "id": "ending_true",
                    "condition": "kn_03_resolved",
                    "summary": f"你穿过{element_label}的迷雾，做出了自己的选择。",
                    "epilogue": f"{style_label}的余韵还在，但故事暂时结束了。",
                },
                {
                    "id": "ending_cost",
                    "condition": "kn_03_failed",
                    "summary": f"你没能完全解决{element_label}，代价留了下来。",
                    "epilogue": "你知道这件事还没有真正结束。",
                },
            ],
            "scene": scene,
            "mock_script": mock_script,
            "tags": selected,
            "tag_labels": tag_labels(selected),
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
                ("occult", 40),
            ],
            "dnd5e_srd": [
                ("investigation", 12),
                ("insight", 12),
                ("perception", 13),
            ],
        }.get(
            ruleset_id,
            [
                ("investigation", 50),
                ("athletics", 50),
                ("occult", 40),
            ],
        )
        return table[min(index, len(table) - 1)]

    def _mock_script(
        self,
        ruleset_id: str,
        node_ids: list[str],
        zones: list[str],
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
        for index, node_id in enumerate(node_ids):
            node_skill, threshold = self._node_skill(ruleset_id, index)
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
                                "to": zones[min(index + 1, len(zones) - 1)],
                            },
                        },
                        {
                            "tool": "resolve_node",
                            "args": {"node_id": node_id, "outcome": "success"},
                        },
                    ],
                }
            )
        return {
            "stages": stages,
            "fallback": f"{element}的线索还在暗处。你可以继续{mechanic}，或向知情者提问。",
        }
