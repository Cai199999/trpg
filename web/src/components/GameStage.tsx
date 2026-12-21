import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import {
  answerQuestion,
  replySecretThread,
  sendAction,
  sendActionStream,
  sendDiscussion,
  swipeLastNarration,
} from "../api/game";
import type { RoomMessage, RoomView } from "../api/types";
import { useAppStore } from "../stores/appStore";
import { useRoomSocket } from "../hooks/useRoomSocket";
import { fetchRoom } from "../api/lobby";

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
}: {
  message: RoomMessage;
  isLastNarration: boolean;
  canSwipe: boolean;
  onSwipe: () => void;
  swiping: boolean;
}) {
  const progress = message.payload?.progress;
  const ending = message.payload?.ending;
  return (
    <article className={`game-message kind-${message.kind}`}>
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
  const [sending, setSending] = useState(false);
  const [streamingText, setStreamingText] = useState("");
  const [error, setError] = useState("");
  const [answerText, setAnswerText] = useState("");
  const [answering, setAnswering] = useState(false);
  const [swiping, setSwiping] = useState(false);
  const [startedAt] = useState(() => Date.now());
  const [editCount, setEditCount] = useState(0);
  const messagesRef = useRef<HTMLDivElement | null>(null);

  const currentMember = (room.members || []).find(
    (item) => item.member_id === room.current_member_id
  );
  const isGmHost = Boolean(room.dm_mode && currentMember?.role === "gm");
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
  const actionOptions = Array.isArray(
    (room.state?.action_options as { options?: string[] } | undefined)?.options
  )
    ? ((room.state?.action_options as { options?: string[] }).options || [])
    : [];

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

  const submitAction = async (actionText: string, choice: string | null = null) => {
    const content = actionText.trim();
    if (!content || sending || isGmHost) return;
    setSending(true);
    setError("");
    setStreamingText("");
    const payload = {
      text: content,
      input_type: "free_text" as const,
      client_elapsed_ms: Math.max(0, Date.now() - startedAt),
      edit_count: editCount,
      visibility: "table" as const,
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

  const submitDiscussion = async (event: FormEvent) => {
    event.preventDefault();
    const content = discussionText.trim();
    if (!content || sending) return;
    setSending(true);
    setError("");
    try {
      const view = await sendDiscussion(roomId, profileId, content);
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
          actionOptions.length > 0 &&
          !activePrompt &&
          !ended &&
          !isGmHost && (
            <div className="suggestion-row">
              <span className="muted">可以试试</span>
              {actionOptions.slice(0, 3).map((option) => (
                <button
                  key={option}
                  type="button"
                  className="ghost-btn tiny"
                  onClick={() => setText(option)}
                >
                  {option}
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
            <textarea
              value={discussionText}
              onChange={(event) => setDiscussionText(event.target.value)}
              placeholder="和同伴讨论，不会触发行动叙事…"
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
        <section className="panel side-card">
          <h3>当前成员</h3>
          <div className="member-list compact">
            {(room.members || []).map((member) => (
              <div className="member-row compact" key={member.member_id}>
                <div className="avatar-dot small">
                  {(member.character_name || member.display_name || "?").slice(0, 1)}
                </div>
                <div className="member-main">
                  <strong>{member.character_name || member.display_name}</strong>
                  <span className="muted">
                    {member.role === "gm"
                      ? masterLabel
                      : member.role === "host"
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
    </div>
  );
}
