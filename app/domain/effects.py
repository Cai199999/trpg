"""效果提议、裁决与显示的数据结构。

边界：
- 这里只描述“提议 / 裁决 / 显示”，不碰数据库；
- 数值可以固定，也可以是骰子表达式；
- 使用前显示定义形式，结算后才写成具体数值；
- 状态写入、事件落库由应用层（EffectService）负责。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

# 当前 P0.1 支持的操作；grant/revoke 预留给特质，暂不直接落属性。
EFFECT_OPS = frozenset({"add", "set", "clamp", "grant", "revoke"})
EFFECT_SCOPES = frozenset({"adventure", "permanent"})


def _signed(value: int) -> str:
    return f"+{value}" if value >= 0 else str(value)


def _signed_expr(expr: str) -> str:
    text = str(expr or "").strip()
    return text if text.startswith("-") else f"+{text}"


def _display_amount(value: int | None, value_expr: str | None) -> str:
    if value_expr:
        return str(value_expr)
    return str(int(value or 0))


@dataclass(frozen=True)
class EffectChange:
    """一条属性/特质变更提议。"""

    path: str
    op: str
    value: int | None = None
    value_expr: str | None = None
    reason: str = ""
    scope: str = "adventure"
    stacking: str = "stack"

    def display(self) -> str:
        """使用/触发前展示给用户的定义形式。"""
        if self.op == "add":
            if self.value_expr:
                return _signed_expr(self.value_expr)
            return _signed(int(self.value or 0))
        if self.op == "set":
            return f"设为 {_display_amount(self.value, self.value_expr)}"
        if self.op == "clamp":
            return f"不超过 {_display_amount(self.value, self.value_expr)}"
        if self.op == "grant":
            return f"获得 {self.value if self.value is not None else self.value_expr}"
        if self.op == "revoke":
            return f"移除 {self.value if self.value is not None else self.value_expr}"
        return f"{self.op} {self.value if self.value is not None else self.value_expr}"

    def to_payload(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["display"] = self.display()
        return payload


@dataclass(frozen=True)
class EffectProposal:
    """LLM / 引擎提出的一次变更申请。"""

    proposal_id: str
    changes: tuple[EffectChange, ...] = ()
    source_type: str = "llm_tool"
    source_id: str = ""
    target_type: str = "character"
    target_id: str = ""
    turn_id: str = ""
    idempotency_key: str = ""

    def to_payload(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["changes"] = [change.to_payload() for change in self.changes]
        return payload


@dataclass(frozen=True)
class EffectVerdict:
    """裁决结果：接受 / 拒绝 / 修正。"""

    proposal_id: str
    status: str
    applied: tuple[dict[str, Any], ...] = ()
    rejected: tuple[dict[str, Any], ...] = ()
    reason: str = ""
    event_ids: tuple[int, ...] = ()

    def to_payload(self) -> dict[str, Any]:
        return asdict(self)


def display_after(
    field_name: str,
    before: int,
    after: int,
    *,
    rolls: list[int] | None = None,
    total: int | None = None,
) -> str:
    """结算后展示：同时给出掷值与实际生效值。"""
    delta = after - before
    core = f"{field_name} {before}→{after}（实际 {_signed(delta)}）"
    if rolls is not None and total is not None:
        return f"掷出 {total}，{core}"
    return core


def proposal_from_payload(
    payload: dict[str, Any],
    *,
    proposal_id: str,
    turn_id: str = "",
) -> EffectProposal:
    """把工具参数转成 EffectProposal；保持简单、可测试。"""
    changes: list[EffectChange] = []
    for raw in payload.get("changes") or []:
        if not isinstance(raw, dict):
            continue
        changes.append(
            EffectChange(
                path=str(raw.get("path") or ""),
                op=str(raw.get("op") or "add"),
                value=int(raw["value"]) if raw.get("value") is not None else None,
                value_expr=(str(raw["value_expr"]) if raw.get("value_expr") else None),
                reason=str(raw.get("reason") or ""),
                scope=str(raw.get("scope") or "adventure"),
                stacking=str(raw.get("stacking") or "stack"),
            )
        )
    return EffectProposal(
        proposal_id=proposal_id,
        changes=tuple(changes),
        source_type=str(payload.get("source_type") or "llm_tool"),
        source_id=str(payload.get("source_id") or ""),
        target_type=str(payload.get("target_type") or "character"),
        target_id=str(payload.get("target_id") or ""),
        turn_id=turn_id,
        idempotency_key=str(payload.get("idempotency_key") or ""),
    )
