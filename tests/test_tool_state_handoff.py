"""同一回合连续工具必须共享状态，避免后一个工具覆盖前一个的写入。"""

from types import SimpleNamespace

from app.tools.registry import ToolRegistry


class _FakeRepo:
    def __init__(self) -> None:
        self.saved: list[dict] = []

    def update_state(self, session, room, state) -> None:  # noqa: ANN001
        self.saved.append(state)
        room.state_json = dict(state)


def test_sequential_tool_writes_are_not_lost() -> None:
    repo = _FakeRepo()
    room = SimpleNamespace(state_json={"flags": ["start"]})
    ctx = SimpleNamespace(
        session=None,
        room=room,
        state={"flags": ["start"]},
        scene_id="main",
    )
    registry = ToolRegistry(repo)

    # 第一个工具（例如 form_conclusion）写入 knows_bell_timing。
    first = registry._scene_state(ctx)
    first["flags"] = [*first["flags"], "knows_bell_timing"]
    registry._save_scene_state(ctx, first)

    # 第二个工具（例如同回合的 resolve_node）必须看到第一个工具的写入，
    # 否则会用回合开始时的旧快照回写，把结论旗标静默抹掉。
    second = registry._scene_state(ctx)
    assert "knows_bell_timing" in second["flags"]
    second["flags"] = [*second["flags"], "made_choice"]
    registry._save_scene_state(ctx, second)

    assert room.state_json["flags"] == [
        "start",
        "knows_bell_timing",
        "made_choice",
    ]


def test_solo_scene_handoff_keeps_previous_writes() -> None:
    repo = _FakeRepo()
    shared = {"scene_states": {}}
    room = SimpleNamespace(state_json=shared)
    ctx = SimpleNamespace(
        session=None,
        room=room,
        state={"clues": []},
        scene_id="solo:1",
    )
    registry = ToolRegistry(repo)

    first = registry._scene_state(ctx)
    first["clues"] = ["clue_01"]
    registry._save_scene_state(ctx, first)

    second = registry._scene_state(ctx)
    assert second["clues"] == ["clue_01"]
    second["clues"] = [*second["clues"], "clue_02"]
    registry._save_scene_state(ctx, second)

    assert room.state_json["scene_states"]["solo:1"]["state"]["clues"] == [
        "clue_01",
        "clue_02",
    ]
