import { useCallback, useEffect, useState } from "react";
import {
  deleteAccountItem,
  fetchAccountBackpack,
  fetchWarehouse,
  fetchWarehouseHistory,
  moveBackpackToWarehouse,
  moveWarehouseToBackpack,
  type AccountItem,
  type WarehouseHistoryItem,
} from "../api/account";

export default function WarehouseModal({
  profileId,
  onClose,
}: {
  profileId: number;
  onClose: () => void;
}) {
  const [warehouse, setWarehouse] = useState<AccountItem[]>([]);
  const [backpack, setBackpack] = useState<AccountItem[]>([]);
  const [history, setHistory] = useState<WarehouseHistoryItem[]>([]);
  const [query, setQuery] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    setError("");
    try {
      const [warehouseItems, backpackItems, historyItems] = await Promise.all([
        fetchWarehouse(profileId, query),
        fetchAccountBackpack(profileId, query),
        fetchWarehouseHistory(profileId),
      ]);
      setWarehouse(warehouseItems);
      setBackpack(backpackItems);
      setHistory(historyItems);
    } catch (err) {
      setError(err instanceof Error ? err.message : "仓库加载失败");
    }
  }, [profileId, query]);

  useEffect(() => {
    void load();
  }, [load]);

  const run = async (action: () => Promise<unknown>) => {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      await action();
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "操作失败");
    } finally {
      setBusy(false);
    }
  };

  const renderItems = (
    title: string,
    items: AccountItem[],
    action: (item: AccountItem) => void,
    actionLabel: string,
    container: "warehouse" | "backpack"
  ) => (
    <div className="warehouse-column">
      <h3>{title}（{items.length}）</h3>
      {items.length === 0 ? (
        <p className="muted">暂无道具</p>
      ) : (
        items.map((item) => (
          <div className="item-card" key={item.id}>
            <div className="item-head">
              <strong>{item.name || "未命名道具"}</strong>
              <span className="muted">
                {item.uses_remaining === null || item.uses_remaining === undefined
                  ? item.item_type || ""
                  : `剩余 ${item.uses_remaining} 次`}
              </span>
            </div>
            {item.description && <p className="item-desc">{item.description}</p>}
            <div className="item-actions">
              <button
                className="ghost-btn tiny"
                type="button"
                disabled={busy}
                onClick={() => action(item)}
              >
                {actionLabel}
              </button>
              <button
                className="ghost-btn tiny"
                type="button"
                disabled={busy}
                onClick={() =>
                  void run(() => deleteAccountItem(profileId, item.id, container))
                }
              >
                删除
              </button>
            </div>
          </div>
        ))
      )}
    </div>
  );

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-card warehouse-modal" onClick={(event) => event.stopPropagation()}>
        <div className="modal-head">
          <h2>局外仓库</h2>
          <button type="button" className="icon-close" onClick={onClose}>
            ×
          </button>
        </div>
        <div className="modal-actions left">
          <input
            className="search-input"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="搜索道具"
          />
          <button className="ghost-btn small" type="button" onClick={() => void load()}>
            刷新
          </button>
        </div>
        {error && <p className="form-error">{error}</p>}
        <div className="warehouse-grid">
          {renderItems(
            "仓库",
            warehouse,
            (item) =>
              void run(() => moveWarehouseToBackpack(profileId, item.id)),
            "移入背包",
            "warehouse"
          )}
          {renderItems(
            "账号背包",
            backpack,
            (item) =>
              void run(() => moveBackpackToWarehouse(profileId, item.id)),
            "移入仓库",
            "backpack"
          )}
        </div>
        <div className="warehouse-history">
          <h3>最近操作</h3>
          {history.length === 0 ? (
            <p className="muted">暂无操作</p>
          ) : (
            history.map((event, index) => (
              <p className="muted" key={event.id || index}>
                {event.action} · {event.payload?.name || `#${event.item_id}`}
                {event.created_at ? ` · ${new Date(event.created_at).toLocaleString()}` : ""}
              </p>
            ))
          )}
        </div>
      </div>
    </div>
  );
}
