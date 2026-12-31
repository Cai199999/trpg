"""叙事硬检查：抽取状态断言，检查数值/死亡/规则集声明矛盾/物品/时间矛盾。

边界：
- 只做确定性检查，不调用模型；
- 误报优先控制：只匹配明确数字或明确终局措辞；
- 硬矛盾返回 fallback_text，由 GameService 拦截；
- 语义一致性审核是可选第二层，不在这里实现。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# 增减量不是绝对值断言：出现这些词时跳过，避免把“损失 5 点资源”当成当前值断言。
_DELTA_WORDS = (
    "损失",
    "失去",
    "减少",
    "扣除",
    "消耗",
    "回复",
    "恢复",
    "增加",
    "获得",
    "降低",
    "提升",
    "下降",
    "上升",
    "掉",
    "扣",
    "加",
    "减",
)
_DEATH_RE = re.compile(
    r"你(?:的角色)?(?:已经)?(?:当场)?(?:死了|死亡|停止呼吸|气绝身亡)"
)
_EMPTY_INVENTORY_RE = re.compile(r"你的?背包空了|你失去了所有物品|你的?所有道具都没了")
_TIME_RE = re.compile(
    r"过了\s*(?P<count>\d+|[两三四五六七八九十]+)\s*个?\s*(?P<unit>分钟|小时|天)"
)
_NIGHT_RE = re.compile(r"天亮了|第二天|过了整整一夜")
_LOCATION_TERMS_PATH = (
    Path(__file__).resolve().parents[1] / "content/eval/location_terms_zh.json"
)
_LOCATION_TERMS_CACHE: list[str] | None = None


def _load_location_terms() -> list[str]:
    global _LOCATION_TERMS_CACHE
    if _LOCATION_TERMS_CACHE is not None:
        return _LOCATION_TERMS_CACHE
    try:
        data = json.loads(_LOCATION_TERMS_PATH.read_text(encoding="utf-8"))
        terms = [
            str(item).strip()
            for item in data.get("terms") or []
            if str(item).strip()
        ]
    except Exception:
        terms = []
    _LOCATION_TERMS_CACHE = list(dict.fromkeys(terms))
    return _LOCATION_TERMS_CACHE

_CN_NUMBERS = {
    "一": 1,
    "两": 2,
    "二": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
    "十": 10,
}


@dataclass
class ValidationResult:
    assertions: list[dict[str, Any]] = field(default_factory=list)
    issues: list[dict[str, Any]] = field(default_factory=list)
    hard: bool = False
    fallback_text: str = "你停顿了一下，周围的动静仍在继续。"

    def to_payload(self) -> dict[str, Any]:
        return {
            "assertions": list(self.assertions),
            "issues": list(self.issues),
            "hard": self.hard,
        }


def _number(value: str) -> int:
    text = str(value or "").strip()
    if text.isdigit():
        return int(text)
    return _CN_NUMBERS.get(text, 0)


def _is_delta_context(content: str, start: int) -> bool:
    prefix = content[max(0, start - 6) : start]
    return any(word in prefix for word in _DELTA_WORDS)


def _resource_number(
    sheet: dict[str, Any], resource: Any
) -> int | None:
    for path in resource.paths:
        current: Any = sheet
        found = True
        for part in path:
            if isinstance(current, dict) and part in current:
                current = current[part]
            else:
                found = False
                break
        if found:
            if isinstance(current, (int, float)) and not isinstance(current, bool):
                return int(current)
            return None
    return None


def _sheet_number_by_key(
    sheet: dict[str, Any], key: str, spec: Any
) -> int | None:
    resource = next(
        (item for item in spec.resources if item.key == str(key)),
        None,
    )
    return _resource_number(sheet, resource) if resource is not None else None


def _sheet_number(
    sheet: dict[str, Any], field_name: str, spec: Any
) -> int | None:
    key = str(field_name or "").strip().lower()
    resource = next(
        (
            item
            for item in spec.resources
            if any(str(alias).strip().lower() == key for alias in item.aliases)
        ),
        None,
    )
    return _resource_number(sheet, resource) if resource is not None else None


def _resource_patterns(spec: Any) -> tuple[re.Pattern[str] | None, re.Pattern[str] | None]:
    aliases = sorted(
        {
            str(alias)
            for resource in spec.resources
            for alias in resource.aliases
            if str(alias or "").strip()
        },
        key=len,
        reverse=True,
    )
    if not aliases:
        return None, None
    fields = "|".join(re.escape(alias) for alias in aliases)
    number_re = re.compile(
        rf"(?P<field>{fields})\s*"
        r"(?:(?:[:：=]|变成|变为|是|为|只有|只剩|剩下|还有|降到|升到|降至|升至)"
        r"\s*)?"
        r"(?P<value>\d+)",
        re.IGNORECASE,
    )
    point_re = re.compile(
        rf"(?P<value>\d+)\s*点\s*(?P<field>{fields})",
        re.IGNORECASE,
    )
    return number_re, point_re


class NarrationValidator:
    def inspect(
        self,
        text: str,
        *,
        sheet: dict[str, Any],
        state: dict[str, Any],
        run_sheet: dict[str, Any] | None = None,
        clock_min: int | None = None,
        ending: bool = False,
        known_text: str = "",
        ruleset: Any = None,
    ) -> ValidationResult:
        from app.domain.rulesets.spi import narration_validation_spec_for

        content = str(text or "")
        result = ValidationResult()
        spec = narration_validation_spec_for(ruleset)
        number_re, point_re = _resource_patterns(spec)

        # 1) 明确数值断言。
        for pattern in (number_re, point_re):
            if pattern is None:
                continue
            for match in pattern.finditer(content):
                if _is_delta_context(content, match.start()) or any(
                    word in match.group(0) for word in _DELTA_WORDS
                ):
                    continue
                field_name = match.group("field")
                value = int(match.group("value"))
                actual = _sheet_number(sheet, field_name, spec)
                result.assertions.append(
                    {
                        "type": "number",
                        "field": field_name,
                        "value": value,
                        "actual": actual,
                    }
                )
                if actual is not None and value != actual:
                    result.issues.append(
                        {
                            "code": "state.number_mismatch",
                            "severity": "error",
                            "detail": f"{field_name} 叙事为 {value}，实际为 {actual}",
                        }
                    )

        # 2) 死亡/规则集声明的硬矛盾/物品。
        death_value = _sheet_number_by_key(sheet, spec.death_field, spec)
        if _DEATH_RE.search(content) and death_value and death_value > 0:
            result.assertions.append({"type": "death"})
            result.issues.append(
                {
                    "code": "state.death_mismatch",
                    "severity": "error",
                    "detail": spec.death_detail.format(
                        field=str(spec.death_field).upper(), value=death_value
                    ),
                }
            )
        for claim in spec.claims:
            matched = any(
                re.search(pattern, content) for pattern in claim.patterns
            )
            if not matched:
                continue
            actual = _sheet_number_by_key(sheet, claim.field_key, spec)
            if actual is not None and actual > 0:
                result.assertions.append({"type": claim.type})
                result.issues.append(
                    {
                        "code": claim.code,
                        "severity": "error",
                        "detail": claim.detail_template.format(
                            field=str(claim.field_key).upper(), value=actual
                        ),
                    }
                )
        inventory = sheet.get("inventory") or sheet.get("equipment") or []
        if _EMPTY_INVENTORY_RE.search(content) and inventory:
            result.assertions.append({"type": "empty_inventory"})
            result.issues.append(
                {
                    "code": "state.inventory_mismatch",
                    "severity": "error",
                    "detail": f"叙事声称物品清空，但仍有 {len(inventory)} 件",
                }
            )

        # 3) 时间一致性。结局/尾声允许收束到之后的时间（例如离开后
        # 天光泛白），此时剧情时钟不再作为硬矛盾依据。
        clock = int(clock_min or 0)
        if ending:
            # 结局场景词软检查：只提示未在前文/故事场景中建立的地点词，
            # 不硬拦截；由修订流程尝试修正明显场景漂移（如“井口”）。
            established = (
                json.dumps(run_sheet or {}, ensure_ascii=False)
                + "\n"
                + str(known_text or "")
            )
            drift_terms = [
                term
                for term in _load_location_terms()
                if term in content and term not in established
            ]
            if drift_terms:
                result.assertions.append(
                    {"type": "scene_location_drift", "terms": drift_terms}
                )
                result.issues.append(
                    {
                        "code": "scene.location_drift",
                        "severity": "warning",
                        "detail": (
                            "结局叙事出现未在前文/故事场景中建立的地点词："
                            + "、".join(drift_terms[:4])
                        ),
                    }
                )
            result.hard = any(issue["severity"] == "error" for issue in result.issues)
            return result
        for match in _TIME_RE.finditer(content):
            amount = _number(match.group("count"))
            unit = match.group("unit")
            minutes = amount * (60 if unit == "小时" else 1440 if unit == "天" else 1)
            result.assertions.append({"type": "time_jump", "minutes": minutes})
            if minutes >= 180 and clock < minutes:
                result.issues.append(
                    {
                        "code": "time.jump",
                        "severity": "error",
                        "detail": f"叙事推进 {minutes} 分钟，剧本时钟仅 {clock} 分钟",
                    }
                )
        if _NIGHT_RE.search(content) and clock < 300:
            result.assertions.append({"type": "time_jump", "minutes": 300})
            result.issues.append(
                {
                    "code": "time.jump",
                    "severity": "error",
                    "detail": f"叙事声称进入第二天/天亮，剧本时钟仅 {clock} 分钟",
                }
            )

        result.hard = any(issue["severity"] == "error" for issue in result.issues)
        return result
