import { useEffect, useMemo, useRef, useState, type CSSProperties, type FormEvent } from "react";
import {
  answerQuestion,
  endForkBranch,
  forkBranch,
  getRoomSettings,
  replySecretThread,
  rollbackForkBranch,
  sendAction,
  sendActionStream,
  sendDiscussion,
  sendKpOocChat,
  swipeLastNarration,
  updateRoomSettings,
} from "../api/game";
import type { RoomMessage, RoomView } from "../api/types";
import { useAppStore } from "../stores/appStore";
import { useRoomSocket } from "../hooks/useRoomSocket";
import { fetchRoom } from "../api/lobby";
import { submitRoomFeedback } from "../api/extras";
import ItemsPanel from "./ItemsPanel";
import GmAssistPanel from "./GmAssistPanel";
import NotebookPanel from "./NotebookPanel";
import FeedbackControl from "./FeedbackControl";
import MapPanel from "./MapPanel";
import CharacterPanel from "./CharacterPanel";
import CombatHud from "./CombatHud";
import { useNotebook } from "../hooks/useNotebook";

const ROLE_LABEL: Record<string, string> = {
  coc7e: "KP",
  dnd5e_srd: "DM",
};

function gmLabel(rulesetId?: string): string {
  return ROLE_LABEL[rulesetId || ""] || "GM";
}

function MessageBubble({
  message,
  isLastNarration,
  canSwipe,
  onSwipe,
  swiping,
  roomId,
  profileId,
  onNote,
}: {
  message: RoomMessage;
  isLastNarration: boolean;
  canSwipe: boolean;
  onSwipe: () => void;
  swiping: boolean;
  roomId: number;
  profileId: number;
  onNote: (text: string, source?: string) => void;
}) {
  const progress = message.payload?.progress;
  const ending = message.payload?.ending;
  const feedbackAgent = ["narration", "gm", "hint"].includes(message.kind)
    ? "host_agent"
    : "";
  const chatStyle = (() => {
    if (message.kind !== "chat") return { className: "", style: undefined };
    const payload = (message.payload || {}) as Record<string, unknown>;
    if (payload.from === "ai_kp") {
      return { className: "chat-ai-kp", style: { "--chat-accent": "#f5b942" } };
    }
    if (payload.target === "kp") {
      return { className: "chat-target-kp", style: { "--chat-accent": "#c792ea" } };
    }
    if (payload.ai === true || payload.member_id) {
      return { className: "chat-ai-player", style: { "--chat-accent": "#5fd7c4" } };
    }
    const palette = ["#79c0ff", "#d2a8ff", "#ffa657", "#f778ba", "#7ee787"];
    const seed = String(message.role || "player");
    let total = 0;
    for (let index = 0; index < seed.length; index += 1) {
      total = (total * 31 + seed.charCodeAt(index)) >>> 0;
    }
    return {
      className: "chat-player",
      style: { "--chat-accent": palette[total % palette.length] },
    };
  })();
  return (
    <article
      className={`game-message kind-${message.kind} ${chatStyle.className}`.trim()}
      style={chatStyle.style as CSSProperties | undefined}
    >
      <span className="game-message-role">{message.role || "系统"}</span>
      {message.kind === "narration" ? (
        <div className="game-message-text narration-text">{message.text}</div>
      ) : (
        <div className="game-message-text">{message.text}</div>
      )}
      <div className="game-message-meta">
        {progress?.label && !ending && (
          <span className={`mini-pill progress-${progress.status || "flavor"}`}>
            {progress.label}
          </span>
        )}
        {ending && (
          <span className="mini-pill warning">
            达成结局{message.payload?.ending_title ? `「${message.payload.ending_title}」` : ""}
          </span>
        )}
        {isLastNarration && canSwipe && (
          <button
            className="ghost-btn tiny"
            type="button"
            disabled={swiping}
            onClick={onSwipe}
          >
            {swiping ? "重写中…" : "换一种写法"}
          </button>
        )}
        {message.text && (
          <button
            className="ghost-btn tiny"
            type="button"
            onClick={() => onNote(message.text, message.role || "")}
          >
            记入笔记
          </button>
        )}
        {feedbackAgent && (
          <FeedbackControl
            roomId={roomId}
            profileId={profileId}
            agentType={feedbackAgent}
            messageId={message.id}
          />
        )}
      </div>
    </article>
  );
}

export default function GameStage({
  room,
  roomId,
  profileId,
  mode,
  onRoomUpdate,
}: {
  room: RoomView;
  roomId: number;
  profileId: number;
  mode: string;
  onRoomUpdate: (view: RoomView) => void;
}) {
  const { activeProfile } = useAppStore();
  const [tab, setTab] = useState<"action" | "discussion">("action");
  const [text, setText] = useState("");
  const [discussionText, setDiscussionText] = useState("");
  const [discussionTarget, setDiscussionTarget] = useState("all");
  const [sending, setSending] = useState(false);
  const [streamingText, setStreamingText] = useState("");
  const [error, setError] = useState("");
  const [answerText, setAnswerText] = useState("");
  const [answering, setAnswering] = useState(false);
  const [swiping, setSwiping] = useState(false);
  const [startedAt] = useState(() => Date.now());
  const [editCount, setEditCount] = useState(0);
  const [diceEvent, setDiceEvent] = useState<{
    id: number;
    value: number;
    outcome: string;
    outcomeLabel: string;
    text: string;
  } | null>(null);
  const [feedbackScores, setFeedbackScores] = useState<Record<string, number>>({});
  const [feedbackComment, setFeedbackComment] = useState("");
  const [feedbackSent, setFeedbackSent] = useState(false);
  const [forkConfirmOpen, setForkConfirmOpen] = useState(false);
  const [forkDirection, setForkDirection] = useState("");
  const [storyChainEnabled, setStoryChainEnabled] = useState<boolean | null>(null);
  const [storyChainCanEnable, setStoryChainCanEnable] = useState<boolean>(true);
  const [storyChainDisabledReason, setStoryChainDisabledReason] = useState<string>("");
  const [temporaryBranchEnabled, setTemporaryBranchEnabled] = useState<boolean>(true);
  const [temporaryBranchAllowed, setTemporaryBranchAllowed] = useState<boolean>(true);
  const [savingSettings, setSavingSettings] = useState(false);
  const messagesRef = useRef<HTMLDivElement | null>(null);
  const seenDiceRef = useRef<Set<number> | null>(null);
  const notebook = useNotebook(
    `trpg:notebook:${mode}:${roomId}:${profileId}`
  );

  const currentMember = (room.members || []).find(
    (item) => item.member_id === room.current_member_id
  );
  const isGmHost = Boolean(room.dm_mode && currentMember?.role === "gm");
  const isRoomHost = Boolean(
    currentMember && (currentMember.role === "host" || currentMember.role === "gm")
  );
  const storyChainAllowed =
    storyChainEnabled === null
      ? room.state?.story_chain_enabled === true
      : storyChainEnabled;
  const effectiveStoryChainDisabledReason =
    storyChainDisabledReason ||
    String(
      (room.state as Record<string, unknown> | undefined)
        ?.story_chain_disabled_reason || ""
    ) ||
    "当前房间设置未开启新故事链路生成，可在房间设置中开启";
  const masterLabel = gmLabel(room.ruleset?.id);
  const messages = room.messages || [];
  const visibleMessages = useMemo(
    () =>
      (tab === "discussion" ? messages : messages).filter((message) =>
        tab === "discussion"
          ? message.kind === "chat"
          : message.kind !== "chat"
      ),
    [messages, tab]
  );
  const lastNarrationId = useMemo(() => {
    for (let index = messages.length - 1; index >= 0; index -= 1) {
      if (messages[index].kind === "narration") return messages[index].id;
    }
    return null;
  }, [messages]);
  const activePrompt = room.secret_thread || room.question;
  const promptId = activePrompt?.id || "";
  const endingChoices = Array.isArray(room.state?.ending_choices)
    ? (room.state?.ending_choices as Array<{
        choice: string;
        label?: string;
        available?: boolean;
        reason?: string;
      }>)
    : [];
  const actionOptionsPayload = (room.state?.action_options || {}) as {
    options?: string[];
    option_details?: Array<{ label?: string; kind?: string; target?: string }>;
    entities?: Array<{ kind?: string; id?: string; name?: string; label?: string; action?: string }>;
  };
  const actionOptions = Array.isArray(actionOptionsPayload.options)
    ? actionOptionsPayload.options || []
    : [];
  const actionOptionEntries = actionOptions.map((label, index) => {
    const detail = actionOptionsPayload.option_details?.[index];
    return {
      label,
      kind: detail?.kind || "other",
      target: detail?.target || "",
      index,
    };
  });
  const actionEntities = Array.isArray(actionOptionsPayload.entities)
    ? actionOptionsPayload.entities.filter((item) => item && item.label && item.action)
    : [];

  useEffect(() => {
    if (!isRoomHost) return;
    let cancelled = false;
    getRoomSettings(roomId, profileId)
      .then((data) => {
        if (!cancelled) {
          setStoryChainEnabled(Boolean(data.story_chain_enabled));
          setStoryChainCanEnable(data.story_chain_can_enable !== false);
          setStoryChainDisabledReason(
            String(data.story_chain_disabled_reason || "")
          );
          setTemporaryBranchEnabled(data.temporary_branch_enabled !== false);
          setTemporaryBranchAllowed(data.temporary_branch_allowed !== false);
        }
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [roomId, profileId, isRoomHost, room.last_seq]);

  const toggleStoryChainSetting = async (checked: boolean) => {
    if (!isRoomHost || savingSettings) return;
    setSavingSettings(true);
    setStoryChainEnabled(checked);
    setError("");
    try {
      const data = await updateRoomSettings(roomId, profileId, {
        story_chain_enabled: checked,
      });
      setStoryChainEnabled(Boolean(data.story_chain_enabled));
      setStoryChainCanEnable(data.story_chain_can_enable !== false);
      setStoryChainDisabledReason(
        String(data.story_chain_disabled_reason || "")
      );
    } catch (err) {
      setStoryChainEnabled(!checked);
      setError(err instanceof Error ? err.message : "保存房间设置失败");
    } finally {
      setSavingSettings(false);
    }
  };

  const toggleTemporaryBranchSetting = async (checked: boolean) => {
    if (!isRoomHost || savingSettings) return;
    setSavingSettings(true);
    setTemporaryBranchEnabled(checked);
    setError("");
    try {
      const data = await updateRoomSettings(roomId, profileId, {
        temporary_branch_enabled: checked,
      });
      setTemporaryBranchEnabled(data.temporary_branch_enabled !== false);
      setTemporaryBranchAllowed(data.temporary_branch_allowed !== false);
      setStoryChainDisabledReason(
        String(data.story_chain_disabled_reason || storyChainDisabledReason)
      );
    } catch (err) {
      setTemporaryBranchEnabled(!checked);
      setError(err instanceof Error ? err.message : "保存房间设置失败");
    } finally {
      setSavingSettings(false);
    }
  };

  useRoomSocket(
    roomId,
    profileId,
    mode,
    room.last_seq || 0,
    () => {
      void refreshRoom();
    },
    room.status === "playing" || room.status === "paused"
  );

  async function refreshRoom() {
    try {
      const view = await fetchRoom(roomId, profileId);
      onRoomUpdate(view);
    } catch {
      /* 保留当前视图，等待下一次事件 */
    }
  }

  useEffect(() => {
    if (!promptId) setAnswerText("");
  }, [promptId]);

  useEffect(() => {
    const container = messagesRef.current;
    if (container) container.scrollTop = container.scrollHeight;
  }, [visibleMessages.length, streamingText, tab]);

  useEffect(() => {
    const diceMessages = (room.messages || []).filter(
      (message) => message.kind === "dice"
    );
    if (seenDiceRef.current === null) {
      seenDiceRef.current = new Set(diceMessages.map((message) => message.id));
      return;
    }
    const fresh = diceMessages.filter(
      (message) => !seenDiceRef.current!.has(message.id)
    );
    if (!fresh.length) return;
    const latest = fresh[fresh.length - 1];
    fresh.forEach((message) => seenDiceRef.current!.add(message.id));
    const payload = latest.payload || {};
    const max = (room.ruleset?.id || "") === "dnd5e_srd" ? 20 : 100;
    let value = Number(payload.roll);
    if (!Number.isFinite(value) || value <= 0) {
      const match = String(latest.text || "").match(/掷出\s*(\d+)/);
      value = match ? Number(match[1]) : 1;
    }
    value = Math.max(1, Math.min(max, Math.floor(value)));
    const stateKey = String(payload.state || "");
    const labels: Record<string, string> = {
      critical_success: "大成功",
      success: "成功",
      failure: "失败",
      critical_failure: "大失败",
    };
    setDiceEvent({
      id: latest.id,
      value,
      outcome: stateKey,
      outcomeLabel: labels[stateKey] || "",
      text: latest.text || "",
    });
  }, [room.messages, room.ruleset?.id]);

  useEffect(() => {
    if (!diceEvent) return;
    const timer = window.setTimeout(() => setDiceEvent(null), 2600);
    return () => window.clearTimeout(timer);
  }, [diceEvent]);

  useEffect(() => {
    seenDiceRef.current = null;
    setDiceEvent(null);
  }, [roomId]);

  const submitAction = async (
    actionText: string,
    choice: string | null = null,
    optionMeta: {
      inputType?: "free_text" | "option" | "quick_action";
      selectedOption?: string;
      selectedIndex?: number;
    } = {}
  ) => {
    const content = actionText.trim();
    if (!content || sending || isGmHost) return;
    setSending(true);
    setError("");
    setStreamingText("");
    const payload = {
      text: content,
      input_type: optionMeta.inputType || ("free_text" as const),
      client_elapsed_ms: Math.max(0, Date.now() - startedAt),
      edit_count: editCount,
      visibility: "table" as const,
      ...(optionMeta.selectedOption ? { selected_option: optionMeta.selectedOption } : {}),
      ...(optionMeta.selectedIndex !== undefined
        ? { selected_index: optionMeta.selectedIndex }
        : {}),
      ...(choice ? { choice } : {}),
    };
    try {
      let view: RoomView | null = null;
      try {
        view = await sendActionStream(roomId, profileId, mode, payload, (delta) =>
          setStreamingText((prev) => prev + delta)
        );
      } catch (streamError) {
        if (streamError instanceof Error && (streamError as any).status) {
          throw streamError;
        }
        view = null;
      }
      if (!view) {
        view = await sendAction(roomId, profileId, mode, payload);
      }
      onRoomUpdate(view);
      setText("");
      setEditCount(0);
    } catch (err) {
      setError(err instanceof Error ? err.message : "行动失败");
    } finally {
      setSending(false);
      setStreamingText("");
    }
  };

  const submitComposer = async (event: FormEvent) => {
    event.preventDefault();
    await submitAction(text);
  };

  const branchView = (room.state?.dynamic_branch || {}) as {
    active?: {
      branch_id?: string;
      mode?: string;
      role?: string;
      status?: string;
      node_titles?: string[];
      turns?: number;
      turns_remaining?: number;
      continuations?: number;
      archived_count?: number;
      can_rollback?: boolean;
      rollback_blocked_reason?: string;
      branch_facts?: Array<{
        id?: string;
        kind?: string;
        title?: string;
        text?: string;
      }>;
    } | null;
    recent?: Array<{
      branch_id?: string;
      mode?: string;
      status?: string;
      summary?: string;
    }>;
  };
  const activeBranch = branchView.active || null;
  const isNewDirection =
    Boolean(activeBranch) &&
    (activeBranch?.mode === "fork" || activeBranch?.mode === "ending");
  const chainViewState = (room.state?.story_chains || {}) as {
    chains?: Array<{
      chain_id?: string;
      status?: string;
      summary?: string;
      play_mode?: string;
    }>;
  };
  const pendingChains = (chainViewState.chains || []).filter(
    (item) => item?.status === "generating"
  );

  const confirmForkBranch = async () => {
    const direction = (forkDirection || text).trim();
    if (!direction || sending || !storyChainAllowed) return;
    setSending(true);
    setError("");
    try {
      const view = await forkBranch(roomId, profileId, direction);
      onRoomUpdate(view);
      setForkConfirmOpen(false);
      setForkDirection("");
      setText("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "开启新走向失败");
    } finally {
      setSending(false);
    }
  };

  const confirmEndFork = async () => {
    if (sending) return;
    if (
      !window.confirm(
        "确认收束新走向？系统会生成本次新走向的结局并结束本局，此操作不可撤销。"
      )
    ) {
      return;
    }
    setSending(true);
    setError("");
    try {
      const view = await endForkBranch(roomId, profileId, text.trim());
      onRoomUpdate(view);
    } catch (err) {
      setError(err instanceof Error ? err.message : "收束新走向失败");
    } finally {
      setSending(false);
    }
  };

  const confirmRollbackFork = async () => {
    if (sending || !activeBranch?.can_rollback) return;
    if (
      !window.confirm("确认回滚新走向？将丢弃本次新走向并恢复原主线方向。")
    ) {
      return;
    }
    setSending(true);
    setError("");
    try {
      const view = await rollbackForkBranch(roomId, profileId);
      onRoomUpdate(view);
    } catch (err) {
      setError(err instanceof Error ? err.message : "回滚新走向失败");
    } finally {
      setSending(false);
    }
  };

  const submitDiscussion = async (event: FormEvent) => {
    event.preventDefault();
    const content = discussionText.trim();
    if (!content || sending) return;
    setSending(true);
    setError("");
    try {
      const view =
        discussionTarget === "kp"
          ? await sendKpOocChat(roomId, profileId, content)
          : discussionTarget.startsWith("ai:")
            ? await sendDiscussion(
                roomId,
                profileId,
                content,
                Number(discussionTarget.slice(3))
              )
            : await sendDiscussion(roomId, profileId, content);
      onRoomUpdate(view);
      setDiscussionText("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "发送讨论失败");
    } finally {
      setSending(false);
    }
  };

  const answerActivePrompt = async (
    answer: string,
    options: { inputType?: "free_text" | "option"; selectedIndex?: number | null } = {}
  ) => {
    const content = answer.trim();
    if (!content || answering || !activePrompt) return;
    setAnswering(true);
    setError("");
    try {
      const view = room.secret_thread
        ? await replySecretThread(
            roomId,
            profileId,
            room.secret_thread.id,
            content
          )
        : await answerQuestion(
            roomId,
            profileId,
            room.question!.id,
            content,
            options
          );
      onRoomUpdate(view);
      setAnswerText("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "提交失败");
    } finally {
      setAnswering(false);
    }
  };

  const swipe = async () => {
    if (swiping) return;
    setSwiping(true);
    setError("");
    try {
      const view = await swipeLastNarration(roomId, profileId);
      onRoomUpdate(view);
    } catch (err) {
      setError(err instanceof Error ? err.message : "重写失败");
    } finally {
      setSwiping(false);
    }
  };

  const ended = room.status === "ended" || Boolean(room.ended);

  const submitPostGameFeedback = async () => {
    if (feedbackSent) return;
    try {
      await submitRoomFeedback(
        roomId,
        profileId,
        feedbackScores,
        feedbackComment.trim()
      );
      setFeedbackSent(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : "反馈提交失败");
    }
  };
  const promptOptions = useMemo(() => {
    const values: string[] = [];
    for (const option of activePrompt?.options || []) {
      if (option && !values.includes(option)) values.push(option);
    }
    if (
      room.secret_thread?.suggested &&
      !values.includes(`建议：${room.secret_thread.suggested}`)
    ) {
      values.push(`建议：${room.secret_thread.suggested}`);
    }
    return values;
  }, [activePrompt, room.secret_thread?.suggested]);

  return (
    <div className="game-layout">
      <div className="game-main-column">
        <div className="game-tabs">
          <button
            type="button"
            className={tab === "action" ? "active" : ""}
            onClick={() => setTab("action")}
          >
            行动
          </button>
          <button
            type="button"
            className={tab === "discussion" ? "active" : ""}
            onClick={() => setTab("discussion")}
          >
            讨论
          </button>
          <button
            type="button"
            className="ghost-btn tiny"
            onClick={() => void refreshRoom()}
          >
            刷新
          </button>
          {room.self_status && (
            <span className="self-status">
              HP {room.self_status.hp ?? "-"}/{room.self_status.max_hp ?? "-"}
              {(room.self_status.conditions || []).length > 0
                ? ` · ${(room.self_status.conditions || []).join("、")}`
                : ""}
            </span>
          )}
        </div>

        <CombatHud
          room={room}
          onAction={(actionText) => void submitAction(actionText)}
          disabled={sending || isGmHost}
        />

        {error && <p className="form-error">{error}</p>}

        <div className="game-messages" ref={messagesRef}>
          {visibleMessages.length === 0 && !streamingText ? (
            <p className="empty-hint">
              {tab === "discussion"
                ? "还没有讨论消息。"
                : `${masterLabel} 暂未给出叙事。`}
            </p>
          ) : null}
          {visibleMessages.map((message) => (
            <MessageBubble
              key={message.id}
              message={message}
              isLastNarration={
                tab === "action" && message.id === lastNarrationId
              }
              canSwipe={
                tab === "action" &&
                !ended &&
                !isGmHost &&
                room.status === "playing" &&
                !sending
              }
              onSwipe={() => void swipe()}
              swiping={swiping}
              roomId={roomId}
              profileId={profileId}
              onNote={(noteText, source) => notebook.add(noteText, source)}
            />
          ))}
          {streamingText && tab === "action" && (
            <article className="game-message kind-narration streaming">
              <span className="game-message-role">{masterLabel}</span>
              <div className="game-message-text narration-text">
                {streamingText}
                <span className="cursor-blink" />
              </div>
            </article>
          )}
        </div>

        {tab === "action" && activePrompt && !ended && (
          <section className="prompt-banner">
            <div className="prompt-title">
              {room.secret_thread
                ? `（暗线）${room.secret_thread.question || "暗线相关事件"}`
                : room.question?.question || `${masterLabel} 需要你做一个决定`}
            </div>
            {promptOptions.length > 0 && (
              <div className="prompt-options">
                {promptOptions.map((option, index) => (
                  <button
                    key={option}
                    type="button"
                    className="ghost-btn tiny"
                    disabled={answering}
                    onClick={() =>
                      void answerActivePrompt(option.replace(/^建议：/, ""), {
                        inputType: "option",
                        selectedIndex: index,
                      })
                    }
                  >
                    {option}
                  </button>
                ))}
              </div>
            )}
            <form
              className="chat-form"
              onSubmit={(event) => {
                event.preventDefault();
                void answerActivePrompt(answerText);
              }}
            >
              <input
                value={answerText}
                onChange={(event) => setAnswerText(event.target.value)}
                placeholder={
                  room.secret_thread
                    ? "或者直接输入你的决定（暗线私聊）…"
                    : "或者直接输入你的决定…"
                }
              />
              <button
                className="primary-btn small"
                type="submit"
                disabled={answering || !answerText.trim()}
              >
                提交
              </button>
            </form>
          </section>
        )}

        {tab === "action" && !ended && !isGmHost && pendingChains.length > 0 && (
          <section className="prompt-banner branch-banner">
            <div className="prompt-title">新故事链路异步生成中</div>
            <div className="muted branch-meta">
              {pendingChains
                .map((item) => item.summary || "新的方向")
                .join("、")}
              。生成期间可继续当前行动，完成后通过事件接入。
            </div>
          </section>
        )}

        {tab === "action" && !ended && !isGmHost && activeBranch && (
          <section className="prompt-banner branch-banner">
            <div className="prompt-title">
              {isNewDirection
                ? "新走向进行中（同一故事世界，不必回到原主线）"
                : "临时分支进行中（结束后返回原主线）"}
            </div>
            <div className="muted branch-meta">
              {(activeBranch.node_titles || []).join(" → ") || "生成中"} · 已行动{" "}
              {activeBranch.turns || 0} 回合 · 剩余{" "}
              {activeBranch.turns_remaining ?? "?"} 回合
              {isNewDirection
                ? ` · 续写 ${activeBranch.continuations || 0} 次 · 原主线归档 ${
                    activeBranch.archived_count || 0
                  } 节点`
                : ""}
            </div>
            {isNewDirection &&
              (activeBranch.branch_facts || []).length > 0 && (
                <ul className="branch-facts">
                  {(activeBranch.branch_facts || []).map((fact) => (
                    <li key={fact.id || fact.text}>
                      【{fact.kind || "clue"}】{fact.title || ""}：{fact.text || ""}
                    </li>
                  ))}
                </ul>
              )}
            {isNewDirection && (
              <div className="prompt-options">
                <button
                  type="button"
                  className="ghost-btn tiny"
                  disabled={sending}
                  title="由动态分支 Agent 生成本次新走向的结局并结束本局"
                  onClick={() => void confirmEndFork()}
                >
                  收束为新结局
                </button>
                <button
                  type="button"
                  className="ghost-btn tiny"
                  disabled={sending || !activeBranch.can_rollback}
                  title={
                    activeBranch.rollback_blocked_reason ||
                    "恢复原主线方向（仅未产生不可逆结果前可用）"
                  }
                  onClick={() => void confirmRollbackFork()}
                >
                  回滚原主线
                </button>
              </div>
            )}
          </section>
        )}

        {tab === "action" && !ended && !isGmHost && !activeBranch && (
          <section className="prompt-banner branch-banner">
            {!forkConfirmOpen ? (
              <div className="prompt-options">
                <button
                  type="button"
                  className="ghost-btn tiny"
                  disabled={sending || !storyChainAllowed}
                  title={
                    storyChainAllowed
                      ? "在同一故事世界与状态下开启新的主线方向；原主线未走完节点归档"
                      : effectiveStoryChainDisabledReason
                  }
                  onClick={() => {
                    if (!storyChainAllowed) return;
                    setForkDirection(text);
                    setForkConfirmOpen(true);
                  }}
                >
                  开启新走向
                </button>
                <span className="muted">
                  新走向沿用当前故事世界与状态，不必回到原主线
                </span>
              </div>
            ) : (
              <div className="fork-confirm">
                <div className="prompt-title">
                  开启新走向：离开当前主线方向，原主线未走完的节点将归档
                </div>
                <textarea
                  className="fork-direction-input"
                  value={forkDirection}
                  onChange={(event) => setForkDirection(event.target.value)}
                  placeholder="描述你想开启的新方向，例如：不再追查灯塔主线，转而深入港口走私线…"
                  rows={2}
                  disabled={sending}
                />
                <div className="prompt-options">
                  <button
                    type="button"
                    className="primary-btn small"
                    disabled={sending || !forkDirection.trim()}
                    onClick={() => void confirmForkBranch()}
                  >
                    确认开启新走向
                  </button>
                  <button
                    type="button"
                    className="ghost-btn tiny"
                    disabled={sending}
                    onClick={() => setForkConfirmOpen(false)}
                  >
                    取消
                  </button>
                </div>
              </div>
            )}
          </section>
        )}

        {tab === "action" && endingChoices.length > 0 && !ended && !isGmHost && (
          <section className="prompt-banner ending-banner">
            <div className="prompt-title">
              终局抉择（明确选择后才会收束结局）
            </div>
            <div className="prompt-options">
              {endingChoices.map((option) => (
                <button
                  key={option.choice}
                  type="button"
                  className="ghost-btn tiny"
                  disabled={!option.available || sending}
                  title={
                    option.available
                      ? "选择这条结局路线"
                      : option.reason || "尚未掌握足够线索"
                  }
                  onClick={() =>
                    void submitAction(
                      String(option.label || option.choice),
                      option.choice
                    )
                  }
                >
                  {option.label || option.choice}
                  {option.available ? "" : "（未满足条件）"}
                </button>
              ))}
              <button
                type="button"
                className="ghost-btn tiny"
                disabled={sending}
                onClick={() =>
                  void submitAction(
                    "我不再另行指定终局路线，按当前局势收束。",
                    "__auto__"
                  )
                }
              >
                按当前局势默认收束
              </button>
            </div>
          </section>
        )}

        {tab === "action" &&
          actionOptionEntries.length > 0 &&
          !activePrompt &&
          !ended &&
          !isGmHost && (
            <div className="suggestion-row">
              <span className="muted">可以试试</span>
              {actionOptionEntries.slice(0, 3).map((option) => (
                <button
                  key={`${option.index}-${option.label}`}
                  type="button"
                  className="ghost-btn tiny"
                  disabled={sending}
                  title="点击直接执行，也可在输入框自由输入"
                  onClick={() =>
                    void submitAction(option.label, null, {
                      inputType: "option",
                      selectedOption: option.label,
                      selectedIndex: option.index,
                    })
                  }
                >
                  {option.label}
                </button>
              ))}
              {actionEntities.slice(0, 3).map((entity) => (
                <button
                  key={`${entity.kind}-${entity.id}-${entity.label}`}
                  type="button"
                  className="ghost-btn tiny"
                  disabled={sending}
                  title={entity.action}
                  onClick={() =>
                    void submitAction(String(entity.action), null, {
                      inputType: "quick_action",
                      selectedOption: String(entity.label),
                    })
                  }
                >
                  {entity.label}
                </button>
              ))}
            </div>
          )}

        {tab === "action" ? (
          isGmHost ? (
            <p className="notice">
              房主主持人（人类 {masterLabel}）不通过行动输入框推进；请使用 GM
              辅助/审批面板或旧前端对局界面。
            </p>
          ) : ended ? (
            <div className="panel ended-panel">
              <h2>本局已结束</h2>
              <p>{room.ending || "故事已经收束。"}</p>
              {!feedbackSent ? (
                <div className="postgame-feedback">
                  <h3>赛后评价</h3>
                  {(
                    [
                      ["overall", "整体体验"],
                      ["coherence", "故事连贯"],
                      ["pacing", "节奏"],
                      ["agency", "玩家能动性"],
                      ["fairness", "规则公平"],
                    ] as Array<[string, string]>
                  ).map(([dimension, label]) => (
                    <div className="feedback-row" key={dimension}>
                      <span>{label}</span>
                      <div className="feedback-scores">
                        {[1, 2, 3, 4, 5].map((score) => (
                          <button
                            type="button"
                            key={score}
                            className={`mini-pill ${
                              feedbackScores[dimension] === score ? "ok" : ""
                            }`}
                            onClick={() =>
                              setFeedbackScores((prev) => ({
                                ...prev,
                                [dimension]: score,
                              }))
                            }
                          >
                            {score}
                          </button>
                        ))}
                      </div>
                    </div>
                  ))}
                  <input
                    value={feedbackComment}
                    onChange={(event) => setFeedbackComment(event.target.value)}
                    placeholder="一句话建议（可选）"
                  />
                  <button
                    className="primary-btn small"
                    type="button"
                    disabled={!feedbackScores.overall}
                    onClick={() => void submitPostGameFeedback()}
                  >
                    提交评价
                  </button>
                </div>
              ) : (
                <p className="muted">已记录评价，谢谢反馈。</p>
              )}
            </div>
          ) : (
            <form className="composer-box" onSubmit={submitComposer}>
              <textarea
                value={text}
                onChange={(event) => {
                  setText(event.target.value);
                  setEditCount((count) => count + 1);
                }}
                placeholder={
                  activePrompt
                    ? `请先处理上方${masterLabel}的问题…`
                    : `描述你的行动，或向 NPC 提问…`
                }
                rows={2}
                disabled={sending || Boolean(activePrompt)}
                onKeyDown={(event) => {
                  if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) {
                    event.preventDefault();
                    void submitAction(text);
                  }
                }}
              />
              <button
                className="primary-btn"
                type="submit"
                disabled={sending || !text.trim() || Boolean(activePrompt)}
              >
                {sending ? "生成中…" : "发送"}
              </button>
            </form>
          )
        ) : (
          <form className="composer-box" onSubmit={submitDiscussion}>
            <select
              className="discussion-target-select"
              value={discussionTarget}
              onChange={(event) => setDiscussionTarget(event.target.value)}
              disabled={sending}
              title="对谁说"
            >
              <option value="all">全体</option>
              {!room.dm_mode && <option value="kp">{masterLabel}（AI）</option>}
              {(room.members || [])
                .filter((member) => member.is_ai)
                .map((member) => (
                  <option key={member.member_id} value={`ai:${member.member_id}`}>
                    {member.display_name || "AI 同伴"}
                  </option>
                ))}
            </select>
            <textarea
              value={discussionText}
              onChange={(event) => setDiscussionText(event.target.value)}
              placeholder={
                discussionTarget === "kp"
                  ? `向 ${masterLabel}（AI）询问当前公开进度或规则，所有玩家可见…`
                  : "和同伴讨论，不会触发行动叙事…"
              }
              rows={2}
              disabled={sending}
            />
            <button
              className="ghost-btn"
              type="submit"
              disabled={sending || !discussionText.trim()}
            >
              发送讨论
            </button>
          </form>
        )}
      </div>

      <aside className="game-side-column">
        <MapPanel
          room={room}
          roomId={roomId}
          profileId={profileId}
          onRoomUpdate={onRoomUpdate}
        />
        <CharacterPanel room={room} />
        {isGmHost && (
          <GmAssistPanel
            roomId={roomId}
            profileId={profileId}
            onRoomUpdate={onRoomUpdate}
            refreshKey={room.last_seq}
          />
        )}
        {isRoomHost && (
          <section className="panel side-card">
            <h3>房间设置</h3>
            <label className="check">
              <input
                type="checkbox"
                checked={storyChainAllowed}
                disabled={savingSettings || ended || !storyChainCanEnable}
                title={
                  storyChainCanEnable
                    ? ""
                    : effectiveStoryChainDisabledReason
                }
                onChange={(event) =>
                  void toggleStoryChainSetting(event.target.checked)
                }
              />
              开启持久新故事链路 / 新结局
            </label>
            <p className="muted">
              {storyChainCanEnable
                ? "生成式调查默认开启；饰演模式策略关闭（仅保留临时发散与既有结局）；预设默认关闭。"
                : effectiveStoryChainDisabledReason}
            </p>
            <label className="check">
              <input
                type="checkbox"
                checked={temporaryBranchEnabled}
                disabled={savingSettings || ended || !temporaryBranchAllowed}
                onChange={(event) =>
                  void toggleTemporaryBranchSetting(event.target.checked)
                }
              />
              允许临时发散分支
            </label>
            <p className="muted">
              临时分支不改正史与角色钩子，返回原主线与既有结局。
            </p>
          </section>
        )}
        <ItemsPanel
          roomId={roomId}
          profileId={profileId}
          canAct={!isGmHost && room.status === "playing" && !ended}
          refreshKey={room.last_seq}
        />
        <NotebookPanel
          entries={notebook.entries}
          onAdd={notebook.add}
          onRemove={notebook.remove}
          onClear={notebook.clear}
        />
        <section className="panel side-card">
          <h3>当前成员</h3>
          <div className="member-list compact waiting-role-layers">
            {(room.members || []).filter((member) => member.role === "gm" || member.is_gm).map((member) => (
              <div className="member-row compact gm-host-row" key={member.member_id}>
                <div className="avatar-dot small">
                  {(member.display_name || masterLabel || "?").slice(0, 1)}
                </div>
                <div className="member-main">
                  <strong>{member.display_name || masterLabel}</strong>
                  <span className="muted">主持人 · {masterLabel}（独立角色）</span>
                </div>
              </div>
            ))}
            {(room.members || []).filter((member) => member.role !== "gm" && !member.is_gm).map((member) => (
              <div className="member-row compact" key={member.member_id}>
                <div className="avatar-dot small">
                  {(member.character_name || member.display_name || "?").slice(0, 1)}
                </div>
                <div className="member-main">
                  <strong>{member.character_name || member.display_name}</strong>
                  <span className="muted">
                    {member.role === "host"
                      ? "房主"
                      : member.is_ai
                      ? "AI 玩家"
                      : "玩家"}
                  </span>
                </div>
              </div>
            ))}
          </div>
        </section>
        <section className="panel side-card">
          <h3>桌面信息</h3>
          <div className="side-info">
            <span>规则：{room.ruleset?.name || room.ruleset?.id}</span>
            <span>时钟：{room.clock_min ?? 0} 分钟</span>
            <span>目标：{room.target_min ?? "-"} 分钟</span>
            <span>
              真实游玩：{Math.floor((room.elapsed_sec ?? 0) / 60)} 分{" "}
              {(room.elapsed_sec ?? 0) % 60} 秒
            </span>
            {activeProfile && <span>当前档案：{activeProfile.display_name}</span>}
          </div>
        </section>
      </aside>
      {diceEvent && (
        <div className="dice-overlay-react" role="status">
          <div
            className={`dice-card ${diceEvent.outcome.replace("_", "-")}`}
            key={diceEvent.id}
          >
            <span className="dice-label">
              {room.ruleset?.id === "dnd5e_srd" ? "D20" : "D100"}
              {diceEvent.outcomeLabel ? ` · ${diceEvent.outcomeLabel}` : ""}
            </span>
            <strong>{diceEvent.value}</strong>
            <p>{diceEvent.text}</p>
          </div>
        </div>
      )}
    </div>
  );
}
