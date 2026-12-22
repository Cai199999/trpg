"""准备阶段故事梗概与饰演模式角色创建用的故事角色上下文。

只做数据投影：故事梗概和角色资料来自故事生成结果（含主持人确认的 brief），
不在这里编造职业或人物设定；角色 Agent 负责在此基础上向玩家推荐角色。
"""

from __future__ import annotations

from typing import Any

from app.domain.play_mode import STORY_GENERATION_GUIDANCE, play_mode_label

_PROFILE_HOOK_KEYS = (
    ("important_person", "重要之人"),
    ("meaningful_place", "意义深长之地"),
    ("precious_item", "珍贵之物"),
)


def _text(value: Any, limit: int = 300) -> str:
    return " ".join(str(value or "").split()).strip()[:limit]


def _text_list(value: Any, *, limit: int = 6) -> list[str]:
    if not isinstance(value, (list, tuple)):
        return []
    items: list[str] = []
    for item in value:
        text = _text(item, 80)
        if text and text not in items:
            items.append(text)
        if len(items) >= limit:
            break
    return items


def _story_brief(state: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(state, dict):
        return {}
    brief = state.get("story_brief")
    return brief if isinstance(brief, dict) else {}


def prep_synopsis_text(
    run_sheet: dict[str, Any] | None,
    state: dict[str, Any] | None = None,
    *,
    fallback_title: str = "",
) -> str:
    """准备阶段聊天区展示的公开故事梗概（不含 gm_truth/隐藏节点）。"""
    run_sheet = run_sheet if isinstance(run_sheet, dict) else {}
    brief = _story_brief(state)
    synopsis = _text(brief.get("synopsis") or run_sheet.get("premise"), 1600)
    # 历史数据里可能把玩法模式的内部生成指令拼进了 premise；展示前剔除。
    for guidance in STORY_GENERATION_GUIDANCE.values():
        if guidance and guidance in synopsis:
            synopsis = synopsis.replace(guidance, "").strip()
    synopsis = _text(synopsis, 1200)
    if not synopsis:
        return ""
    title = _text(
        brief.get("title") or run_sheet.get("title") or fallback_title, 120
    )
    if title and title not in {"未命名故事"}:
        return f"《{title}》\n梗概：{synopsis}"
    return f"梗概：{synopsis}"


def _protagonist_arc(profile: dict[str, Any], run_sheet: dict[str, Any]) -> dict[str, str]:
    arc = profile.get("arc") if isinstance(profile.get("arc"), dict) else {}
    if not arc:
        for item in run_sheet.get("character_arcs") or []:
            if not isinstance(item, dict):
                continue
            character_id = str(item.get("character_id") or "")
            if character_id == "protagonist":
                arc = item.get("arc") if isinstance(item.get("arc"), dict) else {}
                break
    # 转折点常直接含隐藏真相线索，只保留开场/收束状态给玩家侧角色 Agent。
    return {
        "start_state": _text(arc.get("start_state"), 180),
        "end_state": _text(arc.get("end_state"), 180),
    }


def _public_protagonist_profile(
    profile: dict[str, Any], run_sheet: dict[str, Any]
) -> dict[str, Any]:
    voice = profile.get("voice") if isinstance(profile.get("voice"), dict) else {}
    hooks = {
        key: _text(profile.get(key), 120)
        for key, _label in _PROFILE_HOOK_KEYS
        if _text(profile.get(key), 120)
    }
    return {
        "id": "protagonist",
        "name": _text(profile.get("name"), 80),
        "occupation": _text(profile.get("occupation"), 80),
        "public_identity": _text(profile.get("public_identity"), 180),
        "traits": _text_list(profile.get("traits"), limit=6),
        "desire": _text(profile.get("desire"), 240),
        "flaw": _text(profile.get("flaw"), 180),
        "belief": _text(profile.get("belief"), 180),
        "mask": _text(profile.get("mask"), 180),
        "voice_tone": _text(voice.get("tone"), 80),
        "relationship_binding": _text(
            profile.get("relationship_binding") or profile.get("hooks_text"), 240
        ),
        "hooks": hooks,
        "arc": _protagonist_arc(profile, run_sheet),
    }


def build_roleplay_character_context(
    run_sheet: dict[str, Any] | None,
    state: dict[str, Any] | None = None,
    *,
    play_mode: str = "roleplay",
    story_source: str = "generated",
) -> dict[str, Any] | None:
    """饰演模式下给角色 Agent / 角色创建表单的故事角色上下文。

    - 仅饰演模式与生成式故事启用；预设故事使用预设角色池，调查模式角色与故事解耦；
    - 只投影故事生成结果中的角色资料，不包含 gm_truth、NPC 秘密或隐藏真相字段；
    - 先给出一份来自 protagonist_profile 的推荐方向，剩余语义推荐交给角色 Agent。
    """
    if str(play_mode or "") != "roleplay":
        return None
    if str(story_source or "") == "preset":
        return None
    run_sheet = run_sheet if isinstance(run_sheet, dict) else {}
    profile = run_sheet.get("protagonist_profile")
    if not isinstance(profile, dict) or not profile:
        return None
    brief = _story_brief(state)
    title = _text(run_sheet.get("title"), 120)
    premise = _text(brief.get("synopsis") or run_sheet.get("premise"), 800)
    protagonist = _public_protagonist_profile(profile, run_sheet)

    npcs: list[dict[str, str]] = []
    for npc in run_sheet.get("npcs") or []:
        if not isinstance(npc, dict):
            continue
        name = _text(npc.get("name"), 60)
        role = _text(npc.get("public_identity") or npc.get("role"), 100)
        if name:
            npcs.append({"name": name, "role": role})
        if len(npcs) >= 6:
            break

    occupation = protagonist["occupation"] or "调查者"
    role_title = occupation
    role_summary = protagonist["public_identity"]
    if role_summary == role_title or role_summary == f"{occupation}（{occupation}）":
        role_summary = protagonist["desire"]
    recommended_role = {
        "id": "story_protagonist",
        "title": role_title,
        "name_hint": (
            protagonist["name"]
            if protagonist["name"] not in {"", "调查者", "主角"}
            else ""
        ),
        "summary": role_summary,
        "traits": list(protagonist["traits"]),
        "story_hook": protagonist["relationship_binding"],
        "motivation": protagonist["desire"],
        "source": "story_protagonist_profile",
    }

    lines = [f"本局故事《{title}》为{play_mode_label('roleplay')}模式。"]
    lines.append(f"根据故事生成的角色信息，推荐方向：{role_title}")
    if role_summary:
        lines.append(f"定位：{role_summary}")
    if protagonist["traits"]:
        lines.append("性格关键词：" + "、".join(protagonist["traits"][:4]))
    if protagonist["relationship_binding"]:
        lines.append(f"与故事的联系：{protagonist['relationship_binding']}")
    if protagonist["desire"]:
        lines.append(f"角色动机：{protagonist['desire']}")
    if npcs:
        lines.append(
            "故事中的相关人物："
            + "、".join(f"{item['name']}（{item['role']}）" for item in npcs[:3])
        )
    lines.append("你可以采用这个方向，或告诉我你想调整的职业、背景与关系。")

    return {
        "title": title,
        "premise": premise,
        "opening": _text(run_sheet.get("opening"), 400),
        "play_mode": "roleplay",
        "play_mode_label": play_mode_label("roleplay"),
        "protagonist": protagonist,
        "npcs": npcs,
        "recommended_roles": [recommended_role],
        "opening_message": "\n".join(lines),
    }
