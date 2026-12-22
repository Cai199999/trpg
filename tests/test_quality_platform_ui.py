"""叙事质量中台控制台入口与静态资源回归。"""

from fastapi.testclient import TestClient


def test_quality_platform_page_is_served_with_console_sections(client: TestClient) -> None:
    response = client.get("/quality-platform")
    assert response.status_code == 200
    html = response.text
    assert "叙事质量中台" in html
    assert "提交完整故事 .md" in html
    assert "任务队列" in html
    assert "脱敏经验卡治理" in html
    assert "趋势与差异" in html
    assert "其他测评中台" in html
    assert "/other-evaluations" in html
    assert "/quality-platform" in html
    assert "api/v1/quality-platform" in html
    assert "script" in html
