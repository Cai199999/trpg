"""自定义 d100 v2：同一引擎家族的新版本占位。

第一版重点是“规则可更新”：
- v1/v2 同时注册、可并存；
- 房间绑定版本，旧房间不随默认版本变化；
- v2 的机制差异后续由内容包 mechanics 配置驱动。
"""

from __future__ import annotations

from dataclasses import replace

from app.rulesets.custom_d100.v1 import V1_DESCRIPTOR, CustomD100V1

V2_DESCRIPTOR = replace(
    V1_DESCRIPTOR,
    name="自定义 d100（新版）",
    version="2.0",
    engine_key="custom_d100_v2",
    character_schema_version="2.0",
)


class CustomD100V2(CustomD100V1):
    descriptor = V2_DESCRIPTOR
