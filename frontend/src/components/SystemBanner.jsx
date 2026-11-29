import { useEffect, useState } from "react";
import {
  Activity,
  ArrowDown,
  ArrowUp,
  Cctv,
  CircleOff,
  Clock,
  CloudUpload,
  Cpu,
  HardDrive,
  Layers,
  MemoryStick,
  Save,
  Thermometer,
  Zap,
} from "lucide-react";

import { getBackendHealth } from "../services/relayApi";
import { getSystemStatus } from "../services/systemApi";

// How often an open page asks the Pi for its readings. The Pi reads
// them only when asked, and a page in the background does not ask.
const REFRESH_SECONDS = 3;

const PROGRAMS = [
  ["backend", "backend"],
  ["recorders", "recorders"],
  ["tailscale", "tailscale"],
  ["live_view", "live view"],
  ["other", "other"],
];

const TONES = {
  fine: "text-white",
  quiet: "text-slate-400",
  good: "text-emerald-300",
  warn: "text-amber-300",
  bad: "text-red-300",
};

function level(value, warnAt, badAt) {
  if (value >= badAt) {
    return "bad";
  }

  return value >= warnAt ? "warn" : "fine";
}

function span(seconds) {
  const minutes = Math.floor(seconds / 60);
  const hours = Math.floor(minutes / 60);
  const days = Math.floor(hours / 24);

  if (days > 0) {
    return `${days}d ${hours % 24}h`;
  }

  if (hours > 0) {
    return `${hours}h ${minutes % 60}m`;
  }

  return `${minutes}m`;
}

function gigabytes(megabytes) {
  return megabytes >= 1000
    ? `${(megabytes / 1000).toFixed(1)}G`
    : `${Math.round(megabytes)}M`;
}

function speed(value) {
  return value >= 10 ? Math.round(value) : value.toFixed(1);
}

// One reading: an icon, the figure, and a very small word for it.
function Reading({ icon: Icon, tone = "fine", label, title, children }) {
  return (
    <span
      title={title}
      className="flex items-center gap-1.5 whitespace-nowrap"
    >
      <Icon size={13} className={`shrink-0 ${TONES[tone === "fine" ? "quiet" : tone]}`} />

      <span className={`font-semibold tabular-nums ${TONES[tone]}`}>
        {children}
      </span>

      {label && (
        <span className="text-[10px] uppercase tracking-wide text-slate-500">
          {label}
        </span>
      )}
    </span>
  );
}

export default function SystemBanner() {
  const [status, setStatus] = useState(null);
  const [backend, setBackend] = useState("checking");

  async function refresh() {
    if (document.visibilityState !== "visible") {
      return;
    }

    try {
      setStatus(await getSystemStatus());
      setBackend("online");
    } catch {
      setStatus(null);

      // No readings: is the backend there at all?
      try {
        await getBackendHealth();
        setBackend("online");
      } catch {
        setBackend("offline");
      }
    }
  }

  useEffect(() => {
    refresh();

    const timer = window.setInterval(refresh, REFRESH_SECONDS * 1000);
    document.addEventListener("visibilitychange", refresh);

    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", refresh);
    };
  }, []);

  const processor = status?.processor;
  const memory = status?.memory;
  const network = status?.network;
  const ramDisk = status?.ram_disk;
  const usbDisk = status?.usb_disk;
  const drive = status?.system_drive;
  const cameras = status?.cameras;
  const uploads = status?.uploads;
  const power = status?.power;
  const running = status?.running;
  const temperature = status?.temperature_c;

  const powerNow = power && Object.values(power.now).some(Boolean);
  const powerBefore = power && Object.values(power.since_start).some(Boolean);
  const lowVoltage = power && (power.now.under_voltage || power.since_start.under_voltage);

  let diskTone = "quiet";
  let diskText = "";

  if (usbDisk) {
    if (usbDisk.state === "awake") {
      diskTone = "good";
      diskText = usbDisk.read_mb_s !== null
        ? `R${speed(usbDisk.read_mb_s)} W${speed(usbDisk.write_mb_s)}`
        : "awake";
    } else if (usbDisk.state === "missing") {
      diskTone = "bad";
      diskText = "missing";
    } else {
      diskText = usbDisk.state;
    }

    if (usbDisk.error) {
      diskTone = "warn";
    }
  }

  return (
    <header className="rounded-2xl bg-slate-950 px-4 py-3 text-white shadow-lg sm:px-5">
      <div className="flex flex-wrap items-center gap-x-5 gap-y-2 text-xs">
        <span className="flex items-center gap-2">
          <span className="text-sm font-semibold tracking-tight">
            Terrace Control
          </span>

          <span
            title={`Backend ${backend}`}
            className={`flex items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wide ${
              backend === "online"
                ? "bg-emerald-400/15 text-emerald-300"
                : backend === "offline"
                  ? "bg-red-400/15 text-red-300"
                  : "bg-white/10 text-slate-300"
            }`}
          >
            {backend === "online" ? <Activity size={11} /> : <CircleOff size={11} />}
            {backend}
          </span>
        </span>

        {processor && (
          <Reading
            icon={Cpu}
            label="cpu"
            tone={level(processor.percent, 75, 90)}
            title={`Processor: ${processor.percent} % of all ${processor.cores} cores are busy`}
          >
            {Math.round(processor.percent)}%
          </Reading>
        )}

        {temperature !== null && temperature !== undefined && (
          <Reading
            icon={Thermometer}
            tone={level(temperature, 70, 80)}
            title="Temperature of the Pi's processor"
          >
            {Math.round(temperature)}°C
          </Reading>
        )}

        {memory && (
          <Reading
            icon={MemoryStick}
            label="ram free"
            tone={memory.free_mb < 150 ? "bad" : memory.free_mb < 300 ? "warn" : "fine"}
            title={`Memory: ${memory.free_mb} MB free of ${memory.total_mb} MB. The backend itself uses ${memory.backend_mb} MB`}
          >
            {gigabytes(memory.free_mb)}
          </Reading>
        )}

        {ramDisk && (
          <Reading
            icon={Layers}
            label="ram disk"
            tone={level(ramDisk.percent, 75, 88)}
            title={`RAM disk, where the clips wait: ${ramDisk.used_mb} MB used of ${ramDisk.total_mb} MB. When it is full, clips are dropped`}
          >
            {Math.round(ramDisk.percent)}%
          </Reading>
        )}

        {network && (
          <span
            title="Network: megabit a second sent (up) and received (down) by the Pi"
            className="flex items-center gap-1 whitespace-nowrap"
          >
            <ArrowUp size={12} className="text-slate-400" />
            <span className="font-semibold tabular-nums">
              {speed(network.up_mbit_s)}
            </span>
            <ArrowDown size={12} className="ml-1 text-slate-400" />
            <span className="font-semibold tabular-nums">
              {speed(network.down_mbit_s)}
            </span>
            <span className="ml-0.5 text-[10px] uppercase tracking-wide text-slate-500">
              mbit
            </span>
          </span>
        )}

        {usbDisk && (
          <Reading
            icon={HardDrive}
            label={usbDisk.state === "awake" && usbDisk.read_mb_s !== null ? "mb/s" : "usb disk"}
            tone={diskTone}
            title={
              `USB disk: ${usbDisk.state}`
              + (usbDisk.read_mb_s !== null
                ? `. Reading ${usbDisk.read_mb_s} MB/s, writing ${usbDisk.write_mb_s} MB/s`
                : "")
              + `. ${usbDisk.waiting_mb} MB of clips wait in RAM for it`
              + (usbDisk.free_gb !== null && usbDisk.free_gb !== undefined
                ? `. ${usbDisk.free_gb} GB free on it`
                : "")
              + (usbDisk.error ? `. Last error: ${usbDisk.error}` : "")
            }
          >
            {diskText}
          </Reading>
        )}

        {cameras && (
          <Reading
            icon={Cctv}
            label="rec"
            tone={
              !cameras.wanted
                ? "warn"
                : cameras.recording < cameras.total
                  ? "bad"
                  : "good"
            }
            title={
              !cameras.wanted
                ? "Recording is stopped"
                : cameras.problems.length > 0
                  ? `Not recording: ${cameras.problems.join(", ")}`
                  : `All ${cameras.total} cameras are recording (${cameras.recorders_ok} recorders)`
            }
          >
            {cameras.wanted ? `${cameras.recording}/${cameras.total}` : "stopped"}
          </Reading>
        )}

        {uploads && uploads.enabled && (
          <Reading
            icon={CloudUpload}
            label={uploads.paused ? "paused" : "waiting"}
            tone={
              uploads.paused || uploads.failed > 0 || uploads.dropped > 0
                ? "warn"
                : "fine"
            }
            title={`Cloud uploads: ${uploads.waiting} clips waiting. Since the backend started ${uploads.failed} failed and ${uploads.dropped} were dropped${uploads.paused ? ". Uploads are paused" : ""}`}
          >
            {uploads.waiting}
            {uploads.failed + uploads.dropped > 0 && (
              <span className="ml-1 text-amber-300">
                !{uploads.failed + uploads.dropped}
              </span>
            )}
          </Reading>
        )}

        {power && (
          <Reading
            icon={Zap}
            label={powerNow || powerBefore ? "" : "power"}
            tone={powerNow ? "bad" : powerBefore ? "warn" : "good"}
            title={
              powerNow || powerBefore
                ? `${lowVoltage ? "Low voltage" : "Slowed down from heat"} ${powerNow ? "now" : "at some time since the Pi started"}`
                : "Power and heat: no low voltage and no slowing down since the Pi started"
            }
          >
            {powerNow || powerBefore
              ? `${lowVoltage ? "low voltage" : "slowed"}${powerNow ? "" : " earlier"}`
              : "ok"}
          </Reading>
        )}

        {drive && (
          <Reading
            icon={Save}
            label="sys free"
            tone={level(drive.percent, 85, 95)}
            title={`System pen drive: ${drive.free_gb} GB free of ${drive.total_gb} GB`}
          >
            {Math.round(drive.free_gb)}G
          </Reading>
        )}

        {running && (
          <Reading
            icon={Clock}
            label="up"
            title={`The Pi has been running for ${span(running.pi_seconds)}, the backend for ${span(running.backend_seconds)}`}
          >
            {span(running.pi_seconds)}
            <span className="font-normal text-slate-400">
              {" "}/ {span(running.backend_seconds)}
            </span>
          </Reading>
        )}
      </div>

      {processor && (
        <div
          title="Processor use by program. 100 % is one of the four cores fully used"
          className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 border-t border-white/10 pt-2 text-[11px] text-slate-400"
        >
          {PROGRAMS.map(([key, name]) => (
            <span key={key} className="whitespace-nowrap">
              {name}{" "}
              <span
                className={`font-semibold tabular-nums ${
                  processor.programs[key] >= 60 ? "text-amber-300" : "text-slate-200"
                }`}
              >
                {Math.round(processor.programs[key])}%
              </span>
            </span>
          ))}

          <span className="text-[10px] text-slate-500">
            of one core
          </span>
        </div>
      )}
    </header>
  );
}
