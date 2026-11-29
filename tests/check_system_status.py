"""
Check of the Pi's own readings for the banner (SystemStatusService and
GET /api/system/status), with a pretend /proc and /sys.

Run on the development machine:

    uv run python tests/check_system_status.py

It needs no Pi. It prints what it checked and ends with "ALL OK", or
stops at the first check that fails.

To see the banner in a browser on this machine, with figures that move:

    uv run python tests/check_system_status.py --serve 8011

and point the frontend's development server at it
(VITE_BACKEND_TARGET=http://127.0.0.1:8011).
"""

import json
import math
import random
import shutil
import sys
import tempfile
import threading
import time
import urllib.request
from collections import namedtuple
from pathlib import Path
from types import SimpleNamespace

import uvicorn
from fastapi import FastAPI

from home_automation.api.routes import health, system
from home_automation.config.camera_settings import CameraConfig
from home_automation.services.camera_recorder_service import (
    CameraRecorderService,
)
from home_automation.services.system_status_service import SystemStatusService


API_PORT = 8766
Usage = namedtuple("Usage", "total used free")


def check(what: str, condition: bool, detail: str = "") -> None:
    print(("ok    " if condition else "FAILED ") + what + (f"  [{detail}]" if detail else ""))

    if not condition:
        sys.exit(1)


class PretendPi:
    """A folder that looks like the Pi's /proc and /sys, with counters
    that can be moved on."""

    BACKEND = 100

    def __init__(self, folder: Path) -> None:
        self.proc = folder / "proc"
        self.sys = folder / "sys"
        self.dev = folder / "dev"
        self.now = 1000.0
        self.sleeps = 0

        # Processor time in hundredths of a second: all cores, and
        # what each program has used.
        self.idle = 100_000
        self.busy = 20_000
        self.programs = {
            self.BACKEND: ("python3", 500),
            201: ("ffmpeg", 300),
            202: ("ffmpeg", 300),
            300: ("tailscaled", 100),
            400: ("go2rtc", 50),
            500: ("bash", 10),
        }
        self.received = 5_000_000
        self.sent = 9_000_000
        self.tunnel = 123
        self.sectors_read = 1000
        self.sectors_written = 2000

        # What happens while the service waits for its second reading.
        self.while_waiting = lambda: None

        for folder_ in (
            self.proc / "net",
            self.sys / "class/net/eth0/device",
            self.sys / "class/net/lo",
            self.sys / "class/net/tailscale0",
            self.sys / "class/thermal/thermal_zone0",
            self.sys / "devices/platform/soc/soc:firmware",
            self.sys / "devices/usb/block/sda/sda1",
            self.sys / "class/block",
            self.dev / "by-label",
        ):
            folder_.mkdir(parents=True, exist_ok=True)

        (self.sys / "devices/usb/block/sda/sda1/partition").write_text("1\n")
        (self.sys / "class/block/sda1").symlink_to(
            self.sys / "devices/usb/block/sda/sda1"
        )
        (self.dev / "sda1").write_text("")
        (self.dev / "by-label/cctv").symlink_to(self.dev / "sda1")

        (self.sys / "class/thermal/thermal_zone0/temp").write_text("61234\n")
        (self.sys / "devices/platform/soc/soc:firmware/get_throttled").write_text("0x0\n")
        (self.proc / "uptime").write_text("90000.55 350000.00\n")
        (self.proc / "meminfo").write_text(
            "MemTotal:        3884000 kB\n"
            "MemFree:          200000 kB\n"
            "MemAvailable:    1536000 kB\n"
        )

        self.write()

    def write(self) -> None:
        cores = "".join(f"cpu{n} 0 0 0 0 0 0 0 0 0 0\n" for n in range(4))
        (self.proc / "stat").write_text(
            f"cpu  {self.busy} 0 0 {self.idle} 0 0 0 0 0 0\n{cores}intr 1\n"
        )

        for old in self.proc.iterdir():
            if old.name.isdigit() and int(old.name) not in self.programs:
                shutil.rmtree(old)

        for process_id, (name, used) in self.programs.items():
            folder = self.proc / str(process_id)
            folder.mkdir(exist_ok=True)
            (folder / "stat").write_text(
                f"{process_id} ({name}) S 1 1 1 0 -1 4194560 0 0 0 0 "
                f"{used} 0 0 0 20 0 1 0 100 0 0\n"
            )

        (self.proc / str(self.BACKEND) / "status").write_text(
            "Name:\tpython3\nVmRSS:\t  204800 kB\n"
        )

        (self.proc / "net/dev").write_text(
            "Inter-|   Receive                |  Transmit\n"
            " face |bytes packets errs drop fifo frame compressed multicast|bytes packets\n"
            f"    lo: 777 1 0 0 0 0 0 0 777 1 0 0 0 0 0 0\n"
            f"  eth0: {self.received} 1 0 0 0 0 0 0 {self.sent} 1 0 0 0 0 0 0\n"
            f"tailscale0: {self.tunnel} 1 0 0 0 0 0 0 {self.tunnel} 1 0 0 0 0 0 0\n"
        )

        (self.proc / "diskstats").write_text(
            f"   8       0 sda 10 0 {self.sectors_read} 0 10 0 {self.sectors_written} 0 0 0 0\n"
            f"   8       1 sda1 10 0 5 0 10 0 5 0 0 0 0\n"
        )

    def use(self, process_id: int, hundredths: int) -> None:
        name, used = self.programs[process_id]
        self.programs[process_id] = (name, used + hundredths)

    def sleep(self, seconds: float) -> None:
        self.sleeps += 1
        self.now += seconds
        self.while_waiting()
        self.write()


def build(pi: PretendPi, archive: dict | None = None, uploads: dict | None = None):
    settings = SimpleNamespace(
        archive_disk_device=str(pi.dev / "by-label/cctv"),
        recording_directory="/dev/shm/home-automation/cameras",
        b2_upload_enabled=True,
        cameras=[SimpleNamespace(key="cam1"), SimpleNamespace(key="cam2")],
    )

    archive_state = {
        "enabled": True,
        "disk_present": True,
        "mounted": False,
        "parked": True,
        "waiting_mb": 736.1,
        "disk": {"free_gb": 512.3},
        "last_error": None,
    }
    archive_state.update(archive or {})

    upload_state = uploads or {
        "cam1": {"waiting_files": 1, "uploads_failed": 2, "dropped": 0},
        "cam2": {"waiting_files": 2, "uploads_failed": 0, "dropped": 1},
    }

    service = SystemStatusService(
        SimpleNamespace(get=lambda: settings),
        SimpleNamespace(health=lambda: {
            "total": 2, "recording": 2, "recorders": 4, "recorders_ok": 4,
            "problems": [], "wanted": True, "stopped_until": None,
        }),
        SimpleNamespace(
            status=lambda key: upload_state[key],
            pause_status=lambda: {"paused": False},
        ),
        SimpleNamespace(status=lambda: archive_state),
        proc_root=pi.proc,
        sys_root=pi.sys,
        clock=lambda: pi.now,
        sleep=pi.sleep,
        process_id=PretendPi.BACKEND,
        disk_usage=lambda path: (
            Usage(30_000_000_000, 12_000_000_000, 18_000_000_000)
            if str(path) == "/"
            else Usage(1_900_000_000, 950_000_000, 950_000_000)
        ),
    )

    return service, settings, archive_state


def run_checks() -> None:
    folder = Path(tempfile.mkdtemp(prefix="system_check_"))

    try:
        pi = PretendPi(folder)
        service, settings, archive_state = build(pi)

        # While the service waits 0.3 seconds for its second reading:
        # 4 cores pass 120 hundredths, 60 of them busy.
        def a_busy_moment() -> None:
            pi.busy += 60
            pi.idle += 60
            pi.use(PretendPi.BACKEND, 10)
            pi.use(201, 3)
            pi.use(202, 3)
            pi.use(300, 15)
            pi.use(500, 29)
            pi.sent += 3_750_000         # 100 Mbit/s
            pi.received += 375_000       # 10 Mbit/s
            pi.tunnel += 9_999_999       # must not be counted
            pi.sectors_read += 60_000    # 102.4 MB/s
            pi.sectors_written += 6_000

        pi.while_waiting = a_busy_moment
        first = service.status()

        check("nobody asked before: two readings are taken, a moment apart", pi.sleeps == 1)
        check("processor: half of all four cores is busy",
              first["processor"]["percent"] == 50.0 and first["processor"]["cores"] == 4)

        programs = first["processor"]["programs"]
        check("processor by program, as a share of one core",
              programs["backend"] == 33.3 and programs["recorders"] == 20.0
              and programs["tailscale"] == 50.0 and programs["live_view"] == 0.0,
              str(programs))
        check("what the named programs do not use is 'other'",
              abs(programs["other"] - 96.7) < 0.2, str(programs["other"]))

        check("network: speed of the real socket only, not of the Tailscale tunnel",
              first["network"] == {"up_mbit_s": 100.0, "down_mbit_s": 10.0},
              str(first["network"]))
        check("USB disk: read and write speed of the whole disk",
              first["usb_disk"]["read_mb_s"] == 102.4
              and first["usb_disk"]["write_mb_s"] == 10.2, str(first["usb_disk"]))
        check("USB disk: parked, with what waits in RAM and the free space",
              first["usb_disk"]["state"] == "parked"
              and first["usb_disk"]["waiting_mb"] == 736.1
              and first["usb_disk"]["free_gb"] == 512.3)

        check("temperature", first["temperature_c"] == 61.2)
        check("memory: total, free and the backend's own",
              first["memory"] == {"total_mb": 3793, "free_mb": 1500, "backend_mb": 200},
              str(first["memory"]))
        check("RAM disk: half full",
              first["ram_disk"] == {"total_mb": 1900, "used_mb": 950, "percent": 50.0})
        check("system drive: free space",
              first["system_drive"]["free_gb"] == 18.0
              and first["system_drive"]["percent"] == 40.0)
        check("cameras: the recorder service's summary is passed on",
              first["cameras"]["recording"] == 2 and first["cameras"]["total"] == 2)
        check("uploads: waiting and failed over all cameras",
              first["uploads"] == {"enabled": True, "paused": False, "waiting": 3,
                                   "failed": 2, "dropped": 1}, str(first["uploads"]))
        check("running since: the Pi and the backend",
              first["running"]["pi_seconds"] == 90001
              and first["running"]["backend_seconds"] >= 0)
        check("power: no low voltage and no slowing down",
              not any(first["power"]["now"].values())
              and not any(first["power"]["since_start"].values()))

        # --- asked again at once ------------------------------------------
        pi.now += 0.4
        again = service.status()
        check("asked again within a second: the same answer, nothing is read",
              again is first and pi.sleeps == 1)

        # --- asked again three seconds later ------------------------------
        pi.now += 2.6
        pi.busy += 120            # 3 s on 4 cores is 1200 hundredths
        pi.idle += 1080
        pi.use(PretendPi.BACKEND, 6)
        pi.sent += 375_000        # over 3 seconds: 1 Mbit/s
        pi.write()
        later = service.status()

        check("a page that keeps asking: no waiting, the time between two asks is used",
              pi.sleeps == 1 and later["processor"]["percent"] == 10.0
              and later["processor"]["programs"]["backend"] == 2.0
              and later["network"]["up_mbit_s"] == 1.0,
              f"{later['processor']['percent']} %, {later['network']}")

        # --- a recorder is restarted --------------------------------------
        pi.now += 3
        del pi.programs[201]
        pi.programs[203] = ("ffmpeg", 5)
        pi.busy += 10
        pi.idle += 1190
        pi.use(202, 12)
        pi.write()
        restarted = service.status()
        check("a program that ended in between is passed over without an error",
              restarted["processor"]["programs"]["recorders"] == 4.0,
              str(restarted["processor"]["programs"]))

        pi.now += 31
        pi.while_waiting = lambda: pi.use(203, 6)
        service.status()
        pi.now += 3
        pi.idle += 1200
        pi.use(203, 9)
        pi.write()
        found = service.status()
        check("its new process is found at the next look for programs",
              found["processor"]["programs"]["recorders"] == 3.0,
              str(found["processor"]["programs"]))
        check("after a long silence two readings are taken again", pi.sleeps == 2)

        # --- low voltage -------------------------------------------------
        (pi.sys / "devices/platform/soc/soc:firmware/get_throttled").write_text("0x50005\n")
        pi.now += 11
        pi.idle += 4400
        pi.write()
        power = service.status()["power"]
        check("power: low voltage and slowing down, now and since the start, are told",
              power["now"]["under_voltage"] and power["now"]["throttled"]
              and not power["now"]["frequency_capped"]
              and power["since_start"]["under_voltage"]
              and power["since_start"]["throttled"], str(power))

        # --- readings that cannot be had ---------------------------------
        (pi.sys / "class/thermal/thermal_zone0/temp").unlink()
        (pi.sys / "devices/platform/soc/soc:firmware/get_throttled").unlink()
        (pi.dev / "by-label/cctv").unlink()
        archive_state.update(disk_present=False, parked=False, disk={})
        pi.now += 11
        pi.idle += 4400
        pi.write()
        partial = service.status()
        check("a missing reading is left out and the others still come",
              partial["temperature_c"] is None
              and (partial["power"] is None or shutil.which("vcgencmd") is not None)
              and partial["processor"] is not None
              and partial["memory"] is not None)
        check("USB disk unplugged: said so, no speeds",
              partial["usb_disk"]["state"] == "missing"
              and partial["usb_disk"]["read_mb_s"] is None
              and partial["usb_disk"]["free_gb"] is None)

        # --- a machine that is no Pi at all ------------------------------
        nowhere = SystemStatusService(
            SimpleNamespace(get=lambda: settings),
            SimpleNamespace(health=lambda: 1 / 0),
            SimpleNamespace(status=lambda key: 1 / 0, pause_status=lambda: {}),
            SimpleNamespace(status=lambda: 1 / 0),
            proc_root=folder / "no-proc",
            sys_root=folder / "no-sys",
            sleep=lambda seconds: None,
        )
        empty = nowhere.status()
        check("nothing can be read at all: an answer still comes, with every reading left out",
              all(empty[name] is None for name in (
                  "processor", "temperature_c", "memory", "network", "usb_disk",
                  "cameras", "uploads", "running")))

        # --- how long one answer takes -----------------------------------
        pi2 = PretendPi(folder / "second")
        service2, _settings, _archive = build(pi2)
        service2.status()
        started = time.perf_counter()

        for _ in range(200):
            pi2.now += 3
            service2.status()

        each = (time.perf_counter() - started) / 200 * 1000
        check("one answer is quick to make (on this machine)", each < 20, f"{each:.2f} ms")

        # --- the camera summary of the real recorder service -------------
        cameras = [
            CameraConfig(key=f"cam{n}", name=f"Camera {n}", source_type="rtsp",
                         stream_url="rtsp://example/")
            for n in (1, 2, 3)
        ]
        cameras[2].enabled = False
        recorder_settings = SimpleNamespace(
            cameras=cameras,
            recording_enabled=True,
            recording_directory="/tmp/not-used",
            recorder_restart_delay_seconds=10,
            archive_enabled=True,
            recording_stop_minutes=20,
        )
        recorders = CameraRecorderService(
            SimpleNamespace(get=lambda: recorder_settings),
            SimpleNamespace(pause_status=lambda: {}, status=lambda key: {}),
            SimpleNamespace(camera_status=lambda key: {}),
            None,
        )

        summary = recorders.health()
        check("camera summary: nothing started, so no camera counts as recording",
              summary["total"] == 2 and summary["recording"] == 0
              and summary["recorders"] == 4 and summary["recorders_ok"] == 0)

        def pretend_recorder(connected: bool):
            return SimpleNamespace(
                status=lambda: {"running": True, "stream_connected": connected}
            )

        recorders._recorders = {
            "cam1": pretend_recorder(True),
            "cam1#archive": pretend_recorder(True),
            "cam2": pretend_recorder(True),
            "cam2#archive": pretend_recorder(False),
        }
        summary = recorders.health()
        check("camera summary: a camera counts only when both its recorders are connected",
              summary["recording"] == 1 and summary["recorders_ok"] == 3
              and summary["problems"] == ["cam2 disk copy"], str(summary["problems"]))
        recorders._recorders = {}
        recorders.shutdown()

        # --- the address ----------------------------------------------------
        app = FastAPI()
        app.state.system_status_service = service2
        app.include_router(system.router)

        server = uvicorn.Server(
            uvicorn.Config(app, host="127.0.0.1", port=API_PORT, log_level="error")
        )
        threading.Thread(target=server.run, daemon=True).start()

        while not server.started:
            time.sleep(0.05)

        with urllib.request.urlopen(
            f"http://127.0.0.1:{API_PORT}/api/system/status", timeout=10
        ) as response:
            answer = json.loads(response.read())

        check("GET /api/system/status answers with all the readings",
              response.status == 200 and set(answer) >= {
                  "processor", "temperature_c", "power", "memory", "network",
                  "ram_disk", "usb_disk", "system_drive", "cameras", "uploads",
                  "running"})

        server.should_exit = True
        print("\nALL OK")

    finally:
        shutil.rmtree(folder, ignore_errors=True)


def serve(port: int) -> None:
    """A stand-in backend whose figures move, for looking at the banner."""

    folder = Path(tempfile.mkdtemp(prefix="system_demo_"))
    pi = PretendPi(folder)
    started = time.monotonic()
    archive = {"mounted": False, "parked": True}
    service, _settings, archive_state = build(pi, archive)
    service._clock = time.monotonic
    service._sleep = time.sleep

    def live() -> None:
        while True:
            time.sleep(0.5)
            elapsed = time.monotonic() - started
            wave = (math.sin(elapsed / 6) + 1) / 2          # 0 to 1, slowly
            downloading = int(elapsed) % 60 > 40            # a burst now and then

            busy = int(200 * (0.08 + 0.3 * wave + (0.35 if downloading else 0)))
            pi.busy += busy
            pi.idle += 200 - busy
            pi.use(PretendPi.BACKEND, 2 + (25 if downloading else 0))
            pi.use(201, 3)
            pi.use(202, 3)
            pi.use(300, 1 + (30 if downloading else 0))
            pi.use(400, int(4 * wave))
            pi.sent += int(60_000 + (5_000_000 if downloading else 0) + 200_000 * random.random())
            pi.received += int(350_000 + 50_000 * random.random())

            if downloading:
                pi.sectors_read += 90_000

            archive_state.update(mounted=downloading, parked=not downloading)
            (pi.sys / "class/thermal/thermal_zone0/temp").write_text(
                f"{int(58_000 + 9_000 * wave + (6_000 if downloading else 0))}\n"
            )
            pi.write()

    threading.Thread(target=live, daemon=True).start()

    app = FastAPI()
    app.state.system_status_service = service
    app.include_router(health.router)
    app.include_router(system.router)

    print(f"Stand-in backend on http://127.0.0.1:{port}")

    try:
        uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")
    finally:
        shutil.rmtree(folder, ignore_errors=True)


if __name__ == "__main__":
    if "--serve" in sys.argv:
        serve(int(sys.argv[sys.argv.index("--serve") + 1]))
    else:
        run_checks()
