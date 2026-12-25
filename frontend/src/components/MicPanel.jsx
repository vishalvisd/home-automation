import { useEffect, useRef, useState } from "react";
import {
  Download,
  Lock,
  Mic,
  Save,
  Square,
  RotateCcw,
  Trash2,
  Volume2,
} from "lucide-react";

import { ChangePasswordDialog } from "./AdminGate";
import { SwitchOutputs, VoiceBox } from "./SwitchOutputs";
import VisitorsPanel from "./VisitorsPanel";
import {
  changePassphrase,
  createPassphrase,
  downloadMicSound,
  forgetPassphrase,
  getMicDiskDay,
  getMicSettings,
  getMicStatus,
  getVoiceStatus,
  getPassphraseState,
  hasPassphrase,
  removeMicModule,
  restartMicModule,
  saveMicModule,
  saveMicSettings,
  saveVoiceKey,
  setMicOutput,
  unlock,
} from "../services/micApi";
import { startMicLive } from "../services/micLivePlayer";


const REFRESH_SECONDS = 5;

// Clock times are shown and typed in India time, wherever the browser
// is. India has no summer time, so the difference never changes.
const INDIA_OFFSET_SECONDS = 5.5 * 3600;

const SETTING_FIELDS = [
  ["keep_minutes", "Keep the last", "minutes of every module"],
  ["ram_limit_mb", "All modules together may use", "MB of RAM"],
  ["opus_bitrate_kbps", "Stored sound quality", "kbps (Opus)"],
];

const QUICK_RANGES = [
  ["Last 5 min", 5],
  ["Last 15 min", 15],
  ["Last hour", 60],
];


function clock(epochSeconds) {
  return new Date(epochSeconds * 1000).toLocaleTimeString("en-GB", {
    timeZone: "Asia/Kolkata",
  });
}


function clockOfIso(text) {
  return text ? clock(new Date(text).getTime() / 1000) : "never";
}


function span(seconds) {
  const whole = Math.max(0, Math.round(seconds));

  if (whole < 60) {
    return `${whole} s`;
  }

  if (whole < 3600) {
    return `${Math.floor(whole / 60)} min ${whole % 60} s`;
  }

  const minutes = Math.floor((whole % 3600) / 60);

  return minutes === 0
    ? `${Math.floor(whole / 3600)} h`
    : `${Math.floor(whole / 3600)} h ${minutes} min`;
}


// "18:40:00" typed as India time -> seconds since 1970. A time that is
// still to come today is taken as yesterday's.
function epochOfClock(text) {
  const [hours, minutes, seconds = 0] = text.split(":").map(Number);

  if (Number.isNaN(hours) || Number.isNaN(minutes)) {
    return null;
  }

  const now = Date.now() / 1000;
  const indiaMidnight =
    Math.floor((now + INDIA_OFFSET_SECONDS) / 86400) * 86400
    - INDIA_OFFSET_SECONDS;

  let moment = indiaMidnight + hours * 3600 + minutes * 60 + seconds;

  if (moment > now + 60) {
    moment -= 86400;
  }

  return moment;
}


function nowSeconds() {
  return Date.now() / 1000;
}


// A day ("2026-12-06") and a clock time typed as India time -> seconds
// since 1970.
function epochOfDayClock(day, text) {
  const [year, month, date] = day.split("-").map(Number);
  const [hours, minutes, seconds = 0] = text.split(":").map(Number);

  if ([year, month, date, hours, minutes].some(Number.isNaN)) {
    return null;
  }

  return (
    Date.UTC(year, month - 1, date, hours, minutes, seconds) / 1000
    - INDIA_OFFSET_SECONDS
  );
}


// "2026-12-06" -> "6 Dec 2026"
function dayLabel(day) {
  const [year, month, date] = day.split("-").map(Number);

  return new Date(Date.UTC(year, month - 1, date)).toLocaleDateString(
    "en-GB",
    { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" },
  );
}


function signalWord(dbm) {
  if (dbm === 0) {
    return "not connected";
  }

  if (dbm >= -67) {
    return "good";
  }

  return dbm >= -75 ? "fair" : "weak";
}


export default function MicPanel({ active }) {
  // The microphones are behind a passphrase of their own, checked by
  // the backend.
  //   "checking"  asking the backend whether one has been set
  //   "unset"     none yet: this visit sets it
  //   "locked"    one is set: ask for it
  //   "open"      accepted
  const [gate, setGate] = useState("checking");
  const [typed, setTyped] = useState("");
  const [typedAgain, setTypedAgain] = useState("");
  const [gateError, setGateError] = useState(null);
  const [gateBusy, setGateBusy] = useState(false);
  const [changingPassphrase, setChangingPassphrase] = useState(false);

  const [status, setStatus] = useState(null);
  const [settings, setSettings] = useState(null);
  const [voice, setVoice] = useState(null);
  const [names, setNames] = useState({});
  const [pending, setPending] = useState(null);
  const [message, setMessage] = useState(null);
  const [error, setError] = useState(null);

  // Live listening: one module at a time.
  const [liveModule, setLiveModule] = useState(null);
  const [livePeak, setLivePeak] = useState(0);
  const [loudness, setLoudness] = useState(8);
  const [level, setLevel] = useState(true);
  const player = useRef(null);

  // Download: one module's form is open at a time.
  const [downloadModule, setDownloadModule] = useState(null);
  const [fromClock, setFromClock] = useState("");
  const [toClock, setToClock] = useState("");
  const [format, setFormat] = useState("mp3");
  const [levelDownload, setLevelDownload] = useState(true);
  // From RAM (the last hours) or from the USB disk (older days).
  const [downloadSource, setDownloadSource] = useState("ram");
  const [diskDay, setDiskDay] = useState("");
  // What the disk holds on the chosen day, once asked for.
  const [diskLook, setDiskLook] = useState(null);

  function stopLive() {
    if (player.current) {
      player.current.stop();
      player.current = null;
    }

    setLiveModule(null);
    setLivePeak(0);
  }

  // The backend no longer accepts the passphrase (it was removed on
  // the Pi): back to the passphrase screen.
  function lockIfRefused(requestError) {
    if (requestError.status === 401 || requestError.status === 403) {
      stopLive();
      forgetPassphrase();
      setGate(requestError.status === 403 ? "unset" : "locked");
      setStatus(null);
      setSettings(null);
      return true;
    }

    return false;
  }

  function showError(requestError) {
    if (!lockIfRefused(requestError)) {
      setMessage(null);
      setError(requestError.message);
    }
  }

  async function refreshStatus() {
    try {
      const fresh = await getMicStatus();
      setStatus(fresh);

      // Only asked for when some module switches things.
      if (fresh.modules.some((module) => module.output_names?.length > 0)) {
        setVoice(await getVoiceStatus());
      }
    } catch (requestError) {
      showError(requestError);
    }
  }

  async function loadAll() {
    setSettings(await getMicSettings());
    setStatus(await getMicStatus());
  }

  async function checkGate() {
    try {
      const state = await getPassphraseState();

      if (!state.set) {
        setGate("unset");
      } else if (hasPassphrase()) {
        setGate("open");
        await loadAll();
      } else {
        setGate("locked");
      }
    } catch (requestError) {
      setGateError(requestError.message);
    }
  }

  async function submitPassphrase(event) {
    event.preventDefault();

    if (gate === "unset" && typed !== typedAgain) {
      setGateError("The two passphrases are not the same.");
      return;
    }

    setGateBusy(true);
    setGateError(null);

    try {
      if (gate === "unset") {
        await createPassphrase(typed);
      } else {
        await unlock(typed);
      }

      setTyped("");
      setTypedAgain("");
      setGate("open");
      await loadAll();
    } catch (requestError) {
      // 409: someone set one in the meantime. Ask for it instead.
      if (requestError.status === 409) {
        setGate("locked");
      }

      setGateError(requestError.message);
    } finally {
      setGateBusy(false);
    }
  }

  async function act(key, work, done) {
    setPending(key);

    try {
      await work();
      setError(null);
      setMessage(done);
      await refreshStatus();
    } catch (requestError) {
      showError(requestError);
    } finally {
      setPending(null);
    }
  }

  function saveSettings() {
    act(
      "settings",
      async () => {
        setSettings(
          await saveMicSettings({
            enabled: settings.enabled,
            keep_minutes: Number(settings.keep_minutes),
            ram_limit_mb: Number(settings.ram_limit_mb),
            opus_bitrate_kbps: Number(settings.opus_bitrate_kbps),
            disk_copy_enabled: settings.disk_copy_enabled !== false,
          }),
        );
      },
      "Settings saved.",
    );
  }

  // The voice settings are saved with the others, which stay as the
  // Pi has them.
  function saveVoice(change, afterwards) {
    act(
      "voice",
      async () => {
        const present = await getMicSettings();

        setSettings(
          await saveMicSettings({
            enabled: present.enabled,
            keep_minutes: present.keep_minutes,
            ram_limit_mb: present.ram_limit_mb,
            opus_bitrate_kbps: present.opus_bitrate_kbps,
            disk_copy_enabled: present.disk_copy_enabled !== false,
            ...change,
          }),
        );

        if (afterwards) {
          afterwards();
        }
      },
      "Voice settings saved.",
    );
  }

  function setOutput(module, number, on) {
    act(
      `output-${module.id}-${number}`,
      async () => {
        await setMicOutput(module.id, number, on);
        // The module answers with its new state a moment later; the
        // fresh look that follows should already show it.
        await new Promise((resolve) => setTimeout(resolve, 400));
      },
      `Asked: ${module.output_names[number - 1]} ${on ? "on" : "off"}.`,
    );
  }

  function saveOutputNames(module, names, afterwards) {
    act(
      `outputs-${module.id}`,
      async () => {
        await saveMicModule(module.id, {
          name: module.name,
          enabled: module.enabled,
          output_names: names,
        });
        afterwards();
      },
      "Names saved. They are listened for from now on.",
    );
  }

  function saveKey(key, afterwards) {
    act(
      "voice-key",
      async () => {
        setVoice(await saveVoiceKey(key));

        if (afterwards) {
          afterwards();
        }
      },
      key ? "The service took the key. It is saved." : "Key removed.",
    );
  }

  function saveName(module) {
    act(
      `name-${module.id}`,
      async () => {
        await saveMicModule(module.id, {
          name: names[module.id] ?? module.name,
          enabled: module.enabled,
        });

        setNames((current) => {
          const next = { ...current };
          delete next[module.id];
          return next;
        });
      },
      "Room name saved.",
    );
  }

  function switchModule(module) {
    if (module.enabled && liveModule === module.id) {
      stopLive();
    }

    act(
      `switch-${module.id}`,
      () =>
        saveMicModule(module.id, {
          name: module.name,
          enabled: !module.enabled,
        }),
      module.enabled
        ? "Module switched off. Its sound is no longer stored."
        : "Module switched on.",
    );
  }

  // The size a module sends its sound in. The Pi tells the module at
  // once; on "auto" the module picks the size by itself.
  function chooseSend(module, send) {
    act(
      `send-${module.id}`,
      () =>
        saveMicModule(module.id, {
          name: module.name,
          enabled: module.enabled,
          send,
        }),
      send === "auto"
        ? "The module now picks its sound size by itself."
        : `Sound size set to ${send}. The module is told at once.`,
    );
  }

  // How strongly a module's radio sends. Low is for a module right
  // beside its access point; the module obeys it only while its signal
  // is strong enough.
  function choosePower(module, power) {
    act(
      `power-${module.id}`,
      () =>
        saveMicModule(module.id, {
          name: module.name,
          enabled: module.enabled,
          power,
        }),
      power === "auto"
        ? "The module now picks its sending power by its signal."
        : `Sending power set to ${power}. The module is told at once.`,
    );
  }

  // Start a module again, as after a power cut: it joins the Wi-Fi
  // afresh, which has cured a connection stuck in a slow state.
  function restartModule(module) {
    const sure = window.confirm(
      `Restart ${module.name || module.id}? It is away for about 10 `
        + "seconds, and that much of its sound is not recorded.",
    );

    if (!sure) {
      return;
    }

    if (liveModule === module.id) {
      stopLive();
    }

    act(
      `restart-${module.id}`,
      () => restartMicModule(module.id),
      "Restart asked. The module is back in about 10 seconds.",
    );
  }

  function removeModule(module) {
    const sure = window.confirm(
      `Remove ${module.name || module.id} from the list and delete its `
        + "sound stored in RAM? A module that still has power calls "
        + "again within seconds and is added as a new one. What is on "
        + "the USB disk stays there until those days are deleted, and "
        + "can be downloaded only while the module is on the list.",
    );

    if (!sure) {
      return;
    }

    if (liveModule === module.id) {
      stopLive();
    }

    act(
      `remove-${module.id}`,
      () => removeMicModule(module.id),
      "Module removed.",
    );
  }

  function toggleLive(module) {
    if (liveModule === module.id) {
      stopLive();
      return;
    }

    stopLive();
    setError(null);
    setLiveModule(module.id);

    player.current = startMicLive(module.id, {
      loudness,
      level,
      onLevel: (peak) => setLivePeak(peak),
      onStop: (stopError) => {
        player.current = null;
        setLiveModule(null);
        setLivePeak(0);

        if (stopError) {
          showError(stopError);
        }
      },
    });
  }

  function changeLoudness(value) {
    setLoudness(value);

    if (player.current) {
      player.current.setLoudness(value);
    }
  }

  function changeLevel(value) {
    setLevel(value);

    if (player.current) {
      player.current.setLevel(value);
    }
  }

  function setRange(start, end) {
    setFromClock(clock(start));
    setToClock(clock(end));
  }

  function chooseSource(module, source) {
    const days = module.disk_days || [];

    setDownloadSource(source);
    setDiskLook(null);

    if (source === "disk") {
      // The newest day on the disk, its first hour.
      setDiskDay(days.length > 0 ? days[days.length - 1] : "");
      setFromClock("00:00:00");
      setToClock("01:00:00");
    } else {
      const now = nowSeconds();

      setRange(now - 300, now);
    }
  }

  function openDownload(module) {
    if (downloadModule === module.id) {
      setDownloadModule(null);
      return;
    }

    // Nothing in RAM (the module is away): what the disk holds.
    chooseSource(module, module.stored ? "ram" : "disk");
    setDownloadModule(module.id);
  }

  function lookAtDiskDay(module) {
    act(
      `look-${module.id}`,
      async () => {
        setDiskLook({
          moduleId: module.id,
          ...(await getMicDiskDay(module.id, diskDay)),
        });
      },
      null,
    );
  }

  function download(module) {
    const fromDisk = downloadSource === "disk";

    if (fromDisk && !diskDay) {
      setError("Choose a day.");
      return;
    }

    const start = fromDisk
      ? epochOfDayClock(diskDay, fromClock)
      : epochOfClock(fromClock);
    let end = fromDisk
      ? epochOfDayClock(diskDay, toClock)
      : epochOfClock(toClock);

    if (start === null || end === null) {
      setError("Give a start and an end time.");
      return;
    }

    // "23:50 to 00:10": the end is on the next day.
    if (end <= start) {
      end += 86400;
    }

    act(
      `download-${module.id}`,
      async () => {
        const file = await downloadMicSound(module.id, {
          start,
          end,
          format,
          level: format === "mp3" && levelDownload,
          source: downloadSource,
        });

        const address = URL.createObjectURL(file.blob);
        const link = document.createElement("a");

        link.href = address;
        link.download = file.name;
        document.body.appendChild(link);
        link.click();
        link.remove();
        setTimeout(() => URL.revokeObjectURL(address), 60000);
      },
      "Download ready.",
    );
  }

  useEffect(() => {
    checkGate().catch(showError);

    return () => {
      if (player.current) {
        player.current.stop();
      }
    };
    // Runs once, when the page loads.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (gate !== "open" || !active) {
      return undefined;
    }

    refreshStatus();

    const timer = window.setInterval(
      refreshStatus,
      REFRESH_SECONDS * 1000,
    );

    return () => window.clearInterval(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [gate, active]);

  const storage = status?.storage;
  // The copy of the sound on the USB disk, as the last batch left it.
  const disk = storage?.disk;

  return (
    <section className="mt-8 rounded-3xl border border-coffee/15 bg-ivory p-6 shadow-sm">
      {/*
        Until the passphrase is accepted, nothing on this tab says what
        it is: the owner does not want others who see the page to learn
        that the home has room microphones. The tab itself is called
        "Over" for the same reason. Keep it that way.
      */}
      <div className="flex items-start gap-4">
        <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-coffee text-white">
          {gate === "open" ? <Mic size={23} /> : <Lock size={23} />}
        </div>

        <div>
          <h2 className="text-xl font-semibold text-slate-950">
            Over
          </h2>

          {gate === "open" && (
            <p className="mt-1 text-sm text-slate-600">
              The room microphone modules. The Pi keeps the last
              {" "}{storage ? span(storage.keep_minutes * 60) : "two hours"}{" "}
              of every module in RAM. Listen live, or download a stretch
              of it.
              {disk?.running
                && " The sound also goes to the USB disk with every batch of the cameras' disk copy, and is kept there as long as the video."}
            </p>
          )}
        </div>
      </div>

      {gate === "checking" && gateError && (
        <p className="mt-6 text-sm text-red-700">{gateError}</p>
      )}

      {(gate === "unset" || gate === "locked") && (
        <form
          onSubmit={submitPassphrase}
          className="mt-6 max-w-md rounded-2xl border border-coffee/15 bg-coffee/5 p-5"
        >
          <div className="flex items-center gap-2 font-semibold text-slate-900">
            <Lock size={17} />
            {gate === "unset" ? "Set a passphrase" : "Passphrase"}
          </div>

          <p className="mt-2 text-sm text-slate-600">
            {gate === "unset"
              ? "This part is kept behind a passphrase of its own. None is set yet: choose one now."
              : "This part asks for a passphrase."}
          </p>

          <input
            type="password"
            value={typed}
            onChange={(event) => setTyped(event.target.value)}
            placeholder="Passphrase"
            autoComplete={
              gate === "unset" ? "new-password" : "current-password"
            }
            className="mt-4 w-full rounded-xl border border-coffee/30 bg-ivory px-3 py-2 text-sm"
          />

          {gate === "unset" && (
            <input
              type="password"
              value={typedAgain}
              onChange={(event) => setTypedAgain(event.target.value)}
              placeholder="The same passphrase again"
              autoComplete="new-password"
              className="mt-3 w-full rounded-xl border border-coffee/30 bg-ivory px-3 py-2 text-sm"
            />
          )}

          <button
            type="submit"
            disabled={gateBusy || typed.length === 0}
            className="mt-4 rounded-xl bg-coffee px-4 py-2 text-sm font-semibold text-white disabled:opacity-50"
          >
            {gate === "unset" ? "Set passphrase" : "Open"}
          </button>

          {gateError && (
            <p className="mt-3 text-sm text-red-700">{gateError}</p>
          )}

          <p className="mt-4 text-xs text-slate-500">
            Forgotten? How to set a new one is written in SETUP_PI.md.
            It is not the admin password.
          </p>
        </form>
      )}

      {gate === "open" && status && (
        <>
          <div className="mt-6 flex flex-wrap gap-2 text-sm">
            <span
              className={`rounded-full px-3 py-1 font-semibold ${
                status.listening
                  ? "bg-emerald-100 text-emerald-700"
                  : "bg-red-100 text-red-700"
              }`}
            >
              {status.listening
                ? `Waiting for modules on port ${status.port}`
                : status.enabled
                  ? "Not receiving"
                  : "Switched off"}
            </span>

            <span className="rounded-full bg-coffee/10 px-3 py-1 text-slate-700">
              Stored: {storage.used_mb} of {storage.ram_limit_mb} MB
            </span>

            <span className="rounded-full bg-coffee/10 px-3 py-1 text-slate-700">
              RAM disk free: {storage.ram_free_mb} MB
            </span>

            {disk?.running && (
              <span className="rounded-full bg-coffee/10 px-3 py-1 text-slate-700">
                USB disk: {disk.waiting_files} min waiting for the next
                batch
                {disk.last_copied_at
                  && `, last copied at ${clockOfIso(disk.last_copied_at)}`}
              </span>
            )}

            {disk?.enabled && !disk.running && (
              <span className="rounded-full bg-amber-100 px-3 py-1 text-amber-700">
                USB disk: the cameras' disk copy is off, so the sound
                stays in RAM only
              </span>
            )}

            {disk?.failed_files > 0 && (
              <span className="rounded-full bg-red-100 px-3 py-1 text-red-700">
                USB disk: {disk.failed_files} min not copied
                {disk.last_error && ` (${disk.last_error})`}
              </span>
            )}

            {storage.deleted_for_ram > 0 && (
              <span className="rounded-full bg-amber-100 px-3 py-1 text-amber-700">
                Gave way to the cameras: {storage.deleted_for_ram} min,
                last at {clockOfIso(storage.last_gave_way_at)}
              </span>
            )}
          </div>

          {status.last_error && (
            <p className="mt-3 text-sm text-red-700">{status.last_error}</p>
          )}

          {!status.ffmpeg_found && (
            <p className="mt-3 text-sm text-red-700">
              ffmpeg is not installed on the Pi, so no sound is stored.
            </p>
          )}

          <div className="mt-5 flex flex-wrap items-center gap-x-6 gap-y-3 rounded-2xl bg-coffee/5 p-4 text-sm text-slate-700">
            <span className="font-semibold text-slate-900">
              Live listening
            </span>

            <label className="flex items-center gap-2">
              Loudness
              <input
                type="range"
                min="1"
                max="40"
                step="1"
                value={loudness}
                onChange={(event) =>
                  changeLoudness(Number(event.target.value))
                }
              />
              <span className="w-10">{loudness}x</span>
            </label>

            <label className="flex items-center gap-2">
              <input
                type="checkbox"
                checked={level}
                onChange={(event) => changeLevel(event.target.checked)}
              />
              Level the volume
            </label>

            <span className="text-xs text-slate-500">
              The sound is stored as the module sends it, which is
              quiet. These only change what you hear.
            </span>
          </div>

          {settings
            && status.modules.some((module) => module.output_names?.length > 0) && (
            <VoiceBox
              settings={settings}
              voice={voice}
              pending={pending}
              onSave={saveVoice}
              onSaveKey={saveKey}
            />
          )}

          {status.modules.length === 0 && (
            <p className="mt-6 text-sm text-slate-600">
              No module has called yet. A module that has power and
              Wi-Fi appears here by itself within seconds.
            </p>
          )}

          <div className="mt-5 grid gap-5 lg:grid-cols-2">
            {status.modules.map((module) => {
              const health = module.health || {};
              const signal = Number(health.wifi_signal || 0);
              const stored = module.stored;
              const stretches = stored ? stored.stretches : [];
              const diskDays = module.disk_days || [];
              const fromDisk = downloadSource === "disk";
              const looked =
                diskLook
                && diskLook.moduleId === module.id
                && diskLook.day === diskDay
                  ? diskLook
                  : null;
              const isLive = liveModule === module.id;
              const light = !module.connected
                ? "bg-red-500"
                : module.enabled && module.recording
                  ? "bg-emerald-500"
                  : "bg-amber-400";

              return (
                <div
                  key={module.id}
                  className="rounded-2xl border border-coffee/15 p-5"
                >
                  <div className="flex items-start justify-between gap-3">
                    <div className="flex items-center gap-3">
                      <span className={`h-3 w-3 rounded-full ${light}`} />

                      <div>
                        <h3 className="font-semibold text-slate-900">
                          {module.name || module.id}
                        </h3>

                        <p className="text-xs text-slate-500">
                          {module.id}
                          {" · "}
                          {!module.connected
                            ? "not connected"
                            : !module.enabled
                              ? "connected, switched off"
                              : module.recording
                                ? "connected, storing"
                                : "connected, not storing"}
                        </p>
                      </div>
                    </div>

                    <button
                      type="button"
                      onClick={() => switchModule(module)}
                      disabled={pending !== null}
                      className={`rounded-xl px-3 py-2 text-xs font-semibold disabled:opacity-50 ${
                        module.enabled
                          ? "bg-emerald-600 text-white"
                          : "bg-coffee/15 text-slate-700"
                      }`}
                    >
                      {module.enabled ? "On" : "Off"}
                    </button>
                  </div>

                  {module.recorder_error && (
                    <p className="mt-3 text-sm text-red-700">
                      {module.recorder_error}
                    </p>
                  )}

                  <dl className="mt-4 grid grid-cols-2 gap-x-4 gap-y-2 text-sm">
                    {module.connected ? (
                      <>
                        <dt className="text-slate-500">Wi-Fi signal</dt>
                        <dd className="text-slate-900">
                          {signal} dBm ({signalWord(signal)})
                        </dd>

                        <dt className="text-slate-500">Microphone level</dt>
                        <dd className="text-slate-900">
                          {health.mic_peak ?? "?"} of 32767
                          {health.mic_peak === "0" && " (no sound: check the wires)"}
                        </dd>

                        <dt className="text-slate-500">Firmware</dt>
                        <dd className="text-slate-900">
                          {module.firmware_version || "?"}
                          {health.trial === "yes" && " (on trial)"}
                        </dd>

                        <dt className="text-slate-500">Running for</dt>
                        <dd className="text-slate-900">
                          {health.uptime ? span(Number(health.uptime)) : "?"}
                        </dd>

                        <dt className="text-slate-500">Connected since</dt>
                        <dd className="text-slate-900">
                          {clockOfIso(module.connected_at)}
                        </dd>

                        <dt className="text-slate-500">Sound lost on the way</dt>
                        <dd className="text-slate-900">
                          {span((module.frames_lost || 0) * 0.016)}
                        </dd>

                        <dt className="text-slate-500">Sound size</dt>
                        <dd className="text-slate-900">
                          {module.can_be_told ? (
                            <span className="flex flex-wrap items-center gap-x-2 gap-y-1">
                              <select
                                value={module.send || "auto"}
                                onChange={(event) =>
                                  chooseSend(module, event.target.value)
                                }
                                disabled={pending !== null}
                                aria-label="Sound size"
                                title="A weak Wi-Fi link cannot carry the sound at its full size. Smaller sizes get through; Smallest sounds like a telephone call."
                                className="rounded-lg border border-coffee/30 bg-ivory px-2 py-1 text-sm"
                              >
                                <option value="auto">Automatic</option>
                                <option value="full">Full</option>
                                <option value="small">Small (a quarter)</option>
                                <option value="smallest">Smallest (an eighth)</option>
                              </select>

                              <span className="text-slate-600">
                                now {health.send || "?"}
                                {Number(health.queue) >= 25
                                  && `, waiting queue ${health.queue}% full`}
                                {Number(health.restarts) > 0
                                  && `, restarted itself ${health.restarts} time(s) in a row without it helping`}
                              </span>
                            </span>
                          ) : (
                            "full (this firmware cannot send smaller)"
                          )}
                        </dd>

                        {module.can_set_power && (
                          <>
                            <dt className="text-slate-500">Sending power</dt>
                            <dd className="text-slate-900">
                              <span className="flex flex-wrap items-center gap-x-2 gap-y-1">
                                <select
                                  value={module.power || "auto"}
                                  onChange={(event) =>
                                    choosePower(module, event.target.value)
                                  }
                                  disabled={pending !== null}
                                  aria-label="Sending power"
                                  title="A module right beside its access point does not need full power, and its strong radio bursts can be heard as a buzz in the microphone. Low is obeyed only while the signal is strong enough."
                                  className="rounded-lg border border-coffee/30 bg-ivory px-2 py-1 text-sm"
                                >
                                  <option value="auto">Automatic</option>
                                  <option value="full">Full</option>
                                  <option value="low">Low</option>
                                </select>

                                <span className="text-slate-600">
                                  now {health.power || "?"}
                                  {module.power === "low" && health.power === "full"
                                    && " (the signal is too weak for low)"}
                                </span>
                              </span>
                            </dd>
                          </>
                        )}
                      </>
                    ) : (
                      <>
                        <dt className="text-slate-500">First seen</dt>
                        <dd className="text-slate-900">
                          {clockOfIso(module.first_seen_at)}
                        </dd>
                      </>
                    )}

                    <dt className="text-slate-500">Stored in RAM</dt>
                    <dd className="text-slate-900">
                      {stored
                        ? `${stored.mb} MB, since ${clockOfIso(stored.oldest_at)}`
                        : "nothing"}
                    </dd>

                    {(disk?.enabled || diskDays.length > 0) && (
                      <>
                        <dt className="text-slate-500">On the USB disk</dt>
                        <dd className="text-slate-900">
                          {diskDays.length === 0
                            ? "nothing yet"
                            : diskDays.length === 1
                              ? dayLabel(diskDays[0])
                              : `${diskDays.length} days, ${dayLabel(diskDays[0])} to ${dayLabel(diskDays[diskDays.length - 1])}`}
                        </dd>
                      </>
                    )}
                  </dl>

                  <div className="mt-4 flex gap-2">
                    <input
                      type="text"
                      value={names[module.id] ?? module.name}
                      onChange={(event) =>
                        setNames({
                          ...names,
                          [module.id]: event.target.value,
                        })
                      }
                      placeholder="Room name"
                      maxLength={40}
                      className="min-w-0 flex-1 rounded-xl border border-coffee/30 px-3 py-2 text-sm"
                    />

                    <button
                      type="button"
                      onClick={() => saveName(module)}
                      disabled={
                        pending !== null
                        || (names[module.id] ?? module.name) === module.name
                      }
                      className="flex items-center gap-2 rounded-xl bg-coffee px-3 py-2 text-sm font-semibold text-white disabled:opacity-50"
                    >
                      <Save size={15} />
                      Save
                    </button>
                  </div>

                  {module.output_names?.length > 0 && (
                    <SwitchOutputs
                      module={module}
                      pending={pending}
                      onSetOutput={setOutput}
                      onSaveNames={saveOutputNames}
                    />
                  )}

                  <div className="mt-4 flex flex-wrap gap-2">
                    <button
                      type="button"
                      onClick={() => toggleLive(module)}
                      disabled={!module.enabled || !module.connected}
                      className={`flex items-center gap-2 rounded-xl px-4 py-2 text-sm font-semibold disabled:opacity-50 ${
                        isLive
                          ? "bg-red-600 text-white"
                          : "bg-emerald-600 text-white"
                      }`}
                    >
                      {isLive ? <Square size={15} /> : <Volume2 size={15} />}
                      {isLive ? "Stop listening" : "Listen live"}
                    </button>

                    <button
                      type="button"
                      onClick={() => openDownload(module)}
                      disabled={!stored && diskDays.length === 0}
                      className="flex items-center gap-2 rounded-xl bg-coffee/10 px-4 py-2 text-sm font-semibold text-slate-700 disabled:opacity-50"
                    >
                      <Download size={15} />
                      Download
                    </button>

                    {module.can_restart && (
                      <button
                        type="button"
                        onClick={() => restartModule(module)}
                        disabled={pending !== null}
                        title="Start the module again, as after a power cut. It joins the Wi-Fi afresh; away for about 10 seconds."
                        className="ml-auto flex items-center gap-2 rounded-xl border border-coffee/15 px-3 py-2 text-sm font-semibold text-slate-600 disabled:opacity-50"
                      >
                        <RotateCcw size={15} />
                        Restart
                      </button>
                    )}

                    <button
                      type="button"
                      onClick={() => removeModule(module)}
                      disabled={pending !== null}
                      className={`${module.can_restart ? "" : "ml-auto "}flex items-center gap-2 rounded-xl border border-coffee/15 px-3 py-2 text-sm font-semibold text-slate-600 disabled:opacity-50`}
                    >
                      <Trash2 size={15} />
                      Remove
                    </button>
                  </div>

                  {isLive && (
                    <div className="mt-3">
                      <div className="h-2 overflow-hidden rounded-full bg-coffee/10">
                        <div
                          className="h-full bg-emerald-500 transition-all"
                          style={{
                            width: `${Math.min(100, (livePeak * loudness * 100) / 32767)}%`,
                          }}
                        />
                      </div>

                      <p className="mt-1 text-xs text-slate-500">
                        Live, about half a second behind. The bar moves
                        with the sound that arrives.
                      </p>
                    </div>
                  )}

                  {downloadModule === module.id && (
                    <div className="mt-4 rounded-2xl bg-coffee/5 p-4 text-sm">
                      {(disk?.enabled || diskDays.length > 0) && (
                        <div className="mb-4 flex flex-wrap gap-2">
                          {[
                            ["ram", "From RAM (the last hours)"],
                            ["disk", "From the USB disk (older)"],
                          ].map(([key, label]) => (
                            <button
                              key={key}
                              type="button"
                              onClick={() => chooseSource(module, key)}
                              aria-pressed={downloadSource === key}
                              className={`rounded-xl px-3 py-2 text-xs font-semibold ${
                                downloadSource === key
                                  ? "bg-coffee text-white"
                                  : "bg-ivory text-slate-700 ring-1 ring-coffee/15"
                              }`}
                            >
                              {label}
                            </button>
                          ))}
                        </div>
                      )}

                      {fromDisk && diskDays.length === 0 && (
                        <p className="text-slate-700">
                          Nothing of this module is on the USB disk yet.
                          The sound is copied with every batch of the
                          cameras' disk copy; the days are listed here
                          after the next one.
                        </p>
                      )}

                      {fromDisk && diskDays.length > 0 && (
                        <>
                          <p className="font-semibold text-slate-900">
                            On the USB disk (India time)
                          </p>

                          <div className="mt-2 flex flex-wrap items-end gap-3">
                            <label className="block">
                              <span className="text-slate-600">Day</span>
                              <select
                                value={diskDay}
                                onChange={(event) => {
                                  setDiskDay(event.target.value);
                                  setDiskLook(null);
                                }}
                                className="mt-1 block rounded-xl border border-coffee/30 bg-ivory px-3 py-2"
                              >
                                {[...diskDays].reverse().map((day) => (
                                  <option key={day} value={day}>
                                    {dayLabel(day)}
                                  </option>
                                ))}
                              </select>
                            </label>

                            <button
                              type="button"
                              onClick={() => lookAtDiskDay(module)}
                              disabled={pending !== null || !diskDay}
                              className="rounded-xl bg-ivory px-3 py-2 text-xs font-semibold text-slate-700 ring-1 ring-coffee/15 disabled:opacity-50"
                            >
                              {pending === `look-${module.id}`
                                ? "Waking the disk..."
                                : "Show what the disk holds that day"}
                            </button>
                          </div>

                          {looked && (
                            <ul className="mt-3 space-y-1 text-slate-700">
                              {looked.stretches.length === 0 && (
                                <li>No sound of that day is on the disk.</li>
                              )}

                              {looked.stretches.length > 12 && (
                                <li className="text-slate-500">
                                  {looked.stretches.length - 12} earlier
                                  stretch(es) not shown
                                </li>
                              )}

                              {looked.stretches.slice(-12).map((stretch) => (
                                <li key={stretch.start}>
                                  <button
                                    type="button"
                                    onClick={() =>
                                      setRange(stretch.start, stretch.end)
                                    }
                                    className="underline decoration-coffee/40"
                                  >
                                    {clock(stretch.start)} to{" "}
                                    {clock(stretch.end)}
                                  </button>
                                  {" "}({span(stretch.end - stretch.start)})
                                </li>
                              ))}

                              {looked.stretches.length > 0 && (
                                <li className="text-xs text-slate-500">
                                  {looked.mb} MB that day.
                                  {looked.stretches.length > 1
                                    && " Between two stretches nothing is stored."}
                                </li>
                              )}
                            </ul>
                          )}

                          <p className="mt-3 text-xs text-slate-500">
                            The days are as the Pi found them at the last
                            batch
                            {disk?.days_read_at
                              && `, at ${clockOfIso(disk.days_read_at).slice(0, 5)}`}
                            . Looking at a day or downloading from it
                            wakes the disk; it rests again a few minutes
                            later. The newest minutes are in RAM until
                            the next batch.
                          </p>
                        </>
                      )}

                      {!fromDisk && !stored && (
                        <p className="text-slate-700">
                          Nothing of this module is in RAM.
                        </p>
                      )}

                      {!fromDisk && stored && (
                      <>
                      <p className="font-semibold text-slate-900">
                        What is stored (India time)
                      </p>

                      <ul className="mt-2 space-y-1 text-slate-700">
                        {stretches.length > 6 && (
                          <li className="text-slate-500">
                            {stretches.length - 6} earlier stretch(es)
                            not shown
                          </li>
                        )}

                        {stretches.slice(-6).map((stretch) => (
                          <li key={stretch.start}>
                            <button
                              type="button"
                              onClick={() =>
                                setRange(stretch.start, stretch.end)
                              }
                              className="underline decoration-coffee/40"
                            >
                              {clock(stretch.start)} to {clock(stretch.end)}
                            </button>
                            {" "}({span(stretch.end - stretch.start)})
                          </li>
                        ))}
                      </ul>

                      {stretches.length > 1 && (
                        <p className="mt-2 text-xs text-slate-500">
                          Between two stretches nothing is stored. A
                          download that covers such a hole leaves it
                          out, so the file is shorter than the time
                          asked for.
                        </p>
                      )}
                      </>
                      )}

                      {(fromDisk ? diskDays.length > 0 : Boolean(stored)) && (
                      <>
                      <div className="mt-4 flex flex-wrap items-end gap-3">
                        <label className="block">
                          <span className="text-slate-600">From</span>
                          <input
                            type="time"
                            step="1"
                            value={fromClock}
                            onChange={(event) =>
                              setFromClock(event.target.value)
                            }
                            className="mt-1 block rounded-xl border border-coffee/30 bg-ivory px-3 py-2"
                          />
                        </label>

                        <label className="block">
                          <span className="text-slate-600">To</span>
                          <input
                            type="time"
                            step="1"
                            value={toClock}
                            onChange={(event) =>
                              setToClock(event.target.value)
                            }
                            className="mt-1 block rounded-xl border border-coffee/30 bg-ivory px-3 py-2"
                          />
                        </label>

                        {fromDisk && (
                          <div className="flex flex-wrap gap-2">
                            {[
                              ["Whole day", "00:00:00", "00:00:00"],
                              ["Morning", "06:00:00", "12:00:00"],
                              ["Afternoon", "12:00:00", "18:00:00"],
                              ["Evening", "18:00:00", "00:00:00"],
                              ["Night", "00:00:00", "06:00:00"],
                            ].map(([label, from, to]) => (
                              <button
                                key={label}
                                type="button"
                                onClick={() => {
                                  setFromClock(from);
                                  setToClock(to);
                                }}
                                className="rounded-xl bg-ivory px-3 py-2 text-xs font-semibold text-slate-700 ring-1 ring-coffee/15"
                              >
                                {label}
                              </button>
                            ))}
                          </div>
                        )}

                        {!fromDisk && (
                        <div className="flex flex-wrap gap-2">
                          {QUICK_RANGES.map(([label, minutes]) => (
                            <button
                              key={label}
                              type="button"
                              onClick={() => {
                                const now = Date.now() / 1000;
                                setRange(now - minutes * 60, now);
                              }}
                              className="rounded-xl bg-ivory px-3 py-2 text-xs font-semibold text-slate-700 ring-1 ring-coffee/15"
                            >
                              {label}
                            </button>
                          ))}

                          <button
                            type="button"
                            onClick={() =>
                              setRange(
                                stretches[0].start,
                                Date.now() / 1000,
                              )
                            }
                            disabled={stretches.length === 0}
                            className="rounded-xl bg-ivory px-3 py-2 text-xs font-semibold text-slate-700 ring-1 ring-coffee/15 disabled:opacity-50"
                          >
                            Everything
                          </button>
                        </div>
                        )}
                      </div>

                      <div className="mt-4 flex flex-wrap items-center gap-4">
                        <label className="flex items-center gap-2">
                          File
                          <select
                            value={format}
                            onChange={(event) =>
                              setFormat(event.target.value)
                            }
                            className="rounded-xl border border-coffee/30 bg-ivory px-3 py-2"
                          >
                            <option value="mp3">
                              MP3 (plays everywhere)
                            </option>
                            <option value="opus">
                              Opus (as stored, not converted)
                            </option>
                          </select>
                        </label>

                        <label className="flex items-center gap-2">
                          <input
                            type="checkbox"
                            checked={format === "mp3" && levelDownload}
                            disabled={format !== "mp3"}
                            onChange={(event) =>
                              setLevelDownload(event.target.checked)
                            }
                          />
                          Level the volume
                        </label>

                        <button
                          type="button"
                          onClick={() => download(module)}
                          disabled={pending !== null}
                          className="flex items-center gap-2 rounded-xl bg-coffee px-4 py-2 font-semibold text-white disabled:opacity-50"
                        >
                          <Download size={15} />
                          {pending === `download-${module.id}`
                            ? "Making the file..."
                            : "Download"}
                        </button>
                      </div>

                      <p className="mt-3 text-xs text-slate-500">
                        {fromDisk
                          ? "One download holds a day at most. An hour is about 12 MB as Opus and 22 MB as MP3; a long stretch as MP3 takes the Pi some minutes to make."
                          : disk?.running
                            ? "RAM holds the time above. Older sound is on the USB disk, as long as the video of the same day is."
                            : "Nothing is kept on the Pi beyond the time above. A download is the only way to keep a recording."}
                      </p>
                      </>
                      )}
                    </div>
                  )}
                </div>
              );
            })}
          </div>

          <VisitorsPanel active={active} onRefused={lockIfRefused} />

          {settings && (
            <div className="mt-6 rounded-2xl border border-coffee/15 p-5">
              <h3 className="font-semibold text-slate-900">Settings</h3>

              <label className="mt-4 flex items-center gap-3 text-sm text-slate-700">
                <input
                  type="checkbox"
                  checked={settings.enabled}
                  onChange={(event) =>
                    setSettings({
                      ...settings,
                      enabled: event.target.checked,
                    })
                  }
                />
                Receive and store the modules' sound. Off closes the
                port the modules call, for all of them.
              </label>

              <label className="mt-3 flex items-start gap-3 text-sm text-slate-700">
                <input
                  type="checkbox"
                  className="mt-1"
                  checked={settings.disk_copy_enabled !== false}
                  onChange={(event) =>
                    setSettings({
                      ...settings,
                      disk_copy_enabled: event.target.checked,
                    })
                  }
                />
                <span>
                  Also keep the sound on the USB disk. It is copied with
                  every batch of the cameras' disk copy (and with "Run
                  a batch now"), and kept as long as the video: the
                  oldest day is deleted for both together. The disk is
                  never woken for the sound alone.
                </span>
              </label>

              <div className="mt-4 grid gap-4 md:grid-cols-3">
                {SETTING_FIELDS.map(([key, label, unit]) => (
                  <label key={key} className="block text-sm">
                    <span className="text-slate-600">{label}</span>

                    <div className="mt-1 flex items-center gap-2">
                      <input
                        type="number"
                        value={settings[key]}
                        onChange={(event) =>
                          setSettings({
                            ...settings,
                            [key]: event.target.value,
                          })
                        }
                        className="w-24 rounded-xl border border-coffee/30 px-3 py-2"
                      />
                      <span className="text-slate-500">{unit}</span>
                    </div>
                  </label>
                ))}
              </div>

              <p className="mt-3 text-xs text-slate-500">
                The time above is what RAM keeps. While the sound also
                goes to the USB disk, a minute that has not reached the
                disk yet is not deleted for its age; the RAM limit
                still applies.
                When the limit is reached the oldest minute goes first,
                from all modules alike. If the RAM disk has less than{" "}
                {storage.gives_way_under_mb} MB free, the microphone
                sound gives way so that no camera clip is dropped. A
                new sound quality applies the next time a module
                connects.
              </p>

              <button
                type="button"
                onClick={saveSettings}
                disabled={pending !== null}
                className="mt-4 flex items-center gap-2 rounded-xl bg-coffee px-4 py-3 text-sm font-semibold text-white disabled:opacity-50"
              >
                <Save size={17} />
                Save settings
              </button>
            </div>
          )}

          <button
            type="button"
            onClick={() => setChangingPassphrase(true)}
            className="mt-6 text-xs text-slate-500 underline hover:text-slate-800"
          >
            Change the passphrase of this tab
          </button>

          {changingPassphrase && (
            <ChangePasswordDialog
              title="Change this tab's passphrase"
              word="passphrase"
              change={changePassphrase}
              help="Forgotten? How to set a new one is written in SETUP_PI.md. It is not the admin password."
              onClose={() => setChangingPassphrase(false)}
            />
          )}
        </>
      )}

      {message && (
        <p className="mt-4 text-sm text-emerald-700">{message}</p>
      )}

      {error && (
        <p className="mt-4 text-sm text-red-700">{error}</p>
      )}
    </section>
  );
}
