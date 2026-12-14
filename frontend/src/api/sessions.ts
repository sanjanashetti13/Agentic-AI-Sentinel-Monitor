import { request } from "./client";

export type BrowserSession = {
  id: string;
  label: string;
  site_origin: string;
  start_url: string;
  status: "active" | "expired" | "capturing" | "verifying";
  message: string | null;
  created_at: string;
  last_used_at: string | null;
  last_refreshed_at: string | null;
  expired_at: string | null;
  /** Who the signed-in page says it is (an email or name), when it says. */
  account: string | null;
  /** The page Sentinel opened to confirm the sign-in works. */
  page_title: string | null;
  verified_at: string | null;
  /** true: confirmed signed in. null: opens, but looks the same for everyone. */
  signed_in_confirmed: boolean | null;
  cookie_count: number;
  monitor_count: number;
  window_open: boolean;
};

export type BrowserSessionList = {
  sessions: BrowserSession[];
  interactive_login: boolean;
};

export function listSessions(): Promise<BrowserSessionList> {
  return request<BrowserSessionList>("/api/sessions");
}

export function startSignIn(url: string, label: string): Promise<BrowserSession> {
  return request<BrowserSession>("/api/sessions/login", {
    method: "POST",
    body: JSON.stringify({ url, label }),
  });
}

export function signInAgain(id: string): Promise<BrowserSession> {
  return request<BrowserSession>(`/api/sessions/${id}/relogin`, { method: "POST" });
}

export function finishSignIn(id: string): Promise<BrowserSession> {
  return request<BrowserSession>(`/api/sessions/${id}/done`, { method: "POST" });
}

export function checkSignIn(id: string): Promise<BrowserSession> {
  return request<BrowserSession>(`/api/sessions/${id}/verify`, { method: "POST" });
}

export function importCookies(
  url: string,
  label: string,
  content: string,
): Promise<BrowserSession> {
  return request<BrowserSession>("/api/sessions/import", {
    method: "POST",
    body: JSON.stringify({ url, label, content }),
  });
}

export function reimportCookies(id: string, content: string): Promise<BrowserSession> {
  return request<BrowserSession>(`/api/sessions/${id}/import`, {
    method: "POST",
    body: JSON.stringify({ content }),
  });
}

export function deleteSession(id: string): Promise<void> {
  return request<void>(`/api/sessions/${id}`, { method: "DELETE" });
}

/** The saved sign-in whose site matches a page address, if any. */
export function sessionForUrl(
  sessions: BrowserSession[],
  url: string,
): BrowserSession | undefined {
  let origin: string;
  try {
    origin = new URL(url).origin.toLowerCase();
  } catch {
    return undefined;
  }
  return sessions.find((session) => session.site_origin === origin);
}
