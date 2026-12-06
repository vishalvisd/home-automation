import { useEffect, useState } from "react";
import { KeyRound, ShieldCheck, ShieldOff } from "lucide-react";

import {
  answerAdminPassword,
  askAdminPassword,
  cancelAdminPassword,
  changeAdminPassword,
  closeSetForm,
  createAdminPassword,
  loadAdminState,
  openSetForm,
  switchOffAdminMode,
  useAdmin,
} from "../services/adminApi";


const INPUT =
  "mt-3 w-full rounded-xl border border-coffee/30 bg-ivory px-3 py-2 text-sm";

const MAIN_BUTTON =
  "rounded-xl bg-coffee px-4 py-2 text-sm font-semibold text-white disabled:opacity-50";

const QUIET_BUTTON =
  "rounded-xl bg-coffee/10 px-4 py-2 text-sm font-semibold text-slate-700";


// A form over the page. Its own markup, not the browser's prompt():
// the Android app's window does not show those.
function Dialog({ title, children, onSubmit }) {
  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4"
      role="dialog"
      aria-modal="true"
      aria-label={title}
    >
      <form
        onSubmit={onSubmit}
        className="w-full max-w-sm rounded-2xl border border-coffee/15 bg-ivory p-5 shadow-xl"
      >
        <div className="flex items-center gap-2 font-semibold text-slate-900">
          <KeyRound size={17} />
          {title}
        </div>

        {children}
      </form>
    </div>
  );
}


// Asked when a button needs the admin password, and by the "Admin
// mode" button itself.
function AskDialog({ forMode }) {
  const [typed, setTyped] = useState("");
  const [keep, setKeep] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  async function submit(event) {
    event.preventDefault();
    setBusy(true);
    setError(null);

    try {
      await answerAdminPassword(typed, forMode || keep);
    } catch (requestError) {
      setError(
        requestError.status === 401
          ? "Wrong password."
          : requestError.message,
      );
      setBusy(false);
    }
  }

  return (
    <Dialog title="Admin password" onSubmit={submit}>
      <p className="mt-2 text-sm text-slate-600">
        {forMode
          ? "With admin mode on, the buttons stop asking for the password until this page is closed."
          : "This asks for the admin password: it changes something, or it is a long download."}
      </p>

      <input
        type="password"
        value={typed}
        onChange={(event) => setTyped(event.target.value)}
        placeholder="Admin password"
        autoComplete="off"
        autoFocus
        className={INPUT}
      />

      {!forMode && (
        <label className="mt-3 flex items-center gap-2 text-sm text-slate-700">
          <input
            type="checkbox"
            checked={keep}
            onChange={(event) => setKeep(event.target.checked)}
          />
          Switch admin mode on, so it does not ask again
        </label>
      )}

      {error && <p className="mt-3 text-sm text-red-700">{error}</p>}

      <div className="mt-4 flex gap-2">
        <button
          type="submit"
          disabled={busy || typed.length === 0}
          className={MAIN_BUTTON}
        >
          {busy ? "Checking…" : "OK"}
        </button>

        <button
          type="button"
          onClick={cancelAdminPassword}
          className={QUIET_BUTTON}
        >
          Cancel
        </button>
      </div>
    </Dialog>
  );
}


// Shown when no admin password exists yet: the first visit sets it.
function SetDialog() {
  const [typed, setTyped] = useState("");
  const [typedAgain, setTypedAgain] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  async function submit(event) {
    event.preventDefault();

    if (typed !== typedAgain) {
      setError("The two passwords are not the same.");
      return;
    }

    setBusy(true);
    setError(null);

    try {
      await createAdminPassword(typed);
    } catch (requestError) {
      setError(requestError.message);
      setBusy(false);
    }
  }

  return (
    <Dialog title="Set the admin password" onSubmit={submit}>
      <p className="mt-2 text-sm text-slate-600">
        Every button that changes something (relays, recording,
        settings, automations) asks for this password. None is set
        yet: choose one now. Until then those buttons do nothing.
      </p>

      <input
        type="password"
        value={typed}
        onChange={(event) => setTyped(event.target.value)}
        placeholder="Admin password"
        autoComplete="new-password"
        autoFocus
        className={INPUT}
      />

      <input
        type="password"
        value={typedAgain}
        onChange={(event) => setTypedAgain(event.target.value)}
        placeholder="The same password again"
        autoComplete="new-password"
        className={INPUT}
      />

      {error && <p className="mt-3 text-sm text-red-700">{error}</p>}

      <div className="mt-4 flex gap-2">
        <button
          type="submit"
          disabled={busy || typed.length === 0}
          className={MAIN_BUTTON}
        >
          Set password
        </button>

        <button type="button" onClick={closeSetForm} className={QUIET_BUTTON}>
          Not now
        </button>
      </div>
    </Dialog>
  );
}


// Present password and the new one twice. Used here for the admin
// password and by the "Over" tab for its own.
export function ChangePasswordDialog({ title, word, change, help, onClose }) {
  const [current, setCurrent] = useState("");
  const [typed, setTyped] = useState("");
  const [typedAgain, setTypedAgain] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [done, setDone] = useState(false);

  async function submit(event) {
    event.preventDefault();

    if (typed !== typedAgain) {
      setError(`The two new ${word}s are not the same.`);
      return;
    }

    setBusy(true);
    setError(null);

    try {
      await change(current, typed);
      setDone(true);
    } catch (requestError) {
      setError(requestError.message);
    } finally {
      setBusy(false);
    }
  }

  if (done) {
    return (
      <Dialog title={title} onSubmit={(event) => event.preventDefault()}>
        <p className="mt-2 text-sm text-emerald-700">
          Changed. The new {word} is in use from now on.
        </p>

        <div className="mt-4">
          <button type="button" onClick={onClose} className={MAIN_BUTTON}>
            Close
          </button>
        </div>
      </Dialog>
    );
  }

  return (
    <Dialog title={title} onSubmit={submit}>
      <input
        type="password"
        value={current}
        onChange={(event) => setCurrent(event.target.value)}
        placeholder={`Present ${word}`}
        autoComplete="off"
        autoFocus
        className={INPUT}
      />

      <input
        type="password"
        value={typed}
        onChange={(event) => setTyped(event.target.value)}
        placeholder={`New ${word}`}
        autoComplete="new-password"
        className={INPUT}
      />

      <input
        type="password"
        value={typedAgain}
        onChange={(event) => setTypedAgain(event.target.value)}
        placeholder={`The new ${word} again`}
        autoComplete="new-password"
        className={INPUT}
      />

      {error && <p className="mt-3 text-sm text-red-700">{error}</p>}

      <div className="mt-4 flex gap-2">
        <button
          type="submit"
          disabled={busy || current.length === 0 || typed.length === 0}
          className={MAIN_BUTTON}
        >
          {busy ? "Checking…" : "Change"}
        </button>

        <button type="button" onClick={onClose} className={QUIET_BUTTON}>
          Cancel
        </button>
      </div>

      <p className="mt-4 text-xs text-slate-500">{help}</p>
    </Dialog>
  );
}


// The admin mode switch under the banner, and the password forms.
export default function AdminGate() {
  const admin = useAdmin();
  const [changing, setChanging] = useState(false);

  useEffect(() => {
    // The first visit sets the password: ask as soon as the page
    // knows that none exists.
    loadAdminState();
  }, []);

  useEffect(() => {
    if (admin.set === false) {
      openSetForm();
    }
  }, [admin.set]);

  return (
    <>
      <div className="mt-3 flex flex-wrap items-center justify-end gap-2 text-xs">
        {admin.set === false && (
          <button
            type="button"
            onClick={openSetForm}
            className="flex items-center gap-1.5 rounded-full bg-amber-100 px-3 py-1.5 font-semibold text-amber-800"
          >
            <KeyRound size={14} />
            Set the admin password
          </button>
        )}

        {admin.set !== false && !admin.on && (
          <button
            type="button"
            onClick={() => askAdminPassword({ forMode: true })}
            title="Type the admin password once; the buttons then stop asking until this page is closed"
            className="flex items-center gap-1.5 rounded-full bg-coffee/10 px-3 py-1.5 font-semibold text-slate-700 hover:bg-coffee/20"
          >
            <ShieldOff size={14} />
            Admin mode is off
          </button>
        )}

        {admin.on && (
          <>
            <span className="flex items-center gap-1.5 rounded-full bg-emerald-100 px-3 py-1.5 font-semibold text-emerald-800">
              <ShieldCheck size={14} />
              Admin mode is on
            </span>

            <button
              type="button"
              onClick={switchOffAdminMode}
              className="rounded-full bg-coffee/10 px-3 py-1.5 font-semibold text-slate-700 hover:bg-coffee/20"
            >
              Switch off
            </button>
          </>
        )}

        {admin.set !== false && (
          <button
            type="button"
            onClick={() => setChanging(true)}
            className="px-1 py-1.5 text-slate-500 underline hover:text-slate-800"
          >
            Change admin password
          </button>
        )}
      </div>

      {admin.asking && <AskDialog forMode={admin.asking.forMode} />}

      {admin.setting && !admin.asking && <SetDialog />}

      {changing && (
        <ChangePasswordDialog
          title="Change the admin password"
          word="password"
          change={changeAdminPassword}
          help={
            <>
              Forgotten? On the Pi, delete{" "}
              <code>runtime/admin_passphrase.json</code>. The page then
              asks for a new one.
            </>
          }
          onClose={() => setChanging(false)}
        />
      )}
    </>
  );
}
