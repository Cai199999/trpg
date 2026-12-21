import { request, setToken } from "./http";
import type { AuthResponse, MeResponse, ModeSummary, Profile } from "./types";

export async function login(email: string, password: string): Promise<AuthResponse> {
  const data = await request<AuthResponse>("/api/v1/auth/login", {
    method: "POST",
    skipModeHeader: true,
    body: JSON.stringify({ email, password }),
  });
  setToken(data.token);
  return data;
}

export async function register(
  email: string,
  password: string,
  displayName: string
): Promise<AuthResponse> {
  const data = await request<AuthResponse>("/api/v1/auth/register", {
    method: "POST",
    skipModeHeader: true,
    body: JSON.stringify({ email, password, display_name: displayName }),
  });
  setToken(data.token);
  return data;
}

export async function demoLogin(): Promise<AuthResponse> {
  const data = await request<AuthResponse>("/api/v1/auth/demo", {
    method: "POST",
    skipModeHeader: true,
  });
  setToken(data.token);
  try {
    window.localStorage.setItem("trpg.demo", "1");
  } catch {
    /* ignore */
  }
  return data;
}

export async function fetchMe(): Promise<MeResponse> {
  return request<MeResponse>("/api/v1/me", { skipModeHeader: true });
}

export async function fetchModes(): Promise<ModeSummary[]> {
  const data = await request<{ items: ModeSummary[] }>("/api/v1/portal/modes", {
    skipModeHeader: true,
  });
  return data.items || [];
}

export async function selectMode(profile: Profile, mode: string): Promise<Profile> {
  const data = await request<Profile>("/api/v1/me/active-profile", {
    method: "POST",
    skipModeHeader: true,
    body: JSON.stringify({ profile_id: profile.id, mode }),
  });
  return { ...profile, ...data, slot: data.slot || mode, mode };
}
