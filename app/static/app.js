const state = {
  sessionId: null,
  session: null,
  profiles: [],
  activeProfile: null,
  lobbyData: null,
  roomFilter: "",
  selectedPresetId: null,
  polling: null,
};

// 登录后的模式选择卡片：图片 + 标题 + 一段描述。
const MODE_META = {
  coc: {
    title: "CoC",
    image: "/static/images/coc.svg",
    alt: "月下的钟楼与宇宙恐怖",
    description:
      "宇宙恐怖调查员：d100 检定、理智损失与不可名状的低语。今晚，盐沼镇多出了第十三声钟。",
  },
  dnd: {
    title: "DnD",
    image: "/static/images/dnd.svg",
    alt: "石拱门、长剑与二十面骰",
    description:
      "d20 奇幻冒险：属性检定、豁免、AC 与法术位。灰石祭坛下，有人念着你的名字。",
  },
  custom: {
    title: "自定义",
    image: "/static/images/custom.svg",
    alt: "暴风雨中的灯塔",
    description:
      "自研 d100：暴风雨、灯塔与旧谜团。旧版与新版规则并存，房间会锁定开局版本。",
  },
};

// 每个档案默认使用的规则、内容包、模组与预制卡。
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
  roomList: document.getElementById("room-list"),
  createRoomModal: document.getElementById("create-room-modal"),
  presetOptions: document.getElementById("preset-options"),
  roomTitleInput: document.getElementById("room-title-input"),
  roomDifficulty: document.getElementById("room-difficulty"),
  cancelCreateRoom: document.getElementById("cancel-create-room"),
  confirmCreateRoom: document.getElementById("confirm-create-room"),
  // 对局
  gameView: document.getElementById("game-view"),
  title: document.getElementById("room-title"),
  meta: document.getElementById("room-meta"),
  clock: document.getElementById("clock"),
  messages: document.getElementById("messages"),
  composer: document.getElementById("composer"),
  input: document.getElementById("action-input"),
  send: document.getElementById("send-btn"),
  character: document.getElementById("character"),
  map: document.getElementById("map"),
  license: document.getElementById("license"),
  playerName: document.getElementById("player-name"),
  rulesetHint: document.getElementById("ruleset-hint"),
  backLobby: document.getElementById("back-lobby-btn"),
  error: document.getElementById("error"),
  // 抽屉
  friendsDrawer: document.getElementById("friends-drawer"),
  charactersDrawer: document.getElementById("characters-drawer"),
  charactersList: document.getElementById("characters-list"),
};

function showError(message) {
  el.error.hidden = false;
  el.error.textContent = message;
  setTimeout(() => (el.error.hidden = true), 5000);
}

async function request(url, options = {}) {
  const response = await fetch(url, options);
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(data?.error?.message || `请求失败：${response.status}`);
  }
  return data;
}

// ==================== 模式选择 ====================

async function loadProfiles() {
  const body = await request("/api/v1/me");
  state.profiles = body.profiles || [];
  state.activeProfile = body.active_profile || null;
  el.playerName.textContent = body.user?.display_name || "测试玩家";
  updateLobbyModeLabel();
  showModeOverlay();
}

function renderModeCards() {
  el.modeGrid.replaceChildren();
  if (!state.profiles.length) {
    const empty = document.createElement("div");
    empty.className = "mode-loading";
    empty.textContent = "没有可用档案";
    el.modeGrid.appendChild(empty);
    return;
  }
  for (const profile of state.profiles) {
    const meta =
      MODE_META[profile.slot] || {
        title: profile.display_name,
        image: MODE_META.custom.image,
        alt: profile.display_name,
        description: "进入这条档案。",
      };
    const card = document.createElement("button");
    card.type = "button";
    card.className = `mode-card${
      profile.id === state.activeProfile?.id ? " active" : ""
    }`;
    card.setAttribute("aria-label", `${meta.title}：${meta.description}`);

    const image = document.createElement("img");
    image.src = meta.image;
    image.alt = meta.alt;
    image.loading = "lazy";

    const body = document.createElement("div");
    body.className = "mode-body";
    const title = document.createElement("h3");
    title.textContent = meta.title;
    const description = document.createElement("p");
    description.textContent = meta.description;
    body.append(title, description);

    card.append(image, body);
    card.addEventListener("click", () => selectMode(profile));
    el.modeGrid.appendChild(card);
  }
}

function showModeOverlay() {
  el.modeOverlay.hidden = false;
  renderModeCards();
}

async function selectMode(profile) {
  try {
    state.activeProfile = await request("/api/v1/me/active-profile", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ profile_id: profile.id }),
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
  if (state.polling) {
    clearInterval(state.polling);
    state.polling = null;
  }
  el.modeOverlay.hidden = true;
  el.gameView.hidden = true;
  el.lobbyView.hidden = false;
  el.input.disabled = true;
  el.send.disabled = true;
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

  if (lobby.features.graveyard) {
    el.lobbyGraveyardCard.hidden = false;
    renderRoster(el.lobbyGraveyard, lobby.graveyard, null, "墓地");
  } else {
    el.lobbyGraveyardCard.hidden = true;
    el.lobbyGraveyard.replaceChildren();
  }
  renderRooms(lobby.rooms || []);
}

function renderRooms(rooms) {
  const query = state.roomFilter.trim().toLowerCase();
  const filtered = rooms.filter(
    (room) =>
      !query ||
      room.code.toLowerCase().includes(query) ||
      room.title.toLowerCase().includes(query)
  );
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
    meta.textContent = `${room.status === "playing" ? "进行中" : "等待中"} · ${
      room.member_count
    }/${room.max_players} 人 · ${room.host_name}`;
    info.append(title, meta);

    let action;
    if (room.mine) {
      action = document.createElement("button");
      action.className = "ghost";
      action.textContent = room.status === "playing" ? "继续" : "进入";
      action.addEventListener("click", () => enterRoom(room.id));
    } else {
      action = document.createElement("span");
      action.className = "muted";
      action.textContent = "非房主";
    }

    row.append(info, action);
    el.roomList.appendChild(row);
  }
}

async function enterRoom(roomId) {
  try {
    let view = await request(`/api/v1/rooms/${roomId}`);
    if (view.status === "lobby") {
      view = await request(`/api/v1/rooms/${roomId}/start`, {
        method: "POST",
      });
    }
    state.sessionId = roomId;
    state.session = view;
    showGame();
    render();
    el.input.disabled = view.ended;
    el.send.disabled = view.ended;
    if (!view.ended) {
      el.input.focus();
      startPolling();
    }
  } catch (error) {
    showError(error.message);
  }
}

function openCreateRoom() {
  const lobby = state.lobbyData?.lobby;
  if (!lobby) {
    showError("大厅还没有加载完成");
    return;
  }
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
    meta.textContent = `${preset.duration_min} 分钟 · ${
      players.min || 1
    }-${players.max || 4} 人`;
    const premise = document.createElement("p");
    premise.className = "muted";
    premise.textContent = preset.premise || "";
    option.append(title, meta, premise);
    option.addEventListener("click", () => {
      state.selectedPresetId = preset.id;
      for (const child of el.presetOptions.children) {
        child.classList.toggle("selected", child === option);
      }
      el.roomTitleInput.value = preset.title;
    });
    el.presetOptions.appendChild(option);
  }
  el.roomTitleInput.value = presets[0]?.title || "";
  el.roomDifficulty.value = "standard";
  openDrawer(el.createRoomModal);
}

async function createRoomFromModal() {
  const lobby = state.lobbyData?.lobby;
  if (!lobby) return;
  const presets = lobby.official_presets || [];
  const preset =
    presets.find((item) => item.id === state.selectedPresetId) || presets[0];
  if (!preset) {
    showError("没有可用的官方预设");
    return;
  }
  const pack = lobby.content_pack || {};
  const options = {
    ruleset_id: lobby.ruleset.id,
    ruleset_version: lobby.ruleset.version,
    content_pack_id: preset.content_pack_id || pack.id,
    content_pack_version: preset.content_pack_version || pack.version,
    module_id: preset.id,
    difficulty: el.roomDifficulty.value,
    title: el.roomTitleInput.value.trim() || preset.title,
    character: lobby.pregen
      ? { source: "pregen", id: lobby.pregen.id }
      : undefined,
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

async function startGame(options = null) {
  if (!state.activeProfile) {
    showModeOverlay();
    return;
  }
  const slot = state.activeProfile.slot || "custom";
  const config = options || ROOM_CONFIG[slot] || ROOM_CONFIG.custom;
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
    state.session = await request(`/api/v1/rooms/${state.sessionId}/start`, {
      method: "POST",
    });
    render();
    showGame();
    el.input.disabled = false;
    el.send.disabled = false;
    el.input.focus();
    startPolling();
  } catch (error) {
    showError(error.message);
  }
}

function startPolling() {
  if (state.polling) clearInterval(state.polling);
  state.polling = setInterval(refresh, 2500);
}

async function refresh() {
  if (!state.sessionId || state.session?.ended) return;
  try {
    state.session = await request(`/api/v1/rooms/${state.sessionId}`);
    render();
  } catch (error) {
    showError(error.message);
  }
}

async function sendAction(text) {
  if (!state.sessionId || !text.trim()) return;
  el.send.disabled = true;
  try {
    state.session = await request(
      `/api/v1/rooms/${state.sessionId}/actions`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text: text.trim() }),
      }
    );
    el.input.value = "";
    render();
    if (state.session.ended) {
      el.input.disabled = true;
      el.send.disabled = true;
    } else {
      el.send.disabled = false;
      el.input.focus();
    }
  } catch (error) {
    el.send.disabled = false;
    showError(error.message);
  }
}

function render() {
  const session = state.session;
  if (!session) return;
  const ruleset = session.ruleset || {};
  el.title.textContent = session.title;
  el.meta.textContent = `${ruleset.name || ""} ${
    ruleset.version || ""
  } · ${session.target_min} 分钟 · ${session.status}`;
  el.clock.textContent = `${String(session.clock_min).padStart(2, "0")}:00 / ${
    session.target_min
  }m`;
  el.rulesetHint.textContent = `${ruleset.name || ""} ${
    ruleset.version || ""
  }`;
  renderMessages(session.messages);
  if (session.character_panel) {
    renderPanel(session.character_panel);
  } else {
    renderFallbackCharacter(session.character);
  }
  renderMap(session.map);
  renderLicense(session.ruleset);
  if (session.ended && state.polling) {
    clearInterval(state.polling);
    state.polling = null;
  }
}

function renderMessages(messages) {
  el.messages.replaceChildren();
  if (!messages.length) {
    const empty = document.createElement("div");
    empty.className = "empty";
    empty.textContent = "点“开始一局”，AI 会给出背景和当前局面。";
    el.messages.appendChild(empty);
    return;
  }
  for (const message of messages) {
    const bubble = document.createElement("div");
    bubble.className = `message ${message.kind}`;
    const who = document.createElement("span");
    who.className = "who";
    who.textContent = message.role;
    bubble.appendChild(who);
    bubble.appendChild(document.createTextNode(message.text));
    el.messages.appendChild(bubble);
  }
  el.messages.scrollTop = el.messages.scrollHeight;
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
  addRow(field.label || field.id, formatValue(field), target);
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

function renderMap(map) {
  el.map.replaceChildren();
  if (!map) return;
  const tokensByZone = new Map();
  for (const token of map.tokens || []) {
    if (!tokensByZone.has(token.position)) tokensByZone.set(token.position, []);
    tokensByZone.get(token.position).push(token.name);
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
    for (const token of tokensByZone.get(zone.id) || []) {
      const chip = document.createElement("span");
      chip.className = "token";
      chip.textContent = token;
      card.appendChild(chip);
    }
    el.map.appendChild(card);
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
    renderRoster(
      el.charactersList,
      data.items,
      state.lobbyData?.lobby?.pregen,
      "角色库"
    );
  } catch (error) {
    const message = document.createElement("p");
    message.className = "muted";
    message.textContent = error.message;
    el.charactersList.appendChild(message);
  }
}

// ==================== 事件绑定 ====================

el.quickMatch.addEventListener("click", () => startGame());
el.createRoom.addEventListener("click", openCreateRoom);
el.cancelCreateRoom.addEventListener("click", () =>
  closeDrawer(el.createRoomModal)
);
el.confirmCreateRoom.addEventListener("click", createRoomFromModal);
el.lobbySwitchMode.addEventListener("click", showModeOverlay);
el.backLobby.addEventListener("click", showLobby);
el.roomSearch.addEventListener("input", () => {
  state.roomFilter = el.roomSearch.value;
  renderRooms(state.lobbyData?.lobby?.rooms || []);
});
el.friendsBtn.addEventListener("click", () => openDrawer(el.friendsDrawer));
el.charactersBtn.addEventListener("click", async () => {
  openDrawer(el.charactersDrawer);
  await loadCharactersDrawer();
});
for (const button of document.querySelectorAll(".drawer-close")) {
  button.addEventListener("click", () => {
    closeDrawer(document.getElementById(button.dataset.drawer));
  });
}
for (const drawer of [
  el.friendsDrawer,
  el.charactersDrawer,
  el.createRoomModal,
]) {
  drawer.addEventListener("click", (event) => {
    if (event.target === drawer) closeDrawer(drawer);
  });
}
el.composer.addEventListener("submit", (event) => {
  event.preventDefault();
  sendAction(el.input.value);
});

loadProfiles().catch((error) => {
  showError(error.message);
  el.modeGrid.replaceChildren();
  const message = document.createElement("div");
  message.className = "mode-loading";
  message.textContent = error.message;
  el.modeGrid.appendChild(message);
});
