from app.application.context_service import ContextService
from app.application.diagnosis_service import diagnose_snapshots
from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.infrastructure.content.loader import ContentPackLoader
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session


def _coc_room() -> tuple[int, dict]:
    profile = next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "coc"
    )
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="coc7e",
            content_pack_id="core_coc7e",
            module_id="the_thirteenth_bell",
            character={"source": "pregen", "id": "reporter"},
        )
    )
    return room_id, profile


def test_context_contains_required_facts_and_meta() -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    repo = GameRepository()
    with db_session() as session:
        room = repo.get_room(session, room_id)
        assert room is not None
        context = ContextService(repo).build(
            session, room, "action", "随便看看", phase="narrate"
        )
    assert context["required_facts"]
    assert context["context_meta"]["required_facts_count"] >= 1
    assert 0.0 <= context["context_meta"]["required_fact_recall"] <= 1.0
    assert isinstance(context["context_meta"]["required_facts_missing"], list)


def test_snapshot_records_required_fact_recall() -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    service.act(room_id, "我四处看看", profile_id=profile["id"])
    snapshots = service.list_turn_snapshots(room_id, profile["id"])
    action = next(
        item["payload"]
        for item in snapshots
        if item["payload"].get("entry_kind") == "action"
    )
    assert 0.0 <= action["required_fact_recall"] <= 1.0
    assert isinstance(action["missing_required_facts"], list)


def test_content_pack_declares_required_facts() -> None:
    pack = ContentPackLoader().get("core_coc7e")
    module = pack.module("the_thirteenth_bell")
    node = next(item for item in module.data["key_nodes"] if item["id"] == "kn_01")
    assert node["required_facts"]
    schema = pack.run_sheet_schema
    properties = schema["properties"]["key_nodes"]["items"]["properties"]
    assert properties["required_facts"]["type"] == "array"


def test_diagnosis_flags_low_required_fact_recall() -> None:
    snapshots = [
        {
            "payload": {
                "turn_id": f"t{i}",
                "entry_kind": "action",
                "intent_label": "investigate",
                "routing_decision": {},
                "tool_calls": [],
                "required_fact_recall": 0.5,
                "missing_required_facts": ["缺失事实"],
                "extra": {},
                "ending_reachability_check": {"ending_count": 1},
            }
        }
        for i in range(3)
    ]
    report = diagnose_snapshots(snapshots, room_id=1, ruleset_mode="coc")
    codes = {finding["code"] for finding in report["findings"]}
    assert "rag.required_fact_miss" in codes
    assert report["metrics"]["required_fact_recall_avg"] == 0.5
    assert report["metrics"]["required_fact_missing"] == 3
