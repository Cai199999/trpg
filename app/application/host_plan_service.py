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
            "coc_check 需要 skill（或唯一 intent）与合法参数。"
        )
        return "\n".join(lines)

    def check_sheet_for_actor(
        self, ctx: Any, actor: Any
    ) -> dict[str, Any]:
        """发言/检定角色可能是队伍中的任意真人或 AI；找不到时回退当前行动者。"""
        from app.rulesets.custom_d100.common import active_sheet

        key = str(actor or "").strip()
        if not key:
            return active_sheet(ctx.room_character)
        for member in self.repo.list_members(ctx.session, ctx.room.id):
            room_character = self.repo.get_room_character_for_member(
                ctx.session, ctx.room.id, member.id
            )
            if room_character is None:
                continue
            sheet = active_sheet(room_character)
            name = str(sheet.get("name") or "")
            if key in {str(member.id), str(member.profile_id or ""), name} or (
                key.lower() == name.lower()
            ):
                return sheet
        return active_sheet(ctx.room_character)

    def dedupe_check_calls(
        self, calls: list[dict[str, Any]], ctx: Any
    ) -> list[dict[str, Any]]:
        """同一回合只保留一次公开检定和一次暗骰，并选目标值最高的那个。"""
        if not isinstance(calls, list):
            return calls
        from app.domain.coc_intents import resolve_coc_check
        from app.domain.coc_skills import skill_base

        def score(args: dict[str, Any], sheet: dict[str, Any]) -> int:
            resolved, _ = resolve_coc_check(sheet, dict(args), ctx.action)
            if str(resolved.get("kind") or "skill") == "skill":
                return int(skill_base(sheet, str(resolved.get("skill") or "")))
            values = sheet.get("characteristics") or sheet.get("attributes") or {}
            try:
                return int(values.get(str(resolved.get("skill") or ""), 50))
            except (TypeError, ValueError):
                return 50

        def score_custom(args: dict[str, Any], sheet: dict[str, Any]) -> int:
            skill = str(args.get("skill") or args.get("target_key") or "").strip()
            values = sheet.get("skills") or {}
            if skill in values:
                try:
                    return int(values[skill])
                except (TypeError, ValueError):
                    return 30
            attrs = (
                sheet.get("characteristics")
                or sheet.get("attributes")
                or sheet.get("abilities")
                or {}
            )
            if skill in attrs:
                try:
                    return int(attrs[skill])
                except (TypeError, ValueError):
                    return 10
            return 30

        check_tools = {
            "coc_check",
            "coc_hidden_check",
            "check_skill",
            "dnd_check",
        }
        best: dict[str, tuple[int, int, dict[str, Any]]] = {}
        for index, call in enumerate(calls):
            tool = str(call.get("tool") or "")
            if tool not in check_tools:
                continue
            args = dict(call.get("args") or {})
            sheet = self.check_sheet_for_actor(ctx, args.get("actor"))
            if tool in {"coc_check", "coc_hidden_check"}:
                resolved, _ = resolve_coc_check(sheet, dict(args), ctx.action)
                candidate = (score(args, sheet), -index, resolved)
            else:
                resolved = args
                candidate = (score_custom(args, sheet), -index, resolved)
            bucket = "hidden" if tool == "coc_hidden_check" else "public"
            current = best.get(bucket)
            if current is None or candidate[:2] > current[:2]:
                best[bucket] = candidate
        if not best:
            return calls
        kept: list[dict[str, Any]] = []
        for index, call in enumerate(calls):
            tool = str(call.get("tool") or "")
            bucket = "hidden" if tool == "coc_hidden_check" else "public"
            if tool in check_tools and bucket in best:
                _, neg_index, resolved = best[bucket]
                if neg_index != -index:
                    continue
                kept.append({**call, "args": resolved})
                continue
            kept.append(call)
        return kept
