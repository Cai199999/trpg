export interface User {
  id: number;
  public_id?: string;
  display_name: string;
  avatar_url?: string | null;
  email?: string;
}

export interface Profile {
  id: number;
  slot: string;
  family?: string;
  display_name: string;
  avatar_url?: string | null;
  preferences?: Record<string, unknown>;
  status?: string;
  mode?: string;
}

export interface AuthResponse {
  token: string;
  user: User;
  profiles?: Profile[];
  mode_profiles?: Record<string, Profile>;
}

export interface MeResponse {
  user: User;
  active_profile: Profile | null;
  profiles: Profile[];
}

export interface ModeSummary {
  mode: string;
  available: boolean;
  profile: Profile | null;
  character_count?: number;
  last_adventure?: { title?: string } | null;
  error?: string | null;
}

export interface PregenPreview {
  id: string;
  name: string;
  avatar?: string;
  occupation?: string;
  background?: string;
}

export interface OfficialPreset {
  id: string;
  title: string;
  premise?: string;
  duration_min?: number;
  preset_tier?: string;
  content_pack_id?: string;
  content_pack_version?: string;
  pregens?: PregenPreview[];
}

export interface RoomSummary {
  id: number;
  code: string;
  title: string;
  status: string;
  visibility?: string;
  member_count: number;
  max_players: number;
  host_name?: string;
  tags?: string[];
  mine?: boolean;
  joined?: boolean;
}

export interface LobbyResponse {
  profile: Profile;
  lobby: {
    mode: string;
    title: string;
    background?: string;
    tags?: string[];
    features?: Record<string, boolean>;
    official_presets?: OfficialPreset[];
    rooms?: RoomSummary[];
    ruleset?: { id?: string; name?: string; version?: string };
    content_pack?: { id?: string; version?: string };
    tag_catalog?: Record<string, unknown>;
    graveyard?: unknown[];
  };
}

export interface CreatedRoom {
  session_id: number;
  title?: string;
  status?: string;
  dm_mode?: boolean;
  state?: Record<string, unknown>;
}

export interface RoomView {
  session_id: number;
  title: string;
  status: string;
  dm_mode?: boolean;
  clock_min?: number;
  target_min?: number;
  members?: Array<{
    member_id: number;
    display_name?: string;
    role?: string;
    ready?: boolean;
    is_ai?: boolean;
  }>;
  state?: Record<string, unknown>;
}
