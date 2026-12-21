import { useState, type FormEvent } from "react";
import type { NotebookEntry } from "../hooks/useNotebook";

export default function NotebookPanel({
  entries,
  onAdd,
  onRemove,
  onClear,
}: {
  entries: NotebookEntry[];
  onAdd: (text: string, source?: string) => void;
  onRemove: (id: string) => void;
  onClear: () => void;
}) {
  const [text, setText] = useState("");
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (!text.trim()) return;
    onAdd(text.trim(), "手写");
    setText("");
  };
  return (
    <section className="panel side-card">
      <div className="side-card-head">
        <h3>笔记本</h3>
        {entries.length > 0 && (
          <button className="ghost-btn tiny" type="button" onClick={onClear}>
            清空
          </button>
        )}
      </div>
      <form className="chat-form" onSubmit={submit}>
        <input
          value={text}
          onChange={(event) => setText(event.target.value)}
          placeholder="记录线索或想法…"
        />
        <button className="primary-btn small" type="submit" disabled={!text.trim()}>
          记
        </button>
      </form>
      <div className="notebook-list">
        {entries.length === 0 ? (
          <p className="muted">还没有笔记；可点击消息里的“记入笔记”。</p>
        ) : (
          entries.map((entry) => (
            <div className="note-card" key={entry.id}>
              <span>{entry.text}</span>
              <button
                className="ghost-btn tiny"
                type="button"
                onClick={() => onRemove(entry.id)}
              >
                ×
              </button>
            </div>
          ))
        )}
      </div>
    </section>
  );
}
