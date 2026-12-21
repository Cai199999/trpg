import type { RoomView } from "../api/types";

export default function CharacterPanel({ room }: { room: RoomView }) {
  const panel = room.character_panel;
  const character = room.character;
  const self = room.self_status;
  const conditions = Array.isArray(self?.conditions)
    ? (self!.conditions as string[])
    : Array.isArray(character && (room.state as any)?.conditions)
    ? ((room.state as any).conditions as string[])
    : [];

  if (panel?.sections?.length) {
    return (
      <section className="panel side-card character-panel">
        <h3>{panel.title || character?.name || "角色"}</h3>
        {conditions.length > 0 && (
          <div className="tag-row compact">
            {conditions.map((condition) => (
              <span className="mini-pill warning" key={condition}>
                {condition}
              </span>
            ))}
          </div>
        )}
        {panel.sections.map((section, sectionIndex) => (
          <div className="panel-section" key={`${section.title || sectionIndex}`}>
            <h4>{section.title}</h4>
            {section.kind === "table" ? (
              <table className="stats-table">
                <tbody>
                  {(section.rows || []).map((row, rowIndex) => (
                    <tr key={rowIndex}>
                      <td>{String(row.label ?? row.id ?? "")}</td>
                      <td>{String(row.value ?? "")}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : (
              (section.fields || []).map((field) => {
                if (field.kind === "hidden") return null;
                const raw =
                  field.max_value !== undefined && field.max_value !== null
                    ? `${field.value ?? 0}/${field.max_value}`
                    : Array.isArray(field.value)
                    ? field.value.join("、")
                    : typeof field.value === "object" && field.value !== null
                    ? JSON.stringify(field.value)
                    : String(field.value ?? "");
                return (
                  <div className="stat-row" key={field.id || field.label}>
                    <span>{field.label || field.id}</span>
                    <strong>
                      {raw}
                      {field.unit ? ` ${field.unit}` : ""}
                    </strong>
                  </div>
                );
              })
            )}
          </div>
        ))}
      </section>
    );
  }

  if (!character) return null;
  const hp = self?.hp ?? character.hp;
  const maxHp = self?.max_hp ?? character.max_hp;
  const skills = Object.entries(character.skills || {}).slice(0, 12);
  const attributes = Object.entries(character.attributes || {});
  return (
    <section className="panel side-card character-panel">
      <h3>{character.name || "角色"}</h3>
      {conditions.length > 0 && (
        <div className="tag-row compact">
          {conditions.map((condition) => (
            <span className="mini-pill warning" key={condition}>
              {condition}
            </span>
          ))}
        </div>
      )}
      <div className="stat-row">
        <span>HP</span>
        <strong>
          {hp}/{maxHp}
        </strong>
      </div>
      <div className="hp-bar">
        <div
          className="hp-fill"
          style={{
            width: `${maxHp > 0 ? Math.max(0, Math.min(100, (hp / maxHp) * 100)) : 0}%`,
          }}
        />
      </div>
      <div className="stat-row">
        <span>理智</span>
        <strong>
          {character.sanity}/{character.max_sanity}
        </strong>
      </div>
      {attributes.length > 0 && (
        <div className="stat-grid">
          {attributes.map(([key, value]) => (
            <span key={key}>
              {key.toUpperCase()} {value}
            </span>
          ))}
        </div>
      )}
      {skills.length > 0 && (
        <div className="stat-grid compact">
          {skills.map(([key, value]) => (
            <span key={key}>
              {key} {value}
            </span>
          ))}
        </div>
      )}
      {character.story && <p className="character-story">{character.story}</p>}
    </section>
  );
}
