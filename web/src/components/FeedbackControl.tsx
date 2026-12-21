import { useState } from "react";
import {
  fetchFeedbackReasons,
  submitAgentMessageFeedback,
  type FeedbackReason,
} from "../api/extras";

export default function FeedbackControl({
  roomId,
  profileId,
  agentType,
  messageId,
}: {
  roomId: number;
  profileId: number;
  agentType: string;
  messageId: number;
}) {
  const [open, setOpen] = useState<"up" | "down" | null>(null);
  const [reasons, setReasons] = useState<FeedbackReason[]>([]);
  const [selected, setSelected] = useState<string[]>([]);
  const [note, setNote] = useState("");
  const [sent, setSent] = useState<"" | "up" | "down">("");
  const [busy, setBusy] = useState(false);

  const openPanel = async (rating: "up" | "down") => {
    if (open === rating) {
      setOpen(null);
      return;
    }
    setOpen(rating);
    setSelected([]);
    try {
      setReasons(await fetchFeedbackReasons(rating));
    } catch {
      setReasons([]);
    }
  };

  const submit = async () => {
    if (!open || busy) return;
    setBusy(true);
    try {
      await submitAgentMessageFeedback(
        roomId,
        profileId,
        agentType,
        String(messageId),
        open,
        selected,
        note.trim()
      );
      setSent(open);
      setOpen(null);
      setNote("");
    } catch {
      /* ignore, 下一次点击可重试 */
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="feedback-control">
      <button
        type="button"
        className={`feedback-btn ${sent === "up" ? "active" : ""}`}
        title="有帮助"
        onClick={() => void openPanel("up")}
      >
        👍
      </button>
      <button
        type="button"
        className={`feedback-btn ${sent === "down" ? "active" : ""}`}
        title="需要改进"
        onClick={() => void openPanel("down")}
      >
        👎
      </button>
      {open && (
        <div className="feedback-popover">
          <div className="feedback-tags">
            {reasons.map((reason) => {
              const active = selected.includes(reason.code);
              return (
                <button
                  type="button"
                  key={reason.code}
                  className={`mini-pill ${active ? "ok" : ""}`}
                  onClick={() =>
                    setSelected((prev) =>
                      active
                        ? prev.filter((code) => code !== reason.code)
                        : [...prev, reason.code]
                    )
                  }
                >
                  {reason.label}
                </button>
              );
            })}
          </div>
          <input
            value={note}
            onChange={(event) => setNote(event.target.value)}
            placeholder="一句话备注（可选）"
            maxLength={200}
          />
          <div className="feedback-actions">
            <button
              className="primary-btn tiny"
              type="button"
              disabled={busy}
              onClick={() => void submit()}
            >
              提交反馈
            </button>
            <button
              className="ghost-btn tiny"
              type="button"
              onClick={() => setOpen(null)}
            >
              取消
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
