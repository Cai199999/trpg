const state = {
  sessionId: null,
  session: null,
  profiles: [],
  activeProfile: null,
  lobbyData: null,
  user: null,
  roomFilter: "",
  selectedPresetId: null,
  selectedPresetPregenId: null,
  matchTags: new Set(),
  createTags: new Set(),
  roomTagFilter: new Set(),
  roomTagExpanded: false,
  roomTagCatalog: null,
  modeSummaries: [],
  tagClicks: {},
  roomCharacters: [],
  characterDetail: null,
  showBaseSkills: false,
  storyPrepMessages: [],
  storyPrepBrief: null,
  gmAssistMessages: [],
  gmApprovals: [],
  gmApprovalLoading: false,
  gmAssistSessionId: null,
  // 埋点：自由行动的起笔时间与编辑次数。
  actionStartedAt: null,
  actionEditCount: 0,
  // 埋点：当前题目/暗线的展示时间与编辑次数。
  questionPromptId: null,
  questionStartedAt: null,
  questionEditCount: 0,
  feedbackScores: {},
  feedbackSubmittedRoomId: null,
  // 单条 Agent 输出反馈：key = roomId:agentType:messageId -> {rating, reason_tags, note}。
  agentMessageFeedback: {},
  // 原因标签由后端接口下发，避免前端另写一份规则数据。
  agentFeedbackReasons: null,
  retainedRoomIds: new Set(),
  characterData: null,
  characterSheet: null,
  avatarOptions: [],
  agentMessages: [],
  agentSheet: null,
  returnToCreateRoom: false,
  editingCharacterId: null,
  waitingPreview: null,
  // 底部角色卡当前管理的成员；null 表示房主自己。
  waitingSelectedMemberId: null,
  // 最近一次角色/成员写操作时间；轮询用它丢弃更早发起的旧响应。
  lastSessionMutationAt: 0,
  polling: null,
  ws: null,
  wsRetry: null,
  refreshTimer: null,
  // 骰子动画：按消息 id 去重，避免轮询重复播放。
  seenDice: new Set(),
  diceInitialized: false,
  diceQueue: [],
  diceBusy: false,
  diceEpoch: 0,
  diceActiveAnimations: [],
  // 聊天滚动与笔记本。
  lastMessageId: 0,
  messagesRendered: false,
  // 对局内“行动/讨论”切换；讨论不触发 GM，也不影响行动输入。
  roomMode: "action",
  // 单独行动：行动、检定与叙事只对本人和 GM 可见。
  soloAction: false,
  splitScenes: [],
  sceneTokenPositions: {},
  // 地图视图：2D 区域地图或 3D 场景切片。
  mapView: "2d",
  mapViewTouched: false,
  latestMap: null,
  scene3d: { rot: -18, tilt: 58, zoom: 1, pointer: null, dragEndAt: 0 },
  scene3dTokenZones: {},
  // 持续开麦：独立于其他操作，只有再次点击或离开房间才关闭。
  micOpen: false,
  micRecognition: null,
  micSupported: false,
  actionSending: false,
  actionQueue: [],
  actionDebounceTimer: null,
  actionStreamingText: "",
  pendingSelection: "",
  // 真实游玩时间：以服务端 elapsed_sec 为锚点，本地每秒跳动。
  playClock: { elapsed: 0, at: 0, running: false, started: false, ended: false, targetMin: 0 },
  notebook: [],
  notebookKey: "",
  backpack: [],
  backpackBusy: false,
  backpackTimer: null,
  backpackAllPlayers: false,
  backpackIsHost: false,
  backpackQuery: "",
  backpackCapacity: null,
  warehouseItems: [],
  warehouseQuery: "",
  warehouseTimer: null,
  accountBackpackItems: [],
  accountBackpackQuery: "",
  accountBackpackTimer: null,
  warehouseHistory: [],
  pendingTransfer: null,
  toastTimer: null,
  // 结局弹窗每局只主动弹一次，关闭后不因轮询反复出现。
  endingShownKey: "",
};

// 没有头像时的占位图：加号，避免误用某个默认角色头像。
const PLUS_AVATAR =
  "data:image/svg+xml;utf8," +
  encodeURIComponent(
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 96 96">' +
      '<rect width="96" height="96" rx="48" fill="#2a3542"/>' +
      '<path d="M48 28v40M28 48h40" stroke="#8b98a5" stroke-width="6" ' +
      'stroke-linecap="round"/></svg>'
  );

// 登录后的模式选择卡片：图片 + 标题 + 一段描述。
const MODE_META = {
  coc: {
    title: "CoC",
    image: "/static/images/coc.svg",
    avatar: "/static/images/avatar-detective.svg",
    alt: "月下的钟楼与宇宙恐怖",
    description:
      "宇宙恐怖调查：默认以秘密、线索、理智压力与不可名状之物为核心。",
    defaultTags: ["宇宙恐怖", "黑暗", "调查"],
  },
  dnd: {
    title: "DnD",
    image: "/static/images/dnd.svg",
    avatar: "/static/images/avatar-detective.svg",
    alt: "石拱门、长剑与二十面骰",
    description:
      "英雄奇幻冒险：默认以探索、战斗、魔法与英雄选择为核心。",
    defaultTags: ["奇幻", "史诗", "战斗"],
  },
  custom: {
    title: "自定义",
    image: "/static/images/custom.svg",
    avatar: "/static/images/avatar-detective.svg",
    alt: "暴风雨中的灯塔",
    description:
      "自研 d100：以标签、角色背景与已发生事实为锚点，支持旧版/新版并存。",
    defaultTags: ["悬疑", "角色驱动", "调查"],
  },
};

// 每个档案默认使用的规则、内容包、模组与预制卡。
const PRESET_TIER_LABELS = {
  full: "完全预设",
  semi: "半预设",
};
const ROOM_CONFIG = {
  coc: {
    ruleset_id: "coc7e",
    content_pack_id: "core_coc7e",
    module_id: "the_thirteenth_bell",
    character: { source: "pregen", id: "reporter" },
  },
  dnd: {
    ruleset_id: "dnd5e_srd",
    content_pack_id: "core_dnd5e_srd",
    module_id: "the_grey_stone_oath",
    character: { source: "pregen", id: "ranger" },
  },
  custom: {
    ruleset_id: "custom_d100",
    content_pack_id: "custom_lighthouse",
    module_id: "lighthouse_30",
    character: { source: "pregen", id: "reporter" },
  },
};

const el = {
  // 模式选择
  modeOverlay: document.getElementById("mode-overlay"),
  modeGrid: document.getElementById("mode-grid"),
  modeAccount: document.getElementById("mode-account"),
  modeAccountAvatar: document.getElementById("mode-account-avatar"),
  modeAccountName: document.getElementById("mode-account-name"),
  modeAccountEmail: document.getElementById("mode-account-email"),
  modeAccountCenter: document.getElementById("mode-account-center"),
  modeAccountLogout: document.getElementById("mode-account-logout"),
  // 大厅
  lobbyView: document.getElementById("lobby-view"),
  lobbyModeLabel: document.getElementById("lobby-mode-label"),
  friendsBtn: document.getElementById("friends-btn"),
  charactersBtn: document.getElementById("characters-btn"),
  lobbySwitchMode: document.getElementById("lobby-switch-mode"),
  lobbyBg: document.getElementById("lobby-bg"),
  lobbyTitle: document.getElementById("lobby-title"),
  lobbyEyebrow: document.getElementById("lobby-eyebrow"),
  lobbyTags: document.getElementById("lobby-tags"),
  lobbySide: document.getElementById("lobby-side"),
  lobbyGraveyardCard: document.getElementById("lobby-graveyard-card"),
  lobbyGraveyard: document.getElementById("lobby-graveyard"),
  matchStatus: document.getElementById("match-status"),
  quickMatch: document.getElementById("quick-match-btn"),
  createRoom: document.getElementById("create-room-btn"),
  roomSearch: document.getElementById("room-search"),
  roomTagFilter: document.getElementById("room-tag-filter"),
  roomTagToggle: document.getElementById("room-tag-toggle"),
  roomList: document.getElementById("room-list"),
  createRoomModal: document.getElementById("create-room-modal"),
  roomStorySource: document.getElementById("room-story-source"),
  presetSection: document.getElementById("preset-section"),
  presetOptions: document.getElementById("preset-options"),
  presetPregenSelect: document.getElementById("preset-pregen-select"),
  presetPregenLabel: document.getElementById("preset-pregen-label"),
  roomTitleInput: document.getElementById("room-title-input"),
  roomAdventureInput: document.getElementById("room-adventure-input"),
  roomTimeTarget: document.getElementById("room-time-target"),
  roomVisibility: document.getElementById("room-visibility"),
  roomAllowLate: document.getElementById("room-allow-late"),
  roomAllowCustom: document.getElementById("room-allow-custom"),
  roomRulesLabel: document.getElementById("room-rules-label"),
  roomRulesRow: document.getElementById("room-rules-row"),
  roomDifficulty: document.getElementById("room-difficulty"),
  roomDmMode: document.getElementById("room-dm-mode"),
  roomPlayMode: document.getElementById("room-play-mode"),
  roomPlayModeWrap: document.getElementById("room-play-mode-wrap"),
  createTags: document.getElementById("create-tags"),
  createTagsSection: document.getElementById("create-tags-section"),
  cancelCreateRoom: document.getElementById("cancel-create-room"),
  confirmCreateRoom: document.getElementById("confirm-create-room"),
  roomCreatingOverlay: document.getElementById("room-creating-overlay"),
  // 匹配偏好
  matchModal: document.getElementById("match-modal"),
  matchTags: document.getElementById("match-tags"),
  cancelMatch: document.getElementById("cancel-match"),
  startMatch: document.getElementById("start-match"),
  // 个人中心 / 角色创建
  accountBtn: document.getElementById("account-btn"),
  accountDrawer: document.getElementById("account-drawer"),
  accountName: document.getElementById("account-name"),
  accountProfiles: document.getElementById("account-profiles"),
  authStatus: document.getElementById("auth-status"),
  authForm: document.getElementById("auth-form"),
  authEmail: document.getElementById("auth-email"),
  authPassword: document.getElementById("auth-password"),
  authName: document.getElementById("auth-name"),
  authLogin: document.getElementById("auth-login"),
  authRegister: document.getElementById("auth-register"),
  authLogout: document.getElementById("auth-logout"),
  authGate: document.getElementById("auth-gate"),
  authGateEmail: document.getElementById("auth-gate-email"),
  authGatePassword: document.getElementById("auth-gate-password"),
  authGateName: document.getElementById("auth-gate-name"),
  authGateLogin: document.getElementById("auth-gate-login"),
  authGateRegister: document.getElementById("auth-gate-register"),
  authGateDemo: document.getElementById("auth-gate-demo"),
  settingsBtn: document.getElementById("settings-btn"),
  settingsDrawer: document.getElementById("settings-drawer"),
  settingsSwitchAccount: document.getElementById("settings-switch-account"),
  settingOnline: document.getElementById("setting-online"),
  settingInvite: document.getElementById("setting-invite"),
  settingTraining: document.getElementById("setting-training"),
  settingReduceMotion: document.getElementById("setting-reduce-motion"),
  characterCreateView: document.getElementById("character-create-view"),
  characterModeLabel: document.getElementById("character-mode-label"),
  characterAvatar: document.getElementById("character-avatar"),
  characterAvatarImg: document.getElementById("character-avatar-img"),
  characterAvatarFile: document.getElementById("character-avatar-file"),
  avatarPicker: document.getElementById("avatar-picker"),
  avatarOptions: document.getElementById("avatar-options"),
  avatarImportBtn: document.getElementById("avatar-import-btn"),
  avatarAgentBtn: document.getElementById("avatar-agent-btn"),
  characterRequirements: document.getElementById("character-requirements"),
  characterPoints: document.getElementById("character-points"),
  characterWarnings: document.getElementById("character-warnings"),
  characterForm: document.getElementById("character-form"),
  characterSave: document.getElementById("character-save"),
  agentMessages: document.getElementById("agent-messages"),
  agentForm: document.getElementById("agent-form"),
  agentInput: document.getElementById("agent-input"),
  agentSend: document.getElementById("agent-send"),
  agentApply: document.getElementById("agent-apply"),
  // 对局
  gameView: document.getElementById("game-view"),
  gameMain: document.getElementById("game-main"),
  title: document.getElementById("room-title"),
  meta: document.getElementById("room-meta"),
  clock: document.getElementById("clock"),
  roomSettingsBtn: document.getElementById("room-settings-btn"),
  roomSettingsModal: document.getElementById("room-settings-modal"),
  settingAiAutoProposal: document.getElementById("setting-ai-auto-proposal"),
  settingStoryChain: document.getElementById("setting-story-chain"),
  settingStoryChainNote: document.getElementById("setting-story-chain-note"),
  settingTemporaryBranch: document.getElementById("setting-temporary-branch"),
  settingTemporaryBranchNote: document.getElementById("setting-temporary-branch-note"),
  micBtn: document.getElementById("mic-btn"),
  roomModeTabs: document.getElementById("room-mode-tabs"),
  tabAction: document.getElementById("tab-action"),
  tabDiscussion: document.getElementById("tab-discussion"),
  discussionForm: document.getElementById("discussion-form"),
  discussionTarget: document.getElementById("discussion-target"),
  discussionInput: document.getElementById("discussion-input"),
  discussionSend: document.getElementById("discussion-send"),
  actionScopeBtn: document.getElementById("action-scope-btn"),
  splitScenesView: document.getElementById("split-scenes-view"),
  splitScenesList: document.getElementById("split-scenes-list"),
  splitScenesStatus: document.getElementById("split-scenes-status"),
  waitingPanel: document.getElementById("waiting-panel"),
  waitingStatus: document.getElementById("waiting-status"),
  waitingCharacterBox: document.getElementById("waiting-character-box"),
  waitingCharacterOwner: document.getElementById("waiting-character-owner"),
  waitingMembers: document.getElementById("waiting-members"),
  waitingPrepCharacters: document.getElementById("waiting-prep-characters"),
  waitingCharacterAvatar: document.getElementById("waiting-character-avatar"),
  waitingCharacterTitle: document.getElementById("waiting-character-title"),
  waitingCharacterBg: document.getElementById("waiting-character-bg"),
  waitingCharacterSelect: document.getElementById("waiting-character-select"),
  waitingStoryInjectionWrap: document.getElementById("waiting-story-injection-wrap"),
  waitingStoryInjection: document.getElementById("waiting-story-injection"),
  waitingChatMessages: document.getElementById("waiting-chat-messages"),
  waitingChatForm: document.getElementById("waiting-chat-form"),
  waitingChatTarget: document.getElementById("waiting-chat-target"),
  waitingChatInput: document.getElementById("waiting-chat-input"),
  storyPrepDrawer: document.getElementById("story-prep-drawer"),
  storyPrepMessages: document.getElementById("story-prep-messages"),
  storyPrepForm: document.getElementById("story-prep-form"),
  storyPrepInput: document.getElementById("story-prep-input"),
  storyPrepConfirm: document.getElementById("story-prep-confirm"),
  storyPrepCharacters: document.getElementById("story-prep-characters"),
  sideGmAssistView: document.getElementById("side-gm-assist-view"),
  gmAssistMessages: document.getElementById("gm-assist-messages"),
  gmApprovalList: document.getElementById("gm-approval-list"),
  gmAssistForm: document.getElementById("gm-assist-form"),
  gmAssistInput: document.getElementById("gm-assist-input"),
  gmAvatar: document.getElementById("gm-avatar"),
  gmPlayerName: document.getElementById("gm-player-name"),
  selfPlayerRow: document.getElementById("self-player-row"),
  selfPlayerAvatar: document.getElementById("self-player-avatar"),
  extraPlayers: document.getElementById("extra-players"),
  roomCreateCharacter: document.getElementById("room-create-character-btn"),
  readyBtn: document.getElementById("ready-btn"),
  addAiBtn: document.getElementById("add-ai-btn"),
  startRoomBtn: document.getElementById("start-room-btn"),
  cancelRoomBtn: document.getElementById("cancel-room-btn"),
  pauseRoomBtn: document.getElementById("pause-room-btn"),
  resumeRoomBtn: document.getElementById("resume-room-btn"),
  endRoomBtn: document.getElementById("end-room-btn"),
  retainCharacterBtn: document.getElementById("retain-character-btn"),
  feedbackPanel: document.getElementById("feedback-panel"),
  feedbackRows: document.getElementById("feedback-rows"),
  feedbackStatus: document.getElementById("feedback-status"),
  feedbackComment: document.getElementById("feedback-comment"),
  feedbackSubmit: document.getElementById("feedback-submit"),
  pauseNotice: document.getElementById("pause-notice"),
  messages: document.getElementById("messages"),
  combatHud: document.getElementById("combat-hud"),
  composer: document.getElementById("composer"),
  composerNote: document.getElementById("composer-note"),
  endingChoices: document.getElementById("ending-choices"),
  branchPanel: document.getElementById("branch-panel"),
  actionSuggestions: document.getElementById("action-suggestions"),
  input: document.getElementById("action-input"),
  send: document.getElementById("send-btn"),
  questionBanner: document.getElementById("question-banner"),
  questionText: document.getElementById("question-text"),
  questionOptions: document.getElementById("question-options"),
  questionInput: document.getElementById("question-input"),
  questionSubmit: document.getElementById("question-submit"),
  character: document.getElementById("character"),
  roomAvatarImg: document.getElementById("room-avatar-img"),
  map: document.getElementById("map"),
  map3dToggle: document.getElementById("map-3d-toggle"),
  scene3d: document.getElementById("scene3d"),
  scene3dTitle: document.getElementById("scene3d-title"),
  scene3dViewport: document.getElementById("scene3d-viewport"),
  scene3dReset: document.getElementById("scene3d-reset"),
  license: document.getElementById("license"),
  playerName: document.getElementById("player-name"),
  rulesetHint: document.getElementById("ruleset-hint"),
  backLobby: document.getElementById("back-lobby-btn"),
  error: document.getElementById("error"),
  diceOverlay: document.getElementById("dice-overlay"),
  diceToken: document.getElementById("dice-token"),
  diceFace: document.getElementById("dice-face"),
  diceShadow: document.getElementById("dice-shadow"),
  diceCaption: document.getElementById("dice-caption"),
  sideCharacterView: document.getElementById("side-character-view"),
  sideBackpackView: document.getElementById("side-backpack-view"),
  backpackPublic: document.getElementById("backpack-public"),
  backpackPersonal: document.getElementById("backpack-personal"),
  backpackStatus: document.getElementById("backpack-status"),
  backpackScopeBtn: document.getElementById("backpack-scope-btn"),
  backpackPublicTitle: document.getElementById("backpack-public-title"),
  backpackPersonalTitle: document.getElementById("backpack-personal-title"),
  backpackCapacity: document.getElementById("backpack-capacity"),
  backpackSearch: document.getElementById("backpack-search"),
  backpackTrash: document.getElementById("backpack-trash"),
  sideNotebookView: document.getElementById("side-notebook-view"),
  notebookInput: document.getElementById("notebook-input"),
  notebookAdd: document.getElementById("notebook-add"),
  notebookAddSelection: document.getElementById("notebook-add-selection"),
  notebookClear: document.getElementById("notebook-clear"),
  notebookList: document.getElementById("notebook-list"),
  notebookStatus: document.getElementById("notebook-status"),
  toast: document.getElementById("toast"),
  // 抽屉
  friendsDrawer: document.getElementById("friends-drawer"),
  charactersDrawer: document.getElementById("characters-drawer"),
  warehouseBtn: document.getElementById("warehouse-btn"),
  warehouseDrawer: document.getElementById("warehouse-drawer"),
  warehouseSearch: document.getElementById("warehouse-search"),
  warehouseStatus: document.getElementById("warehouse-status"),
  warehouseList: document.getElementById("warehouse-list"),
  accountBackpackSearch: document.getElementById("account-backpack-search"),
  accountBackpackStatus: document.getElementById("account-backpack-status"),
  accountBackpackList: document.getElementById("account-backpack-list"),
  warehouseHistory: document.getElementById("warehouse-history"),
  transferMenu: document.getElementById("transfer-menu"),
  transferMenuAction: document.getElementById("transfer-menu-action"),
  zoneDetailModal: document.getElementById("zone-detail-modal"),
  zoneDetailTitle: document.getElementById("zone-detail-title"),
  zoneDetailBody: document.getElementById("zone-detail-body"),
  endingModal: document.getElementById("ending-modal"),
  endingEyebrow: document.getElementById("ending-eyebrow"),
  endingTitle: document.getElementById("ending-title"),
  endingSummary: document.getElementById("ending-summary"),
  endingEpilogue: document.getElementById("ending-epilogue"),
  endingClose: document.getElementById("ending-close"),
  charactersList: document.getElementById("characters-list"),
  characterDetailDrawer: document.getElementById("character-detail-drawer"),
  characterDetailName: document.getElementById("character-detail-name"),
  characterDetailBody: document.getElementById("character-detail-body"),
  characterFavoriteBtn: document.getElementById("character-favorite-btn"),
  characterDeleteBtn: document.getElementById("character-delete-btn"),
  memberCardDrawer: document.getElementById("member-card-drawer"),
  memberCardBody: document.getElementById("member-card-body"),
  createCharacterBtn: document.getElementById("create-character-btn"),
  importCharacterBtn: document.getElementById("import-character-btn"),
  importCharacterFile: document.getElementById("import-character-file"),
};

function showError(message) {
  el.error.hidden = false;
  el.error.textContent = message;
  setTimeout(() => (el.error.hidden = true), 5000);
}

function authToken() {
  try {
    return window.localStorage.getItem("trpg.auth.token") || "";
  } catch (error) {
    return "";
  }
}

async function request(url, options = {}) {
  const token = authToken();
  const mode = state.activeProfile?.slot;
  const headers = { ...(options.headers || {}) };
  if (token) headers.Authorization = `Bearer ${token}`;
  // 统一入口按 X-Mode 路由到对应游戏服务；直连模式服务时该头无害。
  if (mode && !url.startsWith("/api/v1/auth")) headers["X-Mode"] = mode;
  options = { ...options, headers };
  const response = await fetch(url, options);
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const error = new Error(
      data?.error?.message || `请求失败：${response.status}`
    );
    error.code = data?.error?.code || "";
    error.status = response.status;
    throw error;
  }
  return data;
}

// ==================== 模式选择 ====================

async function loadProfiles() {
  const body = await request("/api/v1/me");
  state.profiles = body.profiles || [];
  state.activeProfile = body.active_profile || null;
  state.user = body.user || null;
  el.playerName.textContent = body.user?.display_name || "测试玩家";
  updateLobbyModeLabel();
  showModeOverlay();
}

function maskEmail(email) {
  const [name, domain] = String(email || "").split("@");
  if (!domain) return email || "";
  return `${name.slice(0, 1)}${"*".repeat(Math.max(1, name.length - 1))}@${domain}`;
}

function renderModeAccount() {
  if (!el.modeAccount) return;
  if (!state.user) {
    el.modeAccount.hidden = true;
    return;
  }
  el.modeAccount.hidden = false;
  el.modeAccountName.textContent = state.user.display_name || "玩家";
  el.modeAccountEmail.textContent = state.user.email
    ? maskEmail(state.user.email)
    : state.user.public_id || "";
  if (state.user.avatar_url) {
    el.modeAccountAvatar.textContent = "";
    el.modeAccountAvatar.style.backgroundImage = `url("${state.user.avatar_url}")`;
  } else {
    el.modeAccountAvatar.style.backgroundImage = "";
    el.modeAccountAvatar.textContent = (state.user.display_name || "你").slice(0, 1);
  }
}

function modeEntries() {
  if (state.modeSummaries.length) {
    return state.modeSummaries.map((summary) => ({
      mode: summary.mode,
      profile:
        summary.profile ||
        state.profiles.find((item) => item.slot === summary.mode) ||
        null,
      available: summary.available !== false,
      characterCount: summary.character_count,
      lastAdventure: summary.last_adventure,
      error: summary.error,
    }));
  }
  return state.profiles.map((profile) => ({
    mode: profile.slot,
    profile,
    available: true,
    characterCount: null,
    lastAdventure: null,
    error: null,
  }));
}

function renderModeCards() {
  el.modeGrid.replaceChildren();
  const entries = modeEntries();
  if (!entries.length) {
    const empty = document.createElement("div");
    empty.className = "mode-loading";
    empty.textContent = "没有可用档案";
    el.modeGrid.appendChild(empty);
    return;
  }
  for (const entry of entries) {
    const mode = entry.mode;
    const meta =
      MODE_META[mode] || {
        title: mode,
        image: MODE_META.custom.image,
        alt: mode,
        description: "进入这条档案。",
        defaultTags: [],
      };
    const available = entry.available && Boolean(entry.profile);
    const card = document.createElement("button");
    card.type = "button";
    card.className = `mode-card${
      mode === state.activeProfile?.slot ? " active" : ""
    }${available ? "" : " unavailable"}`;
    card.disabled = !available;
    card.setAttribute(
      "aria-label",
      available
        ? `${meta.title}：${meta.description}`
        : `${meta.title}：服务维护中`
    );

    const image = document.createElement("img");
    image.src = meta.image;
    image.alt = meta.alt;
    image.loading = "lazy";

    const body = document.createElement("div");
    body.className = "mode-body";
    const title = document.createElement("h3");
    title.textContent = meta.title;
    const description = document.createElement("p");
    description.textContent = available
      ? entry.profile.display_name || meta.description
      : "服务维护中，暂时无法进入";
    const tags = document.createElement("div");
    tags.className = "chips mode-tags";
    for (const tag of meta.defaultTags || []) {
      const chip = document.createElement("span");
      chip.className = "chip";
      chip.textContent = tag;
      tags.appendChild(chip);
    }
    const stats = document.createElement("div");
    stats.className = "mode-stats";
    if (available) {
      const count = document.createElement("span");
      count.textContent = `角色 ${entry.characterCount ?? 0} 个`;
      const last = document.createElement("span");
      last.textContent = entry.lastAdventure?.title
        ? `最近：${entry.lastAdventure.title}`
        : "最近：暂无冒险";
      stats.append(count, last);
    } else {
      const reason = document.createElement("span");
      reason.textContent = "维护中";
      stats.appendChild(reason);
    }
    body.append(title, description, tags, stats);

    card.append(image, body);
    if (available) {
      card.addEventListener("click", () => selectMode(entry.profile));
    }
    el.modeGrid.appendChild(card);
  }
}

async function showModeOverlay() {
  el.modeOverlay.hidden = false;
  renderModeAccount();
  renderModeCards();
  try {
    const data = await request("/api/v1/portal/modes");
    state.modeSummaries = data.items || [];
  } catch (error) {
    // 直连单个模式服务时没有 portal 聚合接口，退回本模式档案。
    state.modeSummaries = [];
  }
  renderModeAccount();
  renderModeCards();
}

async function selectMode(profile) {
  try {
    state.activeProfile = await request("/api/v1/me/active-profile", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ profile_id: profile.id, mode: profile.slot }),
    });
    updateLobbyModeLabel();
    await showLobby();
  } catch (error) {
    showError(error.message);
  }
}

function updateLobbyModeLabel() {
  const slot = state.activeProfile?.slot;
  const meta = MODE_META[slot];
  el.lobbyModeLabel.textContent = meta
    ? `${meta.title} 大厅 · ${state.activeProfile.display_name}`
    : "大厅";
}

// ==================== 大厅 ====================

async function showLobby() {
  if (!state.activeProfile) {
    showModeOverlay();
    return;
  }
  disconnectWebSocket();
  resetRoomUi(false);
  if (state.polling) {
    clearInterval(state.polling);
    state.polling = null;
  }
  el.modeOverlay.hidden = true;
  el.gameView.hidden = true;
  el.lobbyView.hidden = false;
  el.input.disabled = true;
  el.send.disabled = true;
  state.roomFilter = "";
  state.roomTagExpanded = false;
  if (el.roomSearch) el.roomSearch.value = "";
  updateLobbyModeLabel();
  try {
    const data = await request(
      `/api/v1/me/lobby?profile_id=${state.activeProfile.id}`
    );
    state.lobbyData = data;
    renderLobby(data);
  } catch (error) {
    showError(error.message);
  }
}

function showGame() {
  el.modeOverlay.hidden = true;
  el.lobbyView.hidden = true;
  el.gameView.hidden = false;
}

function renderLobby(data) {
  const { profile, lobby } = data;
  const meta = MODE_META[lobby.mode] || MODE_META.custom;
  el.lobbyView.className = `view lobby-view lobby-${
    lobby.background || lobby.mode
  }`;
  el.lobbyBg.src = meta.image;
  el.lobbyBg.alt = meta.alt;
  el.lobbyTitle.textContent = lobby.title;
  el.lobbyEyebrow.textContent = `${profile.display_name} · ${lobby.ruleset.name}`;

  el.lobbyTags.replaceChildren();
  for (const tag of lobby.tags || []) {
    const chip = document.createElement("span");
    chip.className = "chip";
    chip.textContent = tag;
    el.lobbyTags.appendChild(chip);
  }

  el.matchStatus.textContent = `${lobby.ruleset.name} ${lobby.ruleset.version}`;
  el.lobbySide.hidden = !lobby.features.graveyard;
  el.lobbyView.classList.toggle("no-side", !lobby.features.graveyard);
  state.roomTagFilter = new Set();
  loadTagClicks();
  renderRoomTagFilter(lobby.tag_catalog);

  if (lobby.features.graveyard) {
    el.lobbyGraveyardCard.hidden = false;
    renderRoster(el.lobbyGraveyard, lobby.graveyard, null, "墓地");
  } else {
    el.lobbyGraveyardCard.hidden = true;
    el.lobbyGraveyard.replaceChildren();
  }
  renderRooms(lobby.rooms || []);
}

function tagClickStorageKey() {
  return `trpg.tagClicks.v1.${state.activeProfile?.id ?? "guest"}`;
}

function loadTagClicks() {
  try {
    const raw = window.localStorage.getItem(tagClickStorageKey());
    state.tagClicks = raw ? JSON.parse(raw) || {} : {};
  } catch (error) {
    state.tagClicks = {};
  }
}

function recordTagClick(tagId) {
  state.tagClicks[tagId] = Number(state.tagClicks[tagId] || 0) + 1;
  try {
    window.localStorage.setItem(
      tagClickStorageKey(),
      JSON.stringify(state.tagClicks)
    );
  } catch (error) {
    // 隐私模式下 localStorage 可能不可用；排序仍然在本次会话内生效。
  }
}

function renderRoomTagFilter(payload) {
  state.roomTagCatalog = payload || state.roomTagCatalog;
  const data = state.roomTagCatalog || {};
  const catalog = data.catalog || {};
  const tags = [
    ...(catalog.element || []),
    ...(catalog.style || []),
    ...(catalog.mechanic || []),
  ];
  // 点击越多的标签越靠前；同点击量保持目录原顺序。
  const ordered = tags
    .map((tag, index) => ({ tag, index }))
    .sort((a, b) => {
      const diff =
        Number(state.tagClicks[b.tag.id] || 0) -
        Number(state.tagClicks[a.tag.id] || 0);
      return diff || a.index - b.index;
    })
    .map((item) => item.tag);
  const collapsedLimit = 12;
  const visible = state.roomTagExpanded
    ? ordered
    : ordered.filter(
        (tag, index) =>
          index < collapsedLimit || state.roomTagFilter.has(tag.id)
      );
  const hiddenCount = ordered.length - visible.length;

  el.roomTagFilter.replaceChildren();
  for (const tag of visible) {
    const chip = document.createElement("button");
    chip.type = "button";
    chip.className = `chip tag-chip${
      state.roomTagFilter.has(tag.id) ? " selected" : ""
    }`;
    chip.textContent = tag.label;
    chip.title = `已点击 ${Number(state.tagClicks[tag.id] || 0)} 次`;
    chip.addEventListener("click", () => {
      const selecting = !state.roomTagFilter.has(tag.id);
      if (selecting) state.roomTagFilter.add(tag.id);
      else state.roomTagFilter.delete(tag.id);
      // 只有“选中”算一次兴趣点击；关闭筛选不计入排序。
      if (selecting) recordTagClick(tag.id);
      renderRoomTagFilter();
      renderRooms(state.lobbyData?.lobby?.rooms || []);
    });
    el.roomTagFilter.appendChild(chip);
  }
  el.roomTagFilter.classList.toggle("expanded", state.roomTagExpanded);
  el.roomTagToggle.hidden = ordered.length <= collapsedLimit;
  if (state.roomTagExpanded) {
    el.roomTagToggle.textContent = "收起标签 ▴";
  } else {
    el.roomTagToggle.textContent = hiddenCount
      ? `展开标签（${hiddenCount}）▾`
      : "展开标签 ▾";
  }
}

function renderRooms(rooms) {
  const query = state.roomFilter.trim().toLowerCase();
  const tagFilter = state.roomTagFilter;
  const filtered = rooms.filter((room) => {
    const matchesQuery =
      !query ||
      room.code.toLowerCase().includes(query) ||
      room.title.toLowerCase().includes(query);
    const roomTags = room.tags || [];
    const matchesTags = [...tagFilter].every((tag) => roomTags.includes(tag));
    return matchesQuery && matchesTags;
  });
  el.roomList.replaceChildren();
  if (!filtered.length) {
    const empty = document.createElement("p");
    empty.className = "muted";
    empty.textContent = query ? "没有匹配的房间。" : "还没有开放房间。";
    el.roomList.appendChild(empty);
    return;
  }
  for (const room of filtered) {
    const row = document.createElement("div");
    row.className = "room-item";

    const info = document.createElement("div");
    info.className = "room-info";
    const title = document.createElement("strong");
    title.textContent = `${room.title} · ${room.code}`;
    const meta = document.createElement("span");
    meta.className = "muted";
    const tags = (room.tags || []).join(" / ");
    const visibility = room.visibility === "private" ? "私人" : "公开";
    meta.textContent = `${room.status === "playing" ? "进行中" : "等待中"} · ${
      room.member_count
    }/${room.max_players} 人 · ${visibility} · ${room.host_name}${
      tags ? ` · ${tags}` : ""
    }`;
    info.append(title, meta);

    let action;
    // 房主与已加入的玩家都显示“进入”，刷新后不会误显示“加入”导致重复加入。
    if (room.mine || room.joined) {
      action = document.createElement("button");
      action.className = "ghost";
      action.textContent = room.status === "playing" ? "继续" : "进入";
      action.addEventListener("click", () => enterRoom(room.id));
    } else if (
      room.status === "lobby" &&
      room.member_count < room.max_players
    ) {
      action = document.createElement("button");
      action.className = "ghost";
      action.textContent = "加入";
      action.addEventListener("click", () => joinRoom(room.id));
    } else {
      action = document.createElement("span");
      action.className = "muted";
      action.textContent = room.status === "playing" ? "进行中" : "已满";
    }

    row.append(info, action);
    el.roomList.appendChild(row);
  }
}

async function enterRoom(roomId) {
  if (!state.activeProfile) {
    showToast("请先登录并选择档案");
    return;
  }
  try {
    const view = await request(
      `/api/v1/rooms/${roomId}?profile_id=${state.activeProfile.id}`
    );
    state.sessionId = roomId;
    state.session = view;
    resetRoomUi();
    showGame();
    render();
    loadBackpack();
    loadWaitingCharacters();
    connectWebSocket();
    startPolling();
  } catch (error) {
    showToast(error.message);
  }
}

async function joinRoom(roomId) {
  if (!state.activeProfile) {
    showToast("请先登录并选择档案");
    return;
  }
  try {
    const view = await request(`/api/v1/rooms/${roomId}/join`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        profile_id: state.activeProfile.id,
        // 不指定预制卡：服务端按房间所属模组选择该故事的预设角色。
      }),
    });
    state.sessionId = roomId;
    state.session = view;
    resetRoomUi();
    showGame();
    render();
    loadBackpack();
    loadWaitingCharacters();
    connectWebSocket();
    startPolling();
  } catch (error) {
    showToast(error.message);
  }
}

async function startRoom() {
  if (!state.sessionId) return;
  try {
    state.session = await request(
      `/api/v1/rooms/${state.sessionId}/start?profile_id=${state.activeProfile.id}`,
      { method: "POST" }
    );
    render();
    loadBackpack();
    connectWebSocket();
  } catch (error) {
    showError(error.message);
    showToast(error.message);
  }
}

function roomPresetTier() {
  const session = state.session;
  if (!session) return null;
  if (session.state?.story_source === "generated") return null;
  const moduleId = String(session.module?.id || "");
  const tier =
    session.module?.preset_tier ||
    (moduleId ? roomPreset(moduleId)?.preset_tier : "");
  if (tier === "full" || tier === "semi") return tier;
  if (!moduleId || moduleId.startsWith("generated_")) return null;
  return "semi";
}

function isFullPresetRoom() {
  return roomPresetTier() === "full";
}

function memberCharacterNames(excludeMemberId = null) {
  return new Set(
    (state.session?.members || [])
      .filter((member) => member.member_id !== excludeMemberId)
      .map((member) => member.character_name)
      .filter(Boolean)
  );
}

function firstAvailablePregen() {
  const usedNames = memberCharacterNames();
  return roomPregens().find((pregen) => !usedNames.has(pregen.name)) || null;
}

function currentWaitingMember() {
  return (
    (state.session?.members || []).find(
      (member) => member.member_id === state.session?.current_member_id
    ) || null
  );
}

function selectedWaitingMember() {
  const members = state.session?.members || [];
  return (
    members.find((member) => member.member_id === state.waitingSelectedMemberId) ||
    currentWaitingMember()
  );
}

function isCurrentHost() {
  const member = currentWaitingMember();
  return Boolean(member && (member.role === "host" || member.role === "gm"));
}

function characterPreviewForMember(member) {
  if (!member) return null;
  if (member.pending_character) {
    return {
      name: member.pending_character_label || "待确认角色",
      story: "请完善角色后再开始游戏。",
      avatar: PLUS_AVATAR,
    };
  }
  const name = member.character_name || "";
  if (!name) return null;
  const pregen = roomPregens().find((item) => item.name === name);
  if (pregen) {
    return {
      name: pregen.name,
      story: pregen.background || pregen.occupation || "预制角色卡",
      avatar: pregen.avatar || member.character_avatar || "",
    };
  }
  const character = (state.roomCharacters || []).find(
    (item) => item.name === name
  );
  return {
    name,
    story:
      (member.is_ai
        ? member.character_summary || member.character_occupation
        : character?.background || character?.occupation) ||
      (member.is_ai ? "AI 同伴" : "已有角色"),
    avatar: member.character_avatar || character?.avatar || "",
  };
}

function selectWaitingMember(memberId) {
  state.waitingSelectedMemberId = memberId;
  state.waitingPreview = null;
  render();
  loadWaitingCharacters();
}

async function loadWaitingCharacters() {
  if (!state.activeProfile || state.session?.status !== "lobby") return;
  try {
    const data = await request(
      `/api/v1/me/characters?profile_id=${state.activeProfile.id}` +
        `&room_id=${state.sessionId}`
    );
    state.roomCharacters = data.items || [];
  } catch (error) {
    state.roomCharacters = [];
  }
  const selected = selectedWaitingMember();
  const currentMember = currentWaitingMember();
  const isGmHostView = Boolean(
    state.session?.dm_mode &&
      currentMember &&
      (currentMember.role === "gm" || currentMember.is_gm)
  );
  const isSelf = Boolean(
    selected && currentMember && selected.member_id === currentMember.member_id
  );
  // AI 玩家角色由角色 Agent 管理，房主不能手动调整。
  const canEditAi = false;
  // 房主主持人（GM/KP）是独立角色层：不显示/不提供任何角色选择或创建入口。
  const canEdit = !isGmHostView && (isSelf || canEditAi);
  // 完全预设只允许本故事预设角色；半预设允许玩家自建/带入角色。
  const fullPresetRoom = isFullPresetRoom();
  const pregens = roomPregens();
  const selectedName = selected?.character_name || "";
  const usedNames = memberCharacterNames(selected?.member_id);
  let currentPregenId = "";
  el.waitingCharacterSelect.replaceChildren();

  if (!selected) {
    const option = document.createElement("option");
    option.textContent = "未选择角色";
    el.waitingCharacterSelect.appendChild(option);
  } else if (!canEdit) {
    // 其他真人玩家的角色只读；角色信息统一在底部卡片展示。
    const option = document.createElement("option");
    option.value = "readonly";
    option.textContent =
      selected.character_name ||
      selected.pending_character_label ||
      "未选择角色";
    option.selected = true;
    el.waitingCharacterSelect.appendChild(option);
  } else {
    if (isSelf && !fullPresetRoom) {
      const fresh = document.createElement("option");
      fresh.value = "new";
      fresh.textContent = "＋ 新角色";
      el.waitingCharacterSelect.appendChild(fresh);
    }
    for (const pregen of pregens) {
      const option = document.createElement("option");
      option.value = `pregen:${pregen.id}`;
      const taken = usedNames.has(pregen.name);
      option.disabled = taken;
      option.textContent = taken ? `${pregen.name}（已占用）` : pregen.name;
      if (pregen.name === selectedName) {
        option.selected = true;
        currentPregenId = pregen.id;
      }
      el.waitingCharacterSelect.appendChild(option);
    }
    if (isSelf && !fullPresetRoom) {
      for (const character of state.roomCharacters) {
        const option = document.createElement("option");
        option.value = `char-${character.id}`;
        option.textContent = `${character.name} · ${character.ruleset_id}`;
        el.waitingCharacterSelect.appendChild(option);
      }
    }
    // 下拉必须回显当前成员的角色，否则会默认停在第一个空闲角色上。
    if (currentPregenId) {
      el.waitingCharacterSelect.value = `pregen:${currentPregenId}`;
    } else if (selectedName && isSelf) {
      const currentCharacter = (state.roomCharacters || []).find(
        (character) => character.name === selectedName
      );
      if (currentCharacter) {
        el.waitingCharacterSelect.value = `char-${currentCharacter.id}`;
      }
    }
  }

  el.waitingCharacterSelect.hidden = !canEdit;
  el.roomCreateCharacter.hidden = !canEdit;
  el.waitingCharacterSelect.disabled = !canEdit;
  // 注入策略只对人类 KP 开放；普通玩家不展示且后端拒绝修改。
  const session = state.session || {};
  const currentProfileId = state.activeProfile?.id;
  const isHumanKp =
    Boolean(session.dm_mode) &&
    (isGmHostView ||
      (currentProfileId != null &&
        session.state?.host_profile_id === currentProfileId)) &&
    session.status === "lobby";
  if (el.waitingStoryInjectionWrap) {
    el.waitingStoryInjectionWrap.hidden = !isHumanKp;
  }
  if (el.waitingStoryInjection && isHumanKp) {
    const mode = session.state?.kp_story_injection || "default";
    el.waitingStoryInjection.value = [
      "default",
      "none",
      "story_agent",
      "kp",
    ].includes(mode)
      ? mode
      : "default";
  }
  if (el.waitingCharacterOwner) {
    const label = selected
      ? selected.is_ai
        ? `当前查看：AI 同伴${selected.seat_no ? ` ${selected.seat_no}` : ""}`
        : isSelf
          ? "当前查看：你自己"
          : `当前查看：${selected.display_name || "玩家"}`
      : "当前查看：未选择成员";
    el.waitingCharacterOwner.textContent = label;
  }
  updateWaitingCharacterActionLabel();
  updateWaitingCharacterPreview();
}

function updateWaitingCharacterActionLabel() {
  const selected = selectedWaitingMember();
  if (selected?.is_ai && isCurrentHost()) {
    el.roomCreateCharacter.textContent = "更换角色";
    return;
  }
  const value = el.waitingCharacterSelect.value;
  el.roomCreateCharacter.textContent =
    value === "new"
      ? "创建角色"
      : value.startsWith("pregen:")
        ? "使用预设角色"
        : "编辑角色";
}

function updateWaitingCharacterPreview() {
  const selected = selectedWaitingMember();
  const value = el.waitingCharacterSelect.value || "new";
  let preview = null;
  if (value === "new") {
    preview = {
      name: "新角色",
      story: "点击“创建角色”设计一个新角色。",
      avatar: "",
    };
  } else if (value.startsWith("pregen:")) {
    const pregenId = value.slice("pregen:".length);
    const pregen = roomPregens().find((item) => item.id === pregenId);
    if (pregen) {
      preview = {
        name: pregen.name,
        story: pregen.background || pregen.occupation || "预制角色卡",
        avatar: pregen.avatar || "",
      };
    }
  } else if (value.startsWith("char-")) {
    const characterId = Number(value.replace("char-", ""));
    const item = (state.roomCharacters || []).find(
      (character) => character.id === characterId
    );
    if (item) {
      preview = {
        name: item.name,
        story: item.background || item.occupation || "已有角色",
        avatar: item.avatar || "",
      };
    }
  }
  // 只读成员或当前没有可编辑下拉时，直接展示该成员实际角色。
  if (!preview) {
    preview = characterPreviewForMember(selected);
  }
  state.waitingPreview = preview;
  if (!preview) {
    el.waitingCharacterTitle.textContent = "未选择角色";
    el.waitingCharacterBg.textContent = "选择一名成员查看角色。";
    el.waitingCharacterAvatar.src = PLUS_AVATAR;
    return;
  }
  el.waitingCharacterTitle.textContent = preview.name;
  el.waitingCharacterBg.textContent = preview.story;
  el.waitingCharacterAvatar.src = preview.avatar || PLUS_AVATAR;
  const previewColor = selected?.character_theme_color || "";
  el.waitingCharacterAvatar.style.borderColor = previewColor || "";
  el.waitingCharacterAvatar.style.boxShadow = previewColor
    ? `0 0 0 2px ${previewColor}33`
    : "";
}

async function setRoomCharacter(character) {
  if (!state.sessionId || !state.activeProfile) return;
  try {
    state.session = await request(
      `/api/v1/rooms/${state.sessionId}/character`,
      {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          profile_id: state.activeProfile.id,
          character,
        }),
      }
    );
    state.lastSessionMutationAt = Date.now();
    state.waitingPreview = null;
    render();
    await loadWaitingCharacters();
  } catch (error) {
    showError(error.message);
    // 换卡失败时把底部下拉恢复为真实角色，避免预览和实际状态不一致。
    await loadWaitingCharacters();
  }
}

async function updateStoryInjection(mode) {
  if (!state.sessionId || !state.activeProfile || !mode) return;
  try {
    state.session = await request(
      `/api/v1/rooms/${state.sessionId}/story-injection`,
      {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          profile_id: state.activeProfile.id,
          story_injection: mode,
        }),
      }
    );
    state.waitingPreview = null;
    render();
    await loadWaitingCharacters();
  } catch (error) {
    showError(error.message);
    await loadWaitingCharacters();
  }
}

async function handleWaitingCharacterAction() {
  if (!state.activeProfile) return;
  const selected = selectedWaitingMember();
  const value = el.waitingCharacterSelect.value || "new";
  if (selected?.is_ai) return;
  // 其他真人玩家的角色只读；只有自己可以更换。
  const currentMember = currentWaitingMember();
  if (!selected || !currentMember || selected.member_id !== currentMember.member_id) {
    return;
  }
  if (value === "new") {
    openCharacterCreate(true);
    return;
  }
  if (value.startsWith("pregen:")) {
    // 预制卡是内容包模板，不可原地修改；这里直接作为本局角色使用。
    const pregenId = value.slice("pregen:".length);
    state.waitingPreview = null;
    await setRoomCharacter({ source: "pregen", id: pregenId });
    return;
  }
  const characterId = Number(value.replace("char-", ""));
  try {
    const detail = await request(
      `/api/v1/me/characters/${characterId}?profile_id=${state.activeProfile.id}`
    );
    await openCharacterCreate(true, characterId, detail.sheet);
  } catch (error) {
    showError(error.message);
  }
}

async function toggleReady() {
  if (!state.sessionId) return;
  const member = (state.session?.members || []).find(
    (item) => item.member_id === state.session?.current_member_id
  );
  try {
    state.session = await request(
      `/api/v1/rooms/${state.sessionId}/ready`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          profile_id: state.activeProfile.id,
          ready: !(member?.ready || false),
        }),
      }
    );
    render();
  } catch (error) {
    showError(error.message);
  }
}

async function roomControl(action) {
  if (!state.sessionId) return;
  try {
    state.session = await request(
      `/api/v1/rooms/${state.sessionId}/${action}?profile_id=${state.activeProfile.id}`,
      { method: "POST" }
    );
    if (action === "cancel") {
      state.sessionId = null;
      state.session = null;
      await showLobby();
      return;
    }
    render();
  } catch (error) {
    showError(error.message);
  }
}

function renderPresetPregens(preset) {
  const pregens = preset?.pregens || [];
  el.presetPregenSelect.replaceChildren();
  for (const pregen of pregens) {
    const option = document.createElement("option");
    option.value = pregen.id;
    option.textContent = `${pregen.name}${
      pregen.occupation ? ` · ${pregen.occupation}` : ""
    }`;
    el.presetPregenSelect.appendChild(option);
  }
  state.selectedPresetPregenId = pregens[0]?.id || null;
  if (!pregens.length) {
    const option = document.createElement("option");
    option.value = "";
    option.textContent = "该预设没有专用角色";
    option.disabled = true;
    el.presetPregenSelect.appendChild(option);
  }
  el.presetPregenSelect.onchange = () => {
    state.selectedPresetPregenId = el.presetPregenSelect.value || null;
  };
}

function applyPresetDuration(preset) {
  const minutes = Number(preset?.duration_min);
  if (!Number.isFinite(minutes) || minutes <= 0) return;
  const value = String(minutes);
  if (!Array.from(el.roomTimeTarget.options).some((item) => item.value === value)) {
    const option = document.createElement("option");
    option.value = value;
    option.textContent = `${minutes} 分钟`;
    el.roomTimeTarget.appendChild(option);
  }
  el.roomTimeTarget.value = value;
}

function roomPreset(moduleId) {
  const presets = state.lobbyData?.lobby?.official_presets || [];
  return presets.find((preset) => preset.id === moduleId) || null;
}

function roomPregens() {
  const session = state.session;
  const storySource = session?.state?.story_source;
  const moduleId = String(session?.module?.id || "");
  // 预设角色池只属于预设故事；生成式故事（含 generated_* 模组）没有预设池。
  if (storySource !== "preset" || !moduleId || moduleId.startsWith("generated_")) {
    return [];
  }
  const pool = session?.state?.preset_character_pool;
  return Array.isArray(pool) ? pool : [];
}

async function openCreateRoom() {
  const lobby = state.lobbyData?.lobby;
  if (!lobby) {
    showError("大厅还没有加载完成");
    return;
  }
  const masterLabel = gmLabel(
    modeFromRuleset(String(lobby.ruleset?.id || ""))
  );
  const aiOption = el.roomDmMode?.querySelector('option[value="ai"]');
  const hostOption = el.roomDmMode?.querySelector('option[value="host_dm"]');
  if (aiOption) aiOption.textContent = `AI ${masterLabel}`;
  if (hostOption) hostOption.textContent = `房主 ${masterLabel} + AI 辅助`;
  const presets = lobby.official_presets || [];
  state.selectedPresetId = presets[0]?.id || null;
  el.presetOptions.replaceChildren();
  for (const preset of presets) {
    const option = document.createElement("button");
    option.type = "button";
    option.className = `preset-option${
      preset.id === state.selectedPresetId ? " selected" : ""
    }`;
    const title = document.createElement("strong");
    title.textContent = preset.title;
    const meta = document.createElement("span");
    meta.className = "muted";
    const players = preset.players || {};
    const tierLabel = PRESET_TIER_LABELS[preset.preset_tier] || "";
    meta.textContent = [
      tierLabel,
      `${preset.duration_min} 分钟 · ${players.min || 1}-${
        players.max || 4
      } 人`,
    ]
      .filter(Boolean)
      .join(" · ");
    const premise = document.createElement("p");
    premise.className = "muted";
    premise.textContent = preset.premise || "";
    option.append(title, meta, premise);
    option.addEventListener("click", () => {
      state.selectedPresetId = preset.id;
      for (const child of el.presetOptions.children) {
        child.classList.toggle("selected", child === option);
      }
      // 房间标题不再自动填成预设名；留空时由服务端使用模组标题。
      renderPresetPregens(preset);
      applyPresetDuration(preset);
      applyPresetTierVisibility("preset", preset);
    });
    el.presetOptions.appendChild(option);
  }
  renderPresetPregens(presets[0] || null);
  el.roomStorySource.value = "generated";
  el.presetSection.hidden = true;
  el.roomTitleInput.value = "";
  el.roomAdventureInput.value = "";
  el.roomTimeTarget.value = "30";
  el.roomVisibility.value = "public";
  el.roomAllowLate.checked = false;
  el.roomAllowCustom.checked = true;
  el.roomDifficulty.value = "standard";
  el.roomDmMode.value = "ai";
  if (el.roomPlayMode) el.roomPlayMode.value = "roleplay";
  resetCreateTags();
  applyCreateTagVisibility(el.roomStorySource.value);
  applyPresetTierVisibility(el.roomStorySource.value, null);
  openDrawer(el.createRoomModal);
}

let createRulesLocked = false;

function applyPresetTierVisibility(source, preset) {
  const fullPreset = source === "preset" && preset?.preset_tier === "full";
  const dmMode = el.roomDmMode?.value === "host_dm";
  // 房主主持人 + AI 辅助：房主是独立主持人角色，不参与任何角色选择（含预设/创建）。
  const hideCharacterSelect = fullPreset || dmMode;
  if (el.presetPregenSelect) el.presetPregenSelect.hidden = hideCharacterSelect;
  if (el.presetPregenLabel) el.presetPregenLabel.hidden = hideCharacterSelect;
  if (el.roomRulesLabel) el.roomRulesLabel.hidden = fullPreset;
  if (el.roomRulesRow) el.roomRulesRow.hidden = fullPreset;
  if (fullPreset) {
    // 完全预设只开放可见性/难度/主持模式，房间规则固定关闭。
    el.roomAllowLate.checked = false;
    el.roomAllowCustom.checked = false;
  } else if (createRulesLocked) {
    // 从完全预设切回其他来源时恢复默认房间规则。
    el.roomAllowLate.checked = false;
    el.roomAllowCustom.checked = true;
  }
  createRulesLocked = fullPreset;
}

function resetCreateTags() {
  const lobby = state.lobbyData?.lobby;
  // 标签由用户主动选择，不再预选默认三项。
  state.createTags = new Set();
  renderTagCatalog(el.createTags, lobby?.tag_catalog, state.createTags);
}

function applyCreateTagVisibility(source) {
  const preset = source === "preset";
  if (el.createTagsSection) el.createTagsSection.hidden = preset;
  // 预设故事不提供玩法模式选择；非预设角色统一按调查员规则处理。
  if (el.roomPlayModeWrap) el.roomPlayModeWrap.hidden = preset;
  if (preset && el.roomPlayMode) el.roomPlayMode.value = "roleplay";
  // 预设故事不使用房间标题/冒险设想，直接隐藏对应输入。
  for (const [input, labelFor] of [
    [el.roomTitleInput, "room-title-input"],
    [el.roomAdventureInput, "room-adventure-input"],
    [el.roomTimeTarget, "room-time-target"],
  ]) {
    if (input) input.hidden = preset;
    const label = document.querySelector(`label[for="${labelFor}"]`);
    if (label) label.hidden = preset;
  }
  if (preset) {
    if (el.roomTitleInput) el.roomTitleInput.value = "";
    if (el.roomAdventureInput) el.roomAdventureInput.value = "";
  }
  if (preset) {
    // 预设是静态内容包，不复用用户手选标签。
    state.createTags = new Set();
    renderTagCatalog(
      el.createTags,
      state.lobbyData?.lobby?.tag_catalog,
      state.createTags
    );
  } else if (!state.createTags.size) {
    resetCreateTags();
  }
  if (!preset && el.roomTimeTarget) {
    el.roomTimeTarget.value = "30";
  }
}

function renderTagCatalog(container, payload, selectedSet) {
  container.replaceChildren();
  const catalog = payload?.catalog || {};
  const categories = payload?.categories || [
    { id: "element", label: "元素" },
    { id: "style", label: "风格" },
    { id: "mechanic", label: "机制" },
  ];
  for (const category of categories) {
    const group = document.createElement("div");
    group.className = "tag-group";
    const title = document.createElement("h5");
    title.textContent = category.label;
    const chips = document.createElement("div");
    chips.className = "chips";
    for (const tag of catalog[category.id] || []) {
      const chip = document.createElement("button");
      chip.type = "button";
      chip.className = `chip tag-chip${
        selectedSet.has(tag.id) ? " selected" : ""
      }`;
      chip.textContent = tag.label;
      chip.addEventListener("click", () => {
        if (selectedSet.has(tag.id)) selectedSet.delete(tag.id);
        else selectedSet.add(tag.id);
        chip.classList.toggle("selected", selectedSet.has(tag.id));
      });
      chips.appendChild(chip);
    }
    group.append(title, chips);
    container.appendChild(group);
  }
}

function renderTagChips(container, tags, selectedSet) {
  container.replaceChildren();
  for (const tag of tags) {
    const chip = document.createElement("button");
    chip.type = "button";
    chip.className = `chip tag-chip${
      selectedSet.has(tag) ? " selected" : ""
    }`;
    chip.textContent = tag;
    chip.addEventListener("click", () => {
      if (selectedSet.has(tag)) selectedSet.delete(tag);
      else selectedSet.add(tag);
      chip.classList.toggle("selected", selectedSet.has(tag));
    });
    container.appendChild(chip);
  }
}

function openMatchModal() {
  const lobby = state.lobbyData?.lobby;
  if (!lobby) {
    showError("大厅还没有加载完成");
    return;
  }
  state.matchTags = new Set();
  renderTagCatalog(el.matchTags, lobby.tag_catalog, state.matchTags);
  openDrawer(el.matchModal);
}

async function startMatch() {
  if (!state.activeProfile) return;
  const tags = Array.from(state.matchTags);
  closeDrawer(el.matchModal);
  try {
    const result = await request("/api/v1/me/lobby/match", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        profile_id: state.activeProfile.id,
        tags,
      }),
    });
    await enterRoom(result.room_id);
  } catch (error) {
    showError(error.message);
  }
}

async function createRoomFromModal() {
  const lobby = state.lobbyData?.lobby;
  if (!lobby) return;
  const source = el.roomStorySource.value;
  const presets = lobby.official_presets || [];
  const preset =
    presets.find((item) => item.id === state.selectedPresetId) || presets[0];
  if (source === "preset" && !preset) {
    showToast("没有可用的官方预设");
    return;
  }
  const tags = source === "preset" ? [] : Array.from(state.createTags);
  if (source === "generated" && tags.length === 0) {
    showToast("按标签生成时，请至少选择一个故事标签");
    return;
  }
  const pack = lobby.content_pack || {};
  const dmMode = el.roomDmMode.value === "host_dm";
  const fullPreset = source === "preset" && preset?.preset_tier === "full";
  // GM 不需要自己的角色：GM 模式不注入任何预制卡/角色信息。
  // 完全预设在创建阶段不选角色，由服务端默认本故事首个预设角色，等待区再换角。
  let character;
  if (!dmMode && !fullPreset && source === "preset") {
    const pregenId =
      state.selectedPresetPregenId || preset?.pregens?.[0]?.id;
    character = pregenId ? { source: "pregen", id: pregenId } : undefined;
  }
  const options = {
    ruleset_id: lobby.ruleset.id,
    ruleset_version: lobby.ruleset.version,
    content_pack_id: preset?.content_pack_id || pack.id,
    content_pack_version: preset?.content_pack_version || pack.version,
    module_id: source === "preset" ? preset.id : undefined,
    story_source: source,
    play_mode:
      source === "preset"
        ? "roleplay"
        : el.roomPlayMode?.value || "roleplay",
    difficulty: el.roomDifficulty.value,
    dm_mode: dmMode,
    title: el.roomTitleInput.value.trim() || undefined,
    adventure: el.roomAdventureInput.value.trim() || undefined,
    character,
    tags,
    time_target_min:
      source === "preset"
        ? Number(preset?.duration_min || el.roomTimeTarget.value)
        : Number(el.roomTimeTarget.value),
    visibility: el.roomVisibility.value,
    allow_late_join: fullPreset ? false : el.roomAllowLate.checked,
    allow_custom_character: fullPreset ? false : el.roomAllowCustom.checked,
  };
  closeDrawer(el.createRoomModal);
  await startGame(options);
}

function renderRoster(target, items, pregen, emptyLabel) {
  target.replaceChildren();
  if (!items || !items.length) {
    const empty = document.createElement("p");
    empty.className = "muted";
    if (emptyLabel === "墓地") {
      empty.textContent = "还没有角色进入墓地。";
    } else if (pregen) {
      empty.textContent = `角色库为空；开局将使用预制卡：${pregen.name}。`;
    } else {
      empty.textContent = "角色库为空。";
    }
    target.appendChild(empty);
    return;
  }
  for (const item of items) {
    const row = document.createElement("div");
    row.className = "roster-row";
    const name = document.createElement("strong");
    name.textContent = item.name;
    const info = document.createElement("span");
    info.className = "muted";
    info.textContent = `${item.ruleset_id || ""} ${
      item.ruleset_version || ""
    } · ${item.status || ""}`.trim();
    row.append(name, info);
    target.appendChild(row);
  }
}

// ==================== 对局 ====================

function setWaitingCursor(active) {
  document.body.classList.toggle("cursor-waiting", Boolean(active));
}

function showRoomCreatingOverlay() {
  if (!el.roomCreatingOverlay) return;
  el.roomCreatingOverlay.hidden = false;
  document.body.classList.add("room-creating-active");
}

function hideRoomCreatingOverlay() {
  if (el.roomCreatingOverlay) el.roomCreatingOverlay.hidden = true;
  document.body.classList.remove("room-creating-active");
}

async function startGame(options = null) {
  if (!state.activeProfile) {
    showModeOverlay();
    return;
  }
  if (state.creatingRoom) return;
  state.creatingRoom = true;
  const slot = state.activeProfile.slot || "custom";
  const config = options || ROOM_CONFIG[slot] || ROOM_CONFIG.custom;
  showRoomCreatingOverlay();
  // 先让虚化房间页与转圈提示完成一次绘制，再发起故事生成请求。
  await new Promise((resolve) => requestAnimationFrame(() => resolve()));
  try {
    const created = await request("/api/v1/rooms", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        profile_id: state.activeProfile.id,
        ...config,
      }),
    });
    state.sessionId = created.session_id;
    state.session = created;
    resetRoomUi();
    showGame();
    render();
    hideRoomCreatingOverlay();
    state.creatingRoom = false;
    loadWaitingCharacters();
    connectWebSocket();
    startPolling();
    const skipStoryPrep = Boolean(
      created.state?.story_prep_skipped || config.story_source === "preset"
    );
    if (config.dm_mode && !skipStoryPrep) openStoryPrep();
  } catch (error) {
    state.creatingRoom = false;
    hideRoomCreatingOverlay();
    showError(error.message);
  }
}

async function openStoryPrep() {
  const masterLabel = gmLabel(
    modeFromRuleset(String(state.session?.ruleset?.id || ""))
  );
  const title = document.getElementById("story-prep-title");
  if (title) title.textContent = `故事筹备 · ${masterLabel} 与故事生成 Agent`;
  state.storyPrepMessages = [];
  state.storyPrepBrief = null;
  renderStoryPrepMessages();
  renderPrepCharactersArea();
  openDrawer(el.storyPrepDrawer);
  await sendStoryPrep("");
}

// ==================== Agent 输出消息反馈（赞/踩） ====================

function agentFeedbackKey(agentType, messageId) {
  const roomKey = state.sessionId ? String(state.sessionId) : "global";
  return `${roomKey}:${agentType}:${messageId}`;
}

function feedbackIconSvg(kind) {
  const wrap = document.createElement("span");
  wrap.className = "agent-feedback-icon";
  wrap.innerHTML =
    kind === "up"
      ? '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7 10v11H4V10h3zm2 11h7.5c.8 0 1.5-.5 1.8-1.2l2.2-5.2c.4-1-.3-2.1-1.4-2.1H15l.7-3.5A2 2 0 0 0 13.8 6L9 10.5V21z"/></svg>'
      : '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M17 14V3h3v11h-3zm-2-11H7.5c-.8 0-1.5.5-1.8 1.2L3.5 9.4C3.1 10.4 3.8 11.5 4.9 11.5H9l-.7 3.5A2 2 0 0 0 10.2 18L15 13.5V3z"/></svg>';
  return wrap;
}

async function loadAgentFeedbackReasons() {
  if (Array.isArray(state.agentFeedbackReasons)) return state.agentFeedbackReasons;
  try {
    const data = await request("/api/v1/feedback/agent-message/reasons");
    state.agentFeedbackReasons = Array.isArray(data?.items) ? data.items : [];
  } catch (error) {
    state.agentFeedbackReasons = [];
  }
  return state.agentFeedbackReasons;
}

function agentFeedbackEntry(key) {
  const raw = state.agentMessageFeedback[key];
  if (!raw) return { rating: "", reason_tags: [], note: "" };
  if (typeof raw === "string") return { rating: raw, reason_tags: [], note: "" };
  return {
    rating: raw.rating || "",
    reason_tags: Array.isArray(raw.reason_tags) ? [...raw.reason_tags] : [],
    note: raw.note || "",
  };
}

async function submitAgentMessageFeedback(
  agentType,
  messageId,
  rating,
  options = {}
) {
  if (!state.activeProfile) {
    showToast("请先登录并选择档案");
    return false;
  }
  const basePayload = {
    profile_id: state.activeProfile.id,
    agent_type: agentType,
    message_id: String(messageId),
    rating,
    comment: String(options.note || ""),
    reason_tags: Array.isArray(options.reasonTags) ? options.reasonTags : [],
  };
  const trySend = async (roomId) =>
    request("/api/v1/feedback/agent-message", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...basePayload, room_id: roomId }),
    });
  try {
    try {
      await trySend(state.sessionId ? Number(state.sessionId) : null);
    } catch (error) {
      // 角色创建等非房间上下文可能没有房间成员身份；退回全局反馈。
      if (state.sessionId && [403, 404, 409].includes(Number(error?.status))) {
        await trySend(null);
      } else {
        throw error;
      }
    }
    const hasDetail =
      basePayload.reason_tags.length > 0 || basePayload.comment.trim();
    showToast(
      rating === "up"
        ? hasDetail
          ? "感谢反馈：已记录有帮助的原因"
          : "感谢反馈：这条回复有帮助"
        : hasDetail
          ? "感谢反馈：已记录需要改进的原因"
          : "感谢反馈：已记录需要改进"
    );
    return true;
  } catch (error) {
    showToast(error?.message || "反馈提交失败");
    return false;
  }
}

function closeAgentFeedbackPanel(bubble) {
  if (!bubble) return;
  bubble.querySelectorAll(".agent-feedback-panel").forEach((node) => node.remove());
}

async function openAgentFeedbackPanel(bubble, { agentType, messageId, rating, key }) {
  closeAgentFeedbackPanel(bubble);
  const entry = agentFeedbackEntry(key);
  const panel = document.createElement("div");
  panel.className = "agent-feedback-panel";
  panel.setAttribute("role", "dialog");
  panel.setAttribute("aria-label", "补充反馈原因");
  panel.addEventListener("click", (event) => event.stopPropagation());

  const head = document.createElement("div");
  head.className = "agent-feedback-panel-head";
  const title = document.createElement("span");
  title.textContent = rating === "up" ? "为什么有帮助？" : "哪里需要改进？";
  const close = document.createElement("button");
  close.type = "button";
  close.className = "agent-feedback-panel-close";
  close.setAttribute("aria-label", "关闭反馈面板");
  close.textContent = "×";
  close.addEventListener("click", (event) => {
    event.stopPropagation();
    closeAgentFeedbackPanel(bubble);
  });
  head.append(title, close);

  const tagsWrap = document.createElement("div");
  tagsWrap.className = "agent-feedback-tags";
  const selected = new Set(entry.reason_tags || []);
  const note = document.createElement("input");
  note.type = "text";
  note.className = "agent-feedback-note";
  note.maxLength = 200;
  note.placeholder = "一句话备注（可选）";
  note.value = entry.note || "";
  note.addEventListener("click", (event) => event.stopPropagation());

  const actions = document.createElement("div");
  actions.className = "agent-feedback-panel-actions";
  const save = document.createElement("button");
  save.type = "button";
  save.className = "agent-feedback-save";
  save.textContent = "保存原因";
  save.addEventListener("click", async (event) => {
    event.stopPropagation();
    save.disabled = true;
    const ok = await submitAgentMessageFeedback(agentType, messageId, rating, {
      reasonTags: [...selected],
      note: note.value.trim(),
    });
    save.disabled = false;
    if (!ok) return;
    state.agentMessageFeedback[key] = {
      rating,
      reason_tags: [...selected],
      note: note.value.trim(),
    };
    closeAgentFeedbackPanel(bubble);
  });
  actions.appendChild(save);

  panel.append(head, tagsWrap, note, actions);

  // 先挂载再异步取标签，避免加载期间遮住气泡点击。
  bubble.appendChild(panel);
  const reasons = await loadAgentFeedbackReasons();
  if (!panel.isConnected) return;
  const applicable = reasons.filter(
    (item) => Array.isArray(item.ratings) && item.ratings.includes(rating)
  );
  for (const reason of applicable) {
    const chip = document.createElement("button");
    chip.type = "button";
    chip.className = "agent-feedback-tag";
    chip.dataset.reason = reason.code;
    chip.textContent = reason.label;
    chip.setAttribute("aria-pressed", selected.has(reason.code) ? "true" : "false");
    chip.classList.toggle("active", selected.has(reason.code));
    chip.addEventListener("click", (event) => {
      event.stopPropagation();
      if (selected.has(reason.code)) selected.delete(reason.code);
      else selected.add(reason.code);
      const active = selected.has(reason.code);
      chip.classList.toggle("active", active);
      chip.setAttribute("aria-pressed", active ? "true" : "false");
    });
    tagsWrap.appendChild(chip);
  }
}

function appendAgentFeedbackControl(bubble, { agentType, messageId }) {
  if (!bubble || !agentType) return;
  const key = agentFeedbackKey(agentType, messageId);
  const current = agentFeedbackEntry(key).rating;
  bubble.classList.add("has-agent-feedback");
  const toolbar = document.createElement("div");
  toolbar.className = "agent-feedback";
  if (current) toolbar.classList.add("has-active");
  toolbar.setAttribute("role", "group");
  toolbar.setAttribute("aria-label", "这条回复有帮助吗？");
  toolbar.addEventListener("click", (event) => event.stopPropagation());
  const syncButtons = (rating) => {
    toolbar.classList.toggle("has-active", Boolean(rating));
    toolbar.querySelectorAll(".agent-feedback-btn").forEach((item) => {
      const active = item.classList.contains(rating);
      item.classList.toggle("active", active);
      item.setAttribute("aria-pressed", active ? "true" : "false");
    });
  };
  const makeButton = (rating, label) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = `agent-feedback-btn ${rating}`;
    if (current === rating) button.classList.add("active");
    button.title = label;
    button.setAttribute("aria-label", label);
    button.setAttribute("aria-pressed", current === rating ? "true" : "false");
    button.appendChild(feedbackIconSvg(rating));
    button.addEventListener("click", async (event) => {
      event.stopPropagation();
      const prev = agentFeedbackEntry(key);
      const same = prev.rating === rating;
      const next = {
        rating,
        reason_tags: same ? prev.reason_tags : [],
        note: same ? prev.note : "",
      };
      state.agentMessageFeedback[key] = next;
      syncButtons(rating);
      const ok = await submitAgentMessageFeedback(agentType, messageId, rating, {
        reasonTags: next.reason_tags,
        note: next.note,
      });
      if (!ok) {
        state.agentMessageFeedback[key] = prev;
        syncButtons(prev.rating);
        closeAgentFeedbackPanel(bubble);
        return;
      }
      await openAgentFeedbackPanel(bubble, { agentType, messageId, rating, key });
    });
    return button;
  };
  toolbar.appendChild(makeButton("up", "有帮助"));
  toolbar.appendChild(makeButton("down", "没帮助 / 需要改进"));
  bubble.appendChild(toolbar);
}

function agentFeedbackTypeForMessage(message, session) {
  if (!message) return "";
  if (["narration", "gm", "hint"].includes(message.kind)) return "host_agent";
  if (message.kind === "chat") {
    if (message.payload?.from === "ai_kp") return "host_agent";
    const aiNames = new Set(
      (session?.members || [])
        .filter((member) => member.is_ai)
        .map((member) => member.display_name)
        .filter(Boolean)
    );
    if (aiNames.has(message.role)) return "ai_player_agent";
  }
  return "";
}

function renderStoryPrepMessages() {
  el.storyPrepMessages.replaceChildren();
  const masterLabel = gmLabel(
    modeFromRuleset(String(state.session?.ruleset?.id || ""))
  );
  state.storyPrepMessages.forEach((message, index) => {
    const bubble = document.createElement("div");
    bubble.className = `agent-msg ${message.role}`;
    const who = document.createElement("span");
    who.className = "who";
    who.textContent = message.role === "user" ? masterLabel : "故事生成 Agent";
    bubble.append(who, document.createTextNode(message.content));
    if (message.role === "assistant") {
      appendAgentFeedbackControl(bubble, {
        agentType: "story_agent",
        messageId: message.feedbackId || `story-prep-${index}`,
      });
    }
    el.storyPrepMessages.appendChild(bubble);
  });
  el.storyPrepMessages.scrollTop = el.storyPrepMessages.scrollHeight;
}

async function sendStoryPrep(text) {
  if (!state.sessionId || !state.activeProfile) return;
  if (text.trim()) {
    state.storyPrepMessages.push({ role: "user", content: text.trim() });
    renderStoryPrepMessages();
  }
  try {
    const data = await request(
      `/api/v1/rooms/${state.sessionId}/story-chat`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          profile_id: state.activeProfile.id,
          messages: state.storyPrepMessages,
        }),
      }
    );
    state.storyPrepBrief = data.brief;
    state.storyPrepMessages.push({
      role: "assistant",
      content: data.reply,
    });
    renderStoryPrepMessages();
  } catch (error) {
    showError(error.message);
  }
}

async function confirmStoryPrep() {
  if (!state.sessionId || !state.activeProfile) return;
  try {
    state.session = await request(
      `/api/v1/rooms/${state.sessionId}/publish`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          profile_id: state.activeProfile.id,
          brief: state.storyPrepBrief,
        }),
      }
    );
    closeDrawer(el.storyPrepDrawer);
    render();
  } catch (error) {
    showError(error.message);
  }
}

function renderGmAssist() {
  el.gmAssistMessages.replaceChildren();
  const masterLabel = gmLabel(
    modeFromRuleset(String(state.session?.ruleset?.id || ""))
  );
  state.gmAssistMessages.forEach((message, index) => {
    const bubble = document.createElement("div");
    bubble.className = `agent-msg ${message.role}`;
    const who = document.createElement("span");
    who.className = "who";
    who.textContent = message.role === "user" ? masterLabel : `${masterLabel} 助手`;
    bubble.append(who, document.createTextNode(message.content));
    if (message.role === "assistant") {
      const send = document.createElement("button");
      send.type = "button";
      send.className = "ghost tiny";
      send.textContent = "发送此条消息";
      send.addEventListener("click", () =>
        sendGmAssistToTable(message.content, message.eventSeq)
      );
      bubble.appendChild(send);
      appendAgentFeedbackControl(bubble, {
        agentType: "kp_agent",
        messageId: message.feedbackId || `gm-assist-${message.eventSeq || index}`,
      });
    }
    el.gmAssistMessages.appendChild(bubble);
  });
  el.gmAssistMessages.scrollTop = el.gmAssistMessages.scrollHeight;
}

function ensureGmAssistReady() {
  // GM 辅助常驻右侧面板；首次进入对局时给一条说明，不重复渲染轮询结果。
  if (!state.gmAssistMessages.length) {
    state.gmAssistMessages.push({
      role: "assistant",
      content: "我可以帮你梳理当前节点、后续节点、NPC 动机和暗线。",
    });
  }
  if (state.gmAssistSessionId !== state.sessionId) {
    state.gmAssistSessionId = state.sessionId;
    renderGmAssist();
  }
}

function renderGmApprovals() {
  if (!el.gmApprovalList) return;
  const items = Array.isArray(state.gmApprovals) ? state.gmApprovals : [];
  el.gmApprovalList.hidden = items.length === 0;
  el.gmApprovalList.replaceChildren();
  if (!items.length) return;
  const title = document.createElement("strong");
  title.textContent = "待审批行动";
  el.gmApprovalList.appendChild(title);
  for (const approval of items) {
    const row = document.createElement("div");
    row.className = "gm-approval-item";
    const meta = document.createElement("span");
    meta.className = "muted";
    meta.textContent = "玩家提交的行动（可改写后批准）";
    const input = document.createElement("textarea");
    input.className = "modal-input";
    input.rows = 2;
    input.value = approval.text || "";
    const actions = document.createElement("div");
    actions.className = "gm-approval-actions";
    const approve = document.createElement("button");
    approve.type = "button";
    approve.className = "primary tiny";
    approve.textContent = "批准并执行";
    approve.addEventListener("click", () =>
      approveGmApproval(approval.id, input.value)
    );
    const reject = document.createElement("button");
    reject.type = "button";
    reject.className = "ghost tiny";
    reject.textContent = "驳回";
    reject.addEventListener("click", () => rejectGmApproval(approval.id));
    actions.append(approve, reject);
    row.append(meta, input, actions);
    el.gmApprovalList.appendChild(row);
  }
}

async function loadGmApprovals() {
  if (!state.sessionId || !state.activeProfile || state.gmApprovalLoading) return;
  const session = state.session;
  if (!session?.dm_mode) return;
  const current = (session.members || []).find(
    (member) => member.member_id === session.current_member_id
  );
  if (!current || !["host", "gm"].includes(current.role)) return;
  state.gmApprovalLoading = true;
  try {
    const data = await request(
      `/api/v1/rooms/${state.sessionId}/gm-approvals?profile_id=${state.activeProfile.id}`
    );
    state.gmApprovals = data.items || [];
  } catch {
    state.gmApprovals = [];
  } finally {
    state.gmApprovalLoading = false;
  }
  renderGmApprovals();
}

async function approveGmApproval(approvalId, text) {
  if (!state.sessionId || !state.activeProfile) return;
  try {
    state.session = await request(
      `/api/v1/rooms/${state.sessionId}/gm-approvals/${approvalId}/approve`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          profile_id: state.activeProfile.id,
          text,
        }),
      }
    );
    state.gmApprovals = [];
    render();
    renderGmApprovals();
    loadGmApprovals();
  } catch (error) {
    showError(error.message);
  }
}

async function rejectGmApproval(approvalId) {
  if (!state.sessionId || !state.activeProfile) return;
  try {
    state.session = await request(
      `/api/v1/rooms/${state.sessionId}/gm-approvals/${approvalId}/reject`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          profile_id: state.activeProfile.id,
          reason: "主持人驳回",
        }),
      }
    );
    state.gmApprovals = [];
    render();
    renderGmApprovals();
    loadGmApprovals();
  } catch (error) {
    showError(error.message);
  }
}

async function sendGmAssist(text) {
  if (!state.sessionId || !state.activeProfile) return;
  if (text.trim()) {
    state.gmAssistMessages.push({ role: "user", content: text.trim() });
    renderGmAssist();
  }
  try {
    const data = await request(
      `/api/v1/rooms/${state.sessionId}/gm-assist`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          profile_id: state.activeProfile.id,
          messages: state.gmAssistMessages,
        }),
      }
    );
    state.gmAssistMessages.push({
      role: "assistant",
      content: data.reply,
      eventSeq: data.event_seq,
    });
    renderGmAssist();
  } catch (error) {
    showError(error.message);
  }
}

async function sendGmAssistToTable(text, assistSeq = null) {
  if (!state.sessionId || !state.activeProfile) return;
  try {
    state.session = await request(
      `/api/v1/rooms/${state.sessionId}/gm-assist/send`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          profile_id: state.activeProfile.id,
          text,
          assist_seq: assistSeq === undefined ? null : assistSeq,
        }),
      }
    );
    render();
  } catch (error) {
    showError(error.message);
  }
}

function startPolling() {
  if (state.polling) clearInterval(state.polling);
  state.polling = setInterval(refresh, 2500);
}

async function refresh() {
  if (!state.sessionId) return;
  if (state.session?.ended) {
    renderBackpack([], null);
    return;
  }
  const startedAt = Date.now();
  try {
    const view = await request(
      `/api/v1/rooms/${state.sessionId}?profile_id=${state.activeProfile.id}`
    );
    // 角色/成员写操作完成后，忽略更早发起的轮询响应，避免旧快照把新角色覆盖回去。
    if (startedAt < state.lastSessionMutationAt) return;
    state.session = view;
    render();
    await loadBackpack();
    await loadSplitScenes();
  } catch (error) {
    showError(error.message);
  }
}




async function openRoomSettings() {
  if (!state.sessionId || !state.activeProfile) return;
  try {
    const data = await request(
      `/api/v1/rooms/${state.sessionId}/settings?profile_id=${state.activeProfile.id}`
    );
    if (el.settingAiAutoProposal) {
      el.settingAiAutoProposal.checked = data.ai_auto_proposal !== false;
    }
    if (el.settingStoryChain) {
      el.settingStoryChain.checked = data.story_chain_enabled === true;
      const canEnable = data.story_chain_can_enable !== false;
      el.settingStoryChain.disabled = !canEnable;
      el.settingStoryChain.title = canEnable
        ? ""
        : data.story_chain_disabled_reason || "当前玩法模式不启用持久新链/新结局";
    }
    if (el.settingStoryChainNote) {
      el.settingStoryChainNote.textContent = data.story_chain_disabled_reason || "";
    }
    if (el.settingTemporaryBranch) {
      el.settingTemporaryBranch.checked = data.temporary_branch_enabled !== false;
      el.settingTemporaryBranch.disabled = !Boolean(data.temporary_branch_allowed);
      el.settingTemporaryBranch.title = data.temporary_branch_disabled_reason || "";
    }
    if (el.settingTemporaryBranchNote) {
      el.settingTemporaryBranchNote.textContent =
        data.temporary_branch_disabled_reason || "";
    }
    openDrawer(el.roomSettingsModal);
  } catch (error) {
    showError(error.message || "读取房间设置失败");
  }
}

async function saveRoomSettings() {
  if (!state.sessionId || !state.activeProfile) return;
  try {
    await request(`/api/v1/rooms/${state.sessionId}/settings`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        profile_id: state.activeProfile.id,
        ai_auto_proposal: Boolean(el.settingAiAutoProposal?.checked),
        story_chain_enabled: Boolean(el.settingStoryChain?.checked),
        temporary_branch_enabled: Boolean(el.settingTemporaryBranch?.checked),
      }),
    });
  } catch (error) {
    showError(error.message || "保存房间设置失败");
  }
}

async function loadSplitScenes() {
  if (!state.sessionId || !state.activeProfile) return;
  if (state.session?.status !== "playing") {
    state.splitScenes = [];
    renderSplitScenes();
    return;
  }
  try {
    state.splitScenes = await request(
      `/api/v1/rooms/${state.sessionId}/scenes?profile_id=${state.activeProfile.id}`
    );
  } catch {
    state.splitScenes = [];
  }
  renderSplitScenes();
}

function renderSplitScenes() {
  if (!el.splitScenesView || !el.splitScenesList) return;
  const scenes = state.splitScenes || [];
  el.splitScenesView.hidden = !scenes.length;
  if (el.splitScenesStatus) {
    el.splitScenesStatus.textContent = scenes.length ? `${scenes.length} 组` : "";
  }
  el.splitScenesList.replaceChildren();
  for (const scene of scenes) {
    const row = document.createElement("div");
    row.className = "split-scene-row";
    const who = (scene.participants || [])
      .map((member) => member.name)
      .join("、");
    const label = document.createElement("div");
    label.className = "split-scene-label";
    label.textContent = `${scene.scene_name || "分头"} · ${who || "无人"}${
      scene.node_title ? ` · ${scene.node_title}` : ""
    }`;
    row.appendChild(label);
    if (!scene.joined) {
      const join = document.createElement("button");
      join.type = "button";
      join.className = "ghost tiny";
      join.textContent = "加入";
      join.addEventListener("click", () => joinSplitScene(scene.scene_id));
      row.appendChild(join);
    } else {
      const badge = document.createElement("span");
      badge.className = "muted";
      badge.textContent = "进行中";
      row.appendChild(badge);
    }
    el.splitScenesList.appendChild(row);
  }
}

async function joinSplitScene(sceneId) {
  if (!state.sessionId || !state.activeProfile || !sceneId) return;
  try {
    state.session = await request(
      `/api/v1/rooms/${state.sessionId}/scenes/${encodeURIComponent(sceneId)}/join?profile_id=${state.activeProfile.id}`,
      { method: "POST" }
    );
    state.soloAction = true;
    render();
    await loadSplitScenes();
  } catch (error) {
    showError(error.message || "加入分头场景失败");
  }
}

function connectWebSocket() {
  disconnectWebSocket();
  if (!state.sessionId || !state.activeProfile) return;
  const protocol = location.protocol === "https:" ? "wss" : "ws";
  const lastSeq = state.session?.last_seq || 0;
  const token = authToken();
  const socket = new WebSocket(
    `${protocol}://${location.host}/ws/rooms/${state.sessionId}?profile_id=${state.activeProfile.id}&mode=${state.activeProfile.slot}&last_seq=${lastSeq}${
      token ? `&token=${encodeURIComponent(token)}` : ""
    }`
  );
  state.ws = socket;
  socket.onmessage = (event) => {
    let message;
    try {
      message = JSON.parse(event.data);
    } catch {
      return;
    }
    if (message.kind === "event") {
      state.session.last_seq = Math.max(
        state.session.last_seq || 0,
        message.seq || 0
      );
      scheduleRefresh();
    }
  };
  socket.onclose = () => {
    if (state.ws === socket && !state.gameView.hidden) {
      state.wsRetry = setTimeout(connectWebSocket, 2000);
    }
  };
}

function disconnectWebSocket() {
  if (state.wsRetry) {
    clearTimeout(state.wsRetry);
    state.wsRetry = null;
  }
  if (state.refreshTimer) {
    clearTimeout(state.refreshTimer);
    state.refreshTimer = null;
  }
  if (state.ws) {
    state.ws.onclose = null;
    state.ws.close();
    state.ws = null;
  }
}

function scheduleRefresh() {
  if (state.refreshTimer) return;
  state.refreshTimer = setTimeout(() => {
    state.refreshTimer = null;
    refresh();
  }, 200);
}

function renderStreamingPreview() {
  let bubble = document.getElementById("streaming-preview-bubble");
  if (!state.actionStreamingText) {
    if (bubble) bubble.remove();
    return;
  }
  if (!bubble) {
    bubble = document.createElement("div");
    bubble.id = "streaming-preview-bubble";
    bubble.className = "message narration";
    const who = document.createElement("span");
    who.className = "who";
    who.textContent = gmLabel(
      modeFromRuleset(String(state.session?.ruleset?.id || ""))
    );
    bubble.appendChild(who);
    const body = document.createElement("span");
    body.id = "streaming-preview-text";
    bubble.appendChild(body);
    el.messages.appendChild(bubble);
  }
  const body = document.getElementById("streaming-preview-text");
  if (body) body.textContent = state.actionStreamingText;
  el.messages.scrollTop = el.messages.scrollHeight;
}

function clearStreamingPreview() {
  state.actionStreamingText = "";
  const bubble = document.getElementById("streaming-preview-bubble");
  if (bubble) bubble.remove();
}

async function sendActionStream(options) {
  const token = authToken();
  const mode = state.activeProfile?.slot;
  const headers = { "Content-Type": "application/json" };
  if (token) headers.Authorization = `Bearer ${token}`;
  if (mode) headers["X-Mode"] = mode;
  const response = await fetch(
    `/api/v1/rooms/${state.sessionId}/actions/stream?profile_id=${state.activeProfile.id}`,
    {
      method: "POST",
      headers,
      body: JSON.stringify(options),
    }
  );
  const contentType = response.headers.get("content-type") || "";
  if (!response.ok || !contentType.includes("text/event-stream")) {
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      throw new Error(data?.error?.message || `请求失败：${response.status}`);
    }
    return null;
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let finalView = null;
  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let boundary = buffer.indexOf("\n\n");
    while (boundary >= 0) {
      const frame = buffer.slice(0, boundary);
      buffer = buffer.slice(boundary + 2);
      boundary = buffer.indexOf("\n\n");
      if (!frame.trim()) continue;
      let eventName = "message";
      const dataLines = [];
      for (const line of frame.split("\n")) {
        if (line.startsWith("event:")) eventName = line.slice(6).trim();
        else if (line.startsWith("data:")) dataLines.push(line.slice(5).trim());
      }
      let data = {};
      try {
        data = JSON.parse(dataLines.join("\n") || "{}");
      } catch {
        continue;
      }
      if (eventName === "delta" && data.text) {
        state.actionStreamingText += data.text;
        renderStreamingPreview();
      } else if (eventName === "done") {
        finalView = data.view || null;
      } else if (eventName === "error") {
        const streamError = new Error(data?.error?.message || "行动失败");
        streamError.fromStream = true;
        throw streamError;
      }
    }
  }
  return finalView;
}

async function swipeLastNarration() {
  if (!state.sessionId || !state.activeProfile) return;
  try {
    state.session = await request(
      `/api/v1/rooms/${state.sessionId}/narrations/swipe`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ profile_id: state.activeProfile.id }),
      }
    );
    render();
  } catch (error) {
    showError(error.message);
  }
}

async function sendAction(text, endingChoice = null, optionMeta = {}) {
  if (state.actionSending || !state.sessionId || !text.trim()) return;
  state.actionSending = true;
  state.actionStreamingText = "";
  el.send.disabled = true;
  el.send.textContent = "发送中…";
  const elapsedMs = state.actionStartedAt
    ? Math.max(0, Date.now() - state.actionStartedAt)
    : null;
  const inputType = optionMeta.inputType || "free_text";
  const payload = {
    text: text.trim(),
    input_type: inputType,
    client_elapsed_ms: elapsedMs,
    edit_count: state.actionEditCount,
    visibility: state.soloAction ? "solo" : "table",
  };
  if (optionMeta.selectedOption) payload.selected_option = optionMeta.selectedOption;
  if (Number.isInteger(optionMeta.selectedIndex)) {
    payload.selected_index = optionMeta.selectedIndex;
  }
  if (endingChoice) payload.choice = endingChoice;
  try {
    let view = null;
    try {
      view = await sendActionStream(payload);
    } catch (streamError) {
      if (streamError?.fromStream) throw streamError;
      // 流式通道不可用时回退到普通行动接口。
      view = null;
    }
    if (!view) {
      view = await request(
        `/api/v1/rooms/${state.sessionId}/actions?profile_id=${state.activeProfile.id}`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        }
      );
    }
    state.session = view;
    state.actionStartedAt = null;
    state.actionEditCount = 0;
    state.actionSending = false;
    clearStreamingPreview();
    el.input.value = "";
    // render 会根据最新状态重新决定按钮是否可用（含已结束、GM 模式）。
    render();
    if (!state.session.ended) el.input.focus();
  } catch (error) {
    state.actionSending = false;
    clearStreamingPreview();
    el.send.textContent = "发送";
    if (state.session) render();
    else el.send.disabled = false;
    showError(error.message);
  } finally {
    state.actionSending = false;
    clearStreamingPreview();
    if (!state.session?.ended) el.send.textContent = "发送";
    if (state.actionQueue.length && !state.session?.ended) {
      const next = state.actionQueue.shift();
      queueAction(next);
    }
  }
}

const STATUS_LABEL = {
  lobby: "等待开始",
  voting: "投票中",
  starting: "准备中",
  playing: "进行中",
  paused: "已暂停",
  ended: "已结束",
  cancelled: "已取消",
};

function formatPlaytime(totalSeconds) {
  const seconds = Math.max(0, Math.floor(totalSeconds || 0));
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  const rest = seconds % 60;
  const two = (value) => String(value).padStart(2, "0");
  return hours > 0
    ? `${hours}:${two(minutes)}:${two(rest)}`
    : `${two(minutes)}:${two(rest)}`;
}

// 用服务端 elapsed_sec 做锚点，避免浏览器与服务器时钟不一致；
// 页面停留期间每秒本地递增，轮询回来后重新校准。
function syncPlayClock(session, status) {
  const elapsed = Number(session.elapsed_sec);
  const targetMin = Number(session.target_min);
  state.playClock = {
    elapsed: Number.isFinite(elapsed) ? Math.max(0, elapsed) : 0,
    at: Date.now(),
    started: Boolean(session.started_at),
    running: Boolean(session.started_at) && status !== "ended" && status !== "cancelled",
    ended: status === "ended" || status === "cancelled",
    targetMin: Number.isFinite(targetMin) ? targetMin : 0,
  };
}

function playClockLabel() {
  const clock = state.playClock;
  if (!clock.started) return "未开局";
  const seconds = clock.running
    ? clock.elapsed + (Date.now() - clock.at) / 1000
    : clock.elapsed;
  const duration = formatPlaytime(seconds);
  const target = clock.targetMin > 0 ? ` · 目标 ${clock.targetMin}m` : "";
  return `${clock.ended ? "本局" : "已玩"} ${duration}${target}`;
}

function endingKindLabel(session) {
  return session.state?.ending_kind === "generated" ? "生成结局" : "预设结局";
}

function endingDisplayTitle(session) {
  const title = String(session.state?.ending_title || "").trim();
  if (title) return title;
  const id = String(session.state?.ending_id || "").trim();
  if (id) return id;
  return "结局";
}

function populateEndingModal(session) {
  const summary = session.ending || session.state?.ending || "";
  const epilogue = session.state?.ending_epilogue || "";
  const title = endingDisplayTitle(session);
  if (el.endingEyebrow) {
    el.endingEyebrow.textContent = `本局结局 · ${endingKindLabel(session)}`;
  }
  el.endingTitle.textContent = `达成结局：${title}`;
  el.endingSummary.textContent = summary || "本局故事已经结束。";
  el.endingEpilogue.textContent = epilogue;
  el.endingEpilogue.hidden = !epilogue;
}

function openEndingModal(session = state.session) {
  if (!session || !el.endingModal) return;
  populateEndingModal(session);
  openDrawer(el.endingModal);
}

function maybeShowEnding(session, status) {
  // 结局结算与评价不立即弹出：先让玩家读完结局叙事和尾声，
  // 由结局消息上的按钮主动进入结算，保持沉浸感。
  if (status !== "ended" || !el.endingModal) return;
  const summary = session.ending || session.state?.ending || "";
  const epilogue = session.state?.ending_epilogue || "";
  if (!summary && !epilogue) return;
  populateEndingModal(session);
}

function applyComposerNote(session, status, canAct, isGm, isLobby) {
  if (!el.composerNote) return;
  let note = "";
  let tone = "";
  if (!isLobby) {
    if (status === "ended") {
      const summary = session.ending || session.state?.ending || "";
      const epilogue = session.state?.ending_epilogue || "";
      const title = endingDisplayTitle(session);
      // 明确这是“本局结局”，不是整个模组唯一的结局。
      note = `已达成结局「${title}」（${endingKindLabel(session)}）：${
        summary || "本局故事已经结束。"
      }${epilogue ? ` ${epilogue}` : ""} 发送已关闭；请先读完结局叙事与尾声，再点击结局消息下方的「查看结局结算与评价」，或返回大厅保留角色。`;
      tone = "ended";
    } else if (status === "cancelled") {
      note = "房间已取消，无法继续行动。";
      tone = "ended";
    } else if (status === "paused") {
      note = "房间已暂停，等待房主继续。";
    } else if (isGm) {
      const masterLabel = gmLabel(
        modeFromRuleset(String(session?.ruleset?.id || ""))
      );
      note = `你正在以 ${masterLabel} 身份主持本局，请用右侧「AI 辅助」发送叙事。`;
    }
  }
  el.composerNote.hidden = !note;
  el.composerNote.textContent = note;
  el.composerNote.className = `composer-note${tone ? ` ${tone}` : ""}`;
  el.send.title = note;
  el.input.placeholder = canAct
    ? "描述你的行动，或向 NPC 提问…"
    : note
    ? "当前无法行动"
    : "描述你的行动，或向 NPC 提问…";
}

function render() {
  const session = state.session;
  if (!session) return;
  const ruleset = session.ruleset || {};
  const status = session.status;
  const isLobby = status === "lobby";
  const members = session.members || [];
  const currentMember = members.find(
    (member) => member.member_id === session.current_member_id
  );
  const isHost =
    currentMember?.role === "host" || currentMember?.role === "gm";
  const isGm = Boolean(session.dm_mode) && isHost;
  const gmMember =
    members.find((member) => member.role === "gm") ||
    (session.dm_mode
      ? members.find((member) => member.role === "host")
      : null);
  const mode = modeFromRuleset(ruleset.id);
  const masterLabel = gmLabel(mode);

  el.title.textContent =
    session.state?.title_status === "pending"
      ? `${session.title}（生成标题中…）`
      : session.title;
  const playModeLabel =
    session.state?.story_source === "preset"
      ? "预设故事"
      : session.state?.play_mode === "investigation"
        ? "调查模式"
        : "饰演模式";
  el.meta.textContent = `${ruleset.name || ""} ${
    ruleset.version || ""
  } · 目标 ${session.target_min} 分钟 · ${playModeLabel} · ${
    STATUS_LABEL[status] || status
  }`;
  syncPlayClock(session, status);
  el.clock.textContent = playClockLabel();
  const worldClock = session.state?.world_clock_min;
  el.clock.title =
    `真实游玩时间（自开局起）· 剧本内时钟 ${session.clock_min} 分钟` +
    (worldClock !== undefined && worldClock !== null
      ? ` · 世界时钟 ${worldClock} 分钟`
      : "");
  el.rulesetHint.textContent = `${ruleset.name || ""} ${
    ruleset.version || ""
  }`;

  el.waitingPanel.hidden = !isLobby;
  el.gameMain.hidden = isLobby;
  el.pauseNotice.hidden = status !== "paused";
  el.readyBtn.hidden = !isLobby || isGm;
  el.readyBtn.textContent = currentMember?.ready ? "取消准备" : "我已准备";
  el.addAiBtn.hidden = !(isLobby && isHost);
  const roomMax = Number(session.max_players || 4);
  const rosterCount = members.filter((member) => member.role !== "gm").length;
  const aiAdding = Boolean(state.aiAdding);
  el.addAiBtn.disabled = aiAdding || rosterCount >= roomMax;
  el.addAiBtn.textContent = aiAdding
    ? "添加中…"
    : rosterCount >= roomMax
      ? `人数已满（${roomMax}）`
      : "添加 AI 玩家";
  el.startRoomBtn.hidden = !(isLobby && isHost);
  if (isLobby && isGm) {
    const players = members.filter((member) => member.role !== "gm");
    const canStart =
      players.length > 0 &&
      players.every(
        (member) => member.ready && member.approval_status === "approved"
      );
    // 允许点击后由服务端给出具体原因（如“请完善角色”）；不再静默禁用。
    el.startRoomBtn.disabled = false;
    el.startRoomBtn.title = canStart
      ? ""
      : "点击后系统会提示需要完善的准备项";
  } else {
    el.startRoomBtn.disabled = false;
    el.startRoomBtn.title = "";
  }
  if (isLobby && !isGm) {
    const approved = currentMember?.approval_status === "approved";
    el.readyBtn.disabled = !approved;
    if (!approved) {
      el.readyBtn.textContent =
        currentMember?.approval_status === "pending"
          ? `等待 ${masterLabel} 批准`
          : "请先选择角色";
    }
  } else {
    el.readyBtn.disabled = false;
  }
  el.cancelRoomBtn.hidden = !(isLobby && isHost);
  el.pauseRoomBtn.hidden = !(isHost && status === "playing");
  el.resumeRoomBtn.hidden = !(isHost && status === "paused");
  el.endRoomBtn.hidden = !(isHost && ["playing", "paused"].includes(status));
  state.backpackIsHost = isHost;
  if (!isHost) state.backpackAllPlayers = false;
  if (el.backpackScopeBtn) {
    el.backpackScopeBtn.hidden = !isHost;
    el.backpackScopeBtn.textContent = state.backpackAllPlayers
      ? "我的"
      : "全队";
  }
  el.waitingCharacterBox.hidden = isGm;
  el.character.hidden = isGm;
  // 右侧从上到下：角色（GM 为 AI 辅助）→ 地图 → 笔记本。
  el.sideCharacterView.hidden = isGm;
  el.sideGmAssistView.hidden = !isGm;
  el.sideNotebookView.hidden = false;
  if (isGm) {
    ensureGmAssistReady();
    if (status !== "lobby") loadGmApprovals();
  }
  if (gmMember) {
    el.gmPlayerName.textContent = gmMember.is_ai
      ? `AI ${masterLabel}`
      : gmMember.display_name || masterLabel;
    const gmAvatarUrl =
      gmMember.avatar_url || MODE_META[mode]?.avatar || "";
    if (gmAvatarUrl) {
      el.gmAvatar.textContent = "";
      el.gmAvatar.style.backgroundImage = `url("${gmAvatarUrl}")`;
      el.gmAvatar.style.backgroundSize = "cover";
    } else {
      el.gmAvatar.textContent = masterLabel.slice(0, 1);
    }
  } else {
    // 还没创建 GM 成员时（准备阶段）也要显示当前模式的称呼。
    el.gmPlayerName.textContent = `AI ${masterLabel}`;
    if (!el.gmAvatar.style.backgroundImage) {
      el.gmAvatar.textContent = masterLabel.slice(0, 1);
    }
  }
  el.selfPlayerRow.hidden = isGm;
  if (!isGm && currentMember) {
    el.playerName.textContent = currentMember.display_name || "玩家";
    const selected = selectedWaitingMember();
    // 顶部“你”的头像也以底部角色卡为准；底部正在看别人时仍显示自己的角色。
    const selfPreview =
      selected?.member_id === session.current_member_id
        ? state.waitingPreview
        : null;
    const selfAvatar =
      selfPreview?.avatar ||
      currentMember.character_avatar ||
      session.character?.avatar ||
      currentMember.avatar_url ||
      "";
    if (selfAvatar) {
      el.selfPlayerAvatar.textContent = "";
      el.selfPlayerAvatar.style.backgroundImage = `url("${selfAvatar}")`;
      el.selfPlayerAvatar.style.backgroundSize = "cover";
      el.selfPlayerAvatar.style.backgroundPosition = "center";
    } else {
      el.selfPlayerAvatar.textContent = "你";
      el.selfPlayerAvatar.style.backgroundImage = "";
    }
  }
  renderExtraPlayers(
    members,
    session.current_member_id,
    isGm,
    mode,
    currentMember
  );
  el.retainCharacterBtn.hidden = !(
    session.ended &&
    currentMember &&
    !isGm &&
    !state.retainedRoomIds.has(session.session_id)
  );

  if (isLobby) {
    const playerCount = members.filter((member) => member.role !== "gm").length;
    el.waitingStatus.textContent = session.dm_mode
      ? `主持人 1 位 · 玩家 ${playerCount} 名已加入`
      : `${members.length} 人已加入`;
    const selected = selectedWaitingMember();
    const preview =
      state.waitingPreview ||
      characterPreviewForMember(selected) ||
      session.character;
    el.waitingCharacterTitle.textContent = preview?.name || "未选择角色";
    el.waitingCharacterBg.textContent =
      preview?.story || "进入等待区后选择或创建角色。";
    el.waitingCharacterAvatar.src = preview?.avatar || PLUS_AVATAR;
    if (el.waitingCharacterOwner) {
      el.waitingCharacterOwner.textContent = selected
        ? selected.is_ai
          ? `当前查看：AI 同伴${selected.seat_no ? ` ${selected.seat_no}` : ""}`
          : selected.member_id === session.current_member_id
            ? "当前查看：你自己"
            : `当前查看：${selected.display_name || "玩家"}`
        : "当前查看：未选择成员";
    }
    renderWaitingMembers(members, session.current_member_id, isHost, isGm);
    renderWaitingChat(session.messages);
    renderPrepCharactersArea();
  }

  el.roomAvatarImg.src =
    session.character?.avatar ||
    MODE_META[mode]?.avatar ||
    MODE_META.custom.avatar;
  renderMessages(session.messages, session.narration_nouns);
  renderCombatHud(session, status, isGm, isLobby);
  renderQuestion(session.question, session.secret_thread);
  renderBranchPanel(session, status, isGm, isLobby);
  renderEndingChoices(session, status, isGm, isLobby);
  renderActionSuggestions(session, status, isGm, isLobby);
  renderFeedback(session);
  if (session.character_panel) {
    renderPanel(session.character_panel);
  } else {
    renderFallbackCharacter(session.character);
  }
  renderMap(session.map);
  renderLicense(session.ruleset);

  // 发送中也要禁用按钮：轮询会反复 render，避免按钮看起来可点但被
  // actionSending 守卫静默忽略。
  const turnMemberId = session.state?.turn_member_id || null;
  const isMyTurn =
    !turnMemberId ||
    (currentMember && currentMember.member_id === turnMemberId);
  const canAct =
    status === "playing" && !isGm && !state.actionSending && isMyTurn;
  el.input.disabled = !canAct;
  el.send.disabled = !canAct;
  el.send.textContent = state.actionSending ? "发送中…" : "发送";
  // 行动/讨论切换：讨论只发桌聊，不触发 GM；输入框互相独立。
  const inDiscussion = state.roomMode === "discussion";
  if (el.composer) el.composer.hidden = inDiscussion;
  if (el.discussionForm) el.discussionForm.hidden = !inDiscussion;
  // 讨论框使用当前房间 id；session.sessionId 不是后端字段，旧写法会让输入框一直禁用。
  const canDiscuss = Boolean(state.sessionId) && status !== "cancelled";
  if (el.discussionInput) el.discussionInput.disabled = !canDiscuss;
  if (el.discussionSend) el.discussionSend.disabled = !canDiscuss;
  if (el.actionScopeBtn) {
    el.actionScopeBtn.textContent = state.soloAction ? "单独" : "全队";
    el.actionScopeBtn.classList.toggle("active", state.soloAction);
    el.actionScopeBtn.disabled = !canAct;
    el.actionScopeBtn.title = state.soloAction
      ? `当前为单独行动：叙事只对本人和 ${masterLabel} 可见；点击切回全队`
      : "当前为全队行动；点击切换为单独行动";
  }
  if (el.tabAction) {
    el.tabAction.classList.toggle("active", !inDiscussion);
    el.tabAction.setAttribute(
      "aria-selected",
      inDiscussion ? "false" : "true"
    );
  }
  if (el.tabDiscussion) {
    el.tabDiscussion.classList.toggle("active", inDiscussion);
    el.tabDiscussion.setAttribute(
      "aria-selected",
      inDiscussion ? "true" : "false"
    );
  }
  if (el.discussionTarget) {
    const previous = el.discussionTarget.value;
    el.discussionTarget.replaceChildren();
    const all = document.createElement("option");
    all.value = "all";
    all.textContent = "全体";
    el.discussionTarget.appendChild(all);
    if (!session?.dm_mode) {
      const masterLabel = gmLabel(
        modeFromRuleset(String(session?.ruleset?.id || ""))
      );
      const kp = document.createElement("option");
      kp.value = "kp";
      kp.textContent = `${masterLabel}（AI）`;
      el.discussionTarget.appendChild(kp);
    }
    for (const member of members.filter((item) => item.is_ai)) {
      const option = document.createElement("option");
      option.value = `ai:${member.member_id}`;
      option.textContent = member.display_name;
      el.discussionTarget.appendChild(option);
    }
    if (
      previous &&
      Array.from(el.discussionTarget.options).some(
        (option) => option.value === previous
      )
    ) {
      el.discussionTarget.value = previous;
    }
  }
  applyComposerNote(session, status, canAct, isGm, isLobby);
  maybeShowEnding(session, status);
  if (!isMyTurn && status === "playing") {
    const name = session.state?.turn_member_name || "同伴";
    el.composerNote.hidden = false;
    el.composerNote.textContent = `等待「${name}」行动；你可以先在“讨论”里商量。`;
    el.composerNote.className = "composer-note";
    el.input.placeholder = "还没轮到你行动";
  }
  // 不在轮询渲染时抢焦点，避免用户读笔记/旧消息时被拉回输入框。
  if (session.ended && state.polling) {
    clearInterval(state.polling);
    state.polling = null;
  }
}

function modeFromRuleset(rulesetId) {
  if (rulesetId === "coc7e") return "coc";
  if (rulesetId === "dnd5e_srd") return "dnd";
  return "custom";
}

function gmLabel(mode) {
  if (mode === "coc") return "KP";
  if (mode === "dnd") return "DM";
  return "GM";
}

function displayMessageRole(role, masterLabel) {
  if (role === "GM" || role === "KP" || role === "DM") return masterLabel;
  if (role === "GM 密语" || role === "KP 密语" || role === "DM 密语") {
    return `${masterLabel} 密语`;
  }
  return role;
}

const CHAT_COLOR_PALETTE = [
  "#79c0ff",
  "#5fd7c4",
  "#d2a8ff",
  "#ffa657",
  "#f778ba",
  "#7ee787",
];

function hashChatColor(seed) {
  const text = String(seed || "");
  let total = 0;
  for (let index = 0; index < text.length; index += 1) {
    total = (total * 31 + text.charCodeAt(index)) >>> 0;
  }
  return CHAT_COLOR_PALETTE[total % CHAT_COLOR_PALETTE.length];
}

function applyChatTargetStyle(bubble, message, masterLabel) {
  if (!message || message.kind !== "chat") return;
  const payload = message.payload || {};
  let accent = hashChatColor(message.role || "player");
  let targetClass = "chat-player";
  if (payload.from === "ai_kp") {
    targetClass = "chat-ai-kp";
    accent = "#f5b942";
  } else if (payload.target === "kp") {
    targetClass = "chat-target-kp";
    accent = "#c792ea";
  } else if (payload.ai === true || payload.member_id) {
    targetClass = "chat-ai-player";
    accent = hashChatColor(payload.member_id || message.role);
  }
  bubble.classList.add(targetClass);
  bubble.style.setProperty("--chat-accent", accent);
}

function renderExtraPlayers(
  members,
  currentMemberId,
  isGm,
  mode,
  currentMember = null
) {
  el.extraPlayers.replaceChildren();
  const seen = new Set();
  const selected = selectedWaitingMember();
  for (const member of members) {
    if (member.member_id === currentMemberId) continue;
    if (
      currentMember?.profile_id &&
      member.profile_id === currentMember.profile_id
    ) {
      continue;
    }
    if (member.role === "gm") continue;
    if (seen.has(member.member_id)) continue;
    seen.add(member.member_id);
    const memberPreview =
      member.member_id === selected?.member_id ? state.waitingPreview : null;
    const isPending = Boolean(member.pending_character);
    const avatarSrc = isPending
      ? PLUS_AVATAR
      : memberPreview?.avatar ||
        (member.is_ai ? member.character_avatar : member.avatar_url);
    const row = document.createElement("div");
    row.className = "player";
    const avatar = document.createElement("div");
    avatar.className = "avatar";
    if (member.is_ai) avatar.classList.add("ai");
    const themeColor = member.character_theme_color || "";
    if (themeColor) {
      avatar.style.borderColor = themeColor;
      avatar.style.boxShadow = `0 0 0 2px ${themeColor}33`;
      row.style.setProperty("--member-color", themeColor);
    }
    if (avatarSrc) {
      avatar.style.backgroundImage = `url("${avatarSrc}")`;
      avatar.style.backgroundSize = "cover";
      avatar.style.backgroundPosition = "center";
    } else {
      avatar.textContent = member.is_ai
        ? "AI"
        : (member.display_name || "玩").slice(0, 1);
    }
    const body = document.createElement("div");
    const name = document.createElement("strong");
    name.textContent = isPending && member.is_ai
      ? member.pending_character_label || "待确认角色"
      : member.is_ai
        ? memberPreview?.name ||
          member.character_name ||
          member.display_name ||
          "AI"
        : member.display_name || "玩家";
    const meta = document.createElement("div");
    meta.className = "muted";
    meta.textContent = isPending
      ? member.is_ai
        ? "AI 同伴 · 待确认角色"
        : `玩家 · ${member.pending_character_label || "待确认角色"}`
      : member.is_ai
        ? `AI 同伴${
            member.character_occupation
              ? ` · ${member.character_occupation}`
              : ""
          }`
        : memberPreview?.name || member.character_name
          ? `玩家 · ${memberPreview?.name || member.character_name}`
          : "玩家 · 未选角色";
    body.append(name, meta);
    row.append(avatar, body);
    el.extraPlayers.appendChild(row);
  }
}

function renderWaitingMembers(
  members,
  currentMemberId,
  isHost = false,
  isGm = false
) {
  el.waitingMembers.replaceChildren();
  const masterLabel = gmLabel(
    modeFromRuleset(String(state.session?.ruleset?.id || ""))
  );
  const gmMembers = members.filter(
    (member) => member.role === "gm" || member.is_gm
  );
  const playerMembers = members.filter(
    (member) => member.role !== "gm" && !member.is_gm
  );
  if (gmMembers.length) {
    const hostLayer = document.createElement("div");
    hostLayer.className = "waiting-role-layer waiting-host-layer";
    const hostTitle = document.createElement("div");
    hostTitle.className = "waiting-layer-title";
    hostTitle.textContent = `主持人（${masterLabel} · 独立角色）`;
    hostLayer.appendChild(hostTitle);
    for (const member of gmMembers) {
      const card = document.createElement("div");
      card.className = "waiting-member waiting-host-card";
      const left = document.createElement("div");
      const name = document.createElement("strong");
      name.textContent = member.display_name || masterLabel;
      const role = document.createElement("div");
      role.className = "muted";
      role.textContent = `房主 · ${masterLabel}（不与玩家共用角色层）`;
      left.append(name, role);
      const badge = document.createElement("span");
      badge.className = "ready";
      badge.textContent = "主持人";
      card.append(left, badge);
      hostLayer.appendChild(card);
    }
    el.waitingMembers.appendChild(hostLayer);
  }
  const playerLayer = document.createElement("div");
  playerLayer.className = "waiting-role-layer waiting-player-layer";
  const playerTitle = document.createElement("div");
  playerTitle.className = "waiting-layer-title";
  playerTitle.textContent = `玩家（${playerMembers.length}）`;
  playerLayer.appendChild(playerTitle);
  const selectedId = playerMembers.some(
    (member) => member.member_id === state.waitingSelectedMemberId
  )
    ? state.waitingSelectedMemberId
    : playerMembers.some((member) => member.member_id === currentMemberId)
      ? currentMemberId
      : playerMembers[0]?.member_id || currentMemberId;
  for (const member of playerMembers) {
    const card = document.createElement("div");
    card.className = `waiting-member${
      member.member_id === selectedId ? " selected" : ""
    }`;
    card.tabIndex = 0;
    card.setAttribute("role", "button");
    card.setAttribute(
      "aria-pressed",
      member.member_id === selectedId ? "true" : "false"
    );
    card.title = "点击在下方查看 / 更换该成员的角色";
    card.addEventListener("click", (event) => {
      if (event.target.closest("button, select, input, textarea")) return;
      selectWaitingMember(member.member_id);
    });
    card.addEventListener("keydown", (event) => {
      if (event.key !== "Enter" && event.key !== " ") return;
      event.preventDefault();
      selectWaitingMember(member.member_id);
    });
    const left = document.createElement("div");
    const name = document.createElement("strong");
    name.textContent = `${
      member.is_ai
        ? member.character_name ||
          `AI 同伴${member.seat_no ? ` ${member.seat_no}` : ""}`
        : member.display_name
    }${member.member_id === currentMemberId ? "（你）" : ""}`;
    const role = document.createElement("div");
    role.className = "muted";
    if (member.is_ai) {
      role.textContent = `AI 同伴${
        member.seat_no ? ` ${member.seat_no}` : ""
      }${member.character_occupation ? ` · ${member.character_occupation}` : ""}`;
    } else if (member.role === "gm") role.textContent = masterLabel;
    else role.textContent = member.role === "host" ? "房主" : "玩家";
    if (member.pending_character) {
      role.textContent += ` · ${member.pending_character_label || "待确认角色"}`;
    }
    left.append(name, role);
    const stateLabel = document.createElement("span");
    stateLabel.className = member.pending_character
      ? "pending-dot"
      : member.ready
        ? "ready"
        : "not-ready";
    stateLabel.textContent = member.pending_character
      ? "待完善角色"
      : member.is_ai && !member.ready
        ? member.approval_status === "pending"
          ? "待批准"
          : "未准备"
        : member.is_ai
          ? "AI 已就位"
          : member.ready
            ? "已准备"
            : "未准备";
    if (member.character_theme_color) {
      name.style.color = member.character_theme_color;
      card.style.borderLeftColor = member.character_theme_color;
      card.style.borderLeftWidth = "3px";
    }
    card.append(left, stateLabel);
    if (isGm && member.role !== "gm") {
      const approval = member.approval_status;
      const badge = document.createElement("span");
      badge.className =
        approval === "approved"
          ? "ready"
          : approval === "rejected"
            ? "not-ready"
            : "pending-dot";
      badge.textContent =
        approval === "approved"
          ? "已批准"
          : approval === "rejected"
            ? "已退回"
            : "待批准 ●";
      card.appendChild(badge);
      if (approval !== "approved") {
        const approve = document.createElement("button");
        approve.type = "button";
        approve.className = "ghost tiny";
        approve.textContent = "批准";
        approve.addEventListener("click", () =>
          decideMember(member.member_id, true)
        );
        card.appendChild(approve);
      }
      if (approval !== "rejected") {
        const reject = document.createElement("button");
        reject.type = "button";
        reject.className = "ghost tiny";
        reject.textContent = "退回";
        reject.addEventListener("click", () =>
          decideMember(member.member_id, false)
        );
        card.appendChild(reject);
      }
      if (member.character_name || approval) {
        const viewCard = document.createElement("button");
        viewCard.type = "button";
        viewCard.className = "ghost tiny";
        viewCard.textContent = "查看卡";
        viewCard.addEventListener("click", () =>
          openMemberCard(member.member_id)
        );
        card.appendChild(viewCard);
      }
    }
    if (member.is_ai && isHost && member.character_regeneratable !== false && !member.character_preset) {
      const regenerate = document.createElement("button");
      regenerate.type = "button";
      regenerate.className = "ghost tiny";
      const regenerating =
        Number(state.aiRegeneratingMemberId || 0) === Number(member.member_id);
      regenerate.disabled = regenerating;
      regenerate.textContent = regenerating ? "生成中…" : "重新生成角色";
      regenerate.addEventListener("click", () =>
        regenerateAiMember(member.member_id)
      );
      card.appendChild(regenerate);
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "ghost tiny";
      remove.textContent = "移除";
      remove.addEventListener("click", () => removeAiMember(member.member_id));
      card.appendChild(remove);
    }
    playerLayer.appendChild(card);
  }
  el.waitingMembers.appendChild(playerLayer);
}

function playModeLabelForSession() {
  if (state.session?.state?.story_source === "preset") return "预设故事";
  return state.session?.state?.play_mode === "investigation"
    ? "调查模式"
    : "饰演模式";
}

function prepCharactersFromSession() {
  const items = state.session?.state?.prep_characters;
  return Array.isArray(items) ? items : [];
}

function renderPrepCharacterList(container, options = {}) {
  if (!container) return;
  const allowGenerate = Boolean(options.allowGenerate);
  const compact = Boolean(options.compact);
  const items = prepCharactersFromSession();
  const isKp = Boolean(options.isKp);
  container.hidden = !(allowGenerate || items.length > 0);
  if (container.hidden) return;
  container.replaceChildren();
  const head = document.createElement("div");
  head.className = "prep-panel-head";
  const title = document.createElement("strong");
  title.textContent = compact ? "筹备候选角色" : "筹备候选角色";
  head.appendChild(title);
  container.appendChild(head);
  if (allowGenerate) {
    const row = document.createElement("div");
    row.className = "prep-generate-row";
    const input = document.createElement("input");
    input.className = "modal-input";
    input.placeholder = "可选：给角色 Agent 的额外要求…";
    const btn = document.createElement("button");
    btn.className = "primary";
    btn.type = "button";
    btn.textContent = "生成候选角色";
    btn.addEventListener("click", () =>
      generatePrepCharacter(input.value.trim(), btn)
    );
    row.append(input, btn);
    container.appendChild(row);
  }
  if (!items.length) {
    const empty = document.createElement("p");
    empty.className = "muted";
    empty.textContent = "还没有候选角色；人类 KP 可按需生成供玩家参考或选用。";
    container.appendChild(empty);
    return;
  }
  const list = document.createElement("div");
  list.className = "prep-character-list";
  const profileId = state.activeProfile?.id;
  for (const item of items) {
    const card = document.createElement("article");
    card.className = "prep-character-card";
    const header = document.createElement("header");
    const name = document.createElement("strong");
    name.textContent = item.name || "未命名候选角色";
    header.appendChild(name);
    if (item.occupation) {
      const occ = document.createElement("span");
      occ.className = "muted";
      occ.textContent = ` · ${item.occupation}`;
      header.appendChild(occ);
    }
    const story = document.createElement("p");
    story.textContent = item.story || "（暂无故事描述）";
    card.append(header, story);
    if (item.secret_visible && item.secret_line) {
      const secret = document.createElement("p");
      secret.className = "prep-secret";
      secret.textContent = `暗线：${item.secret_line}`;
      card.appendChild(secret);
    } else if (item.has_secret) {
      const hint = document.createElement("p");
      hint.className = "muted";
      hint.textContent = "暗线：全部玩家进入准备阶段后，仅对选用该角色的玩家可见。";
      card.appendChild(hint);
    }
    if (!isKp && profileId != null && state.session?.status === "lobby") {
      const actions = document.createElement("div");
      actions.className = "prep-card-actions";
      const selectedBy = item.selected_by_profile_id;
      const selectedByMe = selectedBy === profileId;
      const taken = selectedBy != null && !selectedByMe;
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = selectedByMe ? "ghost tiny" : "primary tiny";
      btn.disabled = taken || selectedByMe;
      btn.textContent = selectedByMe
        ? "已选用"
        : taken
          ? "已被其他玩家选用"
          : "选用此角色";
      btn.addEventListener("click", () => selectPrepCharacter(item.id));
      actions.appendChild(btn);
      card.appendChild(actions);
    }
    list.appendChild(card);
  }
  container.appendChild(list);
}

function renderPrepCharactersArea() {
  const session = state.session || {};
  const members = session.members || [];
  const currentMember = members.find(
    (member) => member.member_id === session.current_member_id
  );
  const isHost = currentMember?.role === "host" || currentMember?.role === "gm";
  const isGm = Boolean(session.dm_mode) && isHost;
  if (el.waitingPrepCharacters) {
    renderPrepCharacterList(el.waitingPrepCharacters, {
      allowGenerate: isGm,
      isKp: isGm,
    });
  }
  if (el.storyPrepCharacters) {
    renderPrepCharacterList(el.storyPrepCharacters, {
      allowGenerate: isGm,
      compact: true,
      isKp: isGm,
    });
  }
}

async function refreshSession() {
  if (!state.sessionId || !state.activeProfile) return;
  state.session = await request(
    `/api/v1/rooms/${state.sessionId}?profile_id=${state.activeProfile.id}`
  );
  render();
}

async function generatePrepCharacter(prompt, button = null) {
  if (!state.sessionId || !state.activeProfile) return;
  const originalLabel = button?.textContent || "生成候选角色";
  if (button) {
    button.disabled = true;
    button.textContent = "生成中…";
  }
  setWaitingCursor(true);
  try {
    await request(`/api/v1/rooms/${state.sessionId}/prep-characters/generate`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        profile_id: state.activeProfile.id,
        prompt: prompt || "",
      }),
    });
    await refreshSession();
  } catch (error) {
    showError(error.message);
  } finally {
    setWaitingCursor(false);
    if (button && button.isConnected) {
      button.disabled = false;
      button.textContent = originalLabel;
    }
  }
}

async function selectPrepCharacter(prepId) {
  if (!state.sessionId || !state.activeProfile) return;
  try {
    state.session = await request(
      `/api/v1/rooms/${state.sessionId}/prep-characters/${encodeURIComponent(
        prepId
      )}/select`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ profile_id: state.activeProfile.id }),
      }
    );
    state.waitingPreview = null;
    render();
    await loadWaitingCharacters();
  } catch (error) {
    showError(error.message);
  }
}

function syncWaitingChatTarget() {
  if (!el.waitingChatTarget) return;
  const canAskKp = Boolean(
    state.session && !state.session.dm_mode && state.session.status === "lobby"
  );
  const mode = modeFromRuleset(String(state.session?.ruleset?.id || ""));
  const kpOption = el.waitingChatTarget.querySelector('option[value="kp"]');
  if (kpOption) kpOption.textContent = `${gmLabel(mode)}（AI）`;
  el.waitingChatTarget.hidden = !canAskKp;
  if (!canAskKp) el.waitingChatTarget.value = "all";
  if (el.waitingChatInput) {
    el.waitingChatInput.placeholder =
      canAskKp && el.waitingChatTarget.value === "kp"
        ? `向 ${gmLabel(mode)}（AI）询问故事与准备阶段问题…`
        : "准备阶段聊天…";
  }
}

function renderWaitingChat(messages) {
  syncWaitingChatTarget();
  const chats = (messages || []).filter(
    (message) => (message.kind === "chat" || message.kind === "player") && message.text
  );
  el.waitingChatMessages.replaceChildren();
  for (const message of chats.slice(-12)) {
    const row = document.createElement("div");
    row.className = "waiting-chat-row";
    const payload = message.payload || {};
    if (payload.from === "ai_kp") row.classList.add("waiting-chat-ai-kp");
    else if (payload.target === "kp") row.classList.add("waiting-chat-target-kp");
    const who = document.createElement("span");
    who.className = "muted";
    who.textContent = message.role;
    row.append(who, document.createTextNode(message.text));
    el.waitingChatMessages.appendChild(row);
  }
  el.waitingChatMessages.scrollTop = el.waitingChatMessages.scrollHeight;
}

async function sendWaitingChat(text) {
  if (!state.sessionId || !state.activeProfile || !text.trim()) return;
  const target = el.waitingChatTarget?.value || "all";
  const path =
    target === "kp"
      ? `/api/v1/rooms/${state.sessionId}/kp-chat`
      : `/api/v1/rooms/${state.sessionId}/chat`;
  setWaitingCursor(target === "kp");
  try {
    state.session = await request(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        profile_id: state.activeProfile.id,
        text: text.trim(),
      }),
    });
    el.waitingChatInput.value = "";
    render();
  } catch (error) {
    showError(error.message);
  } finally {
    setWaitingCursor(false);
  }
}

async function openMemberCard(memberId) {
  if (!state.sessionId || !state.activeProfile) return;
  try {
    const data = await request(
      `/api/v1/rooms/${state.sessionId}/members/${memberId}/character?profile_id=${state.activeProfile.id}`
    );
    const sheet = data.sheet || {};
    el.memberCardBody.replaceChildren();
    const formatValue = (value) => {
      if (value === null || value === undefined || value === "") return "";
      if (Array.isArray(value)) {
        return value
          .map((item) =>
            typeof item === "object" ? JSON.stringify(item) : String(item)
          )
          .join("、");
      }
      if (typeof value === "object") {
        const entries = Object.entries(value);
        if (!entries.length) return "";
        return entries
          .map(([key, item]) => {
            const label = (sheet.skill_labels || {})[key] || key.toUpperCase();
            const text =
              typeof item === "object" ? JSON.stringify(item) : String(item);
            return `${label} ${text}`;
          })
          .join(" · ");
      }
      return String(value);
    };
    const rows = [
      ["姓名", sheet.name || "未命名"],
      ["审批", data.approval_status || ""],
      ["职业/身份", sheet.occupation || sheet.class || "未填写"],
    ];
    const profileBits = [
      sheet.gender ? `性别 ${sheet.gender}` : "",
      sheet.age !== undefined && sheet.age !== "" ? `年龄 ${sheet.age}` : "",
    ].filter(Boolean);
    if (profileBits.length) rows.push(["基本信息", profileBits.join(" · ")]);
    const background = formatValue(sheet.story || sheet.background);
    rows.push(["背景", background || "未填写"]);
    for (const [label, field] of [
      ["特质", "traits"],
      ["暗线", "secret_line"],
      ["重要之人", "important_person"],
      ["意义之地", "meaningful_place"],
      ["珍视之物", "precious_item"],
      ["人物关系", "key_connections"],
    ]) {
      const text = formatValue(sheet[field]);
      if (text) rows.push([label, text]);
    }
    const attributes =
      sheet.attributes || sheet.characteristics || sheet.abilities;
    if (attributes && typeof attributes === "object") {
      rows.push([
        "属性",
        Object.entries(attributes)
          .map(([key, value]) => `${key.toUpperCase()} ${value}`)
          .join(" · "),
      ]);
    }
    const vitals = [
      sheet.hp !== undefined && sheet.max_hp !== undefined
        ? `HP ${sheet.hp}/${sheet.max_hp}`
        : sheet.hp !== undefined
          ? `HP ${sheet.hp}`
          : "",
      sheet.sanity !== undefined && sheet.max_sanity !== undefined
        ? `SAN ${sheet.sanity}/${sheet.max_sanity}`
        : sheet.sanity !== undefined
          ? `SAN ${sheet.sanity}`
          : "",
      sheet.luck !== undefined ? `幸运 ${sheet.luck}` : "",
    ].filter(Boolean);
    if (vitals.length) rows.push(["状态", vitals.join(" · ")]);
    const skills = formatValue(sheet.skills);
    if (skills) rows.push(["技能", skills]);
    const inventory = formatValue(sheet.inventory || sheet.equipment);
    if (inventory) rows.push(["物品", inventory]);
    for (const [label, value] of rows) {
      const row = document.createElement("div");
      row.className = "detail-row";
      const key = document.createElement("span");
      key.className = "muted";
      key.textContent = label;
      const val = document.createElement("strong");
      val.textContent = value;
      row.append(key, val);
      el.memberCardBody.appendChild(row);
    }
    const details = document.createElement("details");
    details.className = "member-card-json";
    const summary = document.createElement("summary");
    summary.textContent = "完整角色卡数据";
    const pre = document.createElement("pre");
    pre.textContent = JSON.stringify(sheet, null, 2);
    details.append(summary, pre);
    el.memberCardBody.appendChild(details);
    openDrawer(el.memberCardDrawer);
  } catch (error) {
    showError(error.message);
  }
}

async function decideMember(memberId, approve) {
  if (!state.sessionId || !state.activeProfile) return;
  try {
    state.session = await request(
      `/api/v1/rooms/${state.sessionId}/members/${memberId}/${
        approve ? "approve" : "reject"
      }`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ profile_id: state.activeProfile.id }),
      }
    );
    render();
  } catch (error) {
    showError(error.message);
  }
}

async function addAiMember() {
  if (!state.sessionId || !state.activeProfile || state.aiAdding) return;
  const beforeIds = new Set(
    (state.session?.members || []).map((member) => member.member_id)
  );
  state.aiAdding = true;
  render();
  setWaitingCursor(true);
  // 默认角色 = 当前下拉顺序里第一个未占用的预设，不在前端写死具体角色。
  const defaultPregen = firstAvailablePregen();
  const body = { profile_id: state.activeProfile.id };
  if (defaultPregen) {
    body.character = { source: "pregen", id: defaultPregen.id };
  }
  try {
    state.session = await request(
      `/api/v1/rooms/${state.sessionId}/ai-members`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      }
    );
    state.lastSessionMutationAt = Date.now();
    // 不要自动跳到新 AI：底部卡保持当前成员，避免看起来像角色被重置。
    state.waitingPreview = null;
    const added = (state.session.members || []).find(
      (member) => member.is_ai && !beforeIds.has(member.member_id)
    );
    // 角色真正创建完成后才退出“添加中…”并刷新为完成态。
    state.aiAdding = false;
    render();
    await loadWaitingCharacters();
    if (added) {
      showToast(
        `AI 同伴${added.seat_no ? ` ${added.seat_no}` : ""} 加入，${
          added.pending_character
            ? "待确认角色（请选择角色后再开始）"
            : `角色：${added.character_name || "未选角色"}`
        }`
      );
    }
  } catch (error) {
    state.aiAdding = false;
    render();
    showError(error.message);
  } finally {
    setWaitingCursor(false);
  }
}

async function regenerateAiMember(memberId) {
  if (!state.sessionId || !state.activeProfile || state.aiRegeneratingMemberId) {
    return;
  }
  state.aiRegeneratingMemberId = memberId;
  render();
  setWaitingCursor(true);
  try {
    state.session = await request(
      `/api/v1/rooms/${state.sessionId}/ai-members/${memberId}/regenerate`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ profile_id: state.activeProfile.id }),
      }
    );
    state.lastSessionMutationAt = Date.now();
    state.waitingPreview = null;
    // 真正生成完成后才清除“生成中…”状态。
    state.aiRegeneratingMemberId = null;
    render();
    await loadWaitingCharacters();
    showToast("已由角色 Agent 重新生成当前 AI 角色");
  } catch (error) {
    state.aiRegeneratingMemberId = null;
    render();
    showError(error.message);
  } finally {
    setWaitingCursor(false);
  }
}

async function updateAiMemberCharacter(memberId, pregenId) {
  if (!state.sessionId || !state.activeProfile || !pregenId) return;
  try {
    state.session = await request(
      `/api/v1/rooms/${state.sessionId}/ai-members/${memberId}/character`,
      {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          profile_id: state.activeProfile.id,
          character: { source: "pregen", id: pregenId },
        }),
      }
    );
    state.lastSessionMutationAt = Date.now();
    state.waitingPreview = null;
    render();
    await loadWaitingCharacters();
  } catch (error) {
    showError(error.message);
  }
}

async function removeAiMember(memberId) {
  if (!state.sessionId || !state.activeProfile) return;
  try {
    state.session = await request(
      `/api/v1/rooms/${state.sessionId}/ai-members/${memberId}?profile_id=${state.activeProfile.id}`,
      { method: "DELETE" }
    );
    state.lastSessionMutationAt = Date.now();
    if (state.waitingSelectedMemberId === memberId) {
      state.waitingSelectedMemberId = null;
    }
    state.waitingPreview = null;
    render();
    await loadWaitingCharacters();
  } catch (error) {
    showError(error.message);
  }
}

async function retainCharacter() {
  if (!state.sessionId || !state.activeProfile) return;
  try {
    const character = await request(
      `/api/v1/rooms/${state.sessionId}/retain-character`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ profile_id: state.activeProfile.id }),
      }
    );
    state.retainedRoomIds.add(state.sessionId);
    showToast(`${character.name} 已保留到角色库`);
    render();
  } catch (error) {
    showError(error.message);
  }
}

function renderCombatHud(session, status, isGm, isLobby) {
  const hud = el.combatHud;
  if (!hud) return;
  const combat = session?.state?.combat || {};
  const active = Boolean(
    combat.active &&
      Array.isArray(combat.combatants) &&
      combat.combatants.length
  );
  const viewer = combat.viewer || {};
  const selfStatus = session?.self_status || {};
  const viewerConditions = Array.isArray(selfStatus.conditions)
    ? selfStatus.conditions
    : Array.isArray(viewer.conditions)
      ? viewer.conditions
      : [];
  const criticalConditions = ["死亡", "濒死", "昏迷", "重伤"];
  const hasCritical = viewerConditions.some((item) =>
    criticalConditions.includes(String(item))
  );
  if ((!active && !hasCritical) || isLobby || status !== "playing") {
    hud.hidden = true;
    hud.replaceChildren();
    return;
  }
  hud.hidden = false;
  hud.replaceChildren();
  const viewerId =
    viewer.combatant_id ||
    (session.current_member_id ? `pc:${session.current_member_id}` : "");
  const selfHp = Number(
    selfStatus.hp !== undefined ? selfStatus.hp : viewer.hp || 0
  );
  const selfMaxHp = Number(
    selfStatus.max_hp !== undefined ? selfStatus.max_hp : viewer.max_hp || 0
  );
  const selfFirstAidUsed = Boolean(
    selfStatus.first_aid_used !== undefined
      ? selfStatus.first_aid_used
      : viewer.first_aid_used
  );
  const locked = Boolean(state.actionSending || isGm);

  const head = document.createElement("div");
  head.className = "combat-head";
  if (active) {
    const title = document.createElement("strong");
    title.className = "combat-title";
    title.textContent = `简化回合制战斗 · 第 ${Number(combat.round || 1)} 轮`;
    const turn = document.createElement("span");
    turn.className = "combat-turn";
    const currentName = combat.current_name || "无";
    if (viewer.is_current) {
      turn.classList.add("is-current");
      turn.textContent = `你的回合 · ${currentName}`;
    } else if (String(combat.current_id || "").startsWith("pc:")) {
      turn.textContent = `等待 ${currentName} 行动`;
    } else {
      turn.textContent = `当前行动者：${currentName}`;
    }
    head.append(title, turn);
  } else {
    const title = document.createElement("strong");
    title.className = "combat-title";
    title.textContent = "角色状态";
    const turn = document.createElement("span");
    turn.className = "combat-turn";
    turn.textContent = `HP ${selfHp}/${selfMaxHp}`;
    head.append(title, turn);
  }
  hud.appendChild(head);

  if (viewerConditions.includes("死亡")) {
    const alert = document.createElement("div");
    alert.className = "combat-alert danger";
    alert.textContent = "你已死亡，无法继续行动。";
    hud.appendChild(alert);
  } else if (viewerConditions.includes("濒死")) {
    const alert = document.createElement("div");
    alert.className = "combat-alert danger";
    alert.textContent =
      "你处于濒死状态：需要队友急救，或进行 CON 死亡豁免来稳定伤势。";
    hud.appendChild(alert);
  } else if (viewerConditions.includes("昏迷")) {
    const alert = document.createElement("div");
    alert.className = "combat-alert warn";
    alert.textContent = "你处于昏迷状态，暂时无法行动。";
    hud.appendChild(alert);
  } else if (viewerConditions.includes("重伤")) {
    const alert = document.createElement("div");
    alert.className = "combat-alert warn";
    alert.textContent = "你处于重伤状态，注意生命值与急救次数。";
    hud.appendChild(alert);
  }

  const defeatedLabels = {
    dead: "已死亡",
    dying: "濒死",
    unconscious: "昏迷",
    defeated: "已倒下",
    permanent_madness: "永久疯狂",
  };
  if (active) {
  const list = document.createElement("div");
  list.className = "combat-list";
  for (const item of combat.combatants) {
    if (!item || typeof item !== "object") continue;
    const row = document.createElement("div");
    row.className = "combatant-row";
    if (item.id === combat.current_id) row.classList.add("is-current");
    if (String(item.side || "") === "foe") row.classList.add("is-foe");
    if (item.id === viewerId) row.classList.add("is-self");
    if (item.defeated) row.classList.add("is-downed");

    const top = document.createElement("div");
    top.className = "combatant-top";
    const name = document.createElement("span");
    name.className = "combatant-name";
    name.textContent = String(item.name || item.id || "未知");
    const badges = document.createElement("span");
    badges.className = "combatant-badges";
    const sideBadge = document.createElement("span");
    sideBadge.className = "combatant-tag";
    sideBadge.textContent = item.side === "foe" ? "敌方" : "我方";
    badges.appendChild(sideBadge);
    if (item.id === viewerId) {
      const selfBadge = document.createElement("span");
      selfBadge.className = "combatant-tag self";
      selfBadge.textContent = "你";
      badges.appendChild(selfBadge);
    }
    if (item.id === combat.current_id) {
      const turnBadge = document.createElement("span");
      turnBadge.className = "combatant-tag current";
      turnBadge.textContent = "当前";
      badges.appendChild(turnBadge);
    }
    const hp = Number(item.hp) || 0;
    const maxHp = Number(item.max_hp) || 0;
    const hpText = document.createElement("span");
    hpText.className = "combatant-hp";
    hpText.textContent = item.defeated
      ? `${defeatedLabels[item.defeated_reason] || "已倒下"} · HP ${hp}/${maxHp}`
      : `HP ${hp}/${maxHp}`;
    top.append(name, badges, hpText);
    row.appendChild(top);

    const bar = document.createElement("div");
    bar.className = "combat-hp-bar";
    const fill = document.createElement("div");
    fill.className = "combat-hp-fill";
    const pct = maxHp > 0 ? Math.max(0, Math.min(100, (hp / maxHp) * 100)) : 0;
    fill.style.width = `${pct}%`;
    if (String(item.side || "") === "foe") fill.classList.add("foe");
    if (item.defeated || pct <= 25) fill.classList.add("low");
    bar.appendChild(fill);
    row.appendChild(bar);

    const conditions = Array.isArray(item.conditions) ? item.conditions : [];
    if (conditions.length) {
      const chips = document.createElement("div");
      chips.className = "combatant-conditions";
      for (const condition of conditions) {
        const chip = document.createElement("span");
        chip.className = "combat-condition-chip";
        if (["死亡", "濒死", "昏迷"].includes(String(condition))) {
          chip.classList.add("danger");
        }
        chip.textContent = String(condition);
        chips.appendChild(chip);
      }
      row.appendChild(chips);
    }
    list.appendChild(row);
  }
  hud.appendChild(list);
  }

  if (isGm) return;
  const actions = document.createElement("div");
  actions.className = "combat-actions";
  const addAction = (label, text, disabled = false, title = "") => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "ghost tiny combat-action-btn";
    button.textContent = label;
    button.disabled = locked || disabled;
    if (title) button.title = title;
    button.addEventListener("click", () => {
      if (state.actionSending) return;
      if (el.input) el.input.value = text;
      sendAction(text);
    });
    actions.appendChild(button);
  };
  const viewerAlive = !viewerConditions.includes("死亡");
  const viewerDying = viewerConditions.includes("濒死");
  const viewerUnconscious = viewerConditions.includes("昏迷");
  if (viewerDying) {
    addAction("进行死亡豁免", "我努力保持清醒，进行 CON 死亡豁免。");
  } else if (viewerAlive && !viewerUnconscious) {
    if (active && viewer.is_current) {
      addAction("防御并结束回合", "我采取防御姿态，结束本回合。");
    }
    const dyingAllies = active
      ? (combat.combatants || []).filter(
          (item) =>
            item &&
            item.id !== viewerId &&
            item.side === "party" &&
            Array.isArray(item.conditions) &&
            item.conditions.includes("濒死") &&
            !item.conditions.includes("死亡") &&
            !item.conditions.includes("稳定")
        )
      : [];
    for (const ally of dyingAllies) {
      addAction(
        `急救 ${ally.name || ally.id}`,
        `我对${ally.name || ally.id}进行急救。`,
        !viewer.is_current,
        viewer.is_current ? "" : "需要轮到你的回合"
      );
    }
    if (
      !dyingAllies.length &&
      (!active || viewer.is_current) &&
      selfMaxHp > 0 &&
      selfHp < selfMaxHp &&
      !selfFirstAidUsed
    ) {
      addAction("给自己急救", "我给自己进行急救。");
    }
  }
  if (actions.childNodes.length) hud.appendChild(actions);
}

async function postBranchAction(path, body = {}) {
  if (!state.sessionId || !state.activeProfile || state.actionSending) return;
  state.actionSending = true;
  render();
  try {
    const view = await request(
      `/api/v1/rooms/${state.sessionId}/branches/${path}?profile_id=${state.activeProfile.id}`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      }
    );
    if (view) state.session = view;
    state.actionSending = false;
    render();
  } catch (error) {
    state.actionSending = false;
    render();
    showError(error.message || "新走向操作失败");
  }
}

function renderBranchPanel(session, status, isGm, isLobby) {
  if (!el.branchPanel) return;
  const blocked = status !== "playing" || isGm || isLobby;
  const branch = session.state?.dynamic_branch || {};
  const active = branch.active || null;
  const recent = Array.isArray(branch.recent) ? branch.recent : [];
  if (blocked) {
    el.branchPanel.hidden = true;
    el.branchPanel.replaceChildren();
    return;
  }
  el.branchPanel.hidden = false;
  el.branchPanel.replaceChildren();
  const storyChains = session.state?.story_chains || {};
  const chainList = Array.isArray(storyChains.chains) ? storyChains.chains : [];
  const pendingChains = chainList.filter(
    (item) => item && item.status === "generating"
  );
  if (pendingChains.length) {
    const pendingNote = document.createElement("div");
    pendingNote.className = "branch-panel-meta";
    pendingNote.textContent =
      "新故事链路异步生成中：" +
      pendingChains
        .map((item) => item.summary || "新的方向")
        .join("、");
    el.branchPanel.appendChild(pendingNote);
  }
  if (active) {
    const isNewDirection =
      active.mode === "fork" || active.mode === "ending";
    const head = document.createElement("div");
    head.className = "branch-panel-title";
    head.textContent = isNewDirection
      ? "新走向进行中（同一故事世界，不必回到原主线）"
      : "临时分支进行中（结束后返回原主线）";
    el.branchPanel.appendChild(head);
    const progress = document.createElement("div");
    progress.className = "branch-panel-meta";
    const titles = Array.isArray(active.node_titles) ? active.node_titles : [];
    progress.textContent = `${titles.join(" → ") || "生成中"} · 已行动 ${active.turns || 0} 回合 · 剩余 ${active.turns_remaining ?? "?"} 回合${
      isNewDirection
        ? ` · 续写 ${active.continuations || 0} 次 · 原主线归档 ${active.archived_count || 0} 节点`
        : ""
    }`;
    el.branchPanel.appendChild(progress);
    const facts = Array.isArray(active.branch_facts)
      ? active.branch_facts
      : [];
    if (facts.length) {
      const list = document.createElement("ul");
      list.className = "branch-panel-facts";
      facts.forEach((fact) => {
        const item = document.createElement("li");
        item.textContent = `【${fact.kind || "clue"}】${fact.title || ""}：${fact.text || ""}`;
        list.appendChild(item);
      });
      el.branchPanel.appendChild(list);
    }
    if (isNewDirection) {
      const actions = document.createElement("div");
      actions.className = "branch-panel-actions";
      const endBtn = document.createElement("button");
      endBtn.type = "button";
      endBtn.className = "ghost-btn tiny";
      endBtn.textContent = "收束为新结局";
      endBtn.disabled = Boolean(state.actionSending);
      endBtn.title = "由动态分支 Agent 生成本次新走向的结局并结束本局";
      endBtn.addEventListener("click", () => {
        if (state.actionSending) return;
        if (
          !window.confirm(
            "确认收束新走向？系统会生成本次新走向的结局并结束本局，此操作不可撤销。"
          )
        ) {
          return;
        }
        const draft = (el.input?.value || "").trim();
        void postBranchAction("end", { action: draft });
      });
      actions.appendChild(endBtn);
      const rollbackBtn = document.createElement("button");
      rollbackBtn.type = "button";
      rollbackBtn.className = "ghost-btn tiny";
      rollbackBtn.textContent = "回滚原主线";
      rollbackBtn.disabled =
        Boolean(state.actionSending) || !active.can_rollback;
      rollbackBtn.title =
        active.rollback_blocked_reason || "恢复原主线方向（仅未产生不可逆结果前可用）";
      rollbackBtn.addEventListener("click", () => {
        if (state.actionSending || !active.can_rollback) return;
        if (
          !window.confirm(
            "确认回滚新走向？将丢弃本次新走向并恢复原主线方向。"
          )
        ) {
          return;
        }
        void postBranchAction("rollback", {});
      });
      actions.appendChild(rollbackBtn);
      el.branchPanel.appendChild(actions);
    }
    return;
  }
  const actions = document.createElement("div");
  actions.className = "branch-panel-actions";
  const forkBtn = document.createElement("button");
  forkBtn.type = "button";
  forkBtn.className = "ghost-btn tiny";
  const storyChainAllowed = session.state?.story_chain_enabled === true;
  const storyChainDisabledReason =
    session.state?.story_chain_disabled_reason ||
    "当前房间设置未开启新故事链路生成，可在房间设置中开启";
  forkBtn.textContent = "开启新走向";
  forkBtn.disabled = Boolean(state.actionSending) || !storyChainAllowed;
  forkBtn.title = storyChainAllowed
    ? "在同一故事世界与状态下开启新的主线方向；原主线未走完节点归档"
    : storyChainDisabledReason;
  forkBtn.addEventListener("click", () => {
    if (state.actionSending || !storyChainAllowed) return;
    let direction = (el.input?.value || "").trim();
    if (!direction) {
      direction = (
        window.prompt("描述你想开启的新走向方向（离开当前主线）：") || ""
      ).trim();
    }
    if (!direction) return;
    if (
      !window.confirm(
        `开启新走向：\n「${direction}」\n\n离开当前主线方向，原主线未走完的节点将归档；沿用当前故事世界、角色与状态继续，不再强制返回原主线。确认开启？`
      )
    ) {
      return;
    }
    void postBranchAction("fork", { action: direction });
  });
  actions.appendChild(forkBtn);
  el.branchPanel.appendChild(actions);
  if (recent.length) {
    const last = recent[recent.length - 1];
    const note = document.createElement("div");
    note.className = "branch-panel-meta";
    const modeLabel =
      last.mode === "fork" || last.mode === "ending" ? "新走向" : "临时分支";
    const statusLabel =
      last.status === "rolled_back"
        ? "已回滚"
        : last.status === "ended"
          ? "已收束为新结局"
          : "已返回主线";
    note.textContent = `上次${modeLabel}：${statusLabel}${last.summary ? ` · ${last.summary}` : ""}`;
    el.branchPanel.appendChild(note);
  }
}

function renderEndingChoices(session, status, isGm, isLobby) {
  if (!el.endingChoices) return;
  const options = Array.isArray(session.state?.ending_choices)
    ? session.state.ending_choices
    : [];
  const blocked =
    status !== "playing" ||
    isGm ||
    isLobby ||
    state.actionSending ||
    Boolean(session.question || session.secret_thread) ||
    options.length === 0;
  if (blocked) {
    el.endingChoices.hidden = true;
    el.endingChoices.replaceChildren();
    return;
  }
  el.endingChoices.hidden = false;
  el.endingChoices.replaceChildren();
  const label = document.createElement("span");
  label.className = "ending-choices-label";
  label.textContent = "终局抉择（明确选择后才会收束结局）";
  el.endingChoices.appendChild(label);
  options.forEach((option) => {
    const text = String(option?.label || "").trim();
    if (!text) return;
    const button = document.createElement("button");
    button.type = "button";
    button.className = "ending-choice-btn ghost tiny";
    button.textContent = option.available ? text : `${text}（未满足条件）`;
    button.disabled = !option.available;
    button.title = option.available
      ? "选择这条结局路线"
      : option.reason || "尚未掌握足够线索";
    if (option.available) {
      button.addEventListener("click", () => {
        if (state.actionSending) return;
        if (el.input) el.input.value = text;
        sendAction(text, option.choice);
      });
    }
    el.endingChoices.appendChild(button);
  });
  const autoButton = document.createElement("button");
  autoButton.type = "button";
  autoButton.className = "ending-choice-btn ghost tiny";
  autoButton.textContent = "不自行选择，按当前局势默认收束";
  autoButton.title = "明确表示不选路线，由引擎按当前局势给出默认结局";
  autoButton.addEventListener("click", () => {
    if (state.actionSending) return;
    const text = "我不再另行指定终局路线，按当前局势收束。";
    if (el.input) el.input.value = text;
    sendAction(text, "__auto__");
  });
  el.endingChoices.appendChild(autoButton);
}

function renderActionSuggestions(session, status, isGm, isLobby) {
  if (!el.actionSuggestions) return;
  const payload = session.state?.action_options || {};
  const options = Array.isArray(payload.options) ? payload.options : [];
  const details = Array.isArray(payload.option_details) ? payload.option_details : [];
  const entities = Array.isArray(payload.entities) ? payload.entities : [];
  const usableEntities = entities.filter((item) => item && item.label && item.action);
  const blocked =
    status !== "playing" ||
    isGm ||
    isLobby ||
    state.actionSending ||
    Boolean(session.question || session.secret_thread) ||
    (options.length === 0 && usableEntities.length === 0);
  if (blocked) {
    el.actionSuggestions.hidden = true;
    el.actionSuggestions.replaceChildren();
    return;
  }
  el.actionSuggestions.hidden = false;
  el.actionSuggestions.replaceChildren();
  const label = document.createElement("span");
  label.className = "action-suggestions-label";
  label.textContent = "可以试试";
  label.title = payload.summary || "";
  el.actionSuggestions.appendChild(label);
  options.slice(0, 3).forEach((option, index) => {
    const text = String(option || "").trim();
    if (!text) return;
    const detail = details[index] || {};
    const chip = document.createElement("button");
    chip.type = "button";
    chip.className = "suggestion-chip ghost tiny";
    chip.textContent = text;
    chip.title = "点击直接执行，也可在输入框自由输入";
    chip.dataset.kind = String(detail.kind || "other");
    chip.addEventListener("click", () => {
      if (state.actionSending) return;
      if (el.input) el.input.value = text;
      sendAction(text, null, {
        inputType: "option",
        selectedOption: text,
        selectedIndex: index,
      });
    });
    el.actionSuggestions.appendChild(chip);
  });
  usableEntities.slice(0, 3).forEach((entity) => {
    const chip = document.createElement("button");
    chip.type = "button";
    chip.className = "suggestion-chip ghost tiny";
    chip.textContent = String(entity.label);
    chip.title = String(entity.action);
    chip.dataset.kind = String(entity.kind || "other");
    chip.addEventListener("click", () => {
      if (state.actionSending) return;
      if (el.input) el.input.value = String(entity.action);
      sendAction(String(entity.action), null, {
        inputType: "quick_action",
        selectedOption: String(entity.label),
      });
    });
    el.actionSuggestions.appendChild(chip);
  });
}

function renderQuestion(question, secretThread) {
  const active = secretThread || question;
  if (!active) {
    el.questionBanner.hidden = true;
    state.questionPromptId = null;
    state.questionStartedAt = null;
    state.questionEditCount = 0;
    return;
  }
  // 新题目/暗线出现时重置“展示 → 作答”计时；轮询重复渲染不重置。
  if (state.questionPromptId !== active.id) {
    state.questionPromptId = active.id;
    state.questionStartedAt = Date.now();
    state.questionEditCount = 0;
  }
  el.questionBanner.hidden = false;
  el.questionText.textContent = secretThread
    ? `（暗线）${secretThread.question || "暗线相关事件"}`
    : question.question || "AI 需要你做一个决定";
  el.questionOptions.replaceChildren();
  const options = [];
  for (const option of active.options || []) {
    if (!options.includes(option)) options.push(option);
  }
  if (secretThread?.suggested && !options.includes(secretThread.suggested)) {
    options.push(`建议：${secretThread.suggested}`);
  }
  options.forEach((option, index) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "ghost tiny";
    button.textContent = option;
    button.addEventListener("click", () =>
      answerQuestion(option.replace(/^建议：/, ""), {
        inputType: "option",
        selectedIndex: index,
      })
    );
    el.questionOptions.appendChild(button);
  });
  el.questionInput.placeholder = secretThread
    ? "或者直接输入你的决定（暗线私聊）…"
    : "或者直接输入你的决定…";
  el.questionInput.value = "";
}

const FEEDBACK_DIMENSIONS = [
  ["overall", "整体体验"],
  ["coherence", "故事连贯"],
  ["pacing", "节奏"],
  ["agency", "玩家能动性"],
  ["fairness", "规则公平"],
];

function renderFeedback(session) {
  if (!el.feedbackPanel) return;
  const submitted = state.feedbackSubmittedRoomId === session.session_id;
  el.feedbackPanel.hidden = !session.ended || submitted;
  if (el.feedbackPanel.hidden) return;
  el.feedbackRows.replaceChildren();
  for (const [dimension, label] of FEEDBACK_DIMENSIONS) {
    const row = document.createElement("div");
    row.className = "feedback-row";
    const name = document.createElement("span");
    name.className = "feedback-label";
    name.textContent = label;
    const scores = document.createElement("div");
    scores.className = "feedback-scores";
    for (let score = 1; score <= 5; score += 1) {
      const button = document.createElement("button");
      button.type = "button";
      button.className =
        state.feedbackScores[dimension] === score
          ? "primary tiny"
          : "ghost tiny";
      button.textContent = String(score);
      button.addEventListener("click", () => {
        state.feedbackScores[dimension] = score;
        renderFeedback(state.session);
      });
      scores.appendChild(button);
    }
    row.append(name, scores);
    el.feedbackRows.appendChild(row);
  }
}

async function submitFeedback() {
  const session = state.session;
  if (!session || !state.activeProfile) return;
  if (!state.feedbackScores.overall) {
    el.feedbackStatus.textContent = "请至少给整体体验打分";
    return;
  }
  el.feedbackSubmit.disabled = true;
  el.feedbackStatus.textContent = "提交中…";
  const comment = el.feedbackComment.value.trim();
  try {
    for (const [dimension] of FEEDBACK_DIMENSIONS) {
      const score = state.feedbackScores[dimension];
      if (!score) continue;
      await request(`/api/v1/rooms/${session.session_id}/feedback`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          profile_id: state.activeProfile.id,
          target_type: "room",
          target_id: String(session.session_id),
          dimension,
          score,
          comment: dimension === "overall" ? comment : "",
        }),
      });
    }
    state.feedbackSubmittedRoomId = session.session_id;
    state.feedbackScores = {};
    el.feedbackComment.value = "";
    el.feedbackStatus.textContent = "已记录，谢谢！";
    renderFeedback(session);
  } catch (error) {
    el.feedbackStatus.textContent = error.message;
  } finally {
    el.feedbackSubmit.disabled = false;
  }
}

async function answerQuestion(answer, meta = {}) {
  if (!state.sessionId || !state.activeProfile || !answer.trim()) return;
  const secretThread = state.session?.secret_thread;
  const question = state.session?.question;
  if (!secretThread && !question) return;
  const elapsedMs = state.questionStartedAt
    ? Math.max(0, Date.now() - state.questionStartedAt)
    : null;
  try {
    if (secretThread) {
      state.session = await request(
        `/api/v1/rooms/${state.sessionId}/secret-threads/${secretThread.id}/reply`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            profile_id: state.activeProfile.id,
            answer: answer.trim(),
          }),
        }
      );
    } else {
      state.session = await request(
        `/api/v1/rooms/${state.sessionId}/answers`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            profile_id: state.activeProfile.id,
            question_id: question.id,
            answer: answer.trim(),
            input_type: meta.inputType || "free_text",
            selected_index:
              meta.selectedIndex === undefined ? null : meta.selectedIndex,
            client_elapsed_ms: elapsedMs,
            edit_count: state.questionEditCount,
          }),
        }
      );
    }
    state.questionPromptId = null;
    state.questionStartedAt = null;
    state.questionEditCount = 0;
    render();
  } catch (error) {
    showError(error.message);
  }
}

function escapeRegExp(value) {
  return String(value).replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function appendNarrationContent(container, text, nouns) {
  const candidates = Array.from(
    new Set(
      (nouns || [])
        .map((item) => String(item || "").trim())
        .filter((item) => item.length >= 2)
    )
  ).sort((left, right) => right.length - left.length);
  if (!candidates.length || !text) {
    container.appendChild(document.createTextNode(text || ""));
    return;
  }
  let regex;
  try {
    regex = new RegExp(candidates.map(escapeRegExp).join("|"), "g");
  } catch (error) {
    container.appendChild(document.createTextNode(text));
    return;
  }
  let lastIndex = 0;
  let match;
  while ((match = regex.exec(text)) !== null) {
    if (!match[0]) {
      regex.lastIndex += 1;
      continue;
    }
    if (match.index > lastIndex) {
      container.appendChild(
        document.createTextNode(text.slice(lastIndex, match.index))
      );
    }
    const highlight = document.createElement("span");
    highlight.className = "noun-highlight";
    highlight.textContent = match[0];
    container.appendChild(highlight);
    lastIndex = match.index + match[0].length;
  }
  if (lastIndex < text.length) {
    container.appendChild(document.createTextNode(text.slice(lastIndex)));
  }
}

function renderMessages(messages, narrationNouns = []) {
  const inDiscussion = state.roomMode === "discussion";
  const session = state.session;
  const masterLabel = gmLabel(
    modeFromRuleset(String(session?.ruleset?.id || ""))
  );
  const me = (session?.members || []).find(
    (member) => member.member_id === session?.current_member_id
  );
  const isHost = me?.role === "host";
  if (!inDiscussion) trackDiceMessages(messages);
  const visible = (messages || []).filter((message) =>
    inDiscussion ? message.kind === "chat" : message.kind !== "chat"
  );
  const nearBottom =
    el.messages.scrollHeight - el.messages.scrollTop - el.messages.clientHeight <
    80;
  const firstRender = !state.messagesRendered;
  const lastMessageId = visible.length ? visible[visible.length - 1].id : 0;
  const hasNewMessage = lastMessageId !== state.lastMessageId;
  state.lastMessageId = lastMessageId;
  state.messagesRendered = true;

  el.messages.replaceChildren();
  if (!visible.length) {
    const empty = document.createElement("div");
    empty.className = "empty";
    empty.textContent = inDiscussion
      ? `还没有讨论。这里的消息只给同伴看，不会触发 ${masterLabel} 叙事。`
      : "点“开始一局”，AI 会给出背景和当前局面。";
    el.messages.appendChild(empty);
    return;
  }
  visible.forEach((message, index) => {
    const bubble = document.createElement("div");
    bubble.className = `message ${message.kind}`;
    applyChatTargetStyle(bubble, message, masterLabel);
    bubble.title = "点击记入笔记本";
    const who = document.createElement("span");
    who.className = "who";
    who.textContent = displayMessageRole(message.role, masterLabel);
    bubble.appendChild(who);
    if (message.kind === "narration") {
      appendNarrationContent(bubble, message.text, narrationNouns);
    } else {
      bubble.appendChild(document.createTextNode(message.text));
    }
    const progress = message.payload?.progress;
    if (message.kind === "narration" && progress?.label && !message.payload?.ending) {
      const badge = document.createElement("span");
      badge.className = `message-badge ${progress.status || "flavor"}`;
      badge.textContent = progress.label;
      bubble.appendChild(badge);
    }
    if (message.kind === "narration" && message.payload?.ending) {
      // 结局叙事在消息流里单独标注，避免玩家只看到底部红框提示。
      const badge = document.createElement("span");
      badge.className = "message-badge ending";
      const kind = message.payload?.ending_kind === "generated" ? "生成结局" : "预设结局";
      const title = message.payload?.ending_title
        ? `「${message.payload.ending_title}」`
        : "";
      badge.textContent = `达成结局${title} · ${kind}`;
      bubble.appendChild(badge);
      const review = document.createElement("button");
      review.type = "button";
      review.className = "ghost tiny ending-review-btn";
      review.textContent = "读完尾声 · 查看结局结算与评价";
      review.addEventListener("click", (event) => {
        event.stopPropagation();
        openEndingModal(state.session);
      });
      bubble.appendChild(review);
    }
    if (
      message.kind === "narration" &&
      message === visible[visible.length - 1] &&
      status !== "ended" &&
      !inDiscussion
    ) {
      const swipe = document.createElement("button");
      swipe.type = "button";
      swipe.className = "ghost tiny";
      swipe.textContent = "换一种写法";
      swipe.title = "保持状态与结果不变，重写这一回合的叙事";
      swipe.addEventListener("click", (event) => {
        event.stopPropagation();
        swipeLastNarration();
      });
      bubble.appendChild(swipe);
    }
    const proposalId = message.payload?.proposal_id;
    if (message.kind === "chat" && proposalId) {
      // AI 只提议，不执行；是否采纳由玩家在讨论中自行决定。
      const actions = document.createElement("div");
      actions.className = "proposal-actions";
      const badge = document.createElement("span");
      badge.className = "message-badge check";
      badge.textContent = "AI 提议 · 等待讨论";
      actions.appendChild(badge);
      bubble.appendChild(actions);
    }
    const feedbackAgent = agentFeedbackTypeForMessage(message, session);
    if (feedbackAgent) {
      appendAgentFeedbackControl(bubble, {
        agentType: feedbackAgent,
        messageId: message.id || `message-${index}`,
      });
    }
    bubble.addEventListener("click", () => {
      // 用户正在选中复制文本时不记录，避免误触。
      if (window.getSelection()?.toString()) return;
      addNotebookEntry(
        message.text,
        displayMessageRole(message.role, masterLabel)
      );
    });
    el.messages.appendChild(bubble);
  });
  // 只有首次渲染或用户本来就在底部时才跟随新消息，避免把人从上面拽下来。
  if (firstRender || (hasNewMessage && nearBottom)) {
    el.messages.scrollTop = el.messages.scrollHeight;
  }
}

// ==================== 房间笔记本 ====================

// 在对话区松开鼠标时记住选中片段，供“加入选中”按钮使用。
document.addEventListener("mouseup", () => {
  const selection = window.getSelection();
  const text = selection?.toString().trim();
  if (!text || !el.messages) return;
  if (el.messages.contains(selection.anchorNode)) {
    state.pendingSelection = text;
  }
});

function backpackEffectLabel(effect) {
  if (!effect || typeof effect !== "object") return "";
  const labels = {
    hp: "HP",
    "derived.hp": "HP",
    mp: "MP",
    "derived.mp": "MP",
    san: "SAN",
    "derived.san": "SAN",
    sanity: "理智",
    luck: "幸运",
  };
  const label = labels[effect.path] || effect.path || "属性";
  const raw = effect.value_expr ?? effect.value;
  if (raw === undefined || raw === null) return `${label} ${effect.op || ""}`.trim();
  const amount =
    typeof raw === "number"
      ? raw >= 0
        ? `+${raw}`
        : `${raw}`
      : String(raw).startsWith("-")
        ? String(raw)
        : `+${raw}`;
  return `${label} ${amount}`;
}

function renderBackpackList(target, items, emptyText) {
  if (!target) return;
  target.replaceChildren();
  if (!items.length) {
    const empty = document.createElement("p");
    empty.className = "muted backpack-empty";
    empty.textContent = emptyText;
    target.appendChild(empty);
    return;
  }
  for (const item of items) {
    const card = document.createElement("article");
    card.className = `backpack-item ${item.container}`;
    card.dataset.itemId = String(item.id);
    card.draggable = item.container === "personal";
    card.title = "双击使用";

    const head = document.createElement("div");
    head.className = "backpack-item-head";
    const name = document.createElement("strong");
    name.textContent = item.name || "未命名道具";
    const tag = document.createElement("span");
    tag.className = `backpack-tag ${item.container}`;
    tag.textContent = item.container === "public" ? "公共" : "个人";
    const uses = document.createElement("span");
    uses.className = "muted";
    uses.textContent =
      item.uses_remaining === null || item.uses_remaining === undefined
        ? "无次数限制"
        : `剩余 ${item.uses_remaining} 次`;
    head.append(name, tag, uses);

    const desc = document.createElement("p");
    desc.className = "backpack-desc";
    desc.textContent = item.description || "";

    const effects = (item.effects || [])
      .map(backpackEffectLabel)
      .filter(Boolean);
    const effectLine = document.createElement("p");
    effectLine.className = "backpack-effects muted";
    effectLine.textContent = effects.length ? `效果：${effects.join("；")}` : "";

    const ownerLine = document.createElement("p");
    ownerLine.className = "backpack-owner muted";
    ownerLine.textContent = item.owner_name ? `归属：${item.owner_name}` : "";

    const actions = document.createElement("div");
    actions.className = "backpack-actions";
    const use = document.createElement("button");
    use.type = "button";
    use.className = "primary tiny";
    use.dataset.action = "use";
    use.dataset.itemId = String(item.id);
    use.textContent = "使用";
    actions.appendChild(use);
    if (item.container === "personal") {
      const share = document.createElement("button");
      share.type = "button";
      share.className = "ghost tiny";
      share.dataset.action = "share";
      share.dataset.itemId = String(item.id);
      share.textContent = "公开";
      actions.appendChild(share);
      const deposit = document.createElement("button");
      deposit.type = "button";
      deposit.className = "ghost tiny";
      deposit.dataset.action = "deposit";
      deposit.dataset.itemId = String(item.id);
      deposit.textContent = "存入仓库";
      actions.appendChild(deposit);
      const discard = document.createElement("button");
      discard.type = "button";
      discard.className = "ghost tiny";
      discard.dataset.action = "discard";
      discard.dataset.itemId = String(item.id);
      discard.textContent = "丢弃";
      actions.appendChild(discard);
    }

    card.append(head, desc, effectLine, ownerLine, actions);
    target.appendChild(card);
  }
}

function renderBackpack(items, capacity = undefined) {
  state.backpack = Array.isArray(items) ? items : [];
  if (capacity !== undefined) state.backpackCapacity = capacity;
  const currentCapacity = state.backpackCapacity;
  const allPlayers = state.backpackAllPlayers && state.backpackIsHost;
  if (el.backpackCapacity) {
    if (!currentCapacity) {
      el.backpackCapacity.textContent = "";
    } else if (allPlayers) {
      el.backpackCapacity.textContent = `个人上限 ${currentCapacity.personal_limit}/人 · 公共无上限`;
    } else {
      el.backpackCapacity.textContent = `个人 ${currentCapacity.personal_used}/${currentCapacity.personal_limit} · 公共无上限`;
    }
  }
  const query = state.backpackQuery.trim().toLowerCase();
  const publicItems = state.backpack.filter(
    (item) =>
      item.container === "public" &&
      (!query ||
        `${item.name || ""} ${item.description || ""}`
          .toLowerCase()
          .includes(query))
  );
  const personalItems = state.backpack.filter(
    (item) => item.container === "personal"
  );
  if (el.backpackPublicTitle) {
    el.backpackPublicTitle.textContent = "公共背包";
  }
  if (el.backpackPersonalTitle) {
    el.backpackPersonalTitle.textContent = allPlayers
      ? "全队个人道具"
      : "我的背包";
  }
  renderBackpackList(
    el.backpackPublic,
    publicItems,
    query ? "没有匹配的公共道具" : "暂无公共道具"
  );
  renderBackpackList(
    el.backpackPersonal,
    personalItems,
    allPlayers ? "全队暂无个人道具" : "背包是空的"
  );
}

function setBackpackStatus(text) {
  if (!el.backpackStatus) return;
  el.backpackStatus.textContent = text || "";
  if (state.backpackTimer) clearTimeout(state.backpackTimer);
  if (text) {
    state.backpackTimer = setTimeout(() => {
      if (el.backpackStatus) el.backpackStatus.textContent = "";
    }, 4000);
  }
}

async function loadBackpack() {
  if (!state.sessionId || !state.session || !state.activeProfile) return;
  if (state.session.status === "lobby") {
    renderBackpack([], null);
    return;
  }
  try {
    const allPlayers = state.backpackAllPlayers && state.backpackIsHost;
    const data = await request(
      `/api/v1/rooms/${state.sessionId}/items?profile_id=${state.activeProfile.id}${
        allPlayers ? "&all_players=true" : ""
      }`
    );
    renderBackpack(data.items || [], data.capacity || null);
  } catch (error) {
    // 未开局或后端暂不可用时保持空背包，不打断主流程。
    renderBackpack([]);
  }
}

async function useBackpackItem(itemId) {
  if (state.backpackBusy || !state.sessionId) return;
  state.backpackBusy = true;
  try {
    const result = await request(
      `/api/v1/rooms/${state.sessionId}/items/${itemId}/use?profile_id=${state.activeProfile.id}`,
      { method: "POST" }
    );
    const applied = result?.effect?.applied?.[0];
    setBackpackStatus(
      applied?.display_after ? `使用成功：${applied.display_after}` : "使用成功"
    );
    await refresh();
  } catch (error) {
    showError(error.message);
    await loadBackpack();
  } finally {
    state.backpackBusy = false;
  }
}

async function shareBackpackItem(itemId) {
  if (state.backpackBusy || !state.sessionId) return;
  state.backpackBusy = true;
  try {
    await request(
      `/api/v1/rooms/${state.sessionId}/items/${itemId}/share?profile_id=${state.activeProfile.id}`,
      { method: "POST" }
    );
    setBackpackStatus("已公开到公共背包");
    await refresh();
  } catch (error) {
    showError(error.message);
    await loadBackpack();
  } finally {
    state.backpackBusy = false;
  }
}

async function discardBackpackItem(itemId) {
  if (!state.sessionId) return;
  if (!window.confirm("确定丢弃这个道具？丢弃后不可撤销。")) return;
  try {
    await request(
      `/api/v1/rooms/${state.sessionId}/items/${itemId}/discard?profile_id=${state.activeProfile.id}`,
      { method: "POST" }
    );
    setBackpackStatus("已丢弃");
    await refresh();
  } catch (error) {
    showError(error.message);
    await loadBackpack();
  }
}

async function depositBackpackItem(itemId) {
  if (!state.sessionId || !state.activeProfile) return;
  try {
    await request("/api/v1/me/warehouse/deposit", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        room_id: state.sessionId,
        profile_id: state.activeProfile.id,
        item_id: itemId,
      }),
    });
    setBackpackStatus("已存入背包");
    await refresh();
    await loadAccountBackpack();
    await loadWarehouse();
    await loadWarehouseHistory();
  } catch (error) {
    showError(error.message);
    await loadBackpack();
  }
}

async function withdrawWarehouseItem(warehouseItemId) {
  if (
    !state.sessionId ||
    !state.session ||
    state.session.status !== "playing"
  ) {
    showToast("请先进入进行中的房间");
    return;
  }
  try {
    await request(
      `/api/v1/me/warehouse/${warehouseItemId}/withdraw`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          room_id: state.sessionId,
          profile_id: state.activeProfile.id,
        }),
      }
    );
    setBackpackStatus("已带入房间");
    showToast("已带入当前房间");
    await loadWarehouse();
    await loadAccountBackpack();
    await loadWarehouseHistory();
    await refresh();
  } catch (error) {
    showError(error.message);
  }
}

function bindBackpackEvents() {
  el.backpackScopeBtn?.addEventListener("click", () => {
    state.backpackAllPlayers = !state.backpackAllPlayers;
    el.backpackScopeBtn.textContent = state.backpackAllPlayers
      ? "我的"
      : "全队";
    loadBackpack();
  });
  el.backpackSearch?.addEventListener("input", () => {
    state.backpackQuery = el.backpackSearch.value;
    renderBackpack(state.backpack, state.backpackCapacity);
  });
  el.backpackTrash?.addEventListener("dragover", (event) => {
    event.preventDefault();
    el.backpackTrash.classList.add("dragover");
  });
  el.backpackTrash?.addEventListener("dragleave", () => {
    el.backpackTrash.classList.remove("dragover");
  });
  el.backpackTrash?.addEventListener("drop", (event) => {
    event.preventDefault();
    el.backpackTrash.classList.remove("dragover");
    el.backpackTrash.hidden = true;
    const itemId = Number(event.dataTransfer?.getData("text/plain"));
    if (itemId) discardBackpackItem(itemId);
  });
  const roots = [el.backpackPublic, el.backpackPersonal].filter(Boolean);
  for (const root of roots) {
    root.addEventListener("dblclick", (event) => {
      if (event.target.closest("button")) return;
      const card = event.target.closest("[data-item-id]");
      if (card) useBackpackItem(Number(card.dataset.itemId));
    });
    root.addEventListener("click", (event) => {
      const button = event.target.closest("button[data-action]");
      if (!button) return;
      const itemId = Number(button.dataset.itemId);
      if (button.dataset.action === "use") useBackpackItem(itemId);
      if (button.dataset.action === "discard") discardBackpackItem(itemId);
      if (button.dataset.action === "deposit") depositBackpackItem(itemId);
      if (button.dataset.action === "share") shareBackpackItem(itemId);
    });
    root.addEventListener("dragstart", (event) => {
      const card = event.target.closest("[data-item-id]");
      if (!card || !card.draggable || !event.dataTransfer) return;
      event.dataTransfer.setData("text/plain", card.dataset.itemId);
      event.dataTransfer.effectAllowed = "move";
      card.classList.add("dragging");
      if (el.backpackTrash) el.backpackTrash.hidden = false;
    });
    root.addEventListener("dragend", (event) => {
      const card = event.target.closest("[data-item-id]");
      if (card) card.classList.remove("dragging");
      if (el.backpackTrash) {
        el.backpackTrash.hidden = true;
        el.backpackTrash.classList.remove("dragover");
      }
    });
  }
}

function notebookStorageKey() {
  if (!state.sessionId || !state.activeProfile) return "";
  return `trpg:notebook:${state.activeProfile.slot}:${state.sessionId}:${state.activeProfile.id}`;
}

function loadNotebook() {
  state.notebookKey = notebookStorageKey();
  state.notebook = [];
  state.pendingSelection = "";
  if (state.notebookKey) {
    try {
      const raw = localStorage.getItem(state.notebookKey);
      const parsed = raw ? JSON.parse(raw) : [];
      if (Array.isArray(parsed)) {
        state.notebook = parsed.filter(
          (entry) => entry && typeof entry.text === "string"
        );
      }
    } catch {
      state.notebook = [];
    }
  }
  renderNotebook();
}

function saveNotebook() {
  if (!state.notebookKey) return;
  try {
    localStorage.setItem(state.notebookKey, JSON.stringify(state.notebook));
    if (el.notebookStatus) el.notebookStatus.textContent = "已保存到本机";
  } catch {
    if (el.notebookStatus) el.notebookStatus.textContent = "浏览器存储不可用";
  }
}

function renderNotebook() {
  if (!el.notebookList) return;
  el.notebookList.replaceChildren();
  if (!state.notebook.length) {
    const empty = document.createElement("div");
    empty.className = "empty";
    empty.textContent = "还没有笔记。点击对话气泡，或在上方输入。";
    el.notebookList.appendChild(empty);
    return;
  }
  for (const entry of state.notebook) {
    const card = document.createElement("article");
    card.className = "notebook-entry";
    const header = document.createElement("header");
    const meta = document.createElement("span");
    const time = entry.createdAt
      ? new Date(entry.createdAt).toLocaleTimeString("zh-CN", {
          hour: "2-digit",
          minute: "2-digit",
        })
      : "";
    meta.textContent = [entry.source, time].filter(Boolean).join(" · ");
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "ghost";
    remove.textContent = "删除";
    remove.addEventListener("click", () => deleteNotebookEntry(entry.id));
    header.append(meta, remove);
    const body = document.createElement("p");
    body.textContent = entry.text;
    card.append(header, body);
    el.notebookList.appendChild(card);
  }
}

function addNotebookEntry(text, source = "") {
  const cleaned = String(text || "").trim();
  if (!cleaned) return;
  state.notebook.unshift({
    id: `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 7)}`,
    text: cleaned,
    source: String(source || ""),
    createdAt: new Date().toISOString(),
  });
  saveNotebook();
  renderNotebook();
  showToast("已记入笔记本");
}

function deleteNotebookEntry(id) {
  state.notebook = state.notebook.filter((entry) => entry.id !== id);
  saveNotebook();
  renderNotebook();
}

function showToast(text) {
  if (!el.toast) return;
  el.toast.textContent = text;
  el.toast.hidden = false;
  requestAnimationFrame(() => el.toast.classList.add("show"));
  clearTimeout(state.toastTimer);
  state.toastTimer = setTimeout(() => {
    el.toast.classList.remove("show");
    setTimeout(() => {
      el.toast.hidden = true;
    }, 220);
  }, 1600);
}

// ==================== 检定骰子动画 ====================

function setRoomMode(mode) {
  state.roomMode = mode === "discussion" ? "discussion" : "action";
  if (el.tabAction) {
    el.tabAction.classList.toggle("active", state.roomMode === "action");
    el.tabAction.setAttribute(
      "aria-selected",
      state.roomMode === "action" ? "true" : "false"
    );
  }
  if (el.tabDiscussion) {
    el.tabDiscussion.classList.toggle("active", state.roomMode === "discussion");
    el.tabDiscussion.setAttribute(
      "aria-selected",
      state.roomMode === "discussion" ? "true" : "false"
    );
  }
  render();
}

function setupMic() {
  const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  state.micSupported = Boolean(Recognition);
  if (!Recognition) {
    if (el.micBtn) {
      el.micBtn.title = "当前浏览器不支持语音输入；按钮仅切换开麦状态";
    }
    return;
  }
  const recognition = new Recognition();
  recognition.lang = "zh-CN";
  recognition.continuous = true;
  recognition.interimResults = true;
  recognition.onresult = (event) => {
    let text = "";
    for (let index = event.resultIndex; index < event.results.length; index += 1) {
      if (event.results[index].isFinal) {
        text += event.results[index][0].transcript;
      }
    }
    if (!text || !el.discussionInput) return;
    // 语音结果只追加到讨论输入框；不切换标签，也不打断行动。
    const prefix = el.discussionInput.value && !el.discussionInput.value.endsWith(" ")
      ? " "
      : "";
    el.discussionInput.value = `${el.discussionInput.value}${prefix}${text}`;
  };
  recognition.onend = () => {
    // 持续开麦：浏览器自动结束识别时，只要开关仍开着就重新开始。
    if (!state.micOpen) return;
    try {
      recognition.start();
    } catch {
      // 已在运行时忽略。
    }
  };
  recognition.onerror = () => {
    // 权限/网络错误不自动关麦；用户可再次点击关闭。
  };
  state.micRecognition = recognition;
}

function updateMicButton() {
  if (!el.micBtn) return;
  el.micBtn.classList.toggle("active", state.micOpen);
  el.micBtn.setAttribute("aria-pressed", state.micOpen ? "true" : "false");
  el.micBtn.title = state.micOpen
    ? "正在开麦：持续语音输入桌聊（再点一次关闭）"
    : "开麦：持续语音输入桌聊（再点一次关闭）";
}

function toggleMic() {
  state.micOpen = !state.micOpen;
  if (state.micOpen) {
    if (state.micRecognition) {
      try {
        state.micRecognition.start();
      } catch {
        // 已经在识别中。
      }
    }
  } else if (state.micRecognition) {
    try {
      state.micRecognition.stop();
    } catch {
      // 已停止。
    }
  }
  updateMicButton();
}

function stopMic() {
  state.micOpen = false;
  if (state.micRecognition) {
    try {
      state.micRecognition.stop();
    } catch {
      // 已停止。
    }
  }
  updateMicButton();
}

async function rejoinParty() {
  if (!state.sessionId || !state.activeProfile) return;
  try {
    state.session = await request(
      `/api/v1/rooms/${state.sessionId}/rejoin?profile_id=${state.activeProfile.id}`,
      { method: "POST" }
    );
    render();
  } catch (error) {
    showError(error.message || "归队失败");
  }
}

async function sendDiscussion(text) {
  const content = String(text || "").trim();
  if (!content || !state.sessionId || !state.activeProfile) return;
  try {
    const target = el.discussionTarget?.value || "all";
    const path =
      target === "kp"
        ? `/api/v1/rooms/${state.sessionId}/kp-chat`
        : target.startsWith("ai:")
          ? `/api/v1/rooms/${state.sessionId}/ai-chat`
          : `/api/v1/rooms/${state.sessionId}/discussion`;
    const body =
      target === "kp"
        ? { profile_id: state.activeProfile.id, text: content }
        : target.startsWith("ai:")
          ? {
              profile_id: state.activeProfile.id,
              member_id: Number(target.slice(3)),
              text: content,
            }
          : { profile_id: state.activeProfile.id, text: content };
    state.session = await request(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (el.discussionInput) el.discussionInput.value = "";
    render();
  } catch (error) {
    showError(error.message || "发送讨论失败");
  }
}

function resetRoomUi(loadNotes = true) {
  stopMic();
  state.soloAction = false;
  state.splitScenes = [];
  state.sceneTokenPositions = {};
  state.mapViewTouched = false;
  state.roomMode = "action";
  state.waitingSelectedMemberId = null;
  state.waitingPreview = null;
  resetDiceTracker();
  state.lastMessageId = 0;
  state.messagesRendered = false;
  state.notebook = [];
  state.notebookKey = "";
  state.gmAssistMessages = [];
  state.gmAssistSessionId = null;
  state.feedbackScores = {};
  state.feedbackSubmittedRoomId = null;
  state.agentMessageFeedback = {};
  state.actionStartedAt = null;
  state.actionEditCount = 0;
  state.questionPromptId = null;
  state.questionStartedAt = null;
  state.questionEditCount = 0;
  if (loadNotes && state.sessionId && state.activeProfile) {
    loadNotebook();
  } else {
    renderNotebook();
  }
}

function resetDiceTracker() {
  state.diceEpoch += 1;
  state.seenDice = new Set();
  state.diceInitialized = false;
  state.diceQueue = [];
  state.diceBusy = false;
  for (const animation of state.diceActiveAnimations) {
    try {
      animation.cancel();
    } catch {
      // 动画已结束或已被取消，忽略。
    }
  }
  state.diceActiveAnimations = [];
  if (!el.diceOverlay) return;
  el.diceOverlay.hidden = true;
  el.diceCaption.classList.remove(
    "show",
    "success",
    "failure",
    "critical-success",
    "critical-failure"
  );
  el.diceCaption.replaceChildren();
  el.diceShadow.style.opacity = "0";
  el.diceToken.style.opacity = "1";
  el.diceToken.classList.remove("pair");
  el.diceOverlay.classList.remove("pair");
}

function trackDiceMessages(messages) {
  const diceMessages = messages.filter((message) => message.kind === "dice");
  if (!state.diceInitialized) {
    // 首次进入房间时，已有检定直接视为历史记录，不重播动画。
    state.diceInitialized = true;
    for (const message of diceMessages) state.seenDice.add(message.id);
    return;
  }
  let queued = false;
  for (const message of diceMessages) {
    if (state.seenDice.has(message.id)) continue;
    state.seenDice.add(message.id);
    state.diceQueue.push(message);
    queued = true;
  }
  if (queued && !state.diceBusy) runDiceQueue();
}

async function runDiceQueue() {
  if (state.diceBusy) return;
  const epoch = state.diceEpoch;
  state.diceBusy = true;
  while (state.diceQueue.length && epoch === state.diceEpoch) {
    const message = state.diceQueue.shift();
    await animateDiceMessage(message, epoch);
  }
  if (epoch !== state.diceEpoch) return;
  state.diceBusy = false;
  el.diceOverlay.hidden = true;
  el.diceCaption.classList.remove("show");
}

function diceFaceValues(value, isD20) {
  if (isD20) return [String(value)];
  // CoC 的 d100 用两枚 d10 表示：十位 + 个位；100 显示为 00。
  return [String(Math.floor(value / 10) % 10), String(value % 10)];
}

function randomDiceFaceValues(isD20) {
  if (isD20) return [String(1 + Math.floor(Math.random() * 20))];
  return [
    String(Math.floor(Math.random() * 10)),
    String(Math.floor(Math.random() * 10)),
  ];
}

function applyDiceFaceValues(nodes, values) {
  nodes.forEach((node, index) => {
    node.textContent = values[index] ?? "0";
  });
}

async function animateDiceMessage(message, epoch) {
  if (epoch !== state.diceEpoch || !el.diceOverlay) return;
  const isD20 = (state.session?.ruleset?.id || "") === "dnd5e_srd";
  const payload = message.payload || {};
  const finalValue = diceRollFromMessage(message, isD20);
  const outcome = diceOutcomeMeta(payload, message.text || "");
  const kindLabels = {
    skill: "技能检定",
    sanity: "理智检定",
    opposed: "对抗检定",
    attack: "攻击检定",
    save: "豁免检定",
  };
  const kindLabel = kindLabels[payload.kind] || "检定";

  el.diceToken.classList.toggle("pair", !isD20);
  el.diceOverlay.classList.toggle("pair", !isD20);
  el.diceFace.innerHTML = diceSvgMarkup(isD20);
  const valueNodes = Array.from(el.diceFace.querySelectorAll(".dice-value"));
  if (!valueNodes.length) return;
  applyDiceFaceValues(valueNodes, randomDiceFaceValues(isD20));
  el.diceCaption.replaceChildren();
  const title = document.createElement("span");
  title.className = "dice-title";
  const targetValue = Number(payload.target);
  title.textContent = `${isD20 ? "D20" : "D100 · 2×D10"} · ${kindLabel}${
    Number.isFinite(targetValue)
      ? ` · 掷出 ${finalValue} / 目标 ${targetValue}`
      : ""
  }${outcome.label ? ` · ${outcome.label}` : ""}`;
  const body = document.createElement("span");
  body.textContent = message.text || "检定完成";
  el.diceCaption.append(title, body);
  el.diceCaption.classList.remove(
    "show",
    "success",
    "failure",
    "critical-success",
    "critical-failure"
  );
  if (outcome.className) el.diceCaption.classList.add(outcome.className);
  el.diceOverlay.hidden = false;
  el.diceToken.style.opacity = "1";
  el.diceShadow.style.opacity = "0";

  const reducedMotion = window.matchMedia(
    "(prefers-reduced-motion: reduce)"
  ).matches;
  if (reducedMotion) {
    applyDiceFaceValues(valueNodes, diceFaceValues(finalValue, isD20));
    el.diceShadow.style.opacity = ".55";
    el.diceCaption.classList.add("show");
    // 停留更久，让玩家看清最终点数与目标。
    await wait(3200);
    if (epoch !== state.diceEpoch) return;
    el.diceCaption.classList.remove("show");
    el.diceOverlay.hidden = true;
    return;
  }

  const duration = 2200;
  const fromX =
    (Math.random() < 0.5 ? -1 : 1) *
    window.innerWidth *
    (0.55 + Math.random() * 0.25);
  const fromY = -window.innerHeight * (0.65 + Math.random() * 0.25);
  const flight = el.diceToken.animate(
    [
      {
        offset: 0,
        opacity: 0,
        transform: `translate3d(${fromX}px, ${fromY}px, 0) rotateX(-880deg) rotateY(680deg) rotateZ(-140deg) scale(.32)`,
      },
      { offset: 0.1, opacity: 1 },
      {
        offset: 0.55,
        transform:
          "translate3d(0, 0, 0) rotateX(0deg) rotateY(0deg) rotateZ(0deg) scale(1.08)",
      },
      {
        offset: 0.62,
        transform:
          "translate3d(0, -9vh, 0) rotateX(20deg) rotateY(-12deg) rotateZ(4deg) scale(.96)",
      },
      {
        offset: 0.7,
        transform:
          "translate3d(0, 0, 0) rotateX(0deg) rotateY(0deg) rotateZ(0deg) scale(1.04)",
      },
      {
        offset: 0.77,
        transform:
          "translate3d(0, -3.2vh, 0) rotateX(7deg) rotateY(-4deg) rotateZ(-2deg) scale(.99)",
      },
      {
        offset: 0.84,
        transform:
          "translate3d(0, 0, 0) rotateX(0deg) rotateY(0deg) rotateZ(0deg) scale(1)",
      },
      {
        offset: 1,
        transform:
          "translate3d(0, 0, 0) rotateX(0deg) rotateY(0deg) rotateZ(0deg) scale(1)",
      },
    ],
    { duration, easing: "cubic-bezier(.18,.82,.28,1)" }
  );
  const shadow = el.diceShadow.animate(
    [
      { offset: 0, opacity: 0, transform: "translate(-50%, 0) scale(.35)" },
      { offset: 0.55, opacity: 0.55, transform: "translate(-50%, 0) scale(1)" },
      { offset: 0.62, opacity: 0.35, transform: "translate(-50%, 0) scale(.78)" },
      { offset: 0.7, opacity: 0.62, transform: "translate(-50%, 0) scale(1.03)" },
      { offset: 0.8, opacity: 0.52, transform: "translate(-50%, 0) scale(.9)" },
      { offset: 1, opacity: 0.55, transform: "translate(-50%, 0) scale(1)" },
    ],
    { duration, easing: "ease-out" }
  );
  state.diceActiveAnimations.push(flight, shadow);
  const tumble = setInterval(() => {
    if (epoch !== state.diceEpoch) return;
    applyDiceFaceValues(valueNodes, randomDiceFaceValues(isD20));
  }, 65);

  await wait(duration * 0.56);
  clearInterval(tumble);
  if (epoch !== state.diceEpoch) return;
  applyDiceFaceValues(valueNodes, diceFaceValues(finalValue, isD20));
  el.diceShadow.style.opacity = ".55";
  el.diceCaption.classList.add("show");
  playDiceClack(0.9);
  for (const [delay, strength] of [
    [110, 0.6],
    [240, 0.4],
  ]) {
    setTimeout(() => {
      if (epoch === state.diceEpoch) playDiceClack(strength);
    }, delay);
  }

  // 最终点数停留时间：比动画本身稍长，避免玩家还没看清就消失。
  await wait(duration * 0.3 + 3000);
  if (epoch !== state.diceEpoch) return;
  el.diceCaption.classList.remove("show");
  const fade = el.diceToken.animate(
    [
      { opacity: 1, transform: "translate3d(0, 0, 0) scale(1)" },
      { opacity: 0, transform: "translate3d(0, -8px, 0) scale(.88)" },
    ],
    { duration: 320, easing: "ease-in", fill: "forwards" }
  );
  state.diceActiveAnimations.push(fade);
  await fade.finished.catch(() => {});
  if (epoch !== state.diceEpoch) return;
  el.diceOverlay.hidden = true;
  el.diceToken.style.opacity = "1";
  el.diceShadow.style.opacity = "0";
  el.diceCaption.replaceChildren();
  for (const animation of state.diceActiveAnimations) {
    try {
      animation.cancel();
    } catch {
      // 已取消。
    }
  }
  state.diceActiveAnimations = [];
}

function diceSvgMarkup(isD20) {
  if (isD20) {
    return `
      <div class="dice-die">
        <svg viewBox="0 0 120 120" aria-hidden="true">
          <defs>
            <linearGradient id="diceGold" x1="0" y1="0" x2="1" y2="1">
              <stop offset="0" stop-color="#fff2c9"/>
              <stop offset=".38" stop-color="#e7c47a"/>
              <stop offset=".72" stop-color="#ba8b3d"/>
              <stop offset="1" stop-color="#76501d"/>
            </linearGradient>
            <linearGradient id="diceFace" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0" stop-color="rgba(255,255,255,.3)"/>
              <stop offset="1" stop-color="rgba(90,58,20,.18)"/>
            </linearGradient>
          </defs>
          <polygon points="63,7 112,33 112,95 63,121 14,95 14,33" fill="#5b3f16" opacity=".55"/>
          <polygon points="60,3 109,29 109,91 60,117 11,91 11,29" fill="url(#diceGold)" stroke="#5b3f16" stroke-width="2.2"/>
          <polygon points="60,22 92,72 60,105 28,72" fill="url(#diceFace)" stroke="rgba(83,55,19,.45)" stroke-width="1.2"/>
          <path d="M60 3 L60 22 M109 29 L92 72 M109 91 L60 105 M60 117 L60 105 M11 91 L28 72 M11 29 L60 22" fill="none" stroke="rgba(83,55,19,.48)" stroke-width="1.3"/>
          <polygon points="60,22 76,47 60,58 44,47" fill="rgba(255,255,255,.12)"/>
          <text class="dice-value" x="60" y="71" text-anchor="middle" font-size="31" fill="#2b1b06">20</text>
        </svg>
      </div>`;
  }
  return `<div class="dice-pair">${d10SvgMarkup("A", "十位")}${d10SvgMarkup(
    "B",
    "个位"
  )}</div>`;
}

function d10SvgMarkup(suffix, label) {
  return `
    <div class="dice-die">
      <svg viewBox="0 0 120 120" aria-hidden="true">
        <defs>
          <linearGradient id="diceGold${suffix}" x1="0" y1="0" x2="1" y2="1">
            <stop offset="0" stop-color="#fff2c9"/>
            <stop offset=".36" stop-color="#e7c47a"/>
            <stop offset=".7" stop-color="#b38536"/>
            <stop offset="1" stop-color="#6d4a1b"/>
          </linearGradient>
          <linearGradient id="diceFace${suffix}" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0" stop-color="rgba(255,255,255,.28)"/>
            <stop offset="1" stop-color="rgba(90,58,20,.2)"/>
          </linearGradient>
        </defs>
        <polygon points="63,7 116,46 96,117 30,117 10,46" fill="#5b3f16" opacity=".55"/>
        <polygon points="60,3 113,42 93,113 27,113 7,42" fill="url(#diceGold${suffix})" stroke="#5b3f16" stroke-width="2.2"/>
        <polygon points="60,15 96,47 81,98 39,98 24,47" fill="url(#diceFace${suffix})" stroke="rgba(83,55,19,.4)" stroke-width="1.1"/>
        <path d="M60 3 L60 62 M113 42 L60 62 M93 113 L60 62 M27 113 L60 62 M7 42 L60 62" fill="none" stroke="rgba(83,55,19,.46)" stroke-width="1.2"/>
        <text class="dice-value" x="60" y="71" text-anchor="middle" font-size="38" fill="#2b1b06">0</text>
        <text x="60" y="105" text-anchor="middle" font-size="8" letter-spacing="1.5" fill="#5b3f16">${label}</text>
      </svg>
    </div>`;
}

function diceRollFromMessage(message, isD20) {
  const max = isD20 ? 20 : 100;
  const clamp = (value) => Math.max(1, Math.min(max, Math.floor(value)));
  const payload = message.payload || {};
  const payloadRoll = Number(payload.roll);
  if (Number.isFinite(payloadRoll) && payloadRoll > 0) return clamp(payloadRoll);
  const text = message.text || "";
  const patterns = isD20
    ? [/d20\s*=\s*(\d+)/i, /掷出\s*(\d+)/, /(\d+)\s*\+/]
    : [/掷出\s*(\d+)/, /(\d+)\s*\/\s*/];
  for (const pattern of patterns) {
    const match = text.match(pattern);
    if (match) return clamp(Number(match[1]));
  }
  return clamp(1 + Math.random() * max);
}

function diceOutcomeMeta(payload, text) {
  const labels = {
    critical_success: "大成功",
    success: "成功",
    failure: "失败",
    critical_failure: "大失败",
  };
  let stateKey = payload.state;
  if (!stateKey && /大失败/.test(text)) stateKey = "critical_failure";
  if (!stateKey && /大成功/.test(text)) stateKey = "critical_success";
  if (!stateKey && /失败/.test(text)) stateKey = "failure";
  if (!stateKey && /成功/.test(text)) stateKey = "success";
  const className = stateKey ? stateKey.replace("_", "-") : "";
  return { className, label: labels[stateKey] || "" };
}

let diceAudioContext = null;

function playDiceClack(strength = 1) {
  try {
    const AudioContext = window.AudioContext || window.webkitAudioContext;
    if (!AudioContext) return;
    diceAudioContext = diceAudioContext || new AudioContext();
    if (diceAudioContext.state === "suspended") diceAudioContext.resume();
    const now = diceAudioContext.currentTime;
    const oscillator = diceAudioContext.createOscillator();
    const gain = diceAudioContext.createGain();
    oscillator.type = "triangle";
    oscillator.frequency.setValueAtTime(210 + Math.random() * 130, now);
    oscillator.frequency.exponentialRampToValueAtTime(75, now + 0.075);
    gain.gain.setValueAtTime(0.0001, now);
    gain.gain.exponentialRampToValueAtTime(0.055 * strength, now + 0.006);
    gain.gain.exponentialRampToValueAtTime(0.0001, now + 0.12);
    oscillator.connect(gain);
    gain.connect(diceAudioContext.destination);
    oscillator.start(now);
    oscillator.stop(now + 0.13);
  } catch {
    // 浏览器限制音频时静默降级。
  }
}

function wait(milliseconds) {
  return new Promise((resolve) => setTimeout(resolve, milliseconds));
}

// ---- 动态角色面板：只按后端 PanelSpec 的 kind 渲染 ----

function renderPanel(panel, target = el.character) {
  target.replaceChildren();
  const title = document.createElement("h4");
  title.textContent = panel.title || "角色";
  target.appendChild(title);

  for (const section of panel.sections || []) {
    const heading = document.createElement("h5");
    heading.textContent = section.title || "";
    target.appendChild(heading);

    if (section.kind === "table") {
      renderTable(section.rows || [], target);
      continue;
    }
    for (const field of section.fields || []) {
      renderField(field, target);
    }
  }
}

function renderField(field, target = el.character) {
  if (!field || field.kind === "hidden") return;
  if (field.kind === "text") {
    const text = document.createElement("p");
    text.className = "field-text";
    text.textContent = String(field.value ?? "");
    target.appendChild(text);
    return;
  }
  if (field.kind === "list") {
    const list = document.createElement("ul");
    for (const item of field.value || []) {
      const li = document.createElement("li");
      li.textContent = String(item);
      list.appendChild(li);
    }
    target.appendChild(list);
    return;
  }
  if (field.kind === "tags") {
    const wrap = document.createElement("div");
    wrap.className = "chips";
    for (const item of field.value || []) {
      const chip = document.createElement("span");
      chip.className = "chip";
      chip.textContent = String(item);
      wrap.appendChild(chip);
    }
    target.appendChild(wrap);
    return;
  }
  if (field.kind === "resource") {
    addResource(field, target);
    return;
  }
  if (field.kind === "traits") {
    renderTraits(field.value || [], target);
    return;
  }
  addRow(field.label || field.id, formatValue(field), target);
}

function renderTraits(traits, target = el.character) {
  if (!traits.length) {
    const empty = document.createElement("p");
    empty.className = "field-text";
    empty.textContent = "暂无特质";
    target.appendChild(empty);
    return;
  }
  const wrap = document.createElement("div");
  wrap.className = "trait-list";
  for (const trait of traits) {
    const card = document.createElement("div");
    card.className = `trait-card trait-${trait.scope_type || "event"}`;
    const icon = document.createElement("span");
    icon.className = "trait-icon";
    icon.textContent =
      trait.scope_type === "permanent"
        ? "◆"
        : trait.scope_type === "adventures"
          ? "◈"
          : "◇";
    const body = document.createElement("div");
    body.className = "trait-body";
    const name = document.createElement("div");
    name.className = "trait-name";
    name.textContent = `${trait.name || trait.trait_id || "特质"}${
      Number(trait.stacks) > 1 ? ` ×${trait.stacks}` : ""
    }`;
    const meta = document.createElement("div");
    meta.className = "trait-meta";
    const parts = [trait.scope_label || trait.scope || ""];
    if (trait.source) parts.push(`来源：${trait.source}`);
    parts.push(trait.visibility_label || "本人可见");
    parts.push(trait.removable ? "可解除" : "不可解除");
    meta.textContent = parts.filter(Boolean).join(" · ");
    body.append(name, meta);
    card.append(icon, body);
    wrap.appendChild(card);
  }
  target.appendChild(wrap);
}

function renderTable(rows, target = el.character) {
  if (!rows.length) return;
  const table = document.createElement("table");
  table.className = "panel-table";
  for (const row of rows) {
    const tr = document.createElement("tr");
    const left = document.createElement("td");
    left.textContent = String(row.label ?? row.id ?? "");
    const right = document.createElement("td");
    right.textContent = String(row.value ?? "");
    if (row.proficient) right.className = "proficient";
    tr.append(left, right);
    table.appendChild(tr);
  }
  target.appendChild(table);
}

function addResource(field, target = el.character) {
  const row = document.createElement("div");
  row.className = "row resource-row";
  const left = document.createElement("span");
  left.textContent = field.label || field.id;
  const right = document.createElement("strong");
  right.textContent = `${field.value ?? 0}/${field.max_value ?? 0}`;
  row.append(left, right);
  const bar = document.createElement("div");
  bar.className = "bar";
  const fill = document.createElement("div");
  fill.className = "bar-fill";
  const max = Number(field.max_value) || 0;
  fill.style.width = `${max ? Math.max(0, Math.min(100, (Number(field.value) / max) * 100)) : 0}%`;
  bar.appendChild(fill);
  target.append(row, bar);
}

function formatValue(field) {
  let text = String(field.value ?? "");
  if (field.max_value !== null && field.max_value !== undefined) {
    text = `${field.value ?? 0}/${field.max_value}`;
  }
  if (field.unit) text += ` ${field.unit}`;
  if (field.hint) text += `（${field.hint}）`;
  return text;
}

function renderFallbackCharacter(character, target = el.character) {
  target.replaceChildren();
  if (!character) return;
  const title = document.createElement("h4");
  title.textContent = `${character.name} · HP ${character.hp}/${character.max_hp}`;
  target.appendChild(title);
  addRow("HP", `${character.hp}/${character.max_hp}`, target);
  addRow("理智", `${character.sanity}/${character.max_sanity}`, target);
  for (const [key, value] of Object.entries(character.attributes || {})) {
    addRow(key.toUpperCase(), value, target);
  }
  for (const [key, value] of Object.entries(character.skills || {})) {
    addRow(key, value, target);
  }
}

function addRow(label, value, target = el.character) {
  const row = document.createElement("div");
  row.className = "row";
  const left = document.createElement("span");
  left.textContent = label;
  const right = document.createElement("strong");
  right.textContent = String(value);
  row.append(left, right);
  target.appendChild(row);
}

function buildMapTokenChip(token, extraClass = "") {
  const chip = document.createElement("span");
  chip.className = `token${extraClass}${token.kind === "npc" ? " npc-token" : ""}`;
  if (token.kind === "npc") chip.title = "NPC";
  if (token.avatar_url) {
    const avatar = document.createElement("img");
    avatar.className = "token-avatar";
    avatar.src = token.avatar_url;
    avatar.alt = "";
    chip.appendChild(avatar);
  }
  const label = document.createElement("span");
  label.className = "token-label";
  label.textContent = token.name;
  chip.appendChild(label);
  return chip;
}

// ==================== 3D 场景切片 ====================

const SCENE3D_UNIT = 26;
const SCENE3D_DEFAULT_CAMERA = { rot: -18, tilt: 58, zoom: 1 };

// 只有区域地图支持 3D；网格与分头场景仍走原有 2D 渲染器。
function canRenderScene3D(map) {
  return Boolean(
    map &&
      map.mode === "zone" &&
      !map.scene_id &&
      Array.isArray(map.zones) &&
      map.zones.length > 0
  );
}

// 区域摆位优先读内容包；整张地图都没写坐标时按顺序环形布局。
// 这样 3D 视图不依赖某个模组的固定坐标，生成式地图也能直接使用。
function scene3DZoneLayout(map) {
  const zones = map.zones || [];
  const authored = zones.every(
    (zone) =>
      zone.space &&
      Number.isFinite(Number(zone.space.x)) &&
      Number.isFinite(Number(zone.space.z))
  );
  const radius = Math.max(3, zones.length * 0.72);
  return zones.map((zone, index) => {
    const space = zone.space || {};
    let x;
    let z;
    if (authored) {
      x = Number(space.x);
      z = Number(space.z);
    } else {
      const angle = -Math.PI / 2 + (Math.PI * 2 * index) / zones.length;
      x = Math.cos(angle) * radius;
      z = Math.sin(angle) * radius;
    }
    return {
      zone,
      x,
      z,
      width: Number(space.width) || 2.4,
      depth: Number(space.depth) || 2,
      height: Number(space.height) || 1.4,
      elevation: Number(space.elevation) || 0,
    };
  });
}

function scene3DGroundSize(layout, space = {}) {
  let halfWidth = 0;
  let halfDepth = 0;
  for (const item of layout) {
    halfWidth = Math.max(halfWidth, Math.abs(item.x) + item.width / 2);
    halfDepth = Math.max(halfDepth, Math.abs(item.z) + item.depth / 2);
  }
  return {
    width: Math.max(Number(space.width) || 0, halfWidth * 2 + 2),
    depth: Math.max(Number(space.depth) || 0, halfDepth * 2 + 2),
  };
}

function applyScene3DCamera() {
  if (!el.scene3dViewport) return;
  const camera = state.scene3d;
  el.scene3dViewport.style.setProperty("--scene3d-rot", `${camera.rot}deg`);
  el.scene3dViewport.style.setProperty("--scene3d-tilt", `${camera.tilt}deg`);
  el.scene3dViewport.style.setProperty(
    "--scene3d-zoom",
    String(camera.zoom)
  );
}

function buildScene3DToken(token, item, index, count) {
  const anchor = document.createElement("span");
  anchor.className = "scene3d-token-anchor";
  // 同一区域的 token 横向展开，奇偶行错开深度，避免名字牌互相盖住。
  const spread = (index - (count - 1) / 2) * 34;
  anchor.style.left = `calc(50% + ${spread}px)`;
  anchor.style.top = `calc(50% + ${8 + (index % 2) * 22}px)`;
  anchor.style.zIndex = String(400 + index);

  const shadow = document.createElement("span");
  shadow.className = "scene3d-token-shadow";
  anchor.appendChild(shadow);

  const chip = document.createElement("span");
  chip.className = `scene3d-token${token.kind === "npc" ? " npc" : ""}`;
  chip.dataset.tokenId = token.id;
  chip.style.left = "-27px";
  chip.style.bottom = "0";
  chip.style.width = "54px";
  chip.title = token.name || "";

  const avatar = document.createElement("span");
  avatar.className = "scene3d-avatar";
  if (token.avatar_url) {
    avatar.style.backgroundImage = `url("${token.avatar_url}")`;
  } else {
    avatar.textContent = (token.name || "?").slice(0, 1);
  }
  const name = document.createElement("span");
  name.className = "scene3d-token-name";
  name.textContent = token.name || "玩家";
  chip.append(avatar, name);
  anchor.appendChild(chip);
  return anchor;
}

function renderScene3D(map) {
  if (!el.scene3dViewport) return;
  const viewport = el.scene3dViewport;
  viewport.replaceChildren();
  viewport.className = "scene3d-viewport";
  const theme = String((map.space || {}).theme || "");
  if (theme) viewport.classList.add(`scene3d-theme-${theme}`);
  applyScene3DCamera();

  const layout = scene3DZoneLayout(map);
  const ground = scene3DGroundSize(layout, map.space || {});
  const world = document.createElement("div");
  world.className = "scene3d-world";

  const groundEl = document.createElement("div");
  groundEl.className = "scene3d-ground";
  groundEl.style.width = `${ground.width * SCENE3D_UNIT}px`;
  groundEl.style.height = `${ground.depth * SCENE3D_UNIT}px`;
  world.appendChild(groundEl);

  const tokensByZone = new Map();
  for (const token of map.tokens || []) {
    if (!token.visible || !token.position) continue;
    if (!tokensByZone.has(token.position)) tokensByZone.set(token.position, []);
    tokensByZone.get(token.position).push(token);
  }
  const playerZones = new Set(
    (map.tokens || [])
      .filter((token) => token.visible && token.kind === "player")
      .map((token) => token.position)
  );
  const roomKey = String(state.sessionId || "room");
  const previousZones = state.scene3dTokenZones[roomKey] || {};
  const nextZones = {};
  const reduceMotion = document.body.classList.contains("reduce-motion");

  for (const item of layout) {
    const zone = item.zone;
    const zoneEl = document.createElement("div");
    zoneEl.className =
      "scene3d-zone" +
      (zone.visible ? "" : " fog") +
      (playerZones.has(zone.id) ? " active" : "");
    // 迷雾区域不把真实 zone_id 写进 DOM，避免从检查器旁路拿到未探索区域标识。
    if (zone.visible) zoneEl.dataset.zoneId = zone.id;
    else zoneEl.dataset.fog = "true";
    zoneEl.style.left = `${item.x * SCENE3D_UNIT}px`;
    zoneEl.style.top = `${item.z * SCENE3D_UNIT}px`;
    zoneEl.style.width = `${item.width * SCENE3D_UNIT}px`;
    zoneEl.style.height = `${item.depth * SCENE3D_UNIT}px`;
    zoneEl.style.transform =
      `translate(-50%, -50%) translateZ(${item.elevation * SCENE3D_UNIT}px)`;
    zoneEl.style.zIndex = String(200 + Math.round(item.z));
    zoneEl.tabIndex = 0;
    zoneEl.setAttribute("role", "button");
    zoneEl.setAttribute(
      "aria-label",
      `查看区域：${zone.visible ? zone.name : "迷雾"}`
    );
    // 拖动旋转时不要顺带打开区域详情。
    zoneEl.addEventListener("click", () => {
      if (Date.now() - state.scene3d.dragEndAt < 260) return;
      openZoneDetail(zone);
    });
    zoneEl.addEventListener("keydown", (event) => {
      if (event.key !== "Enter" && event.key !== " ") return;
      event.preventDefault();
      openZoneDetail(zone);
    });

    if (item.height > 0) {
      const wall = document.createElement("div");
      wall.className = "scene3d-wall";
      wall.style.height = `${item.height * SCENE3D_UNIT}px`;
      zoneEl.appendChild(wall);
    }
    const label = document.createElement("div");
    label.className = "scene3d-zone-label";
    label.textContent = zone.visible ? zone.name : "迷雾";
    zoneEl.appendChild(label);
    const kind = document.createElement("div");
    kind.className = "scene3d-zone-kind";
    kind.textContent = zone.visible ? zone.kind : "未探索";
    zoneEl.appendChild(kind);

    const tokens = tokensByZone.get(zone.id) || [];
    tokens.forEach((token, index) => {
      const anchor = buildScene3DToken(token, item, index, tokens.length);
      zoneEl.appendChild(anchor);
      const oldZoneId = previousZones[token.id];
      const oldItem = layout.find((entry) => entry.zone.id === oldZoneId);
      if (oldItem && oldItem.zone.id !== zone.id && !reduceMotion) {
        const dx = (oldItem.x - item.x) * SCENE3D_UNIT;
        const dz = (oldItem.z - item.z) * SCENE3D_UNIT;
        try {
          anchor.animate(
            [
              { translate: `${dx}px ${dz}px` },
              { translate: "0px 0px" },
            ],
            { duration: 700, easing: "cubic-bezier(.22,.9,.32,1)" }
          );
        } catch (error) {
          // 老浏览器不支持独立 translate 动画时，直接显示终点位置。
        }
      }
      nextZones[token.id] = zone.id;
    });
    world.appendChild(zoneEl);
  }
  state.scene3dTokenZones[roomKey] = nextZones;

  viewport.appendChild(world);
  const rain = document.createElement("div");
  rain.className = "scene3d-rain";
  viewport.appendChild(rain);
  if (el.scene3dTitle) {
    const title = state.session?.title || "当前场景";
    const activeNames = layout
      .filter((item) => playerZones.has(item.zone.id) && item.zone.visible)
      .map((item) => item.zone.name);
    el.scene3dTitle.textContent = activeNames.length
      ? `${title} · 当前：${activeNames.join("、")}`
      : `${title} · 3D`;
  }
}

function setMapView(mode) {
  state.mapView = mode === "3d" ? "3d" : "2d";
  state.mapViewTouched = true;
  if (el.map3dToggle) {
    const active = state.mapView === "3d";
    el.map3dToggle.textContent = active ? "2D 地图" : "3D 场景";
    el.map3dToggle.setAttribute("aria-pressed", String(active));
  }
  renderMap(state.latestMap);
}

function renderMap(map) {
  state.latestMap = map || null;
  el.map.replaceChildren();
  el.map.className = "map";
  el.map.style.gridTemplateColumns = "";
  el.map.title = "";
  const support3d = canRenderScene3D(map);
  // 带作者摆位的模组默认直接展示 3D 场景，玩家第一次进房就能看到；
  // 手动切换一次后尊重玩家选择，不再自动切回。
  if (
    support3d &&
    map.space &&
    !state.mapViewTouched &&
    !["ended", "cancelled"].includes(state.session?.status)
  ) {
    state.mapView = "3d";
  }
  if (el.map3dToggle) {
    el.map3dToggle.hidden = !support3d;
    if (!support3d) state.mapView = "2d";
    const active = support3d && state.mapView === "3d";
    el.map3dToggle.textContent = active ? "2D 地图" : "3D 场景";
    el.map3dToggle.setAttribute("aria-pressed", String(active));
  }
  if (el.scene3d) el.scene3d.hidden = !(support3d && state.mapView === "3d");
  if (el.map) el.map.hidden = support3d && state.mapView === "3d";
  if (!map) return;
  if (support3d && state.mapView === "3d") {
    renderScene3D(map);
    return;
  }
  if (map.scene_id) {
    renderSceneMap(map);
    return;
  }
  if (map.mode === "grid") {
    renderGridMap(map);
    return;
  }
  const tokensByZone = new Map();
  for (const token of map.tokens || []) {
    if (!tokensByZone.has(token.position)) tokensByZone.set(token.position, []);
    tokensByZone.get(token.position).push(token);
  }
  for (const zone of map.zones || []) {
    const card = document.createElement("div");
    card.className = `zone${zone.visible ? "" : " hidden"}`;
    const name = document.createElement("div");
    name.textContent = zone.visible ? zone.name : "迷雾";
    const kind = document.createElement("div");
    kind.className = "kind";
    kind.textContent = zone.visible ? zone.kind : "未探索";
    card.append(name, kind);
    card.addEventListener("click", () => openZoneDetail(zone));
    for (const token of tokensByZone.get(zone.id) || []) {
      card.appendChild(buildMapTokenChip(token));
    }
    el.map.appendChild(card);
  }
}

// 分头场景地图：与队伍共享地图使用不同渲染器与视觉标识。
function renderSceneMap(map) {
  el.map.className = "map scene-map";
  el.map.title = `分头场景：${map.scene_name || "未知区域"}`;
  const sceneKey = map.scene_id || "scene";
  const previous = state.sceneTokenPositions[sceneKey] || {};
  const head = document.createElement("div");
  head.className = "scene-map-head";
  head.textContent = `分头 · ${map.scene_name || "未知区域"}`;
  el.map.appendChild(head);
  const tokensByZone = new Map();
  for (const token of map.tokens || []) {
    if (!tokensByZone.has(token.position)) tokensByZone.set(token.position, []);
    tokensByZone.get(token.position).push(token);
  }
  const zoneEls = new Map();
  for (const zone of map.zones || []) {
    const card = document.createElement("div");
    card.className = `zone scene-zone${zone.visible ? "" : " hidden"}`;
    card.dataset.zoneId = zone.id;
    const name = document.createElement("div");
    name.textContent = zone.visible ? zone.name : "迷雾";
    const kind = document.createElement("div");
    kind.className = "kind";
    kind.textContent = zone.visible ? zone.kind : "未探索";
    card.append(name, kind);
    card.addEventListener("click", () => openZoneDetail(zone));
    for (const token of tokensByZone.get(zone.id) || []) {
      const chip = buildMapTokenChip(token, " scene-token");
      chip.dataset.tokenId = token.id;
      card.appendChild(chip);
    }
    el.map.appendChild(card);
    zoneEls.set(zone.id, card);
  }
  // 逐格移动动画：token 从旧区域飞到新区域。
  const nextPositions = {};
  window.requestAnimationFrame(() => {
    const mapRect = el.map.getBoundingClientRect();
    for (const token of map.tokens || []) {
      nextPositions[token.id] = token.position;
      const oldPosition = previous[token.id];
      if (!oldPosition || oldPosition === token.position) continue;
      const oldZone = zoneEls.get(oldPosition);
      const newZone = zoneEls.get(token.position);
      if (!oldZone || !newZone) continue;
      const oldRect = oldZone.getBoundingClientRect();
      const newRect = newZone.getBoundingClientRect();
      const fly = buildMapTokenChip(token, " scene-token scene-token-fly");
      fly.style.left = `${oldRect.left - mapRect.left + 10}px`;
      fly.style.top = `${oldRect.top - mapRect.top + 10}px`;
      el.map.appendChild(fly);
      const deltaX = newRect.left - oldRect.left;
      const deltaY = newRect.top - oldRect.top;
      const animation = fly.animate(
        [
          { transform: "translate(0, 0) scale(1)", opacity: 1 },
          { transform: `translate(${deltaX}px, ${deltaY}px) scale(1.08)`, opacity: 1 },
        ],
        { duration: 620, easing: "cubic-bezier(.22,.9,.32,1)" }
      );
      animation.onfinish = () => fly.remove();
      const target = newZone.querySelector(
        `[data-token-id="${token.id}"]`
      );
      if (target) {
        target.classList.add("just-arrived");
        window.setTimeout(() => target.classList.remove("just-arrived"), 750);
      }
    }
    state.sceneTokenPositions[sceneKey] = nextPositions;
  });
}

async function openZoneDetail(zone) {
  if (!state.sessionId || !state.activeProfile) return;
  try {
    const data = await request(
      `/api/v1/rooms/${state.sessionId}/zones/${zone.id}?profile_id=${state.activeProfile.id}`
    );
    el.zoneDetailTitle.textContent = data.name || zone.name;
    el.zoneDetailBody.textContent = data.detail || "暂无详情。";
    openDrawer(el.zoneDetailModal);
  } catch (error) {
    showError(error.message);
  }
}

function renderGridMap(map) {
  const grid = map.grid || { width: 12, height: 9, cell_ft: 5 };
  const width = Number(grid.width) || 12;
  const height = Number(grid.height) || 9;
  el.map.className = "map grid-map";
  el.map.style.gridTemplateColumns = `repeat(${width}, minmax(0, 1fr))`;
  el.map.title = `网格地图（${width}×${height}，每格 ${grid.cell_ft || 5} 尺；导入格式预留）`;
  const cells = [];
  for (let y = 0; y < height; y += 1) {
    for (let x = 0; x < width; x += 1) {
      const cell = document.createElement("div");
      cell.className = "grid-cell";
      cell.dataset.x = String(x);
      cell.dataset.y = String(y);
      el.map.appendChild(cell);
      cells.push(cell);
    }
  }
  for (const token of map.tokens || []) {
    const x = Number(token.x ?? 0);
    const y = Number(token.y ?? 0);
    if (x < 0 || y < 0 || x >= width || y >= height) continue;
    const cell = cells[y * width + x];
    const chip = document.createElement("span");
    chip.className = "token grid-token";
    chip.textContent = token.name;
    cell.appendChild(chip);
  }
}

function renderLicense(ruleset) {
  if (!ruleset) {
    el.license.textContent = "";
    return;
  }
  const license = ruleset.license || {};
  const attribution = license.attribution || "";
  el.license.textContent = attribution
    ? `${ruleset.name || ""}：${attribution}`
    : ruleset.name || "";
}

// ==================== 右上角抽屉 ====================

function openDrawer(drawer) {
  drawer.hidden = false;
}

function closeDrawer(drawer) {
  drawer.hidden = true;
}

async function loadCharactersDrawer() {
  el.charactersList.replaceChildren();
  if (!state.activeProfile) return;
  try {
    const data = await request(
      `/api/v1/me/characters?profile_id=${state.activeProfile.id}`
    );
    renderCharacterList(
      el.charactersList,
      data.items,
      state.lobbyData?.lobby?.pregen
    );
  } catch (error) {
    const message = document.createElement("p");
    message.className = "muted";
    message.textContent = error.message;
    el.charactersList.appendChild(message);
  }
}

function renderCharacterList(target, items, pregen) {
  target.replaceChildren();
  if (!items || !items.length) {
    const empty = document.createElement("p");
    empty.className = "muted";
    empty.textContent = pregen
      ? `角色库为空；开局将使用预制卡：${pregen.name}。`
      : "角色库为空。";
    target.appendChild(empty);
    return;
  }
  for (const item of items) {
    const mode = modeFromRuleset(item.ruleset_id);
    const card = document.createElement("div");
    card.className = "character-item character-list-item";

    const avatar = document.createElement("img");
    avatar.className = "character-item-avatar";
    avatar.alt = item.name;
    avatar.src =
      item.avatar || MODE_META[mode]?.avatar || MODE_META.custom.avatar;
    if (item.theme_color) {
      avatar.style.borderColor = item.theme_color;
      avatar.style.boxShadow = `0 0 0 2px ${item.theme_color}33`;
    }

    const body = document.createElement("div");
    body.className = "character-item-body";
    const name = document.createElement("strong");
    name.textContent = `${item.favorite ? "★ " : ""}${item.name}`;
    const background = document.createElement("p");
    background.className = "muted";
    background.textContent =
      item.background || item.occupation || "未填写背景";
    const meta = document.createElement("p");
    meta.className = "muted";
    const originLabels = {
      lobby: "大厅创建",
      room: "房间内创建",
      retained: "已保留",
    };
    const originLabel = originLabels[item.origin] || "";
    meta.textContent = `${item.ruleset_id} ${
      item.ruleset_version || ""
    } · ${item.status || ""}${originLabel ? ` · ${originLabel}` : ""}`.trim();
    body.append(name, background, meta);
    if (item.retained || (item.tags || []).includes("retained")) {
      const badge = document.createElement("span");
      badge.className = "character-badge";
      badge.textContent = "保留";
      body.appendChild(badge);
    }

    const adventure = document.createElement("div");
    adventure.className = "character-adventure";
    const adventureTitle = document.createElement("span");
    adventureTitle.className = "adventure-label";
    adventureTitle.textContent = "上次冒险";
    const adventureValue = document.createElement("strong");
    if (item.last_adventure) {
      adventureValue.textContent = item.last_adventure.title;
      const adventureMeta = document.createElement("span");
      adventureMeta.className = "muted";
      adventureMeta.textContent = item.last_adventure.ended_at
        ? "已结束"
        : item.last_adventure.status === "playing"
          ? "进行中"
          : "等待中";
      adventure.append(adventureTitle, adventureValue, adventureMeta);
    } else {
      adventureValue.textContent = "暂无记录";
      adventure.append(adventureTitle, adventureValue);
    }

    card.classList.add("character-clickable");
    card.addEventListener("click", () => openCharacterDetail(item));
    card.append(avatar, body, adventure);
    target.appendChild(card);
  }
}

async function openCharacterDetail(item) {
  if (!state.activeProfile) return;
  try {
    const detail = await request(
      `/api/v1/me/characters/${item.id}?profile_id=${state.activeProfile.id}`
    );
    state.characterDetail = detail;
    el.characterDetailName.textContent = detail.name;
    el.characterDetailBody.replaceChildren();
    const sheet = detail.sheet || {};
    const rows = [
      ["来源", detail.origin || "lobby"],
      ["规则", `${detail.ruleset_id || ""} ${detail.ruleset_version || ""}`],
      ["收藏", detail.favorite ? "是" : "否"],
      ["标签", (detail.tags || []).join(" / ") || "无"],
      ["上次冒险", detail.last_adventure?.title || "暂无记录"],
      ["职业/身份", detail.occupation || "未填写"],
      ["背景", detail.background || "未填写"],
    ];
    const attributes = sheet.attributes || sheet.characteristics || sheet.abilities;
    if (attributes && typeof attributes === "object") {
      rows.push([
        "属性",
        Object.entries(attributes)
          .map(([key, value]) => `${key.toUpperCase()} ${value}`)
          .join(" · "),
      ]);
    }
    if (sheet.hp !== undefined || sheet.derived?.hp !== undefined) {
      rows.push(["HP", String(sheet.hp ?? sheet.derived?.hp)]);
    }
    if (sheet.sanity !== undefined || sheet.derived?.san !== undefined) {
      rows.push(["理智", String(sheet.sanity ?? sheet.derived?.san)]);
    }
    for (const [label, value] of rows) {
      const row = document.createElement("div");
      row.className = "detail-row";
      const key = document.createElement("span");
      key.className = "muted";
      key.textContent = label;
      const val = document.createElement("strong");
      val.textContent = value;
      row.append(key, val);
      el.characterDetailBody.appendChild(row);
    }
    el.characterFavoriteBtn.textContent = detail.favorite
      ? "★ 已收藏"
      : "☆ 收藏";
    el.characterDeleteBtn.disabled = Boolean(detail.favorite);
    el.characterDeleteBtn.classList.toggle("disabled", Boolean(detail.favorite));
    openDrawer(el.characterDetailDrawer);
  } catch (error) {
    showError(error.message);
  }
}

async function toggleCharacterFavorite() {
  const detail = state.characterDetail;
  if (!detail || !state.activeProfile) return;
  try {
    const updated = await request(
      `/api/v1/me/characters/${detail.id}/favorite`,
      {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          profile_id: state.activeProfile.id,
          favorite: !detail.favorite,
        }),
      }
    );
    state.characterDetail = { ...detail, favorite: updated.favorite };
    await openCharacterDetail(state.characterDetail);
    await loadCharactersDrawer();
  } catch (error) {
    showError(error.message);
  }
}

async function deleteCharacter() {
  const detail = state.characterDetail;
  if (!detail || !state.activeProfile) return;
  if (detail.favorite) return;
  if (!window.confirm(`删除角色「${detail.name}」？`)) return;
  try {
    await request(
      `/api/v1/me/characters/${detail.id}?profile_id=${state.activeProfile.id}`,
      { method: "DELETE" }
    );
    closeDrawer(el.characterDetailDrawer);
    await loadCharactersDrawer();
  } catch (error) {
    showError(error.message);
  }
}

async function importCharacterFile() {
  const file = el.importCharacterFile.files?.[0];
  if (!file || !state.activeProfile) return;
  try {
    const data = JSON.parse(await file.text());
    await request("/api/v1/me/characters/import", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        profile_id: state.activeProfile.id,
        character: data,
      }),
    });
    el.importCharacterFile.value = "";
    await loadCharactersDrawer();
  } catch (error) {
    showError(error.message);
  }
}

// ==================== 角色创建页 ====================

function getPath(obj, path) {
  return path
    .split(".")
    .reduce(
      (current, key) =>
        current === null || current === undefined ? undefined : current[key],
      obj
    );
}

function setPath(obj, path, value) {
  const parts = path.split(".");
  let current = obj;
  for (let index = 0; index < parts.length - 1; index += 1) {
    if (
      current[parts[index]] === null ||
      typeof current[parts[index]] !== "object"
    ) {
      current[parts[index]] = {};
    }
    current = current[parts[index]];
  }
  current[parts[parts.length - 1]] = value;
}

function deepMerge(target, source) {
  if (Array.isArray(source)) return source.slice();
  if (source && typeof source === "object") {
    const result =
      target && typeof target === "object" && !Array.isArray(target)
        ? target
        : {};
    for (const [key, value] of Object.entries(source)) {
      result[key] = deepMerge(result[key], value);
    }
    return result;
  }
  return source;
}

async function openCharacterCreate(
  returnToRoom = false,
  editCharacterId = null,
  prefillSheet = null
) {
  if (!state.activeProfile) return;
  state.returnToCreateRoom = returnToRoom;
  state.editingCharacterId = editCharacterId;
  try {
    const useRoomForm = returnToRoom && state.sessionId;
    const endpoint = useRoomForm
      ? `/api/v1/rooms/${state.sessionId}/character-form?profile_id=${state.activeProfile.id}`
      : `/api/v1/me/characters/form?profile_id=${state.activeProfile.id}`;
    const data = await request(endpoint);
    state.characterData = data;
    state.characterRecommendationToken =
      (state.characterRecommendationToken || 0) + 1;
    state.showBaseSkills = false;
    state.avatarOptions = data.avatar_options || [];
    // 已有角色/预制卡编辑时优先使用传入的角色卡；否则用房间/大厅默认卡。
    const seed =
      prefillSheet ||
      data.base_sheet ||
      (useRoomForm ? {} : data.default_sheet || {});
    state.characterSheet = JSON.parse(JSON.stringify(seed));
    if (!state.characterSheet.skill_labels) {
      state.characterSheet.skill_labels = {};
    }
    state.agentMessages = [];
    state.agentSheet = null;
    el.characterModeLabel.textContent = `${data.ruleset.name} ${data.ruleset.version}`;
    const title = el.characterCreateView.querySelector("h3");
    if (title) title.textContent = editCharacterId ? "编辑角色" : "创建角色";
    el.characterSave.textContent = editCharacterId
      ? "保存修改"
      : useRoomForm
      ? "保存当前角色"
      : "保存角色";
    const requirementSource =
      data.requirements?.source === "ai_gm"
        ? "本局故事要求"
        : "规则集最低要求";
    el.characterRequirements.textContent = data.requirements?.notes
      ? `${requirementSource}：${data.requirements.notes}`
      : `${requirementSource}：属性从最低值开始，点数不必全部用完。`;
    el.characterRequirements.hidden = false;
    el.avatarPicker.hidden = true;
    const savedSession = useRoomForm ? data.character_agent_session : null;
    const hasSavedMessages = Boolean(
      savedSession &&
        Array.isArray(savedSession.messages) &&
        savedSession.messages.length
    );
    if (hasSavedMessages) {
      state.agentMessages = savedSession.messages.map((message) => ({
        role: message.role,
        content: message.content,
      }));
      state.agentSheet =
        savedSession.agent_sheet && typeof savedSession.agent_sheet === "object"
          ? savedSession.agent_sheet
          : null;
    }
    renderCharacterForm();
    renderCharacterAvatar();
    renderAvatarOptions();
    renderAgentMessages();
    el.agentApply.hidden = !state.agentSheet;
    if (returnToRoom) closeDrawer(el.createRoomModal);
    openDrawer(el.characterCreateView);
    if (useRoomForm && !hasSavedMessages && data.story_context) {
      void loadRoomCharacterRecommendation();
    }
  } catch (error) {
    showError(error.message);
  }
}

async function loadRoomCharacterRecommendation() {
  if (!state.sessionId || !state.activeProfile) return;
  const roomId = state.sessionId;
  const token = (state.characterRecommendationToken || 0) + 1;
  state.characterRecommendationToken = token;
  state.agentMessages = [
    {
      role: "assistant",
      content: "正在根据本局故事与角色信息推荐角色…",
      pending: true,
    },
  ];
  state.agentSheet = null;
  el.agentApply.hidden = true;
  el.agentInput.disabled = true;
  el.agentSend.disabled = true;
  setWaitingCursor(true);
  renderAgentMessages();
  const fallback = state.characterData?.story_context?.opening_message || "";
  try {
    const data = await request(
      `/api/v1/rooms/${roomId}/character-recommendation`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ profile_id: state.activeProfile.id }),
      }
    );
    if (
      state.characterRecommendationToken !== token ||
      state.sessionId !== roomId
    ) {
      return;
    }
    if (data && data.recommended && data.reply) {
      applyAgentResponse(data, 0);
    } else {
      state.agentMessages = fallback
        ? [{ role: "assistant", content: fallback }]
        : [];
      renderAgentMessages();
    }
  } catch (error) {
    if (state.characterRecommendationToken !== token) return;
    state.agentMessages = fallback
      ? [{ role: "assistant", content: fallback }]
      : [];
    renderAgentMessages();
  } finally {
    if (state.characterRecommendationToken === token) {
      setWaitingCursor(false);
      el.agentInput.disabled = false;
      el.agentSend.disabled = false;
    }
  }
}

function renderCharacterAvatar() {
  const mode = state.characterData?.mode;
  const fallback = MODE_META[mode]?.avatar || MODE_META.custom.avatar;
  const avatar = state.characterSheet?.avatar;
  el.characterAvatarImg.src = avatar || fallback;
  // 没有头像时只显示加号；选择后显示头像 + 可点击更换。
  el.characterAvatar.classList.toggle("has-avatar", Boolean(avatar));
}

function renderAvatarOptions() {
  el.avatarOptions.replaceChildren();
  for (const url of state.avatarOptions || []) {
    const option = document.createElement("button");
    option.type = "button";
    option.className = "avatar-option";
    option.title = "使用预设头像";
    const img = document.createElement("img");
    img.src = url;
    img.alt = "预设头像";
    option.appendChild(img);
    option.addEventListener("click", () => {
      state.characterSheet.avatar = url;
      renderCharacterAvatar();
      el.avatarPicker.hidden = true;
    });
    el.avatarOptions.appendChild(option);
  }
}

function pickAvatar() {
  el.avatarPicker.hidden = !el.avatarPicker.hidden;
}

function handleAvatarFile() {
  const file = el.characterAvatarFile.files?.[0];
  if (!file || !state.characterSheet) return;
  if (file.size > 1_500_000) {
    showError("头像不能超过 1.5MB");
    return;
  }
  const reader = new FileReader();
  reader.onload = () => {
    state.characterSheet.avatar = String(reader.result || "");
    el.avatarPicker.hidden = true;
    renderCharacterAvatar();
  };
  reader.readAsDataURL(file);
}

function renderCharacterForm() {
  el.characterForm.replaceChildren();
  if (!state.characterData) return;
  for (const section of state.characterData.form.sections || []) {
    const heading = document.createElement("h4");
    const headingText = document.createElement("span");
    headingText.textContent = section.title;
    heading.appendChild(headingText);
    if (
      ["attributes", "characteristics", "abilities", "skills"].includes(
        section.id
      )
    ) {
      const counter = document.createElement("span");
      counter.className = "section-points";
      counter.dataset.section = section.id;
      counter.hidden = true;
      heading.appendChild(counter);
    }
    el.characterForm.appendChild(heading);

    const grid = document.createElement("div");
    grid.className = "form-grid";
    if (section.id === "skills") grid.classList.add("skills-grid");
    const removed = removedSkillIds();
    for (const field of section.fields || []) {
      if (
        section.id === "skills" &&
        field.skill_id &&
        removed.has(field.skill_id)
      ) {
        continue;
      }
      if (section.id === "skills" && field.skill_id && !state.showBaseSkills) {
        const current = getPath(state.characterSheet, field.path);
        const value = current === undefined || current === "" ? field.base : current;
        if (Number(value) === Number(field.base)) continue;
      }
      const wrapper = document.createElement("label");
      wrapper.className = "form-field";
      const label = document.createElement("span");
      label.className = "field-label";
      label.textContent = field.label;

      const value = getPath(state.characterSheet, field.path);
      let input;
      if (field.kind === "textarea") {
        input = document.createElement("textarea");
        input.className = "modal-input";
        input.rows = 3;
        input.value = value ?? "";
      } else if (field.kind === "select") {
        input = document.createElement("select");
        input.className = "modal-input";
        for (const option of field.options || []) {
          const item = document.createElement("option");
          item.value = option.value;
          item.textContent = option.label;
          if (option.value === value) item.selected = true;
          input.appendChild(item);
        }
        // 旧角色可能保存了自定义性别；保留为额外选项。
        if (
          value !== undefined &&
          value !== null &&
          value !== "" &&
          !Array.from(input.options).some(
            (item) => item.value === String(value)
          )
        ) {
          const custom = document.createElement("option");
          custom.value = String(value);
          custom.textContent = String(value);
          custom.selected = true;
          input.appendChild(custom);
        }
      } else {
        input = document.createElement("input");
        input.className = "modal-input";
        input.type = field.kind === "number" ? "number" : "text";
        if (field.min !== undefined) input.min = field.min;
        if (field.max !== undefined) input.max = field.max;
        input.value = value ?? "";
      }
      if (field.placeholder) input.placeholder = field.placeholder;
      const attributeLimits = attributeInputLimits(field.path);
      if (attributeLimits) {
        input.min = attributeLimits.minimum;
        input.max = attributeLimits.maximum;
        input.step = 1;
      }
      input.addEventListener("input", () => {
        if (attributeLimits) {
          applyAttributeInput(field.path, input, false);
          updateCharacterPoints();
          return;
        }
        let next = input.value;
        if (field.kind === "number") {
          next = next === "" ? 0 : Number(next);
        }
        setPath(state.characterSheet, field.path, next);
        updateCharacterPoints();
      });
      if (attributeLimits) {
        // 失焦时再夹紧到合法范围，避免玩家输入过程中被逐字符改写。
        input.addEventListener("change", () => {
          applyAttributeInput(field.path, input, true);
          updateCharacterPoints();
        });
      }
      wrapper.append(label, input);
      if (section.id === "skills" && field.deletable) {
        const remove = document.createElement("button");
        remove.type = "button";
        remove.className = "ghost skill-remove";
        remove.textContent = "删除";
        remove.addEventListener("click", (event) => {
          event.preventDefault();
          deleteSkill(field.skill_id || field.id);
        });
        wrapper.appendChild(remove);
      }
      grid.appendChild(wrapper);
    }
    el.characterForm.appendChild(grid);
    if (section.id === "skills") {
      const toggle = document.createElement("button");
      toggle.type = "button";
      toggle.className = "ghost skill-toggle";
      toggle.textContent = state.showBaseSkills
        ? "隐藏基础值技能"
        : "显示基础值技能";
      toggle.addEventListener("click", () => {
        state.showBaseSkills = !state.showBaseSkills;
        renderCharacterForm();
      });
      el.characterForm.appendChild(toggle);
      renderRemovedSkillRestore();
    }
  }
  renderCustomSkillEditor();
  updateCharacterPoints();
}

function removedSkillIds() {
  return new Set(state.characterSheet?.removed_skills || []);
}

function skillCatalogEntry(skillId) {
  const catalog = state.characterData?.requirements?.skill_points?.catalog;
  return (catalog?.skills || []).find((skill) => skill.id === skillId) || null;
}

function deleteSkill(skillId) {
  if (!state.characterSheet || !skillId) return;
  const skills = state.characterSheet.skills || {};
  delete skills[skillId];
  state.characterSheet.skills = skills;
  const removed = new Set(state.characterSheet.removed_skills || []);
  removed.add(skillId);
  state.characterSheet.removed_skills = Array.from(removed);
  renderCharacterForm();
  updateCharacterPoints();
}

function restoreSkill(skillId) {
  if (!state.characterSheet || !skillId) return;
  state.characterSheet.removed_skills = (
    state.characterSheet.removed_skills || []
  ).filter((item) => item !== skillId);
  const catalog = skillCatalogEntry(skillId);
  const labels = state.characterSheet.skill_labels || {};
  const skills = state.characterSheet.skills || {};
  // 内置技能回到规则基础值；自定义技能回到默认 1。
  skills[skillId] = catalog ? Number(catalog.base ?? 1) : 1;
  if (!catalog && labels[skillId]) {
    state.characterSheet.skill_labels = labels;
  }
  state.characterSheet.skills = skills;
  renderCharacterForm();
  updateCharacterPoints();
}

function renderRemovedSkillRestore() {
  const removed = state.characterSheet?.removed_skills || [];
  if (!removed.length) return;
  const section = document.createElement("div");
  section.className = "removed-skills";
  const title = document.createElement("h5");
  title.textContent = "已删除技能（点击恢复）";
  section.appendChild(title);
  const chips = document.createElement("div");
  chips.className = "chips";
  const labels = state.characterSheet?.skill_labels || {};
  for (const skillId of removed) {
    const catalog = skillCatalogEntry(skillId);
    const label = catalog?.label || labels[skillId] || skillId;
    const button = document.createElement("button");
    button.type = "button";
    button.className = "chip ghost";
    button.textContent = `恢复 ${label}`;
    button.addEventListener("click", () => restoreSkill(skillId));
    chips.appendChild(button);
  }
  section.appendChild(chips);
  el.characterForm.appendChild(section);
}

function builtinSkillIds() {
  const catalog = state.characterData?.requirements?.skill_points?.catalog;
  return new Set((catalog?.skills || []).map((skill) => skill.id));
}

function customSkillIds() {
  const skills = state.characterSheet?.skills || {};
  const builtin = builtinSkillIds();
  return Object.keys(skills).filter((skillId) => !builtin.has(skillId));
}

function customSkillId(label) {
  const base =
    String(label)
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "_")
      .replace(/^_+|_+$/g, "") || `skill_${Date.now().toString(36)}`;
  let skillId = `custom_${base}`.slice(0, 64);
  const skills = state.characterSheet?.skills || {};
  while (skills[skillId]) {
    skillId = `${skillId}_${Math.floor(Math.random() * 90 + 10)}`.slice(0, 64);
  }
  return skillId;
}

function renderCustomSkillEditor() {
  if (state.characterData?.mode !== "coc" || !state.characterSheet) return;
  const section = document.createElement("section");
  section.className = "custom-skill-section";
  const heading = document.createElement("h4");
  heading.textContent = "自定义技能";
  const hint = document.createElement("p");
  hint.className = "muted";
  hint.textContent =
    "目录外技能可以在这里补充；自定义技能基础值为 0，花费占用兴趣点，计入总预算。";
  section.append(heading, hint);

  const list = document.createElement("div");
  list.className = "custom-skill-list";
  state.characterSheet.skill_labels =
    state.characterSheet.skill_labels || {};
  const labels = state.characterSheet.skill_labels;
  const skills = state.characterSheet.skills || {};

  for (const skillId of customSkillIds()) {
    const row = document.createElement("div");
    row.className = "custom-skill-row";

    const nameInput = document.createElement("input");
    nameInput.className = "modal-input";
    nameInput.type = "text";
    nameInput.placeholder = "技能名称";
    nameInput.value = labels[skillId] || skillId;
    nameInput.addEventListener("input", () => {
      labels[skillId] = nameInput.value;
      updateCharacterPoints();
    });

    const valueInput = document.createElement("input");
    valueInput.className = "modal-input custom-skill-value";
    valueInput.type = "number";
    valueInput.min = "0";
    valueInput.max = "99";
    valueInput.value = Number(skills[skillId] || 0);
    valueInput.addEventListener("input", () => {
      skills[skillId] =
        valueInput.value === "" ? 0 : Number(valueInput.value);
      updateCharacterPoints();
    });

    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "ghost";
    remove.textContent = "删除";
    remove.addEventListener("click", () => {
      delete skills[skillId];
      // 保留标签，方便在“已删除技能”里恢复；技能本身从检定列表移除。
      const removed = new Set(state.characterSheet.removed_skills || []);
      removed.add(skillId);
      state.characterSheet.removed_skills = Array.from(removed);
      renderCharacterForm();
      updateCharacterPoints();
    });

    row.append(nameInput, valueInput, remove);
    list.appendChild(row);
  }

  const addRow = document.createElement("div");
  addRow.className = "custom-skill-row custom-skill-add";
  const newName = document.createElement("input");
  newName.className = "modal-input";
  newName.type = "text";
  newName.placeholder = "新技能名称，例如：潜水摄影";
  const newValue = document.createElement("input");
  newValue.className = "modal-input custom-skill-value";
  newValue.type = "number";
  newValue.min = "0";
  newValue.max = "99";
  newValue.value = "1";
  const add = document.createElement("button");
  add.type = "button";
  add.className = "primary";
  add.textContent = "添加技能";
  add.addEventListener("click", () => {
    const label = newName.value.trim();
    if (!label) {
      showToast("请填写技能名称");
      return;
    }
    if (
      Object.values(labels).some(
        (item) => String(item).trim() === label
      )
    ) {
      showToast("这个技能已经存在");
      return;
    }
    const skillId = customSkillId(label);
    skills[skillId] = Math.max(0, Math.min(99, Number(newValue.value) || 0));
    labels[skillId] = label;
    renderCustomSkillEditor();
    updateCharacterPoints();
  });
  addRow.append(newName, newValue, add);
  list.appendChild(addRow);
  section.appendChild(list);

  // 替换上一次渲染的自定义区，避免重复。
  const old = el.characterForm.querySelector(".custom-skill-section");
  if (old) old.replaceWith(section);
  else el.characterForm.appendChild(section);
}

function cocSkillState(requirements, attributes) {
  const info = requirements?.skill_points;
  if (!info || !state.characterSheet) return null;
  const catalog = info.catalog || {};
  const occupations = catalog.occupations || [];
  const locked = new Set(catalog.locked || []);
  const rawOccupation = String(state.characterSheet.occupation || "").trim();
  const text = rawOccupation.toLowerCase();
  const matched =
    occupations.find(
      (item) =>
        item.key.toLowerCase() === text ||
        item.label.toLowerCase() === text ||
        (item.aliases || []).some(
          (alias) => String(alias).toLowerCase() === text
        )
    ) || null;
  // 未登记职业按 freeform 处理：保留真实职业名，所有技能都可投职业点，
  // 不能回退成“调查员”，否则头像下方的职业文字会错。
  const occupation =
    matched ||
    {
      key: "freeform",
      label: rawOccupation || "未填写",
      formula: "edu4",
      skills: (catalog.skills || [])
        .map((skill) => skill.id)
        .filter((skillId) => !locked.has(skillId)),
      // 未登记职业没有信用评级约束，避免误报 0-0 警告。
      credit: [0, 99],
    };
  if (!occupation) return null;

  const dynamic = catalog.dynamic_bases || {};
  const bases = {};
  for (const skill of catalog.skills || []) {
    let base = Number(skill.base);
    if (dynamic[skill.id] === "dex//2") {
      base = Math.floor(Number(attributes.dex || 0) / 2);
    } else if (dynamic[skill.id] === "edu") {
      base = Number(attributes.edu || 0);
    }
    bases[skill.id] = Number.isFinite(base) ? base : 0;
  }

  const edu = Number(attributes.edu || 0);
  const dex = Number(attributes.dex || 0);
  const str = Number(attributes.str || 0);
  const int = Number(attributes.int || 0);
  let occupationBudget = edu * 4;
  if (occupation.formula === "edu2_dex2") occupationBudget = edu * 2 + dex * 2;
  if (occupation.formula === "edu2_str2") occupationBudget = edu * 2 + str * 2;
  const personalBudget = int * 2;
  const occupationSkills = new Set(occupation.skills || []);
  // 信用评级是每个职业都要处理的特殊技能，按职业点统计。
  occupationSkills.add("credit_rating");
  const skills = state.characterSheet.skills || {};
  let occupationSpent = 0;
  let interestSpent = 0;
  const warnings = [];
  for (const [skillId, base] of Object.entries(bases)) {
    if (locked.has(skillId)) continue;
    const raw = skills[skillId];
    const value = Number(raw ?? base);
    if (!Number.isFinite(value)) {
      warnings.push(`${skillId} 必须是整数`);
      continue;
    }
    if (value < base) warnings.push(`${skillId} 不能低于基础值 ${base}`);
    if (value > 99) warnings.push(`${skillId} 不能超过 99`);
    const gain = Math.max(0, value - base);
    if (occupationSkills.has(skillId)) occupationSpent += gain;
    else interestSpent += gain;
  }
  // 目录外自定义技能：基础值 0，全部计入兴趣点。
  for (const [skillId, raw] of Object.entries(skills)) {
    if (skillId in bases) continue;
    const value = Number(raw ?? 0);
    if (!Number.isFinite(value)) {
      warnings.push(`${skillId} 必须是整数`);
      continue;
    }
    if (value < 0) warnings.push(`${skillId} 不能小于 0`);
    if (value > 99) warnings.push(`${skillId} 不能超过 99`);
    interestSpent += Math.max(0, value);
  }
  const totalBudget = occupationBudget + personalBudget;
  const totalSpent = occupationSpent + interestSpent;
  if (totalSpent > totalBudget) {
    warnings.push(`技能点超出 ${totalSpent - totalBudget} 点`);
  }
  const credit = Number(skills.credit_rating ?? bases.credit_rating ?? 0);
  const [creditMin, creditMax] = occupation.credit || [0, 99];
  return {
    occupation,
    occupationBudget,
    personalBudget,
    occupationSpent,
    interestSpent,
    totalBudget,
    totalSpent,
    warnings,
    credit,
    creditMin,
    creditMax,
  };
}

function setSectionPoints(sectionIds, text, over = false) {
  for (const id of sectionIds) {
    const node = el.characterForm.querySelector(
      `.section-points[data-section="${id}"]`
    );
    if (!node) continue;
    node.textContent = text || "";
    node.hidden = !text;
    node.classList.toggle("over", Boolean(over));
  }
}

function attributeInputLimits(fieldPath) {
  const requirements = state.characterData?.requirements;
  if (!requirements || !fieldPath) return null;
  const path = String(fieldPath);
  const attributePath = String(requirements.attribute_path || "");
  if (!attributePath || !path.startsWith(`${attributePath}.`)) return null;
  const key = path.slice(attributePath.length + 1);
  const minimums = requirements.minimums || {};
  const maximums = requirements.maximums || {};
  if (!(key in minimums)) return null;
  return {
    key,
    minimum: Number(minimums[key]),
    maximum: Number(maximums[key] ?? 99),
  };
}

function attributeSpent(attributes, requirements) {
  const minimums = requirements.minimums || {};
  const maximums = requirements.maximums || {};
  const costMap = requirements.cost_map;
  let spent = 0;
  for (const [key, minimum] of Object.entries(minimums)) {
    const value = Number(attributes[key] ?? minimum);
    if (!Number.isFinite(value) || value < Number(minimum)) continue;
    if (maximums[key] !== undefined && value > Number(maximums[key])) continue;
    if (costMap) {
      spent +=
        Number(costMap[String(value)] ?? 0) -
        Number(costMap[String(minimum)] ?? 0);
    } else {
      spent += Math.max(0, value - Number(minimum));
    }
  }
  return spent;
}

function applyAttributeInput(fieldPath, input, commit) {
  const limits = attributeInputLimits(fieldPath);
  const requirements = state.characterData?.requirements;
  if (!limits || !requirements || !state.characterSheet) return;
  const current = Number(getPath(state.characterSheet, fieldPath));
  const raw = input.value === "" ? Number.NaN : Number(input.value);
  if (!Number.isFinite(raw)) {
    if (commit) {
      const fallback = Number.isFinite(current)
        ? current
        : Number(limits.minimum);
      input.value = fallback;
      setPath(state.characterSheet, fieldPath, fallback);
    }
    return;
  }
  let value = Math.round(raw);
  if (commit) {
    value = Math.max(limits.minimum, Math.min(limits.maximum, value));
  }
  if (value < limits.minimum || value > limits.maximum) {
    // 输入过程中先不写入状态；失焦时再夹紧，避免出现非法属性值。
    if (commit) input.value = current;
    return;
  }
  const total = Number(requirements.points_total || 0);
  const attributes = getPath(state.characterSheet, requirements.attribute_path) || {};
  const currentSpent = attributeSpent(attributes, requirements);
  setPath(state.characterSheet, fieldPath, value);
  const nextSpent = attributeSpent(attributes, requirements);
  // 只阻止“继续增加”的点数超支；已经超支的旧卡仍可以通过降低属性修复。
  if (nextSpent > total && nextSpent >= currentSpent) {
    // 点数不足时回退，绝不把剩余点数显示成负数。
    const fallback = Number.isFinite(current) ? current : limits.minimum;
    setPath(state.characterSheet, fieldPath, fallback);
    if (commit) {
      input.value = fallback;
      showToast("属性点不足，已还原为调整前的数值");
    }
    return;
  }
  if (commit) input.value = value;
}

function updateCharacterPoints() {
  const requirements = state.characterData?.requirements;
  if (!requirements || !state.characterSheet) {
    el.characterPoints.hidden = true;
    el.characterWarnings.hidden = true;
    el.characterSave.disabled = false;
    setSectionPoints(
      ["attributes", "characteristics", "abilities", "skills"],
      ""
    );
    return;
  }
  const attributes =
    getPath(state.characterSheet, requirements.attribute_path) || {};
  const minimums = requirements.minimums || {};
  const maximums = requirements.maximums || {};
  const costMap = requirements.cost_map;
  let spent = 0;
  const warnings = [];
  for (const [key, minimum] of Object.entries(minimums)) {
    const value = Number(attributes[key] ?? minimum);
    if (!Number.isFinite(value) || value < Number(minimum)) {
      warnings.push(`${key.toUpperCase()} 低于最低要求 ${minimum}`);
    }
    if (maximums[key] !== undefined && value > Number(maximums[key])) {
      warnings.push(`${key.toUpperCase()} 超过上限 ${maximums[key]}`);
    }
    if (costMap) {
      spent +=
        Number(costMap[String(value)] ?? 0) -
        Number(costMap[String(minimum)] ?? 0);
    } else {
      spent += Math.max(0, value - Number(minimum));
    }
  }
  const total = Number(requirements.points_total || 0);
  const remaining = total - spent;
  setSectionPoints(
    ["attributes", "characteristics", "abilities"],
    total > 0
      ? `已用 ${spent}/${total} · 剩余 ${Math.max(0, remaining)}`
      : "",
    remaining < 0
  );
  let pointsText =
    `可追加属性点（在最低值之上）：已用 ${spent} / ${total}，` +
    `剩余 ${Math.max(0, remaining)}；` +
    "不要求全部用完。最低要求：" +
    Object.entries(minimums)
      .map(([key, value]) => `${key.toUpperCase()} ${value}`)
      .join("、");
  if (remaining < 0) warnings.push(`属性点超出 ${-remaining} 点`);

  const skillState = cocSkillState(requirements, attributes);
  if (skillState) {
    const skillRemaining = skillState.totalBudget - skillState.totalSpent;
    setSectionPoints(
      ["skills"],
      `已用 ${skillState.totalSpent}/${skillState.totalBudget} · 剩余 ${Math.max(
        0,
        skillRemaining
      )}`,
      skillRemaining < 0
    );
    pointsText +=
      `\n技能：${skillState.occupation.label}；` +
      `职业点 ${skillState.occupationSpent}/${skillState.occupationBudget}，` +
      `兴趣点 ${skillState.interestSpent}/${skillState.personalBudget}，` +
      `总预算 ${skillState.totalSpent}/${skillState.totalBudget}。`;
    if (
      skillState.credit < skillState.creditMin ||
      skillState.credit > skillState.creditMax
    ) {
      pointsText +=
        ` 信用评级建议 ${skillState.creditMin}-${skillState.creditMax}` +
        `（当前 ${skillState.credit}，主持人可放宽）。`;
    }
    if (skillState.occupationSpent > skillState.occupationBudget) {
      pointsText += " 注意：职业技能投入超过职业点，可用兴趣点补足。";
    }
    if (skillState.interestSpent > skillState.personalBudget) {
      pointsText +=
        " 注意：兴趣技能投入超过兴趣点，建议降低非职业技能或把相关技能纳入职业列表。";
    }
    warnings.push(...skillState.warnings);
  } else {
    setSectionPoints(["skills"], "");
  }
  // 蓝色汇总块不再展示；剩余点数只在属性/技能标题右侧显示。
  el.characterPoints.hidden = true;
  el.characterPoints.textContent = "";
  if (!String(state.characterSheet.name || "").trim()) {
    warnings.push("还需要一个角色名");
  }
  el.characterWarnings.hidden = !warnings.length;
  el.characterWarnings.textContent = warnings.join("；");
  el.characterSave.disabled = warnings.length > 0;
}

async function saveCharacter() {
  if (!state.activeProfile || !state.characterSheet) return;
  el.characterSave.disabled = true;
  try {
    if (state.editingCharacterId) {
      const editingId = state.editingCharacterId;
      const updated = await request(`/api/v1/me/characters/${editingId}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          profile_id: state.activeProfile.id,
          name: state.characterSheet.name,
          sheet: state.characterSheet,
        }),
      });
      state.editingCharacterId = null;
      const returnToRoom = state.returnToCreateRoom;
      closeDrawer(el.characterCreateView);
      if (returnToRoom && state.sessionId) {
        state.returnToCreateRoom = false;
        state.waitingPreview = null;
        await setRoomCharacter({
          source: "library",
          character_id: updated.id,
        });
        await loadWaitingCharacters();
        el.waitingCharacterSelect.value = `char-${updated.id}`;
        updateWaitingCharacterActionLabel();
        connectWebSocket();
      } else {
        await showLobby();
        openDrawer(el.charactersDrawer);
        await loadCharactersDrawer();
      }
      return;
    }
    if (state.returnToCreateRoom && state.sessionId) {
      state.session = await request(
        `/api/v1/rooms/${state.sessionId}/characters`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            profile_id: state.activeProfile.id,
            sheet: state.characterSheet,
          }),
        }
      );
      const createdId = state.session.created_character_id;
      state.returnToCreateRoom = false;
      state.waitingPreview = null;
      closeDrawer(el.characterCreateView);
      render();
      await loadWaitingCharacters();
      if (createdId) {
        el.waitingCharacterSelect.value = `char-${createdId}`;
      }
      connectWebSocket();
      return;
    }
    const created = await request("/api/v1/me/characters", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        profile_id: state.activeProfile.id,
        name: state.characterSheet.name,
        sheet: state.characterSheet,
        // 静默记录来源：房间内创建 / 大厅创建。
        origin: state.returnToCreateRoom ? "room" : "lobby",
      }),
    });
    closeDrawer(el.characterCreateView);
    if (state.returnToCreateRoom) {
      state.returnToCreateRoom = false;
      await setRoomCharacter({
        source: "library",
        character_id: created.id,
      });
      await loadWaitingCharacters();
    } else {
      await showLobby();
      openDrawer(el.charactersDrawer);
      await loadCharactersDrawer();
    }
  } catch (error) {
    if (error.code === "CHARACTER_LIMIT_REACHED") {
      const freed = await freeCharacterSlot();
      if (freed) {
        el.characterSave.disabled = false;
        await saveCharacter();
        return;
      }
    }
    showError(error.message);
  } finally {
    el.characterSave.disabled = false;
    updateCharacterPoints();
  }
}

async function freeCharacterSlot() {
  if (!state.activeProfile) return false;
  try {
    const data = await request(
      `/api/v1/me/characters?profile_id=${state.activeProfile.id}`
    );
    const candidates = (data.items || [])
      .filter((item) => !item.favorite)
      .sort((a, b) => a.id - b.id);
    if (!candidates.length) {
      showError("角色库已满，且全部角色都是收藏；请先取消一个收藏。");
      return false;
    }
    const oldest = candidates[0];
    if (
      !window.confirm(
        `角色库已满（50 个）。删除最早创建的非收藏角色「${oldest.name}」并继续？`
      )
    ) {
      return false;
    }
    await request(
      `/api/v1/me/characters/${oldest.id}?profile_id=${state.activeProfile.id}`,
      { method: "DELETE" }
    );
    return true;
  } catch (error) {
    showError(error.message);
    return false;
  }
}

function renderAgentMessages() {
  el.agentMessages.replaceChildren();
  if (!state.agentMessages.length) {
    const empty = document.createElement("p");
    empty.className = "muted";
    empty.textContent = "从一句话开始：你想扮演谁？";
    el.agentMessages.appendChild(empty);
    return;
  }
  state.agentMessages.forEach((message, index) => {
    const bubble = document.createElement("div");
    bubble.className = `agent-msg ${message.role}${
      message.pending ? " pending" : ""
    }`;
    const who = document.createElement("span");
    who.className = "who";
    who.textContent = message.role === "user" ? "你" : "角色 Agent";
    bubble.append(who, document.createTextNode(message.content));
    if (message.meta) {
      const meta = document.createElement("div");
      meta.className = "agent-meta";
      meta.textContent = message.meta;
      bubble.appendChild(meta);
    }
    if (message.role === "assistant" && !message.pending) {
      appendAgentFeedbackControl(bubble, {
        agentType: "character_agent",
        messageId: message.feedbackId || `character-agent-${index}`,
      });
    }
    el.agentMessages.appendChild(bubble);
  });
  el.agentMessages.scrollTop = el.agentMessages.scrollHeight;
}

function parseSseFrame(frame) {
  let event = "message";
  const dataLines = [];
  for (const rawLine of frame.split("\n")) {
    const line = rawLine.trimEnd();
    if (line.startsWith("event:")) event = line.slice(6).trim();
    else if (line.startsWith("data:")) dataLines.push(line.slice(5).replace(/^ /, ""));
  }
  if (!dataLines.length) return null;
  try {
    return { event, data: JSON.parse(dataLines.join("\n")) };
  } catch (error) {
    return null;
  }
}

async function streamCharacterChat(payload, handlers = {}) {
  const token = authToken();
  const mode = state.activeProfile?.slot;
  const headers = { "Content-Type": "application/json" };
  if (token) headers.Authorization = `Bearer ${token}`;
  if (mode) headers["X-Mode"] = mode;
  const response = await fetch("/api/v1/me/characters/chat/stream", {
    method: "POST",
    headers,
    body: JSON.stringify(payload),
  });
  if (!response.ok || !response.body) {
    throw new Error(`流式请求失败：${response.status}`);
  }
  const contentType = response.headers.get("content-type") || "";
  if (!contentType.includes("text/event-stream")) {
    throw new Error("服务端未返回流式响应");
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let finalPayload = null;
  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    // 某些代理会把换行改写成 CRLF；统一后再按空行切帧。
    buffer += decoder.decode(value, { stream: true });
    buffer = buffer.replace(/\r\n/g, "\n");
    let boundary = buffer.indexOf("\n\n");
    while (boundary >= 0) {
      const frame = buffer.slice(0, boundary);
      buffer = buffer.slice(boundary + 2);
      const parsed = parseSseFrame(frame);
      if (parsed?.event === "delta") handlers.onDelta?.(parsed.data.text || "");
      else if (parsed?.event === "status") handlers.onStatus?.(parsed.data.label || "");
      else if (parsed?.event === "done") finalPayload = parsed.data;
      else if (parsed?.event === "error") {
        throw new Error(parsed.data.message || "生成失败");
      }
      boundary = buffer.indexOf("\n\n");
    }
  }
  if (!finalPayload) throw new Error("流式响应提前结束");
  return finalPayload;
}

function applyAgentResponse(data, pendingIndex) {
  // 头像工具的结果立即预览；其他字段仍由“应用 Agent 建议”确认。
  if (data.sheet?.avatar && data.sheet.avatar !== state.characterSheet.avatar) {
    state.characterSheet.avatar = data.sheet.avatar;
    renderCharacterAvatar();
  }
  const warningText = (data.warnings || []).length
    ? `\n\n提示：${data.warnings.join("；")}`
    : "";
  const trace = data.trace || null;
  const meta = trace
    ? `本次：${trace.source} · ${(trace.latency_ms / 1000).toFixed(1)}s · ` +
      `${trace.total_tokens} tokens · $${Number(trace.cost_usd || 0).toFixed(6)}`
    : "";
  state.agentMessages[pendingIndex] = {
    role: "assistant",
    content: data.reply + warningText,
    meta,
  };
  state.agentSheet = data.sheet || null;
  el.agentApply.hidden = !state.agentSheet;
  renderAgentMessages();
}

async function sendAgentMessage() {
  const text = el.agentInput.value.trim();
  if (!text || !state.activeProfile) return;
  state.agentMessages.push({ role: "user", content: text });
  const payloadMessages = state.agentMessages.map((message) => ({
    role: message.role,
    content: message.content,
  }));
  const payload = {
    profile_id: state.activeProfile.id,
    messages: payloadMessages,
    draft: state.characterSheet,
    room_id: state.returnToCreateRoom ? state.sessionId : undefined,
  };
  const pendingIndex = state.agentMessages.push({
    role: "assistant",
    content: "正在理解你的设定…",
    pending: true,
  }) - 1;
  el.agentInput.value = "";
  renderAgentMessages();
  el.agentSend.disabled = true;
  try {
    let data;
    try {
      data = await streamCharacterChat(payload, {
        onStatus: (label) => {
          const message = state.agentMessages[pendingIndex];
          if (!message || !message.pending || !label) return;
          message.content = label;
          renderAgentMessages();
        },
        onDelta: (delta) => {
          const message = state.agentMessages[pendingIndex];
          if (!message || !delta) return;
          if (message.pending) {
            message.pending = false;
            message.content = "";
          }
          message.content += delta;
          renderAgentMessages();
        },
      });
    } catch (streamError) {
      // 流式不可用时退回整包接口，旧浏览器或反向代理仍能完成创建。
      const message = state.agentMessages[pendingIndex];
      if (message) message.pending = true;
      data = await request("/api/v1/me/characters/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
    }
    applyAgentResponse(data, pendingIndex);
  } catch (error) {
    state.agentMessages[pendingIndex] = {
      role: "assistant",
      content: "生成失败，请重试。",
    };
    renderAgentMessages();
    showError(error.message);
  } finally {
    el.agentSend.disabled = false;
  }
}

function applyAgentSheet() {
  if (!state.agentSheet) return;
  state.characterSheet = deepMerge(state.characterSheet, state.agentSheet);
  renderCharacterForm();
}

// ==================== 个人中心 ====================

function renderAuthBox() {
  const token = authToken();
  el.authForm.hidden = Boolean(token);
  el.authLogout.hidden = !token;
  el.authStatus.textContent = token
    ? `已登录：${state.user?.display_name || ""}`
    : "当前使用 demo 账号；注册或登录后切换到真实账号。";
}

async function submitAuth(mode) {
  const email = el.authEmail.value.trim();
  const password = el.authPassword.value;
  if (!email || !password) {
    showError("请填写邮箱和密码");
    return;
  }
  try {
    const path = mode === "register" ? "/api/v1/auth/register" : "/api/v1/auth/login";
    const data = await request(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(
        mode === "register"
          ? { email, password, display_name: el.authName.value.trim() }
          : { email, password }
      ),
    });
    window.localStorage.setItem("trpg.auth.token", data.token);
    window.location.reload();
  } catch (error) {
    showError(error.message);
  }
}

function logoutAuth() {
  window.localStorage.removeItem("trpg.auth.token");
  window.localStorage.removeItem("trpg.demo");
  window.location.reload();
}

function demoMode() {
  try {
    return window.localStorage.getItem("trpg.demo") === "1";
  } catch (error) {
    return false;
  }
}

function showAuthGate() {
  el.modeOverlay.hidden = true;
  el.authGate.hidden = false;
}

async function submitGateAuth(mode) {
  const email = el.authGateEmail.value.trim();
  const password = el.authGatePassword.value;
  if (!email || !password) {
    showError("请填写邮箱和密码");
    return;
  }
  try {
    const path =
      mode === "register" ? "/api/v1/auth/register" : "/api/v1/auth/login";
    const data = await request(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(
        mode === "register"
          ? {
              email,
              password,
              display_name: el.authGateName.value.trim(),
            }
          : { email, password }
      ),
    });
    window.localStorage.setItem("trpg.auth.token", data.token);
    window.localStorage.removeItem("trpg.demo");
    window.location.reload();
  } catch (error) {
    showError(error.message);
  }
}

async function enterDemoMode() {
  try {
    // 统一入口：demo 也走 Portal token，三个模式共享同一个演示账号。
    const data = await request("/api/v1/auth/demo", { method: "POST" });
    window.localStorage.setItem("trpg.auth.token", data.token);
    window.localStorage.removeItem("trpg.demo");
    window.location.reload();
  } catch (error) {
    // 直连单个模式服务时退回本地 demo。
    window.localStorage.setItem("trpg.demo", "1");
    window.location.reload();
  }
}

function loadSettings() {
  let settings = {};
  try {
    settings = JSON.parse(
      window.localStorage.getItem("trpg.settings") || "{}"
    );
  } catch (error) {
    settings = {};
  }
  el.settingOnline.checked = Boolean(settings.online);
  el.settingInvite.checked = settings.invite !== false;
  el.settingTraining.checked = Boolean(settings.training);
  el.settingReduceMotion.checked = Boolean(settings.reduceMotion);
}

function saveSettings() {
  const settings = {
    online: el.settingOnline.checked,
    invite: el.settingInvite.checked,
    training: el.settingTraining.checked,
    reduceMotion: el.settingReduceMotion.checked,
  };
  window.localStorage.setItem("trpg.settings", JSON.stringify(settings));
  document.body.classList.toggle(
    "reduce-motion",
    settings.reduceMotion
  );
}

async function loadWarehouse(query = state.warehouseQuery) {
  if (!state.activeProfile) return;
  state.warehouseQuery = query || "";
  if (el.warehouseStatus) el.warehouseStatus.textContent = "加载中…";
  try {
    const data = await request(
      `/api/v1/me/warehouse?profile_id=${state.activeProfile.id}&q=${encodeURIComponent(
        state.warehouseQuery
      )}`
    );
    state.warehouseItems = data.items || [];
    renderWarehouse();
  } catch (error) {
    if (el.warehouseStatus) el.warehouseStatus.textContent = "";
    showError(error.message);
  }
}

function renderWarehouse() {
  if (!el.warehouseList) return;
  el.warehouseList.replaceChildren();
  if (el.warehouseStatus) {
    el.warehouseStatus.textContent = state.warehouseItems.length
      ? `${state.warehouseItems.length} 件`
      : "";
  }
  if (!state.warehouseItems.length) {
    const empty = document.createElement("p");
    empty.className = "muted warehouse-empty";
    empty.textContent = state.warehouseQuery
      ? "没有匹配的道具"
      : "仓库是空的";
    el.warehouseList.appendChild(empty);
    return;
  }
  for (const item of state.warehouseItems) {
    const card = document.createElement("article");
    card.className = "warehouse-item";
    card.dataset.accountItemId = String(item.id);
    card.title = "双击或右键转移";
    const head = document.createElement("div");
    head.className = "warehouse-item-head";
    const name = document.createElement("strong");
    name.textContent = item.name || "未命名道具";
    const meta = document.createElement("span");
    meta.className = "muted";
    meta.textContent =
      item.uses_remaining === null || item.uses_remaining === undefined
        ? item.item_type || ""
        : `剩余 ${item.uses_remaining} 次`;
    head.append(name, meta);
    const desc = document.createElement("p");
    desc.className = "warehouse-desc";
    desc.textContent = item.description || "";
    const actions = document.createElement("div");
    actions.className = "warehouse-actions";
    const toBackpack = document.createElement("button");
    toBackpack.type = "button";
    toBackpack.className = "ghost tiny";
    toBackpack.dataset.warehouseToBackpack = String(item.id);
    toBackpack.textContent = "移入背包";
    actions.appendChild(toBackpack);
    if (state.sessionId && state.session?.status === "playing") {
      const withdraw = document.createElement("button");
      withdraw.type = "button";
      withdraw.className = "ghost tiny";
      withdraw.dataset.warehouseId = String(item.id);
      withdraw.textContent = "带入当前房间";
      actions.appendChild(withdraw);
    }
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "ghost tiny";
    remove.dataset.warehouseDelete = String(item.id);
    remove.textContent = "删除";
    actions.appendChild(remove);
    card.append(head, desc, actions);
    el.warehouseList.appendChild(card);
  }
}

async function loadAccountBackpack(query = state.accountBackpackQuery) {
  if (!state.activeProfile) return;
  state.accountBackpackQuery = query || "";
  if (el.accountBackpackStatus) {
    el.accountBackpackStatus.textContent = "加载中…";
  }
  try {
    const data = await request(
      `/api/v1/me/backpack?profile_id=${state.activeProfile.id}&q=${encodeURIComponent(
        state.accountBackpackQuery
      )}`
    );
    state.accountBackpackItems = data.items || [];
    renderAccountBackpack();
  } catch (error) {
    if (el.accountBackpackStatus) {
      el.accountBackpackStatus.textContent = "";
    }
    showError(error.message);
  }
}

function renderAccountBackpack() {
  if (!el.accountBackpackList) return;
  el.accountBackpackList.replaceChildren();
  if (el.accountBackpackStatus) {
    el.accountBackpackStatus.textContent = state.accountBackpackItems.length
      ? `${state.accountBackpackItems.length} 件`
      : "";
  }
  if (!state.accountBackpackItems.length) {
    const empty = document.createElement("p");
    empty.className = "muted warehouse-empty";
    empty.textContent = state.accountBackpackQuery
      ? "没有匹配的道具"
      : "账号背包是空的";
    el.accountBackpackList.appendChild(empty);
    return;
  }
  for (const item of state.accountBackpackItems) {
    const card = document.createElement("article");
    card.className = "warehouse-item";
    card.dataset.accountItemId = String(item.id);
    card.title = "双击或右键转移";
    const head = document.createElement("div");
    head.className = "warehouse-item-head";
    const name = document.createElement("strong");
    name.textContent = item.name || "未命名道具";
    const meta = document.createElement("span");
    meta.className = "muted";
    meta.textContent =
      item.uses_remaining === null || item.uses_remaining === undefined
        ? item.item_type || ""
        : `剩余 ${item.uses_remaining} 次`;
    head.append(name, meta);
    const desc = document.createElement("p");
    desc.className = "warehouse-desc";
    desc.textContent = item.description || "";
    const actions = document.createElement("div");
    actions.className = "warehouse-actions";
    const toWarehouse = document.createElement("button");
    toWarehouse.type = "button";
    toWarehouse.className = "ghost tiny";
    toWarehouse.dataset.backpackToWarehouse = String(item.id);
    toWarehouse.textContent = "移入仓库";
    actions.appendChild(toWarehouse);
    if (state.sessionId && state.session?.status === "playing") {
      const withdraw = document.createElement("button");
      withdraw.type = "button";
      withdraw.className = "ghost tiny";
      withdraw.dataset.warehouseId = String(item.id);
      withdraw.textContent = "带入当前房间";
      actions.appendChild(withdraw);
    }
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "ghost tiny";
    remove.dataset.backpackDelete = String(item.id);
    remove.textContent = "删除";
    actions.appendChild(remove);
    card.append(head, desc, actions);
    el.accountBackpackList.appendChild(card);
  }
}

async function moveWarehouseToBackpack(itemId) {
  if (!state.activeProfile) return;
  try {
    await request(
      `/api/v1/me/warehouse/${itemId}/to-backpack?profile_id=${state.activeProfile.id}`,
      { method: "POST" }
    );
    await loadWarehouse();
    await loadAccountBackpack();
    await loadWarehouseHistory();
  } catch (error) {
    showError(error.message);
  }
}

async function moveBackpackToWarehouse(itemId) {
  if (!state.activeProfile) return;
  try {
    await request(
      `/api/v1/me/backpack/${itemId}/to-warehouse?profile_id=${state.activeProfile.id}`,
      { method: "POST" }
    );
    await loadAccountBackpack();
    await loadWarehouse();
    await loadWarehouseHistory();
  } catch (error) {
    showError(error.message);
  }
}

async function loadWarehouseHistory() {
  if (!state.activeProfile) return;
  try {
    const data = await request(
      `/api/v1/me/warehouse/history?profile_id=${state.activeProfile.id}&limit=20`
    );
    state.warehouseHistory = data.items || [];
    renderWarehouseHistory();
  } catch (error) {
    state.warehouseHistory = [];
    renderWarehouseHistory();
  }
}

function renderWarehouseHistory() {
  if (!el.warehouseHistory) return;
  el.warehouseHistory.replaceChildren();
  if (!state.warehouseHistory.length) {
    const empty = document.createElement("p");
    empty.className = "muted warehouse-empty";
    empty.textContent = "暂无操作";
    el.warehouseHistory.appendChild(empty);
    return;
  }
  const labels = {
    move_to_backpack: "移入背包",
    move_to_warehouse: "移入仓库",
    withdraw: "带入房间",
    deposit: "存入背包",
    return: "归还",
    delete: "删除",
  };
  for (const event of state.warehouseHistory) {
    const row = document.createElement("p");
    row.className = "warehouse-history-item";
    const name = event.payload?.name || `#${event.item_id}`;
    const label = labels[event.action] || event.action;
    const when = event.created_at
      ? new Date(event.created_at).toLocaleString()
      : "";
    row.textContent = `${label}「${name}」${when ? ` · ${when}` : ""}`;
    el.warehouseHistory.appendChild(row);
  }
}

async function deleteAccountItem(itemId, container) {
  if (!state.activeProfile) return;
  if (!window.confirm("确定删除这个道具？删除后不可撤销。")) return;
  const path =
    container === "warehouse"
      ? `/api/v1/me/warehouse/${itemId}?profile_id=${state.activeProfile.id}`
      : `/api/v1/me/backpack/${itemId}?profile_id=${state.activeProfile.id}`;
  try {
    await request(path, { method: "DELETE" });
    showToast("已删除");
    await loadWarehouse();
    await loadAccountBackpack();
    await loadWarehouseHistory();
  } catch (error) {
    showError(error.message);
  }
}

function hideTransferMenu() {
  state.pendingTransfer = null;
  if (el.transferMenu) el.transferMenu.hidden = true;
}

function showTransferMenu(event, label, action) {
  if (!el.transferMenu || !el.transferMenuAction) return;
  event.preventDefault();
  state.pendingTransfer = action;
  el.transferMenuAction.textContent = label;
  el.transferMenu.hidden = false;
  const menuWidth = 160;
  const left = Math.min(event.clientX, window.innerWidth - menuWidth - 8);
  const top = Math.min(event.clientY, window.innerHeight - 56);
  el.transferMenu.style.left = `${Math.max(8, left)}px`;
  el.transferMenu.style.top = `${Math.max(8, top)}px`;
}

function openWarehouseDrawer() {
  if (el.warehouseSearch) el.warehouseSearch.value = state.warehouseQuery;
  if (el.accountBackpackSearch) {
    el.accountBackpackSearch.value = state.accountBackpackQuery;
  }
  openDrawer(el.warehouseDrawer);
  loadWarehouse();
  loadAccountBackpack();
  loadWarehouseHistory();
}

function openAccountDrawer() {
  el.accountName.textContent = state.user
    ? `${state.user.display_name} · ${
        state.user.email || state.user.public_id
      }`
    : "未登录";
  renderAuthBox();
  el.accountProfiles.replaceChildren();
  for (const profile of state.profiles) {
    const row = document.createElement("div");
    row.className = "roster-row";
    const name = document.createElement("strong");
    const meta = MODE_META[profile.slot] || { title: profile.slot };
    name.textContent = `${meta.title} · ${profile.display_name}`;
    const badge = document.createElement("span");
    const active = profile.slot === state.activeProfile?.slot;
    badge.className = active ? "badge" : "muted";
    badge.textContent = active ? "当前" : "档案";
    row.append(name, badge);
    el.accountProfiles.appendChild(row);
  }
  openDrawer(el.accountDrawer);
}

// ==================== 事件绑定 ====================

el.quickMatch.addEventListener("click", openMatchModal);
el.createRoom.addEventListener("click", openCreateRoom);
el.roomStorySource.addEventListener("change", () => {
  const source = el.roomStorySource.value;
  el.presetSection.hidden = source !== "preset";
  applyCreateTagVisibility(source);
  let activePreset = null;
  if (source === "preset") {
    activePreset =
      roomPreset(state.selectedPresetId) ||
      state.lobbyData?.lobby?.official_presets?.[0];
    if (activePreset) {
      renderPresetPregens(activePreset);
      applyPresetDuration(activePreset);
    }
  }
  applyPresetTierVisibility(source, activePreset);
});
el.roomDmMode?.addEventListener("change", () => {
  const source = el.roomStorySource.value;
  let activePreset = null;
  if (source === "preset") {
    activePreset =
      roomPreset(state.selectedPresetId) ||
      state.lobbyData?.lobby?.official_presets?.[0] ||
      null;
  }
  applyPresetTierVisibility(source, activePreset);
});
el.cancelCreateRoom.addEventListener("click", () =>
  closeDrawer(el.createRoomModal)
);
el.confirmCreateRoom.addEventListener("click", createRoomFromModal);
el.storyPrepForm.addEventListener("submit", (event) => {
  event.preventDefault();
  const text = el.storyPrepInput.value;
  el.storyPrepInput.value = "";
  sendStoryPrep(text);
});
el.storyPrepConfirm.addEventListener("click", confirmStoryPrep);
el.gmAssistForm.addEventListener("submit", (event) => {
  event.preventDefault();
  const text = el.gmAssistInput.value;
  el.gmAssistInput.value = "";
  sendGmAssist(text);
});
el.roomCreateCharacter.addEventListener(
  "click",
  handleWaitingCharacterAction
);
el.waitingCharacterSelect.addEventListener("change", () => {
  updateWaitingCharacterActionLabel();
  updateWaitingCharacterPreview();
  const selected = selectedWaitingMember();
  // AI 角色直接在下拉变化时落库，避免“选了但没点更换角色”时切换成员又回退。
  if (selected?.is_ai && isCurrentHost()) {
    handleWaitingCharacterAction();
    return;
  }
  // 房主选预设角色也即时生效：否则“选中但没点使用预设角色”时，
  // 加 AI 会清掉未提交预览，看起来像角色被重置回原来的侦探。
  const currentMember = currentWaitingMember();
  if (
    selected &&
    currentMember &&
    selected.member_id === currentMember.member_id &&
    el.waitingCharacterSelect.value.startsWith("pregen:")
  ) {
    handleWaitingCharacterAction();
  }
});
el.characterFavoriteBtn.addEventListener("click", toggleCharacterFavorite);
el.characterDeleteBtn.addEventListener("click", deleteCharacter);
el.createCharacterBtn.addEventListener("click", () =>
  openCharacterCreate(false)
);
el.importCharacterBtn.addEventListener("click", () =>
  el.importCharacterFile.click()
);
el.importCharacterFile.addEventListener("change", importCharacterFile);
el.cancelMatch.addEventListener("click", () => closeDrawer(el.matchModal));
el.startMatch.addEventListener("click", startMatch);
el.readyBtn.addEventListener("click", toggleReady);
el.waitingChatForm.addEventListener("submit", (event) => {
  event.preventDefault();
  const text = el.waitingChatInput.value;
  el.waitingChatInput.value = "";
  sendWaitingChat(text);
});
if (el.waitingChatTarget) {
  el.waitingChatTarget.addEventListener("change", syncWaitingChatTarget);
}
el.addAiBtn.addEventListener("click", addAiMember);
el.retainCharacterBtn.addEventListener("click", retainCharacter);
el.startRoomBtn.addEventListener("click", startRoom);
el.cancelRoomBtn.addEventListener("click", () => roomControl("cancel"));
el.pauseRoomBtn.addEventListener("click", () => roomControl("pause"));
el.resumeRoomBtn.addEventListener("click", () => roomControl("resume"));
el.endRoomBtn.addEventListener("click", () => roomControl("end"));
bindBackpackEvents();
el.lobbySwitchMode.addEventListener("click", showModeOverlay);
el.backLobby.addEventListener("click", showLobby);
el.notebookAdd.addEventListener("click", () => {
  addNotebookEntry(el.notebookInput.value, "手写");
  el.notebookInput.value = "";
});
el.notebookAddSelection?.addEventListener("click", () => {
  const selected =
    window.getSelection()?.toString().trim() || state.pendingSelection;
  if (!selected) {
    showToast("先在对话中选中文字");
    return;
  }
  addNotebookEntry(selected, "选中");
  state.pendingSelection = "";
});
el.notebookInput.addEventListener("keydown", (event) => {
  if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
    event.preventDefault();
    addNotebookEntry(el.notebookInput.value, "手写");
    el.notebookInput.value = "";
  }
});
el.notebookClear.addEventListener("click", () => {
  if (!state.notebook.length) return;
  if (!window.confirm("清空本房间的笔记本？")) return;
  state.notebook = [];
  saveNotebook();
  renderNotebook();
  showToast("笔记本已清空");
});
el.roomSearch.addEventListener("input", () => {
  state.roomFilter = el.roomSearch.value;
  renderRooms(state.lobbyData?.lobby?.rooms || []);
});
el.roomTagToggle.addEventListener("click", () => {
  state.roomTagExpanded = !state.roomTagExpanded;
  renderRoomTagFilter();
});
el.friendsBtn.addEventListener("click", () => openDrawer(el.friendsDrawer));
el.accountBtn.addEventListener("click", openAccountDrawer);
el.modeAccountCenter.addEventListener("click", openAccountDrawer);
el.modeAccountLogout.addEventListener("click", logoutAuth);
el.authLogin.addEventListener("click", () => submitAuth("login"));
el.authRegister.addEventListener("click", () => submitAuth("register"));
el.authLogout.addEventListener("click", logoutAuth);
el.authGateLogin.addEventListener("click", () => submitGateAuth("login"));
el.authGateRegister.addEventListener("click", () => submitGateAuth("register"));
el.authGateDemo.addEventListener("click", enterDemoMode);
el.settingsBtn.addEventListener("click", () => {
  loadSettings();
  openDrawer(el.settingsDrawer);
});
el.settingsSwitchAccount.addEventListener("click", logoutAuth);
for (const input of [
  el.settingOnline,
  el.settingInvite,
  el.settingTraining,
  el.settingReduceMotion,
]) {
  input.addEventListener("change", saveSettings);
}
loadSettings();
el.charactersBtn.addEventListener("click", async () => {
  openDrawer(el.charactersDrawer);
  await loadCharactersDrawer();
});
el.warehouseBtn.addEventListener("click", openWarehouseDrawer);
el.warehouseList?.addEventListener("click", (event) => {
  const withdraw = event.target.closest("button[data-warehouse-id]");
  if (withdraw) {
    withdrawWarehouseItem(Number(withdraw.dataset.warehouseId));
    return;
  }
  const toBackpack = event.target.closest("button[data-warehouse-to-backpack]");
  if (toBackpack) {
    moveWarehouseToBackpack(Number(toBackpack.dataset.warehouseToBackpack));
    return;
  }
  const remove = event.target.closest("button[data-warehouse-delete]");
  if (remove) {
    deleteAccountItem(Number(remove.dataset.warehouseDelete), "warehouse");
  }
});
el.accountBackpackList?.addEventListener("click", (event) => {
  const toWarehouse = event.target.closest("button[data-backpack-to-warehouse]");
  if (toWarehouse) {
    moveBackpackToWarehouse(Number(toWarehouse.dataset.backpackToWarehouse));
    return;
  }
  const remove = event.target.closest("button[data-backpack-delete]");
  if (remove) {
    deleteAccountItem(Number(remove.dataset.backpackDelete), "backpack");
    return;
  }
  const withdraw = event.target.closest("button[data-warehouse-id]");
  if (withdraw) {
    withdrawWarehouseItem(Number(withdraw.dataset.warehouseId));
  }
});
el.warehouseList?.addEventListener("dblclick", (event) => {
  if (event.target.closest("button")) return;
  const card = event.target.closest("[data-account-item-id]");
  if (card) {
    moveWarehouseToBackpack(Number(card.dataset.accountItemId));
  }
});
el.warehouseList?.addEventListener("contextmenu", (event) => {
  const card = event.target.closest("[data-account-item-id]");
  if (!card) return;
  showTransferMenu(event, "移入背包", () =>
    moveWarehouseToBackpack(Number(card.dataset.accountItemId))
  );
});
el.accountBackpackList?.addEventListener("dblclick", (event) => {
  if (event.target.closest("button")) return;
  const card = event.target.closest("[data-account-item-id]");
  if (card) {
    moveBackpackToWarehouse(Number(card.dataset.accountItemId));
  }
});
el.accountBackpackList?.addEventListener("contextmenu", (event) => {
  const card = event.target.closest("[data-account-item-id]");
  if (!card) return;
  showTransferMenu(event, "移入仓库", () =>
    moveBackpackToWarehouse(Number(card.dataset.accountItemId))
  );
});
el.transferMenuAction?.addEventListener("click", () => {
  const action = state.pendingTransfer;
  hideTransferMenu();
  if (typeof action === "function") action();
});
document.addEventListener("click", (event) => {
  if (
    el.transferMenu &&
    !el.transferMenu.hidden &&
    !el.transferMenu.contains(event.target)
  ) {
    hideTransferMenu();
  }
});
document.addEventListener("scroll", hideTransferMenu, true);
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") hideTransferMenu();
});
el.warehouseSearch?.addEventListener("input", () => {
  if (state.warehouseTimer) clearTimeout(state.warehouseTimer);
  state.warehouseTimer = setTimeout(
    () => loadWarehouse(el.warehouseSearch.value),
    200
  );
});
el.accountBackpackSearch?.addEventListener("input", () => {
  if (state.accountBackpackTimer) clearTimeout(state.accountBackpackTimer);
  state.accountBackpackTimer = setTimeout(
    () => loadAccountBackpack(el.accountBackpackSearch.value),
    200
  );
});
el.characterSave.addEventListener("click", saveCharacter);
el.characterAvatar.addEventListener("click", pickAvatar);
el.characterAvatarFile.addEventListener("change", handleAvatarFile);
el.avatarImportBtn.addEventListener("click", () =>
  el.characterAvatarFile.click()
);
el.avatarAgentBtn.addEventListener("click", () => {
  // 复用同一个角色 Agent，只是把“生成头像”作为一句工具请求发过去。
  el.avatarPicker.hidden = true;
  el.agentInput.value = "帮我生成一个适合这个角色的头像";
  sendAgentMessage();
});
el.agentApply.addEventListener("click", applyAgentSheet);
el.agentForm.addEventListener("submit", (event) => {
  event.preventDefault();
  sendAgentMessage();
});
for (const button of document.querySelectorAll(".drawer-close")) {
  button.addEventListener("click", () => {
    closeDrawer(document.getElementById(button.dataset.drawer));
  });
}
for (const drawer of [
  el.friendsDrawer,
  el.charactersDrawer,
  el.warehouseDrawer,
  el.createRoomModal,
  el.matchModal,
  el.accountDrawer,
  el.characterCreateView,
  el.zoneDetailModal,
]) {
  drawer.addEventListener("click", (event) => {
    if (event.target === drawer) closeDrawer(drawer);
  });
}
el.input.addEventListener("input", () => {
  if (!el.input.value.trim()) {
    state.actionStartedAt = null;
    state.actionEditCount = 0;
    return;
  }
  if (!state.actionStartedAt) state.actionStartedAt = Date.now();
  state.actionEditCount += 1;
});
el.questionInput.addEventListener("input", () => {
  if (!state.questionStartedAt) state.questionStartedAt = Date.now();
  state.questionEditCount += 1;
});
function queueAction(text) {
  const clean = String(text || "").trim();
  if (!clean) return;
  if (state.actionSending) {
    // 其它玩家行动处理中：排队等待当前回合结束，最多保留 3 条。
    state.actionQueue.push(clean);
    if (state.actionQueue.length > 3) {
      state.actionQueue = state.actionQueue.slice(-3);
    }
    el.input.value = "";
    return;
  }
  if (state.actionDebounceTimer) clearTimeout(state.actionDebounceTimer);
  state.actionDebounceTimer = setTimeout(() => {
    state.actionDebounceTimer = null;
    sendAction(clean);
  }, 300);
}

el.composer.addEventListener("submit", (event) => {
  event.preventDefault();
  queueAction(el.input.value);
});
el.endingClose?.addEventListener("click", () => closeDrawer(el.endingModal));
el.waitingStoryInjection?.addEventListener("change", () => {
  updateStoryInjection(el.waitingStoryInjection.value);
});
el.map3dToggle?.addEventListener("click", () => {
  setMapView(state.mapView === "3d" ? "2d" : "3d");
});
el.scene3dReset?.addEventListener("click", () => {
  Object.assign(state.scene3d, SCENE3D_DEFAULT_CAMERA);
  applyScene3DCamera();
});
if (el.scene3dViewport) {
  const viewport = el.scene3dViewport;
  viewport.addEventListener("pointerdown", (event) => {
    if (event.button !== 0) return;
    state.scene3d.pointer = {
      id: event.pointerId,
      x: event.clientX,
      y: event.clientY,
      moved: false,
    };
    viewport.classList.add("dragging");
    try {
      viewport.setPointerCapture(event.pointerId);
    } catch (error) {
      /* 某些浏览器/合成事件不支持指针捕获，拖动仍可用。 */
    }
  });
  viewport.addEventListener("pointermove", (event) => {
    const pointer = state.scene3d.pointer;
    if (!pointer || pointer.id !== event.pointerId) return;
    const dx = event.clientX - pointer.x;
    const dy = event.clientY - pointer.y;
    pointer.x = event.clientX;
    pointer.y = event.clientY;
    if (Math.abs(dx) + Math.abs(dy) > 1.5) pointer.moved = true;
    state.scene3d.rot = Math.max(
      -180,
      Math.min(180, state.scene3d.rot + dx * 0.45)
    );
    state.scene3d.tilt = Math.max(
      38,
      Math.min(76, state.scene3d.tilt - dy * 0.3)
    );
    applyScene3DCamera();
  });
  const endDrag = (event) => {
    const pointer = state.scene3d.pointer;
    if (!pointer || pointer.id !== event.pointerId) return;
    if (pointer.moved) state.scene3d.dragEndAt = Date.now();
    state.scene3d.pointer = null;
    viewport.classList.remove("dragging");
    try {
      viewport.releasePointerCapture(event.pointerId);
    } catch (error) {
      /* 捕获未建立时忽略。 */
    }
  };
  viewport.addEventListener("pointerup", endDrag);
  viewport.addEventListener("pointercancel", endDrag);
}
el.tabAction.addEventListener("click", () => setRoomMode("action"));
el.tabDiscussion.addEventListener("click", () => setRoomMode("discussion"));
el.actionScopeBtn.addEventListener("click", () => {
  const wasSolo = state.soloAction;
  state.soloAction = !state.soloAction;
  render();
  if (wasSolo) rejoinParty();
});
el.discussionForm.addEventListener("submit", (event) => {
  event.preventDefault();
  sendDiscussion(el.discussionInput.value);
});
el.micBtn.addEventListener("click", toggleMic);
el.roomSettingsBtn.addEventListener("click", openRoomSettings);
el.settingAiAutoProposal?.addEventListener("change", saveRoomSettings);
el.settingStoryChain?.addEventListener("change", saveRoomSettings);
el.settingTemporaryBranch?.addEventListener("change", saveRoomSettings);
setupMic();
updateMicButton();
el.questionSubmit.addEventListener("click", () =>
  answerQuestion(el.questionInput.value)
);
el.feedbackSubmit.addEventListener("click", submitFeedback);
el.questionInput.addEventListener("keydown", (event) => {
  if (event.key === "Enter") {
    event.preventDefault();
    answerQuestion(el.questionInput.value);
  }
});

// 真实游玩时间每秒本地跳动；轮询与发送返回后会重新校准。
setInterval(() => {
  if (!state.session || el.gameView.hidden) return;
  el.clock.textContent = playClockLabel();
}, 1000);

if (!authToken() && !demoMode()) {
  showAuthGate();
} else {
  loadProfiles().catch((error) => {
    // 旧的本地 demo 标记或过期 token 在 Portal 下会得到 401；
    // 清掉本地状态并回到登录页，而不是停在空模式页。
    if (error.status === 401) {
      window.localStorage.removeItem("trpg.auth.token");
      window.localStorage.removeItem("trpg.demo");
      showAuthGate();
      return;
    }
    showError(error.message);
    el.modeGrid.replaceChildren();
    const message = document.createElement("div");
    message.className = "mode-loading";
    message.textContent = error.message;
    el.modeGrid.appendChild(message);
  });
}
