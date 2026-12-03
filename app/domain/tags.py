"""故事标签目录。

按常见 TRPG 题材/风格/机制整理，不绑定灯塔或第十三声钟等单模组。
标签同时用于房间筛选、生成故事锚点和 Agent 提示。
"""

from __future__ import annotations

from typing import Any

TAG_CATALOG: dict[str, list[dict[str, str]]] = {
    "element": [
        {
            "id": "cosmic_horror",
            "label": "宇宙恐怖",
            "prompt": "不可名状的存在与理智危机",
        },
        {"id": "fantasy", "label": "奇幻", "prompt": "剑与魔法、古老遗迹与异族"},
        {"id": "mystery", "label": "悬疑", "prompt": "线索、秘密与反转"},
        {"id": "urban_legend", "label": "都市怪谈", "prompt": "现代城市里的异常传闻"},
        {"id": "cyberpunk", "label": "赛博朋克", "prompt": "霓虹、义体与巨型企业"},
        {"id": "steampunk", "label": "蒸汽朋克", "prompt": "蒸汽机械与维多利亚风格"},
        {"id": "wasteland", "label": "废土", "prompt": "灾后世界与资源匮乏"},
        {"id": "republic", "label": "民国", "prompt": "旧上海、雨夜与家国往事"},
        {"id": "wuxia", "label": "武侠", "prompt": "江湖恩怨与门派对决"},
        {"id": "xianxia", "label": "仙侠", "prompt": "修行、洞天与因果"},
        {"id": "ocean", "label": "海洋", "prompt": "孤岛、风暴与深海"},
        {"id": "snow", "label": "雪原", "prompt": "极寒、封闭与求生"},
        {"id": "castle", "label": "古堡", "prompt": "古老宅邸与家族秘密"},
        {"id": "train", "label": "列车", "prompt": "封闭车厢与旅途谜案"},
        {"id": "campus", "label": "校园", "prompt": "青春、社团与隐藏规则"},
        {"id": "court", "label": "宫廷", "prompt": "权谋、礼仪与暗流"},
        {"id": "occult", "label": "神秘学", "prompt": "仪式、符号与禁忌知识"},
        {
            "id": "cult",
            "label": "邪教",
            "prompt": "虚构的秘密教团与禁忌仪式，不指向现实组织",
        },
        {"id": "asylum", "label": "疗养院", "prompt": "封闭机构与失控记录"},
        {"id": "ancient_relic", "label": "远古遗物", "prompt": "不该被唤醒的旧物"},
        {"id": "dreamlands", "label": "梦境", "prompt": "梦与现实的边界"},
        {"id": "1920s", "label": "1920 年代", "prompt": "爵士时代、旧宅与调查员"},
        {"id": "dungeon", "label": "地城", "prompt": "地下遗迹、陷阱与怪物"},
        {"id": "myth", "label": "神话", "prompt": "古老神系与英雄传说"},
    ],
    "style": [
        {"id": "dark", "label": "黑暗", "prompt": "压抑、代价与灰色选择"},
        {"id": "light", "label": "轻松", "prompt": "幽默、温暖与低压力"},
        {"id": "epic", "label": "史诗", "prompt": "宏大目标与命运感"},
        {"id": "fast", "label": "快节奏", "prompt": "短场景、强冲突"},
        {"id": "slow", "label": "慢热", "prompt": "铺垫、氛围与人物关系"},
        {"id": "character_driven", "label": "角色驱动", "prompt": "围绕角色动机与关系"},
        {"id": "sandbox", "label": "沙盒", "prompt": "多路径、高自由度"},
    ],
    "mechanic": [
        {"id": "investigation", "label": "调查", "prompt": "线索搜集与推理"},
        {"id": "combat", "label": "战斗", "prompt": "冲突与战术"},
        {"id": "puzzle", "label": "解谜", "prompt": "机关、密码与逻辑"},
        {"id": "social", "label": "社交", "prompt": "谈判、说服与关系"},
        {"id": "stealth", "label": "潜行", "prompt": "潜入、躲避与风险"},
        {"id": "survival", "label": "生存", "prompt": "资源、环境与压力"},
        {"id": "chase", "label": "追逐", "prompt": "动态追逐与逃脱"},
        {"id": "horror", "label": "恐怖", "prompt": "恐惧、未知与压迫感"},
        {"id": "sanity", "label": "理智", "prompt": "精神压力与认知危机"},
        {"id": "resource", "label": "资源管理", "prompt": "有限资源与取舍"},
    ],
}

TAG_LOOKUP: dict[str, dict[str, str]] = {
    tag["id"]: {**tag, "category": category}
    for category, tags in TAG_CATALOG.items()
    for tag in tags
}

# 每种模式只展示贴合该规则书气质的标签；其余题材放到自定义。
_TAGS_BY_MODE: dict[str, dict[str, list[str]]] = {
    "coc": {
        "element": [
            "cosmic_horror",
            "mystery",
            "occult",
            "cult",
            "asylum",
            "ancient_relic",
            "dreamlands",
            "1920s",
            "sea",
            "snow",
            "castle",
        ],
        "style": ["dark", "slow", "character_driven", "epic"],
        "mechanic": [
            "investigation",
            "sanity",
            "horror",
            "social",
            "puzzle",
            "chase",
            "survival",
        ],
    },
    "dnd": {
        "element": [
            "fantasy",
            "dungeon",
            "castle",
            "wasteland",
            "ocean",
            "snow",
            "court",
            "myth",
        ],
        "style": ["epic", "light", "fast", "sandbox", "character_driven"],
        "mechanic": [
            "combat",
            "investigation",
            "social",
            "stealth",
            "survival",
            "puzzle",
            "chase",
        ],
    },
    "custom": {
        # 邪教标签只保留给 CoC，自定义不再出现。
        "element": [tag["id"] for tag in TAG_CATALOG["element"] if tag["id"] != "cult"],
        "style": [tag["id"] for tag in TAG_CATALOG["style"]],
        "mechanic": [tag["id"] for tag in TAG_CATALOG["mechanic"]],
    },
}


def catalog_for_mode(mode: str) -> dict[str, list[dict[str, str]]]:
    allowed = _TAGS_BY_MODE.get(mode, _TAGS_BY_MODE["custom"])
    return {
        category: [
            tag for tag in TAG_CATALOG[category] if tag["id"] in allowed[category]
        ]
        for category in TAG_CATALOG
    }


def tag_labels(tags: list[str]) -> list[str]:
    return [TAG_LOOKUP.get(tag, {"label": tag})["label"] for tag in tags]


def tags_by_category(tags: list[str], category: str) -> list[dict[str, str]]:
    return [
        TAG_LOOKUP[tag]
        for tag in tags
        if tag in TAG_LOOKUP and TAG_LOOKUP[tag]["category"] == category
    ]


def catalog_payload(mode: str = "custom") -> dict[str, Any]:
    return {
        "catalog": catalog_for_mode(mode),
        "categories": [
            {"id": "element", "label": "元素"},
            {"id": "style", "label": "风格"},
            {"id": "mechanic", "label": "机制"},
        ],
    }
