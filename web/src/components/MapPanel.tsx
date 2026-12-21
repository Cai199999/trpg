import { useCallback, useEffect, useMemo, useState } from "react";
import {
  fetchSplitScenes,
  fetchZoneDetail,
  joinSplitScene,
  rejoinParty,
} from "../api/extras";
import type { MapZoneView, RoomView, SplitSceneView } from "../api/types";

export default function MapPanel({
  room,
  roomId,
  profileId,
  onRoomUpdate,
}: {
  room: RoomView;
  roomId: number;
  profileId: number;
  onRoomUpdate: (view: RoomView) => void;
}) {
  const map = room.map;
  const [view3d, setView3d] = useState(false);
  const [zoneDetail, setZoneDetail] = useState<{
    title: string;
    body: string;
  } | null>(null);
  const [scenes, setScenes] = useState<SplitSceneView[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const tokensByZone = useMemo(() => {
    const grouped = new Map<string, typeof tokens>();
    const tokens = map?.tokens || [];
    for (const token of tokens) {
      const key = token.position || "";
      if (!grouped.has(key)) grouped.set(key, []);
      grouped.get(key)!.push(token);
    }
    return grouped;
  }, [map?.tokens]);

  const loadScenes = useCallback(async () => {
    if (room.status !== "playing") {
      setScenes([]);
      return;
    }
    try {
      setScenes(await fetchSplitScenes(roomId, profileId));
    } catch {
      setScenes([]);
    }
  }, [room.status, roomId, profileId]);

  useEffect(() => {
    void loadScenes();
  }, [loadScenes, room.last_seq]);

  const openZone = async (zone: MapZoneView) => {
    try {
      const detail = await fetchZoneDetail(roomId, zone.id, profileId);
      setZoneDetail({
        title: detail.name || zone.name,
        body: detail.detail || "暂无详情。",
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : "区域详情加载失败");
    }
  };

  const join = async (sceneId: string) => {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      const view = await joinSplitScene(roomId, sceneId, profileId);
      onRoomUpdate(view);
      await loadScenes();
    } catch (err) {
      setError(err instanceof Error ? err.message : "加入分头场景失败");
    } finally {
      setBusy(false);
    }
  };

  const backToParty = async () => {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      const view = await rejoinParty(roomId, profileId);
      onRoomUpdate(view);
      await loadScenes();
    } catch (err) {
      setError(err instanceof Error ? err.message : "归队失败");
    } finally {
      setBusy(false);
    }
  };

  const support3d = Boolean(
    map?.mode === "zone" && !map?.scene_id && (map?.zones || []).length > 0
  );
  const zones = map?.zones || [];
  const grid = map?.grid;
  const gridWidth = grid?.width || 12;
  const gridHeight = grid?.height || 9;

  return (
    <section className="panel side-card map-panel">
      <div className="side-card-head">
        <div>
          <h3>{map?.scene_id ? `分头 · ${map.scene_name || "场景"}` : "场景地图"}</h3>
          {map?.grid && (
            <span className="muted">
              网格 {gridWidth}×{gridHeight}
            </span>
          )}
        </div>
        <div className="map-actions">
          {support3d && (
            <button
              className="ghost-btn tiny"
              type="button"
              onClick={() => setView3d((value) => !value)}
            >
              {view3d ? "2D 地图" : "3D 场景"}
            </button>
          )}
          {map?.scene_id && (
            <button
              className="ghost-btn tiny"
              type="button"
              disabled={busy}
              onClick={() => void backToParty()}
            >
              归队
            </button>
          )}
        </div>
      </div>
      {error && <p className="side-status error">{error}</p>}

      {support3d && view3d ? (
        <div className="map-3d">
          {zones.map((zone, index) => {
            const x = Number(zone.space?.x ?? Math.cos((index / Math.max(1, zones.length)) * Math.PI * 2) * 2.4);
            const z = Number(zone.space?.z ?? Math.sin((index / Math.max(1, zones.length)) * Math.PI * 2) * 2.4);
            const left = `calc(50% + ${x * 42}px)`;
            const top = `calc(50% + ${z * 30}px)`;
            const visible = zone.visible !== false;
            return (
              <button
                key={zone.id}
                type="button"
                className={`zone-3d ${visible ? "" : "hidden"}`}
                style={{ left, top }}
                onClick={() => void openZone(zone)}
              >
                <span>{visible ? zone.name : "迷雾"}</span>
                <span className="zone-kind">{visible ? zone.kind : "未探索"}</span>
                <div className="zone-tokens">
                  {(tokensByZone.get(zone.id) || []).map((token) => (
                    <span className="token-chip" key={token.id}>
                      {token.name}
                    </span>
                  ))}
                </div>
              </button>
            );
          })}
        </div>
      ) : grid && map?.mode === "grid" ? (
        <div
          className="grid-map"
          style={{
            gridTemplateColumns: `repeat(${gridWidth}, minmax(0, 1fr))`,
          }}
        >
          {Array.from({ length: gridWidth * gridHeight }).map(
            (_, index) => {
              const x = index % gridWidth;
              const y = Math.floor(index / gridWidth);
              const cellTokens = (map?.tokens || []).filter(
                (token) => Number(token.x) === x && Number(token.y) === y
              );
              return (
                <div className="grid-cell" key={index}>
                  {cellTokens.map((token) => (
                    <span className="token-chip" key={token.id}>
                      {token.name}
                    </span>
                  ))}
                </div>
              );
            }
          )}
        </div>
      ) : (
        <div className="zone-grid">
          {zones.map((zone) => {
            const visible = zone.visible !== false;
            return (
              <button
                key={zone.id}
                type="button"
                className={`zone-card ${visible ? "" : "hidden"}`}
                onClick={() => void openZone(zone)}
              >
                <strong>{visible ? zone.name : "迷雾"}</strong>
                <span className="zone-kind">{visible ? zone.kind : "未探索"}</span>
                <div className="zone-tokens">
                  {(tokensByZone.get(zone.id) || []).map((token) => (
                    <span
                      className={`token-chip ${token.kind === "npc" ? "npc" : ""}`}
                      key={token.id}
                    >
                      {token.name}
                    </span>
                  ))}
                </div>
              </button>
            );
          })}
          {!zones.length && <p className="muted">暂无地图区域。</p>}
        </div>
      )}

      {scenes.length > 0 && (
        <div className="split-scenes">
          <h4>分头场景</h4>
          {scenes.map((scene) => (
            <div className="split-scene-row" key={scene.scene_id}>
              <span>
                {scene.scene_name || "分头"} ·{" "}
                {(scene.participants || []).map((item) => item.name).filter(Boolean).join("、") || "无人"}
                {scene.node_title ? ` · ${scene.node_title}` : ""}
              </span>
              {scene.joined ? (
                <span className="mini-pill ok">进行中</span>
              ) : (
                <button
                  className="ghost-btn tiny"
                  type="button"
                  disabled={busy}
                  onClick={() => void join(scene.scene_id)}
                >
                  加入
                </button>
              )}
            </div>
          ))}
        </div>
      )}

      {zoneDetail && (
        <div className="modal-backdrop" onClick={() => setZoneDetail(null)}>
          <div className="modal-card zone-detail" onClick={(event) => event.stopPropagation()}>
            <div className="modal-head">
              <h2>{zoneDetail.title}</h2>
              <button type="button" className="icon-close" onClick={() => setZoneDetail(null)}>
                ×
              </button>
            </div>
            <p>{zoneDetail.body}</p>
          </div>
        </div>
      )}
    </section>
  );
}
