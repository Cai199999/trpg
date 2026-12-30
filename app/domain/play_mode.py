"""房间玩法模式：调查 / 饰演，以及角色背景/暗线的默认注入策略。

- 调查（investigation）：玩家角色只作为调查员层次进入故事，角色背景与
  暗线默认不注入，故事生成剥离具体玩家角色；
- 饰演（roleplay）：玩家角色与故事环环相扣，默认注入背景与暗线；
- 旧房间缺少 ``play_mode`` 字段时按 ``roleplay`` 兼容；
- 人类 KP 显式设置的注入策略优先级高于模式默认值。
"""

from __future__ import annotations

from typing import Any

VALID_PLAY_MODES = ("investigation", "roleplay")
DEFAULT_PLAY_MODE = "roleplay"
PLAY_MODE_LABELS: dict[str, str] = {
    "investigation": "调查",
    "roleplay": "饰演",
}
VALID_STORY_INJECTIONS = ("none", "story_agent", "kp")

# 角色背景、钩子与暗线字段：可见性由玩法模式与注入策略统一决定，
# 不可见时对所有 LLM 调用（故事生成、主持、临时分支、新链、审查）全程不可见。
STORY_PRIVATE_CHARACTER_FIELDS = (
    "background",
    "secret_line",
    "story",
    "solo_hook",
    "key_connections",
    "important_person",
    "meaningful_place",
    "precious_item",
)
CHARACTER_INFO_VISIBLE = "visible"
CHARACTER_INFO_HIDDEN = "hidden"


def character_visibility_policy(
    play_mode: Any, story_injection: Any = ""
) -> str:
    """角色信息对 LLM 的可见性策略：调查模式强制不可见；饰演模式按注入策略。"""
    if normalize_play_mode(play_mode) == "investigation":
        return CHARACTER_INFO_HIDDEN
    mode = str(story_injection or "").strip().lower() or "story_agent"
    return CHARACTER_INFO_VISIBLE if mode == "story_agent" else CHARACTER_INFO_HIDDEN


def character_private_fields(sheet: dict[str, Any] | None) -> list[str]:
    source = sheet if isinstance(sheet, dict) else {}
    return [
        str(source.get(field) or "").strip()
        for field in STORY_PRIVATE_CHARACTER_FIELDS
        if str(source.get(field) or "").strip()
    ]


def character_for_llm(
    sheet: dict[str, Any] | None,
    *,
    play_mode: Any,
    story_injection: Any = "",
) -> dict[str, Any]:
    """统一角色信息可见性投影：不可见时移除背景/钩子/暗线字段。"""
    import copy

    source = sheet if isinstance(sheet, dict) else {}
    if character_visibility_policy(play_mode, story_injection) == CHARACTER_INFO_VISIBLE:
        return copy.deepcopy(source)
    cleaned = copy.deepcopy(source)
    for field in STORY_PRIVATE_CHARACTER_FIELDS:
        cleaned.pop(field, None)
    return cleaned


def character_hidden_terms(
    sheet: dict[str, Any] | None,
    *,
    play_mode: Any,
    story_injection: Any = "",
) -> list[str]:
    """返回不可见角色信息原文片段，用于泄漏检查（长度过短的忽略）。"""
    if character_visibility_policy(play_mode, story_injection) == CHARACTER_INFO_VISIBLE:
        return []
    return [field for field in character_private_fields(sheet) if len(field) >= 4]


def normalize_play_mode(value: Any) -> str:
    text = str(value or "").strip().lower()
    return text if text in VALID_PLAY_MODES else DEFAULT_PLAY_MODE


def play_mode_label(value: Any) -> str:
    return PLAY_MODE_LABELS[normalize_play_mode(value)]


def room_play_mode(room: Any) -> str:
    """读取房间玩法模式；旧房间/缺失时按饰演模式兼容。

    预设故事不提供玩法模式选择，始终按饰演默认规则处理（其中非预设角色
    由 resolve_story_injection 按“调查员”规则默认不注入）。
    兼容两种输入：ORM 的 Room 对象（读取 state_json）或直接传入 state dict。
    """
    if isinstance(room, dict):
        state = room
        story_source = str(state.get("story_source") or "")
    else:
        state = getattr(room, "state_json", None)
        story_source = str(
            getattr(room, "story_source", None)
            or (
                (state or {}).get("story_source")
                if isinstance(state, dict)
                else ""
            )
            or ""
        )
    if story_source == "preset":
        return DEFAULT_PLAY_MODE
    if isinstance(state, dict) and state.get("play_mode"):
        return normalize_play_mode(state.get("play_mode"))
    return DEFAULT_PLAY_MODE


def preset_character_ids(pack: Any, module_id: str | None) -> set[str]:
    """返回当前预设故事允许的预设角色 ID 集合。"""
    pregens = getattr(pack, "pregens", None)
    if not isinstance(pregens, dict):
        return set()
    module = str(module_id or "")
    generated = module.startswith("generated_")
    ids: set[str] = set()
    for key, item in pregens.items():
        module_ids = getattr(item, "module_ids", None)
        if not module_ids:
            ids.add(str(key))
            continue
        if generated or module in set(str(value) for value in module_ids):
            ids.add(str(key))
    return ids


def is_preset_character(
    sheet: dict[str, Any] | None, pack: Any, module_id: str | None
) -> bool:
    """判断角色卡是否属于当前预设故事的预设角色（非预设角色视为调查员）。"""
    if not isinstance(sheet, dict):
        return False
    pregen_id = str(sheet.get("_pregen_id") or "").strip()
    if not pregen_id:
        return False
    return pregen_id in preset_character_ids(pack, module_id)


def mode_default_injection(play_mode: Any, dm_mode: bool) -> str:
    """模式本身的默认注入策略（无人类 KP 覆盖时使用）。"""
    if normalize_play_mode(play_mode) == "investigation":
        return "none"
    return "kp" if dm_mode else "story_agent"


def resolve_story_injection(
    *,
    play_mode: Any,
    dm_mode: bool,
    kp_story_injection: Any = "",
    character_origin: str = "",
    is_preset_story: bool = False,
    is_preset_character: bool = False,
) -> str:
    """解析单个角色最终使用的背景/暗线注入方式。

    优先级：人类 KP 显式设置 > 调查模式不注入 >
    预设故事中的非预设角色按调查员处理（默认不注入）> 赛后保留角色不注入 >
    饰演模式默认（AI 主持提交给主持 Agent / 人类 KP 模式提交给 KP）。
    """
    override = str(kp_story_injection or "").strip().lower()
    if dm_mode and override in VALID_STORY_INJECTIONS:
        return override
    if normalize_play_mode(play_mode) == "investigation":
        return "none"
    if is_preset_story and not is_preset_character:
        return "none"
    if str(character_origin or "") == "retained":
        return "none"
    return "kp" if dm_mode else "story_agent"


# 故事生成/筹备的提示词约束放在领域模块，避免在流程里散落硬编码分支。
STORY_GENERATION_GUIDANCE: dict[str, str] = {
    "investigation": (
        "本局为调查模式：不要把故事主线绑定到任何具体玩家角色或角色背景；"
        "不要假设固定玩家角色（PR）；专注生成高质量故事梗概、事件因果、"
        "线索推进与可独立成立的叙事结构。"
    ),
    "roleplay": (
        "本局为饰演模式：故事可与玩家角色环环相扣；"
        "若需要假设玩家角色位置，使用可替换的临时/占位角色，"
        "避免写死明确、无可替代的具体玩家角色，后续由真实玩家进入。"
    ),
}

STORY_PREP_GUIDANCE: dict[str, str] = {
    "investigation": (
        "本房间为调查模式：故事筹备不要假设一群 PR/玩家角色，"
        "所有玩家角色只作为调查员层次参与；侧重打磨高质量叙事概述、"
        "事件结构与线索推进，不改写玩家角色背景或暗线。"
    ),
    "roleplay": (
        "本房间为饰演模式：故事筹备按有角色的形式打磨；"
        "假设 PR 角色时避免使用明确、无可替代的关键角色，"
        "因为后续由真实玩家进入；可按需调用角色 Agent 生成可供玩家"
        "参考或选用的候选角色（故事与暗线）。"
    ),
}


def story_generation_guidance(play_mode: Any) -> str:
    return STORY_GENERATION_GUIDANCE[normalize_play_mode(play_mode)]


def story_prep_guidance(play_mode: Any) -> str:
    return STORY_PREP_GUIDANCE[normalize_play_mode(play_mode)]
