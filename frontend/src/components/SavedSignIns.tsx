import type { ChangeEvent, FormEvent } from "react";
import { useCallback, useEffect, useRef, useState } from "react";
import {
  checkSignIn,
  deleteSession,
  finishSignIn,
  importCookies,
  listSessions,
  reimportCookies,
  signInAgain,
  startSignIn,
  type BrowserSession,
} from "../api/sessions";
import { formatRelativeTime } from "../utils/format";

function statusText(session: BrowserSession): string {
  if (session.status === "capturing" || session.window_open) {
    return "Sign-in window open";
  }
  if (session.status === "verifying") {
    return "Checking sign-in…";
  }
  if (session.status === "expired") {
    return "Sign-in required";
  }
  if (session.signed_in_confirmed === null) {
    return "Opens, not confirmed";
  }
  return "Signed in";
}

function statusTone(session: BrowserSession, open: boolean): string {
  if (open) {
    return "capturing";
  }
  if (session.status === "active" && session.signed_in_confirmed === null) {
    return "unconfirmed";
  }
  return session.status;
}

/** Who is signed in, or what Sentinel confirmed when the site does not say. */
function accountLine(session: BrowserSession): string | null {
  if (session.status !== "active") {
    return null;
  }
  if (session.account) {
    return `Signed in as ${session.account}`;
  }
  if (session.signed_in_confirmed) {
    return session.page_title
      ? `Confirmed signed in by opening “${session.page_title}”. This site does not show which account.`
      : "Confirmed signed in. This site does not show which account.";
  }
  // Not confirmed: the notice below explains why.
  return null;
}

function readFile(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result ?? ""));
    reader.onerror = () => reject(new Error("Could not read the file."));
    reader.readAsText(file);
  });
}

export function SavedSignIns() {
  const [sessions, setSessions] = useState<BrowserSession[]>([]);
  const [interactive, setInteractive] = useState(true);
  const [loaded, setLoaded] = useState(false);
  const [url, setUrl] = useState("");
  const [label, setLabel] = useState("");
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const importTarget = useRef<string | null>(null);
  const fileInput = useRef<HTMLInputElement | null>(null);

  const refresh = useCallback(async () => {
    try {
      const result = await listSessions();
      setSessions(result.sessions);
      setInteractive(result.interactive_login);
      setLoaded(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load saved sign-ins.");
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const anyOpen = sessions.some(
    (session) =>
      session.status === "capturing" ||
      session.status === "verifying" ||
      session.window_open,
  );
  useEffect(() => {
    if (!anyOpen) {
      return;
    }
    const timer = window.setInterval(() => void refresh(), 3000);
    return () => window.clearInterval(timer);
  }, [anyOpen, refresh]);

  async function run(id: string | null, action: () => Promise<unknown>, done?: string) {
    setBusyId(id ?? "new");
    setError(null);
    setNotice(null);
    try {
      await action();
      if (done) {
        setNotice(done);
      }
      await refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "The request failed.");
    } finally {
      setBusyId(null);
    }
  }

  function validUrl(): boolean {
    try {
      const parsed = new URL(url.trim());
      if (parsed.protocol === "http:" || parsed.protocol === "https:") {
        return true;
      }
    } catch {
      // fall through
    }
    setError("Enter the http:// or https:// address of the page you want to sign in to.");
    return false;
  }

  function handleOpenWindow(event: FormEvent) {
    event.preventDefault();
    if (!validUrl()) {
      return;
    }
    void run(
      null,
      async () => {
        await startSignIn(url.trim(), label.trim());
        setUrl("");
        setLabel("");
      },
      "A browser window opened on this computer. Sign in there, then press \"I've signed in\".",
    );
  }

  function chooseImport(target: string | null) {
    if (target === null && !validUrl()) {
      return;
    }
    importTarget.current = target;
    fileInput.current?.click();
  }

  async function handleFile(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) {
      return;
    }
    const target = importTarget.current;
    await run(
      target,
      async () => {
        const content = await readFile(file);
        if (target) {
          await reimportCookies(target, content);
        } else {
          await importCookies(url.trim(), label.trim(), content);
          setUrl("");
          setLabel("");
        }
      },
      "Cookies imported. Monitors using this sign-in will resume on their next check.",
    );
  }

  return (
    <div className="section">
      <article className="integration-card signins-card">
        <div className="integration-copy">
          <p className="integration-name">Saved sign-ins</p>
          <p className="muted">
            Monitor pages that need a login. You sign in yourself in a browser
            window Sentinel opens; Sentinel keeps only the session cookies,
            encrypted. It never stores or types your password and never solves
            a CAPTCHA or one-time code.
          </p>
          <p className="muted">
            Text from signed-in pages is sent to the AI model to judge changes,
            like any other monitored page.
          </p>

          <form className="form-card signin-form" onSubmit={handleOpenWindow}>
            <label htmlFor="signin-url">Page you want to monitor</label>
            <input
              id="signin-url"
              type="url"
              value={url}
              onChange={(event) => setUrl(event.target.value)}
              placeholder="https://portal.example.edu/notices"
            />
            <label htmlFor="signin-label">Name (optional)</label>
            <input
              id="signin-label"
              value={label}
              onChange={(event) => setLabel(event.target.value)}
              placeholder="College portal"
            />
            <div className="actions">
              <button
                className="primary"
                type="submit"
                disabled={busyId !== null || !interactive}
                title={
                  interactive
                    ? undefined
                    : "Opening a sign-in window is turned off on this server."
                }
              >
                Open sign-in window
              </button>
              <button
                className="secondary"
                type="button"
                disabled={busyId !== null}
                onClick={() => chooseImport(null)}
              >
                Import cookies file
              </button>
            </div>
            <p className="form-hint signin-hint">
              Enter the page you want to monitor once you are signed in, not the
              login page. After you press &quot;I&apos;ve signed in&quot;, Sentinel
              opens that page with your session to confirm it works and to see
              which account it is. If a site refuses to sign in inside
              Sentinel&apos;s window (Google sometimes does), export that
              site&apos;s cookies from your own browser with a cookie-export
              extension and import the file.
            </p>
          </form>
          <input
            ref={fileInput}
            type="file"
            accept=".txt,.json,text/plain,application/json"
            hidden
            onChange={(event) => void handleFile(event)}
          />

          {error ? <p className="notice">{error}</p> : null}
          {notice ? <p className="muted">{notice}</p> : null}

          {loaded && sessions.length === 0 ? (
            <p className="muted">No saved sign-ins yet.</p>
          ) : null}
          {sessions.length > 0 ? (
            <ul className="signin-list">
              {sessions.map((session) => {
                const open = session.status === "capturing" || session.window_open;
                const checking = session.status === "verifying";
                const busy = busyId === session.id || checking;
                const account = accountLine(session);
                return (
                  <li key={session.id} className="signin-row">
                    <div className="signin-copy">
                      <p className="signin-title">
                        {session.label}{" "}
                        <span className={`signin-status signin-${statusTone(session, open)}`}>
                          {statusText(session)}
                        </span>
                      </p>
                      {account ? <p className="signin-account">{account}</p> : null}
                      <p className="muted">
                        {session.site_origin} · {session.monitor_count} monitor
                        {session.monitor_count === 1 ? "" : "s"}
                        {session.last_used_at
                          ? ` · last used ${formatRelativeTime(session.last_used_at)}`
                          : ""}
                      </p>
                      {session.message && !open && !checking ? (
                        <p className="notice">{session.message}</p>
                      ) : null}
                    </div>
                    <div className="actions">
                      {open ? (
                        <button
                          className="primary"
                          type="button"
                          disabled={busy}
                          onClick={() =>
                            void run(
                              session.id,
                              () => finishSignIn(session.id),
                              "Sign-in saved.",
                            )
                          }
                        >
                          I&apos;ve signed in
                        </button>
                      ) : (
                        <>
                          {session.status === "expired" && session.cookie_count > 0 ? (
                            <button
                              className="secondary"
                              type="button"
                              disabled={busy || busyId !== null}
                              onClick={() =>
                                void run(
                                  session.id,
                                  () => checkSignIn(session.id),
                                  "Checking the sign-in by opening the page with it…",
                                )
                              }
                            >
                              Check sign-in
                            </button>
                          ) : null}
                        <button
                          className={session.status === "expired" ? "primary" : "secondary"}
                          type="button"
                          disabled={busy || busyId !== null || !interactive}
                          onClick={() =>
                            void run(
                              session.id,
                              () => signInAgain(session.id),
                              "A browser window opened. Sign in there, then press \"I've signed in\".",
                            )
                          }
                        >
                          Sign in again
                        </button>
                        </>
                      )}
                      <button
                        className="secondary"
                        type="button"
                        disabled={busy || open}
                        onClick={() => chooseImport(session.id)}
                      >
                        Import cookies
                      </button>
                      <button
                        className="danger"
                        type="button"
                        disabled={busy || open}
                        onClick={() => void run(session.id, () => deleteSession(session.id), "Sign-in removed.")}
                      >
                        Remove
                      </button>
                    </div>
                  </li>
                );
              })}
            </ul>
          ) : null}
        </div>
      </article>
    </div>
  );
}
