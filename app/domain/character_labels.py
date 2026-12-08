"""属性英文缩写与中文大意，用于角色面板与创建表单。"""

from __future__ import annotations

COC_CHARACTERISTIC_LABELS = {
    "str": "力量",
    "con": "体质",
    "siz": "体型",
    "dex": "敏捷",
    "app": "外貌",
    "int": "智力",
    "pow": "意志",
    "edu": "教育",
}

DND_ABILITY_LABELS = {
    "str": "力量",
    "dex": "敏捷",
    "con": "体质",
    "int": "智力",
    "wis": "感知",
    "cha": "魅力",
}

CUSTOM_ATTRIBUTE_LABELS = {
    "str": "力量",
    "dex": "敏捷",
    "int": "智力",
    "con": "体质",
    "cha": "魅力",
}

# 性别是可选项；空值表示不指定。
GENDER_OPTIONS = (
    {"value": "", "label": "不指定"},
    {"value": "男", "label": "男"},
    {"value": "女", "label": "女"},
    {"value": "其他", "label": "其他"},
)
