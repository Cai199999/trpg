import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import { useNavigate } from "react-router-dom";
import { request } from "../api/http";
import { createRoom, fetchLobby } from "../api/lobby";
import type { LobbyResponse, RoomSummary } from "../api/types";
import { setApiMode } from "../api/http";
import { useAppStore } from "../stores/appStore";
import CharacterManagerModal from "../components/CharacterManagerModal";
import WarehouseModal from "../components/WarehouseModal";

const STATUS_LABEL: Record<string, string> = {
  lobby: "等待中",
  playing: "进行中",
  paused: "已暂停",
  ended: "已结束",
};

export default function LobbyPage() {
  const navigate = useNavigate();
  const { activeProfile, logout, clearError } = useAppStore();
  const [data, setData] = useState<LobbyResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [query, setQuery] = useState("");
  const [showCreate, setShowCreate] = useState(false);
  const [showCharacters, setShowCharacters] = useState(false);
  const [showWarehouse, setShowWarehouse] = useState(false);
  const [showFriends, setShowFriends] = useState(false);
  const [roomTagFilter, setRoomTagFilter] = useState<Set<string>>(new Set());
  const [roomTagExpanded, setRoomTagExpanded] = useState(false);
  const [tagClicks, setTagClicks] = useState<Record<string, number>>({});
  const [showMatch, setShowMatch] = useState(false);
  const [creatingRoom, setCreatingRoom] = useState(false);

  const load = useCallback(async () => {
    if (!activeProfile) return;
    setApiMode(activeProfile.slot);
    setLoading(true);
    setError("");
    try {
      const response = await fetchLobby(activeProfile.id);
      setData(response);
    } catch (err) {
      setError(err instanceof Error ? err.message : "大厅加载失败");
    } finally {
      setLoading(false);
    }
  }, [activeProfile]);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    if (!activeProfile) return;
    try {
      const raw = window.localStorage.getItem(
        `trpg.tagClicks.v1.${activeProfile.id}`
      );
      setTagClicks(raw ? JSON.parse(raw) : {});
    } catch {
      setTagClicks({});
    }
  }, [activeProfile]);

  const allTags = useMemo(() => {
    const catalog = data?.lobby?.tag_catalog;
    const groups = catalog?.catalog || {};
    const flattened = Object.values(groups).flat();
    return flattened.length
      ? flattened
      : [
          ...(((data?.lobby?.tag_catalog as any)?.element as Array<{id:string;label:string}>) || []),
          ...(((data?.lobby?.tag_catalog as any)?.style as Array<{id:string;label:string}>) || []),
          ...(((data?.lobby?.tag_catalog as any)?.mechanic as Array<{id:string;label:string}>) || []),
        ];
  }, [data]);
  const tagLabelMap = useMemo(() => {
    const map = new Map<string, string>();
    for (const tag of allTags) map.set(tag.id, tag.label);
    return map;
  }, [allTags]);

  const recordTagClick = (tagId: string) => {
    if (!activeProfile) return;
    const next = { ...tagClicks, [tagId]: Number(tagClicks[tagId] || 0) + 1 };
    setTagClicks(next);
    try {
      window.localStorage.setItem(
        `trpg.tagClicks.v1.${activeProfile.id}`,
        JSON.stringify(next)
      );
    } catch {
      /* ignore */
    }
  };

  const toggleRoomTag = (tagId: string) => {
    setRoomTagFilter((prev) => {
      const next = new Set(prev);
      if (next.has(tagId)) next.delete(tagId);
      else {
        next.add(tagId);
        recordTagClick(tagId);
      }
      return next;
    });
  };

  const orderedTags = useMemo(
    () =>
      [...allTags]
        .map((tag, index) => ({ tag, index }))
        .sort(
          (a, b) =>
            Number(tagClicks[b.tag.id] || 0) -
              Number(tagClicks[a.tag.id] || 0) ||
            a.index - b.index
        )
        .map((item) => item.tag),
    [allTags, tagClicks]
  );
  const visibleTags = roomTagExpanded
    ? orderedTags
    : orderedTags.filter(
        (tag, index) => index < 12 || roomTagFilter.has(tag.id)
      );

  const rooms = useMemo(() => {
    const list = data?.lobby?.rooms || [];
    const keyword = query.trim().toLowerCase();
    return list.filter((room) => {
      const matchesKeyword =
        !keyword ||
        room.title.toLowerCase().includes(keyword) ||
        room.code.toLowerCase().includes(keyword);
      const roomTags = room.tags || [];
      const matchesTags = Array.from(roomTagFilter).every((tag) =>
        roomTags.includes(tag)
      );
      return matchesKeyword && matchesTags;
    });
  }, [data, query, roomTagFilter]);

  const enterRoom = (room: RoomSummary) => navigate(`/rooms/${room.id}`);

  const joinRoom = async (room: RoomSummary) => {
    if (!activeProfile) return;
    clearError();
    try {
      await request(`/api/v1/rooms/${room.id}/join`, {
        method: "POST",
        body: JSON.stringify({ profile_id: activeProfile.id }),
      });
      navigate(`/rooms/${room.id}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "加入房间失败");
    }
  };

  if (!activeProfile) return null;

  const lobby = data?.lobby;
  const presetMode = lobby?.official_presets?.length ? "preset" : "generated";

  return (
    <div className="page-shell lobby-shell">
      <header className="topbar">
        <div className="brand">
          <span className="brand-dot" />
          TRPG Agent
        </div>
        <div className="topbar-actions">
          <span className="mode-badge">{lobby?.title || activeProfile.slot}</span>
          <button
            className="ghost-btn small"
            type="button"
            onClick={() => setShowFriends(true)}
          >
            好友
          </button>
          <button
            className="ghost-btn small"
            type="button"
            onClick={() => setShowCharacters(true)}
          >
            我的角色
          </button>
          <button
            className="ghost-btn small"
            type="button"
            onClick={() => setShowWarehouse(true)}
          >
            局外仓库
          </button>
          <a
            className="ghost-btn small"
            href="/quality-platform"
            target="_blank"
            rel="noopener"
            style={{ textDecoration: "none", display: "inline-flex", alignItems: "center" }}
          >
            质量中台
          </a>
          <button
            className="ghost-btn small"
            type="button"
            onClick={() => navigate("/")}
          >
            切换模式
          </button>
          <button className="ghost-btn small" type="button" onClick={logout}>
            退出
          </button>
        </div>
      </header>

      <main className="lobby-content">
        <section className="lobby-hero">
          <div>
            <span className="eyebrow">LOBBY · {activeProfile.slot.toUpperCase()}</span>
            <h1>{lobby?.title || "大厅"}</h1>
            <p>
              {activeProfile.display_name} · {lobby?.ruleset?.name || ""}{" "}
              {lobby?.ruleset?.version || ""}
            </p>
            <div className="tag-row">
              {(lobby?.tags || []).map((tag) => (
                <span className="tag" key={tag}>
                  {tag}
                </span>
              ))}
            </div>
          </div>
          <div className="lobby-actions">
            <button
              className="primary-btn"
              type="button"
              onClick={() => setShowCreate(true)}
            >
              创建房间
            </button>
            <button
              className="ghost-btn"
              type="button"
              onClick={() => setShowMatch(true)}
            >
              快速匹配
            </button>
            <button className="ghost-btn" type="button" onClick={() => void load()}>
              刷新大厅
            </button>
          </div>
        </section>

        {error && <p className="form-error">{error}</p>}

        <section className="panel">
          <div className="panel-head">
            <div>
              <h2>开放房间</h2>
              <span className="muted">公开房间或你已加入的房间</span>
            </div>
            <input
              className="search-input"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder="搜索房间标题或房间号"
            />
          </div>

          {allTags.length > 0 && (
            <div className="room-tag-filter">
              <div className="tag-row">
                {visibleTags.map((tag) => (
                  <button
                    type="button"
                    key={tag.id}
                    className={`chip-filter ${
                      roomTagFilter.has(tag.id) ? "selected" : ""
                    }`}
                    title={`已点击 ${Number(tagClicks[tag.id] || 0)} 次`}
                    onClick={() => toggleRoomTag(tag.id)}
                  >
                    {tag.label}
                  </button>
                ))}
              </div>
              {orderedTags.length > 12 && (
                <button
                  type="button"
                  className="ghost-btn tiny"
                  onClick={() => setRoomTagExpanded((value) => !value)}
                >
                  {roomTagExpanded ? "收起标签" : "展开标签"}
                </button>
              )}
            </div>
          )}

          {loading ? (
            <p className="empty-hint">正在读取房间…</p>
          ) : rooms.length === 0 ? (
            <p className="empty-hint">
              {query ? "没有匹配的房间。" : "还没有开放房间，先创建一个吧。"}
            </p>
          ) : (
            <div className="room-grid">
              {rooms.map((room) => (
                <article className="room-card" key={room.id}>
                  <div className="room-card-head">
                    <div>
                      <h3>{room.title}</h3>
                      <span className="room-code">房间号 {room.code}</span>
                    </div>
                    <span className={`status-dot ${room.status}`}>
                      {STATUS_LABEL[room.status] || room.status}
                    </span>
                  </div>
                  <div className="room-meta">
                    <span>
                      {room.member_count}/{room.max_players} 人
                    </span>
                    <span>{room.visibility === "private" ? "私人" : "公开"}</span>
                    {room.host_name && <span>房主：{room.host_name}</span>}
                  </div>
                  {(room.tags || []).length > 0 && (
                    <div className="tag-row compact">
                      {(room.tags || []).map((tag) => (
                        <span className="tag" key={tag}>
                          {tagLabelMap.get(tag) || tag}
                        </span>
                      ))}
                    </div>
                  )}
                  <div className="room-card-actions">
                    {room.mine || room.joined ? (
                      <button
                        className="primary-btn small"
                        type="button"
                        onClick={() => enterRoom(room)}
                      >
                        {room.status === "playing" ? "继续" : "进入"}
                      </button>
                    ) : room.status === "lobby" &&
                      room.member_count < room.max_players ? (
                      <button
                        className="ghost-btn small"
                        type="button"
                        onClick={() => void joinRoom(room)}
                      >
                        加入
                      </button>
                    ) : (
                      <span className="muted small-text">不可加入</span>
                    )}
                  </div>
                </article>
              ))}
            </div>
          )}
        </section>

        {lobby?.official_presets?.length ? (
          <section className="panel">
            <div className="panel-head">
              <div>
                <h2>官方预设</h2>
                <span className="muted">创建房间时可直接选用</span>
              </div>
            </div>
            <div className="preset-grid">
              {lobby.official_presets.map((preset) => (
                <div className="preset-card" key={preset.id}>
                  <h3>{preset.title}</h3>
                  <p>{preset.premise}</p>
                  <div className="mode-meta">
                    <span>{preset.duration_min} 分钟</span>
                    <span>{preset.preset_tier === "full" ? "完全预设" : "半预设"}</span>
                  </div>
                </div>
              ))}
            </div>
          </section>
        ) : null}
      </main>

      {showCreate && data ? (
        <CreateRoomModal
          data={data}
          defaultSource={presetMode}
          onClose={() => setShowCreate(false)}
          onCreatingChange={setCreatingRoom}
          onCreated={(roomId) => navigate(`/rooms/${roomId}`)}
        />
      ) : null}
      {showMatch && data ? (
        <QuickMatchModal
          data={data}
          profileId={activeProfile.id}
          onClose={() => setShowMatch(false)}
          onMatched={(roomId) => navigate(`/rooms/${roomId}`)}
        />
      ) : null}
      {showCharacters && (
        <CharacterManagerModal
          profileId={activeProfile.id}
          onClose={() => setShowCharacters(false)}
        />
      )}
      {showWarehouse && (
        <WarehouseModal
          profileId={activeProfile.id}
          onClose={() => setShowWarehouse(false)}
        />
      )}
      {creatingRoom && <RoomCreatingOverlay />}
      {showFriends && (
        <div className="modal-backdrop" onClick={() => setShowFriends(false)}>
          <div className="modal-card" onClick={(event) => event.stopPropagation()}>
            <div className="modal-head">
              <h2>好友</h2>
              <button type="button" className="icon-close" onClick={() => setShowFriends(false)}>
                ×
              </button>
            </div>
            <p className="muted">好友功能与档案无关，三条大厅共用。</p>
            <p className="empty-hint">
              还没有好友。好友搜索、申请与私聊将在后续版本接入。
            </p>
          </div>
        </div>
      )}
    </div>
  );
}

function RoomCreatingOverlay() {
  return (
    <div
      className="room-creating-overlay"
      aria-live="polite"
      aria-busy="true"
    >
      <div className="room-creating-backdrop" aria-hidden="true">
        <div className="room-creating-fake-header">
          <div className="room-creating-fake-title">
            <div className="skeleton-line w-40" />
            <div className="skeleton-line w-20 thin" />
          </div>
          <div className="room-creating-fake-actions">
            <div className="skeleton-pill" />
            <div className="skeleton-pill" />
            <div className="skeleton-pill wide" />
          </div>
        </div>
        <div className="room-creating-fake-layout">
          <aside className="room-creating-fake-column">
            <div className="skeleton-block small" />
            <div className="skeleton-block small" />
          </aside>
          <main className="room-creating-fake-main">
            <div className="skeleton-line w-50" />
            <div className="skeleton-block" />
            <div className="skeleton-line w-80" />
            <div className="skeleton-line w-60 thin" />
          </main>
          <aside className="room-creating-fake-column">
            <div className="skeleton-block small" />
            <div className="skeleton-block tall" />
          </aside>
        </div>
      </div>
      <div className="room-creating-center" role="status">
        <div className="room-creating-card">
          <div className="room-creating-spinner" aria-hidden="true" />
          <strong>故事正在生成中</strong>
          <p className="muted">正在编织梗概、场景与开场，完成后自动进入房间…</p>
        </div>
      </div>
    </div>
  );
}

function CreateRoomModal({
  data,
  defaultSource,
  onClose,
  onCreatingChange,
  onCreated,
}: {
  data: LobbyResponse;
  defaultSource: "preset" | "generated";
  onClose: () => void;
  onCreatingChange: (creating: boolean) => void;
  onCreated: (roomId: number) => void;
}) {
  const { activeProfile } = useAppStore();
  const lobby = data.lobby;
  const presets = lobby.official_presets || [];
  const [source, setSource] = useState<"preset" | "generated">(defaultSource);
  const [presetId, setPresetId] = useState(presets[0]?.id || "");
  const [title, setTitle] = useState("");
  const [adventure, setAdventure] = useState("");
  const [duration, setDuration] = useState(presets[0]?.duration_min || 30);
  const [difficulty, setDifficulty] = useState("standard");
  const [visibility, setVisibility] = useState<"public" | "private">("public");
  const [dmMode, setDmMode] = useState<"ai" | "host_dm">("ai");
  const [playMode, setPlayMode] = useState<"investigation" | "roleplay">(
    "roleplay"
  );
  const [selectedTags, setSelectedTags] = useState<Set<string>>(new Set());
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");
  const tagCatalog = lobby.tag_catalog?.catalog || {};
  const tagCategories = lobby.tag_catalog?.categories || [
    { id: "element", label: "元素" },
    { id: "style", label: "风格" },
    { id: "mechanic", label: "机制" },
  ];
  const toggleTag = (tagId: string) => {
    setSelectedTags((prev) => {
      const next = new Set(prev);
      if (next.has(tagId)) next.delete(tagId);
      else next.add(tagId);
      return next;
    });
  };

  const selectedPreset = presets.find((item) => item.id === presetId);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!activeProfile) return;
    setSubmitting(true);
    setError("");
    try {
      if (source === "generated" && selectedTags.size === 0) {
        setError("按标签生成时，请至少选择一个故事标签");
        setSubmitting(false);
        return;
      }
      const fullPreset = source === "preset" && selectedPreset?.preset_tier === "full";
      const dm = dmMode === "host_dm";
      // 预设角色池只在预设故事中使用；生成式故事不传预生成角色，由服务端默认加号待确认角色。
      const presetPregenId =
        source === "preset" && !dm && !fullPreset
          ? selectedPreset?.pregens?.[0]?.id
          : undefined;
      const character = presetPregenId
        ? {
            source: "pregen" as const,
            id: presetPregenId,
          }
        : undefined;
      onCreatingChange(true);
      const created = await createRoom({
        profile_id: activeProfile.id,
        ruleset_id: lobby.ruleset?.id || "",
        content_pack_id:
          selectedPreset?.content_pack_id || lobby.content_pack?.id || "",
        content_pack_version:
          selectedPreset?.content_pack_version ||
          lobby.content_pack?.version ||
          undefined,
        module_id: source === "preset" ? selectedPreset?.id : undefined,
        story_source: source,
        play_mode: source === "preset" ? "roleplay" : playMode,
        difficulty,
        dm_mode: dm,
        title: title.trim() || undefined,
        adventure: adventure.trim() || undefined,
        character,
        tags: source === "generated" ? Array.from(selectedTags) : [],
        time_target_min:
          source === "preset"
            ? Number(selectedPreset?.duration_min || duration)
            : Number(duration),
        visibility,
        allow_late_join: !fullPreset,
        allow_custom_character: !fullPreset,
      });
      onCreated(created.session_id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "创建房间失败");
    } finally {
      onCreatingChange(false);
      setSubmitting(false);
    }
  };

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <form className="modal-card" onClick={(event) => event.stopPropagation()} onSubmit={submit}>
        <div className="modal-head">
          <h2>创建房间</h2>
          <button type="button" className="icon-close" onClick={onClose}>
            ×
          </button>
        </div>

        <div className="source-switch">
          <button
            type="button"
            className={source === "preset" ? "active" : ""}
            disabled={!presets.length}
            onClick={() => {
              setSource("preset");
              setSelectedTags(new Set());
            }}
          >
            预设故事
          </button>
          <button
            type="button"
            className={source === "generated" ? "active" : ""}
            onClick={() => setSource("generated")}
          >
            按标签生成
          </button>
        </div>

        {source === "preset" ? (
          <label className="field">
            选择预设
            <select
              value={presetId}
              onChange={(event) => {
                setPresetId(event.target.value);
                const preset = presets.find((item) => item.id === event.target.value);
                if (preset?.duration_min) setDuration(preset.duration_min);
              }}
            >
              {presets.map((preset) => (
                <option key={preset.id} value={preset.id}>
                  {preset.title}（{preset.duration_min} 分钟）
                </option>
              ))}
            </select>
            {selectedPreset?.premise && (
              <span className="field-hint">{selectedPreset.premise}</span>
            )}
          </label>
        ) : null}

        <label className="field">
          房间标题（可选）
          <input
            value={title}
            onChange={(event) => setTitle(event.target.value)}
            placeholder="留空使用预设或自动生成标题"
          />
        </label>

        {source === "generated" && (
          <>
            <label className="field">
              冒险设想
              <textarea
                rows={3}
                value={adventure}
                onChange={(event) => setAdventure(event.target.value)}
                placeholder="例如：一场雨夜的失踪案，线索从旧码头开始…"
              />
            </label>
            <div className="field create-tag-section">
              故事标签（至少选择一个）
              <div className="tag-catalog-react">
                {tagCategories.map((category) => (
                  <div className="tag-group-react" key={category.id}>
                    <span className="muted">{category.label}</span>
                    <div className="tag-row">
                      {(tagCatalog[category.id] || []).map((tag) => (
                        <button
                          type="button"
                          key={tag.id}
                          title={tag.prompt || tag.label}
                          className={`chip-filter ${
                            selectedTags.has(tag.id) ? "selected" : ""
                          }`}
                          onClick={() => toggleTag(tag.id)}
                        >
                          {tag.label}
                        </button>
                      ))}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          </>
        )}

        <div className="field-grid">
          <label className="field">
            时长
            <select
              value={duration}
              onChange={(event) => setDuration(Number(event.target.value))}
            >
              <option value={30}>30 分钟</option>
              <option value={45}>45 分钟</option>
              <option value={60}>60 分钟</option>
            </select>
          </label>
          <label className="field">
            难度
            <select
              value={difficulty}
              onChange={(event) => setDifficulty(event.target.value)}
            >
              <option value="story">故事</option>
              <option value="standard">标准</option>
              <option value="hardcore">硬核</option>
            </select>
          </label>
          <label className="field">
            可见性
            <select
              value={visibility}
              onChange={(event) =>
                setVisibility(event.target.value as "public" | "private")
              }
            >
              <option value="public">公开</option>
              <option value="private">私人</option>
            </select>
          </label>
          <label className="field">
            主持模式
            <select
              value={dmMode}
              onChange={(event) =>
                setDmMode(event.target.value as "ai" | "host_dm")
              }
            >
              <option value="ai">AI 主持人</option>
              <option value="host_dm">房主主持人 + AI 辅助</option>
            </select>
          </label>
          {source !== "preset" && (
            <label className="field">
              玩法模式
              <select
                value={playMode}
                onChange={(event) =>
                  setPlayMode(
                    event.target.value as "investigation" | "roleplay"
                  )
                }
              >
                <option value="roleplay">饰演（角色与故事环环相扣）</option>
                <option value="investigation">调查（角色只作调查员层次）</option>
              </select>
            </label>
          )}
        </div>
        {source !== "preset" ? (
          <p className="field-hint">
            {playMode === "investigation"
              ? "调查模式：故事生成剥离具体玩家角色，角色背景/暗线默认不注入。"
              : "饰演模式：故事与角色高度耦合，角色背景/暗线默认注入；人类 KP 可再覆盖。"}
          </p>
        ) : (
          <p className="field-hint">
            预设故事不提供玩法模式选择；非预设角色统一视为调查员，默认不注入其背景与暗线。
          </p>
        )}

        {source === "preset" && dmMode === "host_dm" && (
          <p className="notice">
            预设故事 + 房主主持人会跳过故事筹备阶段，创建后直接进入等待区。
          </p>
        )}
        {error && <p className="form-error">{error}</p>}

        <div className="modal-actions">
          <button type="button" className="ghost-btn" onClick={onClose}>
            取消
          </button>
          <button type="submit" className="primary-btn" disabled={submitting}>
            {submitting ? "创建中…" : "创建并进入"}
          </button>
        </div>
      </form>
    </div>
  );
}


function QuickMatchModal({
  data,
  profileId,
  onClose,
  onMatched,
}: {
  data: LobbyResponse;
  profileId: number;
  onClose: () => void;
  onMatched: (roomId: number) => void;
}) {
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const catalog = data.lobby.tag_catalog?.catalog || {};
  const categories = data.lobby.tag_catalog?.categories || [
    { id: "element", label: "元素" },
    { id: "style", label: "风格" },
    { id: "mechanic", label: "机制" },
  ];
  const toggle = (tagId: string) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(tagId)) next.delete(tagId);
      else next.add(tagId);
      return next;
    });
  };
  const start = async () => {
    setBusy(true);
    setError("");
    try {
      const result = await request<{ room_id: number }>("/api/v1/me/lobby/match", {
        method: "POST",
        body: JSON.stringify({
          profile_id: profileId,
          tags: Array.from(selected),
        }),
      });
      onMatched(result.room_id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "匹配失败");
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-card" onClick={(event) => event.stopPropagation()}>
        <div className="modal-head">
          <h2>快速匹配</h2>
          <button type="button" className="icon-close" onClick={onClose}>
            ×
          </button>
        </div>
        <p className="muted">选择偏好标签，优先匹配同标签的等待中房间。</p>
        <div className="tag-catalog-react">
          {categories.map((category) => (
            <div className="tag-group-react" key={category.id}>
              <span className="muted">{category.label}</span>
              <div className="tag-row">
                {(catalog[category.id] || []).map((tag) => (
                  <button
                    type="button"
                    key={tag.id}
                    title={tag.prompt || tag.label}
                    className={`chip-filter ${
                      selected.has(tag.id) ? "selected" : ""
                    }`}
                    onClick={() => toggle(tag.id)}
                  >
                    {tag.label}
                  </button>
                ))}
              </div>
            </div>
          ))}
        </div>
        {error && <p className="form-error">{error}</p>}
        <div className="modal-actions">
          <button className="ghost-btn" type="button" onClick={onClose}>
            取消
          </button>
          <button
            className="primary-btn"
            type="button"
            disabled={busy}
            onClick={() => void start()}
          >
            {busy ? "匹配中…" : "开始匹配"}
          </button>
        </div>
      </div>
    </div>
  );
}
