const state = {
  sessionId: null,
  session: null,
  tab: "stats",
  polling: null,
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

async function startGame() {
  el.start.disabled = true;
  try {
    const created = await request("/api/v1/demo/sessions", { method: "POST" });
    state.sessionId = created.session_id;
    state.session = await request(`/api/v1/sessions/${state.sessionId}/start`, {
      method: "POST",
    });
    render();
    el.start.textContent = "本局进行中";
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
    state.session = await request(`/api/v1/sessions/${state.sessionId}`);
    render();
  } catch (error) {
    showError(error.message);
  }
}

async function sendAction(text) {
  if (!state.sessionId || !text.trim()) return;
  el.send.disabled = true;
  try {
    state.session = await request(`/api/v1/sessions/${state.sessionId}/actions`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text: text.trim() }),
    });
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
  el.title.textContent = session.title;
  el.meta.textContent = `${session.target_min} 分钟 · 文字局 · ${session.status}`;
  el.clock.textContent = `${String(session.clock_min).padStart(2, "0")}:00 / ${session.target_min}m`;
  renderMessages(session.messages);
  renderCharacter(session.character);
  renderMap(session.map);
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

function renderCharacter(character) {
  el.character.replaceChildren();
  const title = document.createElement("h4");
  title.textContent = `${character.name} · HP ${character.hp}/${character.max_hp}`;
  el.character.appendChild(title);

  if (state.tab === "stats") {
    addRow("HP", `${character.hp}/${character.max_hp}`);
    addRow("理智", `${character.sanity}/${character.max_sanity}`);
    for (const [key, value] of Object.entries(character.attributes)) {
      addRow(key.toUpperCase(), value);
    }
  } else if (state.tab === "story") {
    const story = document.createElement("p");
    story.textContent = character.story;
    el.character.appendChild(story);
  } else if (state.tab === "inventory") {
    el.character.appendChild(listOf(character.inventory));
  } else {
    for (const [key, value] of Object.entries(character.skills)) {
      addRow(key, value);
    }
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

function listOf(items) {
  const list = document.createElement("ul");
  for (const item of items) {
    const li = document.createElement("li");
    li.textContent = item;
    list.appendChild(li);
  }
  return list;
}

function renderMap(map) {
  el.map.replaceChildren();
  const tokensByZone = new Map();
  for (const token of map.tokens) {
    if (!tokensByZone.has(token.position)) tokensByZone.set(token.position, []);
    tokensByZone.get(token.position).push(token.name);
  }
  for (const zone of map.zones) {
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

el.start.addEventListener("click", startGame);
el.composer.addEventListener("submit", (event) => {
  event.preventDefault();
  sendAction(el.input.value);
});
for (const tab of document.querySelectorAll(".tab")) {
  tab.addEventListener("click", () => {
    state.tab = tab.dataset.tab;
    for (const item of document.querySelectorAll(".tab")) {
      item.classList.toggle("active", item === tab);
    }
    if (state.session) renderCharacter(state.session.character);
  });
}
