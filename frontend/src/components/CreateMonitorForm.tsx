import type { FormEvent } from "react";
import { useEffect, useState } from "react";
import { createMonitor, updateMonitor } from "../api/monitors";
import { listSessions, sessionForUrl, type BrowserSession } from "../api/sessions";
import type { Monitor } from "../types";
import {
  CHECK_INTERVAL_OPTIONS,
  DEMO_GOAL,
  DEMO_URL,
  validateMonitorInput,
} from "../utils/format";

type CreateMonitorFormProps = {
  onCreated: (monitor: Monitor) => void;
  onCancel: () => void;
};

export function CreateMonitorForm({
  onCreated,
  onCancel,
}: CreateMonitorFormProps) {
  const [goal, setGoal] = useState("");
  const [url, setUrl] = useState("");
  const [interval, setInterval] = useState<number | null>(null);
  const [enabled, setEnabled] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [sessions, setSessions] = useState<BrowserSession[]>([]);
  const [sessionId, setSessionId] = useState("");
  const [sessionTouched, setSessionTouched] = useState(false);

  useEffect(() => {
    listSessions()
      .then((result) => setSessions(result.sessions))
      .catch(() => setSessions([]));
  }, []);

  // Suggest the saved sign-in for the same site until the user picks one.
  useEffect(() => {
    if (sessionTouched) {
      return;
    }
    setSessionId(sessionForUrl(sessions, url.trim())?.id ?? "");
  }, [url, sessions, sessionTouched]);

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    const validation = validateMonitorInput(goal, url);
    if (validation) {
      setError(validation);
      return;
    }
    setError(null);
    setSaving(true);
    try {
      let created = await createMonitor({
        goal: goal.trim(),
        url: url.trim(),
        check_interval_seconds: interval,
        session_id: sessionId || null,
      });
      if (!enabled) {
        created = await updateMonitor(created.id, { enabled: false });
      }
      setGoal("");
      setUrl("");
      setInterval(null);
      setEnabled(true);
      setSessionId("");
      setSessionTouched(false);
      onCreated(created);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not create monitor.");
    } finally {
      setSaving(false);
    }
  }

  return (
    <form className="form-card" onSubmit={handleSubmit}>
      <label htmlFor="url">Source URL</label>
      <input
        id="url"
        type="url"
        value={url}
        onChange={(event) => setUrl(event.target.value)}
        placeholder={DEMO_URL}
        required
      />

      <label htmlFor="goal">Monitoring goal (optional)</label>
      <textarea
        id="goal"
        rows={2}
        value={goal}
        onChange={(event) => setGoal(event.target.value)}
        placeholder={DEMO_GOAL}
        aria-describedby="goal-hint"
      />
      <p id="goal-hint" className="form-hint">
        Leave blank to be told about any meaningful change to the page&apos;s main
        content. A specific goal gives fewer, more useful alerts.
      </p>

      <label htmlFor="interval">Check frequency</label>
      <select
        id="interval"
        value={interval === null ? "" : String(interval)}
        onChange={(event) =>
          setInterval(event.target.value ? Number(event.target.value) : null)
        }
      >
        {CHECK_INTERVAL_OPTIONS.map((option) => (
          <option key={option.label} value={option.value === null ? "" : String(option.value)}>
            {option.label}
          </option>
        ))}
      </select>

      <label htmlFor="session">Saved sign-in</label>
      <select
        id="session"
        value={sessionId}
        onChange={(event) => {
          setSessionTouched(true);
          setSessionId(event.target.value);
        }}
        aria-describedby="session-hint"
      >
        <option value="">None (public page)</option>
        {sessions.map((session) => (
          <option key={session.id} value={session.id}>
            {session.label} · {session.site_origin}
            {session.status === "expired" ? " (sign-in required)" : ""}
          </option>
        ))}
      </select>
      <p id="session-hint" className="form-hint">
        {sessions.length === 0
          ? "For pages behind a login, add a saved sign-in on the Integrations page first."
          : "Pages behind a login are opened with this sign-in. Checks default to every 15 minutes."}
      </p>

      <label className="form-check">
        <input
          type="checkbox"
          checked={enabled}
          onChange={(event) => setEnabled(event.target.checked)}
        />
        Enabled
      </label>

      {error ? <p className="error">{error}</p> : null}

      <div className="actions">
        <button className="primary" type="submit" disabled={saving}>
          {saving ? "Creating..." : "Create Monitor"}
        </button>
        <button
          className="secondary"
          type="button"
          onClick={() => {
            setGoal(DEMO_GOAL);
            setUrl(DEMO_URL);
            setInterval(null);
            setEnabled(true);
            setError(null);
          }}
        >
          Use demo values
        </button>
        <button className="secondary" type="button" onClick={onCancel}>
          Cancel
        </button>
      </div>
    </form>
  );
}
