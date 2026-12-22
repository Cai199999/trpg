import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import {
  characterAgentChat,
  createCharacter,
  deleteCharacter,
  favoriteCharacter,
  fetchCharacterForm,
  fetchCharacters,
  importCharacter,
  type CharacterItem,
} from "../api/account";

type FormField = {
  id?: string;
  label?: string;
  path?: string;
  kind?: string;
  options?: Array<{ value?: string; label?: string }>;
  min?: number;
  max?: number;
};

type FormSection = {
  id?: string;
  title?: string;
  fields?: FormField[];
};

function getPath(obj: Record<string, any>, path: string): any {
  return path
    .split(".")
    .reduce((current, key) => (current == null ? undefined : current[key]), obj);
}

function setPath(obj: Record<string, any>, path: string, value: any): Record<string, any> {
  const next = { ...obj };
  const parts = path.split(".");
  let cursor: Record<string, any> = next;
  for (let index = 0; index < parts.length - 1; index += 1) {
    const key = parts[index];
    cursor[key] =
      cursor[key] && typeof cursor[key] === "object" ? { ...cursor[key] } : {};
    cursor = cursor[key];
  }
  cursor[parts[parts.length - 1]] = value;
  return next;
}

export default function CharacterManagerModal({
  profileId,
  onClose,
}: {
  profileId: number;
  onClose: () => void;
}) {
  const [items, setItems] = useState<CharacterItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [tab, setTab] = useState<"list" | "create" | "manual">("list");
  const [formSections, setFormSections] = useState<FormSection[]>([]);
  const [manualSheet, setManualSheet] = useState<Record<string, any>>({});
  const [manualNotes, setManualNotes] = useState("");
  const [messages, setMessages] = useState<Array<{ role: string; content: string }>>([]);
  const [input, setInput] = useState("");
  const [draft, setDraft] = useState<Record<string, any> | null>(null);
  const [agentSheet, setAgentSheet] = useState<Record<string, any> | null>(null);
  const [agentBusy, setAgentBusy] = useState(false);
  const fileRef = useRef<HTMLInputElement | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      setItems(await fetchCharacters(profileId));
    } catch (err) {
      setError(err instanceof Error ? err.message : "角色库加载失败");
    } finally {
      setLoading(false);
    }
  }, [profileId]);

  useEffect(() => {
    void load();
  }, [load]);

  const toggleFavorite = async (item: CharacterItem) => {
    try {
      await favoriteCharacter(profileId, item.id, !item.favorite);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "操作失败");
    }
  };

  const remove = async (item: CharacterItem) => {
    try {
      await deleteCharacter(profileId, item.id);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "删除失败");
    }
  };

  const importFile = async (file: File) => {
    setError("");
    try {
      const parsed = JSON.parse(await file.text());
      await importCharacter(profileId, parsed);
      await load();
      setTab("list");
    } catch (err) {
      setError(err instanceof Error ? err.message : "导入失败");
    }
  };

  const startCreate = async () => {
    setTab("create");
    setMessages([
      {
        role: "assistant",
        content: "告诉我你想扮演谁：名字、职业/身份、性格或背景均可。",
      },
    ]);
    setAgentSheet(null);
    setError("");
    if (!draft) {
      try {
        const form = await fetchCharacterForm(profileId);
        setDraft((form.default_sheet || form.base_sheet || {}) as Record<string, any>);
      } catch {
        setDraft({});
      }
    }
  };

  const startManual = async () => {
    setTab("manual");
    setError("");
    try {
      const form = await fetchCharacterForm(profileId);
      const seed = (form.default_sheet || form.base_sheet || {}) as Record<string, any>;
      setManualSheet(JSON.parse(JSON.stringify(seed)));
      setFormSections((form.form?.sections || []) as FormSection[]);
      setManualNotes(String(form.requirements?.notes || ""));
    } catch (err) {
      setError(err instanceof Error ? err.message : "角色表单加载失败");
    }
  };

  const saveManual = async () => {
    if (agentBusy) return;
    setAgentBusy(true);
    setError("");
    try {
      await createCharacter(profileId, manualSheet);
      setTab("list");
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存角色失败");
    } finally {
      setAgentBusy(false);
    }
  };

  const sendAgent = async (event: FormEvent) => {
    event.preventDefault();
    const content = input.trim();
    if (!content || agentBusy) return;
    const next = [...messages, { role: "user", content }];
    const pendingIndex = next.length;
    const withPending = [...next, { role: "assistant", content: "正在理解你的设定…" }];
    setMessages(withPending);
    setInput("");
    setAgentBusy(true);
    setError("");
    try {
      const data = await characterAgentChat(profileId, next, draft, {
        onStatus: (label) => {
          setMessages((prev) => {
            const copy = [...prev];
            if (copy[pendingIndex]?.role === "assistant") {
              copy[pendingIndex] = { role: "assistant", content: label };
            }
            return copy;
          });
        },
        onDelta: (delta) => {
          setMessages((prev) => {
            const copy = [...prev];
            const current = copy[pendingIndex] || { role: "assistant", content: "" };
            const wasPending = current.content === "正在理解你的设定…";
            copy[pendingIndex] = {
              role: "assistant",
              content: (wasPending ? "" : current.content) + delta,
            };
            return copy;
          });
        },
      });
      setMessages((prev) => {
        const copy = [...prev];
        const warnings = (data.warnings || []).length
          ? `\n\n提示：${(data.warnings || []).join("；")}`
          : "";
        copy[pendingIndex] = {
          role: "assistant",
          content: String(data.reply || "已生成建议角色卡。") + warnings,
        };
        return copy;
      });
      if (data.sheet) setAgentSheet(data.sheet);
    } catch (err) {
      setMessages((prev) => {
        const copy = [...prev];
        copy[pendingIndex] = { role: "assistant", content: "生成失败，请重试。" };
        return copy;
      });
      setError(err instanceof Error ? err.message : "角色 Agent 失败");
    } finally {
      setAgentBusy(false);
    }
  };

  const saveAgentSheet = async () => {
    if (!agentSheet || agentBusy) return;
    setAgentBusy(true);
    setError("");
    try {
      const merged = { ...(draft || {}), ...agentSheet, ...(draft?.skills ? { skills: { ...(draft.skills || {}), ...(agentSheet.skills || {}) } } : {}) };
      await createCharacter(profileId, merged);
      setAgentSheet(null);
      setMessages([]);
      setTab("list");
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存角色失败");
    } finally {
      setAgentBusy(false);
    }
  };

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div
        className="modal-card character-manager"
        onClick={(event) => event.stopPropagation()}
      >
        <div className="modal-head">
          <h2>我的角色</h2>
          <button type="button" className="icon-close" onClick={onClose}>
            ×
          </button>
        </div>
        <div className="source-switch">
          <button
            type="button"
            className={tab === "list" ? "active" : ""}
            onClick={() => setTab("list")}
          >
            角色库（{items.length}）
          </button>
          <button
            type="button"
            className={tab === "create" ? "active" : ""}
            onClick={() => void startCreate()}
          >
            Agent 创建
          </button>
          <button
            type="button"
            className={tab === "manual" ? "active" : ""}
            onClick={() => void startManual()}
          >
            手动填写
          </button>
        </div>
        {error && <p className="form-error">{error}</p>}

        {tab === "list" ? (
          <>
            <div className="modal-actions left">
              <button className="ghost-btn small" type="button" onClick={() => void startCreate()}>
                用角色 Agent 创建
              </button>
              <button
                className="ghost-btn small"
                type="button"
                onClick={() => void startManual()}
              >
                手动填写
              </button>
              <button
                className="ghost-btn small"
                type="button"
                onClick={() => fileRef.current?.click()}
              >
                导入 JSON
              </button>
              <input
                ref={fileRef}
                type="file"
                accept="application/json,.json"
                hidden
                onChange={(event) => {
                  const file = event.target.files?.[0];
                  if (file) void importFile(file);
                  event.target.value = "";
                }}
              />
            </div>
            {loading ? (
              <p className="empty-hint">加载角色库…</p>
            ) : items.length === 0 ? (
              <p className="empty-hint">角色库为空，创建一个新角色吧。</p>
            ) : (
              <div className="character-list-react">
                {items.map((item) => (
                  <article className="character-card-react" key={item.id}>
                    <div
                      className="avatar-dot"
                      style={
                        item.theme_color
                          ? {
                              borderColor: item.theme_color,
                              boxShadow: `0 0 0 2px ${item.theme_color}33`,
                            }
                          : undefined
                      }
                    >
                      {(item.name || "?").slice(0, 1)}
                    </div>
                    <div className="character-card-body">
                      <strong>
                        {item.favorite ? "★ " : ""}
                        {item.name}
                      </strong>
                      <span className="muted">
                        {item.ruleset_id} {item.ruleset_version || ""} ·{" "}
                        {item.origin || "lobby"}
                        {item.retained ? " · 保留" : ""}
                      </span>
                      <p className="muted">
                        {item.background || item.occupation || "未填写背景"}
                      </p>
                    </div>
                    <div className="character-card-actions">
                      <button
                        className="ghost-btn tiny"
                        type="button"
                        onClick={() => void toggleFavorite(item)}
                      >
                        {item.favorite ? "取消收藏" : "收藏"}
                      </button>
                      <button
                        className="ghost-btn tiny"
                        type="button"
                        disabled={Boolean(item.favorite)}
                        onClick={() => void remove(item)}
                      >
                        删除
                      </button>
                    </div>
                  </article>
                ))}
              </div>
            )}
          </>
        ) : tab === "manual" ? (
          <>
            {manualNotes && <p className="notice">{manualNotes}</p>}
            <div className="manual-character-form">
              {formSections.map((section, sectionIndex) => (
                <div className="manual-section" key={section.id || sectionIndex}>
                  <h4>{section.title}</h4>
                  <div className="manual-grid">
                    {(section.fields || []).map((field) => {
                      if (!field.path) return null;
                      const value = getPath(manualSheet, field.path);
                      if (field.kind === "select") {
                        return (
                          <label className="field" key={field.id || field.path}>
                            {field.label || field.id}
                            <select
                              value={String(value ?? "")}
                              onChange={(event) =>
                                setManualSheet((prev) =>
                                  setPath(prev, field.path!, event.target.value)
                                )
                              }
                            >
                              {(field.options || []).map((option) => (
                                <option key={option.value} value={option.value}>
                                  {option.label ?? option.value}
                                </option>
                              ))}
                            </select>
                          </label>
                        );
                      }
                      if (field.kind === "textarea") {
                        return (
                          <label className="field wide-field" key={field.id || field.path}>
                            {field.label || field.id}
                            <textarea
                              rows={2}
                              value={String(value ?? "")}
                              onChange={(event) =>
                                setManualSheet((prev) =>
                                  setPath(prev, field.path!, event.target.value)
                                )
                              }
                            />
                          </label>
                        );
                      }
                      if (field.kind === "number") {
                        return (
                          <label className="field" key={field.id || field.path}>
                            {field.label || field.id}
                            <input
                              type="number"
                              min={field.min}
                              max={field.max}
                              value={Number(value ?? 0)}
                              onChange={(event) =>
                                setManualSheet((prev) =>
                                  setPath(prev, field.path!, Number(event.target.value))
                                )
                              }
                            />
                          </label>
                        );
                      }
                      return (
                        <label className="field" key={field.id || field.path}>
                          {field.label || field.id}
                          <input
                            value={String(value ?? "")}
                            onChange={(event) =>
                              setManualSheet((prev) =>
                                setPath(prev, field.path!, event.target.value)
                              )
                            }
                          />
                        </label>
                      );
                    })}
                  </div>
                </div>
              ))}
            </div>
            <div className="modal-actions">
              <button
                className="ghost-btn"
                type="button"
                onClick={() => setTab("list")}
              >
                取消
              </button>
              <button
                className="primary-btn"
                type="button"
                disabled={agentBusy}
                onClick={() => void saveManual()}
              >
                {agentBusy ? "保存中…" : "保存角色"}
              </button>
            </div>
          </>
        ) : (
          <>
            <div className="chat-box tall">
              {messages.map((message, index) => (
                <div className={`chat-line ${message.role}`} key={index}>
                  <span className="chat-role">
                    {message.role === "user" ? "你" : "角色 Agent"}
                  </span>
                  <span>{message.content}</span>
                </div>
              ))}
              {agentBusy && <p className="muted">角色 Agent 处理中…</p>}
            </div>
            <form className="chat-form" onSubmit={sendAgent}>
              <input
                value={input}
                onChange={(event) => setInput(event.target.value)}
                placeholder="例如：我想扮演一名失眠的私家侦探，擅长观察与交涉…"
                disabled={agentBusy}
              />
              <button
                className="primary-btn small"
                type="submit"
                disabled={agentBusy || !input.trim()}
              >
                发送
              </button>
            </form>
            {agentSheet && (
              <div className="agent-sheet-actions">
                <span className="muted">
                  已生成角色卡：{String(agentSheet.name || "未命名")}
                </span>
                <button
                  className="primary-btn small"
                  type="button"
                  disabled={agentBusy}
                  onClick={() => void saveAgentSheet()}
                >
                  应用并保存角色
                </button>
              </div>
            )}
          </>
        )}
      </div>
    </div>
  );
}
