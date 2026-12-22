#!/usr/bin/env node
/**
 * 平台功能图谱真实 E2E（Playwright + 真实模型）。
 *
 * 用法：
 *   NODE_PATH=$(npm root -g) node scripts/platform_feature_map_e2e.cjs \
 *     [legacyBaseUrl] [reactBaseUrl]
 * 默认 legacyBaseUrl=http://127.0.0.1:8904；reactBaseUrl 可选。
 * 报告输出：data/golden/eval/platform_feature_map_e2e_<date>.json
 * 之后运行：.venv/bin/python scripts/platform_feature_map.py update --report <报告>
 */
const fs = require("fs");
const os = require("os");
const path = require("path");
const { chromium } = require("playwright-core");

const LEGACY_BASE = process.argv[2] || "http://127.0.0.1:8904";
const REACT_BASE = process.argv[3] || "";
const ROOT = path.resolve(__dirname, "..");
const OUT = process.env.E2E_OUT
  ? path.resolve(process.env.E2E_OUT)
  : path.join(
      ROOT,
      "data",
      "golden",
      "eval",
      `platform_feature_map_e2e_${new Date().toISOString().slice(0, 10).replace(/-/g, "")}.json`
    );
const CHROME =
  process.env.CHROMIUM_PATH ||
  path.join(
    os.homedir(),
    ".cache/ms-playwright/chromium-1255/chrome-linux64/chrome"
  );

function readModelLabel() {
  try {
    const text = fs.readFileSync(path.join(ROOT, ".env"), "utf8");
    const get = (key) => {
      const match = text.match(new RegExp(`^${key}=(.+)$`, "m"));
      return match ? match[1].trim() : "";
    };
    return {
      story_draft_model: get("STORY_DRAFT_MODEL") || get("DEEPSEEK_MODEL"),
      character_agent_model:
        get("CHARACTER_AGENT_MODEL") || get("DEEPSEEK_MODEL"),
      llm_provider: get("LLM_PROVIDER"),
    };
  } catch {
    return {};
  }
}

function preview(text, limit = 320) {
  return String(text || "").replace(/\s+/g, " ").trim().slice(0, limit);
}

async function pageApi(page, method, url, body) {
  return page.evaluate(
    async ({ method, url, body }) => {
      const token = window.localStorage.getItem("trpg.auth.token") || "";
      const headers = { "Content-Type": "application/json" };
      if (token) headers.Authorization = `Bearer ${token}`;
      const response = await fetch(url, {
        method,
        headers,
        body: body === undefined ? undefined : JSON.stringify(body),
      });
      const raw = await response.text();
      let data;
      try {
        data = JSON.parse(raw);
      } catch {
        data = raw;
      }
      return { status: response.status, data };
    },
    { method, url, body }
  );
}

async function pageProfileId(page, slot = "custom") {
  const me = await pageApi(page, "GET", "/api/v1/me");
  const data = me.data || {};
  const profiles = Array.isArray(data.profiles) ? data.profiles : [];
  const active = data.active_profile || null;
  if (active && active.slot === slot) return active.id;
  const match = profiles.find((item) => item.slot === slot);
  return match ? match.id : null;
}

async function main() {
  const result = {
    generated_at: new Date().toISOString(),
    legacy_base_url: LEGACY_BASE,
    react_base_url: REACT_BASE || null,
    browser: CHROME,
    models: readModelLabel(),
    steps: {},
    errors: [],
    passed: false,
  };

  async function recordStep(key, fn) {
    const started = Date.now();
    try {
      const evidence = (await fn()) || {};
      result.steps[key] = {
        passed: Boolean(evidence.passed !== false),
        duration_ms: Date.now() - started,
        ...evidence,
      };
      console.log(`[ok] ${key}`);
    } catch (error) {
      result.steps[key] = {
        passed: false,
        duration_ms: Date.now() - started,
        error: error && error.message ? error.message : String(error),
      };
      result.errors.push(`${key}: ${result.steps[key].error}`);
      console.log(`[FAIL] ${key}: ${result.steps[key].error}`);
      // 失败后尽量回到大厅，避免后续功能步骤被页面停留状态连带失败。
      try {
        const drawerClose = page
          .locator(".drawer:not([hidden]) .drawer-close")
          .first();
        if (await drawerClose.isVisible().catch(() => false)) {
          await drawerClose.click();
        }
        const cancelBtn = page.locator("#cancel-room-btn");
        if (await cancelBtn.isVisible().catch(() => false)) {
          await cancelBtn.click();
          await page
            .locator("#lobby-view:not([hidden])")
            .waitFor({ timeout: 10000 });
        } else {
          const backBtn = page.locator("#back-lobby-btn");
          if (await backBtn.isVisible().catch(() => false)) {
            await backBtn.click();
            await page
              .locator("#lobby-view:not([hidden])")
              .waitFor({ timeout: 10000 });
          }
        }
      } catch {
        /* ignore recovery failure */
      }
    }
  }

  // 1) 基础 API 存活与模式目录（真实端口探测）。
  await recordStep("health_api", async () => {
    const health = await fetch(`${LEGACY_BASE}/health`).then((r) => r.json());
    const rulesets = await fetch(`${LEGACY_BASE}/api/v1/rulesets`).then((r) =>
      r.json()
    );
    const modes = await fetch(`${LEGACY_BASE}/api/v1/portal/modes`).then((r) =>
      r.json()
    );
    const ruleIds = (rulesets.items || []).map((item) => item.id);
    const modeItems = modes.items || [];
    return {
      passed: health.status === "ok" && ruleIds.length >= 3,
      health: health.status,
      rulesets: ruleIds,
      portal_modes: modeItems.map((item) => item.mode || item.slot || item.title),
    };
  });

  const browser = await chromium.launch({
    executablePath: CHROME,
    headless: true,
    args: ["--no-sandbox", "--disable-dev-shm-usage"],
  });
  const context = await browser.newContext({
    viewport: { width: 1440, height: 1000 },
  });
  const page = await context.newPage();
  const consoleErrors = [];
  page.on("pageerror", (err) =>
    consoleErrors.push(`pageerror: ${err.message}`)
  );
  page.on("console", (msg) => {
    if (msg.type() === "error") consoleErrors.push(`console: ${msg.text()}`);
  });
  const stamp = Date.now();
  let legacyRoomId = null;
  let investigationRoomTitle = "";
  let registeredEmail = "";

  try {
    // 2) 登录门 + 三模式入口 + 进入自定义大厅。
    await recordStep("legacy_login_modes", async () => {
      await page.goto(LEGACY_BASE + "/", { waitUntil: "networkidle" });
      await page.locator("#auth-gate-email").waitFor({ timeout: 15000 });
      const email = `feature-e2e-${stamp}@example.com`;
      registeredEmail = email;
      await page.locator("#auth-gate-email").fill(email);
      await page.locator("#auth-gate-password").fill("password123");
      await page.locator("#auth-gate-name").fill("功能图谱验收");
      await page.locator("#auth-gate-register").click();
      await page.locator(".mode-card").first().waitFor({ timeout: 20000 });
      const cards = await page.locator(".mode-card").allInnerTexts();
      const tokenStored = await page.evaluate(() =>
        Boolean(window.localStorage.getItem("trpg.auth.token"))
      );
      await page
        .locator(".mode-card")
        .filter({ hasText: "自定义" })
        .first()
        .click();
      await page.locator("#lobby-view:not([hidden])").waitFor({ timeout: 15000 });
      const label = await page.locator("#lobby-mode-label").innerText();
      return {
        passed:
          tokenStored &&
          cards.length === 3 &&
          cards.some((t) => t.includes("CoC")) &&
          cards.some((t) => t.includes("DnD")) &&
          cards.some((t) => t.includes("自定义")),
        registered_email: email,
        token_stored: tokenStored,
        mode_cards: cards.map((t) => preview(t, 60)),
        lobby_label: label,
      };
    });

    // 3) 大厅功能区：快速匹配弹窗、角色库/局外仓库/好友抽屉、房间筛选。
    await recordStep("lobby_hub", async () => {
      await page.locator("#quick-match-btn").click();
      await page.locator("#match-modal:not([hidden])").waitFor({ timeout: 8000 });
      const matchTags = await page.locator("#match-tags .chip").count();
      await page.locator("#cancel-match").click();

      await page.locator("#characters-btn").click();
      await page
        .locator("#characters-drawer:not([hidden])")
        .waitFor({ timeout: 8000 });
      await page.locator("#characters-drawer .drawer-close").click();

      await page.locator("#warehouse-btn").click();
      await page
        .locator("#warehouse-drawer:not([hidden])")
        .waitFor({ timeout: 8000 });
      await page.locator("#warehouse-drawer .drawer-close").click();

      await page.locator("#friends-btn").click();
      await page
        .locator("#friends-drawer:not([hidden])")
        .waitFor({ timeout: 8000 });
      await page.locator("#friends-drawer .drawer-close").click();

      await page.locator("#room-tag-toggle").click();
      const roomTags = await page.locator("#room-tag-filter .chip").count();
      return {
        passed: matchTags > 0 && roomTags > 0,
        quick_match_tags: matchTags,
        room_filter_tags: roomTags,
        drawers: ["characters", "warehouse", "friends"],
      };
    });

    // 4) 创建房间选项：故事来源、主持模式、玩法模式（调查/饰演）。
    await recordStep("create_room_options", async () => {
      await page.locator("#create-room-btn").click();
      await page
        .locator("#create-room-modal:not([hidden])")
        .waitFor({ timeout: 8000 });
      const playOptions = await page
        .locator("#room-play-mode option")
        .allInnerTexts();
      const dmOptions = await page.locator("#room-dm-mode option").allInnerTexts();
      const sourceOptions = await page
        .locator("#room-story-source option")
        .allInnerTexts();
      await page.locator("#cancel-create-room").click();
      return {
        passed:
          playOptions.some((t) => t.includes("调查")) &&
          playOptions.some((t) => t.includes("饰演")) &&
          dmOptions.length >= 2 &&
          sourceOptions.length >= 2,
        play_modes: playOptions,
        host_modes: dmOptions,
        story_sources: sourceOptions,
      };
    });

    // 5) 调查模式真实生成 + 等待区 + 开局 + 真实模型行动 + 侧栏功能。
    await recordStep("investigation_room_real", async () => {
      await page.locator("#create-room-btn").click();
      await page.locator("#create-room-modal:not([hidden])").waitFor();
      await page.locator("#room-title-input").fill(`E2E 调查模式 ${stamp}`);
      await page
        .locator("#room-adventure-input")
        .fill("雨夜港口旧仓库连续有人失踪，调查者要查清潮汐与钟声背后的真相");
      await page.locator("#room-play-mode").selectOption("investigation");
      for (const label of ["悬疑", "黑暗", "调查"]) {
        await page.locator("#create-tags .chip").filter({ hasText: label }).first().click();
      }
      const createStarted = Date.now();
      const createResponsePromise = page.waitForResponse(
        (resp) =>
          resp.url().includes("/api/v1/rooms") &&
          resp.request().method() === "POST" &&
          !resp.url().includes("/rooms/"),
        { timeout: 60000 }
      );
      await page.locator("#confirm-create-room").click();
      const creatingOverlay = page.locator("#room-creating-overlay");
      let creatingOverlayVisible = false;
      let creatingOverlayText = "";
      try {
        await creatingOverlay.waitFor({ state: "visible", timeout: 5000 });
        creatingOverlayVisible = await creatingOverlay.isVisible();
        creatingOverlayText = await creatingOverlay.innerText();
      } catch {
        creatingOverlayVisible = false;
      }
      const createPayload = await (await createResponsePromise).json();
      legacyRoomId = createPayload.session_id || null;
      await page.locator("#game-view:not([hidden])").waitFor({ timeout: 60000 });
      await page.locator("#waiting-panel:not([hidden])").waitFor({ timeout: 60000 });
      const creatingOverlayHidden = await creatingOverlay.isHidden();
      const creatingOverlayOk =
        creatingOverlayVisible &&
        creatingOverlayText.includes("故事正在生成中") &&
        creatingOverlayHidden;
      const meta = await page.locator("#room-meta").innerText();
      const injectionHidden = await page.locator("#waiting-story-injection-wrap").isHidden();
      const prepHidden = await page.locator("#waiting-prep-characters").isHidden();
      const waitingChatText = await page
        .locator("#waiting-chat-messages")
        .innerText();
      const prepSynopsisInChat = waitingChatText.includes("梗概：");
      const synopsisLeakAbsent =
        !waitingChatText.includes("本局为调查模式") &&
        !waitingChatText.includes("不要假设固定玩家角色") &&
        !waitingChatText.includes("不要把故事主线绑定");
      const synopsisTitleMatchesRoom =
        waitingChatText.includes(`《E2E 调查模式 ${stamp}》`);

      // 准备阶段聊天区直接与 KP(AI) 对话（只读公开信息）。
      const kpPrepResponse = page.waitForResponse(
        (resp) =>
          resp.url().includes("/kp-chat") &&
          resp.request().method() === "POST",
        { timeout: 120000 }
      );
      await page.locator("#waiting-chat-target").selectOption("kp");
      const prepKpQuestion = "准备阶段提问：这个故事大概讲什么？";
      await page.locator("#waiting-chat-input").fill(prepKpQuestion);
      await page.locator("#waiting-chat-form button[type=submit]").click();
      const kpPrepResp = await kpPrepResponse;
      const kpPrepPayload = await kpPrepResp.json();
      const prepKpChats = (kpPrepPayload.messages || []).filter(
        (message) =>
          message.kind === "chat" &&
          message.payload?.phase === "prep_chat"
      );
      const prepKpReply = prepKpChats[prepKpChats.length - 1] || {};
      const prepKpOk = Boolean(
        kpPrepResp.status() === 200 &&
          prepKpChats.length >= 2 &&
          prepKpReply.payload?.from === "ai_kp" &&
          String(prepKpReply.text || "").trim() &&
          kpPrepPayload.state?.story_source === "generated"
      );
      await page.waitForFunction(
        (replyText) =>
          (document.querySelector("#waiting-chat-messages")?.innerText || "")
            .includes(String(replyText || "").slice(0, 24)),
        prepKpReply.text || "",
        { timeout: 15000 }
      );
      await page.locator("#waiting-chat-target").selectOption("all");

      // 生成式故事：预设角色池为空，人类玩家默认加号待确认角色；
      // 通过等待区角色接口补全自有角色后，待确认状态解除并可开局。
      const currentProfileId = await pageProfileId(page, "custom");
      const pendingView = await pageApi(
        page,
        "GET",
        `/api/v1/rooms/${legacyRoomId}?profile_id=${currentProfileId}`
      );
      const pendingHost = (pendingView.data?.members || []).find(
        (member) => member.profile_id === currentProfileId
      );
      const generatedPoolEmpty =
        Array.isArray(pendingView.data?.state?.preset_character_pool) &&
        pendingView.data.state.preset_character_pool.length === 0;
      const generatedPendingDefault = Boolean(pendingHost?.pending_character);
      const formResp = await pageApi(
        page,
        "GET",
        `/api/v1/rooms/${legacyRoomId}/character-form?profile_id=${currentProfileId}`
      );
      const characterName = `E2E 调查员 ${String(stamp).slice(-4)}`;
      const characterSheet = {
        ...(formResp.data?.base_sheet || {}),
        name: characterName,
      };
      const createdCharacter = await pageApi(
        page,
        "POST",
        `/api/v1/rooms/${legacyRoomId}/characters`,
        { profile_id: currentProfileId, sheet: characterSheet }
      );
      await page.waitForFunction(
        () =>
          !document.querySelector(
            "#waiting-members .waiting-member .pending-dot"
          ),
        null,
        { timeout: 15000 }
      );
      // 重新点选当前成员，触发等待区角色预览/角色列表刷新。
      await page
        .locator("#waiting-members .waiting-member")
        .first()
        .click();
      await page.waitForFunction(
        (name) =>
          (document.querySelector("#waiting-character-title")?.textContent || "")
            .includes(name),
        characterName,
        { timeout: 15000 }
      );

      // 等待区聊天。
      await page.locator("#waiting-chat-input").fill("大家好，准备开始调查。");
      await page.locator("#waiting-chat-form button[type=submit]").click();
      await page
        .locator("#waiting-chat-messages")
        .filter({ hasText: "准备开始调查" })
        .waitFor({ timeout: 8000 });
      const waitingChatOk = true;

      const readyText = await page.locator("#ready-btn").innerText();
      if (!readyText.includes("取消准备")) {
        await page.locator("#ready-btn").click();
      }
      await page.waitForFunction(
        () => {
          const btn = document.querySelector("#start-room-btn");
          return btn && !btn.hidden && !btn.disabled;
        },
        null,
        { timeout: 15000 }
      );
      await page.locator("#start-room-btn").click();
      await page.locator("#game-main:not([hidden])").waitFor({ timeout: 30000 });
      await page.locator("#composer").waitFor({ timeout: 30000 });
      investigationRoomTitle = await page.locator("#room-title").innerText();
      await page.waitForFunction(
        () => {
          const input = document.querySelector("#action-input");
          const btn = document.querySelector("#send-btn");
          return input && !input.disabled && btn && !btn.disabled;
        },
        null,
        { timeout: 90000 }
      );
      await page
        .locator("#messages .message.narration")
        .first()
        .waitFor({ timeout: 60000 });
      const openingCount = await page.locator("#messages .message.narration").count();
      const openingText = await page
        .locator("#messages .message.narration")
        .last()
        .innerText();

      const action = "我检查灯塔入口的门锁和台阶上的灰尘，寻找最近有人来过的痕迹。";
      await page.locator("#action-input").fill(action);
      const beforeNarrations = openingCount;
      await page.locator("#send-btn").click();
      await page.waitForFunction(
        (before) => {
          const btn = document.querySelector("#send-btn");
          const bubbles = document.querySelectorAll(
            "#messages .message.narration"
          );
          const streaming = document.querySelector("#streaming-preview-bubble");
          return (
            bubbles.length > before &&
            !streaming &&
            btn &&
            (btn.textContent || "").trim() === "发送"
          );
        },
        beforeNarrations,
        { timeout: 120000 }
      );
      const narrations = page.locator("#messages .message.narration");
      const narrationCount = await narrations.count();
      const actionNarration = await narrations.last().innerText();
      const kinds = await page.locator("#messages .message").evaluateAll((nodes) =>
        nodes.map((node) => node.className)
      );
      const systemTexts = await page
        .locator("#messages .message.system")
        .allInnerTexts();
      const modelFallbackDetected = systemTexts.some(
        (text) => text.includes("模型额度不足") || text.includes("改用模组预设开场")
      );

      // 侧栏：角色、背包、地图、笔记本。
      const characterVisible = await page
        .locator("#side-character-view")
        .isVisible();
      const backpackVisible = await page
        .locator("#side-backpack-view")
        .isVisible();
      const mapVisible = await page.locator("#map").isVisible();
      const mapText = preview(await page.locator("#map").innerText(), 120);
      await page.locator("#notebook-input").fill("E2E 笔记：检查灯塔入口");
      await page.locator("#notebook-add").click();
      await page
        .locator("#notebook-list")
        .filter({ hasText: "检查灯塔入口" })
        .waitFor({ timeout: 5000 });
      const notebookOk = true;

      // 单条 Agent 消息反馈（赞 -> 选择原因标签/备注 -> 保存）。
      const upButton = page
        .locator("#messages .message.narration .agent-feedback-btn.up")
        .last();
      await upButton.scrollIntoViewIfNeeded();
      await page.locator("#messages .message.narration").last().hover();
      const feedbackResponsePromise = page.waitForResponse(
        (resp) =>
          resp.url().includes("/api/v1/feedback/agent-message") &&
          resp.request().method() === "POST",
        { timeout: 15000 }
      );
      await upButton.click({ force: true });
      const feedbackPayload = await (await feedbackResponsePromise).json().catch(
        () => ({})
      );
      const feedbackPanel = page.locator(".agent-feedback-panel").last();
      let feedbackPanelError = "";
      try {
        await feedbackPanel.waitFor({ timeout: 8000 });
        const reasonTag = feedbackPanel.locator(".agent-feedback-tag").first();
        if (await reasonTag.count()) {
          await reasonTag.click({ timeout: 2000 }).catch(() => {});
        }
        await feedbackPanel
          .locator(".agent-feedback-note")
          .fill("E2E 反馈备注", { timeout: 2000 })
          .catch(() => {});
        await feedbackPanel
          .locator(".agent-feedback-save")
          .click({ timeout: 3000 });
        await feedbackPanel
          .waitFor({ state: "detached", timeout: 5000 })
          .catch(() => {});
      } catch (error) {
        // 轮询刷新可能重建消息气泡；单条反馈已由上面的 POST 响应确认。
        feedbackPanelError = String(error && error.message ? error.message : error).slice(0, 160);
      }
      const messageFeedbackOk = Boolean(
        feedbackPayload &&
          (feedbackPayload.recorded === true ||
            feedbackPayload.id ||
            feedbackPayload.event_id ||
            feedbackPayload.rating)
      );
      await page.locator("#back-lobby-btn").click();
      await page.locator("#lobby-view:not([hidden])").waitFor({ timeout: 15000 });

      return {
        passed:
          meta.includes("调查模式") &&
          injectionHidden &&
          prepHidden &&
          prepSynopsisInChat &&
          synopsisLeakAbsent &&
          synopsisTitleMatchesRoom &&
          prepKpOk &&
          creatingOverlayOk &&
          generatedPoolEmpty &&
          generatedPendingDefault &&
          createdCharacter.status === 200 &&
          waitingChatOk &&
          narrationCount > beforeNarrations &&
          Boolean(actionNarration.trim()) &&
          !modelFallbackDetected &&
          characterVisible &&
          mapVisible &&
          notebookOk &&
          messageFeedbackOk,
        room_id: legacyRoomId,
        create_and_start_ms_before_action: Date.now() - createStarted,
        room_meta: meta,
        prep_synopsis_in_chat: prepSynopsisInChat,
        synopsis_leak_absent: synopsisLeakAbsent,
        synopsis_title_matches_room_title: synopsisTitleMatchesRoom,
        prep_kp_chat_ok: prepKpOk,
        prep_kp_reply_preview: preview(prepKpReply.text || "", 240),
        creating_overlay_ok: creatingOverlayOk,
        creating_overlay_visible: creatingOverlayVisible,
        creating_overlay_hidden_after_enter: creatingOverlayHidden,
        creating_overlay_text: preview(creatingOverlayText, 180),
        waiting_chat_preview: preview(waitingChatText, 280),
        generated_preset_pool_empty: generatedPoolEmpty,
        generated_pending_default: generatedPendingDefault,
        host_character_created: createdCharacter.status === 200,
        host_character_name: characterName,
        play_mode_shown: meta.includes("调查模式"),
        player_injection_switch_hidden: injectionHidden,
        player_prep_panel_hidden: prepHidden,
        waiting_chat_ok: waitingChatOk,
        opening_preview: preview(openingText),
        action,
        narration_count: narrationCount,
        action_narration_preview: preview(actionNarration, 420),
        message_kinds: Array.from(new Set(kinds)),
        model_fallback_detected: modelFallbackDetected,
        system_messages: systemTexts.map((text) => preview(text, 160)),
        side_panels: {
          character: characterVisible,
          backpack: backpackVisible,
          map: mapVisible,
          map_preview: mapText,
          notebook: notebookOk,
        },
        message_feedback_ok: messageFeedbackOk,
        message_feedback_payload: preview(JSON.stringify(feedbackPayload || {}), 160),
        message_feedback_panel_error: feedbackPanelError,
      };
    });

    // 5b) 饰演模式：角色 Agent 读取故事生成角色信息并在创建角色时推荐。
    await recordStep("roleplay_story_recommendation_real", async () => {
      await page.locator("#create-room-btn").click();
      await page
        .locator("#create-room-modal:not([hidden])")
        .waitFor({ timeout: 8000 });
      await page.locator("#room-story-source").selectOption("generated");
      await page.locator("#room-title-input").fill(`E2E 饰演推荐 ${stamp}`);
      await page
        .locator("#room-adventure-input")
        .fill("潮水涨满前的旧码头连续有人失踪，调查者必须查清灯塔与失踪者的联系");
      for (const label of ["悬疑", "角色驱动", "调查"]) {
        await page
          .locator("#create-tags .chip")
          .filter({ hasText: label })
          .first()
          .click();
      }
      await page.locator("#room-play-mode").selectOption("roleplay");
      await page.locator("#room-dm-mode").selectOption("ai");
      const createResponsePromise = page.waitForResponse(
        (resp) =>
          resp.url().includes("/api/v1/rooms") &&
          resp.request().method() === "POST" &&
          !resp.url().includes("/rooms/"),
        { timeout: 60000 }
      );
      await page.locator("#confirm-create-room").click();
      const createdRoom = await (await createResponsePromise).json();
      const roomId = createdRoom.session_id;
      await page
        .locator("#waiting-panel:not([hidden])")
        .waitFor({ timeout: 60000 });
      const waitingChatText = await page
        .locator("#waiting-chat-messages")
        .innerText();
      const currentProfileId = await pageProfileId(page, "custom");
      let recRequestCount = 0;
      const onRecRequest = (request) => {
        if (
          request.url().includes("/character-recommendation") &&
          request.method() === "POST"
        ) {
          recRequestCount += 1;
        }
      };
      page.on("request", onRecRequest);
      await page.locator("#waiting-character-select").selectOption("new");
      const recommendationResponse = page.waitForResponse(
        (resp) =>
          resp.url().includes("/character-recommendation") &&
          resp.request().method() === "POST",
        { timeout: 120000 }
      );
      await page.locator("#room-create-character-btn").click();
      const recResp = await recommendationResponse;
      const recPayload = await recResp.json();
      const recStatus = recResp.status();
      await page
        .locator("#agent-messages .agent-msg.assistant:not(.pending)")
        .first()
        .waitFor({ timeout: 30000 });
      const agentText = await page.locator("#agent-messages").innerText();
      const applyVisible = await page.locator("#agent-apply").isVisible();
      const reply = String(recPayload?.reply || "");
      const sheet = recPayload?.sheet || {};
      const recAvatar = String(sheet.avatar || "");
      const recTheme = String(sheet.theme_color || "").trim();
      const characterAvatarThemeOk =
        recAvatar.startsWith("data:image/svg+xml;base64,") &&
        /^#[0-9a-fA-F]{6}$/.test(recTheme);

      // 关闭再打开：保留对话与推荐卡，不再次调用推荐生成。
      await page.locator("#character-create-view .drawer-close").click();
      await page.waitForTimeout(300);
      await page.locator("#room-create-character-btn").click();
      await page
        .locator("#agent-messages .agent-msg.assistant")
        .first()
        .waitFor({ timeout: 15000 });
      await page.waitForTimeout(600);
      const reopenedText = await page.locator("#agent-messages").innerText();
      const reopenedApplyVisible = await page
        .locator("#agent-apply")
        .isVisible();
      const compact = (value) => String(value || "").replace(/\s+/g, "");
      const conversationRestored = compact(reopenedText).includes(
        compact(reply).slice(0, 30)
      );
      const recommendationCached = recRequestCount === 1;
      await page.locator("#character-create-view .drawer-close").click();
      page.off("request", onRecRequest);

      // 房主添加 AI 玩家：角色 Agent 完整创建；可见信息展示、完整卡隐藏；可原地重新生成。
      const addAiResponsePromise = page.waitForResponse(
        (resp) =>
          resp.url().includes(`/api/v1/rooms/${roomId}/ai-members`) &&
          resp.request().method() === "POST",
        { timeout: 120000 }
      );
      await page.locator("#add-ai-btn").click();
      let addAiButtonBusy = false;
      let addAiCursorWaiting = false;
      try {
        await page.waitForFunction(
          () =>
            (document.querySelector("#add-ai-btn")?.textContent || "").includes(
              "添加中"
            ),
          null,
          { timeout: 3000 }
        );
        addAiButtonBusy = true;
        addAiCursorWaiting = await page.evaluate(() =>
          document.body.classList.contains("cursor-waiting")
        );
      } catch {
        addAiButtonBusy = false;
      }
      const addAiResp = await addAiResponsePromise;
      const addedAi = { status: addAiResp.status(), data: await addAiResp.json() };
      const aiMember = (addedAi.data?.members || []).find(
        (member) => member.is_ai
      );
      const regenerateButton = page
        .locator("#waiting-members .waiting-member")
        .filter({ hasText: "AI 同伴" })
        .first()
        .getByRole("button", { name: "重新生成角色" });
      await regenerateButton.waitFor({ timeout: 15000 });
      const manualEdit = await pageApi(
        page,
        "PUT",
        `/api/v1/rooms/${roomId}/ai-members/${aiMember?.member_id}/character`,
        {
          profile_id: currentProfileId,
          character: { source: "pregen", id: "reporter" },
        }
      );
      const regenerateResponse = page.waitForResponse(
        (resp) =>
          resp.url().includes(
            `/ai-members/${aiMember?.member_id}/regenerate`
          ) && resp.request().method() === "POST",
        { timeout: 120000 }
      );
      await regenerateButton.click();
      let regenButtonBusy = false;
      let regenCursorWaiting = false;
      try {
        await page.waitForFunction(
          () =>
            Array.from(
              document.querySelectorAll("#waiting-members button")
            ).some((node) => (node.textContent || "").includes("生成中")),
          null,
          { timeout: 3000 }
        );
        regenButtonBusy = true;
        regenCursorWaiting = await page.evaluate(() =>
          document.body.classList.contains("cursor-waiting")
        );
      } catch {
        regenButtonBusy = false;
      }
      const regenResp = await regenerateResponse;
      const regenPayload = await regenResp.json();
      const regeneratedAi = (regenPayload?.members || []).find(
        (member) => member.member_id === aiMember?.member_id
      );
      const aiVisibleInfo = Boolean(
        aiMember &&
          aiMember.character_hidden === true &&
          Boolean(aiMember.character_name) &&
          Boolean(aiMember.character_occupation) &&
          Boolean(aiMember.character_avatar) &&
          /^#[0-9a-fA-F]{6}$/.test(String(aiMember.character_theme_color || "")) &&
          String(aiMember.character_theme_color || "").toLowerCase() !==
            recTheme.toLowerCase() &&
          aiMember.display_name === aiMember.character_name &&
          aiMember.pending_character === false
      );
      const regenerateVisibleInfo = Boolean(
        regeneratedAi &&
          regeneratedAi.character_hidden === true &&
          Boolean(regeneratedAi.character_name) &&
          Boolean(regeneratedAi.character_occupation) &&
          Boolean(regeneratedAi.character_avatar) &&
          /^#[0-9a-fA-F]{6}$/.test(String(regeneratedAi.character_theme_color || "")) &&
          String(regeneratedAi.character_theme_color || "").toLowerCase() !==
            String(aiMember?.character_theme_color || "").toLowerCase() &&
          regeneratedAi.display_name === regeneratedAi.character_name
      );
      await page.locator("#cancel-room-btn").click();
      await page
        .locator("#lobby-view:not([hidden])")
        .waitFor({ timeout: 15000 });
      const traceSource = String(recPayload?.trace?.source || "");
      return {
        passed:
          waitingChatText.includes("梗概：") &&
          recStatus === 200 &&
          recPayload?.recommended === true &&
          Boolean(recPayload?.story_context?.recommended_roles?.length) &&
          !["mock", "fallback_to_mock", ""].includes(traceSource) &&
          Boolean(reply.trim()) &&
          Boolean(sheet.name) &&
          Boolean(sheet.occupation) &&
          characterAvatarThemeOk &&
          applyVisible &&
          Boolean(agentText.trim()) &&
          conversationRestored &&
          reopenedApplyVisible &&
          recommendationCached &&
          addedAi.status === 200 &&
          aiVisibleInfo &&
          addAiButtonBusy &&
          addAiCursorWaiting &&
          manualEdit.status === 403 &&
          manualEdit.data?.error?.code === "AI_CHARACTER_MANAGED" &&
          regenResp.status() === 200 &&
          regenerateVisibleInfo &&
          regenButtonBusy &&
          regenCursorWaiting,
        prep_synopsis_in_chat: waitingChatText.includes("梗概："),
        recommendation_status: recStatus,
        recommendation_source: traceSource,
        story_context_present: Boolean(recPayload?.story_context),
        recommended_role_titles: (
          recPayload?.story_context?.recommended_roles || []
        ).map((item) => item.title),
        recommendation_reply_preview: preview(reply, 360),
        sheet_name: sheet.name || "",
        sheet_occupation: sheet.occupation || "",
        character_avatar_theme_color_ok: characterAvatarThemeOk,
        character_avatar_present: recAvatar.startsWith("data:image/svg+xml;base64,"),
        character_theme_color: recTheme,
        apply_suggestion_visible: applyVisible,
        conversation_restored: conversationRestored,
        reopened_apply_visible: reopenedApplyVisible,
        recommendation_request_count: recRequestCount,
        recommendation_cached: recommendationCached,
        ai_added_status: addedAi.status,
        ai_character_hidden: Boolean(aiMember?.character_hidden),
        ai_visible_info: aiVisibleInfo,
        ai_character_name: aiMember?.character_name || "",
        ai_character_occupation: aiMember?.character_occupation || "",
        ai_character_theme_color: aiMember?.character_theme_color || "",
        recommendation_theme_color: recTheme,
        ai_regenerate_theme_color: regeneratedAi?.character_theme_color || "",
        ai_add_button_busy_label: addAiButtonBusy,
        ai_add_cursor_waiting: addAiCursorWaiting,
        manual_ai_edit_status: manualEdit.status,
        manual_ai_edit_error: manualEdit.data?.error?.code || "",
        ai_regenerate_status: regenResp.status(),
        ai_regenerate_hidden: Boolean(regeneratedAi?.character_hidden),
        ai_regenerate_visible_info: regenerateVisibleInfo,
        ai_regenerate_button_busy_label: regenButtonBusy,
        ai_regenerate_cursor_waiting: regenCursorWaiting,
      };
    });

    // 6) 预设 + 房主主持人：跳过故事筹备，直接进入等待区。
    await recordStep("preset_host_dm_skip_prep", async () => {
      await page.locator("#create-room-btn").click();
      await page
        .locator("#create-room-modal:not([hidden])")
        .waitFor({ timeout: 8000 });
      await page.locator("#room-story-source").selectOption("preset");
      await page.locator("#room-dm-mode").selectOption("host_dm");
      const presetPlayModeHidden = await page
        .locator("#room-play-mode-wrap")
        .isHidden();
      await page.locator("#confirm-create-room").click();
      await page.locator("#waiting-panel:not([hidden])").waitFor({ timeout: 45000 });
      await page.waitForTimeout(1200);
      const prepHidden = await page.locator("#story-prep-drawer").isHidden();
      const cancelVisible = await page.locator("#cancel-room-btn").isVisible();
      const status = await page.locator("#waiting-status").innerText();
      await page.locator("#cancel-room-btn").click();
      await page.locator("#lobby-view:not([hidden])").waitFor({ timeout: 15000 });
      return {
        passed: prepHidden && cancelVisible && presetPlayModeHidden,
        story_prep_hidden: prepHidden,
        preset_play_mode_hidden: presetPlayModeHidden,
        waiting_status: status,
      };
    });

    // 7) 饰演模式人类 KP：横版筹备弹窗 + 真实筹备对话 + 候选角色生成 + 发布 + KP 注入策略。
    await recordStep("roleplay_prep_modal_real", async () => {
      await page.locator("#create-room-btn").click();
      await page
        .locator("#create-room-modal:not([hidden])")
        .waitFor({ timeout: 8000 });
      await page.locator("#room-story-source").selectOption("generated");
      await page.locator("#room-title-input").fill(`E2E 饰演筹备 ${stamp}`);
      await page
        .locator("#room-adventure-input")
        .fill("潮水涨满前的旧码头连续有人失踪，调查者必须查清灯塔与失踪者的联系");
      for (const label of ["悬疑", "角色驱动", "调查"]) {
        await page.locator("#create-tags .chip").filter({ hasText: label }).first().click();
      }
      await page.locator("#room-play-mode").selectOption("roleplay");
      await page.locator("#room-dm-mode").selectOption("host_dm");
      const storyChatSources = [];
      const onStoryChatResponse = async (resp) => {
        if (!resp.url().includes("/story-chat")) return;
        try {
          const payload = await resp.json();
          if (payload && payload.source) storyChatSources.push(payload.source);
        } catch {
          /* ignore */
        }
      };
      page.on("response", onStoryChatResponse);
      await page.locator("#confirm-create-room").click();
      await page
        .locator("#story-prep-drawer:not([hidden])")
        .waitFor({ timeout: 60000 });
      await page
        .locator("#story-prep-messages .agent-msg.assistant")
        .first()
        .waitFor({ timeout: 90000 });
      const firstReply = await page
        .locator("#story-prep-messages .agent-msg.assistant")
        .last()
        .innerText();

      const layout = await page.evaluate(() => {
        const grid = document.querySelector("#story-prep-drawer .story-prep-grid");
        if (!grid) return null;
        const children = Array.from(grid.children).map((node) => {
          const rect = node.getBoundingClientRect();
          return { x: rect.x, y: rect.y, width: rect.width, height: rect.height };
        });
        const panel = document
          .querySelector("#story-prep-drawer .drawer-panel")
          .getBoundingClientRect();
        return {
          columns: getComputedStyle(grid).gridTemplateColumns,
          children,
          panel: { width: panel.width, height: panel.height },
        };
      });
      const horizontal = Boolean(
        layout &&
          layout.children.length >= 2 &&
          layout.children[1].x > layout.children[0].x &&
          layout.panel.width > layout.panel.height
      );

      const assistantBefore = await page
        .locator("#story-prep-messages .agent-msg.assistant")
        .count();
      await page
        .locator("#story-prep-input")
        .fill("请把故事梗概往独立调查事件方向收紧，强化线索推进");
      await page.locator("#story-prep-send").click();
      await page.waitForFunction(
        (before) =>
          document.querySelectorAll("#story-prep-messages .agent-msg.assistant")
            .length > before,
        assistantBefore,
        { timeout: 90000 }
      );
      const chatReply = await page
        .locator("#story-prep-messages .agent-msg.assistant")
        .last()
        .innerText();
      await page.waitForTimeout(300);
      page.off("response", onStoryChatResponse);

      const prepGenerateResponse = page.waitForResponse(
        (resp) =>
          resp.url().includes("/prep-characters/generate") &&
          resp.request().method() === "POST",
        { timeout: 120000 }
      );
      await page
        .locator("#story-prep-characters .prep-generate-row button")
        .click();
      const prepPayload = await (await prepGenerateResponse).json();
      const candidateSource = prepPayload?.item?.source || "";
      await page
        .locator("#story-prep-characters .prep-character-card")
        .first()
        .waitFor({ timeout: 120000 });
      const candidateText = await page
        .locator("#story-prep-characters .prep-character-card")
        .first()
        .innerText();
      const candidateSecretVisible = await page
        .locator("#story-prep-characters .prep-secret")
        .first()
        .isVisible();

      await page.locator("#story-prep-confirm").click();
      await page
        .locator("#story-prep-drawer")
        .waitFor({ state: "hidden", timeout: 20000 });
      await page.locator("#waiting-panel:not([hidden])").waitFor({ timeout: 15000 });
      await page
        .locator("#waiting-prep-characters .prep-character-card")
        .first()
        .waitFor({ timeout: 10000 });
      const waitingCandidates = await page
        .locator("#waiting-prep-characters .prep-character-card")
        .count();
      const injectionVisible = await page
        .locator("#waiting-story-injection-wrap")
        .isVisible();
      const injectionDefault = await page
        .locator("#waiting-story-injection")
        .inputValue();
      await page.locator("#waiting-story-injection").selectOption("none");
      await page.waitForFunction(
        () =>
          document.querySelector("#waiting-story-injection")?.value === "none",
        null,
        { timeout: 10000 }
      );
      const injectionAfter = await page
        .locator("#waiting-story-injection")
        .inputValue();
      await page.locator("#cancel-room-btn").click();
      await page.locator("#lobby-view:not([hidden])").waitFor({ timeout: 15000 });

      return {
        passed:
          horizontal &&
          Boolean(firstReply.trim()) &&
          Boolean(chatReply.trim()) &&
          Boolean(candidateText.trim()) &&
          candidateSecretVisible &&
          waitingCandidates >= 1 &&
          injectionVisible &&
          injectionAfter === "none" &&
          storyChatSources.length >= 2 &&
          storyChatSources.every((src) => src === "llm_story_prep") &&
          !["mock", "fallback_to_mock", ""].includes(candidateSource),
        horizontal_layout: horizontal,
        story_chat_sources: storyChatSources,
        candidate_source: candidateSource,
        layout,
        first_prep_reply_preview: preview(firstReply),
        chat_reply_preview: preview(chatReply),
        candidate_preview: preview(candidateText, 500),
        candidate_secret_visible_to_kp: candidateSecretVisible,
        waiting_candidates: waitingCandidates,
        kp_injection_visible: injectionVisible,
        kp_injection_default: injectionDefault,
        kp_injection_after_set_none: injectionAfter,
      };
    });

    // 8) 对局结束、赛后评分与保留角色（复用在第 5 步留下的进行中房间）。
    await recordStep("ending_retain_real", async () => {
      const roomTitle = investigationRoomTitle || `E2E 调查模式 ${stamp}`;
      const roomCard = page
        .locator("#room-list .room-item")
        .filter({ hasText: roomTitle })
        .first();
      await roomCard.waitFor({ timeout: 15000 });
      const enterBtn = roomCard.locator("button").first();
      const enterLabel = await enterBtn.innerText();
      await enterBtn.click();
      await page.locator("#game-view:not([hidden])").waitFor({ timeout: 20000 });
      await page.locator("#end-room-btn").waitFor({ timeout: 30000 });
      await page.locator("#end-room-btn").click();
      await page
        .locator("#feedback-panel:not([hidden])")
        .waitFor({ timeout: 30000 });

      // 赛后维度评分：整体/分维度点 5 分并提交。
      const rows = page.locator("#feedback-rows .feedback-row");
      const rowCount = await rows.count();
      for (let index = 0; index < rowCount; index += 1) {
        await rows.nth(index).locator(".feedback-scores button").last().click();
      }
      await page.locator("#feedback-comment").fill("E2E 赛后评价：调查线索与节奏清晰");
      await page.locator("#feedback-submit").click();
      await page.waitForFunction(
        () =>
          (document.querySelector("#feedback-status")?.textContent || "").includes(
            "已记录"
          ),
        null,
        { timeout: 15000 }
      );
      const feedbackSaved = true;

      const retainVisible = await page
        .locator("#retain-character-btn")
        .isVisible();
      await page.locator("#retain-character-btn").click();
      await page
        .locator("#toast")
        .filter({ hasText: "已保留到角色库" })
        .waitFor({ timeout: 10000 });
      await page.waitForFunction(
        () => document.querySelector("#retain-character-btn")?.hidden === true,
        null,
        { timeout: 10000 }
      );
      const retainOk = true;
      const endedStatus = await page.locator("#room-meta").innerText();
      await page.locator("#back-lobby-btn").click();
      await page.locator("#lobby-view:not([hidden])").waitFor({ timeout: 15000 });
      return {
        passed: feedbackSaved && retainVisible && retainOk,
        room_title: roomTitle,
        reenter_button: enterLabel,
        ended_meta: endedStatus,
        feedback_rows: rowCount,
        feedback_saved: feedbackSaved,
        retain_visible: retainVisible,
        retain_ok: retainOk,
        ending_modal_in_this_run: false,
      };
    });

    // 9) 道具背包与局外仓库流转（CoC 全预设《黑鸦堡的雨夜》开启 inventory_as_items）。
    await recordStep("items_warehouse_real", async () => {
      const cocProfileId = await pageProfileId(page, "coc");
      const created = await pageApi(page, "POST", "/api/v1/rooms", {
        profile_id: cocProfileId,
        ruleset_id: "coc7e",
        content_pack_id: "core_coc7e",
        module_id: "the_sleepless_castle",
        story_source: "preset",
        character: { source: "pregen", id: "lucas_fenn" },
      });
      const roomId = created.data?.session_id;
      const roomTitle = created.data?.title || "";
      const cocContext = await browser.newContext({
        viewport: { width: 1366, height: 900 },
      });
      const cocPage = await cocContext.newPage();
      try {
        await cocPage.goto(LEGACY_BASE + "/", { waitUntil: "networkidle" });
        await cocPage.locator("#auth-gate-email").fill(registeredEmail);
        await cocPage.locator("#auth-gate-password").fill("password123");
        await cocPage.locator("#auth-gate-login").click();
        await cocPage.locator(".mode-card").first().waitFor({ timeout: 20000 });
        await cocPage
          .locator(".mode-card")
          .filter({ hasText: "CoC" })
          .first()
          .click();
        await cocPage
          .locator("#lobby-view:not([hidden])")
          .waitFor({ timeout: 15000 });
        const lobbyInfo = await pageApi(
          cocPage,
          "GET",
          `/api/v1/me/lobby?profile_id=${cocProfileId}`
        );
        const target = (
          (lobbyInfo.data && lobbyInfo.data.lobby
            ? lobbyInfo.data.lobby.rooms
            : []) || []
        ).find((room) => room.id === roomId);
        const roomCode = target ? target.code : "";
        if (roomCode) {
          await cocPage.waitForFunction(
            (code) =>
              Array.from(document.querySelectorAll("#room-list .room-item")).some(
                (node) => (node.textContent || "").includes(code)
              ),
            roomCode,
            { timeout: 15000 }
          );
        }
        const card = cocPage
          .locator("#room-list .room-item")
          .filter({ hasText: roomCode || roomTitle })
          .first();
        await card.waitFor({ timeout: 15000 });
        await card.locator("button").first().click();
        await cocPage
          .locator("#waiting-panel:not([hidden])")
          .waitFor({ timeout: 20000 });
        const startBtn = cocPage.locator("#start-room-btn");
        await cocPage.waitForFunction(
          () => {
            const btn = document.querySelector("#start-room-btn");
            return btn && !btn.hidden && !btn.disabled;
          },
          null,
          { timeout: 15000 }
        );
        await startBtn.click();
        await cocPage.locator("#game-main:not([hidden])").waitFor({ timeout: 30000 });
        await cocPage.waitForFunction(
          () => {
            const input = document.querySelector("#action-input");
            return input && !input.disabled;
          },
          null,
          { timeout: 90000 }
        );
        await cocPage.waitForFunction(
          () => document.querySelectorAll("#backpack-personal .backpack-item").length > 0,
          null,
          { timeout: 20000 }
        );
        const backpackBefore = await cocPage
          .locator("#backpack-personal .backpack-item")
          .count();
        const depositedName = await cocPage
          .locator("#backpack-personal .backpack-item strong")
          .first()
          .innerText();
        const depositResp = cocPage.waitForResponse(
          (resp) =>
            resp.url().includes("/api/v1/me/warehouse/deposit") &&
            resp.request().method() === "POST",
          { timeout: 15000 }
        );
        await cocPage
          .locator("#backpack-personal .backpack-item")
          .first()
          .locator('button[data-action="deposit"]')
          .click();
        await depositResp;
        await cocPage.waitForFunction(
          (before) =>
            document.querySelectorAll("#backpack-personal .backpack-item").length <
            before,
          backpackBefore,
          { timeout: 15000 }
        );
        await cocPage.locator("#back-lobby-btn").click();
        await cocPage
          .locator("#lobby-view:not([hidden])")
          .waitFor({ timeout: 15000 });
        await cocPage.locator("#warehouse-btn").click();
        await cocPage
          .locator("#warehouse-drawer:not([hidden])")
          .waitFor({ timeout: 8000 });
        // 局内道具存入后进入账号背包（container=backpack），再移入仓库并移回背包。
        await cocPage.waitForFunction(
          (name) =>
            Array.from(
              document.querySelectorAll(
                "#account-backpack-list .warehouse-item strong"
              )
            ).some((node) => (node.textContent || "").includes(name)),
          depositedName,
          { timeout: 15000 }
        );
        const accountCard = cocPage
          .locator("#account-backpack-list .warehouse-item")
          .filter({ hasText: depositedName })
          .first();
        await accountCard.locator("button[data-backpack-to-warehouse]").click();
        await cocPage.waitForFunction(
          (name) =>
            Array.from(
              document.querySelectorAll("#warehouse-list .warehouse-item strong")
            ).some((node) => (node.textContent || "").includes(name)),
          depositedName,
          { timeout: 15000 }
        );
        const warehouseCard = cocPage
          .locator("#warehouse-list .warehouse-item")
          .filter({ hasText: depositedName })
          .first();
        await warehouseCard.locator("button[data-warehouse-to-backpack]").click();
        await cocPage.waitForFunction(
          (name) =>
            Array.from(
              document.querySelectorAll(
                "#account-backpack-list .warehouse-item strong"
              )
            ).some((node) => (node.textContent || "").includes(name)),
          depositedName,
          { timeout: 15000 }
        );
        const warehouseRoundtrip = true;
        await cocPage.locator("#warehouse-drawer .drawer-close").click();
        await pageApi(
          cocPage,
          "POST",
          `/api/v1/rooms/${roomId}/end?profile_id=${cocProfileId}`
        );
        return {
          passed:
            created.status === 200 &&
            backpackBefore > 0 &&
            warehouseRoundtrip,
          room_id: roomId,
          room_code: roomCode,
          module: "the_sleepless_castle",
          backpack_items_before_deposit: backpackBefore,
          deposited_item: depositedName,
          deposit_ok: true,
          warehouse_roundtrip_ok: warehouseRoundtrip,
        };
      } finally {
        await cocContext.close();
      }
    });

    // 10) 人类 KP 多人：第二玩家加入/审批/开局/GM 审批/AI 辅助/分头场景。
    await recordStep("host_dm_multiplayer_gm_assist", async () => {
      const playerContext = await browser.newContext({
        viewport: { width: 1366, height: 900 },
      });
      const playerPage = await playerContext.newPage();
      const playerErrors = [];
      playerPage.on("pageerror", (err) => playerErrors.push(err.message));
      try {
        // 第二玩家真实注册并进入自定义大厅。
        await playerPage.goto(LEGACY_BASE + "/", { waitUntil: "networkidle" });
        await playerPage.locator("#auth-gate-email").fill(
          `feature-e2e-p2-${stamp}@example.com`
        );
        await playerPage.locator("#auth-gate-password").fill("password123");
        await playerPage.locator("#auth-gate-name").fill("多人玩家");
        await playerPage.locator("#auth-gate-register").click();
        await playerPage.locator(".mode-card").first().waitFor({ timeout: 20000 });
        await playerPage
          .locator(".mode-card")
          .filter({ hasText: "自定义" })
          .first()
          .click();
        await playerPage
          .locator("#lobby-view:not([hidden])")
          .waitFor({ timeout: 15000 });

        // KP 创建预设 + 房主主持人房间（跳过筹备，直接等待区）。
        await page.locator("#create-room-btn").click();
        await page
          .locator("#create-room-modal:not([hidden])")
          .waitFor({ timeout: 8000 });
        await page.locator("#room-story-source").selectOption("preset");
        await page.locator("#room-dm-mode").selectOption("host_dm");
        const createRespPromise = page.waitForResponse(
          (resp) =>
            resp.url().includes("/api/v1/rooms") &&
            resp.request().method() === "POST" &&
            !resp.url().includes("/rooms/"),
          { timeout: 45000 }
        );
        await page.locator("#confirm-create-room").click();
        const mpRoom = await (await createRespPromise).json();
        const mpRoomId = mpRoom.session_id;
        await page
          .locator("#waiting-panel:not([hidden])")
          .waitFor({ timeout: 45000 });
        const mpRoomTitle = mpRoom.title || "灯塔最后一夜";

        // 第二玩家刷新大厅并按房间号精确加入（避免同名预设房间干扰）。
        const playerProfileId = await pageProfileId(playerPage, "custom");
        const playerLobby = await pageApi(
          playerPage,
          "GET",
          `/api/v1/me/lobby?profile_id=${playerProfileId}`
        );
        const targetRoom = (
          (playerLobby.data && playerLobby.data.lobby
            ? playerLobby.data.lobby.rooms
            : []) || []
        ).find((room) => room.id === mpRoomId);
        const targetRoomCode = targetRoom ? targetRoom.code : "";
        await playerPage.locator("#lobby-switch-mode").click();
        await playerPage.locator(".mode-card").first().waitFor({ timeout: 15000 });
        await playerPage
          .locator(".mode-card")
          .filter({ hasText: "自定义" })
          .first()
          .click();
        await playerPage
          .locator("#lobby-view:not([hidden])")
          .waitFor({ timeout: 15000 });
        if (targetRoomCode) {
          await playerPage.waitForFunction(
            (code) =>
              Array.from(document.querySelectorAll("#room-list .room-item")).some(
                (node) => (node.textContent || "").includes(code)
              ),
            targetRoomCode,
            { timeout: 20000 }
          );
        }
        const joinCard = playerPage
          .locator("#room-list .room-item")
          .filter({
            hasText: targetRoomCode
              ? `${mpRoomTitle} · ${targetRoomCode}`
              : mpRoomTitle,
          })
          .filter({ has: playerPage.getByRole("button", { name: "加入" }) })
          .first();
        await joinCard.waitFor({ timeout: 15000 });
        await joinCard.getByRole("button", { name: "加入" }).click();
        await playerPage
          .locator("#waiting-panel:not([hidden])")
          .waitFor({ timeout: 20000 });

        // 玩家选择预设角色 -> 进入待审批状态。
        await playerPage.waitForFunction(
          () =>
            Array.from(
              document.querySelectorAll("#waiting-character-select option")
            ).some((node) => String(node.value).startsWith("pregen:")),
          null,
          { timeout: 15000 }
        );
        const selectOptions = await playerPage
          .locator("#waiting-character-select option")
          .evaluateAll((nodes) =>
            nodes.map((node) => ({ value: node.value, text: node.textContent }))
          );
        const pregenOption = selectOptions.find((item) =>
          String(item.value).startsWith("pregen:")
        );
        await playerPage
          .locator("#waiting-character-select")
          .selectOption(pregenOption.value);
        await playerPage.locator("#room-create-character-btn").click();
        await playerPage.waitForFunction(
          () => {
            const btn = document.querySelector("#ready-btn");
            return (
              btn &&
              btn.disabled &&
              (btn.textContent || "").includes("等待")
            );
          },
          null,
          { timeout: 20000 }
        );

        // KP 在等待区批准玩家角色。
        await page.waitForFunction(
          () =>
            Array.from(
              document.querySelectorAll("#waiting-members .waiting-member")
            ).some((card) => (card.textContent || "").includes("多人玩家")),
          null,
          { timeout: 20000 }
        );
        const playerCard = page
          .locator("#waiting-members .waiting-member")
          .filter({ hasText: "多人玩家" })
          .first();
        await playerCard.getByRole("button", { name: "批准" }).click();
        await page.waitForFunction(
          () => {
            const card = Array.from(
              document.querySelectorAll("#waiting-members .waiting-member")
            ).find((node) => (node.textContent || "").includes("多人玩家"));
            return card && (card.textContent || "").includes("已批准");
          },
          null,
          { timeout: 15000 }
        );

        // 玩家准备 -> KP 开局。
        await playerPage.waitForFunction(
          () => {
            const btn = document.querySelector("#ready-btn");
            return btn && !btn.disabled;
          },
          null,
          { timeout: 15000 }
        );
        await playerPage.locator("#ready-btn").click();
        await page.waitForFunction(
          () => {
            const btn = document.querySelector("#start-room-btn");
            return btn && !btn.hidden && !btn.disabled;
          },
          null,
          { timeout: 20000 }
        );
        await page.locator("#start-room-btn").click();
        await page.locator("#game-main:not([hidden])").waitFor({ timeout: 30000 });
        await playerPage
          .locator("#composer")
          .waitFor({ timeout: 60000 });

        // 开启人类 KP 行动审批；玩家提交行动后挂起。
        const hostProfileId = await pageProfileId(page, "custom");
        const settingsResp = await pageApi(
          page,
          "PUT",
          `/api/v1/rooms/${mpRoomId}/settings`,
          { profile_id: hostProfileId, gm_approval_enabled: true }
        );
        await playerPage.waitForFunction(
          () => {
            const input = document.querySelector("#action-input");
            const btn = document.querySelector("#send-btn");
            return input && !input.disabled && btn && !btn.disabled;
          },
          null,
          { timeout: 60000 }
        );
        const playerNarrBefore = await playerPage
          .locator("#messages .message.narration")
          .count();
        await playerPage
          .locator("#action-input")
          .fill("我检查钟楼门口的台阶与门锁。");
        await playerPage.locator("#send-btn").click();
        await playerPage.waitForFunction(
          () => {
            const btn = document.querySelector("#send-btn");
            return btn && (btn.textContent || "").trim() === "发送";
          },
          null,
          { timeout: 20000 }
        );

        // KP 侧边栏出现待审批行动，并调用真实模型 AI 辅助。
        await page
          .locator("#gm-assist-input")
          .waitFor({ timeout: 30000 });
        await page.waitForFunction(
          () => {
            const item = document.querySelector("#gm-approval-list .gm-approval-item");
            return item && !item.hidden;
          },
          null,
          { timeout: 20000 }
        );
        const approvalText = await page
          .locator("#gm-approval-list .gm-approval-item textarea")
          .inputValue();
        const assistBefore = await page
          .locator("#gm-assist-messages .agent-msg.assistant")
          .count();
        await page
          .locator("#gm-assist-input")
          .fill("玩家接下来最值得检查的线索是什么？");
        await page.locator("#gm-assist-send").click();
        await page.waitForFunction(
          (before) =>
            document.querySelectorAll("#gm-assist-messages .agent-msg.assistant")
              .length > before,
          assistBefore,
          { timeout: 90000 }
        );
        const assistReply = await page
          .locator("#gm-assist-messages .agent-msg.assistant")
          .last()
          .innerText();

        // KP 批准并执行玩家行动 -> 双端都能看到新叙事。
        const hostNarrBefore = await page
          .locator("#messages .message.narration")
          .count();
        await page
          .locator("#gm-approval-list .gm-approval-item button.primary")
          .click();
        // 必须等到新叙事真正生成（事务提交、行动锁释放），不能只看待审批项消失。
        await page.waitForFunction(
          (before) =>
            document.querySelectorAll("#messages .message.narration").length >
            before,
          hostNarrBefore,
          { timeout: 120000 }
        );
        await page.waitForFunction(
          () => {
            const list = document.querySelector("#gm-approval-list");
            return !list || list.hidden || !list.querySelector(".gm-approval-item");
          },
          null,
          { timeout: 30000 }
        );
        await page
          .locator("#messages .message.player")
          .filter({ hasText: "我检查钟楼门口" })
          .waitFor({ timeout: 30000 });
        // 给行动锁释放留出极小余量。
        await page.waitForTimeout(800);
        await playerPage
          .locator("#messages .message.player")
          .filter({ hasText: "我检查钟楼门口" })
          .waitFor({ timeout: 120000 });
        await playerPage.waitForFunction(
          (before) =>
            document.querySelectorAll("#messages .message.narration").length >
            before,
          playerNarrBefore,
          { timeout: 120000 }
        );
        // 等待轮询把审批后的叙事刷新完整，再记录基线。
        await playerPage.waitForTimeout(1500);
        const approvedNarration = await playerPage
          .locator("#messages .message.narration")
          .last()
          .innerText();

        // 玩家单独行动 -> 分头场景面板出现。
        await playerPage.locator("#action-scope-btn").click();
        await playerPage.waitForFunction(
          () =>
            (document.querySelector("#action-scope-btn")?.textContent || "").trim() ===
            "单独",
          null,
          { timeout: 5000 }
        );
        const soloBefore = await playerPage
          .locator("#messages .message.narration")
          .count();
        const soloAction = "我独自绕到钟楼后巷查看排水沟。";
        await playerPage.locator("#action-input").fill(soloAction);
        let soloStatus = 0;
        let soloBody = "";
        for (let attempt = 0; attempt < 3; attempt += 1) {
          const soloResponsePromise = playerPage.waitForResponse(
            (resp) =>
              resp.url().includes(`/api/v1/rooms/${mpRoomId}/actions`) &&
              resp.request().method() === "POST",
            { timeout: 120000 }
          );
          await playerPage.locator("#send-btn").click();
          const soloResponse = await soloResponsePromise;
          soloStatus = soloResponse.status();
          soloBody = await soloResponse.text().catch(() => "");
          if (
            soloBody.includes("ACTION_IN_PROGRESS") ||
            soloBody.includes("上一条行动还在处理中")
          ) {
            await playerPage.waitForTimeout(3000);
            continue;
          }
          break;
        }
        if (soloStatus >= 400) {
          throw new Error(`solo action failed: ${soloStatus} ${soloBody.slice(0, 300)}`);
        }
        if (soloBody.includes("event: error") || !soloBody.includes("event: done")) {
          throw new Error(
            `solo action stream error: status=${soloStatus} body=${soloBody.slice(0, 400)}`
          );
        }
        await playerPage
          .locator("#messages .message.player")
          .filter({ hasText: "我独自绕到钟楼后巷" })
          .waitFor({ timeout: 30000 });
        await playerPage.waitForFunction(
          (before) =>
            document.querySelectorAll("#messages .message.narration").length >
            before,
          soloBefore,
          { timeout: 120000 }
        );
        await playerPage
          .locator("#split-scenes-view:not([hidden])")
          .waitFor({ timeout: 30000 });
        const splitRows = await playerPage
          .locator("#split-scenes-list .split-scene-row")
          .count();
        const splitText = splitRows
          ? await playerPage
              .locator("#split-scenes-list .split-scene-row")
              .first()
              .innerText()
          : "";

        // 清理：结束多人房间并回到大厅。
        await page.locator("#end-room-btn").click();
        await page.waitForFunction(
          () => {
            const panel = document.querySelector("#feedback-panel");
            return panel && !panel.hidden;
          },
          null,
          { timeout: 30000 }
        );
        await page.locator("#back-lobby-btn").click();
        await page.locator("#lobby-view:not([hidden])").waitFor({ timeout: 15000 });

        return {
          passed:
            settingsResp.status === 200 &&
            Boolean(approvalText.trim()) &&
            Boolean(assistReply.trim()) &&
            Boolean(approvedNarration.trim()) &&
            splitRows >= 1 &&
            playerErrors.length === 0,
          room_id: mpRoomId,
          second_player_registered: true,
          character_approved: true,
          gm_approval_enabled: settingsResp.status === 200,
          pending_action_text: approvalText,
          gm_assist_reply_preview: preview(assistReply),
          approved_narration_preview: preview(approvedNarration, 360),
          solo_action_status: soloStatus,
          split_scene_rows: splitRows,
          split_scene_preview: preview(splitText),
          player_errors: playerErrors,
        };
      } finally {
        await playerContext.close();
      }
    });

    // 10) 终局节点与结局弹窗（预设《灯塔最后一夜》真实推进到结局）。
    await recordStep("ending_modal_real", async () => {
      const profileId = await pageProfileId(page, "custom");
      const created = await pageApi(page, "POST", "/api/v1/rooms", {
        profile_id: profileId,
        ruleset_id: "custom_d100",
        content_pack_id: "custom_lighthouse",
        module_id: "lighthouse_30",
        story_source: "preset",
        character: { source: "pregen", id: "reporter" },
      });
      const roomId = created.data?.session_id;
      const roomTitle = created.data?.title || "灯塔最后一夜";
      const endContext = await browser.newContext({
        viewport: { width: 1366, height: 900 },
      });
      const endPage = await endContext.newPage();
      try {
        await endPage.goto(LEGACY_BASE + "/", { waitUntil: "networkidle" });
        await endPage.locator("#auth-gate-email").fill(registeredEmail);
        await endPage.locator("#auth-gate-password").fill("password123");
        await endPage.locator("#auth-gate-login").click();
        await endPage.locator(".mode-card").first().waitFor({ timeout: 20000 });
        await endPage
          .locator(".mode-card")
          .filter({ hasText: "自定义" })
          .first()
          .click();
        await endPage
          .locator("#lobby-view:not([hidden])")
          .waitFor({ timeout: 15000 });
        const lobbyInfo = await pageApi(
          endPage,
          "GET",
          `/api/v1/me/lobby?profile_id=${profileId}`
        );
        const target = (
          (lobbyInfo.data && lobbyInfo.data.lobby
            ? lobbyInfo.data.lobby.rooms
            : []) || []
        ).find((room) => room.id === roomId);
        const roomCode = target ? target.code : "";
        if (roomCode) {
          await endPage.waitForFunction(
            (code) =>
              Array.from(document.querySelectorAll("#room-list .room-item")).some(
                (node) => (node.textContent || "").includes(code)
              ),
            roomCode,
            { timeout: 15000 }
          );
        }
        const card = endPage
          .locator("#room-list .room-item")
          .filter({ hasText: roomCode || roomTitle })
          .first();
        await card.waitFor({ timeout: 15000 });
        await card.locator("button").first().click();
        await endPage
          .locator("#waiting-panel:not([hidden])")
          .waitFor({ timeout: 20000 });
        await endPage.waitForFunction(
          () => {
            const btn = document.querySelector("#start-room-btn");
            return btn && !btn.hidden && !btn.disabled;
          },
          null,
          { timeout: 15000 }
        );
        await endPage.locator("#start-room-btn").click();
        await endPage.locator("#game-main:not([hidden])").waitFor({ timeout: 30000 });
        await endPage.waitForFunction(
          () => {
            const input = document.querySelector("#action-input");
            const btn = document.querySelector("#send-btn");
            return input && !input.disabled && btn && !btn.disabled;
          },
          null,
          { timeout: 90000 }
        );

        const actions = [
          "我撬开地下室铁门",
          "我调查守塔人的日志",
          "我点亮灯塔控制台",
          "我下到海蚀洞查看",
          "我熄灭灯塔，放走下面的东西",
          "我继续调查并推进当前场景",
          "我继续沿着当前线索推进",
        ];
        let ended = false;
        let endedAtAction = "";
        for (const action of actions) {
          const feedbackVisible = await endPage
            .locator("#feedback-panel:not([hidden])")
            .isVisible()
            .catch(() => false);
          if (feedbackVisible) {
            ended = true;
            break;
          }
          const actionResponsePromise = endPage.waitForResponse(
            (resp) =>
              resp.url().includes(`/api/v1/rooms/${roomId}/actions`) &&
              resp.request().method() === "POST",
            { timeout: 120000 }
          );
          await endPage.locator("#action-input").fill(action);
          await endPage.locator("#send-btn").click();
          const actionResponse = await actionResponsePromise;
          await actionResponse.text().catch(() => "");
          if (actionResponse.status() >= 400) {
            throw new Error(`ending action failed: ${action} ${actionResponse.status()}`);
          }
          await endPage.waitForFunction(
            () => {
              const btn = document.querySelector("#send-btn");
              const panel = document.querySelector("#feedback-panel");
              return (
                (btn && (btn.textContent || "").trim() === "发送" && !btn.disabled) ||
                (panel && !panel.hidden)
              );
            },
            null,
            { timeout: 60000 }
          );
          const meta = await endPage.locator("#room-meta").innerText();
          if (meta.includes("已结束")) {
            ended = true;
            endedAtAction = action;
            break;
          }
        }
        if (!ended) {
          const meta = await endPage.locator("#room-meta").innerText();
          throw new Error(`ending not reached, meta=${meta}`);
        }
        const endingBadge = endPage.locator(".message-badge.ending").last();
        await endingBadge.waitFor({ timeout: 15000 });
        const badgeText = await endingBadge.innerText();
        const reviewBtn = endPage.locator(".ending-review-btn").last();
        await reviewBtn.waitFor({ timeout: 15000 });
        await reviewBtn.click();
        await endPage
          .locator("#ending-modal:not([hidden])")
          .waitFor({ timeout: 15000 });
        const endingTitle = await endPage.locator("#ending-title").innerText();
        const endingSummary = await endPage
          .locator("#ending-summary")
          .innerText();
        const endingEpilogue = await endPage
          .locator("#ending-epilogue")
          .innerText();
        const endingModalVisible = true;
        const endingMeta = await endPage.locator("#room-meta").innerText();
        return {
          passed:
            ended &&
            endingModalVisible &&
            endingTitle.includes("达成结局") &&
            Boolean(endingSummary.trim()),
          room_id: roomId,
          room_code: roomCode,
          ended_at_action: endedAtAction,
          ending_badge: badgeText,
          ending_meta: endingMeta,
          ending_title: endingTitle,
          ending_summary_preview: preview(endingSummary, 300),
          ending_epilogue_preview: preview(endingEpilogue, 200),
        };
      } finally {
        await endContext.close();
      }
    });

    // 11) 故事蓝图阶段审批与长篇状态机（真实 API + 持久化）。
    await recordStep("blueprint_longform_api", async () => {
      const profileId = await pageProfileId(page, "custom");
      const created = await pageApi(page, "POST", "/api/v1/rooms", {
        profile_id: profileId,
        ruleset_id: "custom_d100",
        content_pack_id: "custom_lighthouse",
        module_id: "lighthouse_30",
        story_source: "preset",
        character: { source: "pregen", id: "reporter" },
      });
      const roomId = created.data?.session_id;
      const view = await pageApi(
        page,
        "GET",
        `/api/v1/rooms/${roomId}/blueprint?profile_id=${profileId}`
      );
      const blueprint = view.data?.blueprint || {};
      const stageCount = Object.keys(blueprint.stages || {}).length;

      const rejected = await pageApi(
        page,
        "POST",
        `/api/v1/rooms/${roomId}/blueprint/stages/theme/reject`,
        { profile_id: profileId, note: "E2E 驳回重审" }
      );
      const stageOrder = [
        "theme",
        "world",
        "characters",
        "outline",
        "scene_cards",
        "prose",
      ];
      const stageStatuses = [];
      for (const stage of stageOrder) {
        const approved = await pageApi(
          page,
          "POST",
          `/api/v1/rooms/${roomId}/blueprint/stages/${stage}/approve`,
          { profile_id: profileId, note: `E2E 批准 ${stage}` }
        );
        stageStatuses.push(
          approved.data?.blueprint?.stages?.[stage]?.status || "missing"
        );
      }
      const approvedWhole = await pageApi(
        page,
        "POST",
        `/api/v1/rooms/${roomId}/blueprint/approve`,
        { profile_id: profileId, lock: false }
      );
      const longformStart = await pageApi(
        page,
        "POST",
        `/api/v1/rooms/${roomId}/longform/start`,
        { profile_id: profileId, title: "E2E 长篇状态机" }
      );
      const recorded = await pageApi(
        page,
        "PUT",
        `/api/v1/rooms/${roomId}/longform/stages/theme`,
        { profile_id: profileId, content: { premise: "E2E 长篇立意" } }
      );
      const blockedWorld = await pageApi(
        page,
        "PUT",
        `/api/v1/rooms/${roomId}/longform/stages/world`,
        { profile_id: profileId, content: { world: "未批准前不可写入" } }
      );
      const approvedTheme = await pageApi(
        page,
        "POST",
        `/api/v1/rooms/${roomId}/longform/stages/theme/approve`,
        { profile_id: profileId, note: "E2E 确认立意" }
      );
      const locked = await pageApi(
        page,
        "POST",
        `/api/v1/rooms/${roomId}/blueprint/lock`,
        { profile_id: profileId, note: "E2E 锁定" }
      );
      const blueprintAfter = await pageApi(
        page,
        "GET",
        `/api/v1/rooms/${roomId}/blueprint?profile_id=${profileId}`
      );
      const longformSummary =
        blueprintAfter.data?.summary?.longform ||
        blueprintAfter.data?.blueprint?.stages?.longform ||
        {};
      return {
        passed:
          created.status === 200 &&
          stageCount === 6 &&
          rejected.status === 200 &&
          stageStatuses.every((status) => status === "approved") &&
          approvedWhole.status === 200 &&
          longformStart.status === 200 &&
          recorded.status === 200 &&
          blockedWorld.status === 422 &&
          approvedTheme.status === 200 &&
          locked.status === 200,
        room_id: roomId,
        stage_count: stageCount,
        after_reject_blueprint_status: rejected.data?.blueprint?.status,
        approved_stage_statuses: stageStatuses,
        whole_blueprint_status: approvedWhole.data?.blueprint?.status,
        longform_start_stage: longformStart.data?.summary?.current_stage,
        recorded_theme_status:
          recorded.data?.summary?.stages?.theme?.status,
        blocked_guard_status: blockedWorld.status,
        blocked_guard_error:
          blockedWorld.data?.error?.code || blockedWorld.data?.detail || "",
        after_theme_approve_stage:
          approvedTheme.data?.summary?.current_stage,
        locked_status: locked.data?.blueprint?.status,
        longform_summary: longformSummary,
      };
    });

    // 11) React 独立前端：登录 -> 模式 -> 大厅 -> 创建房间弹窗（含玩法模式）。
    if (REACT_BASE) {
      await recordStep("react_lobby_modal", async () => {
        const reactPage = await context.newPage();
        const errors = [];
        reactPage.on("pageerror", (err) => errors.push(err.message));
        await reactPage.goto(REACT_BASE + "/", { waitUntil: "networkidle" });
        // React 独立构建在 dev 端口使用自己的 origin；单进程直连时 demo 接口
        // 只由 Portal 提供，这里走真实注册链路验证。
        const reactEmail = `react-feature-${stamp}@example.com`;
        await reactPage
          .locator(".auth-tabs button")
          .filter({ hasText: "注册" })
          .click();
        await reactPage.locator("input[type=email]").fill(reactEmail);
        await reactPage.locator("input[type=password]").fill("password123");
        await reactPage.locator(".auth-form input").nth(2).fill("React验收");
        await reactPage.getByRole("button", { name: "创建账号" }).click();
        await reactPage.locator(".mode-card").first().waitFor({ timeout: 20000 });
        const cards = await reactPage.locator(".mode-card").count();
        await reactPage
          .locator(".mode-card")
          .filter({ hasText: "自定义" })
          .first()
          .click();
        await reactPage.waitForURL("**/lobby", { timeout: 15000 });
        await reactPage
          .getByRole("button", { name: "创建房间" })
          .waitFor({ timeout: 15000 });
        await reactPage.getByRole("button", { name: "创建房间" }).click();
        await reactPage.locator(".modal-card").waitFor({ timeout: 10000 });
        // 默认预设故事不提供玩法模式选择；切到「按标签生成」后才出现。
        const presetModalText = await reactPage.locator(".modal-card").innerText();
        const reactPresetPlayModeHidden =
          (await reactPage
            .locator('.modal-card select option[value="investigation"]')
            .count()) === 0 && presetModalText.includes("不提供玩法模式选择");
        await reactPage
          .getByRole("button", { name: "按标签生成" })
          .click();
        await reactPage.waitForFunction(
          () =>
            (document.querySelector(".modal-card")?.innerText || "").includes(
              "玩法模式"
            ),
          null,
          { timeout: 5000 }
        );
        const modalText = await reactPage.locator(".modal-card").innerText();
        const playSelect = reactPage.locator(".modal-card select").filter({
          has: reactPage.locator('option[value="investigation"]'),
        });
        const playOptions = await playSelect.locator("option").allInnerTexts();
        await reactPage.locator(".modal-card .icon-close").click();
        const lobbyText = await reactPage.locator("body").innerText();
        await reactPage.close();
        return {
          passed:
            cards === 3 &&
            reactPresetPlayModeHidden &&
            modalText.includes("玩法模式") &&
            playOptions.some((t) => t.includes("调查")) &&
            playOptions.some((t) => t.includes("饰演")) &&
            lobbyText.includes("局外仓库") &&
            errors.length === 0,
          registered_email: reactEmail,
          mode_cards: cards,
          preset_play_mode_hidden: reactPresetPlayModeHidden,
          play_mode_options: playOptions,
          lobby_has_warehouse: lobbyText.includes("局外仓库"),
          errors,
        };
      });
    } else {
      result.steps.react_lobby_modal = {
        passed: false,
        skipped: true,
        error: "未传入 React 前端地址",
      };
    }
  } finally {
    result.console_errors = consoleErrors.slice(0, 20);
    await browser.close();
  }

  const requiredSteps = Object.keys(result.steps).filter(
    (key) => !result.steps[key].skipped
  );
  result.passed =
    requiredSteps.length > 0 &&
    requiredSteps.every((key) => result.steps[key].passed);

  fs.mkdirSync(path.dirname(OUT), { recursive: true });
  fs.writeFileSync(OUT, JSON.stringify(result, null, 2) + "\n", "utf8");
  console.log(`report: ${OUT}`);
  console.log(`passed: ${result.passed}`);
  process.exit(result.passed ? 0 : 1);
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
