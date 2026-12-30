"""测试标准 v2 契约：随机顺序插件、覆盖率配置与 CI 门禁。"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_test_tooling_dependencies_and_coverage_config() -> None:
    requirements = (ROOT / "requirements.txt").read_text(encoding="utf-8")
    assert "pytest-cov" in requirements
    assert "pytest-randomly" in requirements
    pytest_ini = (ROOT / "pytest.ini").read_text(encoding="utf-8")
    assert "pytest-randomly" in pytest_ini
    coveragerc = (ROOT / ".coveragerc").read_text(encoding="utf-8")
    assert "source = app" in coveragerc
    assert "app/static/*" in coveragerc
    assert "app/content/*" in coveragerc


def test_ci_runs_full_suite_with_random_order_and_coverage_gate() -> None:
    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(
        encoding="utf-8"
    )
    assert "--cov=app" in workflow
    assert "--cov-fail-under=85" in workflow
    assert "mysql:8.0" in workflow
    assert "MYSQL_TEST_URL" in workflow
    assert "scripts/layers.py check" in workflow
    assert "scripts/flywheel_ci.py" in workflow
    assert "scripts/quality_cycle.py" in workflow
