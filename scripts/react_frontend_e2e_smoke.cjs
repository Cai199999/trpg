#!/usr/bin/env node
/**
 * React 前端真实模型冒烟（Playwright）。
 * 用法：NODE_PATH=$(npm root -g) node scripts/react_frontend_e2e_smoke.cjs [baseUrl]
 * 默认访问 http://127.0.0.1:5192/（Vite dev，代理到 Portal 8900）。
 */
const fs = require("fs");
const path = require("path");
const os = require("os");
const { chromium } = require("playwright-core");

const BASE_URL = process.argv[2] || "http://127.0.0.1:5192";
const OUT = process.env.E2E_OUT
  ? path.resolve(process.env.E2E_OUT)
  : path.join(
      __dirname,
      "..",
      "data",
      "golden",
      "eval",
      "react_frontend_e2e_20261221.json"
    );
const CHROME =
  process.env.CHROMIUM_PATH ||
  path.join(os.homedir(), ".cache/ms-playwright/chromium-1255/chrome-linux64/chrome");

async function main() {
  const result = {
    generated_at: new Date().toISOString(),
    base_url: BASE_URL,
    browser: CHROME,
    steps: {},
    errors: [],
    passed: false,
  };
  const browser = await chromium.launch({
    executablePath: CHROME,
    headless: true,
    args: ["--no-sandbox", "--disable-dev-shm-usage"],
  });
  const context = await browser.newContext({ viewport: { width: 1366, height: 900 } });
  const page = await context.newPage();
  let websocketCount = 0;
  page.on("websocket", () => {
    websocketCount += 1;
  });
  page.on("pageerror", (err) => result.errors.push(`pageerror: ${err.message}`));
  page.on("console", (msg) => {
    if (msg.type() === "error") result.errors.push(`console: ${msg.text()}`);
  });

  try {
    // 1) 登录页 + demo 登录
    await page.goto(BASE_URL + "/", { waitUntil: "networkidle" });
    await page.getByRole("button", { name: "使用 Demo 账号体验" }).click();
    await page.waitForSelector(".mode-card", { timeout: 20000 });
    result.steps.login = {
      passed: true,
      mode_cards: await page.locator(".mode-card").count(),
    };

    // 2) 模式选择 -> 大厅
    await page.locator(".mode-card", { hasText: "自定义" }).click();
    await page.waitForURL("**/lobby", { timeout: 15000 });
    await page.getByRole("button", { name: "创建房间" }).waitFor({ timeout: 15000 });
    result.steps.mode_lobby = { passed: true, url: page.url() };

    // 3) 创建预设故事 + AI 主持人房间
    await page.getByRole("button", { name: "创建房间" }).click();
    await page.locator(".modal-card").waitFor({ timeout: 10000 });
    const titleInput = page.locator('.modal-card input').first();
    await titleInput.fill(`React E2E 冒烟 ${Date.now()}`);
    await page.getByRole("button", { name: "创建并进入" }).click();
    await page.waitForURL(/\/rooms\/\d+/, { timeout: 20000 });
    const roomUrl = page.url();
    await page.getByRole("button", { name: "开始游戏" }).waitFor({ timeout: 15000 });
    result.steps.waiting_room = { passed: true, url: roomUrl };

    // 4) 开始游戏 -> 对局界面
    await page.getByRole("button", { name: "开始游戏" }).click();
    await page.waitForSelector(".composer-box textarea", { timeout: 30000 });
    await page.waitForSelector(".game-message.kind-narration", { timeout: 30000 });
    const openingNarration = await page
      .locator(".game-message.kind-narration .game-message-text")
      .last()
      .innerText();

    // 5) 提交真实模型行动 + SSE 流式预览
    const action = "我检查灯塔入口的门锁和台阶上的灰尘，寻找最近有人来过的痕迹。";
    const textarea = page.locator(".composer-box textarea");
    await textarea.fill(action);
    let streamingSeen = false;
    const streamingPromise = page
      .waitForSelector(".game-message.streaming", { timeout: 25000 })
      .then(() => {
        streamingSeen = true;
      })
      .catch(() => {});
    await page.getByRole("button", { name: "发送" }).click();
    await Promise.race([streamingPromise, page.waitForTimeout(18000)]);
    await page.waitForFunction(
      (opening) => {
        const streaming = document.querySelector(".game-message.streaming");
        const nodes = Array.from(
          document.querySelectorAll(".game-message.kind-narration .game-message-text")
        );
        const last = nodes.length ? nodes[nodes.length - 1].textContent || "" : "";
        const sendBtn = Array.from(document.querySelectorAll("button")).find(
          (node) => node.textContent && node.textContent.trim() === "发送"
        );
        return (
          !streaming &&
          Boolean(sendBtn) &&
          (sendBtn.textContent || "").trim() === "发送" &&
          last.trim().length > 0 &&
          last.trim() !== String(opening || "").trim()
        );
      },
      openingNarration,
      { timeout: 90000 }
    );
    const actionNarration = await page
      .locator(".game-message.kind-narration .game-message-text")
      .last()
      .innerText();
    const messageRoles = await page.locator(".game-message-role").allInnerTexts();
    result.steps.real_action = {
      passed: Boolean(actionNarration && actionNarration.trim()),
      action,
      streaming_seen: streamingSeen,
      opening_narration_preview: openingNarration.slice(0, 200),
      action_narration_preview: actionNarration.slice(0, 320),
      narration_count: await page.locator(".game-message.kind-narration").count(),
      message_roles: Array.from(new Set(messageRoles)),
      websocket_count: websocketCount,
    };

    // 6) 返回大厅，测试预设+房主主持人跳过故事筹备
    await page.getByRole("button", { name: "返回大厅" }).click();
    await page.waitForURL("**/lobby", { timeout: 15000 });
    await page.getByRole("button", { name: "创建房间" }).click();
    await page.locator(".modal-card").waitFor({ timeout: 10000 });
    const dmSelect = page.locator('.modal-card select').last();
    await dmSelect.selectOption("host_dm");
    await page
      .locator(".modal-card input")
      .first()
      .fill(`React 跳过筹备 ${Date.now()}`);
    await page.getByRole("button", { name: "创建并进入" }).click();
    await page.waitForURL(/\/rooms\/\d+/, { timeout: 20000 });
    await page.getByText("房间成员").waitFor({ timeout: 15000 });
    const storyPrepVisible = await page
      .locator(".story-prep-panel")
      .isVisible()
      .catch(() => false);
    const skipRoomText = await page.locator("body").innerText();
    const hasCancel = await page
      .getByRole("button", { name: "取消房间" })
      .isVisible()
      .catch(() => false);
    result.steps.preset_host_dm_skip_prep = {
      passed: !storyPrepVisible && hasCancel && !skipRoomText.includes("故事筹备"),
      story_prep_visible: storyPrepVisible,
      has_cancel_button: hasCancel,
      url: page.url(),
    };
    if (hasCancel) {
      await page.getByRole("button", { name: "取消房间" }).click();
      await page.waitForURL("**/lobby", { timeout: 15000 }).catch(() => {});
    }

    result.passed = Boolean(
      result.steps.login?.passed &&
        result.steps.mode_lobby?.passed &&
        result.steps.waiting_room?.passed &&
        result.steps.real_action?.passed &&
        result.steps.preset_host_dm_skip_prep?.passed &&
        result.errors.length === 0
    );
  } catch (error) {
    result.errors.push(`exception: ${error && error.message ? error.message : String(error)}`);
    try {
      result.debug_dom = await page.evaluate(() => {
        const streaming = document.querySelector(".game-message.streaming");
        const nodes = Array.from(
          document.querySelectorAll(".game-message.kind-narration .game-message-text")
        );
        const buttons = Array.from(document.querySelectorAll("button"))
          .filter((b) => (b.textContent || "").trim().startsWith("发送"))
          .map((b) => ({
            text: (b.textContent || "").trim(),
            disabled: b.disabled,
          }));
        return {
          streaming: Boolean(streaming),
          last_narration_tail: nodes.length
            ? (nodes[nodes.length - 1].textContent || "").slice(-120)
            : "",
          narration_count: nodes.length,
          buttons,
          body_has_error: document.querySelector(".form-error")?.textContent || "",
          url: location.href,
        };
      });
    } catch {
      /* ignore */
    }
    try {
      await page.screenshot({ path: OUT.replace(/\.json$/, ".png"), fullPage: true });
    } catch {
      /* ignore */
    }
  } finally {
    await browser.close();
  }
  fs.mkdirSync(path.dirname(OUT), { recursive: true });
  fs.writeFileSync(OUT, JSON.stringify(result, null, 2) + "\n", "utf8");
  console.log(JSON.stringify(result, null, 2));
  process.exit(result.passed ? 0 : 1);
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
