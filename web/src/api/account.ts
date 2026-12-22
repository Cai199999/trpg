import { ApiError, getToken, request, setApiMode } from "./http";

export interface CharacterItem {
  id: number;
  name: string;
  ruleset_id?: string;
  ruleset_version?: string;
  status?: string;
  origin?: string;
  favorite?: boolean;
  retained?: boolean;
  avatar?: string | null;
  theme_color?: string;
  occupation?: string;
  background?: string;
  tags?: string[];
  last_adventure?: { title?: string; status?: string } | null;
}

export interface CharacterDetail extends CharacterItem {
  sheet?: Record<string, any>;
}

export interface CharacterFormData {
  default_sheet?: Record<string, any>;
  base_sheet?: Record<string, any>;
  mode?: string;
  ruleset?: { name?: string; version?: string };
  requirements?: { notes?: string };
  form?: {
    sections?: Array<{
      id?: string;
      title?: string;
      fields?: Array<{
        id?: string;
        label?: string;
        path?: string;
        kind?: string;
        options?: Array<{ value?: string; label?: string }>;
        min?: number;
        max?: number;
      }>;
    }>;
  };
}

export interface AccountItem {
  id: number;
  name?: string;
  description?: string;
  uses_remaining?: number | null;
  item_type?: string;
  container?: string;
  [key: string]: any;
}

export interface WarehouseHistoryItem {
  id?: number;
  action?: string;
  item_id?: number;
  payload?: { name?: string; [key: string]: any };
  created_at?: string;
}

export async function fetchCharacters(profileId: number): Promise<CharacterItem[]> {
  const data = await request<{ items: CharacterItem[] }>(
    `/api/v1/me/characters?profile_id=${profileId}`
  );
  return data.items || [];
}

export async function fetchCharacterForm(profileId: number): Promise<CharacterFormData> {
  return request<CharacterFormData>(
    `/api/v1/me/characters/form?profile_id=${profileId}`
  );
}

export async function fetchCharacterDetail(
  profileId: number,
  characterId: number
): Promise<CharacterDetail> {
  return request<CharacterDetail>(
    `/api/v1/me/characters/${characterId}?profile_id=${profileId}`
  );
}

export async function createCharacter(
  profileId: number,
  sheet: Record<string, any>
): Promise<CharacterItem> {
  return request<CharacterItem>("/api/v1/me/characters", {
    method: "POST",
    body: JSON.stringify({
      profile_id: profileId,
      name: sheet.name,
      sheet,
      origin: "lobby",
    }),
  });
}

export async function favoriteCharacter(
  profileId: number,
  characterId: number,
  favorite: boolean
): Promise<CharacterItem> {
  return request<CharacterItem>(
    `/api/v1/me/characters/${characterId}/favorite`,
    {
      method: "PUT",
      body: JSON.stringify({ profile_id: profileId, favorite }),
    }
  );
}

export async function deleteCharacter(
  profileId: number,
  characterId: number
): Promise<unknown> {
  return request(
    `/api/v1/me/characters/${characterId}?profile_id=${profileId}`,
    { method: "DELETE" }
  );
}

export async function importCharacter(
  profileId: number,
  character: Record<string, any>
): Promise<CharacterItem> {
  return request<CharacterItem>("/api/v1/me/characters/import", {
    method: "POST",
    body: JSON.stringify({ profile_id: profileId, character }),
  });
}

export async function characterAgentChat(
  profileId: number,
  messages: Array<{ role: string; content: string }>,
  draft: Record<string, any> | null,
  handlers: {
    onStatus?: (label: string) => void;
    onDelta?: (text: string) => void;
  }
): Promise<{
  reply: string;
  sheet?: Record<string, any> | null;
  warnings?: string[];
  trace?: Record<string, any> | null;
}> {
  const headers = new Headers({ "Content-Type": "application/json" });
  const token = getToken();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  const payload = JSON.stringify({ profile_id: profileId, messages, draft });
  let response: Response | null = null;
  try {
    response = await fetch("/api/v1/me/characters/chat/stream", {
      method: "POST",
      headers,
      body: payload,
    });
  } catch {
    response = null;
  }
  if (response && response.ok && response.body) {
    const contentType = response.headers.get("content-type") || "";
    if (contentType.includes("text/event-stream")) {
      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      let finalPayload: any = null;
      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        buffer = buffer.replace(/\r\n/g, "\n");
        let boundary = buffer.indexOf("\n\n");
        while (boundary >= 0) {
          const frame = buffer.slice(0, boundary);
          buffer = buffer.slice(boundary + 2);
          boundary = buffer.indexOf("\n\n");
          if (!frame.trim()) continue;
          let eventName = "message";
          const dataLines: string[] = [];
          for (const line of frame.split("\n")) {
            if (line.startsWith("event:")) eventName = line.slice(6).trim();
            else if (line.startsWith("data:")) dataLines.push(line.slice(5).trim());
          }
          let data: any = {};
          try {
            data = JSON.parse(dataLines.join("\n") || "{}");
          } catch {
            continue;
          }
          if (eventName === "delta" && data.text) handlers.onDelta?.(String(data.text));
          else if (eventName === "status" && data.label) handlers.onStatus?.(String(data.label));
          else if (eventName === "done") finalPayload = data;
          else if (eventName === "error") {
            throw new ApiError(String(data.message || "生成失败"), 400);
          }
        }
      }
      if (finalPayload) return finalPayload;
    }
  }
  if (response && !response.ok) {
    const data = await response.json().catch(() => ({}));
    throw new ApiError(
      (data as any)?.error?.message || `请求失败：${response.status}`,
      response.status,
      (data as any)?.error?.code || ""
    );
  }
  return request("/api/v1/me/characters/chat", {
    method: "POST",
    body: payload,
  });
}

export async function fetchWarehouse(
  profileId: number,
  q = ""
): Promise<AccountItem[]> {
  const data = await request<{ items: AccountItem[] }>(
    `/api/v1/me/warehouse?profile_id=${profileId}&q=${encodeURIComponent(q)}`
  );
  return data.items || [];
}

export async function fetchAccountBackpack(
  profileId: number,
  q = ""
): Promise<AccountItem[]> {
  const data = await request<{ items: AccountItem[] }>(
    `/api/v1/me/backpack?profile_id=${profileId}&q=${encodeURIComponent(q)}`
  );
  return data.items || [];
}

export async function fetchWarehouseHistory(
  profileId: number
): Promise<WarehouseHistoryItem[]> {
  const data = await request<{ items: WarehouseHistoryItem[] }>(
    `/api/v1/me/warehouse/history?profile_id=${profileId}&limit=20`
  );
  return data.items || [];
}

export async function moveWarehouseToBackpack(
  profileId: number,
  itemId: number
): Promise<unknown> {
  return request(
    `/api/v1/me/warehouse/${itemId}/to-backpack?profile_id=${profileId}`,
    { method: "POST" }
  );
}

export async function moveBackpackToWarehouse(
  profileId: number,
  itemId: number
): Promise<unknown> {
  return request(
    `/api/v1/me/backpack/${itemId}/to-warehouse?profile_id=${profileId}`,
    { method: "POST" }
  );
}

export async function deleteAccountItem(
  profileId: number,
  itemId: number,
  container: "warehouse" | "backpack"
): Promise<unknown> {
  return request(
    `/api/v1/me/${container}/${itemId}?profile_id=${profileId}`,
    { method: "DELETE" }
  );
}

export async function depositToWarehouse(
  roomId: number,
  profileId: number,
  itemId: number
): Promise<unknown> {
  return request("/api/v1/me/warehouse/deposit", {
    method: "POST",
    body: JSON.stringify({ room_id: roomId, profile_id: profileId, item_id: itemId }),
  });
}

export function ensureMode(mode: string): void {
  setApiMode(mode);
}
