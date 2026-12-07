"""CoC 单模式浏览器冒烟：登录门 → 模式卡 → 大厅 → 建房弹窗。

前置：`scripts/run_house.py --mode coc --port 8901` 已运行。
用法：
    .venv/bin/python scripts/coc_browser_smoke.py
"""

from __future__ import annotations

import os
import time
from pathlib import Path

from selenium import webdriver
from selenium.common.exceptions import StaleElementReferenceException
from selenium.webdriver.common.by import By
from selenium.webdriver.firefox.options import Options
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

BASE_URL = os.environ.get("COC_BASE_URL", "http://127.0.0.1:8901")
ROOT = Path(__file__).resolve().parents[1]


def check(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(f"[FAIL] {message}")
    print(f"[ok] {message}")


def main() -> None:
    options = Options()
    options.binary_location = os.environ.get(
        "FIREFOX_BINARY", "/snap/firefox/current/usr/lib/firefox/firefox"
    )
    options.add_argument("-headless")
    options.add_argument("--width=1440")
    options.add_argument("--height=1000")
    driver = webdriver.Firefox(options=options)
    wait = WebDriverWait(driver, 15)
    try:
        driver.get(BASE_URL)
        demo = wait.until(EC.element_to_be_clickable((By.ID, "auth-gate-demo")))
        check(demo.is_displayed(), "登录门显示 Demo 入口")
        demo.click()

        # 模式卡会先按本地档案渲染，再被 portal 汇总刷新一次；重试取稳定节点。
        mode_card = None
        for _ in range(30):
            cards = driver.find_elements(By.CSS_SELECTOR, ".mode-card")
            if len(cards) == 1:
                try:
                    if "CoC" in cards[0].text:
                        mode_card = cards[0]
                        break
                except StaleElementReferenceException:
                    pass
            time.sleep(0.2)
        check(mode_card is not None, "只显示一个 CoC 模式入口")
        mode_card.click()
        lobby = wait.until(EC.visibility_of_element_located((By.ID, "lobby-view")))
        check(lobby.is_displayed(), "进入 CoC 大厅")
        label = driver.find_element(By.ID, "lobby-mode-label").text
        check("CoC" in label, f"大厅标签为 CoC：{label}")
        switch = driver.find_element(By.ID, "lobby-switch-mode")
        check(not switch.is_displayed(), "单模式部署隐藏切换模式")

        create = wait.until(EC.element_to_be_clickable((By.ID, "create-room-btn")))
        create.click()
        modal = wait.until(
            EC.visibility_of_element_located((By.ID, "create-room-modal"))
        )
        check(modal.is_displayed(), "建房弹窗打开")
        check(
            "CoC" in driver.page_source or "钟" in driver.page_source,
            "建房弹窗含 CoC 内容",
        )
        driver.find_element(By.ID, "cancel-create-room").click()

        shot = ROOT / "data" / "visual" / "coc_browser_smoke.png"
        shot.parent.mkdir(parents=True, exist_ok=True)
        driver.save_screenshot(str(shot))
        print(f"[ok] 截图：{shot}")
    finally:
        driver.quit()

    print("[PASS] CoC 浏览器冒烟通过")


if __name__ == "__main__":
    main()
