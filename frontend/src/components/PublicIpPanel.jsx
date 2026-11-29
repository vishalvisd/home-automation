import { useEffect, useState } from "react";
import { Globe, RefreshCw } from "lucide-react";

import {
  checkPublicIpNow,
  getPublicIp,
  setPublicIpCheckSeconds,
} from "../services/publicIpApi";

// The Pi looks by itself; the tab only reads what it noted. When the
// Pi looks more often than this, the tab reads as often as that.
const REFRESH_SECONDS = 60;

const UNITS = {
  seconds: 1,
  minutes: 60,
  hours: 3600,
};

// 3600 -> 1 hours, 90 -> 90 seconds: the largest unit that fits.
function split(seconds) {
  for (const unit of ["hours", "minutes"]) {
    if (seconds % UNITS[unit] === 0) {
      return { amount: String(seconds / UNITS[unit]), unit };
    }
  }

  return { amount: String(seconds), unit: "seconds" };
}

// "hour", "45 seconds", "2 hours": as in "looks every ...".
function everyText(seconds) {
  const { amount, unit } = split(seconds);

  return amount === "1" ? unit.slice(0, -1) : `${amount} ${unit}`;
}

const WHEN = new Intl.DateTimeFormat("en-GB", {
  timeZone: "Asia/Kolkata",
  day: "2-digit",
  month: "short",
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
});

// "29 Nov, 14:03", India time.
function when(stamp) {
  return stamp ? WHEN.format(new Date(stamp)) : "";
}

function span(from, to) {
  const minutes = Math.max(0, Math.round((new Date(to) - new Date(from)) / 60000));
  const hours = Math.floor(minutes / 60);
  const days = Math.floor(hours / 24);

  if (days > 0) {
    return `${days} d ${hours % 24} h`;
  }

  if (hours > 0) {
    return `${hours} h ${minutes % 60} min`;
  }

  return `${minutes} min`;
}

export default function PublicIpPanel({ active }) {
  const [status, setStatus] = useState(null);
  const [error, setError] = useState("");
  const [checking, setChecking] = useState(false);

  // The time being typed, until it is saved.
  const [draft, setDraft] = useState(null);
  const [saving, setSaving] = useState(false);
  const [settingError, setSettingError] = useState("");

  async function refresh() {
    try {
      setStatus(await getPublicIp());
      setError("");
    } catch (problem) {
      setError(problem.message);
    }
  }

  async function checkNow() {
    setChecking(true);

    try {
      setStatus(await checkPublicIpNow());
      setError("");
    } catch (problem) {
      setError(problem.message);
    } finally {
      setChecking(false);
    }
  }

  const checkSeconds = status?.check_seconds;

  async function saveEvery() {
    const seconds = Math.round(Number(draft.amount) * UNITS[draft.unit]);

    if (
      !Number.isFinite(seconds)
      || seconds < status.check_seconds_min
      || seconds > status.check_seconds_max
    ) {
      setSettingError("Between 10 seconds and 6 hours.");
      return;
    }

    setSaving(true);

    try {
      setStatus(await setPublicIpCheckSeconds(seconds));
      setDraft(null);
      setSettingError("");
    } catch (problem) {
      setSettingError(problem.message);
    } finally {
      setSaving(false);
    }
  }

  useEffect(() => {
    if (!active) {
      return undefined;
    }

    refresh();

    const seconds = Math.max(
      5,
      Math.min(REFRESH_SECONDS, checkSeconds || REFRESH_SECONDS),
    );
    const timer = window.setInterval(refresh, seconds * 1000);

    return () => window.clearInterval(timer);
  }, [active, checkSeconds]);

  const every = draft || (checkSeconds ? split(checkSeconds) : null);

  const current = status?.current;
  const past = status?.past || [];
  // Each address was held until the next one was noticed.
  const entries = current ? [current, ...past] : [];
  const now = new Date().toISOString();

  return (
    <section className="mt-8 rounded-3xl border border-slate-200 bg-white p-6 shadow-sm">
      <div className="flex items-start gap-4">
        <div className="flex h-12 w-12 shrink-0 items-center justify-center rounded-2xl bg-slate-900 text-white">
          <Globe size={23} />
        </div>

        <div>
          <h2 className="text-xl font-semibold text-slate-950">
            Public IP
          </h2>

          <p className="mt-1 text-sm text-slate-600">
            The address the internet provider gives the home. The Pi
            looks every {checkSeconds ? everyText(checkSeconds) : "hour"}{" "}
            and notes it when it has changed, so a change shows up to
            that long late. All times are India time.
          </p>
        </div>
      </div>

      {error && (
        <p className="mt-6 text-sm text-red-700">
          The Pi did not answer: {error}
        </p>
      )}

      {status && (
        <div className="mt-6 rounded-2xl bg-slate-50 p-4">
          {current ? (
            <>
              <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
                Now
              </p>

              <p className="mt-1 break-all font-mono text-2xl font-semibold text-slate-950">
                {current.ipv4}
              </p>

              <p className="mt-1 break-all font-mono text-sm text-slate-600">
                {current.ipv6 || "no IPv6 address at that moment"}
              </p>

              <p className="mt-2 text-sm text-slate-600">
                Noticed {when(current.detected_at)}, held for{" "}
                {span(current.detected_at, now)} so far.
              </p>
            </>
          ) : (
            <p className="text-sm text-slate-700">
              No address is noted yet.
            </p>
          )}

          <div className="mt-4 flex flex-wrap items-center gap-3 text-sm">
            <button
              type="button"
              onClick={checkNow}
              disabled={checking}
              className="flex items-center gap-2 rounded-xl bg-slate-900 px-4 py-2 font-semibold text-white disabled:opacity-50"
            >
              <RefreshCw size={15} className={checking ? "animate-spin" : ""} />
              {checking ? "Looking..." : "Check now"}
            </button>

            <span className="text-slate-600">
              {status.last_checked_at
                ? `Last looked ${when(status.last_checked_at)}.`
                : "Not looked yet."}
            </span>
          </div>

          {status.last_error && (
            <p className="mt-3 text-sm text-amber-700">
              The last look found no address: {status.last_error}
            </p>
          )}

          {every && (
            <div className="mt-4 flex flex-wrap items-center gap-2 border-t border-slate-200 pt-4 text-sm">
              <span className="text-slate-600">Look every</span>

              <input
                type="number"
                min="1"
                value={every.amount}
                onChange={(event) =>
                  setDraft({ ...every, amount: event.target.value })
                }
                className="w-20 rounded-xl border border-slate-300 bg-white px-3 py-2"
                aria-label="How often the Pi looks"
              />

              <select
                value={every.unit}
                onChange={(event) =>
                  setDraft({ ...every, unit: event.target.value })
                }
                className="rounded-xl border border-slate-300 bg-white px-3 py-2"
                aria-label="Unit"
              >
                <option value="seconds">seconds</option>
                <option value="minutes">minutes</option>
                <option value="hours">hours</option>
              </select>

              <button
                type="button"
                onClick={saveEvery}
                disabled={!draft || saving}
                className="rounded-xl bg-white px-4 py-2 font-semibold text-slate-700 ring-1 ring-slate-200 disabled:opacity-50"
              >
                {saving ? "Saving..." : "Save"}
              </button>

              <span className="text-xs text-slate-500">
                10 seconds to 6 hours. Used at once.
              </span>

              {settingError && (
                <span className="w-full text-sm text-red-700">
                  {settingError}
                </span>
              )}
            </div>
          )}
        </div>
      )}

      {status && (
        <div className="mt-6">
          <h3 className="text-sm font-semibold text-slate-900">
            The {status.kept} before it
          </h3>

          {past.length === 0 ? (
            <p className="mt-2 text-sm text-slate-600">
              No change has been noticed yet.
            </p>
          ) : (
            <div className="mt-2 overflow-x-auto">
              <table className="w-full min-w-[34rem] text-left text-sm">
                <thead className="text-xs uppercase tracking-wide text-slate-500">
                  <tr>
                    <th className="py-2 pr-4 font-semibold">IPv4</th>
                    <th className="py-2 pr-4 font-semibold">IPv6 at that moment</th>
                    <th className="py-2 pr-4 font-semibold">Noticed</th>
                    <th className="py-2 font-semibold">Held for</th>
                  </tr>
                </thead>

                <tbody className="divide-y divide-slate-100">
                  {past.map((entry, index) => (
                    <tr key={entry.detected_at + entry.ipv4}>
                      <td className="py-2 pr-4 font-mono font-semibold text-slate-900">
                        {entry.ipv4}
                      </td>
                      <td className="break-all py-2 pr-4 font-mono text-xs text-slate-600">
                        {entry.ipv6 || "-"}
                      </td>
                      <td className="whitespace-nowrap py-2 pr-4 text-slate-700">
                        {when(entry.detected_at)}
                      </td>
                      <td className="whitespace-nowrap py-2 text-slate-700">
                        {span(entry.detected_at, entries[index].detected_at)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          <p className="mt-4 text-xs text-slate-500">
            The list is kept in the Pi&apos;s RAM only. It survives a
            backend update and is lost when the Pi restarts or loses
            power. The IPv6 address is noted only when the IPv4 address
            changes.
          </p>
        </div>
      )}
    </section>
  );
}
