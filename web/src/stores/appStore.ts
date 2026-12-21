import { create } from "zustand";
import { clearToken, getToken, setApiMode, setToken } from "../api/http";
import {
  demoLogin,
  fetchMe,
  fetchModes,
  login,
  register,
  selectMode,
} from "../api/auth";
import type { ModeSummary, Profile, User } from "../api/types";

interface AppState {
  token: string;
  user: User | null;
  profiles: Profile[];
  activeProfile: Profile | null;
  modeSummaries: ModeSummary[];
  bootstrapped: boolean;
  loading: boolean;
  error: string;
  bootstrap: () => Promise<void>;
  loginWithPassword: (email: string, password: string) => Promise<void>;
  registerAccount: (email: string, password: string, name: string) => Promise<void>;
  loginDemo: () => Promise<void>;
  refreshModes: () => Promise<void>;
  chooseMode: (summary: ModeSummary) => Promise<void>;
  logout: () => void;
  clearError: () => void;
}

function initialToken(): string {
  return getToken();
}

export const useAppStore = create<AppState>((set, get) => ({
  token: initialToken(),
  user: null,
  profiles: [],
  activeProfile: null,
  modeSummaries: [],
  bootstrapped: false,
  loading: false,
  error: "",

  bootstrap: async () => {
    const token = get().token;
    if (!token) {
      set({ bootstrapped: true });
      return;
    }
    set({ loading: true, error: "" });
    try {
      const me = await fetchMe();
      const profile = me.active_profile || null;
      if (profile?.slot) setApiMode(profile.slot);
      set({
        user: me.user,
        profiles: me.profiles || [],
        activeProfile: profile,
        bootstrapped: true,
        loading: false,
      });
      await get().refreshModes();
    } catch (error) {
      clearToken();
      set({
        token: "",
        user: null,
        profiles: [],
        activeProfile: null,
        bootstrapped: true,
        loading: false,
        error: error instanceof Error ? error.message : "登录已失效",
      });
    }
  },

  loginWithPassword: async (email, password) => {
    set({ loading: true, error: "" });
    try {
      const data = await login(email, password);
      set({
        token: data.token,
        user: data.user,
        profiles: data.profiles || [],
        activeProfile: null,
        loading: false,
      });
      await get().refreshModes();
    } catch (error) {
      set({ loading: false, error: error instanceof Error ? error.message : "登录失败" });
      throw error;
    }
  },

  registerAccount: async (email, password, name) => {
    set({ loading: true, error: "" });
    try {
      const data = await register(email, password, name);
      set({
        token: data.token,
        user: data.user,
        profiles: data.profiles || [],
        activeProfile: null,
        loading: false,
      });
      await get().refreshModes();
    } catch (error) {
      set({ loading: false, error: error instanceof Error ? error.message : "注册失败" });
      throw error;
    }
  },

  loginDemo: async () => {
    set({ loading: true, error: "" });
    try {
      const data = await demoLogin();
      set({
        token: data.token,
        user: data.user,
        profiles: data.profiles || [],
        activeProfile: null,
        loading: false,
      });
      await get().refreshModes();
    } catch (error) {
      set({ loading: false, error: error instanceof Error ? error.message : "Demo 登录失败" });
      throw error;
    }
  },

  refreshModes: async () => {
    try {
      const items = await fetchModes();
      set({ modeSummaries: items });
    } catch {
      // 直连单模式服务时没有 portal 聚合接口，退回本地档案列表。
      const profiles = get().profiles;
      set({
        modeSummaries: profiles.map((profile) => ({
          mode: profile.slot,
          available: true,
          profile,
          character_count: 0,
          last_adventure: null,
          error: null,
        })),
      });
    }
  },

  chooseMode: async (summary) => {
    if (!summary.profile || !summary.available) return;
    set({ loading: true, error: "" });
    try {
      setApiMode(summary.mode);
      const profile = await selectMode(summary.profile, summary.mode);
      set({ activeProfile: profile, loading: false });
    } catch (error) {
      set({ loading: false, error: error instanceof Error ? error.message : "进入模式失败" });
      throw error;
    }
  },

  logout: () => {
    clearToken();
    setApiMode("");
    set({
      token: "",
      user: null,
      profiles: [],
      activeProfile: null,
      modeSummaries: [],
      bootstrapped: true,
      error: "",
    });
  },

  clearError: () => set({ error: "" }),
}));

export function restoreApiMode(profile: Profile | null): void {
  if (profile?.slot) setApiMode(profile.slot);
}

export function persistToken(token: string): void {
  setToken(token);
}
