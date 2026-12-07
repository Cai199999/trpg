"""Portal 浏览器冒烟：三模式入口可见，CoC 独立进入，切换模式仍可用。

前置：
    scripts/run_portal.py --port 8900
    scripts/run_house.py --mode coc --port 8901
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

BASE_URL = os.environ.get("PORTAL_BASE_URL", "http://127.0.0.1:8900")
ROOT = Path(__file__).resolve().parents[1]


def check(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(f"[FAIL] {message}")
    print(f"[ok] {message}")


def _card_texts(driver) -> list[str]:
    for _ in range(40):
        cards = driver.find_elements(By.CSS_SELECTOR, ".mode-card")
        try:
            if cards and all(card.is_displayed() for card in cards):
                return [card.text for card in cards]
        except StaleElementReferenceException:
            pass
        time.sleep(0.2)
    return []


def _click_card(driver, label: str) -> bool:
    for _ in range(40):
        cards = driver.find_elements(By.CSS_SELECTOR, ".mode-card")
        try:
            card = next((item for item in cards if label in item.text), None)
            if card is not None:
                card.click()
                return True
        except StaleElementReferenceException:
            pass
        time.sleep(0.2)
    return False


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
        wait.until(EC.element_to_be_clickable((By.ID, "auth-gate-demo"))).click()

        labels = _card_texts(driver)
        check(len(labels) == 3, f"Portal 显示三个模式入口：{len(labels)}")
        check(any("CoC" in text for text in labels), "CoC 入口可见")
        check(any("DnD" in text for text in labels), "DnD 入口可见")
        check(any("自定义" in text for text in labels), "自定义入口可见")

        check(_click_card(driver, "CoC"), "点击 CoC 模式卡")
        lobby = wait.until(EC.visibility_of_element_located((By.ID, "lobby-view")))
        check(lobby.is_displayed(), "进入 CoC 大厅")
        check(
            "CoC" in driver.find_element(By.ID, "lobby-mode-label").text,
            "大厅标签是 CoC",
        )

        switch = wait.until(EC.element_to_be_clickable((By.ID, "lobby-switch-mode")))
        check(switch.is_displayed(), "切换模式入口保留")
        switch.click()
        labels = _card_texts(driver)
        check(len(labels) == 3, f"切换模式仍显示三个入口：{len(labels)}")

        shot = ROOT / "data" / "visual" / "portal_browser_smoke.png"
        shot.parent.mkdir(parents=True, exist_ok=True)
        driver.save_screenshot(str(shot))
        print(f"[ok] 截图：{shot}")
    finally:
        driver.quit()
    print("[PASS] Portal 浏览器冒烟通过")


if __name__ == "__main__":
    main()
