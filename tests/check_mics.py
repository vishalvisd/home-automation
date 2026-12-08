"""
Check of the room microphone part of the backend.

Run on the development machine (it needs ffmpeg with the Opus encoder):

    uv run python tests/check_mics.py

It starts the real receiver, recorder and store in a temporary folder,
a small web server with only the microphone addresses, and stand-in
modules from tests/fake_mic_module.py. Nothing on the Pi is touched and
no real module is needed. It takes about a minute, because sound is
sent at the speed of a real microphone.

The checks: every address is behind the microphone passphrase; a module
that calls is added, stored as Opus files cut on the clock, and its
health is shown; sound the module could not send becomes silence of
the same length, and a long hole ends the file; callers that are not
modules are refused; the same module calling twice replaces itself;
switching a module off stops the storing but not the connection;
removing one deletes its sound; a browser can listen live and gets the
sound as it arrives; the stored sound can be downloaded as MP3 or Opus
for any stretch of time, louder when asked; the age, size and give-way
rules delete
the oldest sound first and never a file being written; the main switch
closes the port; a busy port and a damaged settings file do not stop
anything; shutting down finishes the last file.

The sound on the USB disk, with a folder standing in for the disk: a
batch of the cameras takes the finished minutes along and the disk is
never woken for the sound alone; sound that has not reached the disk
is not deleted for its age, but the RAM limit still applies; nothing is
copied twice, also after a restart; the oldest day goes for video and
sound together; older sound can be downloaded from the disk and a day
on the disk can be looked at, both behind the passphrase; what anyone
can read about the disk copy does not mention the sound.

To try the page against this stand-in on the Mac (modules call port
3334, the page's addresses are on the port given):

    uv run python tests/check_mics.py --serve 8011
"""

import array
import http.client
import json
import logging
import math
import os
import random
import shutil
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from collections import namedtuple
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo

import uvicorn
from fastapi import FastAPI

from fake_mic_module import FakeModule, tone_frames

from home_automation.api.routes import mics, visitors
from home_automation.api.visitor_middleware import VisitorMiddleware
from home_automation.services import archive_service as archive_module
from home_automation.services import mic_disk_copy as disk_copy_module
from home_automation.services import mic_download as download_module
from home_automation.services import mic_protocol as protocol
from home_automation.services import mic_receiver_service as receiver_module
from home_automation.services import passphrase_service as passphrase_module
from home_automation.services.archive_service import ArchiveService
from home_automation.services.camera_settings_service import (
    CameraSettingsService,
)
from home_automation.services.mic_disk_copy import MicDiskCopy
from home_automation.services.mic_receiver_service import MicReceiverService
from home_automation.services.mic_settings_service import MicSettingsService
from home_automation.services.mic_store_service import (
    MicStoreService,
    opus_seconds,
    stored_file,
    stored_files,
)
from home_automation.services.passphrase_service import PassphraseService
from home_automation.services.visitor_service import VisitorService


logging.getLogger("home_automation").setLevel(logging.CRITICAL)

LOCAL_TIME_ZONE = ZoneInfo("Asia/Kolkata")
MEGABYTE = 1024 * 1024

API_PORT = 8013
MODULE_PORT = 3399
SEGMENT_SECONDS = 2

failures = 0


def check(name: str, condition: bool, detail: str = "") -> None:
    global failures

    if condition:
        print(f"ok    {name}")
    else:
        failures += 1
        print(f"FAIL  {name}  {detail}")


def wait_until(condition, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout

    while time.monotonic() < deadline:
        if condition():
            return True

        time.sleep(0.1)

    return bool(condition())


class PretendArchive(ArchiveService):
    """
    The real disk copy of the cameras, with a folder standing in for
    the USB disk: nothing is mounted or parked, it is only counted.
    """

    def __init__(self, settings_service: CameraSettingsService) -> None:
        super().__init__(settings_service)
        self.wakes = 0
        self.parks = 0
        self.kept_awake = 0
        self.broken = False

    def _wake_disk(self, archive_root: Path, reason: str) -> None:
        if self.broken:
            raise RuntimeError("the disk does not answer")

        self.wakes += 1
        archive_root.mkdir(parents=True, exist_ok=True)

    def _unmount_and_park(self, archive_root: Path, device: str) -> None:
        self.parks += 1

    def _read_smart(self, device: str) -> None:
        pass

    def _free_space(self, archive_root: Path, min_free_gb: int) -> None:
        # The folder lies on this machine's own drive, which may well
        # have less free than the Pi's disk must keep. The real rule is
        # run by check_batch_and_days, with a pretend amount of space.
        pass

    def stay_awake(self) -> None:
        self.kept_awake += 1
        super().stay_awake()


def camera_settings_for(folder: Path, disk: Path) -> CameraSettingsService:
    """Camera settings whose disk copy is on and points at a folder."""

    disk.mkdir(parents=True, exist_ok=True)
    service = CameraSettingsService(folder / "cameras.json")
    settings = service.get()
    settings.archive_enabled = True
    settings.archive_directory = str(disk)
    # Only has to exist: it is the sign that the disk is plugged in.
    settings.archive_disk_device = str(disk)
    settings.archive_buffer_directory = str(folder / "archive_buffer")
    service.save(settings)

    return service


class Backend:
    """The microphone services and their addresses, in one folder."""

    def __init__(
        self,
        folder: Path,
        module_port: int,
        segment_seconds: int = 60,
        host: str = "127.0.0.1",
    ) -> None:
        self.folder = folder
        self.storage = folder / "mics"
        self.passphrase_file = folder / "mic_passphrase.json"
        self.settings_file = folder / "mics.json"

        # What the store is told about free RAM. Plenty by default.
        self.free_bytes = 10_000 * MEGABYTE

        self.settings = MicSettingsService(self.settings_file)
        self.passphrases = PassphraseService(
            self.passphrase_file,
            label="Microphone",
        )
        self.receiver = MicReceiverService(
            self.settings,
            self.storage,
            module_port,
            host=host,
            segment_seconds=segment_seconds,
        )
        # The USB disk is a folder here. "disk_on" stands for the disk
        # copy of the cameras being switched on; off until a check
        # wants it, so the other checks see the rules of RAM alone.
        self.disk = folder / "disk"
        self.disk_on = False
        self.archive = PretendArchive(
            camera_settings_for(folder / "cameras", self.disk)
        )
        self.disk_copy = MicDiskCopy(
            self.settings,
            self.storage,
            self.receiver.files_in_use,
            lambda: self.disk_on,
        )
        self.archive.set_sound_copy(self.disk_copy)

        self.store = MicStoreService(
            self.settings,
            self.storage,
            self.receiver.files_in_use,
            lambda: 250,
            free_bytes=lambda: self.free_bytes,
            waits_for_disk=self.disk_copy.waiting,
        )

        self.app = FastAPI()
        self.app.state.mic_settings_service = self.settings
        self.app.state.mic_passphrase_service = self.passphrases
        self.app.state.mic_receiver_service = self.receiver
        self.app.state.mic_store_service = self.store
        self.app.state.mic_disk_copy = self.disk_copy
        self.app.state.archive_service = self.archive
        self.app.include_router(mics.router)

        # The list of who uses the page is shown in the same tab; its
        # own checks are in tests/check_visitors.py.
        self.app.state.visitor_service = VisitorService(
            folder / "visitors.json",
            folder / "visitor_names.json",
        )
        self.app.include_router(visitors.router)
        self.app.add_middleware(VisitorMiddleware)


def start_api(app: FastAPI, port: int) -> uvicorn.Server:
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    )
    threading.Thread(target=server.run, daemon=True).start()

    while not server.started:
        time.sleep(0.05)

    return server


def call(
    method: str,
    path: str,
    passphrase: str | None = None,
    body: dict | None = None,
    header: str = "X-Mics-Passphrase",
) -> tuple[int, dict | list | None]:
    headers = {}

    if passphrase is not None:
        headers[header] = quote(passphrase, safe="")

    data = None

    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"

    request = urllib.request.Request(
        f"http://127.0.0.1:{API_PORT}{path}",
        data=data,
        headers=headers,
        method=method,
    )

    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status, json.loads(response.read() or b"null")
    except urllib.error.HTTPError as error:
        try:
            return error.code, json.loads(error.read() or b"null")
        except ValueError:
            return error.code, None


def fetch(
    path: str,
    passphrase: str | None = None,
) -> tuple[int, dict, bytes]:
    """A whole answer that is not JSON: its code, headers and content."""

    headers = {}

    if passphrase is not None:
        headers["X-Mics-Passphrase"] = quote(passphrase, safe="")

    request = urllib.request.Request(
        f"http://127.0.0.1:{API_PORT}{path}",
        headers=headers,
    )

    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, dict(response.headers), response.read()
    except urllib.error.HTTPError as error:
        return error.code, dict(error.headers), error.read()


def open_live(path: str, passphrase: str):
    """Start listening live, as the page does; close the connection to stop."""

    connection = http.client.HTTPConnection("127.0.0.1", API_PORT, timeout=10)
    connection.request(
        "GET",
        path,
        headers={"X-Mics-Passphrase": quote(passphrase, safe="")},
    )

    return connection, connection.getresponse()


def loudness(path: Path) -> float:
    """Mean volume of a sound file in dB (0 is the loudest possible)."""

    result = subprocess.run(
        [
            "ffmpeg", "-hide_banner", "-i", str(path),
            "-af", "volumedetect", "-f", "null", "-",
        ],
        capture_output=True,
        text=True,
        check=False,
    )

    for line in result.stderr.splitlines():
        if "mean_volume:" in line:
            return float(line.split("mean_volume:")[1].split("dB")[0])

    return -999.0


def duration(path: Path) -> float:
    """Length of a sound file in seconds, 0 when it does not play."""

    result = subprocess.run(
        [
            "ffprobe", "-v", "error",
            "-show_entries", "format=duration",
            "-of", "csv=p=0", str(path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )

    try:
        return float(result.stdout.strip())
    except ValueError:
        return 0.0


def codec(path: Path) -> str:
    result = subprocess.run(
        [
            "ffprobe", "-v", "error",
            "-show_entries", "stream=codec_name",
            "-of", "csv=p=0", str(path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )

    return result.stdout.strip()


def stream_in_background(module: FakeModule, seconds: float) -> threading.Thread:
    def run() -> None:
        try:
            module.stream(tone_frames(), seconds)
        except OSError:
            # The backend hung up; some checks want exactly that.
            pass

    thread = threading.Thread(target=run, daemon=True)
    thread.start()

    return thread


def module_status(passphrase: str, module_id: str) -> dict:
    _, body = call("GET", "/api/mics/status", passphrase=passphrase)

    for module in (body or {}).get("modules", []):
        if module["id"] == module_id:
            return module

    return {}


def make_file(folder: Path, name: str, megabytes: float, age_seconds: float) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_bytes(b"\0" * int(megabytes * MEGABYTE))
    moment = time.time() - age_seconds
    os.utime(path, (moment, moment))

    return path


def name_for(age_seconds: float) -> str:
    moment = datetime.fromtimestamp(time.time() - age_seconds, LOCAL_TIME_ZONE)

    return moment.strftime("%Y%m%d_%H%M%S") + ".opus"


# ----------------------------------------------------------------------
# The checks
# ----------------------------------------------------------------------

def check_passphrase(backend: Backend, good: str) -> None:
    base = "/api/mics"

    code, body = call("GET", f"{base}/passphrase")
    check("passphrase not set at first", code == 200 and body == {"set": False})

    code, _ = call("GET", f"{base}/status")
    check("status refused before one is set", code == 403, str(code))

    code, body = call("POST", f"{base}/passphrase", body={"passphrase": good})
    check("first visitor sets it", code == 200 and body == {"set": True}, str(code))

    code, _ = call("POST", f"{base}/passphrase", body={"passphrase": "another"})
    check("setting it a second time is refused", code == 409, str(code))

    text = backend.passphrase_file.read_text(encoding="utf-8")
    check("the file does not hold the passphrase", good not in text)
    mode = stat.S_IMODE(backend.passphrase_file.stat().st_mode)
    check("the file is private (0600)", mode == 0o600, oct(mode))

    guarded = [
        ("GET", f"{base}/status", None),
        ("GET", f"{base}/settings", None),
        (
            "PUT",
            f"{base}/settings",
            {
                "enabled": False,
                "keep_minutes": 1,
                "ram_limit_mb": 5,
                "opus_bitrate_kbps": 8,
            },
        ),
        ("PUT", f"{base}/modules/esp32-mic-test", {"name": "x", "enabled": False}),
        ("DELETE", f"{base}/modules/esp32-mic-test", None),
        ("POST", f"{base}/passphrase/check", None),
    ]

    for method, path, payload in guarded:
        code, _ = call(method, path, body=payload)
        check(f"no passphrase: {method} {path}", code == 401, str(code))

        code, _ = call(method, path, passphrase="wrong one", body=payload)
        check(f"wrong passphrase: {method} {path}", code == 401, str(code))

    code, _ = call(
        "GET",
        f"{base}/status",
        passphrase=good,
        header="X-Admin-Passphrase",
    )
    check("the admin header does not open the microphones", code == 401, str(code))

    code, body = call("GET", f"{base}/settings", passphrase=good)
    check(
        "the refused saves changed nothing",
        code == 200 and body["enabled"] is True and body["keep_minutes"] == 120,
        str(body),
    )

    code, body = call("GET", f"{base}/status", passphrase=good)
    check(
        "status with the right passphrase: listening, no modules yet",
        code == 200 and body["listening"] is True and body["modules"] == [],
        str(body),
    )


def check_receiving(backend: Backend, good: str) -> None:
    name = "esp32-mic-a1b2"
    folder = backend.storage / name

    module = FakeModule("127.0.0.1", MODULE_PORT, name, version="fake-7", mics=2)
    module.connect()
    started = time.time()
    module.stream(tone_frames(), 5)

    status = module_status(good, name)
    check("a module that calls is added to the list", bool(status), "not in status")
    check("...switched on, with no room name yet", status.get("enabled") is True and status.get("name") == "")
    check("...and shown as connected", status.get("connected") is True)
    check("its firmware version is shown", status.get("firmware_version") == "fake-7", str(status.get("firmware_version")))
    check("its health is shown", status.get("health", {}).get("wifi_signal") == "-61", str(status.get("health")))
    check("its sound is being stored", status.get("recording") is True, str(status.get("recorder_error")))
    check("no sound counted as lost", status.get("frames_lost") == 0, str(status.get("frames_lost")))

    saved = json.loads(backend.settings_file.read_text(encoding="utf-8"))
    check(
        "the module is in runtime/mics.json with the time it was first seen",
        len(saved["modules"]) == 1
        and saved["modules"][0]["id"] == name
        and saved["modules"][0]["first_seen_at"] != "",
        str(saved["modules"]),
    )

    in_use = backend.receiver.files_in_use()
    check("the file being written is known", len(in_use) == 1 and next(iter(in_use)).parent == folder, str(in_use))

    module.close()
    check(
        "after it hangs up it is shown as not connected",
        wait_until(lambda: module_status(good, name).get("connected") is False),
    )

    files = sorted(folder.glob("*.opus"))
    check("the sound was cut into several files", len(files) >= 2, str(len(files)))
    check("every file is Opus", all(codec(path) == "opus" for path in files))

    total = sum(duration(path) for path in files)
    check("together they hold the 5 seconds that were sent", 4.6 <= total <= 5.4, f"{total:.2f} s")

    first = datetime.strptime(files[0].stem, "%Y%m%d_%H%M%S").replace(tzinfo=LOCAL_TIME_ZONE)
    check(
        "the first file is named by its start, in India time",
        abs(first.timestamp() - started) <= 1.5,
        f"{files[0].name} against {datetime.fromtimestamp(started, LOCAL_TIME_ZONE):%H%M%S}",
    )

    later = [
        datetime.strptime(path.stem, "%Y%m%d_%H%M%S").second % SEGMENT_SECONDS
        for path in files[1:]
    ]
    check("the following files start on the clock", all(value == 0 for value in later), str(later))

    code, body = call("GET", "/api/mics/status", passphrase=good)
    stored = body["modules"][0]["stored"]
    check("the page is told what is stored for it", stored is not None and stored["files"] == len(files), str(stored))

    worst = max(abs(opus_seconds(path) - duration(path)) for path in files)
    check("a file's length is read right from the file itself", worst < 0.05, f"{worst:.3f} s off")

    stretches = stored["stretches"]
    check(
        "the page is told it is one unbroken stretch of 5 seconds",
        len(stretches) == 1 and 4.6 <= stretches[0]["end"] - stretches[0]["start"] <= 5.4,
        str(stretches),
    )
    check("...that began when the module began", abs(stretches[0]["start"] - started) <= 1.5, str(stretches))


def check_live(backend: Backend, good: str) -> None:
    name = "esp32-mic-a1b2"
    path = f"/api/mics/modules/{name}/live"

    code, _, _ = fetch(path)
    check("live listening needs the passphrase", code == 401, str(code))

    code, _, _ = fetch("/api/mics/modules/esp32-mic-none/live", good)
    check("live listening to an unknown module is refused", code == 404, str(code))

    time.sleep(1.1)
    module = FakeModule("127.0.0.1", MODULE_PORT, name)
    module.connect()
    thread = stream_in_background(module, 30)
    wait_until(lambda: module_status(good, name).get("recording") is True)

    connection, response = open_live(path, good)

    started = time.monotonic()
    received = b""

    while time.monotonic() - started < 2.0:
        received += response.read(512)

    seconds = len(received) / 2 / 16000
    check("a live listener gets the sound as fast as it is made", 1.7 <= seconds <= 2.6, f"{seconds:.2f} s of sound in 2 s")

    samples = memoryview(received[: len(received) // 2 * 2]).cast("h")
    peak = max(max(samples), -min(samples))
    check("...and it is the module's sound, untouched", 2900 <= peak <= 3000, str(peak))

    _, status = call("GET", "/api/mics/status", passphrase=good)
    check("the page is told someone is listening", status["live_listeners"] == [name], str(status["live_listeners"]))

    listeners = [backend.receiver.open_live(name) for _ in range(2)]

    try:
        backend.receiver.open_live(name)
        refused = False
    except receiver_module.LiveUnavailableError:
        refused = True

    check("a fourth listener at once is refused", refused)

    for listener in listeners:
        backend.receiver.close_live(listener)

    connection.close()
    check(
        "when the browser goes, the listening ends by itself",
        wait_until(lambda: backend.receiver.status()["live_listeners"] == [], 6),
        str(backend.receiver.status()["live_listeners"]),
    )

    connection, response = open_live(path, good)
    response.read(512)

    call("PUT", f"/api/mics/modules/{name}", passphrase=good, body={"name": "", "enabled": False})
    check(
        "switching the module off ends the listening",
        wait_until(lambda: backend.receiver.status()["live_listeners"] == [], 4),
    )
    connection.close()

    code, _, _ = fetch(path, good)
    check("a module that is off cannot be listened to", code == 409, str(code))

    call("PUT", f"/api/mics/modules/{name}", passphrase=good, body={"name": "", "enabled": True})

    module.close()
    thread.join(timeout=5)
    wait_until(lambda: module_status(good, name).get("connected") is False)


def check_download(backend: Backend, good: str, folder: Path) -> None:
    name = "esp32-mic-a1b2"
    base = f"/api/mics/modules/{name}/download"

    stretches = module_status(good, name)["stored"]["stretches"]
    first = stretches[0]                    # the 5 seconds of the first check
    start = first["start"] + 1
    end = first["start"] + 4
    window = f"start={start}&end={end}"

    code, _, _ = fetch(f"{base}?{window}")
    check("a download needs the passphrase", code == 401, str(code))

    code, headers, content = fetch(f"{base}?{window}", good)
    mp3 = folder / "download.mp3"
    mp3.write_bytes(content)
    check("a stretch of stored sound can be downloaded", code == 200, str(code))
    check("...as MP3 unless asked otherwise", codec(mp3) == "mp3" and headers.get("content-type") == "audio/mpeg", codec(mp3))
    check("...3 seconds were asked for and 3 seconds came", 2.7 <= duration(mp3) <= 3.3, f"{duration(mp3):.2f} s")

    stamp = datetime.fromtimestamp(start, LOCAL_TIME_ZONE).strftime("%Y%m%d_%H%M%S")
    check(
        "...named by the module and the start in India time",
        headers.get("content-disposition") == f'attachment; filename="{name}_{stamp}.mp3"',
        str(headers.get("content-disposition")),
    )

    code, headers, content = fetch(f"{base}?{window}&format=opus", good)
    opus = folder / "download.opus"
    opus.write_bytes(content)
    check("the stored Opus itself can be downloaded", code == 200 and codec(opus) == "opus", f"{code} {codec(opus)}")
    check("...also cut to the time asked for", 2.7 <= duration(opus) <= 3.3, f"{duration(opus):.2f} s")

    code, _, content = fetch(f"{base}?{window}&level=false", good)
    plain = folder / "download_plain.mp3"
    plain.write_bytes(content)
    check(
        "\"level the volume\" makes the download louder",
        code == 200 and loudness(mp3) > loudness(plain) + 6,
        f"{loudness(mp3):.1f} dB against {loudness(plain):.1f} dB",
    )

    # From before the first sound to now: everything stored, with the
    # holes between the stretches left out.
    stored_seconds = sum(stretch["end"] - stretch["start"] for stretch in stretches)
    code, headers, content = fetch(f"{base}?start={first['start'] - 60}&end={time.time() + 60}&format=opus", good)
    whole = folder / "download_all.opus"
    whole.write_bytes(content)
    check(
        "all of it at once: every stretch joined, the holes left out",
        code == 200 and abs(duration(whole) - stored_seconds) <= 0.5,
        f"{duration(whole):.2f} s against {stored_seconds:.2f} s stored",
    )
    stamp = datetime.fromtimestamp(first["start"], LOCAL_TIME_ZONE).strftime("%Y%m%d_%H%M%S")
    check("...named by the first sound it holds", stamp in str(headers.get("content-disposition")), str(headers.get("content-disposition")))

    code, _, _ = fetch(f"{base}?start={first['start'] - 7200}&end={first['start'] - 3600}", good)
    check("a time with no stored sound is refused", code == 404, str(code))

    code, _, _ = fetch(f"{base}?start={end}&end={start}", good)
    check("an end before the start is refused", code == 422, str(code))

    code, _, _ = fetch(f"/api/mics/modules/esp32-mic-none/download?{window}", good)
    check("a download from an unknown module is refused", code == 404, str(code))

    download_module._one_at_a_time.acquire()
    code, _, _ = fetch(f"{base}?{window}", good)
    download_module._one_at_a_time.release()
    check("a second download at the same time is refused", code == 409, str(code))

    code, _, _ = fetch(f"{base}?{window}", good)
    check("...and the next one after it works", code == 200, str(code))


def check_disk_download(backend: Backend, good: str, folder: Path) -> None:
    """Real stored sound: to the disk in a batch, and back from it."""

    name = "esp32-mic-a1b2"
    base = f"/api/mics/modules/{name}"
    ram = backend.storage / name
    on_disk_folder = backend.disk / "mics" / name

    stretches = module_status(good, name)["stored"]["stretches"]
    first = stretches[0]
    stored_seconds = sum(stretch["end"] - stretch["start"] for stretch in stretches)
    in_ram = sorted(ram.glob("*.opus"))

    _, body = call("GET", "/api/mics/status", passphrase=good)
    check(
        "with the disk copy of the cameras off, no sound waits for the disk",
        body["storage"]["disk"]["running"] is False
        and body["storage"]["disk"]["waiting_files"] == 0,
        str(body["storage"]["disk"]),
    )

    backend.disk_on = True

    _, body = call("GET", "/api/mics/status", passphrase=good)
    check(
        "switched on: the page is told how much sound waits for the disk",
        body["storage"]["disk"]["running"] is True
        and body["storage"]["disk"]["waiting_files"] == len(in_ram),
        str(body["storage"]["disk"]),
    )

    backend.archive.flush(reason="timer")
    check(
        "the disk is not woken for the sound alone",
        backend.archive.wakes == 0 and not on_disk_folder.exists(),
        str(backend.archive.wakes),
    )

    # No file is "written a moment ago" any more.
    time.sleep(1.2)
    backend.archive.flush(reason="manual")
    on_disk = sorted(on_disk_folder.rglob("*.opus"))
    check(
        "\"Run a batch now\" copies the finished minutes to the disk",
        backend.archive.wakes == 1 and [path.name for path in on_disk] == [path.name for path in in_ram],
        f"{len(on_disk)} of {len(in_ram)}",
    )
    check("...and the disk is parked after it", backend.archive.parks == 1, str(backend.archive.parks))
    check(
        "...under mics/<module>/year/month/day/hour, named as in RAM",
        all(
            path.relative_to(on_disk_folder).as_posix()
            == f"{path.name[0:4]}/{path.name[4:6]}/{path.name[6:8]}/{path.name[9:11]}/{path.name}"
            for path in on_disk
        ),
        str([path.relative_to(on_disk_folder).as_posix() for path in on_disk[:2]]),
    )
    check(
        "...the same sound, with the time of its last write",
        all(
            copy.read_bytes() == original.read_bytes()
            and abs(copy.stat().st_mtime - original.stat().st_mtime) < 0.01
            for copy, original in zip(on_disk, in_ram)
        ),
    )
    check("...and it stays in RAM too", all(path.exists() for path in in_ram))

    status = module_status(good, name)
    _, body = call("GET", "/api/mics/status", passphrase=good)
    today = datetime.fromtimestamp(first["start"], LOCAL_TIME_ZONE).strftime("%Y-%m-%d")
    check(
        "the page is told which days the disk holds, and that nothing waits",
        today in status["disk_days"]
        and body["storage"]["disk"]["waiting_files"] == 0
        and body["storage"]["disk"]["copied_files"] == len(on_disk)
        and body["storage"]["disk"]["days_read_at"] is not None,
        f"{status.get('disk_days')} {body['storage']['disk']}",
    )

    backend.archive.flush(reason="manual")
    check(
        "the next batch copies nothing twice",
        call("GET", "/api/mics/status", passphrase=good)[1]["storage"]["disk"]["copied_files"] == len(on_disk),
    )

    open_text = json.dumps(backend.archive.status()) + json.dumps(backend.archive.known_days())
    check(
        "what anyone can read about the disk copy does not mention the sound",
        "esp32" not in open_text and "sound" not in open_text and "opus" not in open_text,
        open_text,
    )

    # --- back from the disk ---------------------------------------------
    start = first["start"] + 1
    end = first["start"] + 4
    window = f"start={start}&end={end}"

    code, _, _ = fetch(f"{base}/download?{window}&source=disk")
    check("a download from the disk needs the passphrase", code == 401, str(code))

    # As the age rule does once the sound is on the disk.
    for path in in_ram:
        path.unlink()

    wakes = backend.archive.wakes
    code, _, _ = fetch(f"{base}/download?{window}", good)
    check(
        "sound that has left RAM is not found there, and the disk is not woken to look",
        code == 404 and backend.archive.wakes == wakes,
        f"{code} {backend.archive.wakes - wakes}",
    )

    awake = backend.archive.kept_awake
    code, headers, content = fetch(f"{base}/download?{window}&source=disk&format=opus", good)
    opus = folder / "disk_download.opus"
    opus.write_bytes(content)
    check("...but it can be downloaded from the disk", code == 200 and codec(opus) == "opus", f"{code} {codec(opus)}")
    check("...cut to the time asked for", 2.7 <= duration(opus) <= 3.3, f"{duration(opus):.2f} s")
    check(
        "...the disk is woken for it and kept awake while it is read",
        backend.archive.wakes == wakes + 1 and backend.archive.kept_awake > awake,
        f"{backend.archive.wakes - wakes} {backend.archive.kept_awake - awake}",
    )

    code, _, content = fetch(f"{base}/download?{window}&source=disk", good)
    mp3 = folder / "disk_download.mp3"
    mp3.write_bytes(content)
    check("...also as MP3", code == 200 and codec(mp3) == "mp3" and 2.7 <= duration(mp3) <= 3.3, f"{code} {duration(mp3):.2f} s")

    code, _, content = fetch(f"{base}/download?start={first['start'] - 60}&end={time.time() + 60}&source=disk&format=opus", good)
    whole = folder / "disk_download_all.opus"
    whole.write_bytes(content)
    check(
        "all of it from the disk: every stretch joined, the holes left out",
        code == 200 and abs(duration(whole) - stored_seconds) <= 0.5,
        f"{duration(whole):.2f} s against {stored_seconds:.2f} s stored",
    )

    now = time.time()
    code, _, _ = fetch(f"{base}/download?start={now - 25 * 3600}&end={now}&source=disk", good)
    check("more than a day in one download is refused", code == 422, str(code))

    # --- looking at a day on the disk -------------------------------------
    code, _ = call("GET", f"{base}/disk?day={today}")
    check("looking at a day on the disk needs the passphrase", code == 401, str(code))

    code, body = call("GET", f"{base}/disk?day={today}", passphrase=good)
    listed = sum(stretch["end"] - stretch["start"] for stretch in (body or {}).get("stretches", []))
    check(
        "a day on the disk can be looked at: its stretches of sound",
        code == 200
        and body["files"] == len(on_disk)
        and abs(body["stretches"][0]["start"] - first["start"]) <= 1.0
        and abs(listed - stored_seconds) <= 1.0 * len(on_disk),
        f"{code} {body}",
    )

    code, body = call("GET", f"{base}/disk?day=2001-01-01", passphrase=good)
    check("a day without sound is shown as empty", code == 200 and body["files"] == 0 and body["stretches"] == [], f"{code} {body}")

    code, _ = call("GET", f"{base}/disk?day=2026-13-45", passphrase=good)
    check("a day that does not exist is refused", code == 422, str(code))

    code, _ = call("GET", f"/api/mics/modules/esp32-mic-none/disk?day={today}", passphrase=good)
    check("a day of an unknown module is refused", code == 404, str(code))

    backend.archive.broken = True
    code, _, _ = fetch(f"{base}/download?{window}&source=disk", good)
    code_day, _ = call("GET", f"{base}/disk?day={today}", passphrase=good)
    backend.archive.broken = False
    check("a disk that does not answer is said so", code == 503 and code_day == 503, f"{code} {code_day}")

    code, _, _ = fetch(f"{base}/download?{window}&source=disk", good)
    check("...and the next download works again", code == 200, str(code))

    # --- the switch in the settings ---------------------------------------
    settings = {"enabled": True, "keep_minutes": 120, "ram_limit_mb": 120, "opus_bitrate_kbps": 32}
    code, body = call("PUT", "/api/mics/settings", passphrase=good, body={**settings, "disk_copy_enabled": False})
    _, status = call("GET", "/api/mics/status", passphrase=good)
    check(
        "the copy to the disk can be switched off in the settings",
        code == 200
        and body["disk_copy_enabled"] is False
        and status["storage"]["disk"]["enabled"] is False
        and status["storage"]["disk"]["running"] is False,
        f"{code} {status['storage']['disk']}",
    )

    code, body = call("PUT", "/api/mics/settings", passphrase=good, body={**settings, "disk_copy_enabled": True})
    check("...and on again", code == 200 and body["disk_copy_enabled"] is True, str(code))

    # The other checks see the rules of RAM alone.
    backend.disk_on = False


def check_disk_copy_rules(folder: Path) -> None:
    """What is copied and what waits, on files made for the purpose."""

    storage = folder / "copy_rules"
    disk = folder / "copy_rules_disk"
    settings = MicSettingsService(folder / "copy_rules.json")
    in_use: set[Path] = set()
    on = {"disk": True}

    def new_copy() -> MicDiskCopy:
        return MicDiskCopy(settings, storage, lambda: set(in_use), lambda: on["disk"])

    copy = new_copy()
    store = MicStoreService(
        settings,
        storage,
        lambda: set(in_use),
        lambda: 250,
        free_bytes=lambda: 10_000 * MEGABYTE,
        waits_for_disk=lambda files: copy.waiting(files),
    )

    hall = storage / "esp32-mic-hall"
    room = storage / "esp32-mic-room"

    old = make_file(hall, name_for(3 * 3600), 0.1, 3 * 3600 - 60)
    recent = make_file(hall, name_for(3600), 0.1, 3600 - 60)
    writing = make_file(hall, name_for(40), 0.1, 30)
    fresh = make_file(hall, name_for(3), 0.1, 0)
    in_use.add(writing)

    def on_disk(path: Path) -> Path:
        return MicDiskCopy.disk_path(disk, stored_file(path, path.parent.name))

    places = {path: on_disk(path) for path in (old, recent, writing, fresh)}

    store.clean()
    check("sound past its age stays in RAM while it has not reached the disk", old.exists())

    files, size = copy.copy_waiting(disk)
    check("a batch copies the finished minutes", files == 2 and places[old].exists() and places[recent].exists(), f"{files} file(s)")
    check("...and tells how much it was", size == old.stat().st_size + recent.stat().st_size, str(size))
    check("...but not the file being written", not places[writing].exists())
    check("...nor one written a moment ago", not places[fresh].exists())

    store.clean()
    check("once on the disk, sound past its age is deleted from RAM", not old.exists())
    check("...and younger sound stays in RAM as well", recent.exists())

    check("the next batch copies nothing twice", copy.copy_waiting(disk) == (0, 0))

    # A backend restart forgets what was copied; the disk tells.
    copy = new_copy()
    check("after a restart it is not known what is on the disk", recent in copy.waiting([stored_file(recent, "esp32-mic-hall")]))
    stamp = places[recent].stat().st_mtime_ns
    check(
        "...the batch finds it there and does not copy it again",
        copy.copy_waiting(disk) == (0, 0) and places[recent].stat().st_mtime_ns == stamp,
    )
    check("...and from then on it is known", copy.waiting([stored_file(recent, "esp32-mic-hall")]) == set())

    in_use.clear()
    files, _ = copy.copy_waiting(disk, final=True)
    check(
        "the batch of a planned shutdown takes the last files along",
        files == 2 and places[writing].exists() and places[fresh].exists(),
        f"{files} file(s)",
    )

    # --- a disk that stays away ---------------------------------------
    current = settings.get()
    current.ram_limit_mb = 5
    settings.save(current)

    waiting = [
        make_file(room, name_for(3000 - index * 300), 1, 3000 - index * 300 - 60)
        for index in range(8)
    ]
    store.clean()
    left = sum(path.stat().st_size for path in storage.rglob("*.opus"))
    check(
        "the RAM limit still deletes sound that waits, oldest first",
        left <= 5 * MEGABYTE and not waiting[0].exists() and waiting[-1].exists(),
        f"{left / MEGABYTE:.1f} MB",
    )

    current.ram_limit_mb = 120
    settings.save(current)

    # --- nothing to wait for --------------------------------------------
    on["disk"] = False
    past = make_file(room, name_for(4 * 3600), 0.1, 4 * 3600 - 60)
    store.clean()
    check("with the disk copy of the cameras off, sound is deleted for its age as before", not past.exists())
    on["disk"] = True

    current.disk_copy_enabled = False
    settings.save(current)
    past = make_file(room, name_for(4 * 3600), 0.1, 4 * 3600 - 60)
    check("switched off in the settings, a batch copies no sound", copy.copy_waiting(disk) == (0, 0) and not on_disk(past).exists())
    store.clean()
    check("...and sound is deleted for its age as before", not past.exists())
    current.disk_copy_enabled = True
    settings.save(current)

    # --- the days on the disk, without waking it --------------------------
    check("before a first batch no days are known", new_copy().known_days() == {"read_at": None, "modules": {}})

    (disk / "mics" / "not a module" / "2026" / "11" / "01").mkdir(parents=True)
    copy.note_days(disk)
    known = copy.known_days()
    days = sorted({"-".join(path.relative_to(disk / "mics" / "esp32-mic-hall").parts[:3]) for path in places.values()})
    check(
        "a batch notes the days of every module",
        known["modules"] == {"esp32-mic-hall": days} and known["read_at"] is not None,
        str(known),
    )
    check("...still known after a backend restart, from RAM", new_copy().known_days() == known)
    check(
        "...and the note in RAM is not taken for a module's sound",
        (storage / "disk_days.json").exists()
        and all(stored.path.suffix == ".opus" for stored in stored_files(storage)),
    )


def check_batch_and_days(folder: Path) -> None:
    """The sound inside the real batch of the cameras, on a folder."""

    disk = folder / "batch_disk"
    camera_settings = camera_settings_for(folder / "batch", disk)
    archive = PretendArchive(camera_settings)
    pending = Path(camera_settings.get().archive_buffer_directory) / "pending"
    pending.mkdir(parents=True, exist_ok=True)

    storage = folder / "batch_mics"
    settings = MicSettingsService(folder / "batch_mics.json")
    copy = MicDiskCopy(settings, storage, lambda: set(), lambda: True)
    archive.set_sound_copy(copy)

    hall = storage / "esp32-mic-hall"
    minute = make_file(hall, name_for(600), 0.1, 540)
    minute_on_disk = MicDiskCopy.disk_path(disk, stored_file(minute, hall.name))

    archive.flush(reason="timer")
    check("no camera clip waits: no batch, the disk sleeps on", archive.wakes == 0 and not minute_on_disk.exists())

    def camera_clip(minute_of_hour: int) -> Path:
        name = f"cam_1_2026_12_05_10_{minute_of_hour:02d}_00.mp4"
        (pending / f"cam1__2026__12__05__10__{name}").write_bytes(b"clip")

        return disk / "cam1" / "2026" / "12" / "05" / "10" / name

    clip = camera_clip(0)
    archive.flush(reason="timer")
    check(
        "a batch for the camera clips takes the sound along",
        archive.wakes == 1 and clip.exists() and minute_on_disk.exists(),
        f"{archive.wakes} {clip.exists()} {minute_on_disk.exists()}",
    )
    check("...and parks the disk when it is done", archive.parks == 1, str(archive.parks))

    class Broken:
        def copy_waiting(self, *_args, **_kwargs):
            raise RuntimeError("sound copy broke")

        def note_days(self, *_args):
            raise RuntimeError("sound copy broke")

    archive.set_sound_copy(Broken())
    clip = camera_clip(1)
    archive.flush(reason="timer")
    check(
        "a failing sound copy never fails the batch of the cameras",
        clip.exists() and archive.status()["last_error"] is None and archive.parks == 2,
        str(archive.status()["last_error"]),
    )
    archive.set_sound_copy(copy)

    # --- the oldest day goes, video and sound together --------------------
    old_video = disk / "cam1" / "2026" / "11" / "01" / "10" / "cam_1_2026_11_01_10_00_00.mp4"
    old_sound = disk / "mics" / "esp32-mic-hall" / "2026" / "11" / "01" / "10" / "20261101_100000.opus"
    older_sound = disk / "mics" / "esp32-mic-room" / "2026" / "10" / "31" / "23" / "20261031_235900.opus"

    for path in (old_video, old_sound, older_sound):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")

    Usage = namedtuple("Usage", "total used free")
    real_usage = shutil.disk_usage

    def pretend_usage(path):
        if Path(path) != disk:
            return real_usage(path)

        short = any(path.exists() for path in (old_video, old_sound, older_sound))

        return Usage(500 * 1024**3, 0, 0 if short else 100 * 1024**3)

    archive_module.shutil.disk_usage = pretend_usage

    try:
        ArchiveService._free_space(archive, disk, 20)
    finally:
        archive_module.shutil.disk_usage = real_usage

    check(
        "short of space: the oldest day goes, video and sound together",
        not old_video.exists() and not old_sound.exists(),
        f"{old_video.exists()} {old_sound.exists()}",
    )
    check("...also a day that holds sound only", not older_sound.exists())
    check("...and the newer days stay", clip.exists() and minute_on_disk.exists())
    check(
        "...the emptied month folders are cleared away",
        not old_sound.parents[2].exists() and not older_sound.parents[2].exists(),
    )

    archive._read_disk(disk)
    archive._remember_days(disk)
    open_text = json.dumps(archive.status()) + json.dumps(archive.known_days())
    check(
        "what anyone can read about the disk copy counts the cameras' days only",
        archive.status()["disk"]["days"] == 1 and "esp32" not in open_text and "sound" not in open_text,
        open_text,
    )


def check_lost_sound(backend: Backend, good: str) -> None:
    name = "esp32-mic-a1b2"
    folder = backend.storage / name

    # A file is named by the second it starts in. Calling again within
    # the same second as the last file began would write over that
    # file, and the sums below would come out short.
    time.sleep(1.1)
    before = set(folder.glob("*.opus"))

    module = FakeModule("127.0.0.1", MODULE_PORT, name)
    module.connect()
    module.stream(tone_frames(), 2)
    module.skip(62)                         # about one second not sent
    module.stream(tone_frames(), 2)

    lost = module_status(good, name).get("frames_lost")
    check("sound the module could not send is counted", lost == 62, str(lost))

    module.close()
    wait_until(lambda: module_status(good, name).get("connected") is False)

    new_files = sorted(set(folder.glob("*.opus")) - before)
    total = sum(duration(path) for path in new_files)
    check(
        "...and filled with silence, so 4 s sent with 1 s lost is 5 s stored",
        4.6 <= total <= 5.4,
        f"{total:.2f} s",
    )

    time.sleep(1.1)
    before = set(folder.glob("*.opus"))

    module = FakeModule("127.0.0.1", MODULE_PORT, name)
    module.connect()
    module.stream(tone_frames(), 1.5)
    module.skip(100)                        # 1.6 seconds not sent: over the limit set for this check
    module.stream(tone_frames(), 1.5)
    module.close()
    wait_until(lambda: module_status(good, name).get("connected") is False)

    new_files = sorted(set(folder.glob("*.opus")) - before)
    total = sum(duration(path) for path in new_files)
    check(
        "a long hole is not filled: the file ends and a new one starts",
        1.5 <= total <= 4.0,
        f"{total:.2f} s",
    )


def check_sound_sizes(backend: Backend, good: str) -> None:
    """The smaller sound sizes, and the Pi telling a module which to send."""

    # --- the coding itself --------------------------------------------
    rng = random.Random(3)
    frames = [
        array.array(
            "h",
            (
                int(400 * math.sin(2 * math.pi * 300 * (n * 256 + i) / 16000)
                    + rng.gauss(0, 30))
                for i in range(256)
            ),
        ).tobytes()
        for n in range(40)
    ]

    for kind, label in (
        (protocol.FRAME_AUDIO_SMALL, "small"),
        (protocol.FRAME_AUDIO_SMALLEST, "smallest"),
    ):
        coder = protocol.SoundCoder()
        fast, plain = protocol.SoundDecoder(), protocol.SoundDecoder(fast=False)
        agree, lengths, sizes = True, set(), set()

        for number, frame in enumerate(frames):
            wire = coder.encode(kind, number, frame)
            sizes.add(len(wire))
            sequence, sound = fast.decode(wire[2], wire[5:])
            agree = agree and (sequence, sound) == plain.decode(wire[2], wire[5:])
            agree = agree and sequence == number
            lengths.add(len(sound))

        check(f"{label}: every frame comes back as 16 ms of plain sound", lengths == {512}, str(lengths))
        check(f"{label}: the fast and the plain Python decoder give the same", agree)
        check(
            f"{label}: a frame is {'140' if label == 'small' else '76'} bytes on the air, against 521 in full",
            sizes == ({140} if label == "small" else {76}),
            str(sizes),
        )

    decoder = protocol.SoundDecoder()
    wire = protocol.SoundCoder().encode(protocol.FRAME_AUDIO_SMALL, 0, frames[0])

    for label, payload in (
        ("too short", wire[5:-3]),
        ("with an impossible step", wire[5:11] + bytes([200]) + wire[12:]),
    ):
        try:
            decoder.decode(protocol.FRAME_AUDIO_SMALL, payload)
            refused = False
        except protocol.ProtocolError:
            refused = True
        check(f"a small frame {label} is refused", refused)

    # --- stored sound of each size --------------------------------------
    levels = {}

    mine = ["esp32-mic-5set", "esp32-mic-5old"]

    for size in ("full", "small", "smallest"):
        name = f"esp32-mic-5{size}"
        mine.append(name)
        folder = backend.storage / name
        module = FakeModule("127.0.0.1", MODULE_PORT, name, size=size)
        module.connect()
        module.stream(tone_frames(), 3)

        status = module_status(good, name)
        check(
            f"{size}: the module's sound is taken and stored",
            status.get("recording") is True and status.get("frames_lost") == 0,
            str(status.get("recorder_error")),
        )
        check(
            f"{size}: the page is told which size the module uses",
            status.get("health", {}).get("send") == size
            and status.get("send") == "auto" and status.get("can_be_told") is True,
            str(status.get("health")),
        )

        module.skip(31)                      # half a second not sent
        module.stream(tone_frames(), 1)
        lost = module_status(good, name).get("frames_lost")
        module.close()
        wait_until(lambda: module_status(good, name).get("connected") is False)

        files = sorted(folder.glob("*.opus"))
        total = sum(duration(path) for path in files)
        check(f"{size}: lost sound is counted and filled as before", lost == 31, str(lost))
        check(f"{size}: 4 s sent with half a second lost is 4.5 s stored", 4.1 <= total <= 4.9, f"{total:.2f} s")
        levels[size] = max(loudness(path) for path in files)

    check(
        "the stored sound is as loud at every size",
        abs(levels["small"] - levels["full"]) < 1.5
        and abs(levels["smallest"] - levels["full"]) < 1.5,
        str(levels),
    )

    # --- the Pi tells a module its size ----------------------------------
    name = "esp32-mic-5set"
    module = FakeModule("127.0.0.1", MODULE_PORT, name)
    module.connect()
    module.stream(tone_frames(), 0.5)
    check("a module that listens is told its size right after its hello", module.told == ["auto"], str(module.told))

    code, body = call(
        "PUT", f"/api/mics/modules/{name}", passphrase=good,
        body={"name": "Study", "enabled": True, "send": "smallest"},
    )
    module.stream(tone_frames(), 0.5)
    check("a size chosen in the page reaches the module at once",
          code == 200 and module.told == ["auto", "smallest"] and module.size == "smallest", str(module.told))

    module.stream(tone_frames(), 1)
    status = module_status(good, name)
    check("...and the module's sound then arrives in that size, without a break",
          status.get("health", {}).get("send") == "smallest" and status.get("send") == "smallest"
          and status.get("frames_lost") == 0, str(status.get("health")))

    saved = json.loads(backend.settings_file.read_text(encoding="utf-8"))
    check("the choice is kept in runtime/mics.json",
          next(m for m in saved["modules"] if m["id"] == name)["send"] == "smallest")

    code, body = call(
        "PUT", f"/api/mics/modules/{name}", passphrase=good,
        body={"name": "Study room", "enabled": True},
    )
    module.stream(tone_frames(), 0.3)
    check("saving a room name without a size leaves the size alone, and nothing is sent again",
          code == 200 and module.told == ["auto", "smallest"]
          and module_status(good, name).get("send") == "smallest")

    code, body = call(
        "PUT", f"/api/mics/modules/{name}", passphrase=good,
        body={"name": "Study room", "enabled": True, "send": "tiny"},
    )
    check("a size that does not exist is refused", code == 422, str(code))

    module.close()
    wait_until(lambda: module_status(good, name).get("connected") is False)

    again = FakeModule("127.0.0.1", MODULE_PORT, name)
    again.connect()
    again.stream(tone_frames(), 0.5)
    check("a module that calls again is told the chosen size again", again.told == ["smallest"], str(again.told))
    again.close()
    wait_until(lambda: module_status(good, name).get("connected") is False)

    # --- a module on older firmware --------------------------------------
    name = "esp32-mic-5old"
    old = FakeModule("127.0.0.1", MODULE_PORT, name, listens=False)
    old.connect()
    old.stream(tone_frames(), 0.5)
    code, body = call(
        "PUT", f"/api/mics/modules/{name}", passphrase=good,
        body={"name": "", "enabled": True, "send": "small"},
    )
    old.stream(tone_frames(), 0.5)
    status = module_status(good, name)
    check("a module on older firmware works as before and is shown as one that cannot be told",
          status.get("recording") is True and status.get("can_be_told") is False)

    old._socket.setblocking(False)
    try:
        sent_to_old = old._socket.recv(100)
    except BlockingIOError:
        sent_to_old = b""
    check("...and the Pi sends it nothing", sent_to_old == b"", str(sent_to_old))
    old.close()
    wait_until(lambda: module_status(good, name).get("connected") is False)

    # Leave the list and the stored sound as the checks after this one
    # expect them: without the modules made up here.
    for name in mine:
        call("DELETE", f"/api/mics/modules/{name}", passphrase=good)
        shutil.rmtree(backend.storage / name, ignore_errors=True)


def check_restart(backend: Backend, good: str) -> None:
    """The Restart button: the Pi asks a module to start again."""

    name = "esp32-mic-6new"
    module = FakeModule("127.0.0.1", MODULE_PORT, name)
    module.connect()
    module.stream(tone_frames(), 0.5)
    check("a module on the newest firmware is shown as one that can be restarted",
          module_status(good, name).get("can_restart") is True)

    code, body = call("POST", f"/api/mics/modules/{name}/restart")
    check("without the passphrase a restart is refused", code in (401, 403), str(code))
    module.stream(tone_frames(), 0.3)
    check("...and nothing reaches the module", module.asked == [], str(module.asked))

    code, body = call("POST", f"/api/mics/modules/{name}/restart", passphrase=good)
    module.stream(tone_frames(), 0.3)
    check("Restart in the page reaches the module at once",
          code == 200 and module.asked == ["restart"], f"{code} {module.asked}")

    module.close()
    wait_until(lambda: module_status(good, name).get("connected") is False)
    code, body = call("POST", f"/api/mics/modules/{name}/restart", passphrase=good)
    check("a module that is not connected cannot be asked, and the page is told why",
          code == 409, str(body))

    old_name = "esp32-mic-6old"
    old = FakeModule("127.0.0.1", MODULE_PORT, old_name)
    old.restarts = False                      # like firmware mic-module-3
    old.sets_power = False
    old.connect()
    old.stream(tone_frames(), 0.5)
    code, body = call("POST", f"/api/mics/modules/{old_name}/restart", passphrase=good)
    old.stream(tone_frames(), 0.3)
    check("a module on older firmware is not asked, and the page is told why",
          code == 409 and old.asked == []
          and module_status(good, old_name).get("can_restart") is False, str(body))
    old.close()
    wait_until(lambda: module_status(good, old_name).get("connected") is False)

    code, body = call("POST", "/api/mics/modules/esp32-mic-none/restart", passphrase=good)
    check("a module that is not on the list: 404", code == 404, str(code))

    for mine in (name, old_name):
        call("DELETE", f"/api/mics/modules/{mine}", passphrase=good)
        shutil.rmtree(backend.storage / mine, ignore_errors=True)


def check_power(backend: Backend, good: str) -> None:
    """The sending power choice travels to the module with the sound size."""

    name = "esp32-mic-7near"
    near = FakeModule("127.0.0.1", MODULE_PORT, name, signal=-22)
    near.connect()
    near.stream(tone_frames(), 0.5)
    near.send_status()
    near.stream(tone_frames(), 0.3)

    status = module_status(good, name)
    check("a module on the newest firmware is told its sending power with its sound size",
          near.told == ["auto"] and near.told_power == ["auto"], f"{near.told} {near.told_power}")
    check("the page is told the power asked for, the power in use, and that it can be set",
          status.get("power") == "auto" and status.get("can_set_power") is True
          and status.get("health", {}).get("power") == "low", str(status.get("health")))

    code, body = call(
        "PUT", f"/api/mics/modules/{name}", passphrase=good,
        body={"name": "", "enabled": True, "power": "full"},
    )
    near.stream(tone_frames(), 0.5)
    near.send_status()
    near.stream(tone_frames(), 0.3)
    status = module_status(good, name)
    check("a power chosen in the page reaches the module at once, and the sound size stays",
          code == 200 and near.told_power == ["auto", "full"] and near.told == ["auto", "auto"]
          and status.get("power") == "full" and status.get("send") == "auto"
          and status.get("health", {}).get("power") == "full", f"{near.told_power} {status.get('health')}")

    saved = json.loads(backend.settings_file.read_text(encoding="utf-8"))
    check("the choice is kept in runtime/mics.json",
          next(m for m in saved["modules"] if m["id"] == name)["power"] == "full")

    code, body = call(
        "PUT", f"/api/mics/modules/{name}", passphrase=good,
        body={"name": "Router", "enabled": True},
    )
    near.stream(tone_frames(), 0.3)
    check("saving a room name leaves the power alone, and nothing is sent again",
          code == 200 and near.told_power == ["auto", "full"]
          and module_status(good, name).get("power") == "full")

    code, body = call(
        "PUT", f"/api/mics/modules/{name}", passphrase=good,
        body={"name": "Router", "enabled": True, "power": "medium"},
    )
    check("a power that does not exist is refused", code == 422, str(code))
    near.close()
    wait_until(lambda: module_status(good, name).get("connected") is False)

    old_name = "esp32-mic-7old"
    old = FakeModule("127.0.0.1", MODULE_PORT, old_name)
    old.sets_power = False                     # like firmware mic-module-4
    old.connect()
    old.stream(tone_frames(), 0.5)
    call(
        "PUT", f"/api/mics/modules/{old_name}", passphrase=good,
        body={"name": "", "enabled": True, "power": "low"},
    )
    old.stream(tone_frames(), 0.5)
    check("a module on older firmware is told its sound size only, never a power",
          old.told == ["auto"] and old.told_power == [None]
          and module_status(good, old_name).get("can_set_power") is False,
          f"{old.told} {old.told_power}")
    old.close()
    wait_until(lambda: module_status(good, old_name).get("connected") is False)

    for mine in (name, old_name):
        call("DELETE", f"/api/mics/modules/{mine}", passphrase=good)
        shutil.rmtree(backend.storage / mine, ignore_errors=True)


def check_firmware_sound(folder: Path) -> None:
    """
    The firmware's own sound coding and size picking, run on this
    machine from the very file the firmware is built from.
    """

    compiler = shutil.which("c++")

    if compiler is None:
        print("skip  no C++ compiler here: the firmware's sound coding was not run")
        return

    program = folder / "mic_firmware_check"
    built = subprocess.run(
        [compiler, "-std=c++11", "-o", str(program),
         str(Path(__file__).with_name("mic_firmware_check.cpp"))],
        capture_output=True, text=True,
    )
    check("the firmware's sound file compiles on this machine", built.returncode == 0, built.stderr[:300])

    def tone(frequency: float, level: int, frames: int = 40) -> bytes:
        return array.array(
            "h",
            (int(level * math.sin(2 * math.pi * frequency * i / 16000)) for i in range(256 * frames)),
        ).tobytes()

    def run(mode: str, data: bytes) -> bytes:
        return subprocess.run([str(program), mode], input=data, capture_output=True, check=True).stdout

    # --- small: the same bits as the Pi's coder ---------------------------
    rng = random.Random(11)
    sound = array.array(
        "h",
        (
            max(-32768, min(32767, int(
                1500 * math.sin(2 * math.pi * 310 * i / 16000)
                + 600 * math.sin(2 * math.pi * 2100 * i / 16000)
                + rng.gauss(0, 120)
            )))
            for i in range(256 * 120)
        ),
    ).tobytes()

    coded = run("small", sound)
    state, same = None, len(coded) == 120 * 131

    for number in range(120):
        part = coded[number * 131:(number + 1) * 131]
        ours, new_state = protocol.audioop.lin2adpcm(sound[number * 512:(number + 1) * 512], 2, state)
        same = same and struct.unpack("<hB", part[:3]) == (state or (0, 0)) and part[3:] == ours
        state = new_state

    check("firmware, small: codes the sound bit for bit as the Pi expects", same)

    # --- smallest: voices pass, what 8000 samples cannot hold is taken away
    def level_after(frequency: float) -> float:
        coded = run("smallest", tone(frequency, 4000))
        decoder = protocol.SoundDecoder()
        peak = 0

        for number in range(len(coded) // 67):
            part = coded[number * 67:(number + 1) * 67]
            payload = struct.pack("<I", number) + part
            _, pcm = decoder.decode(protocol.FRAME_AUDIO_SMALLEST, payload)

            if number >= 5:                 # after the filter has filled
                peak = max(peak, max(abs(v) for v in struct.unpack("<256h", pcm)))

        return peak * protocol.SMALL_GAIN / 4000      # 1.0 means unchanged

    low, middle, high = level_after(500), level_after(2500), level_after(6000)
    check("firmware, smallest: a 500 Hz and a 2500 Hz tone come through at their level",
          0.85 <= low <= 1.15 and 0.75 <= middle <= 1.15, f"{low:.2f}, {middle:.2f}")
    check("firmware, smallest: a 6000 Hz tone, too high for it, is taken away", high < 0.12, f"{high:.2f}")

    # --- picking the size ----------------------------------------------
    def tuner(script: list[str]) -> list[tuple[float, str]]:
        answer = subprocess.run(
            [str(program), "tuner"], input="\n".join(script) + "\n",
            capture_output=True, text=True, check=True,
        ).stdout
        return [(int(line.split()[0]) / 1000, line.split()[1]) for line in answer.splitlines()]

    def blocks(start: float, end: float, percent: int, dropped: int = 0) -> list[str]:
        return [f"{ms} {percent} {dropped}" for ms in range(int(start * 1000), int(end * 1000), 16)]

    steps = tuner(blocks(0, 600, 10))
    check("picking: a link that keeps up stays at the full size", steps == [(0.0, "full")], str(steps))

    steps = tuner(blocks(0, 10, 5) + blocks(10, 200, 80))
    check("picking: a queue that stays half full for a second makes it small",
          len(steps) >= 2 and steps[1][1] == "small" and 10.9 <= steps[1][0] <= 11.2, str(steps))
    check("picking: still behind after the queue had 15 seconds to empty makes it smallest",
          len(steps) == 3 and steps[2][1] == "smallest" and 25.9 <= steps[2][0] <= 26.3, str(steps))

    # Small helps; 5 calm minutes later it tries full, which fails at once.
    script = blocks(0, 10, 5) + blocks(10, 12.1, 80) + blocks(12.1, 312.2, 5) + blocks(312.2, 320, 80)
    script += blocks(320, 2000, 5)
    steps = tuner(script)
    check("picking: after 5 calm minutes the larger size is tried",
          len(steps) >= 3 and steps[2][1] == "full" and 311 <= steps[2][0] <= 313, str(steps))
    check("picking: a try that fails is given up within seconds",
          len(steps) >= 4 and steps[3][1] == "small" and steps[3][0] - steps[2][0] <= 3, str(steps))
    # The link was behind until second 320, so the calm starts there.
    check("picking: the next try then comes after twice the wait, 10 calm minutes",
          len(steps) >= 5 and steps[4][1] == "full" and 919 <= steps[4][0] <= 922, str(steps))
    check("picking: a try that holds is kept", len(steps) == 5, str(steps))

    steps = tuner(blocks(0, 5, 5) + ["mode 3"] + blocks(5, 20, 5) + ["mode 1"] + blocks(20, 40, 90))
    check("picking: a size fixed by the Pi is taken at once and kept, however full the queue",
          steps == [(0.0, "full"), (4.992, "smallest"), (19.992, "full")], str(steps))

    # --- starting again when nothing gets through ----------------------
    def restart_at(lines: list[str]) -> float | None:
        answer = subprocess.run(
            [str(program), "restart"], input="\n".join(lines) + "\n",
            capture_output=True, text=True, check=True,
        ).stdout.split()
        return int(answer[0]) / 1000 if answer else None

    def state(start: float, end: float, automatic: int, size: int, pressed: int, before: int = 0) -> list[str]:
        return [
            f"{ms} {automatic} {size} {pressed} {before}"
            for ms in range(int(start * 1000), int(end * 1000), 16)
        ]

    at = restart_at(state(0, 400, 1, 2, 1))
    check("restart: at the smallest size and behind for 2 minutes, the module starts again",
          at is not None and 119.9 <= at <= 120.2, str(at))

    at = restart_at(state(0, 400, 1, 2, 1, before=1))
    check("restart: after one restart that did not help, the next waits 4 minutes",
          at is not None and 239.9 <= at <= 240.2, str(at))

    at = restart_at(state(0, 4000, 1, 2, 1, before=7))
    check("restart: however many did not help, never more often than once an hour",
          at is not None and 3599.9 <= at <= 3600.2, str(at))

    check("restart: at the small size it does not start again, however long it is behind",
          restart_at(state(0, 1000, 1, 1, 1)) is None)
    check("restart: with a size fixed in the page it never starts again by itself",
          restart_at(state(0, 1000, 0, 2, 1)) is None)
    check("restart: a link that keeps up at the smallest size is left alone",
          restart_at(state(0, 1000, 1, 2, 0)) is None)

    at = restart_at(state(0, 100, 1, 2, 1) + state(100, 105, 1, 2, 0) + state(105, 400, 1, 2, 1))
    check("restart: a calm moment of 5 seconds does not start the 2 minutes anew",
          at is not None and 119.9 <= at <= 120.2, str(at))

    at = restart_at(state(0, 100, 1, 2, 1) + state(100, 115, 1, 2, 0) + state(115, 400, 1, 2, 1))
    check("restart: a calm stretch of 15 seconds does",
          at is not None and 234.9 <= at <= 235.2, str(at))

    # --- how strongly it sends ------------------------------------------
    def power(lines: list[str]) -> list[str]:
        return subprocess.run(
            [str(program), "power"], input="\n".join(lines) + "\n",
            capture_output=True, text=True, check=True,
        ).stdout.split()

    check("power: on its own, a module beside its access point sends low, a distant one full",
          power(["0 -22"]) == ["low"] and power(["0 -70"]) == ["full"] and power(["0 -45"]) == ["full"])
    check("power: once low it stays low down to -55 dBm, then goes back to full, and stays full up to -40",
          power(["0 -22", "0 -50", "0 -55", "0 -56", "0 -45", "0 -40"])
          == ["low", "low", "low", "full", "full", "low"])
    check("power: told full, it sends full however strong the signal",
          power(["1 -15", "1 -22"]) == ["full", "full"])
    check("power: told low, it obeys with a fair signal",
          power(["2 -50", "2 -58"]) == ["low", "low"])
    check("power: told low on a weak link, it keeps the full power it needs",
          power(["2 -70", "2 -56"]) == ["full", "full"])
    check("power: told low, a link that turns weak gets its full power back",
          power(["2 -50", "2 -61", "2 -58", "2 -55"]) == ["low", "full", "full", "low"])

    steps = tuner(["mode 2"] + blocks(0, 5, 5) + ["mode 0"] + blocks(5, 400, 5))
    check("picking: back on automatic it goes on from the size in use and tries larger after 5 minutes",
          len(steps) == 3 and steps[1][1] == "small" and steps[2][1] == "full"
          and 303 <= steps[2][0] <= 307, str(steps))


def check_refusals(backend: Backend, good: str) -> None:
    def refused(label: str, module: FakeModule) -> None:
        check(label, module.is_closed_by_other_side(4), "still connected")
        module.close()

    module = FakeModule("127.0.0.1", MODULE_PORT, "Bad Name!")
    module.connect()
    refused("a caller with an unusable name is refused", module)

    module = FakeModule("127.0.0.1", MODULE_PORT, "esp32-mic-slow")
    module.connect(hello=False)
    module.send_hello(rate=8000)
    refused("a module with another sample rate is refused", module)

    module = FakeModule("127.0.0.1", MODULE_PORT, "esp32-mic-web")
    module.connect(hello=False)
    module.send_raw(b"GET / HTTP/1.1\r\nHost: pi\r\n\r\n")
    refused("a caller that is not a module is refused", module)

    module = FakeModule("127.0.0.1", MODULE_PORT, "esp32-mic-mute")
    module.connect(hello=False)
    refused("a caller that never says who it is is hung up on", module)

    code, body = call("GET", "/api/mics/settings", passphrase=good)
    ids = [entry["id"] for entry in body["modules"]]
    check("none of them was added to the list", ids == ["esp32-mic-a1b2"], str(ids))

    module = FakeModule("127.0.0.1", MODULE_PORT, "esp32-mic-c3d4")
    module.connect()
    module.stream(tone_frames(), 0.5)
    refused("a module that falls silent is hung up on", module)
    check(
        "...and shown as not connected",
        wait_until(lambda: module_status(good, "esp32-mic-c3d4").get("connected") is False),
    )


def check_same_module_twice(backend: Backend, good: str) -> None:
    name = "esp32-mic-c3d4"

    first = FakeModule("127.0.0.1", MODULE_PORT, name, version="first")
    first.connect()
    first_thread = stream_in_background(first, 30)
    time.sleep(1.0)

    second = FakeModule("127.0.0.1", MODULE_PORT, name, version="second")
    second.connect()
    second_thread = stream_in_background(second, 30)

    first_thread.join(timeout=8)
    check("the same module calling again ends its old connection", not first_thread.is_alive())
    check(
        "...and the new one is the one shown",
        wait_until(lambda: module_status(good, name).get("firmware_version") == "second"),
        str(module_status(good, name).get("firmware_version")),
    )

    return second, second_thread


def check_switch_and_remove(backend: Backend, good: str, module: FakeModule, thread: threading.Thread) -> None:
    name = module.name
    folder = backend.storage / name
    path = f"/api/mics/modules/{name}"

    check("it is storing", wait_until(lambda: module_status(good, name).get("recording") is True))

    code, _ = call("PUT", path, passphrase=good, body={"name": "  Hall ", "enabled": False})
    check("a module can be named and switched off", code == 200, str(code))

    status = module_status(good, name)
    check("the room name is kept, tidied", status.get("name") == "Hall", str(status.get("name")))
    check("switched off: storing stops", wait_until(lambda: module_status(good, name).get("recording") is False))
    check("...but it stays connected", module_status(good, name).get("connected") is True)

    # ffmpeg may still be finishing its last file for a moment.
    wait_until(lambda: not backend.receiver.files_in_use())
    time.sleep(0.5)
    count = len(list(folder.glob("*.opus")))
    time.sleep(2 * SEGMENT_SECONDS + 0.5)
    check("...and no new file appears", len(list(folder.glob("*.opus"))) == count)

    code, _ = call("PUT", path, passphrase=good, body={"name": "Hall", "enabled": True})
    check("switched on again: storing starts again", wait_until(lambda: module_status(good, name).get("recording") is True))

    code, _ = call("PUT", "/api/mics/modules/esp32-mic-none", passphrase=good, body={"name": "x", "enabled": True})
    check("an unknown module cannot be changed", code == 404, str(code))

    # Taken out of the wall: it stops calling, then it is removed.
    module.close()
    thread.join(timeout=5)
    wait_until(lambda: module_status(good, name).get("connected") is False)
    check("it has stored sound", len(list(folder.glob("*.opus"))) > 0)

    code, body = call("DELETE", path, passphrase=good)
    ids = [entry["id"] for entry in (body or {}).get("modules", [])]
    check("a module can be removed from the list", code == 200 and name not in ids, str(ids))
    check("...and its stored sound is deleted", not folder.exists())

    code, _ = call("DELETE", path, passphrase=good)
    check("removing it twice is refused", code == 404, str(code))


def check_settings(backend: Backend, good: str) -> None:
    base = "/api/mics/settings"

    code, body = call(
        "PUT",
        base,
        passphrase=good,
        body={"enabled": True, "keep_minutes": 90, "ram_limit_mb": 200, "opus_bitrate_kbps": 24},
    )
    check(
        "the general settings can be saved",
        code == 200 and body["keep_minutes"] == 90 and body["ram_limit_mb"] == 200,
        str(code),
    )
    check(
        "...and the module list is left alone by it",
        [entry["id"] for entry in body["modules"]] == ["esp32-mic-a1b2"],
        str(body["modules"]),
    )

    code, _ = call(
        "PUT",
        base,
        passphrase=good,
        body={"enabled": True, "keep_minutes": 90, "ram_limit_mb": 1, "opus_bitrate_kbps": 24},
    )
    check("a limit that makes no sense is refused", code == 422, str(code))

    code, _ = call(
        "PUT",
        base,
        passphrase=good,
        body={"enabled": True, "keep_minutes": 120, "ram_limit_mb": 120, "opus_bitrate_kbps": 32},
    )
    check("back to the defaults", code == 200, str(code))


def check_store_rules(folder: Path) -> None:
    """The age, size and give-way rules, on files made for the purpose."""

    storage = folder / "store_rules"
    settings = MicSettingsService(folder / "store_rules.json")
    in_use: set[Path] = set()
    free = {"bytes": 10_000 * MEGABYTE}

    store = MicStoreService(
        settings,
        storage,
        lambda: set(in_use),
        lambda: 250,
        free_bytes=lambda: free["bytes"],
    )

    hall = storage / "esp32-mic-hall"
    room = storage / "esp32-mic-room"

    # --- age ----------------------------------------------------------
    old = make_file(hall, name_for(3 * 3600), 0.1, 3 * 3600 - 60)
    recent = make_file(hall, name_for(3600), 0.1, 3600 - 60)
    stranger = make_file(storage / "not a module", name_for(9 * 3600), 0.1, 9 * 3600)

    store.clean()
    check("sound older than 2 hours is deleted", not old.exists())
    check("sound from an hour ago is kept", recent.exists())
    check("a folder that is not a module's is never touched", stranger.exists())

    recent.unlink()

    # --- size ---------------------------------------------------------
    current = settings.get()
    current.ram_limit_mb = 5
    settings.save(current)

    files = []

    for index in range(8):
        age = 3000 - index * 300            # oldest first
        owner = hall if index % 2 == 0 else room
        files.append(make_file(owner, name_for(age), 1, age - 60))

    in_use.add(files[0])                    # the oldest is "being written"
    fresh = make_file(room, name_for(1), 1, 0)

    store.clean()

    left = [path for path in files if path.exists()]
    total = sum(path.stat().st_size for path in left) + fresh.stat().st_size
    check("over the limit: sound is deleted down to the limit", total <= 5 * MEGABYTE, f"{total / MEGABYTE:.1f} MB")
    check("...the oldest first", [path.exists() for path in files[1:]] == [False] * 4 + [True] * 3, str([path.exists() for path in files]))
    check("...but never a file being written", files[0].exists())
    check("...nor one written a moment ago", fresh.exists())
    check(
        "...and both modules lose alike",
        abs(len(list(hall.glob("*.opus"))) - len(list(room.glob("*.opus")))) <= 2,
    )

    status = store.status()
    check("the page is told how many were deleted", status["deleted_for_age"] == 1 and status["deleted_for_size"] == 4, str(status))

    # --- giving way to the camera clips ---------------------------------
    in_use.clear()
    remaining = [path for path in files if path.exists()]
    oldest = remaining[0]

    store.give_way_if_ram_short()
    check("with free RAM nothing gives way", all(path.exists() for path in remaining))

    # Free RAM is just under the floor (250 + 50 MB) and each deleted
    # megabyte frees one.
    start_count = len(remaining)
    free_base = 299 * MEGABYTE

    def free_now() -> int:
        gone = start_count - sum(1 for path in remaining if path.exists())
        return free_base + gone * MEGABYTE

    store._free_bytes = free_now
    store.give_way_if_ram_short()

    check("RAM short: the oldest sound gives way", not oldest.exists())
    check(
        "...and only as much as is needed",
        sum(1 for path in remaining if path.exists()) == start_count - 1,
        str(sum(1 for path in remaining if path.exists())),
    )
    check("the page is told it gave way", store.status()["deleted_for_ram"] == 1 and store.status()["last_gave_way_at"] is not None)


def check_main_switch(backend: Backend, good: str) -> None:
    def port_open() -> bool:
        try:
            socket.create_connection(("127.0.0.1", MODULE_PORT), timeout=1).close()
            return True
        except OSError:
            return False

    body = {"enabled": False, "keep_minutes": 120, "ram_limit_mb": 120, "opus_bitrate_kbps": 32}
    call("PUT", "/api/mics/settings", passphrase=good, body=body)
    check("switched off as a whole: the port is closed", wait_until(lambda: not port_open(), 4))

    _, status = call("GET", "/api/mics/status", passphrase=good)
    check("...and the page is told", status["enabled"] is False and status["listening"] is False, str(status["listening"]))

    body["enabled"] = True
    call("PUT", "/api/mics/settings", passphrase=good, body=body)
    check("switched on again: the port is open again", wait_until(port_open, 4))


def check_busy_port_and_damaged_file(folder: Path) -> None:
    other = Backend(folder / "second", MODULE_PORT)
    other.receiver.start()

    check(
        "a port that is taken does not stop anything; it is reported",
        wait_until(lambda: other.receiver.status()["last_error"] is not None, 4)
        and other.receiver.status()["listening"] is False,
        str(other.receiver.status()["last_error"]),
    )
    other.receiver.stop()

    damaged = folder / "damaged.json"
    damaged.write_text("{not json", encoding="utf-8")
    settings = MicSettingsService(damaged)
    check(
        "a damaged settings file is put aside and the defaults are used",
        settings.get().ram_limit_mb == 120 and damaged.with_suffix(".damaged").exists(),
    )


def check_shutdown(backend: Backend, good: str) -> None:
    name = "esp32-mic-a1b2"
    folder = backend.storage / name

    module = FakeModule("127.0.0.1", MODULE_PORT, name)
    module.connect()
    thread = stream_in_background(module, 30)
    wait_until(lambda: module_status(good, name).get("recording") is True)
    time.sleep(1.0)

    started = time.monotonic()
    backend.receiver.stop()
    backend.store.stop()
    took = time.monotonic() - started

    check("shutting down is quick", took < 8, f"{took:.1f} s")

    newest = max(folder.glob("*.opus"), key=lambda path: path.stat().st_mtime)
    check("the last file was finished and plays", duration(newest) > 0, newest.name)

    left = subprocess.run(
        ["pgrep", "-f", str(backend.storage)],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.split()
    check("no ffmpeg is left running", left == [], str(left))

    module.close()
    thread.join(timeout=5)


def run_checks() -> None:
    if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None:
        raise SystemExit("ffmpeg and ffprobe are needed for this check.")

    # The real waits are longer than a check should take.
    passphrase_module.WRONG_PASSPHRASE_DELAY_SECONDS = 0.05
    receiver_module.HELLO_TIMEOUT_SECONDS = 2
    receiver_module.SILENCE_TIMEOUT_SECONDS = 2
    # Really 30 seconds; a hole longer than this ends the file.
    receiver_module.MAX_SILENCE_FILL_SECONDS = 1
    # Really 10 seconds: a file written this recently is left for the
    # next batch.
    disk_copy_module.FRESH_FILE_SECONDS = 1

    folder = Path(tempfile.mkdtemp(prefix="mics_check_"))

    try:
        backend = Backend(folder, MODULE_PORT, segment_seconds=SEGMENT_SECONDS)
        backend.receiver.start()
        server = start_api(backend.app, API_PORT)
        wait_until(lambda: backend.receiver.status()["listening"], 4)

        good = "kamre ki awaaz 42 %&+"

        check_passphrase(backend, good)
        check_receiving(backend, good)
        check_lost_sound(backend, good)
        check_sound_sizes(backend, good)
        check_restart(backend, good)
        check_power(backend, good)
        check_firmware_sound(folder)
        check_live(backend, good)
        check_download(backend, good, folder)
        check_disk_download(backend, good, folder)
        check_refusals(backend, good)
        module, thread = check_same_module_twice(backend, good)
        check_switch_and_remove(backend, good, module, thread)
        check_settings(backend, good)
        check_store_rules(folder)
        check_disk_copy_rules(folder)
        check_batch_and_days(folder)
        check_main_switch(backend, good)
        check_busy_port_and_damaged_file(folder)
        check_shutdown(backend, good)

        server.should_exit = True
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def copy_to_earlier_days(disk: Path, days: int) -> None:
    """
    For trying the page: the sound the pretend disk holds of today is
    also put there for the days before, so there are older days to
    choose and download.
    """

    for path in list((disk / "mics").glob("*/*/*/*/*/*.opus")):
        module_folder = path.parents[4]
        began = datetime.strptime(path.stem, "%Y%m%d_%H%M%S")

        if began.date() != datetime.now(LOCAL_TIME_ZONE).date():
            continue

        for back in range(1, days + 1):
            earlier = began - timedelta(days=back)
            target = module_folder / f"{earlier:%Y/%m/%d/%H}" / f"{earlier:%Y%m%d_%H%M%S}.opus"

            if not target.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, target)
                moment = path.stat().st_mtime - back * 86400
                os.utime(target, (moment, moment))


def serve(port: int) -> None:
    folder = Path(tempfile.mkdtemp(prefix="mics_demo_"))
    backend = Backend(folder, 3334, host="0.0.0.0")
    backend.disk_on = True
    backend.receiver.start()
    backend.store.start()

    def pretend_batches() -> None:
        # Stands for the batches of the cameras' disk copy, which on the
        # Pi run every half hour.
        while True:
            time.sleep(30)
            backend.archive.flush(reason="manual")
            copy_to_earlier_days(backend.disk, 3)
            backend.disk_copy.note_days(backend.disk)

    threading.Thread(target=pretend_batches, daemon=True).start()

    print(f"Stand-in backend on http://127.0.0.1:{port}")
    print("Modules call port 3334, for example:")
    print("  uv run python tests/fake_mic_module.py")
    print(f"Sound is stored under: {backend.storage}")
    print(f"The pretend USB disk is: {backend.disk} (a batch every 30 s,")
    print("  and today's sound is also put there for the 3 days before)")

    try:
        uvicorn.run(backend.app, host="127.0.0.1", port=port, log_level="warning")
    finally:
        backend.receiver.stop()
        backend.store.stop()
        shutil.rmtree(folder, ignore_errors=True)


if __name__ == "__main__":
    if "--serve" in sys.argv:
        serve(int(sys.argv[sys.argv.index("--serve") + 1]))
    else:
        run_checks()

        print()

        if failures:
            print(f"{failures} check(s) FAILED")
            sys.exit(1)

        print("all checks passed")
