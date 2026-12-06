import { useEffect, useState } from "react";
import { Save, Users } from "lucide-react";

import { getVisitors, nameVisitor } from "../services/micApi";


const REFRESH_SECONDS = 5;

const STATE_WORDS = {
  here: "on the page now",
  background: "page open, in the background",
  quiet: "silent for a moment",
  away: "not on the page",
  pi: "the Pi's own scripts",
};

const STATE_LIGHTS = {
  here: "bg-emerald-500",
  background: "bg-amber-400",
  quiet: "bg-amber-400",
  away: "bg-coffee/20",
  pi: "bg-coffee/20",
};


// "2026-12-06T19:35:16+05:30" -> "6 Dec, 19:35:16" (India time).
function when(iso) {
  if (!iso) {
    return "never";
  }

  const moment = new Date(iso);
  const day = moment.toLocaleDateString("en-GB", {
    day: "numeric",
    month: "short",
    timeZone: "Asia/Kolkata",
  });
  const clock = moment.toLocaleTimeString("en-GB", {
    timeZone: "Asia/Kolkata",
  });

  return `${day}, ${clock}`;
}


function place(entry) {
  if (entry.on_pi) {
    return "on the Pi";
  }

  return entry.outside
    ? `from outside, ${entry.address}`
    : `at home, ${entry.address}`;
}


// Who uses the page: shown inside the "Over" tab, behind its
// passphrase. The Pi notes every call to its addresses; nothing here
// asks the devices themselves.
export default function VisitorsPanel({ active, onRefused }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [typed, setTyped] = useState({});
  const [saving, setSaving] = useState(null);
  const [limit, setLimit] = useState(100);
  const [only, setOnly] = useState("");

  async function refresh() {
    try {
      setData(await getVisitors(limit));
      setError(null);
    } catch (requestError) {
      if (!onRefused || !onRefused(requestError)) {
        setError(requestError.message);
      }
    }
  }

  useEffect(() => {
    if (!active) {
      return undefined;
    }

    refresh();

    const timer = window.setInterval(refresh, REFRESH_SECONDS * 1000);

    return () => window.clearInterval(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [active, limit]);

  async function saveName(device) {
    setSaving(device.key);

    try {
      await nameVisitor(device.key, typed[device.key] ?? "");

      setTyped((current) => {
        const next = { ...current };
        delete next[device.key];
        return next;
      });

      await refresh();
    } catch (requestError) {
      setError(requestError.message);
    } finally {
      setSaving(null);
    }
  }

  if (!data) {
    return error ? (
      <p className="mt-6 text-sm text-red-700">{error}</p>
    ) : null;
  }

  const byKey = Object.fromEntries(
    data.devices.map((device) => [device.key, device]),
  );
  const label = (key, name) =>
    name || byKey[key]?.browser || "a device no longer listed";
  const present = data.devices.filter((device) =>
    ["here", "background", "quiet"].includes(device.state),
  );
  const events = only
    ? data.events.filter((event) => event.device === only)
    : data.events;

  return (
    <div className="mt-6 rounded-2xl border border-coffee/15 p-5">
      <div className="flex items-center gap-3">
        <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-coffee text-white">
          <Users size={18} />
        </div>

        <h3 className="font-semibold text-slate-900">Who uses the page</h3>
      </div>

      <p className="mt-2 text-xs text-slate-500">
        There is no login, so the Pi tells devices apart, not people:
        by a name the page makes up for each browser, the address and
        the browser's own description. Give a device a name once you
        know whose it is. Kept in RAM for {data.keep_days} days at
        most, and lost when the Pi restarts; the names you give stay.
      </p>

      {error && <p className="mt-3 text-sm text-red-700">{error}</p>}

      <p className="mt-5 text-sm font-semibold text-slate-900">
        On the page now
      </p>

      {present.length === 0 && (
        <p className="mt-2 text-sm text-slate-600">Nobody.</p>
      )}

      <ul className="mt-2 space-y-2 text-sm">
        {present.map((device) => (
          <li key={device.key} className="flex items-start gap-3">
            <span
              className={`mt-1.5 h-2.5 w-2.5 shrink-0 rounded-full ${STATE_LIGHTS[device.state]}`}
            />

            <span className="text-slate-700">
              <span className="font-semibold text-slate-900">
                {label(device.key, device.name)}
              </span>
              {device.tab_name ? `, on ${device.tab_name}` : ""}
              {device.state !== "here" && ` (${STATE_WORDS[device.state]})`}
              <span className="text-slate-500">
                {" · "}
                {place(device)}
                {" · since "}
                {when(device.visit_started)}
              </span>
            </span>
          </li>
        ))}
      </ul>

      <p className="mt-6 text-sm font-semibold text-slate-900">
        Devices seen ({data.devices.length})
      </p>

      <div className="mt-2 grid gap-3 lg:grid-cols-2">
        {data.devices.map((device) => {
          const value = typed[device.key] ?? device.name ?? "";

          return (
            <div
              key={device.key}
              className="rounded-2xl bg-coffee/5 p-4 text-sm"
            >
              <div className="flex items-center gap-2">
                <span
                  className={`h-2.5 w-2.5 shrink-0 rounded-full ${STATE_LIGHTS[device.state]}`}
                />

                <span className="font-semibold text-slate-900">
                  {label(device.key, device.name)}
                </span>

                <span className="text-xs text-slate-500">
                  {STATE_WORDS[device.state]}
                </span>
              </div>

              <dl className="mt-3 grid grid-cols-[7rem_1fr] gap-x-3 gap-y-1 text-xs">
                <dt className="text-slate-500">Browser</dt>
                <dd className="text-slate-900" title={device.user_agent}>
                  {device.browser}
                  {!device.is_page && !device.on_pi && " (not the page)"}
                </dd>

                <dt className="text-slate-500">Last address</dt>
                <dd className="text-slate-900">{place(device)}</dd>

                {device.mac && (
                  <>
                    <dt className="text-slate-500">Hardware address</dt>
                    <dd className="text-slate-900">{device.mac}</dd>
                  </>
                )}

                <dt className="text-slate-500">First seen</dt>
                <dd className="text-slate-900">{when(device.first_seen)}</dd>

                <dt className="text-slate-500">Last seen</dt>
                <dd className="text-slate-900">
                  {when(device.last_seen)}
                  {device.tab_name && `, on ${device.tab_name}`}
                </dd>
              </dl>

              {!device.on_pi && (
                <div className="mt-3 flex gap-2">
                  <input
                    type="text"
                    value={value}
                    onChange={(event) =>
                      setTyped({ ...typed, [device.key]: event.target.value })
                    }
                    placeholder="Whose device is it?"
                    maxLength={40}
                    aria-label={`Name for ${label(device.key, device.name)}`}
                    className="min-w-0 flex-1 rounded-xl border border-coffee/30 bg-ivory px-3 py-2 text-sm"
                  />

                  <button
                    type="button"
                    onClick={() => saveName(device)}
                    disabled={
                      saving !== null || value === (device.name ?? "")
                    }
                    className="flex items-center gap-2 rounded-xl bg-coffee px-3 py-2 text-sm font-semibold text-white disabled:opacity-50"
                  >
                    <Save size={15} />
                    Save
                  </button>
                </div>
              )}
            </div>
          );
        })}
      </div>

      <div className="mt-6 flex flex-wrap items-center justify-between gap-3">
        <p className="text-sm font-semibold text-slate-900">
          What happened
          <span className="ml-2 font-normal text-slate-500">
            {data.events_kept} line{data.events_kept === 1 ? "" : "s"} kept
            {data.oldest_event_at && `, since ${when(data.oldest_event_at)}`}
          </span>
        </p>

        <select
          value={only}
          onChange={(event) => setOnly(event.target.value)}
          aria-label="Show one device only"
          className="rounded-xl border border-coffee/30 bg-ivory px-3 py-2 text-sm"
        >
          <option value="">All devices</option>

          {data.devices.map((device) => (
            <option key={device.key} value={device.key}>
              {label(device.key, device.name)}
            </option>
          ))}
        </select>
      </div>

      {events.length === 0 && (
        <p className="mt-2 text-sm text-slate-600">Nothing yet.</p>
      )}

      <ul className="mt-2 divide-y divide-coffee/10 text-sm">
        {events.map((event, index) => (
          <li
            key={`${event.at}-${event.device}-${index}`}
            className="grid gap-x-3 py-1.5 sm:grid-cols-[9rem_12rem_1fr]"
          >
            <span className="text-xs text-slate-500 sm:pt-0.5">
              {when(event.at)}
            </span>

            <span className="font-semibold text-slate-900">
              {label(event.device, event.name)}
            </span>

            <span
              className={
                event.ok === false
                  ? "text-red-700"
                  : event.kind === "action"
                    ? "text-slate-900"
                    : "text-slate-600"
              }
            >
              {event.text}
              {event.outside && (
                <span className="text-slate-500"> (from outside)</span>
              )}
            </span>
          </li>
        ))}
      </ul>

      {data.events.length >= limit && data.events_kept > limit && (
        <button
          type="button"
          onClick={() => setLimit(limit * 5)}
          className="mt-3 rounded-xl bg-coffee/10 px-3 py-2 text-xs font-semibold text-slate-700"
        >
          Show more
        </button>
      )}
    </div>
  );
}
