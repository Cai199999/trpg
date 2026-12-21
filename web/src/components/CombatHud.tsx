import type { RoomView } from "../api/types";

interface Combatant {
  id?: string;
  name?: string;
  side?: string;
  hp?: number;
  max_hp?: number;
  conditions?: string[];
  defeated?: boolean;
  defeated_reason?: string;
}

export default function CombatHud({
  room,
  onAction,
  disabled,
}: {
  room: RoomView;
  onAction: (text: string) => void;
  disabled?: boolean;
}) {
  const combat = ((room.state as any)?.combat || {}) as {
    active?: boolean;
    round?: number;
    current_id?: string;
    current_name?: string;
    combatants?: Combatant[];
    viewer?: {
      combatant_id?: string;
      is_current?: boolean;
      hp?: number;
      max_hp?: number;
      conditions?: string[];
      first_aid_used?: boolean;
    };
  };
  const active = Boolean(
    combat.active && Array.isArray(combat.combatants) && combat.combatants.length
  );
  const viewer = combat.viewer || {};
  const selfStatus = room.self_status || {};
  const conditions = Array.isArray(selfStatus.conditions)
    ? selfStatus.conditions
    : Array.isArray(viewer.conditions)
    ? viewer.conditions
    : [];
  const critical = ["死亡", "濒死", "昏迷", "重伤"];
  const hasCritical = conditions.some((item) => critical.includes(String(item)));
  if ((!active && !hasCritical) || room.status !== "playing") return null;

  const viewerId =
    viewer.combatant_id ||
    (room.current_member_id ? `pc:${room.current_member_id}` : "");
  const selfHp = Number(selfStatus.hp ?? viewer.hp ?? 0);
  const selfMaxHp = Number(selfStatus.max_hp ?? viewer.max_hp ?? 0);
  const firstAidUsed = Boolean(selfStatus.first_aid_used ?? viewer.first_aid_used);
  const alive = !conditions.includes("死亡");
  const dying = conditions.includes("濒死");
  const unconscious = conditions.includes("昏迷");
  const dyingAllies = active
    ? (combat.combatants || []).filter(
        (item) =>
          item.id !== viewerId &&
          item.side === "party" &&
          (item.conditions || []).includes("濒死") &&
          !(item.conditions || []).includes("死亡") &&
          !(item.conditions || []).includes("稳定")
      )
    : [];

  return (
    <section className="combat-hud-react">
      <div className="combat-head-react">
        <strong>
          {active
            ? `简化回合制战斗 · 第 ${Number(combat.round || 1)} 轮`
            : "角色状态"}
        </strong>
        <span className="muted">
          {active
            ? viewer.is_current
              ? `你的回合 · ${combat.current_name || ""}`
              : `当前行动者：${combat.current_name || "无"}`
            : `HP ${selfHp}/${selfMaxHp}`}
        </span>
      </div>
      {conditions.includes("死亡") && (
        <p className="combat-alert danger">你已死亡，无法继续行动。</p>
      )}
      {dying && (
        <p className="combat-alert danger">
          你处于濒死状态：需要队友急救，或进行 CON 死亡豁免来稳定伤势。
        </p>
      )}
      {!dying && unconscious && (
        <p className="combat-alert warn">你处于昏迷状态，暂时无法行动。</p>
      )}
      {!dying && !unconscious && conditions.includes("重伤") && (
        <p className="combat-alert warn">你处于重伤状态，注意生命值与急救次数。</p>
      )}
      {active && (
        <div className="combatants-react">
          {(combat.combatants || []).map((item) => {
            const hp = Number(item.hp || 0);
            const maxHp = Number(item.max_hp || 0);
            const pct = maxHp > 0 ? Math.max(0, Math.min(100, (hp / maxHp) * 100)) : 0;
            return (
              <div
                className={`combatant-react ${
                  item.id === combat.current_id ? "current" : ""
                } ${item.side === "foe" ? "foe" : ""} ${
                  item.id === viewerId ? "self" : ""
                }`}
                key={item.id || item.name}
              >
                <div className="combatant-line">
                  <strong>{item.name || item.id || "未知"}</strong>
                  <span className="muted">
                    {item.defeated
                      ? item.defeated_reason || "已倒下"
                      : ""}{" "}
                    HP {hp}/{maxHp}
                  </span>
                </div>
                <div className="hp-bar">
                  <div
                    className={`hp-fill ${item.side === "foe" ? "foe" : ""}`}
                    style={{ width: `${pct}%` }}
                  />
                </div>
                {(item.conditions || []).length > 0 && (
                  <div className="tag-row compact">
                    {(item.conditions || []).map((condition) => (
                      <span className="mini-pill warning" key={condition}>
                        {condition}
                      </span>
                    ))}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
      {!disabled && (
        <div className="combat-actions-react">
          {dying && (
            <button
              className="ghost-btn tiny"
              type="button"
              onClick={() => onAction("我努力保持清醒，进行 CON 死亡豁免。")}
            >
              进行死亡豁免
            </button>
          )}
          {!dying && alive && !unconscious && active && viewer.is_current && (
            <button
              className="ghost-btn tiny"
              type="button"
              onClick={() => onAction("我采取防御姿态，结束本回合。")}
            >
              防御并结束回合
            </button>
          )}
          {!dying &&
            alive &&
            !unconscious &&
            dyingAllies.map((ally) => (
              <button
                className="ghost-btn tiny"
                type="button"
                key={ally.id}
                disabled={active && !viewer.is_current}
                onClick={() => onAction(`我对${ally.name || ally.id}进行急救。`)}
              >
                急救 {ally.name || ally.id}
              </button>
            ))}
          {!dying &&
            alive &&
            !unconscious &&
            dyingAllies.length === 0 &&
            (!active || viewer.is_current) &&
            selfMaxHp > 0 &&
            selfHp < selfMaxHp &&
            !firstAidUsed && (
              <button
                className="ghost-btn tiny"
                type="button"
                onClick={() => onAction("我给自己进行急救。")}
              >
                给自己急救
              </button>
            )}
        </div>
      )}
    </section>
  );
}
