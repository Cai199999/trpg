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
    tag_catalog?: {
      catalog?: Record<string, Array<{ id: string; label: string; prompt?: string }>>;
      categories?: Array<{ id: string; label: string }>;
    };
    graveyard?: unknown[];
  };
}

export interface CreatedRoom {
  session_id: number;
  title?: string;
  status?: string;
  dm_mode?: boolean;
  play_mode?: string;
  state?: Record<string, unknown>;
}

export interface PrepCharacter {
  id: string;
  name: string;
  occupation?: string;
  story?: string;
  has_secret?: boolean;
  secret_line?: string;
  secret_visible?: boolean;
  selected_by_profile_id?: number | null;
  source?: string;
  created_at?: string;
}

export interface CharacterSummary {
  id: number;
  name: string;
  ruleset_id?: string;
  ruleset_version?: string;
  occupation?: string;
  background?: string;
  avatar?: string;
}

export interface RoomMessage {
  id: number;
  role: string;
  kind: string;
  text: string;
  created_at?: string;
  payload?: Record<string, any>;
}

export interface RoomMemberView {
  member_id: number;
  profile_id?: number | null;
  display_name?: string;
  avatar_url?: string | null;
  role?: string;
  is_gm?: boolean;
  seat_no?: number;
  ready?: boolean;
  is_ai?: boolean;
  status?: string;
  character_name?: string;
  character_avatar?: string | null;
  character_occupation?: string;
  character_summary?: string;
  character_theme_color?: string;
  character_hidden?: boolean;
  approval_status?: string | null;
  story_injection?: string | null;
  pending_character?: boolean;
  pending_character_label?: string;
  character_preset?: boolean;
  character_regeneratable?: boolean;
}

export interface MapTokenView {
  id: string;
  name: string;
  position?: string;
  visible?: boolean;
  x?: number | null;
  y?: number | null;
  kind?: string;
  avatar_url?: string | null;
}

export interface MapZoneView {
  id: string;
  name: string;
  kind?: string;
  visible?: boolean;
  space?: { x?: number; z?: number; width?: number; depth?: number; height?: number } | null;
}

export interface MapViewData {
  zones?: MapZoneView[];
  tokens?: MapTokenView[];
  mode?: string;
  grid?: { width?: number; height?: number; cell_ft?: number } | null;
  scene_id?: string | null;
  scene_name?: string | null;
  space?: Record<string, unknown> | null;
}

export interface CharacterViewData {
  name: string;
  hp: number;
  max_hp: number;
  sanity: number;
  max_sanity: number;
  attributes: Record<string, number>;
  skills: Record<string, number>;
  inventory: string[];
  story: string;
  avatar?: string | null;
}

export interface SplitSceneView {
  scene_id: string;
  scene_name?: string;
  node_title?: string;
  joined?: boolean;
  participants?: Array<{ name?: string; [key: string]: unknown }>;
}

export interface RoomView {
  session_id: number;
  title: string;
  status: string;
  dm_mode?: boolean;
  clock_min?: number;
  target_min?: number;
  current_member_id?: number | null;
  members?: RoomMemberView[];
  state?: Record<string, unknown>;
  module?: {
    id?: string;
    title?: string;
    preset_tier?: string;
    content_pack_id?: string;
    content_pack_version?: string;
  };
  ruleset?: { id?: string; name?: string; version?: string };
  messages?: RoomMessage[];
  max_players?: number;
  min_players?: number;
  last_seq?: number;
  ended?: boolean;
  ending?: string | null;
  elapsed_sec?: number;
  question?: {
    id: string;
    question?: string;
    options?: string[];
  } | null;
  secret_thread?: {
    id: string;
    question?: string;
    options?: string[];
    suggested?: string;
    status?: string;
  } | null;
  self_status?: {
    hp?: number;
    max_hp?: number;
    conditions?: string[];
    first_aid_used?: boolean;
    lifecycle_status?: string;
    [key: string]: any;
  } | null;
  character?: CharacterViewData;
  character_panel?: {
    title?: string;
    sections?: Array<{
      title?: string;
      kind?: string;
      rows?: Array<{ label?: string; value?: unknown; id?: string }>;
      fields?: Array<{
        id?: string;
        label?: string;
        kind?: string;
        value?: unknown;
        max_value?: number;
        unit?: string;
      }>;
    }>;
  } | null;
  map?: MapViewData | null;
  narration_nouns?: string[];
}
