#!/usr/bin/env node
/**
 * 轻量真实浏览器 UI 冒烟（playwright-core + 本地 Chromium）。
 * 用法：NODE_PATH=$(npm root -g) node scripts/ui_browser_smoke.cjs [baseUrl] [outFile]
 */
const fs = require("fs");
const path = require("path");
const os = require("os");
const { chromium } = require("playwright-core");

const BASE_URL = (process.argv[2] || process.env.TRPG_BASE_URL || "http://127.0.0.1:8900").replace(/\/+$/, "");
function resolveQualityBase() {
  if (process.env.TRPG_QUALITY_BASE_URL) return process.env.TRPG_QUALITY_BASE_URL.replace(/\/+$/, "");
  try {
    const pids = JSON.parse(
      fs.readFileSync(path.join(__dirname, "..", "data", "runtime", "pids.json"), "utf8")
    );
    if (pids && pids.service_urls && pids.service_urls.custom) {
      return String(pids.service_urls.custom).replace(/\/+$/, "");
    }
  } catch (_) {}
  return BASE_URL;
}
const QUALITY_BASE_URL = resolveQualityBase();
const OUT = process.argv[3]
  ? path.resolve(process.argv[3])
  : path.join(__dirname, "..", "data", "golden", "eval", "ui_browser_smoke.json");
function resolveChromePath() {
  if (process.env.CHROMIUM_PATH && fs.existsSync(process.env.CHROMIUM_PATH)) {
    return process.env.CHROMIUM_PATH;
  }
  try {
    const expected = chromium.executablePath();
    if (expected && fs.existsSync(expected)) return expected;
  } catch (_) {}
  const cacheDir = path.join(os.homedir(), ".cache", "ms-playwright");
  try {
    const candidates = fs
      .readdirSync(cacheDir)
      .filter((name) => /^chromium-\d+$/.test(name))
      .sort()
      .reverse()
      .map((name) =>
        path.join(cacheDir, name, "chrome-linux64", "chrome")
      )
      .filter((candidate) => fs.existsSync(candidate));
    if (candidates.length) return candidates[0];
  } catch (_) {}
  return "";
}
const CHROME = resolveChromePath();

async function main() {
  const result = {
    generated_at: new Date().toISOString(),
    base_url: BASE_URL,
    quality_base_url: QUALITY_BASE_URL,
    browser: CHROME,
    steps: {},
    page_errors: [],
    console_errors: [],
    passed: false,
  };
  let browser;
  try {
    if (!CHROME) {
      throw new Error("Chromium 未安装：请运行 npx playwright-core install chromium");
    }
    browser = await chromium.launch({
      executablePath: CHROME,
      headless: true,
      args: ["--no-sandbox", "--disable-dev-shm-usage"],
    });
    const context = await browser.newContext({ viewport: { width: 1366, height: 900 } });
    const page = await context.newPage();
    page.on("pageerror", (err) => result.page_errors.push(String(err.message || err)));
    page.on("console", (msg) => {
      if (msg.type() === "error") result.console_errors.push(msg.text());
    });

    const homeResp = await page.goto(BASE_URL + "/", { waitUntil: "domcontentloaded", timeout: 20000 });
    await page.waitForTimeout(500);
    const homeText = await page.evaluate(() => (document.body.innerText || "").trim().slice(0, 200));
    result.steps.home = {
      passed: Boolean(homeResp && homeResp.ok()) && homeText.length >= 8,
      status: homeResp ? homeResp.status() : 0,
      title: await page.title(),
      text_preview: homeText,
    };

    const qpResp = await page.goto(QUALITY_BASE_URL + "/quality-platform", { waitUntil: "domcontentloaded", timeout: 20000 });
    await page.waitForTimeout(800);
    const qpContent = await page.content();
    const qpText = await page.evaluate(() => (document.body.innerText || "").trim().slice(0, 300));
    result.steps.quality_platform = {
      passed:
        Boolean(qpResp && qpResp.ok()) &&
        qpText.length >= 10 &&
        qpContent.includes("故事链路测评中台") &&
        qpContent.includes("非叙事维度") &&
        qpContent.includes("脱敏经验卡治理"),
      status: qpResp ? qpResp.status() : 0,
      title: await page.title(),
      text_preview: qpText,
    };

    if (process.env.UI_SMOKE_FULL !== "0") {
      // 完整交互冒烟：demo 登录 -> 自定义模式 -> 创建生成式房间 -> 房间设置开关
      await page.goto(BASE_URL + "/", { waitUntil: "domcontentloaded", timeout: 20000 });
      const demoBtn = page.locator("#auth-gate-demo");
      if (await demoBtn.isVisible().catch(() => false)) {
        await demoBtn.click();
      }
      await page.locator(".mode-card").first().waitFor({ timeout: 20000 });
      await page.locator(".mode-card", { hasText: "自定义" }).first().click();
      await page.locator("#create-room-btn").waitFor({ timeout: 20000 });
      await page.locator("#create-room-btn").click();
      await page.locator("#create-room-modal:not([hidden])").waitFor({ timeout: 10000 });
      await page.locator("#room-story-source").selectOption("generated");
      const tagButton = page.locator("#create-tags button").first();
      if (await tagButton.isVisible().catch(() => false)) {
        await tagButton.click();
      }
      await page.locator("#room-title-input").fill(`UI 冒烟房间 ${Date.now()}`);
      await page.locator("#confirm-create-room").click();
      await page.locator("#room-settings-btn").waitFor({ timeout: 30000 });
      await page.locator("#room-settings-btn").click();
      await page.locator("#room-settings-modal:not([hidden])").waitFor({ timeout: 10000 });
      const storyChainToggle = page.locator("#setting-story-chain");
      const toggleVisible = await storyChainToggle.isVisible().catch(() => false);
      const toggleChecked = toggleVisible
        ? await storyChainToggle.isChecked().catch(() => false)
        : false;
      let toggleSaved = false;
      if (toggleVisible) {
        await storyChainToggle.click();
        await page.waitForTimeout(400);
        await storyChainToggle.click();
        await page.waitForTimeout(400);
        toggleSaved = true;
      }
      result.steps.full_room_flow = {
        passed: toggleVisible && toggleChecked && toggleSaved,
        room_title: await page.locator("#room-title").textContent().catch(() => ""),
        story_chain_toggle_visible: toggleVisible,
        story_chain_default_checked: toggleChecked,
        story_chain_toggle_saved: toggleSaved,
      };
      await page.locator("#room-settings-modal .drawer-close").click().catch(() => {});
    }

    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto(QUALITY_BASE_URL + "/quality-platform", { waitUntil: "domcontentloaded", timeout: 20000 });
    await page.waitForTimeout(400);
    const overflow = await page.evaluate(() => {
      const root = document.documentElement;
      return root.scrollWidth - root.clientWidth;
    });
    result.steps.mobile_layout = {
      passed: overflow <= 4,
      horizontal_overflow_px: overflow,
    };
    result.steps.interactive_smoke = {
      passed: await page.locator("button").count() > 0,
      button_count: await page.locator("button").count(),
    };
  } catch (err) {
    result.error = String(err && err.message ? err.message : err);
  } finally {
    if (browser) await browser.close().catch(() => {});
  }
  const steps = Object.values(result.steps);
  const requiredSteps =
    process.env.UI_SMOKE_FULL === "0"
      ? Object.entries(result.steps).filter(([key]) => key !== "full_room_flow")
      : Object.entries(result.steps);
  result.passed =
    !result.error &&
    requiredSteps.length >= 4 &&
    requiredSteps.every(([, item]) => item && item.passed === true) &&
    result.page_errors.length === 0;
  fs.mkdirSync(path.dirname(OUT), { recursive: true });
  fs.writeFileSync(OUT, JSON.stringify(result, null, 2), "utf8");
  console.log(JSON.stringify({ passed: result.passed, out: OUT, steps: result.steps }));
  process.exit(result.passed ? 0 : 1);
}

main();
