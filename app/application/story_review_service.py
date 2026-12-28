"""v4 Phase D4：生成后审查 + 有界修订。

流程：
1. 确定性检查（复用 story_planning.check_story_consistency + story_depth_report）；
2. 规则/风格/节奏/AI 痕迹检查与 rubric 画像；
3. 可选 LLM 深度评审（只产生软 warning，不替代硬校验）；
4. 有界修订：确定性补齐派生结构 + 可选 LLM 更新非核心档案字段；
5. 记录 issue、changed_keys 与 revision_count，且确认核心事实未被覆写。
"""

from __future__ import annotations

import copy
import json
import time
from typing import Any, Callable

from app.application.llm_usage_service import record_llm_usage
from app.config import settings
from app.domain.story_depth import (
    ensure_story_depth,
    story_depth_report,
    story_quality_issues,
)
from app.domain.story_foreshadow import foreshadow_state_report
from app.domain.story_planning import (
    check_story_consistency,
    ensure_story_planning,
)

LLMUpdate = Callable[[dict[str, Any]], dict[str, Any]]

NARRATIVE_PROFILE_FIELDS = (
    "public_identity",
    "hidden_identity",
    "traits",
    "desire",
    "fear",
    "flaw",
    "belief",
    "mask",
    "voice",
    "arc",
    "suppressed_pressure",
    "goal",
    "attitude",
    "reply",
)

_AFFECTED_PATTERNS = (
    "这不仅",
    "换句话说",
    "总而言之",
    "在这个意义上",
)

# 反复使用同一类“账本/记录/纸页”意象时给软告警；不把文风当作硬门槛。
_LEDGER_MOTIF_TERMS = (
    "账本",
    "账簿",
    "账册",
    "台账",
    "账目",
    "登记簿",
    "记录簿",
    "流水账",
)

_DIMENSION_BY_PREFIX = {
    "theme": "theme",
    "character": "characters",
    "scene": "pacing",
    "timeline": "plot",
    "causal": "plot",
    "item": "knowledge",
    "knowledge_boundary": "knowledge",
    "foreshadowing": "foreshadowing",
    "style": "style",
    "pacing": "pacing",
    "llm": "llm",
}


def _txt(value: Any, default: str = "") -> str:
    text = str(value or "").strip()
    return text or default


def _dimension_for_code(code: str) -> str:
    prefix = str(code or "").split(".", 1)[0]
    if prefix in _DIMENSION_BY_PREFIX:
        return _DIMENSION_BY_PREFIX[prefix]
    return "consistency"


def parse_llm_review_content(content: str) -> dict[str, Any]:
    """解析 LLM 评审正文中的 JSON 对象；空正文/非 JSON 明确抛错。"""
    text = str(content or "").strip()
    if not text:
        raise ValueError("LLM 评审未返回正文（可能只产生 reasoning tokens）")
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError(f"LLM 评审未返回 JSON：{text[:120]}")
    try:
        parsed = json.loads(text[start : end + 1])
    except json.JSONDecodeError as exc:
        raise ValueError(f"LLM 评审 JSON 解析失败：{exc}") from exc
    if not isinstance(parsed, dict):
        raise ValueError("LLM 评审输出不是 JSON 对象")
    return parsed


def default_llm_review_call(payload: dict[str, Any]) -> dict[str, Any]:
    """可选 LLM 深度评审的真实模型调用（OpenAI 兼容接口，>=8192 tokens）。"""
    import httpx

    if not settings.deepseek_api_key:
        raise RuntimeError("缺少 DEEPSEEK_API_KEY，无法调用真实 LLM 评审")
    model = settings.story_review_llm_model or settings.deepseek_model
    body = {
        "model": model,
        "temperature": 0.2,
        "max_tokens": max(8192, int(settings.story_review_llm_max_tokens or 16384)),
        "messages": [
            {
                "role": "system",
                "content": (
                    "你是跑团故事评审。只输出 JSON，不要 Markdown；"
                    "只指出可操作的深度/一致性/风格问题，不改写事实。"
                ),
            },
            {
                "role": "user",
                "content": json.dumps(payload, ensure_ascii=False),
            },
        ],
    }
    headers = {
        "Authorization": f"Bearer {settings.deepseek_api_key}",
        "Content-Type": "application/json",
    }
    started = time.perf_counter()
    with httpx.Client(timeout=float(settings.story_review_llm_timeout_seconds or 180.0)) as client:
        response = client.post(
            f"{settings.deepseek_base_url.rstrip('/')}/chat/completions",
            json=body,
            headers=headers,
        )
        response.raise_for_status()
        raw = response.json()
        choice = raw["choices"][0]
        content = str(choice["message"].get("content") or "")
        finish_reason = str(choice.get("finish_reason") or "")
    record_llm_usage(
        purpose="story_review",
        model=str(body.get("model") or ""),
        usage=raw.get("usage"),
        latency_ms=(time.perf_counter() - started) * 1000,
        metadata={
            "finish_reason": finish_reason,
            "truncated": finish_reason == "length",
        },
    )
    if finish_reason == "length":
        raise ValueError("LLM 评审输出被 token 上限截断")
    return parse_llm_review_content(content)


def _brief_value(value: Any) -> Any:
    if value is None or isinstance(value, (int, float, bool)):
        return value
    if isinstance(value, str):
        return value[:300]
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True)[:300]
    except Exception:
        return str(value)[:300]


def _path_value(obj: dict[str, Any], path: str) -> Any:
    if path.startswith("npcs."):
        parts = path.split(".", 2)
        if len(parts) == 3:
            _prefix, npc_id, field = parts
            for npc in obj.get("npcs") or []:
                if isinstance(npc, dict) and str(npc.get("id") or "") == npc_id:
                    return npc.get(field)
    return obj.get(path)


def _revision_diff(
    before: dict[str, Any], after: dict[str, Any], changed_keys: list[str]
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for key in list(changed_keys)[:30]:
        rows.append(
            {
                "key": key,
                "before": _brief_value(_path_value(before, key)),
                "after": _brief_value(_path_value(after, key)),
            }
        )
    return rows


def _core_snapshot(story: dict[str, Any]) -> dict[str, Any]:
    """核心事实/拓扑/NPC 硬信息快照：修订循环不得改变。"""
    nodes = [node for node in story.get("key_nodes") or [] if isinstance(node, dict)]
    npc_hard: dict[str, Any] = {}
    for npc in story.get("npcs") or []:
        if not isinstance(npc, dict) or not npc.get("id"):
            continue
        npc_hard[str(npc["id"])] = {
            "name": npc.get("name"),
            "secret": copy.deepcopy(npc.get("secret")),
            "knowledge": copy.deepcopy(npc.get("knowledge")),
            "knowledge_tiers": copy.deepcopy(npc.get("knowledge_tiers")),
            "relations": copy.deepcopy(npc.get("relations")),
            "truth_ref": npc.get("truth_ref"),
        }
    return {
        "id": story.get("id"),
        "case_facts": copy.deepcopy(story.get("case_facts")),
        "gm_truth": story.get("gm_truth"),
        "node_ids": [node.get("id") for node in nodes],
        "node_links": {
            str(node.get("id")): [
                {
                    key: link.get(key)
                    for key in ("to", "kind", "condition", "keywords", "fallback")
                }
                for link in (node.get("links") or [])
                if isinstance(link, dict)
            ]
            for node in nodes
        },
        "clue_ids": [
            item.get("id")
            for item in (story.get("clues") or [])
            if isinstance(item, dict)
        ],
        "ending_ids": [
            item.get("id")
            for item in (story.get("endings") or [])
            if isinstance(item, dict)
        ],
        "npc_hard": npc_hard,
    }


def segmented_quality_report(story: dict[str, Any]) -> dict[str, Any]:
    """按前/中/后段观测结构质量，检查是否出现高开低走。"""
    data = story if isinstance(story, dict) else {}
    nodes = [node for node in (data.get("key_nodes") or []) if isinstance(node, dict)]
    if not nodes:
        return {"segments": [], "degradation_flagged": False}
    clues = [item for item in (data.get("clues") or []) if isinstance(item, dict)]
    events = [item for item in (data.get("event_graph") or []) if isinstance(item, dict)]
    buckets = 3 if len(nodes) >= 3 else 1 if len(nodes) == 1 else 2
    segments: list[dict[str, Any]] = []
    for index in range(buckets):
        start = index * len(nodes) // buckets
        end = (index + 1) * len(nodes) // buckets
        chunk = nodes[start:end]
        node_ids = {str(node.get("id")) for node in chunk}
        seg_clues = [
            clue for clue in clues if str(clue.get("node_id")) in node_ids
        ]
        seg_events = [
            event for event in events if str(event.get("node_id")) in node_ids
        ]
        plan_complete = sum(
            1
            for node in chunk
            if isinstance(node.get("scene_card"), dict)
            and _txt((node.get("scene_card") or {}).get("scene_goal"))
            and _txt((node.get("scene_card") or {}).get("conflict"))
        )
        briefs = sum(
            len((node.get("scene_card") or {}).get("character_briefs") or [])
            for node in chunk
            if isinstance(node.get("scene_card"), dict)
        )
        foreshadow_ops = sum(
            len((node.get("scene_card") or {}).get("foreshadow_ops") or [])
            for node in chunk
            if isinstance(node.get("scene_card"), dict)
        )
        labels = ["front", "middle", "back"] if buckets == 3 else [
            "front" if buckets == 2 and index == 0 else "back"
        ]
        segments.append(
            {
                "segment": labels[index],
                "node_count": len(chunk),
                "node_ids": sorted(node_ids),
                "clue_count": len(seg_clues),
                "event_count": len(seg_events),
                "scene_plan_complete_rate": (
                    round(plan_complete / len(chunk), 3) if chunk else None
                ),
                "character_brief_count": briefs,
                "foreshadow_op_count": foreshadow_ops,
            }
        )
    front = segments[0]
    back = segments[-1]
    degradation = bool(
        len(segments) >= 2
        and isinstance(front.get("scene_plan_complete_rate"), (int, float))
        and isinstance(back.get("scene_plan_complete_rate"), (int, float))
        and back["scene_plan_complete_rate"] < 0.8
        and back["scene_plan_complete_rate"] < front["scene_plan_complete_rate"]
    )
    return {"segments": segments, "degradation_flagged": degradation}


class StoryReviewService:
    def deterministic_issues(self, story: dict[str, Any]) -> list[dict[str, Any]]:
        data = story if isinstance(story, dict) else {}
        issues: list[dict[str, Any]] = []

        def add(
            code: str,
            detail: str,
            *,
            severity: str = "warning",
            **evidence: Any,
        ) -> None:
            issues.append(
                {
                    "code": code,
                    "dimension": _dimension_for_code(code),
                    "severity": severity,
                    "detail": detail,
                    "evidence": evidence,
                }
            )

        consistency = check_story_consistency(data)
        for item in consistency.get("issues") or []:
            if isinstance(item, dict):
                issues.append(item)
        depth = story_depth_report(data)
        if not depth.get("controlling_idea_present"):
            add("theme.controlling_idea_missing", "缺少控制性主题思想", severity="error")
        if not depth.get("dramatic_question_present"):
            add("theme.dramatic_question_missing", "缺少核心戏剧问题")
        rate = depth.get("character_profile_complete_rate")
        if rate is not None and float(rate) < 0.8:
            add(
                "character.profile_incomplete",
                "角色档案完整率低于 0.8",
                severity="error",
                rate=rate,
            )
        if depth.get("event_graph_orphans"):
            add(
                "timeline.event_graph_orphans",
                "事件图存在孤立引用",
                severity="error",
                count=depth.get("event_graph_orphans"),
            )
        if (depth.get("event_graph_node_coverage") or 0) < 1:
            add(
                "timeline.event_node_coverage_low",
                "事件图未覆盖全部节点",
                severity="error",
                coverage=depth.get("event_graph_node_coverage"),
            )
        if depth.get("desire_conflict_coverage") is not None and float(
            depth["desire_conflict_coverage"]
        ) < 0.8:
            add(
                "theme.desire_conflict_coverage_low",
                "欲望→冲突→事件覆盖率低于 0.8",
                evidence_rate=depth["desire_conflict_coverage"],
            )
        if depth.get("scene_plan_coverage") is not None and float(
            depth["scene_plan_coverage"]
        ) < 1:
            add(
                "scene.plan_coverage_low",
                "场景计划未覆盖全部节点",
                severity="error",
                coverage=depth["scene_plan_coverage"],
            )
        records = [
            item for item in (data.get("foreshadowing_records") or []) if isinstance(item, dict)
        ]
        if not records:
            add("foreshadowing.records_missing", "缺少显式伏笔记录")
        elif not data.get("foreshadowing_plan"):
            add("foreshadowing.plan_missing", "缺少伏笔场景操作计划")

        # 规则/风格/AI 痕迹的确定性检查（只做可判定项）。
        clues = [item for item in (data.get("clues") or []) if isinstance(item, dict)]
        texts = [_txt(item.get("text")) for item in clues]
        if len(texts) != len(set(texts)):
            add("style.duplicate_clue_text", "线索正文存在完全重复")
        if any("{" in text or "}" in text for text in texts):
            add("style.template_placeholder", "线索正文残留模板占位符")
        prefixes = [text[:6] for text in texts if len(text) >= 6]
        if len(prefixes) >= 4 and len(set(prefixes)) <= max(1, len(prefixes) // 3):
            add(
                "style.clue_template_repetition",
                "线索正文句首高度重复，疑似模板化",
                sample_prefixes=sorted(set(prefixes))[:5],
            )
        corpus = "\n".join(
            [_txt(data.get("premise")), _txt(data.get("opening"))] + texts
        )
        for phrase in _AFFECTED_PATTERNS:
            if phrase and phrase in corpus:
                add("style.ai_trace_phrase", f"出现疑似 AI 腔短语：{phrase}")
        motif_hits = sum(corpus.count(term) for term in _LEDGER_MOTIF_TERMS)
        if motif_hits >= 2:
            add(
                "style.ledger_motif_repetition",
                f"账本/登记/记录类意象重复出现 {motif_hits} 次，建议用不同场景与物件承载线索",
                count=motif_hits,
            )

        # 节奏：压力分布与拍数检查。
        nodes = [node for node in (data.get("key_nodes") or []) if isinstance(node, dict)]
        pressures = {_txt(node.get("pressure"), "normal") for node in nodes}
        if len(nodes) >= 3 and len(pressures) < 2:
            add("pacing.pressure_flat", "所有节点压力档位相同")
        for node in nodes:
            raw_beats = node.get("beats_required")
            if isinstance(raw_beats, (list, tuple, dict)):
                beats_value = len(raw_beats)
            else:
                try:
                    beats_value = int(raw_beats or 0)
                except (TypeError, ValueError):
                    beats_value = 0
            if beats_value < 1:
                add(
                    "pacing.beats_invalid",
                    f"节点 {node.get('id')} 的 beats_required 小于 1",
                    node_id=node.get("id"),
                )
        segmented = segmented_quality_report(data)
        if segmented.get("degradation_flagged"):
            add(
                "pacing.backsegment_degradation",
                "后段场景计划完整率明显低于前段（疑似高开低走）",
            )
        for item in story_quality_issues(data):
            issues.append(
                {
                    **item,
                    "dimension": _dimension_for_code(str(item.get("code") or "")),
                }
            )
        # 去重相同 code/detail。
        deduped: list[dict[str, Any]] = []
        seen: set[tuple[str, str]] = set()
        for item in issues:
            key = (_txt(item.get("code")), _txt(item.get("detail")))
            if key in seen:
                continue
            seen.add(key)
            deduped.append(item)
        return deduped

    def _summarize_rubric(
        self, issues: list[dict[str, Any]], story: dict[str, Any]
    ) -> dict[str, Any]:
        dimensions = (
            "theme",
            "characters",
            "plot",
            "pacing",
            "style",
            "foreshadowing",
            "knowledge",
            "consistency",
            "llm",
        )
        rubric: dict[str, Any] = {}
        for dim in dimensions:
            dim_issues = [
                item
                for item in issues
                if item.get("dimension") == dim
                or _dimension_for_code(str(item.get("code") or "")) == dim
            ]
            has_error = any(item.get("severity") == "error" for item in dim_issues)
            has_warning = any(item.get("severity") == "warning" for item in dim_issues)
            rubric[dim] = {
                "status": "error" if has_error else "warn" if has_warning else "pass",
                "issue_count": len(dim_issues),
                "codes": sorted(
                    {str(item.get("code") or "") for item in dim_issues if item.get("code")}
                ),
            }
        return rubric

    def _llm_review_issues(
        self, story: dict[str, Any], llm_call: LLMUpdate
    ) -> tuple[list[dict[str, Any]], str]:
        try:
            from app.application.narrative_experience_service import (
                NarrativeExperienceService,
            )

            quality_experiences = NarrativeExperienceService().generation_context()
        except Exception:  # noqa: BLE001
            quality_experiences = {"count": 0, "prompt": "", "constraints": [], "fingerprint": ""}
        payload = {
            "stage": "review",
            "quality_experience_constraints": list(
                quality_experiences.get("constraints") or []
            ),
            "quality_experience_prompt": str(
                quality_experiences.get("prompt") or ""
            ),
            "quality_experience_fingerprint": str(
                quality_experiences.get("fingerprint") or ""
            ),
            "rubric": [
                "theme_consistency",
                "character_depth",
                "desire_conflict_logic",
                "plot_coherence",
                "pacing",
                "style_and_ai_traces",
                "subtext_suppressed_pressure",
            ],
            "story": {
                "title": story.get("title"),
                "controlling_idea": story.get("controlling_idea"),
                "dramatic_question": story.get("dramatic_question"),
                "case_facts": story.get("case_facts"),
                "npcs": [
                    {
                        key: npc.get(key)
                        for key in (
                            "id",
                            "name",
                            "role",
                            "desire",
                            "fear",
                            "flaw",
                            "mask",
                            "suppressed_pressure",
                            "voice",
                        )
                        if npc.get(key) not in (None, "", [], {})
                    }
                    for npc in (story.get("npcs") or [])
                    if isinstance(npc, dict)
                ],
                "scenes": [
                    {
                        "node_id": node.get("id"),
                        "title": node.get("title"),
                        "scene_goal": (node.get("scene_card") or {}).get("scene_goal"),
                        "conflict": (node.get("scene_card") or {}).get("conflict"),
                        "foreshadow_ops": (node.get("scene_card") or {}).get(
                            "foreshadow_ops"
                        ),
                    }
                    for node in (story.get("key_nodes") or [])
                    if isinstance(node, dict)
                ],
                "antagonist": story.get("antagonist") or {},
                "protagonist_profile": story.get("protagonist_profile") or {},
                "timeline_anchors": story.get("timeline_anchors") or [],
                "desire_conflict_events": story.get("desire_conflict_events") or [],
                "foreshadowing_records": [
                    {
                        key: item.get(key)
                        for key in ("id", "content", "tier", "status", "expected_payoff_node")
                    }
                    for item in (story.get("foreshadowing_records") or [])
                    if isinstance(item, dict)
                ],
            },
            "instruction": (
                "只输出 JSON {\"issues\":[{\"dimension\":\"theme|characters|plot|pacing|style\","
                "\"code\":\"...\",\"severity\":\"warning|error\",\"detail\":\"...\"}]}；"
                "只指出可操作的深度/一致性/风格问题，不重复复述故事，不改写事实。"
            ),
        }
        try:
            response = llm_call(payload)
        except Exception as exc:
            return (
                [
                    {
                        "code": "llm.review_failed",
                        "dimension": "llm",
                        "severity": "warning",
                        "detail": f"LLM 深度评审失败：{str(exc)[:160]}",
                        "evidence": {},
                    }
                ],
                "failed",
            )
        items = response.get("issues") if isinstance(response, dict) else []
        result: list[dict[str, Any]] = []
        for raw in (items or [])[:8]:
            if not isinstance(raw, dict):
                continue
            dim = str(raw.get("dimension") or "llm").strip() or "llm"
            code = str(raw.get("code") or "llm.issue").strip()
            if not code.startswith("llm."):
                code = f"llm.{code}"
            result.append(
                {
                    "code": code,
                    # LLM 评审只做软提示，不覆盖确定性硬门槛。
                    "dimension": dim,
                    "severity": "warning",
                    "detail": str(raw.get("detail") or "")[:300],
                    "evidence": {"source": "llm_review"},
                }
            )
        return result, "used"

    def review_story(
        self,
        story: dict[str, Any],
        *,
        llm_call: LLMUpdate | None = None,
        use_llm: bool | None = None,
    ) -> dict[str, Any]:
        data = story if isinstance(story, dict) else {}
        issues = self.deterministic_issues(data)
        llm_used = False
        llm_status = "disabled"
        llm_model = ""
        use_flag = (
            use_llm
            if use_llm is not None
            else bool(settings.story_review_llm_enabled)
        )
        if use_flag:
            caller = llm_call
            if caller is None:
                if settings.llm_provider != "mock" and settings.deepseek_api_key:
                    caller = default_llm_review_call
                    llm_model = (
                        settings.story_review_llm_model or settings.deepseek_model
                    )
                else:
                    llm_status = "unavailable"
                    issues.append(
                        {
                            "code": "llm.review_unavailable",
                            "dimension": "llm",
                            "severity": "warning",
                            "detail": "LLM 深度评审已开启但真实模型未配置，已跳过软评审",
                            "evidence": {"source": "llm_review"},
                        }
                    )
            if caller is not None:
                llm_issues, llm_status = self._llm_review_issues(data, caller)
                issues.extend(llm_issues)
                llm_used = llm_status == "used"
                if not llm_model:
                    llm_model = (
                        settings.story_review_llm_model or settings.deepseek_model
                    )
        rubric = self._summarize_rubric(issues, data)
        errors = [item for item in issues if item.get("severity") == "error"]
        warnings = [item for item in issues if item.get("severity") == "warning"]
        llm_issues_recorded = [
            item
            for item in issues
            if str(item.get("code") or "").startswith("llm.")
            or (isinstance(item.get("evidence"), dict) and item["evidence"].get("source") == "llm_review")
        ]
        return {
            "ok": not errors,
            "issues": issues,
            "error_count": len(errors),
            "warning_count": len(warnings),
            "rubric": rubric,
            "segmented_quality": segmented_quality_report(data),
            "llm_review_used": llm_used,
            "llm_review_status": llm_status,
            "llm_review_model": llm_model,
            "llm_issues": llm_issues_recorded,
            "soft_review_hints": [
                str(item.get("detail") or "")[:200]
                for item in llm_issues_recorded
                if item.get("severity") == "warning" and item.get("detail")
            ][:8],
            "consistency": check_story_consistency(data),
        }

    def _apply_llm_updates(
        self,
        story: dict[str, Any],
        review: dict[str, Any],
        llm_call: LLMUpdate,
    ) -> tuple[dict[str, Any] | None, list[str], str]:
        payload = {
            "stage": "revision",
            "issues": [
                {
                    "code": item.get("code"),
                    "dimension": item.get("dimension"),
                    "detail": item.get("detail"),
                }
                for item in (review.get("issues") or [])
                if item.get("severity") in {"warning", "error"}
            ],
            "story": {
                "controlling_idea": story.get("controlling_idea"),
                "dramatic_question": story.get("dramatic_question"),
                "npcs": [
                    {
                        key: npc.get(key)
                        for key in (
                            "id",
                            "name",
                            "public_identity",
                            "hidden_identity",
                            "traits",
                            "desire",
                            "fear",
                            "flaw",
                            "belief",
                            "mask",
                            "voice",
                            "arc",
                            "suppressed_pressure",
                        )
                    }
                    for npc in (story.get("npcs") or [])
                    if isinstance(npc, dict)
                ],
                "scenes": [
                    {
                        "node_id": node.get("id"),
                        "title": node.get("title"),
                        "scene_goal": (node.get("scene_card") or {}).get("scene_goal"),
                    }
                    for node in (story.get("key_nodes") or [])
                    if isinstance(node, dict)
                ],
            },
            "allowed_update_keys": ["controlling_idea", "dramatic_question", "npc_profiles"],
            "instruction": (
                "只输出 JSON {\"updates\": {\"controlling_idea\":\"可选\","
                "\"dramatic_question\":\"可选\","
                "\"npc_profiles\":[{\"id\":\"...\",\"desire\":\"...\",\"fear\":\"...\","
                "\"flaw\":\"...\",\"mask\":\"...\",\"suppressed_pressure\":\"...\"}]}}；"
                "只针对评审问题修订文案/人物深度，不得改写事实、秘密、线索、节点拓扑或结局。"
            ),
        }
        try:
            response = llm_call(payload)
        except Exception as exc:
            return None, [], f"failed:{str(exc)[:120]}"
        updates = response.get("updates") if isinstance(response, dict) else None
        if not isinstance(updates, dict):
            return None, [], "no_updates"
        candidate = copy.deepcopy(story)
        changed: list[str] = []
        if isinstance(updates.get("controlling_idea"), str) and updates["controlling_idea"].strip():
            candidate["controlling_idea"] = updates["controlling_idea"].strip()[:300]
            changed.append("controlling_idea")
        if isinstance(updates.get("dramatic_question"), str) and updates["dramatic_question"].strip():
            candidate["dramatic_question"] = updates["dramatic_question"].strip()[:300]
            changed.append("dramatic_question")
        profiles = updates.get("npc_profiles")
        if isinstance(profiles, list) and profiles:
            npcs = [npc for npc in candidate.get("npcs") or [] if isinstance(npc, dict)]
            by_id = {_txt(npc.get("id")): npc for npc in npcs}
            for item in profiles:
                if not isinstance(item, dict):
                    continue
                npc = by_id.get(_txt(item.get("id")))
                if npc is None:
                    continue
                for field in NARRATIVE_PROFILE_FIELDS:
                    if field not in item:
                        continue
                    value = item[field]
                    if isinstance(value, str) and not value.strip():
                        continue
                    if value in (None, "", [], {}):
                        continue
                    npc[field] = copy.deepcopy(value)
                    changed.append(f"npcs.{_txt(npc.get('id'))}.{field}")
        if not changed:
            return None, [], "no_updates"
        before_core = _core_snapshot(story)
        candidate = ensure_story_planning(candidate)
        if _core_snapshot(candidate) != before_core:
            # 防御：任何修订都不能改核心事实/拓扑/NPC 硬信息。
            return None, [], "protected_fields_changed"
        return candidate, sorted(dict.fromkeys(changed)), "applied"

    @staticmethod
    def _changed_keys(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
        keys = sorted(set(before) | set(after))
        return [
            key
            for key in keys
            if key not in {"story_review"} and before.get(key) != after.get(key)
        ]

    def review_and_revise_story(
        self,
        story: dict[str, Any],
        *,
        llm_call: LLMUpdate | None = None,
        max_revisions: int = 1,
        use_llm: bool | None = None,
    ) -> dict[str, Any]:
        current = copy.deepcopy(story or {})
        review_use_llm = (
            use_llm if use_llm is not None else bool(settings.story_review_llm_enabled)
        )
        effective_llm_call = llm_call
        if (
            review_use_llm
            and effective_llm_call is None
            and settings.llm_provider != "mock"
            and settings.deepseek_api_key
        ):
            effective_llm_call = default_llm_review_call
        initial_review = self.review_story(
            current, llm_call=effective_llm_call, use_llm=review_use_llm
        )
        review = initial_review
        revisions: list[dict[str, Any]] = []
        attempts = max(0, int(max_revisions))
        for attempt in range(1, attempts + 1):
            if not review.get("issues"):
                break
            before = copy.deepcopy(current)
            before_core = _core_snapshot(current)
            candidate = ensure_story_planning(copy.deepcopy(current))
            changed = self._changed_keys(current, candidate)
            llm_status = "not_requested"
            llm_changed: list[str] = []
            if effective_llm_call is not None and review_use_llm:
                # 仅在仍有软/硬问题时请求一次 LLM 修订。
                llm_candidate, llm_changed, llm_status = self._apply_llm_updates(
                    candidate, review, effective_llm_call
                )
                if llm_candidate is not None:
                    candidate = llm_candidate
                    changed = sorted(set(changed) | set(llm_changed))
            if _core_snapshot(candidate) != before_core:
                # 绝不允许修订覆写核心事实/拓扑；拒绝本次修订。
                revisions.append(
                    {
                        "attempt": attempt,
                        "status": "rejected_protected_change",
                        "issues": [
                            item.get("code") for item in review.get("issues") or []
                        ],
                        "changed_keys": [],
                        "diff": [],
                        "llm_status": llm_status,
                    }
                )
                break
            if not changed and not llm_changed:
                revisions.append(
                    {
                        "attempt": attempt,
                        "status": "no_change",
                        "issues": [
                            item.get("code") for item in review.get("issues") or []
                        ],
                        "changed_keys": [],
                        "diff": [],
                        "llm_status": llm_status,
                    }
                )
                break
            # 只允许派生结构/文案更新，核心快照必须保持一致。
            current = candidate
            review = self.review_story(
                current,
                llm_call=effective_llm_call,
                use_llm=review_use_llm,
            )
            revisions.append(
                {
                    "attempt": attempt,
                    "status": "revised",
                    "issues": [item.get("code") for item in before.get("issues") or []],
                    "changed_keys": changed,
                    "diff": _revision_diff(before, candidate, changed),
                    "llm_status": llm_status,
                    "review_after_ok": review.get("ok"),
                    "remaining_issue_codes": [
                        item.get("code") for item in review.get("issues") or []
                    ],
                }
            )
        llm_issues_final = list(review.get("llm_issues") or [])
        initial_llm_issues = list(initial_review.get("llm_issues") or [])
        summary = {
            **review,
            "llm_issues": llm_issues_final,
            "initial_llm_issues": initial_llm_issues,
            "llm_revision_used": any(
                item.get("llm_status") == "applied" for item in revisions
            ),
            "initial_issue_count": len(initial_review.get("issues") or []),
            "initial_ok": initial_review.get("ok"),
            "revision_count": len(
                [item for item in revisions if item.get("status") == "revised"]
            ),
            "revision_diff": [
                {
                    "attempt": item.get("attempt"),
                    "status": item.get("status"),
                    "changed_keys": list(item.get("changed_keys") or []),
                    "diff": list(item.get("diff") or []),
                    "llm_status": item.get("llm_status"),
                }
                for item in revisions
            ],
            "revisions": revisions,
            "core_snapshot_protected": _core_snapshot(story or {})
            == _core_snapshot(current),
        }
        current["story_review"] = summary
        return current


def review_and_revise_story(
    story: dict[str, Any],
    *,
    llm_call: LLMUpdate | None = None,
    max_revisions: int = 1,
    use_llm: bool | None = None,
) -> dict[str, Any]:
    return StoryReviewService().review_and_revise_story(
        story,
        llm_call=llm_call,
        max_revisions=max_revisions,
        use_llm=use_llm,
    )
