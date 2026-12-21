import { request } from "./http";
import type { CreatedRoom, LobbyResponse, RoomView } from "./types";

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
