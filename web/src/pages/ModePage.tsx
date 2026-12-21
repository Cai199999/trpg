import { useEffect } from "react";
import { useNavigate } from "react-router-dom";
import { useAppStore } from "../stores/appStore";
import type { ModeSummary } from "../api/types";

const MODE_META: Record<
  string,
  { title: string; subtitle: string; image: string; accent: string }
> = {
  coc: {
    title: "CoC",
    subtitle: "宇宙恐怖调查：秘密、线索、理智压力与不可名状之物。",
    image: "/static/images/coc.svg",
    accent: "amber",
  },
  dnd: {
    title: "DnD",
    subtitle: "英雄奇幻冒险：探索、战斗、魔法与英雄选择。",
    image: "/static/images/dnd.svg",
    accent: "blue",
  },
  custom: {
    title: "自定义",
    subtitle: "自研 d100：标签、角色背景与已发生事实共同推动故事。",
    image: "/static/images/custom.svg",
    accent: "green",
  },
};

export default function ModePage() {
  const navigate = useNavigate();
  const {
    user,
    modeSummaries,
    refreshModes,
    chooseMode,
    loading,
    error,
    logout,
    clearError,
  } = useAppStore();

  useEffect(() => {
    void refreshModes();
  }, [refreshModes]);

  const enter = async (summary: ModeSummary) => {
    clearError();
    try {
      await chooseMode(summary);
      navigate("/lobby");
    } catch {
      /* store 已记录错误 */
    }
  };

  return (
    <div className="page-shell">
      <header className="topbar">
        <div className="brand">
          <span className="brand-dot" />
          TRPG Agent
        </div>
        <div className="topbar-actions">
          <span className="user-pill">
            {user?.display_name || user?.public_id || "玩家"}
          </span>
          <button className="ghost-btn small" type="button" onClick={logout}>
            退出
          </button>
        </div>
      </header>

      <main className="mode-content">
        <div className="section-heading">
          <span className="eyebrow">SELECT MODE</span>
          <h1>今天想玩什么？</h1>
          <p>选择一条独立档案进入对应大厅，角色、房间与进度互不干扰。</p>
        </div>

        {error && <p className="form-error centered">{error}</p>}

        <div className="mode-grid">
          {modeSummaries.map((summary) => {
            const meta = MODE_META[summary.mode] || {
              title: summary.mode,
              subtitle: "进入这条档案。",
              image: "/static/images/custom.svg",
              accent: "green",
            };
            const available = summary.available !== false && summary.profile;
            return (
              <button
                key={summary.mode}
                type="button"
                className={`mode-card accent-${meta.accent}`}
                disabled={!available || loading}
                onClick={() => void enter(summary)}
              >
                <div className="mode-visual">
                  <img src={meta.image} alt={meta.title} loading="lazy" />
                </div>
                <div className="mode-body">
                  <div className="mode-title-row">
                    <h2>{meta.title}</h2>
                    <span className="arrow">→</span>
                  </div>
                  <p>{meta.subtitle}</p>
                  <div className="mode-meta">
                    <span>角色 {summary.character_count ?? 0}</span>
                    <span>
                      {summary.last_adventure?.title
                        ? `最近：${summary.last_adventure.title}`
                        : "最近：暂无冒险"}
                    </span>
                  </div>
                </div>
              </button>
            );
          })}
        </div>

        {!modeSummaries.length && !loading && (
          <p className="empty-hint">暂无可用模式服务。</p>
        )}
      </main>
    </div>
  );
}
