import { useEffect, useRef, useState } from "react";
import {
  ChevronLeft,
  ChevronRight,
  Cloud,
  Download,
  Film,
  HardDrive,
  Search,
} from "lucide-react";

import {
  checkStretch,
  downloadAddress,
  getDayClips,
  getDownloadTicket,
  getRecordingsStatus,
} from "../services/recordingsApi";

// How often the tab asks the Pi for the limit and a running download.
const REFRESH_SECONDS = 15;
const REFRESH_SECONDS_WHILE_DOWNLOADING = 2;

// In minutes. The disk copy offers all of them, up to a full day in
// one file; the cloud copy those within its limit set on the Pi.
const LENGTHS = [
  5, 10, 15, 30, 45, 60, 90, 120, 180, 240, 300, 360,
  480, 600, 720, 960, 1200, 1440,
];

const MONTHS = [
  "January", "February", "March", "April", "May", "June", "July",
  "August", "September", "October", "November", "December",
];

const WEEKDAYS = ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"];

const SOURCES = [
  {
    key: "disk",
    label: "Disk copy",
    detail: "full quality",
    icon: HardDrive,
  },
  {
    key: "cloud",
    label: "Cloud copy",
    detail: "small",
    icon: Cloud,
  },
];

const SOURCE_KEY = "recordings-source";

// The clip names are in India time, so everything here is too,
// wherever the browser is.
function indiaToday() {
  return new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Kolkata",
  }).format(new Date());
}

// "2026-11-28T14:03:21+05:30" -> "14:03:21". The Pi writes these in
// India time already.
function clock(stamp) {
  return stamp ? stamp.slice(11, 19) : "";
}

function size(bytes) {
  if (bytes >= 1e9) {
    return `${(bytes / 1e9).toFixed(2)} GB`;
  }

  if (bytes >= 1e6) {
    return `${Math.round(bytes / 1e6)} MB`;
  }

  return `${Math.max(1, Math.round(bytes / 1e3))} KB`;
}

// "45 minutes", "1 hour", "1.5 hours", "6 hours".
function minutesText(minutes) {
  const whole = Math.round(minutes);

  if (whole >= 60 && whole % 30 === 0) {
    const hours = whole / 60;
    return `${hours} hour${hours === 1 ? "" : "s"}`;
  }

  return `${whole} minute${whole === 1 ? "" : "s"}`;
}

function waitText(seconds) {
  return minutesText(Math.max(1, Math.ceil(seconds / 60)));
}

function rememberedSource() {
  try {
    const stored = window.localStorage.getItem(SOURCE_KEY);
    return SOURCES.some((source) => source.key === stored) ? stored : "disk";
  } catch {
    return "disk";
  }
}

// Clips per hour of the day, by the time in the clip's name.
function byHour(clips) {
  const hours = Array.from({ length: 24 }, () => ({ clips: 0, bytes: 0 }));

  for (const clip of clips) {
    const hour = Number(clip.end.slice(11, 13));

    if (hours[hour]) {
      hours[hour].clips += 1;
      hours[hour].bytes += clip.size;
    }
  }

  return hours;
}

// "2026-12" one month earlier or later.
function shiftMonth(month, by) {
  const [year, number] = month.split("-").map(Number);
  const moved = new Date(Date.UTC(year, number - 1 + by, 1));

  return `${moved.getUTCFullYear()}-${String(moved.getUTCMonth() + 1).padStart(2, "0")}`;
}

// "2026-12-06" -> "6 Dec".
function shortDay(day) {
  const [, month, number] = day.split("-").map(Number);

  return `${number} ${MONTHS[month - 1].slice(0, 3)}`;
}

// A month with the days the disk copy holds for one camera marked.
// The list is the one the last batch noted, so showing it does not
// wake the disk.
function DaysCalendar({ days, readAt, day, busy, onPick }) {
  const [month, setMonth] = useState(() => day.slice(0, 7));

  // A day typed in the date field brings its month into view.
  useEffect(() => {
    if (day) {
      setMonth(day.slice(0, 7));
    }
  }, [day]);

  if (!readAt) {
    return (
      <p className="mt-4 rounded-2xl bg-coffee/5 p-4 text-sm text-slate-600">
        Which days are on the disk is not known yet. The Pi notes them
        at every batch; the list is here after the next one.
      </p>
    );
  }

  const stored = new Set(days);
  const [year, number] = month.split("-").map(Number);
  const daysInMonth = new Date(Date.UTC(year, number, 0)).getUTCDate();
  // Monday first.
  const blanks = (new Date(Date.UTC(year, number - 1, 1)).getUTCDay() + 6) % 7;
  const inMonth = days.filter((stored_day) => stored_day.startsWith(month));

  return (
    <div className="mt-4 max-w-sm rounded-2xl bg-coffee/5 p-4 text-sm">
      <p className="text-slate-700">
        <span className="font-semibold text-slate-900">
          {days.length === 0
            ? "Nothing is on the disk for this camera."
            : `${days.length} day${days.length === 1 ? "" : "s"} on the disk, ${shortDay(days[0])} to ${shortDay(days[days.length - 1])}.`}
        </span>
      </p>

      <div className="mt-3 flex items-center justify-between">
        <button
          type="button"
          onClick={() => setMonth(shiftMonth(month, -1))}
          aria-label="The month before"
          className="rounded-lg p-1.5 text-slate-700 hover:bg-coffee/10"
        >
          <ChevronLeft size={16} />
        </button>

        <span className="font-semibold text-slate-900">
          {MONTHS[number - 1]} {year}
          <span className="ml-2 font-normal text-slate-500">
            {inMonth.length} day{inMonth.length === 1 ? "" : "s"}
          </span>
        </span>

        <button
          type="button"
          onClick={() => setMonth(shiftMonth(month, 1))}
          aria-label="The month after"
          className="rounded-lg p-1.5 text-slate-700 hover:bg-coffee/10"
        >
          <ChevronRight size={16} />
        </button>
      </div>

      <div className="mt-2 grid grid-cols-7 gap-1 text-center text-xs">
        {WEEKDAYS.map((name) => (
          <span key={name} className="py-1 text-slate-500">
            {name}
          </span>
        ))}

        {Array.from({ length: blanks }, (_, index) => (
          <span key={`blank-${index}`} />
        ))}

        {Array.from({ length: daysInMonth }, (_, index) => {
          const date = `${month}-${String(index + 1).padStart(2, "0")}`;
          const has = stored.has(date);
          const chosen = date === day;

          return (
            <button
              key={date}
              type="button"
              disabled={!has || busy}
              onClick={() => onPick(date)}
              aria-label={`${index + 1} ${MONTHS[number - 1]}: ${has ? "recordings on the disk" : "nothing on the disk"}`}
              aria-pressed={chosen && has}
              className={`rounded-lg py-1.5 font-semibold transition ${
                chosen && has
                  ? "bg-coffee text-white"
                  : has
                    ? "bg-coffee/15 text-slate-900 hover:bg-coffee/30"
                    : "text-slate-300"
              }`}
            >
              {index + 1}
            </button>
          );
        })}
      </div>

      <p className="mt-3 text-xs text-slate-500">
        Brown days have recordings; pick one to see its hours, which
        wakes the disk. As the Pi found it at the last batch, at{" "}
        {clock(readAt).slice(0, 5)} on {shortDay(readAt.slice(0, 10))}.
      </p>
    </div>
  );
}

export default function RecordingsPanel({ active }) {
  const [status, setStatus] = useState(null);
  const [statusError, setStatusError] = useState("");

  const [source, setSource] = useState(rememberedSource);
  const [camera, setCamera] = useState("");
  const [day, setDay] = useState(indiaToday);
  const [startClock, setStartClock] = useState("00:00");
  const [minutes, setMinutes] = useState(15);

  // What is stored on the chosen day, once asked for.
  const [shown, setShown] = useState(null);
  const [found, setFound] = useState(null);
  const [pending, setPending] = useState(null);
  const [error, setError] = useState("");
  const [started, setStarted] = useState(null);

  const linkRef = useRef(null);
  // Counts the looks at a day, so an answer that was overtaken by a
  // newer pick is dropped.
  const lookRef = useRef(0);

  async function refreshStatus() {
    try {
      const fresh = await getRecordingsStatus();

      setStatus(fresh);
      setStatusError("");
      setCamera((current) => current || fresh.cameras[0]?.key || "");

      // A download just started stops being "just started" once the
      // Pi shows it, or after a few seconds if it was over at once.
      setStarted((current) =>
        current
        && (fresh.downloads.some((one) => one.file_name === current.name)
          || Date.now() - current.at > 8000)
          ? null
          : current,
      );
    } catch (problem) {
      setStatusError(problem.message);
    }
  }

  const downloading = (status?.downloads?.length || 0) > 0;

  useEffect(() => {
    if (!active) {
      return undefined;
    }

    refreshStatus();

    const seconds = downloading || started
      ? REFRESH_SECONDS_WHILE_DOWNLOADING
      : REFRESH_SECONDS;

    const timer = window.setInterval(refreshStatus, seconds * 1000);

    return () => window.clearInterval(timer);
  }, [active, downloading, started]);

  function forget() {
    setFound(null);
    setError("");
  }

  function chooseSource(key) {
    setSource(key);
    setShown(null);
    forget();

    try {
      window.localStorage.setItem(SOURCE_KEY, key);
    } catch {
      // The choice is then simply not remembered.
    }
  }

  // The day and camera can be handed in, for a pick that the page
  // has not taken in yet.
  async function showDay(forDay = day, forCamera = camera) {
    const look = ++lookRef.current;

    setPending("day");
    forget();

    try {
      const clips = await getDayClips(source, forCamera, forDay);

      if (look === lookRef.current) {
        setShown({ source, camera: forCamera, day: forDay, clips });
      }
    } catch (problem) {
      if (look === lookRef.current) {
        setShown(null);
        setError(problem.message);
      }
    } finally {
      if (look === lookRef.current) {
        setPending(null);
      }
    }
  }

  async function check() {
    setPending("check");
    forget();

    try {
      setFound(
        await checkStretch(source, camera, `${day}T${startClock}`, minutes),
      );
    } catch (problem) {
      setError(problem.message);
    } finally {
      setPending(null);
      refreshStatus();
    }
  }

  async function download() {
    // The start as the Pi understood it, without the time zone.
    const start = found.start.slice(0, 19);
    let ticket = null;

    // A long download asks for the admin password first.
    if (found.needs_password) {
      setPending("ticket");

      try {
        ticket = await getDownloadTicket(
          found.source,
          found.camera,
          start,
          found.minutes,
        );
      } catch (problem) {
        setError(problem.message);
        return;
      } finally {
        setPending(null);
      }
    }

    // The browser fetches the file itself, so it shows its own
    // progress and the file never passes through this page.
    const link = linkRef.current;

    link.href = downloadAddress(
      found.source,
      found.camera,
      start,
      found.minutes,
      ticket,
    );
    link.click();

    setStarted({ name: found.file_name, at: Date.now() });
    setFound(null);
    window.setTimeout(refreshStatus, 1000);
  }

  // Only the cloud copy has a limit; the disk copy has none.
  const limit = status?.limits?.[source];
  const passwordOver = status?.password_over_minutes ?? 60;
  const sources = status?.sources;
  const sourceState = sources?.[source];
  const cameras = status?.cameras || [];
  const longest = limit?.max_minutes ?? 360;
  const lengths = LENGTHS.filter((length) => length <= longest);

  // A length the other copy does not offer falls back to its longest.
  useEffect(() => {
    if (minutes > longest) {
      setMinutes(lengths[lengths.length - 1]);
    }
  }, [longest]);

  const diskDays = status?.disk_days;
  const daysOnDisk = diskDays?.cameras?.[camera] || [];
  // With the calendar a pick shows the hours by itself. Where there
  // is no calendar (the cloud copy, or the disk before the first
  // batch after a Pi restart) the button does it.
  const calendar = source === "disk" && Boolean(diskDays?.read_at);
  const otherWork = pending === "check" || pending === "ticket";

  const dayShown =
    shown
    && shown.source === source
    && shown.camera === camera
    && shown.day === day;
  const hours = dayShown ? byHour(shown.clips) : null;
  const perHour = status ? 3600 / status.segment_seconds : 20;
  const dayBytes = dayShown
    ? shown.clips.reduce((total, clip) => total + clip.size, 0)
    : 0;

  const running = status?.downloads || [];
  const last = status?.last_download;
  const ready = Boolean(camera && day && startClock && sourceState?.available);

  return (
    <section className="mt-8 rounded-3xl border border-coffee/15 bg-ivory p-6 shadow-sm">
      <div className="flex items-start gap-4">
        <div className="flex h-12 w-12 shrink-0 items-center justify-center rounded-2xl bg-coffee text-white">
          <Film size={23} />
        </div>

        <div>
          <h2 className="text-xl font-semibold text-slate-950">
            Recordings
          </h2>

          <p className="mt-1 text-sm text-slate-600">
            Download a stretch of one camera as one video file, from the
            disk copy or the cloud copy. The clips are joined as they
            are; nothing is converted. All times are India time.
          </p>
        </div>
      </div>

      {statusError && (
        <p className="mt-6 text-sm text-red-700">
          The Pi did not answer: {statusError}
        </p>
      )}

      {limit && (
        <div className="mt-6 rounded-2xl bg-coffee/5 p-4 text-sm text-slate-700">
          {limit.unlimited ? (
            <p>
              <span className="font-semibold text-slate-900">
                No limit for the disk copy:
              </span>{" "}
              any stretch up to {minutesText(limit.max_minutes)} in one
              file, and several downloads at the same time.
            </p>
          ) : (
            <p>
              <span className="font-semibold text-slate-900">
                Limit for the cloud copy:{" "}
              </span>
              {minutesText(limit.minutes)} of video in every{" "}
              {minutesText(limit.window_minutes)}.{" "}
              <span className="font-semibold text-slate-900">
                Left now: {minutesText(limit.left_minutes)}.
              </span>
              {limit.used_minutes > 0 && limit.next_free_seconds > 0 && (
                <> More is free again in about {waitText(limit.next_free_seconds)}.</>
              )}
            </p>
          )}

          <p className="mt-1 text-xs text-slate-500">
            A download longer than {minutesText(passwordOver)} asks for
            the admin password. Both figures can be changed under CCTV
            Cameras, Settings.
          </p>
        </div>
      )}

      {(running.length > 0 || started || last) && (
        <div className="mt-4 rounded-2xl border border-coffee/15 p-4 text-sm">
          {running.length > 0 ? (
            <div className="space-y-4">
              {running.map((one) => (
                <div key={one.number}>
                  <p className="font-semibold text-slate-900">
                    Sending {one.file_name}
                  </p>

                  <div className="mt-3 h-2 overflow-hidden rounded-full bg-coffee/15">
                    <div
                      className="h-full rounded-full bg-emerald-500 transition-all"
                      style={{
                        width: `${Math.min(100, (100 * one.sent_bytes) / one.total_bytes)}%`,
                      }}
                    />
                  </div>

                  <p className="mt-2 text-slate-600">
                    {size(one.sent_bytes)} of {size(one.total_bytes)},{" "}
                    {one.clips} clips.
                  </p>
                </div>
              ))}

              <p className="text-xs text-slate-500">
                A file you started here is in your browser&apos;s
                downloads.
              </p>
            </div>
          ) : started ? (
            <p className="text-slate-700">
              Starting {started.name}...
            </p>
          ) : (
            <p className={last.complete ? "text-slate-700" : "text-red-700"}>
              <span className="font-semibold">
                {last.complete ? "Last download sent in full: " : "Last download broke off: "}
              </span>
              {last.file_name}, {size(last.total_bytes)}, at {clock(last.ended_at)}.
              {last.left_out > 0 && (
                <> {last.left_out} damaged clip(s) were left out.</>
              )}
            </p>
          )}
        </div>
      )}

      <div className="mt-6 grid gap-3 sm:grid-cols-2">
        {SOURCES.map((option) => {
          const Icon = option.icon;
          const chosen = source === option.key;
          const state = sources?.[option.key];

          return (
            <button
              key={option.key}
              type="button"
              onClick={() => chooseSource(option.key)}
              aria-pressed={chosen}
              className={`flex items-center gap-3 rounded-2xl border p-4 text-left transition ${
                chosen
                  ? "border-coffee bg-coffee text-white"
                  : "border-coffee/15 bg-ivory text-slate-700 hover:bg-coffee/5"
              }`}
            >
              <Icon size={20} className="shrink-0" />

              <span>
                <span className="block font-semibold">
                  {option.label}{" "}
                  <span className="font-normal opacity-70">
                    ({option.detail})
                  </span>
                </span>

                {state && !state.available && (
                  <span className="mt-0.5 block text-xs opacity-80">
                    {state.detail}
                  </span>
                )}
              </span>
            </button>
          );
        })}
      </div>

      <p className="mt-3 text-xs text-slate-500">
        {source === "disk"
          ? "The disk copy is the full recording on the USB disk. Looking at a day or downloading wakes the disk; it rests again a few minutes afterwards. The newest clips, up to the last half hour or so, are still waiting in RAM and are not on the disk yet: take those from the cloud copy."
          : "The cloud copy is the small recording in Backblaze. The Pi fetches the clips and passes them on, so a download uses the home internet line in both directions."}
      </p>

      <div className="mt-6 flex flex-wrap items-end gap-3 text-sm">
        <label className="block">
          <span className="text-slate-600">Camera</span>
          <select
            value={camera}
            onChange={(event) => {
              const next = event.target.value;

              setCamera(next);
              forget();

              if (calendar && dayShown && shown.clips.length > 0) {
                showDay(day, next);
              }
            }}
            className="mt-1 block rounded-xl border border-coffee/30 bg-ivory px-3 py-2"
          >
            {cameras.map((option) => (
              <option key={option.key} value={option.key}>
                {option.key} {option.name}
              </option>
            ))}
          </select>
        </label>

        <label className="block">
          <span className="text-slate-600">Day</span>
          <input
            type="date"
            value={day}
            max={indiaToday()}
            onChange={(event) => {
              const next = event.target.value;

              setDay(next);
              forget();

              // A day the disk does not hold is not asked for, so
              // the disk is not woken for nothing.
              if (calendar && daysOnDisk.includes(next)) {
                showDay(next);
              }
            }}
            className="mt-1 block rounded-xl border border-coffee/30 bg-ivory px-3 py-2"
          />
        </label>

        {!calendar && (
          <button
            type="button"
            onClick={() => showDay()}
            disabled={pending !== null || !camera || !day || !sourceState?.available}
            className="flex items-center gap-2 rounded-xl bg-ivory px-4 py-2 font-semibold text-slate-700 ring-1 ring-coffee/15 disabled:opacity-50"
          >
            <Search size={15} />
            {pending === "day" ? "Looking..." : "Show what is stored"}
          </button>
        )}
      </div>

      {source === "disk" && diskDays && camera && (
        <DaysCalendar
          days={daysOnDisk}
          readAt={diskDays.read_at}
          day={day}
          busy={otherWork}
          onPick={(picked) => {
            setDay(picked);
            showDay(picked);
          }}
        />
      )}

      {calendar && pending === "day" && !dayShown && (
        <p className="mt-4 text-sm text-slate-600">
          Waking the disk and looking at the day...
        </p>
      )}

      {dayShown && (
        <div className="mt-4 rounded-2xl bg-coffee/5 p-4 text-sm">
          {shown.clips.length === 0 ? (
            <p className="text-slate-700">
              Nothing is stored for this camera on this day.
            </p>
          ) : (
            <>
              <p className="text-slate-700">
                <span className="font-semibold text-slate-900">
                  {shown.clips.length} clips, {size(dayBytes)}.
                </span>{" "}
                First from {clock(shown.clips[0].start)}, last until{" "}
                {clock(shown.clips[shown.clips.length - 1].end)}. Pick an
                hour to start there.
              </p>

              <div className="mt-3 grid grid-cols-6 gap-1.5 sm:grid-cols-8 lg:grid-cols-12">
                {hours.map((hour, number) => {
                  const label = String(number).padStart(2, "0");
                  const full = hour.clips >= perHour - 1;
                  const chosen = startClock.slice(0, 2) === label;

                  return (
                    <button
                      key={label}
                      type="button"
                      disabled={hour.clips === 0}
                      onClick={() => {
                        setStartClock(`${label}:00`);
                        forget();
                      }}
                      title={
                        hour.clips === 0
                          ? "Nothing stored"
                          : `${hour.clips} clips, ${size(hour.bytes)}`
                      }
                      className={`rounded-lg px-1 py-1.5 text-center text-xs font-semibold ring-1 transition ${
                        hour.clips === 0
                          ? "bg-ivory text-slate-300 ring-coffee/15"
                          : full
                            ? "bg-emerald-100 text-emerald-900 ring-emerald-200 hover:bg-emerald-200"
                            : "bg-amber-100 text-amber-900 ring-amber-200 hover:bg-amber-200"
                      } ${chosen && hour.clips > 0 ? "outline outline-2 outline-coffee" : ""}`}
                    >
                      {label}
                      <span className="block font-normal">
                        {hour.clips || "-"}
                      </span>
                    </button>
                  );
                })}
              </div>

              <p className="mt-2 text-xs text-slate-500">
                The number is the clips in that hour; a full hour has{" "}
                {Math.round(perHour)}. Amber means some of the hour is
                missing.
              </p>
            </>
          )}
        </div>
      )}

      <div className="mt-6 flex flex-wrap items-end gap-3 text-sm">
        <label className="block">
          <span className="text-slate-600">From</span>
          <input
            type="time"
            value={startClock}
            onChange={(event) => {
              setStartClock(event.target.value);
              forget();
            }}
            className="mt-1 block rounded-xl border border-coffee/30 bg-ivory px-3 py-2"
          />
        </label>

        <label className="block">
          <span className="text-slate-600">Length</span>
          <select
            value={minutes}
            onChange={(event) => {
              setMinutes(Number(event.target.value));
              forget();
            }}
            className="mt-1 block rounded-xl border border-coffee/30 bg-ivory px-3 py-2"
          >
            {lengths.map((length) => (
              <option key={length} value={length}>
                {minutesText(length)}
              </option>
            ))}
          </select>
        </label>

        <button
          type="button"
          onClick={check}
          disabled={pending !== null || !ready}
          className="flex items-center gap-2 rounded-xl bg-coffee px-4 py-2 font-semibold text-white disabled:opacity-50"
        >
          <Search size={15} />
          {pending === "check" ? "Looking..." : "Check this stretch"}
        </button>
      </div>

      {error && (
        <p className="mt-4 text-sm text-red-700">{error}</p>
      )}

      {found && (
        <div className="mt-4 rounded-2xl bg-coffee/5 p-4 text-sm">
          {found.clips > 0 ? (
            <p className="text-slate-700">
              <span className="font-semibold text-slate-900">
                {found.clips} clips, about {size(found.bytes)}.
              </span>{" "}
              The file runs from {clock(found.first_start)} to{" "}
              {clock(found.last_end)}: whole clips are sent, so it may
              start a little earlier and end a little later than asked.
              {found.missing_seconds > 10 && (
                <>
                  {" "}About {found.missing_seconds} seconds in between
                  were not recorded and are left out.
                </>
              )}
            </p>
          ) : null}

          {found.allowed ? (
            <>
              <button
                type="button"
                onClick={download}
                disabled={pending !== null}
                className="mt-3 flex items-center gap-2 rounded-xl bg-emerald-600 px-4 py-2 font-semibold text-white disabled:opacity-50"
              >
                <Download size={15} />
                Download {found.file_name}
              </button>

              {found.needs_password && (
                <p className="mt-2 text-xs text-slate-500">
                  Longer than {minutesText(passwordOver)}: it asks for
                  the admin password first.
                </p>
              )}
            </>
          ) : (
            <p className={`${found.clips > 0 ? "mt-3 " : ""}font-semibold text-red-700`}>
              {found.reason}
            </p>
          )}
        </div>
      )}

      {/* The browser is sent here to fetch the file. */}
      <a ref={linkRef} href="/" download className="hidden">
        download
      </a>
    </section>
  );
}
