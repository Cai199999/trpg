import { request } from "./http";
import type { RoomView, SplitSceneView } from "./types";

export interface ItemEffect {
  path?: string;
  op?: string;
  value?: number;
  value_expr?: string;
  [key: string]: any;
}

export interface BackpackItem {
  id: number;
  name?: string;
  description?: string;
  container?: "personal" | "public" | string;
  uses_remaining?: number | null;
  effects?: ItemEffect[];
  owner_name?: string;
  owner_profile_id?: number | null;
  status?: string;
}

export interface BackpackPayload {
  items: BackpackItem[];
  capacity?: {
    personal_limit?: number;
    personal_used?: number;
    public_limit?: number | null;
  };
}

export async function fetchBackpack(
  roomId: number,
  profileId: number
): Promise<BackpackPayload> {
  return request<BackpackPayload>(
    `/api/v1/rooms/${roomId}/items?profile_id=${profileId}`
  );
}

export async function useBackpackItem(
  roomId: number,
  itemId: number,
  profileId: number
): Promise<any> {
  return request(`/api/v1/rooms/${roomId}/items/${itemId}/use?profile_id=${profileId}`, {
    method: "POST",
  });
}

export async function shareBackpackItem(
  roomId: number,
  itemId: number,
  profileId: number
): Promise<any> {
  return request(`/api/v1/rooms/${roomId}/items/${itemId}/share?profile_id=${profileId}`, {
    method: "POST",
  });
}

export async function discardBackpackItem(
  roomId: number,
  itemId: number,
  profileId: number
): Promise<any> {
  return request(`/api/v1/rooms/${roomId}/items/${itemId}/discard?profile_id=${profileId}`, {
    method: "POST",
  });
}

export interface GmApproval {
  id: string;
  profile_id?: number;
  member_id?: number;
  text?: string;
  visibility?: string;
  scene_id?: string | null;
  created_at?: string;
}

export async function fetchGmApprovals(
  roomId: number,
  profileId: number
): Promise<GmApproval[]> {
  const data = await request<{ items: GmApproval[] }>(
    `/api/v1/rooms/${roomId}/gm-approvals?profile_id=${profileId}`
  );
  return data.items || [];
}

export async function approveGmApproval(
  roomId: number,
  approvalId: string,
  profileId: number,
  text?: string
): Promise<RoomView> {
  return request<RoomView>(
    `/api/v1/rooms/${roomId}/gm-approvals/${approvalId}/approve`,
    {
      method: "POST",
      body: JSON.stringify({ profile_id: profileId, ...(text ? { text } : {}) }),
    }
  );
}

export async function rejectGmApproval(
  roomId: number,
  approvalId: string,
  profileId: number,
  reason = "主持人驳回"
): Promise<RoomView> {
  return request<RoomView>(
    `/api/v1/rooms/${roomId}/gm-approvals/${approvalId}/reject`,
    {
      method: "POST",
      body: JSON.stringify({ profile_id: profileId, reason }),
    }
  );
}

export async function sendGmAssist(
  roomId: number,
  profileId: number,
  messages: Array<{ role: string; content: string }>
): Promise<{ reply: string; event_seq?: number; source?: string }> {
  return request(`/api/v1/rooms/${roomId}/gm-assist`, {
    method: "POST",
    body: JSON.stringify({ profile_id: profileId, messages }),
  });
}

export async function sendGmNarration(
  roomId: number,
  profileId: number,
  text: string,
  assistSeq?: number | null
): Promise<RoomView> {
  return request<RoomView>(`/api/v1/rooms/${roomId}/gm-assist/send`, {
    method: "POST",
    body: JSON.stringify({
      profile_id: profileId,
      text,
      assist_seq: assistSeq ?? null,
    }),
  });
}

export interface FeedbackReason {
  code: string;
  label: string;
  ratings: string[];
}

export async function fetchFeedbackReasons(
  rating?: "up" | "down"
): Promise<FeedbackReason[]> {
  const suffix = rating ? `?rating=${rating}` : "";
  const data = await request<{ items: FeedbackReason[] }>(
    `/api/v1/feedback/agent-message/reasons${suffix}`
  );
  return data.items || [];
}

export async function submitAgentMessageFeedback(
  roomId: number,
  profileId: number,
  agentType: string,
  messageId: string,
  rating: "up" | "down",
  reasonTags: string[] = [],
  comment = ""
): Promise<{ recorded: boolean }> {
  return request("/api/v1/feedback/agent-message", {
    method: "POST",
    body: JSON.stringify({
      profile_id: profileId,
      room_id: roomId,
      agent_type: agentType,
      message_id: String(messageId),
      rating,
      reason_tags: reasonTags,
      comment,
    }),
  });
}

export async function submitRoomFeedback(
  roomId: number,
  profileId: number,
  scores: Record<string, number>,
  comment = ""
): Promise<void> {
  for (const [dimension, score] of Object.entries(scores)) {
    if (!score) continue;
    await request(`/api/v1/rooms/${roomId}/feedback`, {
      method: "POST",
      body: JSON.stringify({
        profile_id: profileId,
        target_type: "room",
        target_id: String(roomId),
        dimension,
        score,
        comment: dimension === "overall" ? comment : "",
      }),
    });
  }
}


export async function fetchZoneDetail(
  roomId: number,
  zoneId: string,
  profileId: number
): Promise<{ zone_id: string; name: string; kind?: string; visible?: boolean; detail: string }> {
  return request(
    `/api/v1/rooms/${roomId}/zones/${encodeURIComponent(zoneId)}?profile_id=${profileId}`
  );
}

export async function fetchSplitScenes(
  roomId: number,
  profileId: number
): Promise<SplitSceneView[]> {
  return request<SplitSceneView[]>(
    `/api/v1/rooms/${roomId}/scenes?profile_id=${profileId}`
  );
}

export async function joinSplitScene(
  roomId: number,
  sceneId: string,
  profileId: number
): Promise<RoomView> {
  return request<RoomView>(
    `/api/v1/rooms/${roomId}/scenes/${encodeURIComponent(sceneId)}/join?profile_id=${profileId}`,
    { method: "POST" }
  );
}

export async function rejoinParty(
  roomId: number,
  profileId: number
): Promise<RoomView> {
  return request<RoomView>(
    `/api/v1/rooms/${roomId}/rejoin?profile_id=${profileId}`,
    { method: "POST" }
  );
}
