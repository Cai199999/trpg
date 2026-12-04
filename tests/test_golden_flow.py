from fastapi.testclient import TestClient


def _start(client: TestClient) -> tuple[int, dict]:
    created = client.post("/api/v1/demo/sessions").json()
    session_id = created["session_id"]
    started = client.post(f"/api/v1/sessions/{session_id}/start").json()
    return session_id, started


def _texts(session: dict) -> list[str]:
    return [message["text"] for message in session["messages"]]


def test_golden_flow(client: TestClient) -> None:
    session_id, session = _start(client)
    assert session["status"] == "playing"
    assert "下一步做什么" in _texts(session)[0]

    # 问 NPC：只给公开信息
    session = client.post(
        f"/api/v1/sessions/{session_id}/actions",
        json={"text": "我问守塔人他在哪"},
    ).json()
    assert any("仓库" in text for text in _texts(session))
    assert all("海底的东西" not in text for text in _texts(session))

    # 关键节点 1：铁门
    session = client.post(
        f"/api/v1/sessions/{session_id}/actions",
        json={"text": "我撬开地下室铁门"},
    ).json()
    assert session["state"]["current_node_id"] == "kn_02"
    assert session["map"]["tokens"][0]["position"] == "basement"
    assert any("检定" in text for text in _texts(session))

    # 关键节点 2：日志
    session = client.post(
        f"/api/v1/sessions/{session_id}/actions",
        json={"text": "我调查守塔人的日志"},
    ).json()
    assert session["state"]["current_node_id"] == "kn_03"
    assert "clue_02" in session["state"]["clues"]

    # 关键节点 3：控制台，光柱照出崖壁下的洞口
    session = client.post(
        f"/api/v1/sessions/{session_id}/actions",
        json={"text": "我点亮灯塔控制台"},
    ).json()
    assert session["state"]["current_node_id"] == "kn_04"

    # 关键节点 4：海蚀洞
    session = client.post(
        f"/api/v1/sessions/{session_id}/actions",
        json={"text": "我下到海蚀洞查看"},
    ).json()
    assert session["state"]["current_node_id"] == "kn_05"
    assert "clue_04" in session["state"]["clues"]

    # 关键节点 5：最后的抉择，按玩家选择进入熄灭结局
    session = client.post(
        f"/api/v1/sessions/{session_id}/actions",
        json={"text": "我熄灭灯塔，放走下面的东西"},
    ).json()
    assert session["ended"] is True
    assert session["state"]["ending_id"] == "ending_break_lens"
    assert "熄灭" in (session["ending"] or "")

    # 玩家可见消息不暴露节点 ID
    assert all("kn_" not in text for text in _texts(session))

    # 事件序号连续
    events = client.get(f"/api/v1/sessions/{session_id}/events").json()
    seqs = [event["seq"] for event in events]
    assert seqs == list(range(1, len(seqs) + 1))
    assert any(event["type"] == "node.resolved" for event in events)
