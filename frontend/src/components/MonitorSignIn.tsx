import { useEffect, useState } from "react";
import { listSessions, signInAgain, type BrowserSession } from "../api/sessions";

/** The saved sign-in a monitor uses, as rows of the details list. */
export function MonitorSignIn({ sessionId }: { sessionId: string }) {
  const [session, setSession] = useState<BrowserSession | null | undefined>(undefined);
  const [message, setMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let cancelled = false;
    listSessions()
      .then((result) => {
        if (!cancelled) {
          setSession(result.sessions.find((item) => item.id === sessionId) ?? null);
        }
      })
      .catch(() => {
        if (!cancelled) {
          setSession(null);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [sessionId]);

  async function handleSignIn() {
    setBusy(true);
    setMessage(null);
    try {
      const updated = await signInAgain(sessionId);
      setSession(updated);
      setMessage(
        "A browser window opened on this computer. Sign in there, then press \"I've signed in\" on the Integrations page.",
      );
    } catch (err) {
      setMessage(err instanceof Error ? err.message : "Could not open the sign-in window.");
    } finally {
      setBusy(false);
    }
  }

  if (session === undefined) {
    return null;
  }
  return (
    <>
      <dt>Signed in with</dt>
      <dd>
        {session ? (
          <>
            {session.label} · {session.site_origin}
            {session.status === "expired" ? (
              <>
                {" · "}
                <strong>Sign-in required</strong>. Checks are paused.{" "}
                <button
                  className="primary"
                  type="button"
                  disabled={busy}
                  onClick={() => void handleSignIn()}
                >
                  Sign in again
                </button>
              </>
            ) : session.status === "capturing" ? (
              " · Sign-in window open"
            ) : (
              session.signed_in_confirmed === null
                ? " · Opens, but not confirmed signed in"
                : ` · Signed in${session.account ? ` as ${session.account}` : ""}`
            )}
          </>
        ) : (
          "This saved sign-in was removed."
        )}
        {message ? <p className="muted">{message}</p> : null}
      </dd>
    </>
  );
}
