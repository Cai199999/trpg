import { ApiError, getToken, request, setApiMode } from "./http";
import type { RoomView } from "./types";

type Mode = string;

export interface ActionPayload {
  text: string;
  input_type?: "free_text" | "option" | "quick_action";
  selected_option?: string | null;
  selected_index?: number | null;
  client_elapsed_ms?: number | null;
  edit_count?: number;
  visibility?: "table" | "solo";
  choice?: string | null;
}

export async function sendActionStream(
  roomId: number,
  profileId: number,
  mode: Mode,
  payload: ActionPayload,
  onDelta: (text: string) => void
): Promise<RoomView | null> {
  setApiMode(mode);
  const headers = new Headers({ "Content-Type": "application/json" });
  const token = getToken();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  if (mode) headers.set("X-Mode", mode);
  let response: Response;
  try {
    response = await fetch(
      `/api/v1/rooms/${roomId}/actions/stream?profile_id=${profileId}`,
      {
        method: "POST",
        headers,
        body: JSON.stringify(payload),
      }
    );
  } catch {
    return null;
  }
  const contentType = response.headers.get("content-type") || "";
  if (!response.ok || !contentType.includes("text/event-stream")) {
    if (!response.ok) {
      const data = await response.json().catch(() => ({}));
      const message =
        (data as { error?: { message?: string } })?.error?.message ||
        `请求失败：${response.status}`;
      throw new ApiError(
        message,
        response.status,
        (data as { error?: { code?: string } })?.error?.code || ""
      );
    }
    return null;
  }
  const reader = response.body?.getReader();
  if (!reader) return null;
  const decoder = new TextDecoder();
  let buffer = "";
  let finalView: RoomView | null = null;
  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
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
      if (eventName === "delta" && data.text) {
        onDelta(String(data.text));
      } else if (eventName === "done") {
        finalView = (data.view as RoomView) || null;
      } else if (eventName === "error") {
        throw new ApiError(
          data?.error?.message || "行动失败",
          400,
          data?.error?.code || ""
        );
      }
    }
  }
  return finalView;
}

export async function sendAction(
  roomId: number,
  profileId: number,
  mode: Mode,
  payload: ActionPayload
): Promise<RoomView> {
  setApiMode(mode);
  return request<RoomView>(`/api/v1/rooms/${roomId}/actions?profile_id=${profileId}`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export interface RoomSettingsView {
  ai_auto_proposal?: boolean;
  gm_approval_enabled?: boolean;
  story_chain_enabled?: boolean;
  story_chain_can_enable?: boolean;
  story_chain_disabled_reason?: string;
  temporary_branch_enabled?: boolean;
  temporary_branch_allowed?: boolean;
  temporary_branch_disabled_reason?: string;
}

export async function getRoomSettings(
  roomId: number,
  profileId: number
): Promise<RoomSettingsView> {
  return request<RoomSettingsView>(
    `/api/v1/rooms/${roomId}/settings?profile_id=${profileId}`
  );
}

export async function updateRoomSettings(
  roomId: number,
  profileId: number,
  values: Partial<RoomSettingsView>
): Promise<RoomSettingsView> {
  return request<RoomSettingsView>(`/api/v1/rooms/${roomId}/settings`, {
    method: "PUT",
    body: JSON.stringify({ profile_id: profileId, ...values }),
  });
}

export async function forkBranch(
  roomId: number,
  profileId: number,
  action: string
): Promise<RoomView> {
  return request<RoomView>(
    `/api/v1/rooms/${roomId}/branches/fork?profile_id=${profileId}`,
    {
      method: "POST",
      body: JSON.stringify({ action }),
    }
  );
}

export async function endForkBranch(
  roomId: number,
  profileId: number,
  action = ""
): Promise<RoomView> {
  return request<RoomView>(
    `/api/v1/rooms/${roomId}/branches/end?profile_id=${profileId}`,
    {
      method: "POST",
      body: JSON.stringify({ action }),
    }
  );
}

export async function rollbackForkBranch(
  roomId: number,
  profileId: number
): Promise<RoomView> {
  return request<RoomView>(
    `/api/v1/rooms/${roomId}/branches/rollback?profile_id=${profileId}`,
    {
      method: "POST",
      body: JSON.stringify({}),
    }
  );
}

export async function answerQuestion(
  roomId: number,
  profileId: number,
  questionId: string,
  answer: string,
  options: { inputType?: "free_text" | "option"; selectedIndex?: number | null } = {}
): Promise<RoomView> {
  return request<RoomView>(`/api/v1/rooms/${roomId}/answers`, {
    method: "POST",
    body: JSON.stringify({
      profile_id: profileId,
      question_id: questionId,
      answer,
      input_type: options.inputType || "free_text",
      selected_index:
        options.selectedIndex === undefined ? null : options.selectedIndex,
    }),
  });
}

export async function replySecretThread(
  roomId: number,
  profileId: number,
  threadId: string,
  answer: string
): Promise<RoomView> {
  return request<RoomView>(
    `/api/v1/rooms/${roomId}/secret-threads/${threadId}/reply`,
    {
      method: "POST",
      body: JSON.stringify({ profile_id: profileId, answer }),
    }
  );
}

export async function sendKpOocChat(
  roomId: number,
  profileId: number,
  text: string
): Promise<RoomView> {
  return request<RoomView>(`/api/v1/rooms/${roomId}/kp-chat`, {
    method: "POST",
    body: JSON.stringify({ profile_id: profileId, text }),
  });
}

export async function sendDiscussion(
  roomId: number,
  profileId: number,
  text: string,
  aiMemberId?: number
): Promise<RoomView> {
  const url = aiMemberId
    ? `/api/v1/rooms/${roomId}/ai-chat`
    : `/api/v1/rooms/${roomId}/discussion`;
  const body = aiMemberId
    ? { profile_id: profileId, member_id: aiMemberId, text }
    : { profile_id: profileId, text };
  return request<RoomView>(url, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export async function swipeLastNarration(
  roomId: number,
  profileId: number
): Promise<RoomView> {
  return request<RoomView>(`/api/v1/rooms/${roomId}/narrations/swipe`, {
    method: "POST",
    body: JSON.stringify({ profile_id: profileId }),
  });
}
