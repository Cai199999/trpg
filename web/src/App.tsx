import { useEffect } from "react";
import { Navigate, Route, Routes } from "react-router-dom";
import { onUnauthorized } from "./api/http";
import { useAppStore } from "./stores/appStore";
import AuthPage from "./pages/AuthPage";
import ModePage from "./pages/ModePage";
import LobbyPage from "./pages/LobbyPage";
import RoomPage from "./pages/RoomPage";

function BootScreen() {
  return (
    <div className="boot-screen">
      <div className="orbit-mark" aria-hidden="true" />
      <p>正在连接 TRPG Agent…</p>
    </div>
  );
}

export default function App() {
  const { token, bootstrapped, bootstrap, logout, activeProfile } = useAppStore();

  useEffect(() => {
    onUnauthorized(() => logout());
    void bootstrap();
    return () => onUnauthorized(null);
  }, [bootstrap, logout]);

  if (!bootstrapped) return <BootScreen />;

  return (
    <Routes>
      <Route
        path="/"
        element={!token ? <AuthPage /> : <ModePage />}
      />
      <Route
        path="/lobby"
        element={
          !token ? (
            <Navigate to="/" replace />
          ) : !activeProfile ? (
            <Navigate to="/" replace />
          ) : (
            <LobbyPage />
          )
        }
      />
      <Route
        path="/rooms/:roomId"
        element={
          !token ? (
            <Navigate to="/" replace />
          ) : !activeProfile ? (
            <Navigate to="/" replace />
          ) : (
            <RoomPage />
          )
        }
      />
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}
