export const TOKEN_KEY = "trpg.auth.token";
export const DEMO_KEY = "trpg.demo";

let activeMode = "";
let unauthorizedHandler: (() => void) | null = null;

export function setApiMode(mode: string): void {
  activeMode = String(mode || "").trim();
}

export function getApiMode(): string {
  return activeMode;
}

export function onUnauthorized(handler: (() => void) | null): void {
  unauthorizedHandler = handler;
}

export function getToken(): string {
  try {
    return window.localStorage.getItem(TOKEN_KEY) || "";
  } catch {
    return "";
  }
}

export function isDemoMode(): boolean {
  try {
    return window.localStorage.getItem(DEMO_KEY) === "1";
  } catch {
    return false;
  }
}

export function setToken(token: string): void {
  try {
    window.localStorage.setItem(TOKEN_KEY, token);
  } catch {
    /* ignore storage errors */
  }
}

export function clearToken(): void {
  try {
    window.localStorage.removeItem(TOKEN_KEY);
    window.localStorage.removeItem(DEMO_KEY);
  } catch {
    /* ignore storage errors */
  }
}

export class ApiError extends Error {
  code: string;
  status: number;

  constructor(message: string, status = 0, code = "") {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
  }
}

type RequestOptions = RequestInit & { skipModeHeader?: boolean };

export async function request<T>(
  url: string,
  options: RequestOptions = {}
): Promise<T> {
  const { skipModeHeader = false, headers: inputHeaders, ...rest } = options;
  const headers = new Headers(inputHeaders || {});
  const token = getToken();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  if (activeMode && !skipModeHeader && !url.startsWith("/api/v1/auth")) {
    headers.set("X-Mode", activeMode);
  }
  if (rest.body && typeof rest.body === "string" && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  let response: Response;
  try {
    response = await fetch(url, { ...rest, headers });
  } catch (error) {
    throw new ApiError(
      `网络请求失败：${error instanceof Error ? error.message : String(error)}`
    );
  }
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const errorPayload = (data as { error?: { code?: string; message?: string } })
      ?.error;
    const message =
      errorPayload?.message || `请求失败：${response.status}`;
    if (response.status === 401 && unauthorizedHandler) unauthorizedHandler();
    throw new ApiError(message, response.status, errorPayload?.code || "");
  }
  return data as T;
}
