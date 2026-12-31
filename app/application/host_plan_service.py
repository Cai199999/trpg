"""对局主持 Agent 的规划辅助服务（Stage 3 拆分）。

负责：
- 规划重试判断与重试提示；
- 同回合公开/暗骰去重与角色卡目标值评分；
- 规划角色（当前行动者/同队角色）角色卡查找。

不直接调用 LLM，不写数据库结构；由 GameService 委托。
"""

from __future__ import annotations

from typing import Any


class HostPlanService:
    RETRYABLE_TOOL_ERROR_MARKERS = (
        "工具参数非法",
        "缺少检定技能",
        "未知属性",
        "未知检定意图",
        "只能使用",
        "未登记技能",
        "技能已删除",
        "当前规则不允许工具",
    )

    def __init__(self, repo: Any) -> None:
        self.repo = repo

    def should_retry_plan(self, tool_results: list[dict[str, Any]]) -> bool:
        """全轮工具都失败且属于可修复的参数/规则错误时，允许重规划一次。"""
        if not tool_results or any(result.get("ok") for result in tool_results):
            return False
        for result in tool_results:
            error = str(result.get("error") or "")
            if any(
                marker in error
                for marker in self.RETRYABLE_TOOL_ERROR_MARKERS
            ):
                return True
        return False

    @staticmethod
    def plan_retry_hint(tool_results: list[dict[str, Any]]) -> str:
        lines = ["上一轮工具调用全部失败："]
        for result in tool_results[:5]:
            lines.append(
                f"- {result.get('tool')}: {result.get('error') or '未知错误'}"
            )
        lines.append(
            "请重新给出本回合的工具调用；若无需工具则输出空数组。"
            "必须遵守工具 schema：ask_player 需要 question，"
            "检定工具需要合法的技能/属性参数与目标值。"
        )
        return "\n".join(lines)

    def check_sheet_for_actor(
        self, ctx: Any, actor: Any
    ) -> dict[str, Any]:
        """发言/检定角色可能是队伍中的任意真人或 AI；找不到时回退当前行动者。"""
        from app.domain.rulesets.spi import active_sheet_for

        key = str(actor or "").strip()
        if not key:
            return active_sheet_for(ctx.room_character)
        for member in self.repo.list_members(ctx.session, ctx.room.id):
            room_character = self.repo.get_room_character_for_member(
                ctx.session, ctx.room.id, member.id
            )
            if room_character is None:
                continue
            sheet = active_sheet_for(room_character)
            name = str(sheet.get("name") or "")
            if key in {str(member.id), str(member.profile_id or ""), name} or (
                key.lower() == name.lower()
            ):
                return sheet
        return active_sheet_for(ctx.room_character)

    def dedupe_check_calls(
        self, calls: list[dict[str, Any]], ctx: Any
    ) -> list[dict[str, Any]]:
        """同一回合只保留一次公开检定和一次暗骰，并选评分最高的那个。

        规则集通过 SPI 钩子声明哪些工具属于检定以及评分/隐藏桶，内核不感知规则名词。
        """
        if not isinstance(calls, list):
            return calls
        from app.domain.rulesets.spi import resolve_planned_check

        ruleset = getattr(ctx, "ruleset", None)
        resolved_calls: list[tuple[int, dict[str, Any], dict[str, Any] | None]] = []
        best: dict[str, tuple[int, int, dict[str, Any]]] = {}
        for index, call in enumerate(calls):
            tool = str(call.get("tool") or "")
            args = dict(call.get("args") or {})
            sheet = self.check_sheet_for_actor(ctx, args.get("actor"))
            info = resolve_planned_check(
                ruleset, tool, sheet, args, getattr(ctx, "action", "")
            )
            resolved_calls.append((index, call, info))
            if info is None:
                continue
            bucket = str(info.get("bucket") or "public")
            candidate = (int(info.get("score") or 0), -index, info["args"])
            current = best.get(bucket)
            if current is None or candidate[:2] > current[:2]:
                best[bucket] = candidate
        if not best:
            return calls
        kept: list[dict[str, Any]] = []
        for index, call, info in resolved_calls:
            if info is None:
                kept.append(call)
                continue
            bucket = str(info.get("bucket") or "public")
            current = best.get(bucket)
            if current is None:
                kept.append(call)
                continue
            _, neg_index, resolved = current
            if neg_index != -index:
                continue
            kept.append({**call, "args": resolved})
        return kept
