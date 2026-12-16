"""叙事关键帧：情节、角色状态、视角与约束的统一 schema 与确定性校验。

边界：
- 关键帧只读 run_sheet / state / context，不修改游戏状态；
- 允许生成新情节与新事实（不启用“不许新增重大情节”限制）；
- 保留“不许覆写已确认事实/状态”，但具体覆盖检查优先由工具与验证器完成；
- 校验只产出台账/快照级别的告警，不阻断合法玩家行动。
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

KEYFRAME_SCHEMA_VERSION = "narrative_keyframe.v1"
KEYFRAME_VERSION = 1

VALID_PRESSURES = ("low", "normal", "high")
_DEFAULT_FORBIDDEN_REVEALS = (
    "gm_truth",
    "未发现线索原文",
    "其他角色的 secret_line",
    "未发生的后续节点内容",
)
_SINGULAR_YOU = re.compile(r"(?<!你)你(?!们)")


def _canonical_hash(payload: dict[str, Any]) -> str:
    raw = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def enrich_scene_keyframe(
    raw: dict[str, Any] | None,
    *,
    phase: str,
    visibility: str = "table",
    max_chars: int | None = None,
) -> dict[str, Any]:
    """给场景关键帧补齐 schema、视角、约束与可回放 hash。"""
    frame = dict(raw or {})
    pressure = str(frame.get("pressure") or "normal").strip().lower()
    if pressure not in VALID_PRESSURES:
        pressure = "normal"
    visible = str(visibility or "table")
    if phase == "ending":
        mode = "ending"
    elif visible.startswith(("player:", "member:")):
        mode = "private"
    elif visible.startswith("scene:"):
        mode = "solo"
    elif visible != "table":
        mode = "private"
    else:
        mode = "public"
    pronoun_rule = (
        "公开叙事统一用“你们”，不用单数“你”"
        if mode in {"public", "ending"}
        else "私密/单人/暗线视角可用单数“你”，不进入公开频道"
    )
    closing_rule = str(frame.get("closing_rule") or "")
    constraints: dict[str, Any] = {
        "no_overwrite": True,
        "allow_new_plot": True,
        "allow_new_plot_note": (
            "允许生成新情节；新事实由工具/台账记录来源与状态"
        ),
        "pressure": pressure,
        "max_chars": int(max_chars) if max_chars else None,
        "closing_rule": closing_rule,
        "forbidden_reveals": list(
            frame.get("forbidden_reveals") or _DEFAULT_FORBIDDEN_REVEALS
        ),
    }
    frame.update(
        {
            "schema_version": KEYFRAME_SCHEMA_VERSION,
            "keyframe_version": KEYFRAME_VERSION,
            "pressure": pressure,
            "node_id": str(frame.get("node_id") or ""),
            "viewpoint": {
                "phase": str(phase or ""),
                "visibility": visible,
                "mode": mode,
                "pronoun_rule": pronoun_rule,
            },
            "constraints": constraints,
            "source": {
                "derived_from": ["run_sheet", "state", "context"],
                "node_id": str(frame.get("node_id") or ""),
                "scene_id": str(frame.get("scene_id") or ""),
            },
        }
    )
    hash_payload = {key: value for key, value in frame.items() if key != "keyframe_hash"}
    frame["keyframe_hash"] = _canonical_hash(hash_payload)
    return frame


def validate_keyframe(keyframe: dict[str, Any] | None) -> list[dict[str, Any]]:
    """检查关键帧结构自身是否完整；不检查叙事文本。"""
    issues: list[dict[str, Any]] = []
    if not isinstance(keyframe, dict) or not keyframe:
        return [
            {
                "code": "keyframe.schema_missing",
                "severity": "warning",
                "detail": "关键帧为空或不是对象",
                "evidence": {},
            }
        ]
    required = (
        "schema_version",
        "keyframe_version",
        "location",
        "viewpoint",
        "constraints",
    )
    missing = [field for field in required if not keyframe.get(field)]
    if missing:
        issues.append(
            {
                "code": "keyframe.schema_incomplete",
                "severity": "warning",
                "detail": "关键帧缺少字段：" + "、".join(missing),
                "evidence": {"missing": missing},
            }
        )
    pressure = str(
        keyframe.get("pressure")
        or ((keyframe.get("constraints") or {}).get("pressure"))
        or ""
    ).lower()
    if pressure not in VALID_PRESSURES:
        issues.append(
            {
                "code": "keyframe.invalid_pressure",
                "severity": "warning",
                "detail": f"未知场景压力：{pressure or '空'}",
                "evidence": {"pressure": pressure},
            }
        )
    beats = keyframe.get("beats")
    if not isinstance(beats, dict):
        issues.append(
            {
                "code": "keyframe.invalid_beats",
                "severity": "warning",
                "detail": "关键帧缺少节点拍数",
                "evidence": {"beats": beats},
            }
        )
    constraints = keyframe.get("constraints")
    if isinstance(constraints, dict) and not constraints.get("no_overwrite", False):
        issues.append(
            {
                "code": "keyframe.no_overwrite_disabled",
                "severity": "info",
                "detail": "关键帧未声明 no_overwrite",
                "evidence": {},
            }
        )
    return issues


def evaluate_keyframe(
    keyframe: dict[str, Any] | None,
    narrative: str,
    *,
    missing_required_facts: list[str] | None = None,
    ending: bool = False,
) -> list[dict[str, Any]]:
    """确定性检查关键帧约束与最终叙事是否一致；只做告警，不改写文本。"""
    issues = validate_keyframe(keyframe)
    if not isinstance(keyframe, dict):
        return issues
    text = str(narrative or "").strip()
    constraints = keyframe.get("constraints")
    if not isinstance(constraints, dict):
        constraints = {}
    max_chars = constraints.get("max_chars")
    if max_chars:
        limit = int(max_chars)
        if limit > 0 and len(text) > limit:
            issues.append(
                {
                    "code": "keyframe.length_exceeded",
                    "severity": "warning",
                    "detail": f"叙事 {len(text)} 字超过关键帧上限 {limit} 字",
                    "evidence": {"chars": len(text), "max_chars": limit},
                }
            )
    closing_rule = str(
        constraints.get("closing_rule") or keyframe.get("closing_rule") or ""
    )
    if (
        not ending
        and "开放问句" in closing_rule
        and text
        and not text.endswith(("？", "?"))
    ):
        issues.append(
            {
                "code": "keyframe.closing_rule",
                "severity": "warning",
                "detail": "常规回合结尾没有开放问句",
                "evidence": {"tail": text[-20:]},
            }
        )
    if missing_required_facts:
        issues.append(
            {
                "code": "keyframe.required_fact_missing",
                "severity": "warning",
                "detail": "叙事缺少本节点必需事实："
                + "；".join(str(item) for item in missing_required_facts[:4]),
                "evidence": {
                    "missing": [
                        str(item) for item in missing_required_facts[:8]
                    ]
                },
            }
        )
    viewpoint = keyframe.get("viewpoint")
    if (
        isinstance(viewpoint, dict)
        and str(viewpoint.get("mode") or "") == "public"
        and _SINGULAR_YOU.search(text)
    ):
        issues.append(
            {
                "code": "keyframe.pronoun_violation",
                "severity": "warning",
                "detail": "公开关键帧叙事出现单数“你”",
                "evidence": {},
            }
        )
    return issues
