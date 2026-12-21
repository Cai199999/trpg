"""前端 Vite 化配置与入口回退测试。"""

from __future__ import annotations

import json
from pathlib import Path


def test_vite_project_config_and_entry() -> None:
    package = json.loads(Path("package.json").read_text(encoding="utf-8"))
    assert package["private"] is True
    assert package["scripts"]["dev"].startswith("vite")
    assert package["scripts"]["build"].startswith("vite build")
    assert any(key.startswith("vite") for key in package["devDependencies"])

    config = Path("vite.config.js").read_text(encoding="utf-8")
    assert 'root: "app/static"' in config
    assert '"/api"' in config
    assert '"/ws"' in config
    assert "ws: true" in config
    assert "/static/dist/" in config

    html = Path("app/static/index.html").read_text(encoding="utf-8")
    assert '<base href="/static/" />' in html
    assert '<script type="module" src="./app.js?v=20261217-04"></script>' in html
    assert 'href="./style.css?v=20261217-01"' in html


def test_frontend_index_prefers_built_dist_and_falls_back(tmp_path: Path) -> None:
    from app.config import resolve_frontend_index

    static_dir = tmp_path / "static"
    static_dir.mkdir()
    source = static_dir / "index.html"
    source.write_text("<html>source</html>", encoding="utf-8")
    assert resolve_frontend_index(static_dir) == source

    dist = static_dir / "dist"
    dist.mkdir()
    built = dist / "index.html"
    built.write_text("<html>built</html>", encoding="utf-8")
    assert resolve_frontend_index(static_dir) == built


def test_frontend_skips_story_prep_for_preset_host_dm() -> None:
    script = Path("app/static/app.js").read_text(encoding="utf-8")
    assert "created.state?.story_prep_skipped" in script
    assert 'config.story_source === "preset"' in script
    assert "if (config.dm_mode && !skipStoryPrep) openStoryPrep();" in script
