"""
Check of the Recordings downloads: the join of clips by their indexes
(clip_join.py), the picking of clips for a stretch of time, the limit,
and the addresses, with a pretend USB disk and a pretend Backblaze.

Run on the development machine:

    uv run python tests/check_recordings.py

It needs ffmpeg and ffprobe, to make small clips the way the recorder
does and to compare the joined file with ffmpeg's own join. It needs no
camera, disk or internet. It prints what it checked and ends with
"ALL OK", or stops at the first check that fails.

To try the Recordings tab in a browser on this machine, without the Pi:

    uv run python tests/check_recordings.py --serve 8011

and point the frontend's development server at it
(VITE_BACKEND_TARGET=http://127.0.0.1:8011).
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import uvicorn
from fastapi import FastAPI

from home_automation.api.routes import health, recordings
from home_automation.config.backblaze_credentials import BackblazeAccount
from home_automation.services import clip_join
from home_automation.services.clip_download_service import ClipDownloadService
from home_automation.services.clip_naming import LOCAL_TIME_ZONE
from home_automation.services.cloud_clip_source import CloudClipSource


API_PORT = 8765
BASE = f"http://127.0.0.1:{API_PORT}/api/cameras/recordings"

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")

CLIP_SECONDS = 6      # length of a made-up clip
SEGMENT = 180         # what the names pretend, as on the Pi


def check(what: str, condition: bool, detail: str = "") -> None:
    print(("ok    " if condition else "FAILED ") + what + (f"  [{detail}]" if detail else ""))

    if not condition:
        sys.exit(1)


# ----------------------------------------------------------------------
# Made-up clips
# ----------------------------------------------------------------------

def make_clips(folder: Path, name: str, sound: bool, count: int = 6) -> list[Path]:
    """Clips cut by ffmpeg's segment muxer, as the recorder cuts them."""

    folder.mkdir(parents=True, exist_ok=True)

    command = [
        FFMPEG, "-v", "error", "-y",
        "-f", "lavfi", "-i", "testsrc2=size=320x240:rate=15",
    ]

    if sound:
        command += ["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=8000"]

    command += [
        "-t", str(CLIP_SECONDS * count),
        "-c:v", "libx264", "-preset", "ultrafast", "-g", "15",
        "-pix_fmt", "yuv420p",
    ]

    if sound:
        command += ["-c:a", "aac", "-b:a", "32k"]

    command += [
        "-f", "segment",
        "-segment_time", str(CLIP_SECONDS),
        "-reset_timestamps", "1",
        "-segment_format", "mp4",
        "-segment_format_options", "movflags=+faststart",
        str(folder / f"{name}_%02d.mp4"),
    ]

    subprocess.run(command, check=True)
    return sorted(folder.glob(f"{name}_*.mp4"))[:count]


def lay_out(
    root: Path,
    camera: str,
    first_closed: datetime,
    count: int,
    files: list[Path],
    ending: str = "mp4",
) -> list[tuple[str, Path]]:
    """
    Put clips under root with the names the Pi gives them, one every
    three minutes, taking the made-up clips in turn. Returns
    (key, file it was made from).
    """

    number = camera.removeprefix("cam")
    made = []

    for position in range(count):
        closed = first_closed + timedelta(seconds=SEGMENT * position)
        key = (
            f"{camera}/{closed:%Y/%m/%d/%H}/"
            f"cam_{number}_{closed:%Y_%m_%d_%H_%M_%S}.{ending}"
        )
        source = files[position % len(files)]
        target = root / key
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        made.append((key, source))

    return made


def at(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=LOCAL_TIME_ZONE)


# ----------------------------------------------------------------------
# Pretend disk and pretend Backblaze
# ----------------------------------------------------------------------

class PretendDisk:
    """Answers like ArchiveService does for browsing."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.kept_awake = 0

    def list_clips(self, camera: str, day: str) -> list[dict]:
        year, month, day_number = day.split("-")
        folder = self.root / camera / year / month / day_number

        return sorted(
            (
                {"key": str(path.relative_to(self.root)), "size": path.stat().st_size}
                for path in folder.glob("*/*")
                if path.is_file()
            ),
            key=lambda clip: clip["key"],
        )

    def clip_path(self, key: str) -> Path:
        path = self.root / key

        if not path.is_file():
            raise FileNotFoundError(key)

        return path

    def stay_awake(self) -> None:
        self.kept_awake += 1


class PretendBackblaze:
    """One account: a folder. Counts what is asked of it."""

    requests = 0
    listings = 0
    delay = 0.0
    root: Path

    def __init__(self, account: BackblazeAccount) -> None:
        if account.name == "broken":
            raise RuntimeError("this account does not answer")

        self._folder = PretendBackblaze.root / account.name

    def list(self, prefix: str) -> list[tuple[str, int]]:
        PretendBackblaze.listings += 1

        return [
            (str(path.relative_to(self._folder)), path.stat().st_size)
            for path in sorted((self._folder / prefix).rglob("*"))
            if path.is_file()
        ]

    def pieces(self, key: str, start: int, count: int):
        PretendBackblaze.requests += 1

        with (self._folder / key).open("rb") as handle:
            handle.seek(start)

            while count:
                piece = handle.read(min(64 * 1024, count))

                if not piece:
                    return

                count -= len(piece)
                time.sleep(PretendBackblaze.delay)
                yield piece


class Backend:
    """The download service and its addresses over pretend sources."""

    def __init__(self, folder: Path, real_clock: bool = False) -> None:
        self.disk_root = folder / "disk"
        self.cloud_root = folder / "cloud"
        self.disk_root.mkdir(parents=True)
        self.cloud_root.mkdir(parents=True)
        PretendBackblaze.root = self.cloud_root

        self.settings = SimpleNamespace(
            segment_seconds=SEGMENT,
            archive_enabled=True,
            archive_disk_device=str(self.disk_root),
            recordings_limit_minutes=60,
            recordings_limit_window_minutes=15,
            cameras=[
                SimpleNamespace(key="cam1", name="Front door"),
                SimpleNamespace(key="cam3", name="Street"),
            ],
        )

        self.accounts = [
            BackblazeAccount(name=name, key_id="k", application_key="s", bucket="b")
            for name in ("first", "second", "broken")
        ]

        self.disk = PretendDisk(self.disk_root)
        self.now = 1000.0

        self.service = ClipDownloadService(
            SimpleNamespace(get=lambda: self.settings),
            self.disk,
            CloudClipSource(
                SimpleNamespace(get=lambda: SimpleNamespace(accounts=self.accounts)),
                connect=PretendBackblaze,
            ),
            **({} if real_clock else {"clock": lambda: self.now}),
        )

        self.app = FastAPI()
        self.app.state.clip_download_service = self.service
        self.app.include_router(health.router)
        self.app.include_router(recordings.router)

    def forget_downloads(self) -> None:
        """Move the clock past the limit's time."""

        self.now += 16 * 60


def start_api(app: FastAPI, port: int) -> uvicorn.Server:
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    )
    threading.Thread(target=server.run, daemon=True).start()

    while not server.started:
        time.sleep(0.05)

    return server


def get(path: str):
    """(status, headers, content) of one address."""

    try:
        with urllib.request.urlopen(BASE + path, timeout=30) as response:
            return response.status, response.headers, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.headers, error.read()


def get_json(path: str):
    code, _headers, body = get(path)
    return code, json.loads(body)


# ----------------------------------------------------------------------
# Comparing with ffmpeg
# ----------------------------------------------------------------------

def ffmpeg_join(files: list[Path], output: Path) -> None:
    listing = output.with_suffix(".txt")
    listing.write_text("".join(f"file '{path}'\n" for path in files))

    subprocess.run(
        [
            FFMPEG, "-v", "error", "-y", "-f", "concat", "-safe", "0",
            "-i", str(listing), "-c", "copy", "-movflags", "+faststart",
            str(output),
        ],
        check=True,
        stderr=subprocess.DEVNULL,
    )


def track_kinds(path: Path) -> list[str]:
    return subprocess.run(
        [FFPROBE, "-v", "error", "-show_entries", "stream=codec_type",
         "-of", "csv=p=0", str(path)],
        check=True, capture_output=True, text=True,
    ).stdout.split()


def track_data(path: Path, number: int) -> bytes:
    """The pictures or the sound of one track, exactly as stored."""

    return subprocess.run(
        [FFMPEG, "-v", "error", "-i", str(path), "-map", f"0:{number}",
         "-c", "copy", "-f", "data", "-"],
        check=True, capture_output=True,
    ).stdout


def same_as_clips(joined: Path, files: list[Path]) -> bool:
    """Every track of the joined file holds the clips' own pictures
    and sound, one clip after the other, nothing changed."""

    kinds = track_kinds(joined)

    return bool(kinds) and all(
        track_data(joined, number)
        == b"".join(track_data(path, number) for path in files)
        for number in range(len(kinds))
    )


def timing(path: Path) -> tuple[dict, dict]:
    """Per track: when it starts in seconds, and for every piece when
    it comes after the first one, how long it lasts and its flags."""

    shown = json.loads(subprocess.run(
        [FFPROBE, "-v", "error",
         "-show_entries", "stream=index,start_time:packet=stream_index,pts,duration,flags",
         "-of", "json", str(path)],
        check=True, capture_output=True, text=True,
    ).stdout)

    starts = {
        stream["index"]: float(stream["start_time"]) for stream in shown["streams"]
    }
    pieces: dict[int, list] = {}

    for packet in shown["packets"]:
        pieces.setdefault(packet["stream_index"], []).append(
            (int(packet["pts"]), int(packet["duration"]), packet["flags"][:1])
        )

    for number, listed in pieces.items():
        listed.sort()
        first = listed[0][0]
        pieces[number] = [(pts - first, length, flag) for pts, length, flag in listed]

    return starts, pieces


def same_times_as_ffmpeg(joined: Path, files: list[Path]) -> bool:
    """
    Every piece comes at the same moment and lasts as long as in
    ffmpeg's own join of the same clips. Allowed for rounding: two of
    the track's own time steps on a piece (ffmpeg adds up clip lengths
    in microseconds, this join in exact fractions), and a millisecond
    on where a track starts. (ffmpeg's join is not
    used to compare the content: it rewrites the key pictures of clips
    made by ffmpeg's own encoder. On real camera clips the two joins
    were the same to the byte, 29 Nov 2026.)
    """

    theirs = joined.with_name(joined.stem + "_ffmpeg.mp4")
    ffmpeg_join(files, theirs)

    my_starts, my_pieces = timing(joined)
    their_starts, their_pieces = timing(theirs)

    def close(mine: list, theirs: list) -> bool:
        return len(mine) == len(theirs) and all(
            abs(a[0] - b[0]) <= 2 and abs(a[1] - b[1]) <= 2 and a[2] == b[2]
            for a, b in zip(mine, theirs)
        )

    return (
        my_pieces.keys() == their_pieces.keys()
        and all(close(my_pieces[n], their_pieces[n]) for n in my_pieces)
        and all(
            abs(my_starts[number] - their_starts[number]) <= 0.002
            for number in my_starts
        )
    )


def decodes(path: Path) -> bool:
    result = subprocess.run(
        [FFMPEG, "-v", "error", "-xerror", "-i", str(path), "-f", "null", "-"],
        capture_output=True, text=True,
    )
    return result.returncode == 0 and "Error" not in result.stderr


# ----------------------------------------------------------------------
# The checks
# ----------------------------------------------------------------------

def run_checks() -> None:
    if FFMPEG is None or FFPROBE is None:
        print("ffmpeg and ffprobe are needed for this check.")
        sys.exit(1)

    folder = Path(tempfile.mkdtemp(prefix="recordings_check_"))

    try:
        with_sound = make_clips(folder / "made", "sound", sound=True)
        no_sound = make_clips(folder / "made", "silent", sound=False)
        check("made-up clips written by ffmpeg", len(with_sound) == 6 and len(no_sound) == 6)

        # --- the join itself, against ffmpeg's join --------------------
        for label, files in (("picture and sound", with_sound), ("picture only", no_sound)):
            clips, left_out = clip_join.read_clips([clip_join.FileClip(p) for p in files])
            plan = clip_join.plan_join(clips, left_out)
            mine = folder / f"mine_{label[:9].strip()}.mp4"
            mine.write_bytes(b"".join(plan.pieces()))

            check(f"join, {label}: size said in advance is the size written",
                  mine.stat().st_size == plan.total_bytes)
            check(f"join, {label}: the clips' own pictures and sound, nothing changed",
                  same_as_clips(mine, files))
            check(f"join, {label}: every piece has the same times as in ffmpeg's join",
                  same_times_as_ffmpeg(mine, files))
            check(f"join, {label}: plays through without an error", decodes(mine))
            check(f"join, {label}: length is the sum of the clips",
                  abs(plan.seconds - CLIP_SECONDS * 6) < 0.5, f"{plan.seconds:.2f} s")

        cut_short = folder / "cut_short.mp4"
        whole = with_sound[2].read_bytes()
        cut_short.write_bytes(whole[:len(whole) // 2])
        clips, left_out = clip_join.read_clips(
            [clip_join.FileClip(p) for p in (with_sound[0], cut_short, with_sound[1])]
        )
        check("join: a clip cut short is left out and named",
              len(clips) == 2 and left_out[0][0] == "cut_short.mp4", left_out[0][1])

        try:
            both, _ = clip_join.read_clips(
                [clip_join.FileClip(with_sound[0]), clip_join.FileClip(no_sound[0])]
            )
            clip_join.plan_join(both)
            refused = False
        except clip_join.JoinError:
            refused = True
        check("join: clips with and without sound are refused together", refused)

        # --- the pretend installation ---------------------------------
        backend = Backend(folder / "pi")
        disk, cloud = backend.disk_root, backend.cloud_root

        # cam1 on the disk: 13:03:21 to 15:00:21 on 28 Nov, and across
        # midnight from 23:48:21.
        day_clips = lay_out(disk, "cam1", at("2026-11-28T13:03:21"), 40, with_sound)
        lay_out(disk, "cam1", at("2026-11-28T23:48:21"), 10, with_sound)
        # cam3: no sound.
        lay_out(disk, "cam3", at("2026-11-28T14:00:32"), 10, no_sound)
        # The cloud: 28 Nov in one account, 29 Nov in another, the same
        # clips as on the disk so both downloads must be the same file.
        lay_out(cloud / "first", "cam1", at("2026-11-28T13:03:21"), 40, with_sound)
        lay_out(cloud / "first", "cam1", at("2026-11-28T23:48:21"), 4, with_sound)
        for key, source in lay_out(folder / "tmp", "cam1", at("2026-11-28T23:48:21"), 10, with_sound)[4:]:
            target = cloud / "second" / key
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
        (cloud / "broken").mkdir()

        server = start_api(backend.app, API_PORT)

        # --- status and browsing --------------------------------------
        code, status = get_json("/status")
        check("status answers", code == 200)
        check("status lists the cameras", [c["key"] for c in status["cameras"]] == ["cam1", "cam3"])
        check("both sources can be read",
              status["sources"]["disk"]["available"] and status["sources"]["cloud"]["available"])
        check("the limit is 60 minutes of video in 15 minutes for each source, nothing used",
              all(
                  status["limits"][source]["minutes"] == 60
                  and status["limits"][source]["window_minutes"] == 15
                  and status["limits"][source]["left_minutes"] == 60
                  for source in ("disk", "cloud")
              ))

        code, clips = get_json("/clips?source=disk&camera=cam1&day=2026-11-28")
        check("disk: the day's clips are listed", code == 200 and len(clips) == 44, f"{len(clips)} clips")
        check("a clip covers the three minutes before the time in its name",
              clips[0]["start"].startswith("2026-11-28T13:00:21")
              and clips[0]["end"].startswith("2026-11-28T13:03:21"))

        code, clips = get_json("/clips?source=cloud&camera=cam1&day=2026-11-29")
        check("cloud: a day is found in the account that holds it, a dead account is passed over",
              code == 200 and len(clips) == 6, f"{len(clips)} clips")

        # --- checking a stretch ---------------------------------------
        code, found = get_json("/check?source=disk&camera=cam1&start=2026-11-28T14:00&minutes=15")
        check("check: every clip that overlaps the stretch is taken",
              code == 200 and found["clips"] == 6
              and found["first_start"].startswith("2026-11-28T13:57:21")
              and found["last_end"].startswith("2026-11-28T14:15:21"))
        check("check: allowed, with the file's name",
              found["allowed"] and found["file_name"] == "cam1_2026-11-28_14-00-00_15min.mp4")

        code, found = get_json("/check?source=disk&camera=cam1&start=2026-11-20T14:00&minutes=15")
        check("check: nothing stored is said plainly", code == 200 and not found["allowed"]
              and found["clips"] == 0, found["reason"])

        # --- a download from the disk ---------------------------------
        # The six clips finished between 14:00:21 and 14:15:21.
        wanted = [source for _key, source in day_clips][19:25]
        code, headers, body = get("/download?source=disk&camera=cam1&start=2026-11-28T14:00&minutes=15")
        check("disk download answers", code == 200)
        check("the size is told before the file is sent, and is right",
              int(headers["Content-Length"]) == len(body), f"{len(body)} bytes")
        check("the file has a name",
              'filename="cam1_2026-11-28_14-00-00_15min.mp4"' in headers["Content-Disposition"])

        downloaded = folder / "downloaded.mp4"
        downloaded.write_bytes(body)
        check("disk download: the pictures and sound of exactly those six clips, "
              "with the times of ffmpeg's join",
              same_as_clips(downloaded, wanted)
              and same_times_as_ffmpeg(downloaded, wanted))
        check("the disk was kept awake while it was read", backend.disk.kept_awake > 0)

        code, status = get_json("/status")
        check("afterwards: the download is noted as complete and 15 minutes are used",
              status["download"] is None and status["last_download"]["complete"]
              and status["limits"]["disk"]["used_minutes"] == 15
              and status["limits"]["cloud"]["used_minutes"] == 0)

        # --- the same stretch from the cloud --------------------------
        PretendBackblaze.requests = 0
        code, headers, cloud_body = get("/download?source=cloud&camera=cam1&start=2026-11-28T14:00&minutes=15")
        check("cloud download answers, and its name says cloud",
              code == 200 and "_15min_cloud.mp4" in headers["Content-Disposition"])
        check("cloud download: the very same file as from the disk", cloud_body == body)
        check("cloud download: two requests a clip, index and content",
              PretendBackblaze.requests == 12, f"{PretendBackblaze.requests} requests")

        # --- across midnight, across two accounts ---------------------
        backend.forget_downloads()
        code, _headers, night_disk = get("/download?source=disk&camera=cam1&start=2026-11-28T23:50&minutes=20")
        code2, _headers, night_cloud = get("/download?source=cloud&camera=cam1&start=2026-11-28T23:50&minutes=20")
        check("a stretch across midnight is found on the disk and in two cloud accounts alike",
              code == 200 and code2 == 200 and night_disk == night_cloud and len(night_disk) > 0)

        # --- the limit --------------------------------------------------
        # 20 minutes are used of each source and the clock of this check
        # has not moved, so 45 more from the disk do not fit in 60.
        code, refused = get_json("/download?source=disk&camera=cam1&start=2026-11-28T14:00&minutes=45")
        check("the limit refuses what no longer fits", code == 429, refused["detail"])

        get("/download?source=disk&camera=cam1&start=2026-11-28T14:00&minutes=40")
        code, status = get_json("/status")
        code, found = get_json("/check?source=cloud&camera=cam1&start=2026-11-28T14:00&minutes=40")
        check("the disk copy and the cloud copy are counted separately",
              status["limits"]["disk"]["left_minutes"] == 0
              and status["limits"]["cloud"]["left_minutes"] == 40
              and found["allowed"])

        backend.forget_downloads()
        code, found = get_json("/check?source=disk&camera=cam1&start=2026-11-28T14:00&minutes=45")
        check("15 minutes later everything is free again", found["allowed"]
              and found["limit"]["left_minutes"] == 60)

        code, refused = get_json("/download?source=disk&camera=cam1&start=2026-11-28T13:00&minutes=90")
        check("more than the limit in one download is refused", code == 429, refused["detail"])

        get("/download?source=disk&camera=cam1&start=2026-11-28T13:00&minutes=45")
        backend.now += 10 * 60
        get("/download?source=disk&camera=cam3&start=2026-11-28T14:00&minutes=10")
        code, found = get_json("/check?source=disk&camera=cam1&start=2026-11-28T14:00&minutes=30")
        code, other = get_json("/check?source=cloud&camera=cam1&start=2026-11-28T14:00&minutes=60")
        check("meanwhile the cloud copy is free in full", other["allowed"])
        check("the wait is until enough earlier downloads stop counting",
              not found["allowed"] and 4 * 60 <= found["wait_seconds"] <= 5 * 60,
              f"{found['wait_seconds']} s: {found['reason']}")

        backend.now += 5 * 60 + 1
        code, found = get_json("/check?source=disk&camera=cam1&start=2026-11-28T14:00&minutes=30")
        check("after that wait it is allowed", found["allowed"])
        backend.forget_downloads()

        # --- one at a time, and a download that breaks off -----------
        held = backend.service.download("disk", "cam1", at("2026-11-28T14:00"), 5)
        code, refused = get_json("/download?source=disk&camera=cam3&start=2026-11-28T14:00&minutes=5")
        check("a second download while one runs is refused", code == 409, refused["detail"])
        code, status = get_json("/status")
        check("the running download shows in the status",
              status["download"] is not None and status["download"]["sent_bytes"] == 0)

        next(held)
        held.close()
        code, status = get_json("/status")
        check("a download that breaks off is noted as not complete and lets the next one in",
              status["download"] is None and status["last_download"]["complete"] is False)
        code, _headers, body = get("/download?source=disk&camera=cam3&start=2026-11-28T14:00&minutes=5")
        check("the next download runs, picture only", code == 200 and len(body) > 0)
        backend.forget_downloads()

        # --- a damaged clip in the stretch ----------------------------
        damaged = disk / "cam1/2026/11/28/14/cam_1_2026_11_28_14_06_21.mp4"
        whole = damaged.read_bytes()
        damaged.write_bytes(whole[:len(whole) // 2])
        code, headers, body = get("/download?source=disk&camera=cam1&start=2026-11-28T14:00&minutes=15")
        code2, status = get_json("/status")
        check("a damaged clip is left out, the rest is sent",
              code == 200 and int(headers["Content-Length"]) == len(body)
              and status["last_download"]["left_out"] == 1
              and status["last_download"]["clips"] == 5)
        (folder / "with_hole.mp4").write_bytes(body)
        check("the file without that clip plays through", decodes(folder / "with_hole.mp4"))
        backend.forget_downloads()

        # --- old .ts clips ---------------------------------------------
        ts_files = []
        for number in range(3):
            path = folder / f"old_{number}.ts"
            path.write_bytes(bytes([number]) * (1000 + number))
            ts_files.append(path)
        lay_out(disk, "cam9", at("2026-10-30T02:35:49"), 3, ts_files, ending="ts")

        code, headers, body = get("/download?source=disk&camera=cam9&start=2026-10-30T02:33&minutes=9")
        check(".ts clips are put one after the other",
              code == 200 and body == b"".join(p.read_bytes() for p in ts_files)
              and headers["Content-Type"] == "video/mp2t"
              and ".ts" in headers["Content-Disposition"])

        lay_out(disk, "cam9", at("2026-10-30T02:44:49"), 1, with_sound)
        code, refused = get_json("/download?source=disk&camera=cam9&start=2026-10-30T02:33&minutes=12")
        check(".ts and .mp4 clips together are refused", code == 422, refused["detail"])

        # --- things that must be refused ------------------------------
        code, refused = get_json("/download?source=disk&camera=cam1&start=2026-11-20T14:00&minutes=15")
        check("nothing stored: 404", code == 404, refused["detail"])

        code, _ = get_json("/download?source=tape&camera=cam1&start=2026-11-28T14:00&minutes=15")
        check("an unknown source is refused", code == 422)

        code, _ = get_json("/download?source=disk&camera=../etc&start=2026-11-28T14:00&minutes=15")
        check("a camera name that is not one is refused", code == 422)

        backend.settings.archive_enabled = False
        code, status = get_json("/status")
        check("disk copy switched off: the status says so",
              not status["sources"]["disk"]["available"], status["sources"]["disk"]["detail"])
        backend.settings.archive_enabled = True

        backend.accounts.clear()
        code, status = get_json("/status")
        code2, refused = get_json("/clips?source=cloud&camera=cam1&day=2026-11-28")
        check("no Backblaze account: the status says so and listing answers 503",
              not status["sources"]["cloud"]["available"] and code2 == 503, refused["detail"])

        server.should_exit = True
        print("\nALL OK")

    finally:
        shutil.rmtree(folder, ignore_errors=True)


def serve(port: int) -> None:
    """A stand-in backend for trying the Recordings tab in a browser."""

    if FFMPEG is None:
        print("ffmpeg is needed to make the clips.")
        sys.exit(1)

    folder = Path(tempfile.mkdtemp(prefix="recordings_demo_"))
    backend = Backend(folder / "pi", real_clock=True)
    # The limit as it is set by default on the Pi.
    backend.settings.recordings_limit_minutes = 360

    with_sound = make_clips(folder / "made", "sound", sound=True)
    no_sound = make_clips(folder / "made", "silent", sound=False)

    today = datetime.now(LOCAL_TIME_ZONE).replace(hour=0, minute=0, second=21, microsecond=0)
    yesterday = today - timedelta(days=1)

    # Yesterday complete, today until now, with a hole in the afternoon
    # of yesterday. The cloud has the same, split over two accounts.
    until_now = int((datetime.now(LOCAL_TIME_ZONE) - today).total_seconds() // SEGMENT)

    for root in (backend.disk_root, backend.cloud_root / "first"):
        lay_out(root, "cam1", yesterday + timedelta(seconds=SEGMENT), 290, with_sound)
        lay_out(root, "cam1", yesterday + timedelta(hours=15, seconds=SEGMENT), 179, with_sound)
        lay_out(root, "cam3", yesterday + timedelta(seconds=SEGMENT), 479, no_sound)

    for root in (backend.disk_root, backend.cloud_root / "second"):
        lay_out(root, "cam1", today, until_now, with_sound)
        lay_out(root, "cam3", today, until_now, no_sound)

    (backend.cloud_root / "broken").mkdir()

    # Slow enough to see a cloud download run.
    PretendBackblaze.delay = float(os.environ.get("CLOUD_DELAY", "0.15"))

    print(f"Stand-in backend on http://127.0.0.1:{port}")
    print(f"Clips are under: {folder}")

    try:
        uvicorn.run(backend.app, host="127.0.0.1", port=port, log_level="warning")
    finally:
        shutil.rmtree(folder, ignore_errors=True)


if __name__ == "__main__":
    if "--serve" in sys.argv:
        serve(int(sys.argv[sys.argv.index("--serve") + 1]))
    else:
        run_checks()
