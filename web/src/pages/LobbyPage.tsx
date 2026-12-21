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

  const rooms = useMemo(() => {
    const list = data?.lobby?.rooms || [];
    const keyword = query.trim().toLowerCase();
    if (!keyword) return list;
    return list.filter(
      (room) =>
        room.title.toLowerCase().includes(keyword) ||
        room.code.toLowerCase().includes(keyword)
    );
  }, [data, query]);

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
                          {tag}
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
          onCreated={(roomId) => navigate(`/rooms/${roomId}`)}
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

function CreateRoomModal({
  data,
  defaultSource,
  onClose,
  onCreated,
}: {
  data: LobbyResponse;
  defaultSource: "preset" | "generated";
  onClose: () => void;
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
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");

  const selectedPreset = presets.find((item) => item.id === presetId);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!activeProfile) return;
    setSubmitting(true);
    setError("");
    try {
      const fullPreset = source === "preset" && selectedPreset?.preset_tier === "full";
      const dm = dmMode === "host_dm";
      const character =
        !dm && !fullPreset
          ? {
              source: "pregen" as const,
              id:
                (source === "preset" && selectedPreset?.pregens?.[0]?.id) || undefined,
            }
          : undefined;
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
        difficulty,
        dm_mode: dm,
        title: title.trim() || undefined,
        adventure: adventure.trim() || undefined,
        character,
        tags: [],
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
            onClick={() => setSource("preset")}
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
          <label className="field">
            冒险设想
            <textarea
              rows={3}
              value={adventure}
              onChange={(event) => setAdventure(event.target.value)}
              placeholder="例如：一场雨夜的失踪案，线索从旧码头开始…"
            />
          </label>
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
        </div>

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
