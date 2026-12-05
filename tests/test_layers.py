from pathlib import Path

from app.application.platform_layers import (
    LAYERS,
    export_json,
    find_layers,
    iter_app_modules,
    layers_for_path,
    render_markdown,
    validate_registry,
)

ROOT = Path(__file__).resolve().parents[1]


def test_registry_is_valid_and_map_is_in_sync() -> None:
    assert validate_registry(ROOT) == []


def test_every_app_module_belongs_to_a_layer() -> None:
    modules = iter_app_modules(ROOT)
    assert modules
    unmapped = [path for path in modules if not layers_for_path(path)]
    assert unmapped == []


def test_every_layer_has_quantifiable_signals() -> None:
    for layer in LAYERS:
        assert layer.get("signals"), layer["id"]
        for signal in layer["signals"]:
            assert signal.get("id")
            assert signal.get("name")
            assert signal.get("source")
            assert signal.get("expect") or signal["id"] == "mode_services"


def test_generated_architecture_files_are_current() -> None:
    map_file = ROOT / "docs" / "architecture" / "PLATFORM_LAYERS.md"
    json_file = ROOT / "docs" / "architecture" / "layers.json"
    assert map_file.read_text(encoding="utf-8") == render_markdown()
    assert json_file.read_text(encoding="utf-8") == export_json()


def test_feature_search_prefers_existing_layers() -> None:
    assert any(item["layer"] == "L7" for item in find_layers("引导"))
    assert any(item["layer"] == "L1" for item in find_layers("账号"))
    assert any(item["layer"] == "L8" for item in find_layers("诊断"))
    assert find_layers("绝对不存在的功能关键词") == []
