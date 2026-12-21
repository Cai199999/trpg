import { useCallback, useEffect, useState, type FormEvent } from "react";
import {
  approveGmApproval,
  fetchGmApprovals,
  rejectGmApproval,
  sendGmAssist,
  sendGmNarration,
  type GmApproval,
} from "../api/extras";
import type { RoomView } from "../api/types";

export default function GmAssistPanel({
  roomId,
  profileId,
  onRoomUpdate,
  refreshKey,
}: {
  roomId: number;
  profileId: number;
  onRoomUpdate: (view: RoomView) => void;
  refreshKey?: number;
}) {
  const [messages, setMessages] = useState<
    Array<{ role: string; content: string; eventSeq?: number }>
  >([
    {
      role: "assistant",
      content: "我可以帮你梳理当前节点、后续节点、NPC 动机与暗线；你写入的旁白可发送到桌面。",
    },
  ]);
  const [input, setInput] = useState("");
  const [narration, setNarration] = useState("");
  const [approvals, setApprovals] = useState<GmApproval[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const loadApprovals = useCallback(async () => {
    try {
      setApprovals(await fetchGmApprovals(roomId, profileId));
    } catch {
      setApprovals([]);
    }
  }, [roomId, profileId]);

  useEffect(() => {
    void loadApprovals();
  }, [loadApprovals, refreshKey]);

  const ask = async (event: FormEvent) => {
    event.preventDefault();
    const content = input.trim();
    if (!content || busy) return;
    const next = [...messages, { role: "user", content }];
    setMessages(next);
    setInput("");
    setBusy(true);
    setError("");
    try {
      const data = await sendGmAssist(
        roomId,
        profileId,
        next.map(({ role, content }) => ({ role, content }))
      );
      setMessages([
        ...next,
        { role: "assistant", content: data.reply, eventSeq: data.event_seq },
      ]);
    } catch (err) {
      setError(err instanceof Error ? err.message : "AI 辅助失败");
    } finally {
      setBusy(false);
    }
  };

  const sendToTable = async (text: string, assistSeq?: number) => {
    if (!text.trim() || busy) return;
    setBusy(true);
    setError("");
    try {
      const view = await sendGmNarration(roomId, profileId, text, assistSeq);
      onRoomUpdate(view);
    } catch (err) {
      setError(err instanceof Error ? err.message : "发送旁白失败");
    } finally {
      setBusy(false);
    }
  };

  const decide = async (approvalId: string, approve: boolean) => {
    setBusy(true);
    setError("");
    try {
      const view = approve
        ? await approveGmApproval(roomId, approvalId, profileId)
        : await rejectGmApproval(roomId, approvalId, profileId);
      onRoomUpdate(view);
      await loadApprovals();
    } catch (err) {
      setError(err instanceof Error ? err.message : "审批失败");
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="panel side-card gm-panel">
      <div className="side-card-head">
        <h3>GM 辅助（真人主持人）</h3>
        <button
          className="ghost-btn tiny"
          type="button"
          onClick={() => void loadApprovals()}
        >
          刷新审批
        </button>
      </div>
      {error && <p className="side-status error">{error}</p>}

      {approvals.length > 0 && (
        <div className="approval-queue">
          <h4>待审批行动</h4>
          {approvals.map((approval) => (
            <div className="approval-card" key={approval.id}>
              <p>{approval.text || "（无文本）"}</p>
              <div className="approval-actions">
                <button
                  className="primary-btn tiny"
                  type="button"
                  disabled={busy}
                  onClick={() => void decide(approval.id, true)}
                >
                  采纳
                </button>
                <button
                  className="ghost-btn tiny"
                  type="button"
                  disabled={busy}
                  onClick={() => void decide(approval.id, false)}
                >
                  驳回
                </button>
              </div>
            </div>
          ))}
        </div>
      )}

      <div className="chat-box gm-assist-box">
        {messages.slice(-8).map((message, index) => (
          <div className={`chat-line ${message.role}`} key={index}>
            <span className="chat-role">
              {message.role === "user" ? "你" : "AI 辅助"}
            </span>
            <div className="gm-assist-content">
              <span>{message.content}</span>
              {message.role === "assistant" && message.eventSeq && (
                <button
                  className="ghost-btn tiny"
                  type="button"
                  onClick={() =>
                    void sendToTable(message.content, message.eventSeq)
                  }
                >
                  发送此条到桌面
                </button>
              )}
            </div>
          </div>
        ))}
        {busy && <p className="muted">处理中…</p>}
      </div>

      <form className="chat-form" onSubmit={ask}>
        <input
          value={input}
          onChange={(event) => setInput(event.target.value)}
          placeholder="问 AI 辅助：下一步怎么推进？"
          disabled={busy}
        />
        <button className="primary-btn small" type="submit" disabled={busy || !input.trim()}>
          询问
        </button>
      </form>

      <div className="gm-narration-box">
        <textarea
          value={narration}
          onChange={(event) => setNarration(event.target.value)}
          rows={2}
          placeholder={`以主持人身份向桌面发送旁白…`}
        />
        <button
          className="ghost-btn small"
          type="button"
          disabled={busy || !narration.trim()}
          onClick={() => {
            const text = narration.trim();
            setNarration("");
            void sendToTable(text);
          }}
        >
          发送旁白
        </button>
      </div>
    </section>
  );
}
