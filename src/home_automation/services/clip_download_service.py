"""
Downloads for the Recordings tab of the page: the clips of one camera
for a stretch of time, joined into one file and sent as they are read.

The clips come from the disk copy (the USB disk) or from the cloud copy
(Backblaze). The join merges the clips' indexes and converts nothing
(clip_join.py), so a download costs the Pi reading and sending, no
more.

The disk copy has no limit: any stretch up to a full day in one file,
and any number of downloads side by side (owner, 6 Dec 2026). The
downloads of the cloud copy together may ask for a limited number of
minutes of video in a limited time (recordings_limit_minutes within
recordings_limit_window_minutes). What has been downloaded is
remembered in memory only, so a backend restart starts the count again.

A download longer than recordings_password_over_minutes, from either
copy, asks for the admin password. A browser fetches the file by
itself and cannot send the password with it, so the page first asks
for a ticket (an address behind the admin password) and hands the
ticket in with the download: good once, for that stretch only, for a
minute.
"""

import logging
import secrets
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from threading import Lock
from time import monotonic

from home_automation.services.archive_service import ArchiveService
from home_automation.services.camera_settings_service import (
    CameraSettingsService,
)
from home_automation.services.clip_join import (
    ClipError,
    ClipReader,
    FileClip,
    JoinError,
    JoinPlan,
    plan_join,
    plan_plain_join,
    read_clip,
)
from home_automation.services.clip_naming import (
    LOCAL_TIME_ZONE,
    clip_closed_at,
)
from home_automation.services.cloud_clip_source import (
    CloudClipSource,
    CloudUnavailableError,
)


LOGGER = logging.getLogger("home_automation")

SOURCES = ("disk", "cloud")

MEDIA_TYPES = {
    "mp4": "video/mp4",
    "ts": "video/mp2t",
}

# The longest stretch in one file from the disk copy: a full day.
DISK_MAX_MINUTES = 24 * 60

# A ticket for a long download must be handed in within this time.
TICKET_SECONDS = 60

# Indexes of cloud clips are fetched a few at a time, so a download
# starts within seconds.
CLOUD_INDEX_WORKERS = 4


class NoClipsError(Exception):
    """Nothing is stored for that camera and time."""


class SourceUnavailableError(Exception):
    """The disk or the cloud cannot be read now."""


class DownloadLimitError(Exception):
    """The limit on downloads from the page is reached."""


@dataclass(frozen=True)
class _Found:
    key: str
    size: int
    closed_at: datetime
    # A cloud clip brings its reader; a disk clip gets one when needed.
    reader: ClipReader | None

    @property
    def ending(self) -> str:
        return self.key.rsplit(".", 1)[-1]


class ClipDownload:
    """
    The joined file, piece by piece, for the route to send.

    It is always noted as ended: when the last piece has been read,
    when close() is called, and also when the browser goes away half
    way and this object is simply dropped.
    """

    def __init__(
        self,
        plan: JoinPlan,
        file_name: str,
        media_type: str,
        on_piece: Callable[[int], None],
        on_close: Callable[[bool], None],
    ) -> None:
        self.total_bytes = plan.total_bytes
        self.file_name = file_name
        self.media_type = media_type
        self.left_out = plan.left_out

        self._pieces = plan.pieces()
        self._sent = 0
        self._on_piece = on_piece
        self._on_close = on_close
        self._closed = False

    def __iter__(self) -> "ClipDownload":
        return self

    def __next__(self) -> bytes:
        if self._closed:
            raise StopIteration

        try:
            piece = next(self._pieces)
        except StopIteration:
            self.close()
            raise
        except Exception:
            LOGGER.exception("Recordings download broke off: %s", self.file_name)
            self.close()
            raise

        self._sent += len(piece)
        self._on_piece(len(piece))
        return piece

    def close(self) -> None:
        if self._closed:
            return

        self._closed = True

        try:
            # Ends an open file or an open request to Backblaze.
            self._pieces.close()
        except Exception:
            pass

        self._on_close(self._sent == self.total_bytes)

    def __del__(self) -> None:
        self.close()


class ClipDownloadService:
    def __init__(
        self,
        settings_service: CameraSettingsService,
        archive_service: ArchiveService,
        cloud_source: CloudClipSource,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        self._settings_service = settings_service
        self._archive = archive_service
        self._cloud = cloud_source
        self._clock = clock

        self._lock = Lock()

        # Per source: (when it started, minutes of video asked for) of
        # the downloads that still count towards that source's limit.
        # Only the cloud copy has a limit; the disk copy's are noted
        # too and never looked at.
        self._started: dict[str, list[tuple[float, float]]] = {
            source: [] for source in SOURCES
        }
        # The downloads being sent now, by a number of their own.
        self._running: dict[int, dict] = {}
        self._next_number = 1
        self._last: dict | None = None

        # Tickets for long downloads that have not been handed in yet:
        # ticket -> (good until, source, camera, start, minutes).
        self._tickets: dict[str, tuple[float, str, str, datetime, int]] = {}

    # ------------------------------------------------------------------
    # What the page shows
    # ------------------------------------------------------------------

    def status(self) -> dict:
        settings = self._settings_service.get()

        if not settings.archive_enabled:
            disk = {"available": False, "detail": "The disk copy is switched off."}
        elif not Path(settings.archive_disk_device).exists():
            disk = {"available": False, "detail": "The USB disk is not plugged in."}
        else:
            disk = {"available": True, "detail": ""}

        accounts = self._cloud.account_count()

        if accounts:
            cloud = {"available": True, "detail": ""}
        else:
            cloud = {
                "available": False,
                "detail": "No Backblaze account is entered on the Pi.",
            }

        with self._lock:
            running = [dict(download) for download in self._running.values()]
            last = dict(self._last) if self._last else None

        try:
            disk_days = self._archive.known_days()
        except Exception:
            disk_days = {"read_at": None, "cameras": {}}

        return {
            "timezone": str(LOCAL_TIME_ZONE),
            "now": datetime.now(LOCAL_TIME_ZONE).isoformat(timespec="seconds"),
            "segment_seconds": settings.segment_seconds,
            "cameras": [
                {"key": camera.key, "name": camera.name}
                for camera in settings.cameras
            ],
            "sources": {"disk": disk, "cloud": cloud},
            "limits": {source: self._limit(source) for source in SOURCES},
            "password_over_minutes": settings.recordings_password_over_minutes,
            # The days each camera has on the disk, as the last batch
            # found them; asking for it does not wake the disk.
            "disk_days": disk_days,
            "downloads": running,
            "last_download": last,
        }

    def day_clips(self, source: str, camera: str, day: str) -> list[dict]:
        """Every clip of one camera whose name carries this day."""

        segment = timedelta(seconds=self._settings_service.get().segment_seconds)
        year, month, day_number = day.split("-")

        if source == "disk":
            entries = self._disk_entries(camera, [day])
        else:
            entries = self._cloud_entries(
                camera, [f"{camera}/{year}/{month}/{day_number}/"]
            )

        return [
            {
                "key": found.key,
                "size": found.size,
                "start": (found.closed_at - segment).isoformat(),
                "end": found.closed_at.isoformat(),
            }
            for found in entries
        ]

    def check(self, source: str, camera: str, start: datetime, minutes: int) -> dict:
        """What a download of this stretch would hold, and whether the
        limit allows it now. Starts nothing."""

        settings = self._settings_service.get()
        segment = timedelta(seconds=settings.segment_seconds)
        found = self._find(source, camera, start, minutes)

        result = {
            "source": source,
            "camera": camera,
            "start": start.isoformat(),
            "minutes": minutes,
            "clips": len(found),
            "bytes": sum(clip.size for clip in found),
            "first_start": None,
            "last_end": None,
            "missing_seconds": 0,
            "file_name": None,
            "allowed": True,
            "reason": None,
            "wait_seconds": 0,
            "limit": self._limit(source),
            "needs_password": self.needs_password(minutes),
        }

        if found:
            first_start = found[0].closed_at - segment
            covered = (found[-1].closed_at - first_start).total_seconds()

            result["first_start"] = first_start.isoformat()
            result["last_end"] = found[-1].closed_at.isoformat()
            # From the clip names alone, so only about right.
            result["missing_seconds"] = max(
                0, round(covered - len(found) * settings.segment_seconds)
            )
            result["file_name"] = self._file_name(
                source, camera, start, minutes, found[0].ending
            )

            if len({clip.ending for clip in found}) > 1:
                result["allowed"] = False
                result["reason"] = (
                    "This time holds both .ts and .mp4 clips. Pick a time "
                    "on one side of the camera change."
                )
        else:
            result["allowed"] = False
            result["reason"] = "Nothing is stored for that camera and time."

        if result["allowed"]:
            refusal = self._refusal(source, minutes)

            if refusal is not None:
                result["allowed"] = False
                result["reason"], result["wait_seconds"] = refusal

        return result

    # ------------------------------------------------------------------
    # The admin password for long downloads
    # ------------------------------------------------------------------

    def needs_password(self, minutes: int) -> bool:
        return minutes > self._settings_service.get().recordings_password_over_minutes

    def issue_ticket(
        self,
        source: str,
        camera: str,
        start: datetime,
        minutes: int,
    ) -> str:
        """A ticket for one download of exactly this stretch. The
        address that gives it out is behind the admin password."""

        ticket = secrets.token_urlsafe(24)
        now = monotonic()

        with self._lock:
            self._tickets = {
                key: value
                for key, value in self._tickets.items()
                if value[0] > now
            }
            self._tickets[ticket] = (
                now + TICKET_SECONDS, source, camera, start, minutes
            )

        return ticket

    def redeem_ticket(
        self,
        ticket: str | None,
        source: str,
        camera: str,
        start: datetime,
        minutes: int,
    ) -> bool:
        """True once, for the stretch the ticket was given for."""

        if not ticket:
            return False

        with self._lock:
            held = self._tickets.pop(ticket, None)

        return (
            held is not None
            and held[0] > monotonic()
            and held[1:] == (source, camera, start, minutes)
        )

    # ------------------------------------------------------------------
    # The download
    # ------------------------------------------------------------------

    def download(
        self,
        source: str,
        camera: str,
        start: datetime,
        minutes: int,
    ) -> ClipDownload:
        """
        Start a download and return the file, piece by piece. Raises
        before the first piece if it cannot start, so the page can be
        told properly.
        """

        refusal = self._refusal(source, minutes)

        if refusal is not None:
            raise DownloadLimitError(refusal[0])

        found = self._find(source, camera, start, minutes)

        if not found:
            raise NoClipsError("Nothing is stored for that camera and time.")

        plan = self._plan(source, found)
        file_name = self._file_name(
            source, camera, start, minutes, found[0].ending
        )

        with self._lock:
            number = self._next_number
            self._next_number += 1

            self._started[source].append((self._clock(), float(minutes)))
            self._running[number] = {
                "number": number,
                "source": source,
                "camera": camera,
                "start": start.isoformat(),
                "minutes": minutes,
                "file_name": file_name,
                "clips": len(plan.parts),
                "left_out": len(plan.left_out),
                "total_bytes": plan.total_bytes,
                "sent_bytes": 0,
                "started_at": datetime.now(LOCAL_TIME_ZONE).isoformat(
                    timespec="seconds"
                ),
            }

        for name, reason in plan.left_out:
            LOGGER.warning("Recordings download leaves out %s: %s", name, reason)

        LOGGER.info(
            "Recordings download started: %s, %s clip(s), %.0f MB",
            file_name,
            len(plan.parts),
            plan.total_bytes / 1e6,
        )

        return ClipDownload(
            plan,
            file_name,
            MEDIA_TYPES[found[0].ending],
            on_piece=lambda count: self._sent(number, source, count),
            on_close=lambda complete: self._ended(number, complete),
        )

    def _sent(self, number: int, source: str, count: int) -> None:
        if source == "disk":
            # The disk must not be parked under a download.
            self._archive.stay_awake()

        with self._lock:
            running = self._running.get(number)

            if running is not None:
                running["sent_bytes"] += count

    def _ended(self, number: int, complete: bool) -> None:
        with self._lock:
            running = self._running.pop(number, None)

            if running is None:
                return

            self._last = {
                **running,
                "complete": complete,
                "ended_at": datetime.now(LOCAL_TIME_ZONE).isoformat(
                    timespec="seconds"
                ),
            }

        LOGGER.info(
            "Recordings download %s: %s",
            "finished" if complete else "broke off",
            running["file_name"],
        )

    def _plan(self, source: str, found: list[_Found]) -> JoinPlan:
        endings = {clip.ending for clip in found}

        if len(endings) > 1:
            raise JoinError(
                "This time holds both .ts and .mp4 clips. Pick a time on "
                "one side of the camera change."
            )

        try:
            if source == "disk":
                readers = [
                    FileClip(self._archive.clip_path(clip.key)) for clip in found
                ]
            else:
                readers = [clip.reader for clip in found]

            if endings == {"ts"}:
                return plan_plain_join(readers)

            def index_of(reader: ClipReader):
                try:
                    return read_clip(reader), None
                except ClipError as error:
                    return None, (reader.name, str(error))

            workers = CLOUD_INDEX_WORKERS if source == "cloud" else 1

            with ThreadPoolExecutor(max_workers=workers) as pool:
                results = list(pool.map(index_of, readers))

        except JoinError:
            raise
        except Exception as error:
            raise SourceUnavailableError(self._cannot_read(source, error)) from error

        return plan_join(
            [clip for clip, _problem in results if clip is not None],
            [problem for _clip, problem in results if problem is not None],
        )

    # ------------------------------------------------------------------
    # Finding the clips
    # ------------------------------------------------------------------

    def _find(
        self,
        source: str,
        camera: str,
        start: datetime,
        minutes: int,
    ) -> list[_Found]:
        """
        The clips that overlap the stretch, oldest first. A clip's name
        carries the moment it was finished, so the clip covers the
        segment_seconds before that.
        """

        segment = timedelta(seconds=self._settings_service.get().segment_seconds)
        end = start + timedelta(minutes=minutes)
        last = end + segment

        if source == "disk":
            days = []
            day = start.date()

            while day <= last.date():
                days.append(day.isoformat())
                day += timedelta(days=1)

            entries = self._disk_entries(camera, days)
        else:
            prefixes = []
            hour = start.replace(minute=0, second=0, microsecond=0)

            while hour <= last:
                prefixes.append(f"{camera}/{hour:%Y/%m/%d/%H}/")
                hour += timedelta(hours=1)

            entries = self._cloud_entries(camera, prefixes)

        return [
            found
            for found in entries
            if found.closed_at > start and found.closed_at - segment < end
        ]

    def _disk_entries(self, camera: str, days: list[str]) -> list[_Found]:
        try:
            listed = [
                clip for day in days for clip in self._archive.list_clips(camera, day)
            ]
        except Exception as error:
            raise SourceUnavailableError(self._cannot_read("disk", error)) from error

        return self._entries(
            camera, [(clip["key"], clip["size"], None) for clip in listed]
        )

    def _cloud_entries(self, camera: str, prefixes: list[str]) -> list[_Found]:
        try:
            listed = self._cloud.list(prefixes)
        except CloudUnavailableError as error:
            raise SourceUnavailableError(str(error)) from error
        except Exception as error:
            raise SourceUnavailableError(self._cannot_read("cloud", error)) from error

        return self._entries(
            camera, [(clip.key, clip.size, clip) for clip in listed]
        )

    @staticmethod
    def _entries(camera: str, listed: list[tuple]) -> list[_Found]:
        found = []

        for key, size, reader in listed:
            closed_at = clip_closed_at(key)

            if closed_at is not None and key.startswith(camera + "/"):
                found.append(_Found(key, size, closed_at, reader))

        found.sort(key=lambda clip: clip.closed_at)
        return found

    @staticmethod
    def _cannot_read(source: str, error: Exception) -> str:
        if source == "disk":
            return f"The disk copy cannot be read now: {error}"

        return f"Backblaze did not answer: {error}"

    @staticmethod
    def _file_name(
        source: str,
        camera: str,
        start: datetime,
        minutes: int,
        ending: str,
    ) -> str:
        # The cloud copy is the small one; its file says so.
        mark = "_cloud" if source == "cloud" else ""
        return f"{camera}_{start:%Y-%m-%d_%H-%M-%S}_{minutes}min{mark}.{ending}"

    # ------------------------------------------------------------------
    # The limit
    # ------------------------------------------------------------------

    def _counted(self, source: str) -> tuple[list[tuple[float, float]], float, float]:
        """The downloads of this source that still count, the limit in
        minutes of video, and the time it holds for in seconds."""

        settings = self._settings_service.get()
        window = settings.recordings_limit_window_minutes * 60
        now = self._clock()

        with self._lock:
            self._started[source] = [
                (at, minutes)
                for at, minutes in self._started[source]
                if now - at < window
            ]
            return (
                list(self._started[source]),
                float(settings.recordings_limit_minutes),
                window,
            )

    def _limit(self, source: str) -> dict:
        if source == "disk":
            # No limit, by the owner's choice (6 Dec 2026); one file
            # holds a full day at most.
            return {"unlimited": True, "max_minutes": DISK_MAX_MINUTES}

        started, allowed, window = self._counted(source)
        used = sum(minutes for _at, minutes in started)
        now = self._clock()

        return {
            "unlimited": False,
            "max_minutes": allowed,
            "minutes": allowed,
            "window_minutes": window / 60,
            "used_minutes": used,
            "left_minutes": max(0.0, allowed - used),
            # When the oldest counted download stops counting.
            "next_free_seconds": (
                max(0, round(started[0][0] + window - now)) if started else 0
            ),
        }

    def _refusal(self, source: str, minutes: int) -> tuple[str, int] | None:
        """Why a download of this length from this source may not start
        now, and how long to wait; None if it may."""

        if source == "disk":
            if minutes > DISK_MAX_MINUTES:
                return ("One file holds a full day at most.", 0)

            return None

        started, allowed, window = self._counted(source)

        if minutes > allowed:
            return (
                f"A download from the cloud copy is at most {allowed:g} "
                "minutes of video. Take longer stretches from the disk "
                "copy.",
                0,
            )

        left = allowed - sum(used for _at, used in started)

        if minutes <= left:
            return None

        # Wait until enough of the earlier downloads stop counting.
        now = self._clock()
        wait = 0

        for at, used in started:
            left += used
            wait = max(0, round(at + window - now))

            if minutes <= left:
                break

        wait_minutes = max(1, -(-wait // 60))

        return (
            f"The limit for the cloud copy is {allowed:g} minutes of video in "
            f"{window / 60:g} minutes, and "
            f"{max(0.0, allowed - sum(u for _a, u in started)):g} are left. "
            f"Try again in about {wait_minutes} minute(s), or ask for a "
            "shorter time.",
            wait,
        )
