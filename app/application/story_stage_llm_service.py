"""逐阶段 LLM 故事生成处理器（Phase C-2）。

每个阶段只接收上游已批准产物与玩家请求，输出 JSON；与确定性 fallback 按
白名单字段合并，确保 story 结构完整可投影，失败由 StoryPipelineService 只重试当前阶段。
"""

from __future__ import annotations

from app.domain.ruleset_profiles import profile_for_ruleset
from app.domain.story_triggers import (
    get_story_triggers,
    has_story_triggers,
    set_story_triggers,
)

import copy
import json
import re
import time
from typing import Any, Callable

import httpx

from app.application.story_pipeline_service import StageHandler
from app.application.llm_usage_service import record_llm_usage
from app.config import settings
from app.domain.story_generation_gate import case_facts_is_concrete
from app.domain.prompt_registry import prompt_call_metadata, render_prompt_template
from app.domain.token_budget import estimate_tokens
from app.domain.play_mode import normalize_play_mode, story_generation_guidance
from app.domain.story_inputs import (
    ADVENTURE_LLM_PROMPT_MAX_CHARS,
    clip_adventure,
)
from app.infrastructure.llm.base import reasoning_effort_param

STAGE_ALLOWED_FIELDS: dict[str, tuple[str, ...]] = {
    "theme": (
        "premise",
        "opening",
        "genre",
        "tone",
        "content_rating",
        "difficulty",
        "controlling_idea",
        "dramatic_question",
        "tone_constraints",
    ),
    "world": (
        "worldbook",
        "style_guide",
        "pacing",
        "world_facts",
        "information_boundaries",
        "san_triggers",
        "hazard_triggers",
    ),
    "characters": (
        "npcs",
        "character_requirements",
        "protagonist_profile",
        "character_arcs",
        "antagonist",
    ),
    "outline": (
        "case_facts",
        "gm_truth",
        "key_nodes",
        "clues",
        "conclusions",
        "endings",
        "hook_events",
        "narrative_signals",
        "event_graph",
        "desire_conflict_events",
        "acts",
        "sequences",
        "foreshadowing_records",
        "foreshadowing_plan",
        "timeline_anchors",
        "compass",
        "rolling_plan",
        "fabula",
        "syuzhet",
        "consistency_check",
    ),
    "scene_cards": ("cards",),
    "prose": ("drafts",),
}

# P2：重点阶段的模型必须产出字段（用于观测模型产物主导率，未返回仍由 fallback 补齐。
STAGE_REQUIRED_RETURN_FIELDS: dict[str, tuple[str, ...]] = {
    "theme": (
        "premise",
        "opening",
        "controlling_idea",
        "dramatic_question",
    ),
    "world": (
        "world_facts",
        "information_boundaries",
        "san_triggers",
        "hazard_triggers",
    ),
    "characters": ("npcs", "protagonist_profile", "antagonist"),
    "outline": (
        "case_facts",
        "gm_truth",
        "key_nodes",
        "clues",
        "conclusions",
        "endings",
        "event_graph",
        "desire_conflict_events",
        "foreshadowing_records",
        "foreshadowing_plan",
        "timeline_anchors",
    ),
    "scene_cards": ("cards",),
}

STAGE_INSTRUCTIONS: dict[str, str] = {
    "theme": (
        "生成立意：梗概、开场白、题材/基调与难度；补充 controlling_idea（控制性主题思想）、"
        "dramatic_question（核心戏剧问题）与 tone_constraints；不要生成标题，标题由独立命名 Agent 负责。"
        "核心机制的触发条件与状态含义在梗概、开场、世界书、线索、结论和结局中必须保持同一版本，"
        "不得在不同字段对同一状态给出相反描述（例如一处说触发即完成、另一处说触发代表未完成）。"
        "开场只呈现入口场景与一个悬念，不提前兑现首节点 required_facts 中的具体发现或验证结果；"
        "所有时间线与日期（进入、失踪、滞留、记录日期）在真相、线索与结局中保持一致。"
    ),
    "world": (
        "生成世界观补充：可选世界书条目、文风约束与节奏设置；补充 world_facts（不可变世界硬事实）"
        "与 information_boundaries（各角色/队伍初始可知与禁止知道的边界）；"
        "并产出 san_triggers：每条包含 id/node_id/trigger/check_kind/success_loss/failure_loss/"
        "failure_effect/recovery_condition/mechanism_ref/linked_clues/linked_conclusions/ending_refs；"
        "核心机制的触发条件与状态含义必须与梗概/开场/线索/结局保持一致，不得出现相反的状态描述；"
        "异常/压力触发描述的现象必须与机制说明一致（人工触发机制不得写成无人自行发生）；"
        "每种核心异常至少一次 异常/压力触发，必须绑定核心机制与具体节点，并写清失败后的具体症状后果、"
        "恢复或持续影响；不要只写“直面异常痕迹”这类泛化触发。"
    ),
    "characters": (
        "生成人物/角色：NPC 目标、态度、知识、knowledge_tiers、秘密、口吻、隐瞒点与 relations 关系边"
        "（至少两名有关联的 NPC）；每个主要角色补齐 public/hidden identity、traits、desire、fear、flaw、"
        "belief、mask、voice、分幕 arc 与 suppressed_pressure 压抑情绪；"
        "每名 NPC 必须给出具体姓名或稳定称谓、身份、动机（goal）、隐瞒内容（secret）、口吻（voice.tone+例句）、"
        "信任条件（trust_condition）、知道什么（knowledge 条目）以及可提供线索与条件；"
        "禁止使用“知情者/见证人/某人/待定”等占位式姓名或空壳条目，"
        "同一字段不要用多个别名重复表达；NPC 只能知道其身份与线索来源允许的信息，不得提前知道 gm_truth、"
        "他人秘密或未取得的关键线索；"
        "两名 NPC 的欲望/恐惧/弱点/口癖/句式必须不同，同一场景不得都只用同一回避句式；"
        "主角 protagonist_profile 必须包含 fear、stakes、personal_cost、relationship_binding；"
        "幕后人物必须实体化为 antagonist（带 goal、means、voice、pressure、secret）；"
        "另给 character_arcs。"
        "线索与叙述避免反复堆叠同一类意象（如账本/登记簿/档案/纸页记录），"
        "用不同场景、物件、人物动作与证词承载信息。"
    ),
    "outline": (
        "生成全书大纲：必须由你完整产出 case_facts、gm_truth、key_nodes、clues、conclusions、"
        "endings、event_graph、desire_conflict_events、foreshadowing_records、foreshadowing_plan、"
        "timeline_anchors 等核心字段，不要只返回少量补充字段或省略 key_nodes/clues/endings；"
        "关键节点、线索、结论、结局、钩子与叙事信号；"
        "补充 event_graph（时间/地点/参与者/因果边/knowledge_effect/foreshadow_refs 的事件图）、"
        "desire_conflict_events（每条事件的欲望→冲突→事件）、acts/sequences（含 entering_value/leaving_value）、"
        "foreshadowing_records（显式生命周期与 expected_payoff）与 foreshadowing_plan（每节点 plant/advance/reveal）；"
        "每个节点必须写 required_facts（当前场景必须成立的事实），并明确关键道具/线索的持有者与获得路径；"
        "节点 key_items 必须带 key_item_provenance（setup_node、owner_type、owner、acquire_path）；"
        "多夜/多时段故事必须生成 timeline_anchors 区分，数字时间与日期不能互相矛盾；"
        "foreshadowing_plan 中 reveal 前必须有同 id 的 plant/advance；"
        "单节点 required_facts + foreshadow_ops 总量遵守档位上限（30 分钟档约 5–6 项）；"
        "case_facts 必须是单个 JSON 对象（不要返回数组），包含 subject/time_anchor/place/item/motive/cause 规范字段，"
        "并在 causal_chain 中记录 who/when/where/what/why/evidence 与因果链；"
        "所有字段必须写本故事的具体人物/地点/物品/原因，禁止空字符串或‘失踪者/主要现场’等占位词；"
        "并生成 gm_truth（只给 GM 的内部完整真相，必须与 case_facts、线索、"
        "NPC 秘密和结局一致，不得在公开叙事中直接点破）；"
        "线索、结论、世界书与 NPC 知识都应从具体事实派生而不是抽象套话；"
        "每条线索应写 source_group、source_note、reveal_terms、truth_status（true/partial/misleading/forged）与 clue_role，"
        "并在来源为证词/物品时写 source_npc / requires_item；至少包含一条不进入真结论证据池的误导线索；"
        "每条结论必须写非空 text，并写 evidence_groups（独立证据组）与 evidence_pool，且应与 source_group 对齐；"
        "recommended_capabilities 提供多个可接受能力而不是只锁单一技能；"
        "每条线索正文必须具体且彼此不同，不得共用模板句，并覆盖所有线索的结论引用；"
        "核心机制的触发条件与状态含义（完成/未完成、开启/关闭等）在 gm_truth、世界书、线索、结论与结局中必须统一，禁止矛盾；"
        "结局必须有 title、theme_axis 与 value_tradeoff，并在合适路线提供 choice/choice_label/choice_narrative；"
        "至少覆盖 4 个不同 theme_axis（如 truth/bond/alliance/self_preservation/containment/failure）；"
        "真结局条件必须体现 gm_truth 对应的结论/证据门槛；"
        "结局若出现核心规则的例外或替代代价，必须写明例外成立的条件、代价与限制，不得用未解释的例外绕过规则；"
        "首节点 required_facts 不得与开场白逐句重复：开场已描述的现象只作为调查起点，首节点应新增可操作信息或验证条件；"
        "时间线与日期（进入/失踪/滞留/记录日期）在 gm_truth、线索、结论与结局中必须一致；"
        "异常/压力触发关联的线索/结论/结局必须真实存在，触发内容必须属于其 node_id 所指节点；"
        "异常/压力触发的现象描述必须与机制说明一致：若机制要求人工触发/维护，触发不得写成无人自行发生；"
        "同一关键道具的持有者/位置在关键节点、关键道具、gm_truth 与线索中必须唯一一致，转移需写明时点与前后持有人；"
        "钩子事件用 node_id 或 node_ids 绑定到实际必定经过的节点。"
    ),
    "scene_cards": (
        "生成场景卡：每张卡绑定节点 id，写清 scene_goal、conflict、entering_value/leaving_value、"
        "character_briefs（当前目标/已知信息/隐瞒议程/suppressed_pressure/口吻）、foreshadow_ops、"
        "information_allowed/forbidden、关键事实与关键帧。"
    ),
    "prose": "生成长文草稿段落（可选）：按场景列 drafts；不进入实时回合短字数限制。",
}


def parse_stage_json(content: str) -> dict[str, Any]:
    """容错解析阶段模型输出的 JSON 对象，常见尾逗号/字符串换行/围栏可修复。"""
    text = str(content or "").strip().lstrip("\ufeff")
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", text)
        text = re.sub(r"\s*```\s*$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("阶段模型未返回 JSON 对象")
    raw = text[start : end + 1]
    candidates = [raw]
    repaired = re.sub(r",(\s*[}\]])", r"\1", raw)
    if repaired != raw:
        candidates.append(repaired)
    repaired_quotes = (
        repaired.replace("“", "\\u201c")
        .replace("”", "\\u201d")
        .replace("‘", "\\u2018")
        .replace("’", "\\u2019")
    )
    if repaired_quotes not in candidates:
        candidates.append(repaired_quotes)
    last_error: Exception | None = None
    for candidate in candidates:
        try:
            parsed = json.loads(candidate, strict=False)
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            continue
        if isinstance(parsed, dict):
            return parsed
        last_error = ValueError("阶段模型输出不是 JSON 对象")
    raise ValueError(f"阶段模型输出 JSON 解析失败：{str(last_error)[:200]}") from last_error


class StoryStageLLM:
    def __init__(
        self,
        *,
        call_llm: Callable[[str, dict[str, Any], dict[str, Any]], dict[str, Any]] | None = None,
        model: str = "",
    ) -> None:
        self.call_llm = call_llm
        self.model = (
            model
            or settings.story_pipeline_model
            or settings.story_draft_model
            or settings.deepseek_model
        )
        # 记录每阶段模型实际返回/合并的字段，供验证模型产物主导 v4 字段。
        self.stage_stats: dict[str, dict[str, Any]] = {}

    def _prompt_payload(
        self,
        stage: str,
        upstream: dict[str, Any],
        request: dict[str, Any],
        fallback: dict[str, Any] | None,
    ) -> dict[str, Any]:
        required_fields = list(STAGE_REQUIRED_RETURN_FIELDS.get(stage, ()))
        fallback_payload: dict[str, Any] = dict(fallback or {})
        if stage == "outline":
            source = fallback or {}
            try:
                duration = int(request.get("duration_min") or 30)
            except (TypeError, ValueError):
                duration = 30
            node_hint = "4-5" if duration <= 45 else ("6-8" if duration <= 60 else "8-10")
            # 只给模型大纲骨架签名作参考，避免复制完整 fallback 导致输出被截断。
            fallback_payload = {
                "reference_title": source.get("title", ""),
                "reference_key_node_ids": [
                    str(node.get("id") or "")
                    for node in source.get("key_nodes") or []
                    if isinstance(node, dict)
                ][:12],
                "reference_clue_ids": [
                    str(clue.get("id") or "")
                    for clue in source.get("clues") or []
                    if isinstance(clue, dict)
                ][:12],
                "reference_ending_ids": [
                    str(ending.get("id") or "")
                    for ending in source.get("endings") or []
                    if isinstance(ending, dict)
                ][:8],
                "reference_core": {
                    key: source.get(key)
                    for key in ("controlling_idea", "dramatic_question")
                    if source.get(key)
                },
            }
            rules = (
                "只输出 JSON 对象；必须延续上游主题/世界/角色设定，不得新增与上游矛盾的事实；"
                f"outline 必须由你完整、紧凑地产出 required_shape.required_fields 列出的核心字段，"
                "尤其 key_nodes、clues、conclusions、endings、event_graph、foreshadowing_records、"
                "foreshadowing_plan、timeline_anchors；不要只返回少量补充字段；"
                f"节点数量按档位控制在 {node_hint} 个，单节点 required_facts+foreshadow_ops 控制在档位上限内；"
                "节点只保留 id/title/scene_id/links(必须连接下一节点)/required_facts/recommended_capabilities(对象数组 any_of)/pressure(high|normal|low)/beats_required(整数)/guidance(对象)/key_items（含 key_item_provenance）；"
                "线索只保留 id/text/node_id/tier/source_group/source_note/reveal_terms/truth_status/clue_role/conclusion_ids/source_npc/requires_item；"
                "结论只保留 id/text/evidence_groups/evidence_pool/core/min_evidence/independent_groups/unlocks/hint/truth_ref，每条结论必须有非空 text 概括玩家可形成的判断；"
                "结局只保留 id/title/summary/epilogue/choice/choice_label/choice_narrative/theme_axis/condition/keywords；"
                "foreshadowing_records 每项用 id/content/setup_node/expected_payoff_node/operations/status；"
                "event_graph、desire_conflict_events、foreshadowing_records、foreshadowing_plan、timeline_anchors 与节点对齐并保持精简；"
                "只输出 required_shape.fields 中列出的顶层字段，不要添加额外字段或解释文字；"
                "总 JSON 尽量控制在 8000 字以内，优先保证核心字段结构完整、避免被截断。"
            )
        else:
            rules = (
                "只输出 JSON 对象；必须延续上游设定，不得新增与上游矛盾的事实；"
                "优先返回 required_shape.required_fields 中的字段，未返回的字段沿用 fallback；"
                "不要重复输出 fallback 中无需改动的完整长列表；"
                "只输出 required_shape.fields 中列出的顶层字段，不要添加额外字段；"
                "单个阶段 JSON 尽量控制在 3500 字以内，避免输出被截断。"
            )
            if stage == "world":
                rules = (
                    f"{rules} san_triggers 每项只保留 id/node_id/trigger/check_kind/"
                    "success_loss/failure_loss/failure_effect/recovery_condition/"
                    "mechanism_ref/linked_clues/linked_conclusions/ending_refs；"
                    "每条必须写具体触发、机制绑定、失败症状与恢复/持续影响。"
                )
            elif stage == "characters":
                rules = (
                    f"{rules} 每名 NPC 只保留单一规范字段（不要同时用 motivation/goal/desire 或 "
                    "secret/hidden_identity 重复同义内容）；必须包含具体姓名/称谓、身份、goal、secret、"
                    "voice、trust_condition、knowledge 与可提供线索条件；禁止占位姓名与越界知情。"
                )
        play_mode = normalize_play_mode(request.get("play_mode"))
        mode_guidance = story_generation_guidance(play_mode)
        if stage in ("theme", "characters", "outline"):
            rules = f"{rules} {mode_guidance}"
        quality_prompt = str(request.get("quality_experience_prompt") or "").strip()
        if quality_prompt:
            rules = f"{rules} {quality_prompt}"
        return {
            "stage": stage,
            "story_title": str(request.get("title") or ""),
            "play_mode": play_mode,
            "play_mode_guidance": mode_guidance,
            "instruction": STAGE_INSTRUCTIONS.get(stage, ""),
            "quality_experience_constraints": list(
                request.get("quality_experiences") or []
            ),
            "quality_experience_fingerprint": str(
                request.get("quality_experience_fingerprint") or ""
            ),
            "upstream": upstream,
            "player_adventure": clip_adventure(
                request.get("adventure"), limit=ADVENTURE_LLM_PROMPT_MAX_CHARS
            ),
            "party": (
                [] if play_mode == "investigation" else list(request.get("party") or [])
            ),
            "tags": list(request.get("tags") or []),
            "ruleset_id": str(request.get("ruleset_id") or ""),
            "duration_min": request.get("duration_min"),
            "required_shape": {
                "fields": list(STAGE_ALLOWED_FIELDS.get(stage, ())),
                "required_fields": required_fields,
                "fallback_keys": sorted((fallback or {}).keys()),
            },
            "fallback": fallback_payload,
            "rules": rules,
        }

    def _max_tokens_for_stage(self, stage: str) -> int:
        if stage == "outline":
            return int(
                settings.story_pipeline_outline_max_tokens
                or settings.story_pipeline_max_tokens
                or 32768
            )
        return int(settings.story_pipeline_max_tokens or 16384)

    def _call_http(self, payload: dict[str, Any]) -> dict[str, Any]:
        stage = str(payload.get("stage") or "")
        system = render_prompt_template(
            "story_generation.stage.system",
            ROLE="你是跑团故事分阶段生成器。",
            TASK=STAGE_INSTRUCTIONS.get(stage, ""),
            OUTPUT="只输出一个 JSON 对象，不要 Markdown；所有字符串必须合法转义，字段间用英文逗号分隔。",
        )
        user_content = json.dumps(payload, ensure_ascii=False)
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": user_content},
        ]
        max_tokens = self._max_tokens_for_stage(stage)
        from app.application.budget_service import enforce_llm_budget

        budget_decision = enforce_llm_budget(
            agent="story_generation_agent",
            phase=f"story_stage:{stage}",
            model=str(self.model or ""),
            requested_max_tokens=max_tokens,
        )
        max_tokens = int(budget_decision.effective_max_tokens or max_tokens)
        body = {
            "model": self.model,
            "temperature": 0.8,
            "max_tokens": max_tokens,
            "messages": messages,
            **reasoning_effort_param(),
        }
        prompt_meta = prompt_call_metadata(
            template_id="story_generation.stage.system",
            messages=messages,
            agent="story_generation_agent",
            phase=f"story_stage:{stage}",
            model=str(self.model or ""),
            budget={
                "max_tokens": int(max_tokens),
                "estimated_prompt_tokens": estimate_tokens(
                    system + "\n" + user_content
                ),
            },
        )
        if budget_decision.action != "allow":
            prompt_meta["budget_action"] = budget_decision.action
            prompt_meta["budget_hits"] = budget_decision.hits
        headers = {
            "Authorization": f"Bearer {settings.deepseek_api_key}",
            "Content-Type": "application/json",
        }
        started = time.perf_counter()
        with httpx.Client(timeout=float(settings.story_pipeline_timeout_seconds)) as client:
            response = client.post(
                f"{settings.deepseek_base_url.rstrip('/')}/chat/completions",
                json=body,
                headers=headers,
            )
            response.raise_for_status()
            data = response.json()
            choice = data["choices"][0]
            finish_reason = str(choice.get("finish_reason") or "")
            content = choice["message"]["content"]
        record_llm_usage(
            purpose=f"story_stage:{stage}",
            model=str(body.get("model") or ""),
            usage=data.get("usage"),
            latency_ms=(time.perf_counter() - started) * 1000,
            metadata={
                "stage": stage,
                "play_mode": payload.get("play_mode"),
                "story_title": payload.get("story_title"),
                "finish_reason": finish_reason,
                **prompt_meta,
            },
        )
        if finish_reason == "length":
            raise ValueError("阶段模型输出被 token 上限截断")
        if not content:
            raise ValueError("阶段模型未返回正文（可能只产生了 reasoning tokens）")
        return parse_stage_json(content)

    def generate_stage(
        self,
        stage: str,
        upstream: dict[str, Any],
        request: dict[str, Any],
        *,
        fallback: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if (
            stage == "prose"
            and not bool(settings.story_pipeline_prose_llm_enabled)
            and isinstance(fallback, dict)
            and fallback.get("format") == "short_form_run"
            and not fallback.get("drafts")
        ):
            self.stage_stats[stage] = {
                "returned_fields": [],
                "fallback_fields": list((fallback or {}).keys()),
                "merged_fields": list((fallback or {}).keys()),
                "returned_count": 0,
                "required_fields": list(STAGE_REQUIRED_RETURN_FIELDS.get(stage, ())),
                "required_returned": [],
                "required_returned_rate": None,
                "skipped": True,
            }
            return copy.deepcopy(fallback)
        payload = self._prompt_payload(stage, upstream, request, fallback)
        if self.call_llm is not None:
            result = self.call_llm(stage, copy.deepcopy(upstream), copy.deepcopy(request))
        else:
            result = self._call_http(payload)
        if not isinstance(result, dict):
            raise ValueError(f"阶段 {stage} 模型输出不是对象")
        allowed = STAGE_ALLOWED_FIELDS.get(stage, ())
        merged = copy.deepcopy(fallback or {})
        returned_fields: list[str] = []
        for key in allowed:
            if key not in result:
                continue
            value = result[key]
            if value is None:
                continue
            if isinstance(value, str) and not value.strip():
                continue
            if isinstance(value, (list, dict)) and not value:
                continue
            returned_fields.append(key)
            merged[key] = copy.deepcopy(value)
        if stage == "characters":
            # characters 阶段发生在 outline 之前；此时 run_sheet 的 case_facts 往往仍是
            # 确定性占位兜底。禁止在此阶段用占位事实给 NPC 补写模板文案：
            # 缺失字段留到 outline 产出具体 case_facts 后，由 repair_story_quality_contract
            # 统一富化，避免“失踪者/核心现场/幕后人物”等模板污染进入最终故事。
            merged = {
                key: merged[key]
                for key in STAGE_ALLOWED_FIELDS["characters"]
                if key in merged
            }
        if stage == "world":
            from app.domain.story_graph import normalize_generated_hazard_triggers

            ruleset_id = str(request.get("ruleset_id") or "")
            # world 同样先于 outline：占位 case_facts 下先不补写 异常触发模板文案，
            # 等 outline 给出具体事实后在最终修复阶段统一归一。
            if case_facts_is_concrete(
                (request.get("run_sheet") or {}).get("case_facts")
            ):
                requires_triggers = profile_for_ruleset(
                    ruleset_id
                ).story_requires_san_triggers
                if has_story_triggers(merged) or requires_triggers:
                    set_story_triggers(
                        merged,
                        normalize_generated_hazard_triggers(
                            merged, ruleset_id=ruleset_id
                        ),
                    )
            merged = {
                key: merged[key]
                for key in STAGE_ALLOWED_FIELDS["world"]
                if key in merged
            }
        if stage == "outline":
            from app.domain.story_planning import ensure_story_planning
            from app.domain.story_graph import normalize_generated_outline

            tools = request.get("available_tools")
            merged = normalize_generated_outline(
                merged,
                available_tools=set(tools) if isinstance(tools, (list, tuple, set)) else None,
                ruleset_id=str(request.get("ruleset_id") or ""),
            )
            merged = ensure_story_planning(
                {
                    **merged,
                    "npcs": (upstream.get("characters") or {}).get("npcs")
                    or [],
                    "protagonist_profile": (
                        upstream.get("characters") or {}
                    ).get("protagonist_profile")
                    or {},
                }
            )
            merged = {
                key: merged[key]
                for key in STAGE_ALLOWED_FIELDS["outline"]
                if key in merged
            }
        required_fields = list(STAGE_REQUIRED_RETURN_FIELDS.get(stage, ()))
        required_returned = [
            key for key in required_fields if key in returned_fields
        ]
        self.stage_stats[stage] = {
            "returned_fields": returned_fields,
            "fallback_fields": [
                key
                for key in allowed
                if key not in returned_fields and key in (fallback or {})
            ],
            "merged_fields": [key for key in allowed if key in merged],
            "returned_count": len(returned_fields),
            "allowed_count": len(allowed),
            "required_fields": required_fields,
            "required_returned": required_returned,
            "required_returned_rate": (
                round(len(required_returned) / len(required_fields), 3)
                if required_fields
                else None
            ),
            "skipped": False,
        }
        return merged

    def handlers(
        self, fallbacks: dict[str, dict[str, Any]] | None = None
    ) -> dict[str, StageHandler]:
        fallback_map = fallbacks or {}

        def make(stage: str) -> StageHandler:
            def handler(
                upstream: dict[str, Any], request: dict[str, Any]
            ) -> dict[str, Any]:
                return self.generate_stage(
                    stage,
                    upstream,
                    request,
                    fallback=fallback_map.get(stage),
                )

            return handler

        return {stage: make(stage) for stage in STAGE_ALLOWED_FIELDS}
