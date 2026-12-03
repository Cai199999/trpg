const state = {
  sessionId: null,
  session: null,
  profiles: [],
  activeProfile: null,
  polling: null,
};

const SLOT_LABELS = { coc: "CoC", dnd: "DnD", custom: "自定义" };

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
  title: document.getElementById("room-title"),
  meta: document.getElementById("room-meta"),
  clock: document.getElementById("clock"),
  start: document.getElementById("start-btn"),
  messages: document.getElementById("messages"),
  composer: document.getElementById("composer"),
  input: document.getElementById("action-input"),
  send: document.getElementById("send-btn"),
  character: document.getElementById("character"),
  map: document.getElementById("map"),
  profiles: document.getElementById("profiles"),
  license: document.getElementById("license"),
  playerName: document.getElementById("player-name"),
  rulesetHint: document.getElementById("ruleset-hint"),
  error: document.getElementById("error"),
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

async function loadProfiles() {
  const body = await request("/api/v1/me");
  state.profiles = body.profiles || [];
  state.activeProfile = body.active_profile || null;
  el.playerName.textContent = body.user?.display_name || "测试玩家";
  renderProfiles();
  updateProfileHint();
}

function renderProfiles() {
  el.profiles.replaceChildren();
  for (const profile of state.profiles) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = `profile-btn${
      profile.id === state.activeProfile?.id ? " active" : ""
    }`;
    button.textContent = SLOT_LABELS[profile.slot] || profile.slot;
    button.title = profile.display_name;
    button.addEventListener("click", () => switchProfile(profile));
    el.profiles.appendChild(button);
  }
}

function updateProfileHint() {
  const slot = state.activeProfile?.slot || "custom";
  const config = ROOM_CONFIG[slot];
  el.rulesetHint.textContent =
    slot === "custom"
      ? "自定义规则：新版默认，旧版仍可用于旧房间"
      : `准备使用 ${config.ruleset_id} 入门模组`;
}

async function switchProfile(profile) {
  try {
    state.activeProfile = await request("/api/v1/me/active-profile", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ profile_id: profile.id }),
    });
    renderProfiles();
    updateProfileHint();
  } catch (error) {
    showError(error.message);
  }
}

async function startGame() {
  if (!state.activeProfile) {
    await loadProfiles();
  }
  if (!state.activeProfile) {
    showError("没有可用档案");
    return;
  }
  const slot = state.activeProfile.slot || "custom";
  const config = ROOM_CONFIG[slot] || ROOM_CONFIG.custom;
  el.start.disabled = true;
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
    el.start.textContent = "本局进行中";
    el.start.disabled = true;
    el.input.disabled = false;
    el.send.disabled = false;
    el.input.focus();
    if (state.polling) clearInterval(state.polling);
    state.polling = setInterval(refresh, 2500);
  } catch (error) {
    el.start.disabled = false;
    showError(error.message);
  }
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
      el.start.textContent = "已结局";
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

function renderPanel(panel) {
  el.character.replaceChildren();
  const title = document.createElement("h4");
  title.textContent = panel.title || "角色";
  el.character.appendChild(title);

  for (const section of panel.sections || []) {
    const heading = document.createElement("h5");
    heading.textContent = section.title || "";
    el.character.appendChild(heading);

    if (section.kind === "table") {
      renderTable(section.rows || []);
      continue;
    }
    for (const field of section.fields || []) {
      renderField(field);
    }
  }
}

function renderField(field) {
  if (!field || field.kind === "hidden") return;
  if (field.kind === "text") {
    const text = document.createElement("p");
    text.className = "field-text";
    text.textContent = String(field.value ?? "");
    el.character.appendChild(text);
    return;
  }
  if (field.kind === "list") {
    const list = document.createElement("ul");
    for (const item of field.value || []) {
      const li = document.createElement("li");
      li.textContent = String(item);
      list.appendChild(li);
    }
    el.character.appendChild(list);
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
    el.character.appendChild(wrap);
    return;
  }
  if (field.kind === "resource") {
    addResource(field);
    return;
  }
  addRow(field.label || field.id, formatValue(field));
}

function renderTable(rows) {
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
  el.character.appendChild(table);
}

function addResource(field) {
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
  el.character.append(row, bar);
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

function renderFallbackCharacter(character) {
  el.character.replaceChildren();
  if (!character) return;
  const title = document.createElement("h4");
  title.textContent = `${character.name} · HP ${character.hp}/${character.max_hp}`;
  el.character.appendChild(title);
  addRow("HP", `${character.hp}/${character.max_hp}`);
  addRow("理智", `${character.sanity}/${character.max_sanity}`);
  for (const [key, value] of Object.entries(character.attributes || {})) {
    addRow(key.toUpperCase(), value);
  }
  for (const [key, value] of Object.entries(character.skills || {})) {
    addRow(key, value);
  }
}

function addRow(label, value) {
  const row = document.createElement("div");
  row.className = "row";
  const left = document.createElement("span");
  left.textContent = label;
  const right = document.createElement("strong");
  right.textContent = String(value);
  row.append(left, right);
  el.character.appendChild(row);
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

el.start.addEventListener("click", startGame);
el.composer.addEventListener("submit", (event) => {
  event.preventDefault();
  sendAction(el.input.value);
});

loadProfiles().catch((error) => showError(error.message));
