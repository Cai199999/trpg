import json
from pathlib import Path
from typing import Any

import pytest

from app.domain.errors import GameError
from app.infrastructure.content.loader import ContentPackLoader


def _write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def _build_pack(
    root: Path,
    *,
    ruleset_id: str = "custom_d100",
    license_info: dict[str, Any] | None = None,
    mock_tools: tuple[str, ...] = ("roll_dice",),
    module_path: str = "modules/demo.json",
    extra_manifest: dict[str, Any] | None = None,
) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    _write_json(root / "schemas" / "character.schema.json", {})
    _write_json(root / "schemas" / "run_sheet.schema.json", {})
    _write_json(
        root / "modules" / "demo.json",
        {
            "id": "demo",
            "title": "测试模组",
            "ruleset": {"id": ruleset_id, "version": "1.0"},
            "premise": "一段可以公开的前提。",
            "key_nodes": [{"id": "kn_01", "title": "秘密节点"}],
            "clues": [{"id": "clue_01", "text": "秘密线索", "node_id": "kn_01"}],
            "npcs": [{"id": "npc", "name": "NPC", "secret": "秘密真相"}],
            "endings": [{"id": "end", "summary": "秘密结局"}],
            "duration": {"target_min": 30},
            "players": {"min": 1, "recommended": 1, "max": 4},
            "content_rating": "mature",
        },
    )
    _write_json(
        root / "mock" / "demo.json",
        {
            "stages": [
                {
                    "id": "start",
                    "when": {"mode": "start"},
                    "narration": "开场",
                    "tool_calls": [{"tool": tool} for tool in mock_tools],
                }
            ],
            "fallback": "然后呢？",
        },
    )
    if license_info is None:
        license_info = {
            "spdx": "LicenseRef-Original",
            "name": "原创",
            "attribution": "原创内容",
        }
    manifest = {
        "manifest_version": "1.0",
        "id": root.name,
        "version": "1.0.0",
        "kind": "sample",
        "title": "测试包",
        "ruleset": {
            "id": ruleset_id,
            "supported_versions": ["1.0"],
            "character_schemas": {"1.0": "1.0"},
        },
        "license": license_info,
        "modules": [
            {
                "id": "demo",
                "path": module_path,
                "schema_version": "1.0",
                "title": "测试模组",
                "mock_script": "mock/demo.json",
            }
        ],
        "character_schema": {"path": "schemas/character.schema.json"},
        "run_sheet_schema": {"path": "schemas/run_sheet.schema.json"},
        "tools": {"allow": ["roll_dice", "move_token"]},
    }
    if extra_manifest:
        manifest.update(extra_manifest)
    _write_json(root / "manifest.json", manifest)
    return root


def test_load_valid_pack_and_hide_secrets(tmp_path: Path) -> None:
    _build_pack(tmp_path / "demo_pack")
    loader = ContentPackLoader(tmp_path)

    pack = loader.get("demo_pack", "1.0.0")

    assert pack.ruleset_id == "custom_d100"
    assert pack.allowed_tools == ("roll_dice", "move_token")
    module = pack.module("demo")
    assert module.data["npcs"][0]["secret"] == "秘密真相"
    summary_text = json.dumps(module.summary, ensure_ascii=False)
    assert "秘密真相" not in summary_text
    assert "秘密节点" not in summary_text
    assert "秘密线索" not in summary_text
    assert "秘密结局" not in summary_text
    assert module.summary["premise"] == "一段可以公开的前提。"


def test_cache_returns_same_object(tmp_path: Path) -> None:
    _build_pack(tmp_path / "demo_pack")
    loader = ContentPackLoader(tmp_path)

    assert loader.get("demo_pack") is loader.get("demo_pack")


def test_path_traversal_is_rejected(tmp_path: Path) -> None:
    _build_pack(tmp_path / "demo_pack", module_path="../evil.json")
    loader = ContentPackLoader(tmp_path)

    with pytest.raises(GameError) as exc:
        loader.get("demo_pack")
    assert exc.value.code == "CONTENT_PACK_INVALID"


def test_mock_tool_must_be_allowed(tmp_path: Path) -> None:
    _build_pack(tmp_path / "demo_pack", mock_tools=("admin_reset",))
    loader = ContentPackLoader(tmp_path)

    with pytest.raises(GameError) as exc:
        loader.get("demo_pack")
    assert "未授权工具" in exc.value.message


def test_dnd_requires_cc_by_license_and_notice(tmp_path: Path) -> None:
    _build_pack(
        tmp_path / "dnd_pack",
        ruleset_id="dnd5e_srd",
        license_info={
            "spdx": "MIT",
            "name": "错误许可",
            "attribution": "某作者",
        },
    )
    loader = ContentPackLoader(tmp_path)

    with pytest.raises(GameError) as exc:
        loader.get("dnd_pack")
    assert "CC-BY-4.0" in exc.value.message


def test_dnd_with_cc_by_and_notice_is_valid(tmp_path: Path) -> None:
    root = _build_pack(
        tmp_path / "dnd_pack",
        ruleset_id="dnd5e_srd",
        license_info={
            "spdx": "CC-BY-4.0",
            "name": "CC BY 4.0",
            "url": "https://creativecommons.org/licenses/by/4.0/",
            "attribution": "SRD 5.1 by Wizards of the Coast",
            "notice_file": "NOTICE.md",
        },
    )
    (root / "NOTICE.md").write_text("SRD 5.1 attribution", encoding="utf-8")
    loader = ContentPackLoader(tmp_path)

    pack = loader.get("dnd_pack")
    assert pack.license["spdx"] == "CC-BY-4.0"


def test_real_custom_lighthouse_pack_loads() -> None:
    pack = ContentPackLoader().get("custom_lighthouse", "1.0.0")

    assert pack.ruleset_id == "custom_d100"
    assert pack.supported_versions == ("1.0", "2.0")
    module = pack.module("lighthouse_30")
    assert module.title == "灯塔最后一夜"
    assert module.mock_script and module.mock_script["stages"]
    assert "reporter" in pack.pregens
    assert module.summary["premise"]
    assert "secret" not in json.dumps(module.summary, ensure_ascii=False)


def test_coc_module_declares_key_items_schema() -> None:
    pack = ContentPackLoader().get("core_coc7e")
    module = pack.module("the_thirteenth_bell")
    node = next(
        item for item in module.data["key_nodes"] if item["id"] == "kn_04"
    )
    assert node["key_items"][0]["name"] == "钟腹刻名拓片"
    schema = pack.run_sheet_schema
    key_items = schema["properties"]["key_nodes"]["items"]["properties"]["key_items"]
    assert key_items["type"] == "array"
    assert key_items["items"]["required"] == ["name"]


def test_coc_requires_compatibility_notice(tmp_path: Path) -> None:
    _build_pack(
        tmp_path / "coc_pack",
        ruleset_id="coc7e",
        license_info={
            "spdx": "LicenseRef-Original",
            "name": "原创",
            "attribution": "原创内容",
        },
    )
    loader = ContentPackLoader(tmp_path)

    with pytest.raises(GameError) as exc:
        loader.get("coc_pack")
    assert "非官方兼容声明" in exc.value.message
