from dataclasses import dataclass, field
from typing import Any


@dataclass
class MessageView:
    id: int
    role: str
    kind: str
    text: str
    created_at: str
    # 检定等结构化消息附带原始 payload，供前端骰子动画读取点数与结果。
    payload: dict[str, Any] = field(default_factory=dict)


@dataclass
class CharacterView:
    name: str
    hp: int
    max_hp: int
    sanity: int
    max_sanity: int
    attributes: dict[str, int]
    skills: dict[str, int]
    inventory: list[str]
    story: str
    avatar: str | None = None


@dataclass
class MapTokenView:
    id: str
    name: str
    position: str
    visible: bool
    x: int | None = None
    y: int | None = None
    # player / npc；前端据此区分玩家与 NPC 标记。
    kind: str = "player"
    avatar_url: str | None = None


@dataclass
class MapZoneView:
    id: str
    name: str
    kind: str
    visible: bool
    # 内容包作者可选的 3D 场景摆位：x/z 为地面坐标，其余为尺寸。
    # 缺省时前端按区域顺序自动环形布局，不把某个模组的坐标写死在代码里。
    space: dict[str, Any] | None = None


@dataclass
class MapView:
    zones: list[MapZoneView] = field(default_factory=list)
    tokens: list[MapTokenView] = field(default_factory=list)
    mode: str = "zone"
    grid: dict[str, Any] | None = None
    # 分头场景地图：存在时前端使用独立的场景地图渲染器。
    scene_id: str | None = None
    scene_name: str | None = None
    # 3D 场景切片的全局布局参数（主题、地面尺寸等）。
    space: dict[str, Any] | None = None


@dataclass
class SessionView:
    session_id: int
    title: str
    status: str
    clock_min: int
    target_min: int
    character: CharacterView
    map: MapView
    messages: list[MessageView]
    ended: bool
    ending: str | None
    state: dict[str, Any]
    # 新字段带默认值，保证旧调用方与旧测试继续可用。
    ruleset: dict[str, Any] | None = None
    module: dict[str, Any] | None = None
    character_panel: dict[str, Any] | None = None
    members: list[dict[str, Any]] = field(default_factory=list)
    current_member_id: int | None = None
    last_seq: int = 0
    dm_mode: bool = False
    min_players: int = 1
    recommended_players: int = 1
    max_players: int = 4
    # 当前玩家待回答的次要节点问题；只对该玩家返回。
    question: dict[str, Any] | None = None
    # 当前玩家待处理的暗线线程；只对该玩家返回，且不含暗线原文。
    secret_thread: dict[str, Any] | None = None
    # 叙事高亮用的专有名词（角色/NPC/地点/道具/角色钩子），只含玩家已知项。
    narration_nouns: list[str] = field(default_factory=list)
    # 真实游玩时间：服务端按 started_at/ended_at 计算，前端只做本地秒级跳动。
    # elapsed_sec 在房间结束后冻结，不会随页面停留继续增长。
    started_at: str | None = None
    ended_at: str | None = None
    elapsed_sec: int = 0
    # 当前玩家自身的生命/状态摘要（含战斗外），用于重度状态提示与快捷操作。
    self_status: dict[str, Any] | None = None
