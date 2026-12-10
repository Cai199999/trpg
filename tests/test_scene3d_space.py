from fastapi.testclient import TestClient


def _profile(client: TestClient, slot: str) -> dict:
    profiles = client.get("/api/v1/me/profiles").json()["items"]
    return next(profile for profile in profiles if profile["slot"] == slot)


def _create_room(
    client: TestClient, module_id: str, pregen_id: str
) -> tuple[dict, int]:
    coc = _profile(client, "coc")
    created = client.post(
        "/api/v1/rooms",
        json={
            "profile_id": coc["id"],
            "ruleset_id": "coc7e",
            "content_pack_id": "core_coc7e",
            "module_id": module_id,
            "character": {"source": "pregen", "id": pregen_id},
        },
    )
    assert created.status_code == 200
    return created.json(), coc["id"]


def test_castle_scene_exposes_authored_3d_space(client: TestClient) -> None:
    room, profile_id = _create_room(
        client, "the_sleepless_castle", "william_harper"
    )
    view = client.get(
        f"/api/v1/rooms/{room['session_id']}",
        params={"profile_id": profile_id},
    ).json()

    map_view = view["map"]
    assert map_view["space"]["theme"] == "manor"
    assert map_view["space"]["width"] == 14

    zones = {zone["id"]: zone for zone in map_view["zones"]}
    assert set(zones) == {
        "gate",
        "hall",
        "mirror_gallery",
        "cellar",
        "tower_room",
        "chapel",
    }
    for zone in zones.values():
        assert zone["space"] is not None
        assert {"x", "z", "width", "depth", "height"} <= set(zone["space"])
    # 地窖下沉、钟楼最高：内容包作者直接控制 3D 摆位。
    assert zones["cellar"]["space"]["elevation"] == -0.5
    assert zones["chapel"]["space"]["height"] > zones["hall"]["space"]["height"]


def test_module_without_space_keeps_frontend_fallback(client: TestClient) -> None:
    room, profile_id = _create_room(client, "the_thirteenth_bell", "reporter")
    view = client.get(
        f"/api/v1/rooms/{room['session_id']}",
        params={"profile_id": profile_id},
    ).json()

    map_view = view["map"]
    assert map_view["space"] is None
    assert all(zone["space"] is None for zone in map_view["zones"])
