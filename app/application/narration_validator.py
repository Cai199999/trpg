"""叙事硬检查：抽取状态断言，检查数值/死亡/疯狂/物品/时间矛盾。

边界：
- 只做确定性检查，不调用模型；
- 误报优先控制：只匹配明确数字或明确终局措辞；
- 硬矛盾返回 fallback_text，由 GameService 拦截；
- 语义一致性审核是可选第二层，不在这里实现。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

_NUMBER_RE = re.compile(
    r"(?P<field>hp|mp|san|幸运|理智|生命值?)\s*"
    r"(?:(?:[:：=]|变成|变为|是|为|只有|只剩|剩下|还有|降到|升到|降至|升至)"
    r"\s*)?"
    r"(?P<value>\d+)",
    re.IGNORECASE,
)
_NUMBER_POINT_RE = re.compile(
    r"(?P<value>\d+)\s*点\s*(?P<field>hp|mp|san|幸运|理智|生命值?)",
    re.IGNORECASE,
)
# 增减量不是绝对值断言：出现这些词时跳过，避免把“损失 5 点理智”当成当前 SAN。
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
_INSANE_RE = re.compile(r"你(?:已经)?(?:彻底疯了|陷入永久疯狂|永久疯狂)")
_EMPTY_INVENTORY_RE = re.compile(r"你的?背包空了|你失去了所有物品|你的?所有道具都没了")
_TIME_RE = re.compile(
    r"过了\s*(?P<count>\d+|[两三四五六七八九十]+)\s*个?\s*(?P<unit>分钟|小时|天)"
)
_NIGHT_RE = re.compile(r"天亮了|第二天|过了整整一夜")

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


def _sheet_number(sheet: dict[str, Any], field_name: str) -> int | None:
    key = field_name.lower()
    derived = sheet.get("derived") or {}
    if key == "hp":
        value = derived.get("hp", sheet.get("hp"))
    elif key == "mp":
        value = derived.get("mp", sheet.get("mp"))
    elif key in {"san", "理智"}:
        value = derived.get("san", sheet.get("sanity", sheet.get("san")))
    elif key in {"幸运", "luck"}:
        value = sheet.get("luck")
    elif key in {"生命", "生命值"}:
        value = derived.get("hp", sheet.get("hp"))
    else:
        value = None
    return int(value) if isinstance(value, (int, float)) else None


class NarrationValidator:
    def inspect(
        self,
        text: str,
        *,
        sheet: dict[str, Any],
        state: dict[str, Any],
        run_sheet: dict[str, Any] | None = None,
        clock_min: int | None = None,
    ) -> ValidationResult:
        content = str(text or "")
        result = ValidationResult()

        # 1) 明确数值断言。
        for pattern in (_NUMBER_RE, _NUMBER_POINT_RE):
            for match in pattern.finditer(content):
                if _is_delta_context(content, match.start()) or any(
                    word in match.group(0) for word in _DELTA_WORDS
                ):
                    continue
                field_name = match.group("field")
                value = int(match.group("value"))
                actual = _sheet_number(sheet, field_name)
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

        # 2) 死亡/疯狂/物品。
        hp = _sheet_number(sheet, "hp")
        if _DEATH_RE.search(content) and hp and hp > 0:
            result.assertions.append({"type": "death"})
            result.issues.append(
                {
                    "code": "state.death_mismatch",
                    "severity": "error",
                    "detail": f"叙事声称死亡，但 HP={hp}",
                }
            )
        san = _sheet_number(sheet, "san")
        if _INSANE_RE.search(content) and san and san > 0:
            result.assertions.append({"type": "permanent_madness"})
            result.issues.append(
                {
                    "code": "state.insanity_mismatch",
                    "severity": "error",
                    "detail": f"叙事声称永久疯狂，但 SAN={san}",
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

        # 3) 时间一致性。
        clock = int(clock_min or 0)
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
