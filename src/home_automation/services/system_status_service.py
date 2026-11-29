"""
The Pi's own readings for the banner of the page: processor, heat,
memory, network, the RAM disk, the USB disk, and whether the cameras
and uploads are well.

On demand only. Nothing here runs by itself: there is no thread and no
timer, and nothing is written anywhere. When a page asks, the counters
the Pi keeps anyway (under /proc and /sys) are read and the answer is
sent. With no page open this costs nothing.

Speeds and processor use are worked out between two readings: this one
and the one before it. If the one before is too old (nobody asked for a
while), a second reading is taken a moment later.

Every reading stands alone: one that cannot be had is left out (None)
and never spoils the others.
"""

import logging
import os
import shutil
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from threading import Lock

from home_automation.services.clip_naming import LOCAL_TIME_ZONE


LOGGER = logging.getLogger("home_automation")

# Two pages asking within this time get the same answer.
REUSE_SECONDS = 1.0

# A reading older than this is no use for working out a speed.
STALE_SECONDS = 30.0
SECOND_READING_AFTER = 0.3

# Which program is which is looked up again this often; in between only
# the known programs are read.
PROGRAMS_EVERY_SECONDS = 30.0

# The Pi's own note of low voltage and of slowing down from heat.
THROTTLED_FILE = "devices/platform/soc/soc:firmware/get_throttled"
THROTTLED_EVERY_SECONDS = 10.0

THROTTLED_BITS = {
    "under_voltage": 0,
    "frequency_capped": 1,
    "throttled": 2,
    "soft_temperature_limit": 3,
}

SECTOR_BYTES = 512


def _group_of(name: str) -> str | None:
    """Which of the banner's programs a process belongs to."""

    if name.startswith(("ffmpeg", "gst-launch")):
        # Camera recorders, and the microphone writers.
        return "recorders"

    if name == "tailscaled":
        return "tailscale"

    if name == "go2rtc":
        return "live_view"

    return None


@dataclass
class _Reading:
    at: float
    busy: int = 0                 # processor time used, all cores
    total: int = 0                # processor time passed, all cores
    cores: int = 1
    programs: dict[str, int] = field(default_factory=dict)
    received: int | None = None   # network bytes
    sent: int | None = None
    disk_read: int | None = None  # USB disk bytes
    disk_written: int | None = None


class SystemStatusService:
    def __init__(
        self,
        settings_service,
        recorder_service,
        upload_service,
        archive_service,
        proc_root: Path = Path("/proc"),
        sys_root: Path = Path("/sys"),
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        process_id: int | None = None,
        disk_usage: Callable = shutil.disk_usage,
    ) -> None:
        self._settings_service = settings_service
        self._recorders = recorder_service
        self._uploads = upload_service
        self._archive = archive_service
        self._proc = proc_root
        self._sys = sys_root
        self._clock = clock
        self._sleep = sleep
        self._process_id = process_id or os.getpid()
        self._disk_usage = disk_usage

        self._started_at = datetime.now(LOCAL_TIME_ZONE)

        self._lock = Lock()
        self._before: _Reading | None = None
        self._answer: dict | None = None
        self._answer_at = 0.0

        self._program_ids: dict[int, str] = {}
        self._program_ids_at: float | None = None

        self._throttled: dict | None = None
        self._throttled_at: float | None = None

    # ------------------------------------------------------------------

    def status(self) -> dict:
        with self._lock:
            now = self._clock()

            if self._answer is not None and now - self._answer_at < REUSE_SECONDS:
                return self._answer

            before = self._before

            if before is None or now - before.at > STALE_SECONDS:
                before = self._read()
                self._sleep(SECOND_READING_AFTER)

            reading = self._read()
            self._before = reading

            self._answer = self._build(before, reading)
            self._answer_at = reading.at

            return self._answer

    # ------------------------------------------------------------------
    # The counters
    # ------------------------------------------------------------------

    def _read(self) -> _Reading:
        reading = _Reading(at=self._clock())

        self._attempt(self._read_processor, reading)
        self._attempt(self._read_programs, reading)
        self._attempt(self._read_network, reading)
        self._attempt(self._read_disk, reading)

        return reading

    @staticmethod
    def _attempt(read: Callable, *arguments):
        """Run one reading; a reading that fails gives None."""

        try:
            return read(*arguments)
        except Exception as error:
            LOGGER.debug("Pi reading not available (%s): %s", read.__name__, error)
            return None

    def _read_processor(self, reading: _Reading) -> None:
        cores = 0

        for line in (self._proc / "stat").read_text().splitlines():
            parts = line.split()

            if parts[0] == "cpu":
                times = [int(value) for value in parts[1:9]]
                idle = times[3] + times[4]      # idle and waiting for a disk
                reading.total = sum(times)
                reading.busy = reading.total - idle
            elif parts[0].startswith("cpu"):
                cores += 1

        reading.cores = max(1, cores)

    def _process_time(self, process_id: int) -> tuple[str, int]:
        """A process's name and the processor time it has used."""

        text = (self._proc / str(process_id) / "stat").read_text()
        name = text[text.index("(") + 1:text.rindex(")")]
        rest = text[text.rindex(")") + 2:].split()

        return name, int(rest[11]) + int(rest[12])

    def _read_programs(self, reading: _Reading) -> None:
        now = reading.at

        if (
            self._program_ids_at is None
            or now - self._program_ids_at > PROGRAMS_EVERY_SECONDS
        ):
            found: dict[int, str] = {self._process_id: "backend"}

            for entry in self._proc.iterdir():
                if not entry.name.isdigit() or int(entry.name) == self._process_id:
                    continue

                try:
                    name, _used = self._process_time(int(entry.name))
                except (OSError, ValueError):
                    continue        # it ended in the meantime

                group = _group_of(name)

                if group is not None:
                    found[int(entry.name)] = group

            self._program_ids = found
            self._program_ids_at = now

        for process_id, group in self._program_ids.items():
            try:
                _name, used = self._process_time(process_id)
            except (OSError, ValueError):
                continue

            # Per process, so a program that was restarted in between
            # does not give a jump.
            reading.programs[f"{group}:{process_id}"] = used

    def _read_network(self, reading: _Reading) -> None:
        received = sent = 0
        counted = False
        lines = (self._proc / "net" / "dev").read_text().splitlines()[2:]

        for line in lines:
            name, numbers = line.split(":", 1)
            name = name.strip()
            values = numbers.split()

            # The real network sockets only: what goes through
            # Tailscale also passes one of them.
            if not (self._sys / "class" / "net" / name / "device").exists():
                continue

            received += int(values[0])
            sent += int(values[8])
            counted = True

        if counted:
            reading.received = received
            reading.sent = sent

    def _usb_disk_name(self) -> str | None:
        """The USB disk as the kernel calls it, like "sda"."""

        device = Path(self._settings_service.get().archive_disk_device)

        if not device.exists():
            return None

        name = device.resolve().name
        block = self._sys / "class" / "block" / name

        if (block / "partition").exists():
            # "sda1" is a part of "sda"; the counters are kept for both,
            # the whole disk is the honest one.
            return block.resolve().parent.name

        return name

    def _read_disk(self, reading: _Reading) -> None:
        name = self._usb_disk_name()

        if name is None:
            return

        # Reading these counters does not wake the disk.
        for line in (self._proc / "diskstats").read_text().splitlines():
            parts = line.split()

            if len(parts) > 9 and parts[2] == name:
                reading.disk_read = int(parts[5]) * SECTOR_BYTES
                reading.disk_written = int(parts[9]) * SECTOR_BYTES
                return

    # ------------------------------------------------------------------
    # The answer
    # ------------------------------------------------------------------

    def _build(self, before: _Reading, now: _Reading) -> dict:
        seconds = max(0.001, now.at - before.at)

        return {
            "at": datetime.now(LOCAL_TIME_ZONE).isoformat(timespec="seconds"),
            "processor": self._attempt(self._processor, before, now),
            "temperature_c": self._attempt(self._temperature),
            "power": self._attempt(self._power),
            "memory": self._attempt(self._memory),
            "network": self._attempt(self._network, before, now, seconds),
            "ram_disk": self._attempt(self._ram_disk),
            "usb_disk": self._attempt(self._usb_disk, before, now, seconds),
            "system_drive": self._attempt(self._system_drive),
            "cameras": self._attempt(self._cameras),
            "uploads": self._attempt(self._upload_state),
            "running": self._attempt(self._running),
        }

    def _processor(self, before: _Reading, now: _Reading) -> dict | None:
        passed = now.total - before.total

        if passed <= 0:
            return None

        # One core's worth of the time that passed.
        one_core = passed / now.cores

        programs = {"backend": 0.0, "recorders": 0.0, "tailscale": 0.0, "live_view": 0.0}

        for key, used in now.programs.items():
            if key in before.programs:
                group = key.split(":", 1)[0]
                programs[group] += max(0, used - before.programs[key])

        busy_cores = (now.busy - before.busy) / one_core
        by_program = {
            group: round(100 * used / one_core, 1)
            for group, used in programs.items()
        }
        by_program["other"] = round(
            max(0.0, 100 * busy_cores - sum(by_program.values())), 1
        )

        return {
            # Of all cores together: 100 means every core is busy.
            "percent": round(100 * (now.busy - before.busy) / passed, 1),
            "cores": now.cores,
            # Of one core: 100 means one core is fully used by it.
            "programs": by_program,
        }

    def _temperature(self) -> float:
        raw = (self._sys / "class" / "thermal" / "thermal_zone0" / "temp").read_text()
        return round(int(raw.strip()) / 1000, 1)

    def _power(self) -> dict | None:
        """Low voltage and slowing down from heat, now and since the Pi
        started. None when this Pi's system does not tell."""

        now = self._clock()

        if (
            self._throttled_at is not None
            and now - self._throttled_at < THROTTLED_EVERY_SECONDS
        ):
            return self._throttled

        self._throttled_at = now
        self._throttled = None
        flags = None
        source = self._sys / THROTTLED_FILE

        if source.exists():
            flags = int(source.read_text().strip(), 16)
        else:
            tool = shutil.which("vcgencmd")

            if tool is not None:
                answer = subprocess.run(
                    [tool, "get_throttled"],
                    capture_output=True,
                    text=True,
                    timeout=3,
                    check=False,
                ).stdout
                flags = int(answer.strip().split("=", 1)[1], 16)

        if flags is not None:
            self._throttled = {
                "now": {
                    name: bool(flags >> bit & 1)
                    for name, bit in THROTTLED_BITS.items()
                },
                "since_start": {
                    name: bool(flags >> (bit + 16) & 1)
                    for name, bit in THROTTLED_BITS.items()
                },
            }

        return self._throttled

    def _memory(self) -> dict:
        values = {}

        for line in (self._proc / "meminfo").read_text().splitlines():
            name, amount = line.split(":", 1)
            values[name] = int(amount.split()[0]) / 1024      # kB -> MB

        backend = None

        for line in (self._proc / str(self._process_id) / "status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                backend = round(int(line.split()[1]) / 1024)

        return {
            "total_mb": round(values["MemTotal"]),
            # What programs could still take, the RAM disk included in
            # what is used.
            "free_mb": round(values["MemAvailable"]),
            "backend_mb": backend,
        }

    @staticmethod
    def _network(before: _Reading, now: _Reading, seconds: float) -> dict | None:
        if now.sent is None or before.sent is None:
            return None

        megabit = 1_000_000 / 8

        return {
            "up_mbit_s": round(max(0, now.sent - before.sent) / seconds / megabit, 2),
            "down_mbit_s": round(
                max(0, now.received - before.received) / seconds / megabit, 2
            ),
        }

    def _ram_disk(self) -> dict:
        settings = self._settings_service.get()
        folder = Path(settings.recording_directory)

        while not folder.exists() and folder != folder.parent:
            folder = folder.parent

        usage = self._disk_usage(folder)

        return {
            "total_mb": round(usage.total / 1e6),
            "used_mb": round(usage.used / 1e6),
            "percent": round(100 * usage.used / usage.total, 1),
        }

    def _usb_disk(self, before: _Reading, now: _Reading, seconds: float) -> dict:
        archive = self._archive.status()

        if not archive["enabled"]:
            state = "off"
        elif not archive["disk_present"]:
            state = "missing"
        elif archive["mounted"]:
            state = "awake"
        elif archive["parked"]:
            state = "parked"
        else:
            # Not in use, and the backend has not parked it itself
            # since it started.
            state = "idle"

        read = written = None

        if now.disk_read is not None and before.disk_read is not None:
            read = round(max(0, now.disk_read - before.disk_read) / seconds / 1e6, 1)
            written = round(
                max(0, now.disk_written - before.disk_written) / seconds / 1e6, 1
            )

        return {
            "state": state,
            "read_mb_s": read,
            "write_mb_s": written,
            "waiting_mb": archive["waiting_mb"],
            # Known after the first batch since the backend started.
            "free_gb": archive["disk"].get("free_gb"),
            "error": archive["last_error"],
        }

    def _system_drive(self) -> dict:
        usage = self._disk_usage("/")

        return {
            "total_gb": round(usage.total / 1e9, 1),
            "free_gb": round(usage.free / 1e9, 1),
            "percent": round(100 * usage.used / usage.total, 1),
        }

    def _cameras(self) -> dict:
        return self._recorders.health()

    def _upload_state(self) -> dict:
        settings = self._settings_service.get()
        waiting = failed = dropped = 0

        for camera in settings.cameras:
            state = self._uploads.status(camera.key)
            waiting += state["waiting_files"]
            failed += state["uploads_failed"]
            dropped += state["dropped"]

        return {
            "enabled": bool(settings.b2_upload_enabled),
            "paused": bool(self._uploads.pause_status()["paused"]),
            "waiting": waiting,
            # Both since the backend started.
            "failed": failed,
            "dropped": dropped,
        }

    def _running(self) -> dict:
        up_seconds = float((self._proc / "uptime").read_text().split()[0])
        now = datetime.now(LOCAL_TIME_ZONE)

        return {
            "pi_seconds": round(up_seconds),
            "backend_seconds": round((now - self._started_at).total_seconds()),
            "backend_since": self._started_at.isoformat(timespec="seconds"),
        }
