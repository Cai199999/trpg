"""P1 内容具体性：结构化案件事实驱动线索/结论/世界书/NPC 知识与指标。"""

from __future__ import annotations

from app.application.story_eval_service import case_fact_report
from app.application.story_generator_service import StoryGeneratorService
from app.domain.story_blueprint import (
    check_projection_drift,
    create_story_blueprint,
    project_blueprint_to_run_sheet,
)


def _story() -> dict:
    return StoryGeneratorService().generate(
        ruleset_id="custom_d100",
        ruleset_version="2.0",
        character_schema_version="2.0",
        tags=["urban_legend", "investigation", "dark"],
        difficulty="standard",
        duration_min=30,
        adventure="海边的雾夜灯塔附近连续有人失踪，调查者需要在潮水涨满前查清真相",
        character={
            "name": "记者",
            "important_person": "失踪的守塔人",
            "meaningful_place": "海边的旧灯塔",
            "precious_item": "采访笔记本",
        },
        seed=3,
    )


def test_generated_story_has_complete_structured_case_facts() -> None:
    sheet = _story()
    facts = sheet.get("case_facts")
    assert isinstance(facts, dict)
    for key in ("subject", "place", "item", "time_anchor", "motive", "cause"):
        assert str(facts.get(key) or "").strip()
    assert facts["subject"] == "失踪的守塔人"
    assert facts["place"] == "海边的旧灯塔"
    chain = facts.get("causal_chain") or []
    assert len(chain) == len(sheet["key_nodes"])
    for item in chain:
        for field in ("who", "when", "where", "what", "why", "evidence"):
            assert str(item.get(field) or "").strip(), (item, field)
    assert all(node.get("required_facts") for node in sheet["key_nodes"])


def test_case_facts_drive_specific_clues_conclusions_worldbook_and_npc() -> None:
    sheet = _story()
    facts = sheet["case_facts"]
    subject = facts["subject"]
    place = facts["place"]
    motive = facts["motive"]
    cause = facts["cause"]

    clue_texts = [clue["text"] for clue in sheet["clues"]]
    assert len(set(clue_texts)) == len(clue_texts)
    evidence_values = {
        item["evidence"] for item in facts["causal_chain"]
    }
    for clue in sheet["clues"]:
        combined = clue["text"] + clue.get("critical_detail", "")
        assert (
            subject in combined
            or place in combined
            or any(piece in combined for piece in evidence_values)
        ), clue
    conclusion = sheet["conclusions"][0]["text"]
    assert subject in conclusion and place in conclusion
    assert motive in conclusion and cause in conclusion

    knowledge = " ".join(sheet["npcs"][0]["knowledge"])
    assert subject in knowledge and place in knowledge and motive in knowledge
    worldbook = " ".join(item["text"] for item in sheet["worldbook"])
    assert subject in worldbook and place in worldbook and motive in worldbook
    assert "需要调查或调查能力推进" not in worldbook
    assert "想推进就必须面对" not in knowledge

    signals = sheet["narrative_signals"]["conflict"]
    assert subject in signals["goal"]
    assert place in signals["goal"]


def test_case_facts_survive_blueprint_roundtrip_and_metric_is_complete() -> None:
    sheet = _story()
    blueprint = create_story_blueprint(sheet, source="generated", status="approved")
    projected = project_blueprint_to_run_sheet(blueprint)
    assert projected["case_facts"] == sheet["case_facts"]
    assert check_projection_drift(
        blueprint, {**sheet, "blueprint": blueprint}
    ) == []
    report = case_fact_report(sheet)
    assert report["available"] is True
    assert report["complete_fact_rate"] == 1.0
    assert report["clue_specificity_rate"] == 1.0
    assert report["npc_knowledge_specificity_rate"] == 1.0
    assert report["worldbook_specificity_rate"] == 1.0
    assert report["conclusion_specificity_rate"] == 1.0


def test_long_story_single_path_does_not_shrink_too_much() -> None:
    service = StoryGeneratorService()

    def path_length(sheet: dict) -> int:
        nodes = {node["id"]: node for node in sheet["key_nodes"]}
        current = sheet["key_nodes"][0]["id"]
        seen: set[str] = set()
        while current and current not in seen:
            seen.add(current)
            links = nodes[current].get("links") or []
            current = links[0]["to"] if links else None
        return len(seen)

    for minutes, minimum_path in ((45, 8), (60, 10)):
        generated = service.generate(
            ruleset_id="custom_d100",
            ruleset_version="2.0",
            character_schema_version="2.0",
            tags=["mystery", "investigation", "dark"],
            difficulty="standard",
            duration_min=minutes,
            seed=7,
        )
        total = len(generated["key_nodes"])
        if minutes <= 45:
            assert 10 <= total <= 12
        else:
            assert 12 <= total <= 15
        assert path_length(generated) >= minimum_path
        # 总数仍在预算内，分支/单点组合后仍保留 guaranteed 结局。
        assert any(e.get("guaranteed") for e in generated["endings"])


def test_case_fact_report_accepts_paraphrased_model_generated_facts() -> None:
    sheet = _story()
    # 模拟分阶段 LLM 生成时对同一事实的自然改写（保留关键名词与关系）。
    sheet["clues"] = [
        {
            "id": "clue_01",
            "text": "登记册的红圈指向海边旧灯塔，失踪的守塔人曾在那里留下衣物碎片。",
            "critical_detail": "红圈与旧灯塔附近的衣物碎片相互印证。",
        }
    ]
    sheet["npcs"][0]["knowledge"] = ["失踪的守塔人最后出现在海边旧灯塔附近。"]
    sheet["worldbook"] = [
        {"id": "wb", "text": "失踪的守塔人与海边旧灯塔的线索有关，衣物碎片被人为保留。"}
    ]
    sheet["conclusions"] = [
        {"id": "c", "text": "海边旧灯塔的失踪并非意外，衣物碎片和采访笔记本缺口相互印证。"}
    ]
    report = case_fact_report(sheet)
    assert report["clue_specificity_rate"] == 1.0
    assert report["npc_knowledge_specificity_rate"] == 1.0
    assert report["worldbook_specificity_rate"] == 1.0
    assert report["conclusion_specificity_rate"] == 1.0
    assert "bigram" in report["method"]
