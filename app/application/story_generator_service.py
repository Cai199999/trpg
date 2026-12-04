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

        # 6 个节点：入口 → 调查/人物双线 → 汇合 → 深处 → 终局抉择。
        # 单局实际经过 5 个节点，另一条支线作为重玩差异。
        node_specs = [
            {
                "id": "kn_01",
                "title": f"引子：{element_label}",
                "zone": "start",
                # 引子解决后移动到现场，地图揭示第一个隐藏区域。
                "move_zone": "clue",
                "skill_index": 0,
                "guidance": f"先确认{element_label}留下的第一处痕迹。",
            },
            {
                "id": "kn_02a",
                "title": f"调查线：{mechanic_label}",
                "zone": "clue",
                "skill_index": 1,
                "guidance": f"沿着{mechanic_label}追查现场证据。",
            },
            {
                "id": "kn_02b",
                "title": "人物线：知情者",
                "zone": "social",
                "skill_index": 2,
                "guidance": "从活人嘴里撬出他们不愿说的部分。",
            },
            {
                "id": "kn_03",
                "title": f"汇合：{element_label}的阴影",
                "zone": "clue2",
                "skill_index": 2,
                "guidance": f"两条线索在这里汇合，{element_label}的轮廓开始清晰。",
            },
            {
                "id": "kn_04",
                "title": f"深处：{element_label}的源头",
                "zone": "deep",
                "skill_index": 3,
                "guidance": "再往前就没有退路了，源头就在下面。",
            },
            {
                "id": "kn_05",
                "title": f"终局：{element_label}的抉择",
                "zone": "final",
                "skill_index": 4,
                "guidance": "你必须决定如何结束这一切：封印、摧毁，还是离开。",
            },
        ]

        def link(
            to: str,
            *,
            kind: str,
            bridge: str,
            condition: str,
            keywords: list[str] | None = None,
        ) -> dict[str, Any]:
            data: dict[str, Any] = {
                "to": to,
                "kind": kind,
                "bridge": bridge,
                "condition": condition,
            }
            if keywords:
                data["keywords"] = keywords
            return data

        node_specs[0]["links"] = [
            link(
                "kn_02a",
                kind="clue",
                bridge="你决定先检查现场",
                condition="kn_01_resolved",
                keywords=["调查", "现场", "痕迹", "搜索", "观察", "检查", "线索"],
            ),
            link(
                "kn_02b",
                kind="social",
                bridge="你决定先从人入手",
                condition="kn_01_resolved",
                keywords=["问", "打听", "交谈", "询问", "知情", "对话"],
            ),
            link(
                "kn_02a",
                kind="clue",
                bridge="线索把你推向现场",
                condition="kn_01_resolved",
            ),
        ]
        node_specs[1]["links"] = [
            link(
                "kn_03",
                kind="clue",
                bridge="现场证据指向阴影汇合处",
                condition="kn_02a_resolved",
            )
        ]
        node_specs[1]["flags_by_outcome"] = {
            "success": ["route_clue"],
            "critical_success": ["route_clue", "sharp_eye"],
            "failure": ["route_clue_cost"],
            "critical_failure": ["route_clue_cost"],
        }
        node_specs[2]["links"] = [
            link(
                "kn_03",
                kind="social",
                bridge="知情者把你带到阴影汇合处",
                condition="kn_02b_resolved",
            )
        ]
        node_specs[2]["flags_by_outcome"] = {
            "success": ["route_ally"],
            "critical_success": ["route_ally", "trusted_ally"],
            "failure": ["route_ally_cost"],
            "critical_failure": ["route_ally_cost"],
        }
        node_specs[3]["links"] = [
            link(
                "kn_04",
                kind="clue",
                bridge="汇合的线索指向更深处",
                condition="kn_03_resolved",
            )
        ]
        node_specs[4]["links"] = [
            link(
                "kn_05",
                kind="clue",
                bridge="源头就在最后的门前",
                condition="kn_04_resolved",
            )
        ]
        node_specs[5]["links"] = []
        node_specs[4]["flags_by_outcome"] = {
            "success": ["knows_truth"],
            "critical_success": ["knows_truth", "full_truth"],
        }
        node_specs[5]["flags_by_outcome"] = {
            "success": ["made_choice"],
            "failure": ["made_choice", "paid_price"],
        }

        clues = [
            {
                "id": "clue_01",
                "text": f"现场的痕迹指向{element_label}的核心秘密。",
                "node_id": "kn_01",
            },
            {
                "id": "clue_02a",
                "text": f"通过{mechanic_label}，你拿到了一条关键证据。",
                "node_id": "kn_02a",
            },
            {
                "id": "clue_02b",
                "text": "知情者说漏了嘴，提到一个不该存在的地点。",
                "node_id": "kn_02b",
            },
            {
                "id": "clue_03",
                "text": f"两条线索汇合，{element_label}的阴影有了具体的形状。",
                "node_id": "kn_03",
            },
            {
                "id": "clue_04",
                "text": f"你在深处找到了{element_label}的源头。",
                "node_id": "kn_04",
            },
            {
                "id": "clue_05",
                "text": "最后的门前摆着几种选择，每一种都要付出代价。",
                "node_id": "kn_05",
            },
        ]

        key_nodes = []
        for spec in node_specs:
            node_skill, threshold = self._node_skill(ruleset_id, spec["skill_index"])
            key_nodes.append(
                {
                    "id": spec["id"],
                    "title": spec["title"],
                    "scene_id": spec["zone"],
                    "recommended_capabilities": [
                        {
                            "any_of": [
                                {"skill": node_skill, "gte": threshold},
                            ]
                        }
                    ],
                    "links": spec.get("links", []),
                    "flags_by_outcome": spec.get("flags_by_outcome", {}),
                    "guidance": {
                        "story": spec["guidance"],
                        "standard": f"需要{mechanic_label}或调查能力推进。",
                        "hardcore": "失败会带来资源或剧情代价。",
                    },
                }
            )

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
                "condition": {"all": ["outcome:success", "flag:route_ally"]},
                "summary": f"在知情者的帮助下，你控制住了{element_label}。",
                "epilogue": "你们一起走出阴影，但都清楚代价还在。",
            },
            {
                "id": "ending_true",
                "condition": {"all": ["outcome:success", "clues>=5"]},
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
                "summary": f"你没能解决{element_label}，代价留了下来。",
                "epilogue": "你带着未完成的线索离开了这里。",
            },
        ]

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
                    "name": "现场",
                    "kind": "event",
                    "visible": False,
                    "detail": f"与{mechanic_label}有关的现场。",
                },
                {
                    "id": "social",
                    "name": "知情者所在",
                    "kind": "event",
                    "visible": False,
                    "detail": "知情者在这里等你开口。",
                },
                {
                    "id": "clue2",
                    "name": "汇合处",
                    "kind": "event",
                    "visible": False,
                    "detail": f"{element_label}的阴影在这里变得清晰。",
                },
                {
                    "id": "deep",
                    "name": "深处",
                    "kind": "event",
                    "visible": False,
                    "detail": f"{element_label}源头的入口。",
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
            "endings": endings,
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
