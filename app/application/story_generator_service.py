"""标签驱动故事生成：没有官方预设时，用元素/风格/机制标签生成 3 节点短局。

生成结果是标准 run sheet，后续可被 StoryService 实例化、被 Agent 用作锚点。
"""

from __future__ import annotations

import secrets
from typing import Any

from app.domain.tags import TAG_LOOKUP, tag_labels, tags_by_category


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
        elements = tags_by_category(selected, "element") or [
            {"label": "悬疑", "prompt": "线索与反转"}
        ]
        styles = tags_by_category(selected, "style") or [
            {"label": "黑暗", "prompt": "压抑与代价"}
        ]
        mechanics = tags_by_category(selected, "mechanic") or [
            {"label": "调查", "prompt": "线索搜集"}
        ]
        element_label = elements[0]["label"]
        style_label = styles[0]["label"]
        mechanic_label = mechanics[0]["label"]
        element_prompt = elements[0].get("prompt", element_label)
        mechanic_prompt = mechanics[0].get("prompt", mechanic_label)

        story_title = title or f"{element_label}·{mechanic_label}"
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
            key_nodes.append(
                {
                    "id": node_id,
                    "title": node_titles[index],
                    "scene_id": zones[index],
                    "recommended_capabilities": [
                        {
                            "any_of": [
                                {"skill": "investigation", "gte": 50},
                                {"skill": "spot_hidden", "gte": 50},
                                {"skill": "perception", "gte": 50},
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
                {"id": "start", "name": "入口", "kind": "town", "visible": True},
                {"id": "clue", "name": "线索点", "kind": "event", "visible": False},
                {"id": "final", "name": "终局", "kind": "event", "visible": False},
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
            if ruleset_id == "coc7e":
                check = {
                    "tool": "coc_check",
                    "args": {
                        "kind": "skill",
                        "skill": ["spot_hidden", "psychology", "occult"][index],
                        "difficulty": "regular",
                    },
                }
            elif ruleset_id == "dnd5e_srd":
                check = {
                    "tool": "dnd_check",
                    "args": {
                        "kind": "skill",
                        "skill": ["investigation", "insight", "perception"][index],
                        "dc": [12, 13, 14][index],
                    },
                }
            else:
                check = {
                    "tool": "check_skill",
                    "args": {
                        "skill": ["investigation", "athletics", "occult"][index],
                        "dc": [50, 50, 40][index],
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
