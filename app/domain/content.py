"""内容包的只读领域模型。

内容包只提供数据，不执行代码。模组全文、预制卡、Mock 脚本、许可信息
都在这里被加载成不可变对象，供应用层与规则引擎使用。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class ModuleData:
    id: str
    title: str
    schema_version: str
    path: str
    duration_min: int
    players: dict[str, int]
    content_rating: str
    data: dict[str, Any]
    mock_script: dict[str, Any] | None = None
    summary: dict[str, Any] = field(default_factory=dict)
    # 预设故事分级：full=完全预设（固定角色阵容），semi=半预设（允许玩家自建角色）。
    preset_tier: str = "semi"


@dataclass(frozen=True)
class PregenData:
    id: str
    name: str
    sheet: dict[str, Any]
    module_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class ContentPack:
    id: str
    version: str
    kind: str
    title: str
    description: str
    root: Path
    ruleset_id: str
    supported_versions: tuple[str, ...]
    character_schemas: dict[str, str]
    license: dict[str, Any]
    character_schema: dict[str, Any]
    run_sheet_schema: dict[str, Any]
    mechanics: dict[str, Any]
    allowed_tools: tuple[str, ...]
    modules: dict[str, ModuleData]
    pregens: dict[str, PregenData]
    manifest: dict[str, Any]
    # 规则集/内容包级道具策略：容量等；缺省时回退全局 settings。
    item_policy: dict[str, Any] = field(default_factory=dict)

    def module(self, module_id: str) -> ModuleData:
        try:
            return self.modules[module_id]
        except KeyError as exc:
            raise KeyError(f"内容包 {self.id} 不存在模组：{module_id}") from exc

    def pregen(self, pregen_id: str) -> PregenData:
        try:
            return self.pregens[pregen_id]
        except KeyError as exc:
            raise KeyError(f"内容包 {self.id} 不存在预制卡：{pregen_id}") from exc
