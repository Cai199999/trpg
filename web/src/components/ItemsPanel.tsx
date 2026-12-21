import { useCallback, useEffect, useState } from "react";
import { depositToWarehouse } from "../api/account";
import {
  discardBackpackItem,
  fetchBackpack,
  shareBackpackItem,
  useBackpackItem,
  type BackpackItem,
  type BackpackPayload,
} from "../api/extras";

function effectText(item: BackpackItem): string {
  const labels: Record<string, string> = {
    hp: "HP",
    "derived.hp": "HP",
    sanity: "理智",
    "derived.san": "理智",
    san: "SAN",
    luck: "幸运",
  };
  return (item.effects || [])
    .map((effect) => {
      const label = labels[String(effect.path || "")] || String(effect.path || "属性");
      const raw = effect.value_expr ?? effect.value;
      if (raw === undefined || raw === null) return label;
      const value = typeof raw === "number" ? raw : String(raw);
      return `${label} ${typeof value === "number" && value > 0 ? `+${value}` : value}`;
    })
    .join("；");
}

export default function ItemsPanel({
  roomId,
  profileId,
  canAct,
  refreshKey,
}: {
  roomId: number;
  profileId: number;
  canAct: boolean;
  refreshKey?: number;
}) {
  const [payload, setPayload] = useState<BackpackPayload | null>(null);
  const [status, setStatus] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      const data = await fetchBackpack(roomId, profileId);
      setPayload(data);
    } catch (err) {
      setStatus(err instanceof Error ? err.message : "背包加载失败");
    }
  }, [roomId, profileId]);

  useEffect(() => {
    void load();
  }, [load, refreshKey]);

  const run = async (action: () => Promise<unknown>, message: string) => {
    if (busy) return;
    setBusy(true);
    setStatus("");
    try {
      await action();
      setStatus(message);
      await load();
    } catch (err) {
      setStatus(err instanceof Error ? err.message : "操作失败");
    } finally {
      setBusy(false);
    }
  };

  const items = payload?.items || [];
  const publicItems = items.filter((item) => item.container === "public");
  const personalItems = items.filter((item) => item.container !== "public");
  const capacity = payload?.capacity;

  const renderGroup = (title: string, list: BackpackItem[], empty: string) => (
    <div className="item-group">
      <h4>{title}</h4>
      {list.length === 0 ? (
        <p className="muted">{empty}</p>
      ) : (
        list.map((item) => (
          <div className="item-card" key={item.id}>
            <div className="item-head">
              <strong>{item.name || "未命名道具"}</strong>
              <span className="muted">
                {item.uses_remaining === null || item.uses_remaining === undefined
                  ? "不限次"
                  : `剩 ${item.uses_remaining} 次`}
              </span>
            </div>
            {item.description && <p className="item-desc">{item.description}</p>}
            {effectText(item) && (
              <p className="muted">效果：{effectText(item)}</p>
            )}
            <div className="item-actions">
              {canAct && (
                <button
                  className="primary-btn tiny"
                  type="button"
                  disabled={busy}
                  onClick={() =>
                    void run(
                      () => useBackpackItem(roomId, item.id, profileId),
                      `已使用「${item.name || "道具"}」`
                    )
                  }
                >
                  使用
                </button>
              )}
              {item.container !== "public" && canAct && (
                <>
                  <button
                    className="ghost-btn tiny"
                    type="button"
                    disabled={busy}
                    onClick={() =>
                      void run(
                        () => shareBackpackItem(roomId, item.id, profileId),
                        "已公开到公共背包"
                      )
                    }
                  >
                    公开
                  </button>
                  <button
                    className="ghost-btn tiny"
                    type="button"
                    disabled={busy}
                    onClick={() =>
                      void run(
                        () => depositToWarehouse(roomId, profileId, item.id),
                        "已存入仓库"
                      )
                    }
                  >
                    存仓库
                  </button>
                  <button
                    className="ghost-btn tiny"
                    type="button"
                    disabled={busy}
                    onClick={() =>
                      void run(
                        () => discardBackpackItem(roomId, item.id, profileId),
                        "已丢弃"
                      )
                    }
                  >
                    丢弃
                  </button>
                </>
              )}
            </div>
          </div>
        ))
      )}
    </div>
  );

  return (
    <section className="panel side-card">
      <div className="side-card-head">
        <h3>背包</h3>
        <button
          className="ghost-btn tiny"
          type="button"
          onClick={() => void load()}
        >
          刷新
        </button>
      </div>
      {capacity && (
        <p className="muted">
          个人 {capacity.personal_used ?? 0}/{capacity.personal_limit ?? "-"} · 公共无上限
        </p>
      )}
      {status && <p className="side-status">{status}</p>}
      {renderGroup("公共背包", publicItems, "暂无公共道具")}
      {renderGroup("我的背包", personalItems, "背包是空的")}
    </section>
  );
}
