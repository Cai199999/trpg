import { request } from "./http";
import type {
  CharacterSummary,
  CreatedRoom,
  LobbyResponse,
  PrepCharacter,
  RoomView,
} from "./types";

export async function fetchLobby(profileId: number): Promise<LobbyResponse> {
  return request<LobbyResponse>(`/api/v1/me/lobby?profile_id=${profileId}`);
}

export interface CreateRoomInput {
  profile_id: number;
  ruleset_id: string;
  content_pack_id: string;
  content_pack_version?: string;
  module_id?: string;
  story_source: "preset" | "generated";
  play_mode?: "investigation" | "roleplay";
  dm_mode: boolean;
  difficulty: string;
  time_target_min?: number;
  visibility: "public" | "private";
  title?: string;
  adventure?: string;
  tags?: string[];
  allow_late_join?: boolean;
  allow_custom_character?: boolean;
  character?: { source: "pregen" | "library" | "inline"; id?: string };
}

export async function createRoom(input: CreateRoomInput): Promise<CreatedRoom> {
  return request<CreatedRoom>("/api/v1/rooms", {
    method: "POST",
    body: JSON.stringify(input),
  });
}

export async function fetchRoom(roomId: number, profileId: number): Promise<RoomView> {
  return request<RoomView>(`/api/v1/rooms/${roomId}?profile_id=${profileId}`);
}

export interface MemberCharacterDetail {
  member_id: number;
  approval_status?: string | null;
  story_injection?: string | null;
  character_hidden?: boolean;
  sheet: Record<string, unknown>;
}

export async function getMemberCharacter(
  roomId: number,
  memberId: number,
  profileId: number
): Promise<MemberCharacterDetail> {
  return request<MemberCharacterDetail>(
    `/api/v1/rooms/${roomId}/members/${memberId}/character?profile_id=${profileId}`
  );
}


export async function joinRoom(roomId: number, profileId: number): Promise<RoomView> {
  return request<RoomView>(`/api/v1/rooms/${roomId}/join`, {
    method: "POST",
    body: JSON.stringify({ profile_id: profileId }),
  });
}

export async function fetchRoomCharacters(
  profileId: number,
  roomId: number
): Promise<CharacterSummary[]> {
  const data = await request<{ items: CharacterSummary[] }>(
    `/api/v1/me/characters?profile_id=${profileId}&room_id=${roomId}`
  );
  return data.items || [];
}

export async function setRoomCharacter(
  roomId: number,
  profileId: number,
  character: { source: "pregen" | "library" | "inline"; id?: string; character_id?: number }
): Promise<RoomView> {
  return request<RoomView>(`/api/v1/rooms/${roomId}/character`, {
    method: "PUT",
    body: JSON.stringify({ profile_id: profileId, character }),
  });
}

export async function setStoryInjection(
  roomId: number,
  profileId: number,
  storyInjection: "none" | "story_agent" | "kp" | "default"
): Promise<RoomView> {
  return request<RoomView>(`/api/v1/rooms/${roomId}/story-injection`, {
    method: "PUT",
    body: JSON.stringify({ profile_id: profileId, story_injection: storyInjection }),
  });
}

export async function setReady(
  roomId: number,
  profileId: number,
  ready: boolean
): Promise<RoomView> {
  return request<RoomView>(`/api/v1/rooms/${roomId}/ready`, {
    method: "POST",
    body: JSON.stringify({ profile_id: profileId, ready }),
  });
}

export async function decideMemberCharacter(
  roomId: number,
  memberId: number,
  profileId: number,
  approve: boolean
): Promise<RoomView> {
  return request<RoomView>(
    `/api/v1/rooms/${roomId}/members/${memberId}/${approve ? "approve" : "reject"}`,
    {
      method: "POST",
      body: JSON.stringify({ profile_id: profileId }),
    }
  );
}

export async function roomControl(
  roomId: number,
  action: "start" | "cancel" | "pause" | "resume" | "end",
  profileId: number
): Promise<RoomView> {
  return request<RoomView>(
    `/api/v1/rooms/${roomId}/${action}?profile_id=${profileId}`,
    { method: "POST" }
  );
}

export async function addAiMember(
  roomId: number,
  profileId: number,
  character?: { source: "pregen"; id: string }
): Promise<RoomView> {
  return request<RoomView>(`/api/v1/rooms/${roomId}/ai-members`, {
    method: "POST",
    body: JSON.stringify({ profile_id: profileId, character }),
  });
}

export async function regenerateAiMember(
  roomId: number,
  profileId: number,
  memberId: number
): Promise<RoomView> {
  return request<RoomView>(
    `/api/v1/rooms/${roomId}/ai-members/${memberId}/regenerate`,
    {
      method: "POST",
      body: JSON.stringify({ profile_id: profileId }),
    }
  );
}

export async function sendRoomChat(
  roomId: number,
  profileId: number,
  text: string
): Promise<RoomView> {
  return request<RoomView>(`/api/v1/rooms/${roomId}/chat`, {
    method: "POST",
    body: JSON.stringify({ profile_id: profileId, text }),
  });
}

export async function storyChat(
  roomId: number,
  profileId: number,
  messages: Array<{ role: string; content: string }>
): Promise<{ reply: string; brief: Record<string, unknown>; source?: string }> {
  return request(`/api/v1/rooms/${roomId}/story-chat`, {
    method: "POST",
    body: JSON.stringify({ profile_id: profileId, messages }),
  });
}

export async function publishRoom(
  roomId: number,
  profileId: number,
  brief: Record<string, unknown> | null
): Promise<RoomView> {
  return request<RoomView>(`/api/v1/rooms/${roomId}/publish`, {
    method: "POST",
    body: JSON.stringify({ profile_id: profileId, brief }),
  });
}

export async function generatePrepCharacter(
  roomId: number,
  profileId: number,
  prompt = ""
): Promise<{ item: PrepCharacter; items: PrepCharacter[] }> {
  return request(`/api/v1/rooms/${roomId}/prep-characters/generate`, {
    method: "POST",
    body: JSON.stringify({ profile_id: profileId, prompt }),
  });
}

export async function selectPrepCharacter(
  roomId: number,
  profileId: number,
  prepCharacterId: string
): Promise<RoomView> {
  return request(
    `/api/v1/rooms/${roomId}/prep-characters/${encodeURIComponent(
      prepCharacterId
    )}/select`,
    {
      method: "POST",
      body: JSON.stringify({ profile_id: profileId }),
    }
  );
}
