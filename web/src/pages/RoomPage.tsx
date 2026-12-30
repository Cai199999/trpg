import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { setApiMode } from "../api/http";
import {
  addAiMember,
  decideMemberCharacter,
  fetchRoom,
  fetchRoomCharacters,
  getMemberCharacter,
  generatePrepCharacter,
  publishRoom,
  regenerateAiMember,
  roomControl,
  selectPrepCharacter,
  sendRoomChat,
  setReady,
  setRoomCharacter,
  setStoryInjection,
  storyChat,
} from "../api/lobby";
import type {
  CharacterSummary,
  PregenPreview,
  PrepCharacter,
  RoomMemberView,
  RoomMessage,
  RoomView,
} from "../api/types";
import { useAppStore } from "../stores/appStore";
import GameStage from "../components/GameStage";
import { sendKpOocChat } from "../api/game";

const STATUS_LABEL: Record<string, string> = {
  lobby: "等待中",
  playing: "进行中",
  paused: "已暂停",
  ended: "已结束",
  cancelled: "已取消",
};

const ROLE_LABEL: Record<string, string> = {
  gm: "主持人",
  host: "房主",
  player: "玩家",
};

const MASTER_LABELS: Record<string, string> = {
  coc7e: "KP",
  dnd5e_srd: "DM",
};

function masterLabelForRuleset(rulesetId?: string): string {
  return MASTER_LABELS[rulesetId || ""] || "GM";
}

export default function RoomPage() {
  const { roomId } = useParams();
  const navigate = useNavigate();
  const { activeProfile } = useAppStore();
  const [room, setRoom] = useState<RoomView | null>(null);
  const [characters, setCharacters] = useState<CharacterSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [addingAi, setAddingAi] = useState(false);

  const numericRoomId = Number(roomId);

  const loadRoom = useCallback(
    async (showSpinner = true) => {
      if (!activeProfile || !numericRoomId) return;
      setApiMode(activeProfile.slot);
      if (showSpinner) setLoading(true);
      try {
        const view = await fetchRoom(numericRoomId, activeProfile.id);
        setRoom(view);
        setError("");
      } catch (err) {
        setError(err instanceof Error ? err.message : "房间加载失败");
      } finally {
        if (showSpinner) setLoading(false);
      }
    },
    [activeProfile, numericRoomId]
  );

  useEffect(() => {
    void loadRoom();
  }, [loadRoom]);

  useEffect(() => {
    if (!activeProfile || !numericRoomId || room?.status !== "lobby") return;
    void fetchRoomCharacters(activeProfile.id, numericRoomId)
      .then(setCharacters)
      .catch(() => setCharacters([]));
  }, [activeProfile, numericRoomId, room?.status]);

  useEffect(() => {
    if (room?.status !== "lobby") return;
    const timer = window.setInterval(() => {
      void loadRoom(false);
    }, 3000);
    return () => window.clearInterval(timer);
  }, [room?.status, loadRoom]);

  const currentMember = useMemo(
    () =>
      (room?.members || []).find(
        (member) => member.member_id === room?.current_member_id
      ) || null,
    [room]
  );
  const isHost = Boolean(
    currentMember &&
      (currentMember.role === "gm" ||
        currentMember.role === "host" ||
        currentMember.is_gm)
  );
  const isGmHost = Boolean(
    room?.dm_mode &&
      currentMember &&
      (currentMember.role === "gm" || currentMember.is_gm)
  );
  const hostMembers = (room?.members || []).filter(
    (member) => member.role === "gm" || member.is_gm
  );
  const playerMembers = (room?.members || []).filter(
    (member) => member.role !== "gm" && !member.is_gm
  );
  const state = room?.state || {};
  const playMode = String(state.play_mode || "roleplay");
  const isPresetStory = String(state.story_source || "") === "preset";
  const pregens = useMemo(() => {
    if (!isPresetStory) return [];
    const pool = state.preset_character_pool;
    return Array.isArray(pool) ? (pool as PregenPreview[]) : [];
  }, [isPresetStory, state]);
  const kpStoryInjection = String(state.kp_story_injection || "default");
  const prepCharacters = Array.isArray(state.prep_characters)
    ? (state.prep_characters as PrepCharacter[])
    : [];
  const needsStoryPrep = Boolean(
    room &&
      room.status === "lobby" &&
      room.dm_mode &&
      !state.story_prep_skipped &&
      state.story_source === "generated" &&
      state.published === false
  );

  const runAction = async (action: () => Promise<void>) => {
    if (busy) return;
    setBusy(true);
    document.body.classList.add("cursor-waiting");
    setError("");
    try {
      await action();
    } catch (err) {
      setError(err instanceof Error ? err.message : "操作失败");
    } finally {
      document.body.classList.remove("cursor-waiting");
      setBusy(false);
    }
  };

  if (!activeProfile) return null;

  return (
    <div className="page-shell">
      <header className="topbar">
        <div className="brand">
          <span className="brand-dot" />
          TRPG Agent · React
        </div>
        <div className="topbar-actions">
          <span className="mode-badge">{activeProfile.slot.toUpperCase()}</span>
          <button
            className="ghost-btn small"
            type="button"
            onClick={() => navigate("/lobby")}
          >
            返回大厅
          </button>
        </div>
      </header>

      <main className="room-content">
        {error && <p className="form-error">{error}</p>}
        {loading ? (
          <p className="empty-hint">正在进入房间…</p>
        ) : !room ? (
          <div className="panel">
            <p className="empty-hint">房间不存在或无法访问。</p>
            <button
              className="ghost-btn"
              type="button"
              onClick={() => void loadRoom()}
            >
              重试
            </button>
          </div>
        ) : (
          <>
            <section className="room-banner">
              <div>
                <span className="eyebrow">ROOM #{room.session_id}</span>
                <h1>
                  {room.title}
                  {state.title_status === "pending" ? "（生成标题中…）" : ""}
                </h1>
                <div className="room-meta">
                  <span className={`status-dot ${room.status}`}>
                    {STATUS_LABEL[room.status] || room.status}
                  </span>
                  <span>{room.dm_mode ? "房主主持人 + AI 辅助" : "AI 主持人"}</span>
                  <span>
                    {isPresetStory
                      ? "预设故事"
                      : playMode === "investigation"
                      ? "调查模式"
                      : "饰演模式"}
                  </span>
                  <span>目标 {room.target_min ?? "-"} 分钟</span>
                  {room.module?.title && <span>{room.module.title}</span>}
                </div>
              </div>
              <button
                className="ghost-btn"
                type="button"
                onClick={() => void loadRoom()}
              >
                刷新状态
              </button>
            </section>

            {needsStoryPrep && roomId ? (
              <StoryPrepPanel
                roomId={numericRoomId}
                profileId={activeProfile.id}
                playMode={playMode}
                prepCharacters={prepCharacters}
                onRefresh={() => void loadRoom(false)}
                onPublished={(view) => setRoom(view)}
              />
            ) : null}

            {room.status === "lobby" ? (
              <>
                <section className="panel">
                  <div className="panel-head">
                    <div>
                      <h2>房间成员</h2>
                      <span className="muted">
                        {isGmHost
                          ? `主持人 1 位 · 玩家 ${playerMembers.length}/${room.max_players || "?"}`
                          : `玩家 ${playerMembers.length}/${room.max_players || "?"}`}
                      </span>
                    </div>
                    <div className="lobby-actions">
                      {isHost &&
                        playerMembers.length < (room.max_players || 4) && (
                          <button
                            className="ghost-btn small"
                            type="button"
                            disabled={busy}
                            onClick={() =>
                              void runAction(async () => {
                                setAddingAi(true);
                                try {
                                  const view = await addAiMember(
                                    numericRoomId,
                                    activeProfile.id
                                  );
                                  setRoom(view);
                                } finally {
                                  setAddingAi(false);
                                }
                              })
                            }
                          >
                            {addingAi ? "添加中…" : "添加 AI 玩家"}
                          </button>
                        )}
                      <button
                        className="ghost-btn small"
                        type="button"
                        onClick={() => void loadRoom()}
                      >
                        刷新
                      </button>
                    </div>
                  </div>

                  <div className="member-list waiting-role-layers">
                    {hostMembers.length > 0 && (
                      <div className="waiting-role-layer waiting-host-layer">
                        <span className="waiting-layer-title">
                          主持人（独立角色，不与玩家共用角色层）
                        </span>
                        {hostMembers.map((member) => (
                          <MemberRow
                            key={member.member_id}
                            member={member}
                            isSelf={member.member_id === room.current_member_id}
                            isHost={isHost}
                            dmMode={Boolean(room.dm_mode)}
                            roomId={numericRoomId}
                            hostProfileId={activeProfile.id}
                            onUpdated={setRoom}
                            onError={setError}
                          />
                        ))}
                      </div>
                    )}
                    <div className="waiting-role-layer waiting-player-layer">
                      <span className="waiting-layer-title">
                        玩家（{playerMembers.length}）
                      </span>
                      {playerMembers.map((member) => (
                        <MemberRow
                          key={member.member_id}
                          member={member}
                          isSelf={member.member_id === room.current_member_id}
                          isHost={isHost}
                          dmMode={Boolean(room.dm_mode)}
                          roomId={numericRoomId}
                          hostProfileId={activeProfile.id}
                          onUpdated={setRoom}
                          onError={setError}
                        />
                      ))}
                    </div>
                  </div>
                </section>

                {(isGmHost || prepCharacters.length > 0) && (
                  <PrepCharactersPanel
                    roomId={numericRoomId}
                    profileId={activeProfile.id}
                    isGmHost={isGmHost}
                    prepCharacters={prepCharacters}
                    compact={false}
                    onUpdated={setRoom}
                    onRefresh={() => void loadRoom(false)}
                    onError={setError}
                  />
                )}

                {!isGmHost && currentMember ? (
                  <section className="panel">
                    <div className="panel-head">
                      <div>
                        <h2>角色与准备</h2>
                        <span className="muted">
                          {room.module?.preset_tier === "full"
                            ? "完全预设：使用本故事预设角色"
                            : "可选择预设角色或角色库角色"}
                        </span>
                      </div>
                      <span
                        className={`mini-pill ${
                          currentMember.approval_status === "approved"
                            ? "ok"
                            : ""
                        }`}
                      >
                        {currentMember.approval_status === "approved"
                          ? "角色已通过"
                          : currentMember.approval_status === "pending"
                          ? "等待审批"
                          : "未选择角色"}
                      </span>
                    </div>

                    <div className="field-grid">
                      <label className="field">
                        我的角色
                        <select
                          value={characterChoice(
                            currentMember,
                            pregens,
                            characters
                          )}
                          disabled={busy}
                          onChange={(event) =>
                            void runAction(async () => {
                              const value = event.target.value;
                              let character:
                                | { source: "pregen"; id: string }
                                | { source: "library"; character_id: number }
                                | null = null;
                              if (value.startsWith("pregen:")) {
                                character = {
                                  source: "pregen",
                                  id: value.slice("pregen:".length),
                                };
                              } else if (value.startsWith("char-")) {
                                character = {
                                  source: "library",
                                  character_id: Number(value.slice(5)),
                                };
                              }
                              if (!character) return;
                              const view = await setRoomCharacter(
                                numericRoomId,
                                activeProfile.id,
                                character
                              );
                              setRoom(view);
                            })
                          }
                        >
                          {characterChoice(currentMember, pregens, characters) ===
                            "" && (
                            <option value="" disabled>
                              请选择角色
                            </option>
                          )}
                          {pregens.map((pregen) => (
                            <option key={pregen.id} value={`pregen:${pregen.id}`}>
                              {pregen.name}
                              {pregen.occupation ? ` · ${pregen.occupation}` : ""}
                            </option>
                          ))}
                          {room.module?.preset_tier !== "full" &&
                            characters.map((character) => (
                              <option key={character.id} value={`char-${character.id}`}>
                                {character.name} · {character.ruleset_id || "角色"}
                              </option>
                            ))}
                        </select>
                      </label>

                      <div className="field">
                        背景/暗线注入
                        <span className="field-hint">
                          {isPresetStory
                            ? "预设故事中的非预设角色视为调查员，默认不注入背景与暗线；预设角色沿用默认。"
                            : playMode === "investigation"
                            ? "调查模式：角色背景与暗线默认不注入。"
                            : room.dm_mode
                            ? "由人类 KP 决定是否注入角色背景/暗线。"
                            : "饰演模式：角色背景与暗线默认提交给主持 Agent。"}
                        </span>
                      </div>
                    </div>

                    <p className="field-hint room-hint">
                      需要新建角色时，可暂在
                      <a href="/static/index.html" target="_blank" rel="noreferrer">
                        {" "}
                        旧版角色创建页{" "}
                      </a>
                      创建后回到此处选择。
                    </p>

                    <div className="room-prep-actions">
                      <button
                        className={currentMember.ready ? "ghost-btn" : "primary-btn"}
                        type="button"
                        disabled={
                          busy || currentMember.approval_status !== "approved"
                        }
                        onClick={() =>
                          void runAction(async () => {
                            const view = await setReady(
                              numericRoomId,
                              activeProfile.id,
                              !(currentMember.ready || false)
                            );
                            setRoom(view);
                          })
                        }
                      >
                        {currentMember.ready ? "取消准备" : "我已准备"}
                      </button>
                    </div>
                  </section>
                ) : null}

                {isHost ? (
                  <section className="panel host-control-panel">
                    <div className="panel-head">
                      <div>
                        <h2>房主控制</h2>
                        <span className="muted">
                          {room.dm_mode
                            ? "确认玩家准备并批准角色卡后开始"
                            : "所有玩家准备后开始游戏"}
                        </span>
                      </div>
                    </div>
                    {isGmHost && (
                      <div className="kp-injection-row">
                        <label className="field">
                          KP 注入策略（优先级高于玩法模式默认）
                          <select
                            value={kpStoryInjection}
                            disabled={busy}
                            onChange={(event) =>
                              void runAction(async () => {
                                const view = await setStoryInjection(
                                  numericRoomId,
                                  activeProfile.id,
                                  event.target.value as
                                    | "none"
                                    | "story_agent"
                                    | "kp"
                                    | "default"
                                );
                                setRoom(view);
                              })
                            }
                          >
                            <option value="default">按玩法模式默认</option>
                            <option value="kp">提交给 KP（我可见）</option>
                            <option value="story_agent">提交给主持 Agent</option>
                            <option value="none">不注入</option>
                          </select>
                        </label>
                      </div>
                    )}
                    <div className="host-control-actions">
                      <button
                        className="ghost-btn"
                        type="button"
                        disabled={busy}
                        onClick={() =>
                          void runAction(async () => {
                            await roomControl(
                              numericRoomId,
                              "cancel",
                              activeProfile.id
                            );
                            navigate("/lobby");
                          })
                        }
                      >
                        取消房间
                      </button>
                      <button
                        className="primary-btn"
                        type="button"
                        disabled={busy}
                        title="点击后由服务端校验全部角色与准备状态"
                        onClick={() =>
                          void runAction(async () => {
                            const view = await roomControl(
                              numericRoomId,
                              "start",
                              activeProfile.id
                            );
                            setRoom(view);
                          })
                        }
                      >
                        {busy ? "处理中…" : "开始游戏"}
                      </button>
                    </div>
                  </section>
                ) : null}

                <RoomChat
                  roomId={numericRoomId}
                  profileId={activeProfile.id}
                  messages={room.messages || []}
                  allowKp={!room.dm_mode}
                  masterLabel={masterLabelForRuleset(room.ruleset?.id)}
                  onUpdated={setRoom}
                />
              </>
            ) : (
              <GameStage
                room={room}
                roomId={numericRoomId}
                profileId={activeProfile.id}
                mode={activeProfile.slot}
                onRoomUpdate={setRoom}
              />
            )}
          </>
        )}
      </main>
    </div>
  );
}

function characterChoice(
  member: RoomMemberView,
  pregens: Array<{ id: string; name: string }>,
  characters: CharacterSummary[]
): string {
  if (member.pending_character) return "";
  const name = member.character_name || "";
  const pregen = pregens.find((item) => item.name === name);
  if (pregen) return `pregen:${pregen.id}`;
  const library = characters.find((item) => item.name === name);
  if (library) return `char-${library.id}`;
  return "";
}

function MemberRow({
  member,
  isSelf,
  isHost,
  dmMode,
  roomId,
  hostProfileId,
  onUpdated,
  onError,
}: {
  member: RoomMemberView;
  isSelf: boolean;
  isHost: boolean;
  dmMode: boolean;
  roomId: number;
  hostProfileId: number;
  onUpdated: (view: RoomView) => void;
  onError: (message: string) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [memberCard, setMemberCard] = useState<Record<string, unknown> | null>(
    null
  );
  const openCard = async () => {
    setBusy(true);
    try {
      const detail = await getMemberCharacter(
        roomId,
        member.member_id,
        hostProfileId
      );
      setMemberCard(detail.sheet || {});
    } catch (err) {
      onError(err instanceof Error ? err.message : "加载角色卡失败");
    } finally {
      setBusy(false);
    }
  };
  const decide = async (approve: boolean) => {
    setBusy(true);
    try {
      const view = await decideMemberCharacter(
        roomId,
        member.member_id,
        hostProfileId,
        approve
      );
      onUpdated(view);
    } catch (err) {
      onError(err instanceof Error ? err.message : "审批失败");
    } finally {
      setBusy(false);
    }
  };
  const regenerate = async () => {
    setBusy(true);
    document.body.classList.add("cursor-waiting");
    try {
      const view = await regenerateAiMember(
        roomId,
        hostProfileId,
        member.member_id
      );
      onUpdated(view);
    } catch (err) {
      onError(err instanceof Error ? err.message : "重新生成 AI 角色失败");
    } finally {
      document.body.classList.remove("cursor-waiting");
      setBusy(false);
    }
  };
  const pendingApproval = member.approval_status === "pending";
  const pendingCharacter = Boolean(member.pending_character);
  return (
    <div className={`member-row ${isSelf ? "self" : ""}`}>
      <div
        className={`avatar-dot ${pendingCharacter ? "pending-avatar" : ""}`}
        style={
          member.character_theme_color
            ? {
                borderColor: member.character_theme_color,
                boxShadow: `0 0 0 2px ${member.character_theme_color}33`,
              }
            : undefined
        }
      >
        {pendingCharacter
          ? "+"
          : (member.character_name || member.display_name || "?").slice(0, 1)}
      </div>
      <div className="member-main">
        <strong>
          {member.display_name || "玩家"}
          {isSelf ? "（你）" : ""}
        </strong>
        <span className="muted">
          {ROLE_LABEL[member.role || ""] || member.role || "成员"}
          {member.is_ai ? " · AI 玩家" : ""}
          {pendingCharacter
            ? ` · ${member.pending_character_label || "待确认角色"}`
            : member.character_name
            ? ` · ${member.character_name}${
                member.character_occupation
                  ? `（${member.character_occupation}）`
                  : ""
              }`
            : " · 未选择角色"}
        </span>
      </div>
      <div className="member-status">
        {dmMode && member.approval_status && (
          <span
            className={`mini-pill ${
              member.approval_status === "approved" ? "ok" : ""
            }`}
          >
            {member.approval_status === "approved"
              ? "已通过"
              : member.approval_status === "rejected"
              ? "已拒绝"
              : "待审批"}
          </span>
        )}
        {pendingCharacter && (
          <span className="mini-pill warning">待完善角色</span>
        )}
        {member.role !== "gm" && !pendingCharacter && (
          <span className={`mini-pill ${member.ready ? "ok" : ""}`}>
            {member.ready ? "已准备" : "未准备"}
          </span>
        )}
        {isHost &&
          member.is_ai &&
          member.character_regeneratable !== false &&
          !member.character_preset && (
          <button
            className="ghost-btn tiny"
            type="button"
            disabled={busy}
            onClick={() => void regenerate()}
          >
            {busy ? "生成中…" : "重新生成角色"}
          </button>
        )}
        {isHost && dmMode && member.character_name && (
          <button
            className="ghost-btn tiny"
            type="button"
            disabled={busy}
            onClick={() => void openCard()}
          >
            查看卡
          </button>
        )}
        {isHost && dmMode && pendingApproval && (
          <div className="approval-actions">
            <button
              className="primary-btn tiny"
              type="button"
              disabled={busy}
              onClick={() => void decide(true)}
            >
              批准
            </button>
            <button
              className="ghost-btn tiny"
              type="button"
              disabled={busy}
              onClick={() => void decide(false)}
            >
              拒绝
            </button>
          </div>
        )}
      </div>
      {memberCard && (
        <div className="modal-backdrop" onClick={() => setMemberCard(null)}>
          <div
            className="modal-card member-card-modal"
            onClick={(event) => event.stopPropagation()}
          >
            <div className="modal-head">
              <h2>角色卡 · {member.character_name || member.display_name}</h2>
              <button
                className="ghost-btn tiny"
                type="button"
                onClick={() => setMemberCard(null)}
              >
                关闭
              </button>
            </div>
            <pre className="member-card-pre">
              {JSON.stringify(memberCard, null, 2)}
            </pre>
          </div>
        </div>
      )}
    </div>
  );
}

function RoomChat({
  roomId,
  profileId,
  messages,
  allowKp,
  masterLabel,
  onUpdated,
}: {
  roomId: number;
  profileId: number;
  messages: RoomMessage[];
  allowKp: boolean;
  masterLabel: string;
  onUpdated: (view: RoomView) => void;
}) {
  const [text, setText] = useState("");
  const [sending, setSending] = useState(false);
  const [target, setTarget] = useState<"all" | "kp">("all");
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!text.trim() || sending) return;
    setSending(true);
    try {
      const view =
        allowKp && target === "kp"
          ? await sendKpOocChat(roomId, profileId, text.trim())
          : await sendRoomChat(roomId, profileId, text.trim());
      setText("");
      onUpdated(view);
    } finally {
      setSending(false);
    }
  };
  return (
    <section className="panel">
      <div className="panel-head">
        <div>
          <h2>准备阶段聊天</h2>
          <span className="muted">不影响行动队列，可讨论角色与分工</span>
        </div>
      </div>
      <div className="chat-box">
        {messages.slice(-20).map((message) => {
          const payload = message.payload || {};
          const chatTone =
            payload.from === "ai_kp"
              ? " chat-ai-kp"
              : payload.target === "kp"
              ? " chat-target-kp"
              : "";
          return (
            <div
              className={`chat-line ${
                message.role === "系统" || message.kind === "system"
                  ? "system"
                  : chatTone
              }`}
              key={`${message.id}-${message.created_at || ""}`}
            >
              <span className="chat-role">{message.role}</span>
              <span>{message.text}</span>
            </div>
          );
        })}
        {!messages.length && <p className="empty-hint">还没有聊天消息。</p>}
      </div>
      <form className="chat-form" onSubmit={submit}>
        {allowKp && (
          <select
            className="discussion-target-select"
            value={target}
            onChange={(event) => setTarget(event.target.value as "all" | "kp")}
            disabled={sending}
            title="对谁说"
          >
            <option value="all">全体</option>
            <option value="kp">{masterLabel}（AI）</option>
          </select>
        )}
        <input
          value={text}
          onChange={(event) => setText(event.target.value)}
          placeholder={
            allowKp && target === "kp"
              ? `向 ${masterLabel}（AI）询问故事与准备阶段问题…`
              : "输入准备阶段聊天…"
          }
          maxLength={500}
        />
        <button
          className="primary-btn small"
          type="submit"
          disabled={sending || !text.trim()}
        >
          发送
        </button>
      </form>
    </section>
  );
}

function PrepCharactersPanel({
  roomId,
  profileId,
  isGmHost,
  prepCharacters,
  compact = false,
  onUpdated,
  onRefresh,
  onError,
}: {
  roomId: number;
  profileId: number;
  isGmHost: boolean;
  prepCharacters: PrepCharacter[];
  compact?: boolean;
  onUpdated: (view: RoomView) => void;
  onRefresh: () => void;
  onError: (message: string) => void;
}) {
  const [prompt, setPrompt] = useState("");
  const [busy, setBusy] = useState(false);

  const generate = async () => {
    if (busy) return;
    setBusy(true);
    try {
      await generatePrepCharacter(roomId, profileId, prompt.trim());
      setPrompt("");
      onRefresh();
    } catch (err) {
      onError(err instanceof Error ? err.message : "生成候选角色失败");
    } finally {
      setBusy(false);
    }
  };

  const select = async (prepId: string) => {
    if (busy) return;
    setBusy(true);
    try {
      const view = await selectPrepCharacter(roomId, profileId, prepId);
      onUpdated(view);
    } catch (err) {
      onError(err instanceof Error ? err.message : "选用候选角色失败");
    } finally {
      setBusy(false);
    }
  };

  if (!isGmHost && prepCharacters.length === 0) return null;
  return (
    <section className={`panel prep-characters-panel ${compact ? "compact" : ""}`}>
      <div className="panel-head">
        <div>
          <h2>筹备候选角色</h2>
          <span className="muted">
            故事筹备 Agent 按需调用角色 Agent 生成；故事全员可见，暗线仅 KP 或全部玩家准备后对选用者可见
          </span>
        </div>
      </div>
      {isGmHost && (
        <div className="prep-generate-row">
          <input
            value={prompt}
            onChange={(event) => setPrompt(event.target.value)}
            placeholder="可选：给角色 Agent 的额外要求（职业、性格、与故事的联系…）"
            disabled={busy}
          />
          <button
            className="primary-btn small"
            type="button"
            disabled={busy}
            onClick={() => void generate()}
          >
            {busy ? "生成中…" : "生成候选角色"}
          </button>
        </div>
      )}
      <div className="prep-character-list">
        {prepCharacters.length === 0 && (
          <p className="empty-hint">
            还没有候选角色；人类 KP 可按需生成供玩家参考或选用。
          </p>
        )}
        {prepCharacters.map((item) => {
          const selectedBy = item.selected_by_profile_id;
          const selectedByMe = selectedBy === profileId;
          const taken = selectedBy != null && !selectedByMe;
          return (
            <article className="prep-character-card" key={item.id}>
              <header>
                <strong>{item.name || "未命名候选角色"}</strong>
                {item.occupation && <span className="muted"> · {item.occupation}</span>}
              </header>
              <p>{item.story || "（暂无故事描述）"}</p>
              {item.secret_visible && item.secret_line ? (
                <p className="prep-secret">暗线：{item.secret_line}</p>
              ) : item.has_secret ? (
                <p className="field-hint">
                  暗线：全部玩家进入准备阶段后，仅对选用该角色的玩家可见。
                </p>
              ) : null}
              {!isGmHost && (
                <div className="prep-card-actions">
                  <button
                    className={selectedByMe ? "ghost-btn tiny" : "primary-btn tiny"}
                    type="button"
                    disabled={busy || taken || selectedByMe}
                    onClick={() => void select(item.id)}
                  >
                    {selectedByMe ? "已选用" : taken ? "已被其他玩家选用" : "选用此角色"}
                  </button>
                </div>
              )}
            </article>
          );
        })}
      </div>
    </section>
  );
}

function StoryPrepPanel({
  roomId,
  profileId,
  playMode,
  prepCharacters,
  onRefresh,
  onPublished,
}: {
  roomId: number;
  profileId: number;
  playMode: string;
  prepCharacters: PrepCharacter[];
  onRefresh: () => void;
  onPublished: (view: RoomView) => void;
}) {
  const [messages, setMessages] = useState<Array<{ role: string; content: string }>>(
    []
  );
  const [input, setInput] = useState("");
  const [brief, setBrief] = useState<Record<string, unknown> | null>(null);
  const [loading, setLoading] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState("");

  const requestPrep = useCallback(
    async (nextMessages: Array<{ role: string; content: string }>) => {
      setLoading(true);
      setError("");
      try {
        const data = await storyChat(roomId, profileId, nextMessages);
        setBrief(data.brief);
        setMessages([
          ...nextMessages,
          { role: "assistant", content: data.reply },
        ]);
      } catch (err) {
        setError(err instanceof Error ? err.message : "故事筹备失败");
      } finally {
        setLoading(false);
      }
    },
    [roomId, profileId]
  );

  useEffect(() => {
    if (loaded) return;
    setLoaded(true);
    void requestPrep([]);
  }, [loaded, requestPrep]);

  const send = async (event: FormEvent) => {
    event.preventDefault();
    if (!input.trim() || loading) return;
    const nextMessages = [
      ...messages,
      { role: "user", content: input.trim() },
    ];
    setInput("");
    setMessages(nextMessages);
    await requestPrep(nextMessages);
  };

  const publish = async () => {
    setLoading(true);
    setError("");
    try {
      const view = await publishRoom(roomId, profileId, brief);
      onPublished(view);
    } catch (err) {
      setError(err instanceof Error ? err.message : "发布失败");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true">
      <section className="story-prep-panel story-prep-modal">
        <div className="panel-head">
          <div>
            <h2>故事筹备</h2>
            <span className="muted">
              生成式故事 + 房主主持人：与故事生成 Agent 确认后发布房间 ·{" "}
              {playMode === "investigation" ? "调查模式" : "饰演模式"}
            </span>
          </div>
        </div>
        {error && <p className="form-error">{error}</p>}
        <div className="story-prep-grid">
          <div className="story-prep-chat">
            <div className="chat-box tall">
              {messages.map((message, index) => (
                <div className={`chat-line ${message.role}`} key={index}>
                  <span className="chat-role">
                    {message.role === "user" ? "主持人" : "故事生成 Agent"}
                  </span>
                  <span>{message.content}</span>
                </div>
              ))}
              {loading && <p className="empty-hint">故事生成 Agent 思考中…</p>}
            </div>
            <form className="chat-form" onSubmit={send}>
              <input
                value={input}
                onChange={(event) => setInput(event.target.value)}
                placeholder="修改梗概、节点或 NPC…"
                disabled={loading}
              />
              <button
                className="primary-btn small"
                type="submit"
                disabled={loading || !input.trim()}
              >
                发送
              </button>
            </form>
          </div>
          <aside className="story-prep-side">
            <PrepCharactersPanel
              roomId={roomId}
              profileId={profileId}
              isGmHost
              prepCharacters={prepCharacters}
              compact
              onUpdated={onPublished}
              onRefresh={onRefresh}
              onError={setError}
            />
            <div className="story-prep-actions">
              <button
                className="primary-btn"
                type="button"
                disabled={loading}
                onClick={() => void publish()}
              >
                确定并发布房间
              </button>
            </div>
          </aside>
        </div>
      </section>
    </div>
  );
}
