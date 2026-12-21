import { useCallback, useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { setApiMode } from "../api/http";
import { fetchRoom } from "../api/lobby";
import type { RoomView } from "../api/types";
import { useAppStore } from "../stores/appStore";

export default function RoomPage() {
  const { roomId } = useParams();
  const navigate = useNavigate();
  const { activeProfile } = useAppStore();
  const [room, setRoom] = useState<RoomView | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    if (!activeProfile || !roomId) return;
    setApiMode(activeProfile.slot);
    setLoading(true);
    setError("");
    try {
      const view = await fetchRoom(Number(roomId), activeProfile.id);
      setRoom(view);
    } catch (err) {
      setError(err instanceof Error ? err.message : "房间加载失败");
    } finally {
      setLoading(false);
    }
  }, [activeProfile, roomId]);

  useEffect(() => {
    void load();
  }, [load]);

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
        {loading ? (
          <p className="empty-hint">正在进入房间…</p>
        ) : error ? (
          <div className="panel">
            <p className="form-error">{error}</p>
            <button className="ghost-btn" type="button" onClick={() => void load()}>
              重试
            </button>
          </div>
        ) : room ? (
          <>
            <section className="room-banner">
              <div>
                <span className="eyebrow">ROOM #{room.session_id}</span>
                <h1>{room.title}</h1>
                <div className="room-meta">
                  <span className={`status-dot ${room.status}`}>
                    {room.status === "playing" ? "进行中" : room.status === "lobby" ? "等待中" : room.status}
                  </span>
                  <span>{room.dm_mode ? "房主主持人 + AI 辅助" : "AI 主持人"}</span>
                  <span>目标 {room.target_min ?? "-"} 分钟</span>
                </div>
              </div>
              <button className="ghost-btn" type="button" onClick={() => void load()}>
                刷新状态
              </button>
            </section>

            <section className="panel">
              <div className="panel-head">
                <div>
                  <h2>房间成员</h2>
                  <span className="muted">{(room.members || []).length} 位成员</span>
                </div>
              </div>
              <div className="member-list">
                {(room.members || []).map((member) => (
                  <div className="member-row" key={member.member_id}>
                    <div className="avatar-dot">
                      {(member.display_name || "?").slice(0, 1)}
                    </div>
                    <div>
                      <strong>{member.display_name || "玩家"}</strong>
                      <span className="muted">
                        {member.role === "gm"
                          ? "主持人"
                          : member.role === "host"
                          ? "房主"
                          : member.is_ai
                          ? "AI 玩家"
                          : "玩家"}
                      </span>
                    </div>
                    <span className={`mini-pill ${member.ready ? "ok" : ""}`}>
                      {member.ready ? "已准备" : "未准备"}
                    </span>
                  </div>
                ))}
              </div>
            </section>

            <section className="panel placeholder-panel">
              <span className="eyebrow">PHASE 1 → PHASE 2</span>
              <h2>React 对局界面迁移中</h2>
              <p>
                当前独立 React 层已完成认证、模式选择、大厅与创建房间闭环；
                对局消息流、WebSocket 事件同步、行动与 SSE 流式叙事将在下一阶段接入。
                现有原生前端在切换前仍保持可用，可随时回退。
              </p>
            </section>
          </>
        ) : null}
      </main>
    </div>
  );
}
