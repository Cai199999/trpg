import { useState, type FormEvent } from "react";
import { useAppStore } from "../stores/appStore";

type AuthMode = "login" | "register";

export default function AuthPage() {
  const { loginWithPassword, registerAccount, loginDemo, loading, error, clearError } =
    useAppStore();
  const [mode, setMode] = useState<AuthMode>("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [displayName, setDisplayName] = useState("");

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    clearError();
    try {
      if (mode === "login") {
        await loginWithPassword(email.trim(), password);
      } else {
        await registerAccount(email.trim(), password, displayName.trim());
      }
    } catch {
      /* store 已记录错误 */
    }
  };

  const demo = async () => {
    clearError();
    try {
      await loginDemo();
    } catch {
      /* store 已记录错误 */
    }
  };

  return (
    <div className="auth-shell">
      <section className="auth-hero">
        <div className="brand-chip">TRPG AGENT · REACT LAYER</div>
        <h1>
          让每一次冒险
          <br />
          <span>都有迹可循。</span>
        </h1>
        <p className="hero-copy">
          一个账号，三条独立档案：CoC 的调查与理智、DnD 的探索与战斗、
          自定义 d100 的角色驱动故事。新版客户端使用 React + Vite 独立构建，
          与现有平台共用同一套 API、房间与账号。
        </p>
        <div className="hero-stats">
          <div>
            <strong>3</strong>
            <span>独立规则模式</span>
          </div>
          <div>
            <strong>WS + SSE</strong>
            <span>实时事件与流式叙事</span>
          </div>
          <div>
            <strong>无缝切换</strong>
            <span>旧前端可随时回退</span>
          </div>
        </div>
        <div className="hero-orbit" aria-hidden="true">
          <div className="orbit-ring ring-a" />
          <div className="orbit-ring ring-b" />
          <div className="orbit-core">d100</div>
        </div>
      </section>

      <section className="auth-card">
        <div className="auth-tabs" role="tablist">
          <button
            type="button"
            className={mode === "login" ? "active" : ""}
            onClick={() => {
              setMode("login");
              clearError();
            }}
          >
            登录
          </button>
          <button
            type="button"
            className={mode === "register" ? "active" : ""}
            onClick={() => {
              setMode("register");
              clearError();
            }}
          >
            注册
          </button>
        </div>

        <form className="auth-form" onSubmit={submit}>
          <label>
            邮箱
            <input
              type="email"
              value={email}
              onChange={(event) => setEmail(event.target.value)}
              placeholder="you@example.com"
              autoComplete="email"
              required
            />
          </label>
          <label>
            密码
            <input
              type="password"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              placeholder="至少 8 位"
              autoComplete={mode === "login" ? "current-password" : "new-password"}
              required
            />
          </label>
          {mode === "register" && (
            <label>
              显示名（可选）
              <input
                value={displayName}
                onChange={(event) => setDisplayName(event.target.value)}
                placeholder="你希望在桌面上的称呼"
                autoComplete="nickname"
              />
            </label>
          )}
          {error && <p className="form-error">{error}</p>}
          <button className="primary-btn" type="submit" disabled={loading}>
            {loading ? "处理中…" : mode === "login" ? "进入平台" : "创建账号"}
          </button>
        </form>

        <div className="divider">
          <span>或</span>
        </div>

        <button className="ghost-btn wide" type="button" onClick={demo} disabled={loading}>
          使用 Demo 账号体验
        </button>
        <p className="auth-footnote">
          登录态与旧前端共用 <code>trpg.auth.token</code>，切换前端无需重新登录。
        </p>
      </section>
    </div>
  );
}
