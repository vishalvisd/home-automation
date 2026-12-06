import json
import logging
import os
import time
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from threading import RLock

from home_automation.config.mic_settings import MODULE_ID_PATTERN
from home_automation.services.archive_service import (
    DAY_DIRECTORY_PATTERN,
    SOUND_DIRECTORY_NAME,
    copy_with_fsync,
)
from home_automation.services.mic_recorder import SEGMENT_EXTENSION
from home_automation.services.mic_settings_service import MicSettingsService
from home_automation.services.mic_store_service import (
    FRESH_FILE_SECONDS,
    LOCAL_TIME_ZONE,
    MEGABYTE,
    StoredFile,
    stored_file,
    stored_files,
)


LOGGER = logging.getLogger("home_automation")

# The days each module has on the disk, as the last batch found them.
# Kept on the RAM disk beside the sound, so the page can show them
# without waking the disk, also after a backend restart.
KNOWN_DAYS_FILE_NAME = "disk_days.json"

# Two files of one run follow each other without a pause. On the disk
# only a file's name and its last write are looked at (not the sound
# itself), which is exact to about a second.
SAME_STRETCH_SECONDS = 2.0


class MicDiskCopy:
    """
    The room microphones' sound, also on the USB disk.

    The sound is stored in RAM as before (MicRecorder, MicStoreService).
    When the disk copy of the cameras runs a batch, it calls
    copy_waiting() here, and every finished minute that is not on the
    disk yet is copied to

        mics/<module>/YYYY/MM/DD/HH/<same file name>.opus

    The disk is never woken for the sound alone: this class has no
    thread and no timer, it only works inside a batch that runs anyway.
    The file in RAM stays where it is; MicStoreService deletes it by its
    own rules.

    On the disk the sound lives as long as the video: the disk copy
    deletes the oldest day of the cameras and of the microphones
    together (ArchiveService._free_space).
    """

    def __init__(
        self,
        settings_service: MicSettingsService,
        directory: Path,
        files_in_use: Callable[[], set[Path]],
        disk_in_use: Callable[[], bool],
    ) -> None:
        self._settings_service = settings_service
        self._directory = directory
        self._files_in_use = files_in_use
        # Whether the disk copy of the cameras is switched on at all.
        self._disk_in_use = disk_in_use

        self._lock = RLock()
        # Files known to be on the disk: path in RAM -> size copied.
        # Lost at a backend restart; the next batch then finds them on
        # the disk and does not copy them again.
        self._copied: dict[Path, int] = {}
        self._known_days: dict | None = None

        # Counted since the backend started, for the page.
        self._copied_files = 0
        self._copied_bytes = 0
        self._failed_files = 0
        self._last_copied_at: str | None = None
        self._last_error: str | None = None

    # ------------------------------------------------------------------
    # Asked by the store and the page
    # ------------------------------------------------------------------

    def switched_on(self) -> bool:
        """Whether sound is copied to the disk at the next batch."""

        try:
            return bool(
                self._settings_service.get().disk_copy_enabled
                and self._disk_in_use()
            )
        except Exception:
            return False

    def waiting(self, files: list[StoredFile]) -> set[Path]:
        """Of these files in RAM, the ones that still have to reach the disk."""

        if not self.switched_on():
            return set()

        with self._lock:
            return {
                stored.path
                for stored in files
                if self._copied.get(stored.path) != stored.size
            }

    def known_days(self) -> dict:
        """
        The days each module has on the disk, as the last batch found
        them. Never wakes the disk; empty until a first batch has run
        since the Pi started.
        """

        with self._lock:
            if self._known_days is None:
                self._known_days = self._load_known_days()

            return {
                "read_at": self._known_days.get("read_at"),
                "modules": {
                    module_id: list(days)
                    for module_id, days in self._known_days["modules"].items()
                },
            }

    def status(self) -> dict:
        switched_on = self.switched_on()
        waiting_files = 0
        waiting_bytes = 0

        if switched_on:
            in_use = self._files_in_use()
            files = stored_files(self._directory)
            waiting = self.waiting(files)

            for stored in files:
                if stored.path in waiting and stored.path not in in_use:
                    waiting_files += 1
                    waiting_bytes += stored.size

        known = self.known_days()

        with self._lock:
            return {
                "enabled": self._settings_service.get().disk_copy_enabled,
                # False when the disk copy of the cameras is off: then
                # no batch runs and nothing is copied.
                "running": switched_on,
                "waiting_files": waiting_files,
                "waiting_mb": round(waiting_bytes / MEGABYTE, 1),
                "copied_files": self._copied_files,
                "copied_mb": round(self._copied_bytes / MEGABYTE, 1),
                "failed_files": self._failed_files,
                "last_copied_at": self._last_copied_at,
                "last_error": self._last_error,
                # Per module, the days the last batch found on the disk.
                "days_read_at": known["read_at"],
                "days": known["modules"],
            }

    # ------------------------------------------------------------------
    # Called by the disk copy of the cameras, inside its batch
    # ------------------------------------------------------------------

    def copy_waiting(
        self,
        archive_root: Path,
        final: bool = False,
    ) -> tuple[int, int]:
        """
        Copy every finished file that is not on the disk yet. Returns
        how many files and bytes were copied.

        "final" is the batch of a planned shutdown: the recorders have
        stopped, so a file written a moment ago is finished too.
        """

        if not self._settings_service.get().disk_copy_enabled:
            return 0, 0

        in_use = self._files_in_use()
        now = time.time()
        files = stored_files(self._directory)
        copied = 0
        copied_bytes = 0
        failed = 0
        last_error: str | None = None

        with self._lock:
            known = dict(self._copied)

        for stored in files:
            if stored.path in in_use or stored.size == 0:
                continue

            if not final and now - stored.modified < FRESH_FILE_SECONDS:
                continue

            if known.get(stored.path) == stored.size:
                continue

            destination = self.disk_path(archive_root, stored)

            try:
                if not self._same_on_disk(destination, stored.size):
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    copy_with_fsync(stored.path, destination)

                    if destination.stat().st_size != stored.size:
                        raise OSError("size mismatch after copy")

                    # Keep the time of the last write: it is the end of
                    # the sound in the file.
                    os.utime(destination, (stored.modified, stored.modified))

                    copied += 1
                    copied_bytes += stored.size

                with self._lock:
                    self._copied[stored.path] = stored.size

            except FileNotFoundError:
                # Deleted in RAM while the batch ran (the size or the
                # give-way rule). Nothing to copy any more.
                continue
            except OSError as error:
                failed += 1
                last_error = f"{stored.path.name}: {error}"
                LOGGER.error(
                    "Sound not copied to the disk: %s: %s",
                    stored.path.name,
                    error,
                )

        present = {stored.path for stored in files}

        with self._lock:
            for path in list(self._copied):
                if path not in present:
                    del self._copied[path]

            self._copied_files += copied
            self._copied_bytes += copied_bytes
            self._failed_files += failed
            self._last_error = last_error

            if copied:
                self._last_copied_at = datetime.now(
                    LOCAL_TIME_ZONE
                ).isoformat(timespec="seconds")

        return copied, copied_bytes

    def note_days(self, archive_root: Path) -> None:
        """Remember which days each module has on the disk."""

        modules: dict[str, list[str]] = {}

        for module_directory in self._module_directories(archive_root):
            days = []

            for day_directory in module_directory.glob("*/*/*"):
                relative = "/".join(day_directory.parts[-3:])

                if (
                    day_directory.is_dir()
                    and DAY_DIRECTORY_PATTERN.match(relative)
                ):
                    days.append(relative.replace("/", "-"))

            if days:
                modules[module_directory.name] = sorted(days)

        known = {
            "read_at": datetime.now(LOCAL_TIME_ZONE).isoformat(
                timespec="seconds"
            ),
            "modules": modules,
        }

        with self._lock:
            self._known_days = known

        # RAM only. If it cannot be written the list is simply empty
        # after a backend restart, until the next batch.
        try:
            target = self._directory / KNOWN_DAYS_FILE_NAME
            target.parent.mkdir(parents=True, exist_ok=True)
            temporary = target.with_suffix(".tmp")
            temporary.write_text(json.dumps(known), encoding="utf-8")
            temporary.replace(target)
        except OSError as error:
            LOGGER.warning(
                "Could not note the days of sound on the disk: %s", error
            )

    # ------------------------------------------------------------------
    # Reading the disk (the caller has woken it)
    # ------------------------------------------------------------------

    def files_between(
        self,
        archive_root: Path,
        module_id: str,
        start: float,
        end: float,
    ) -> list[StoredFile]:
        """
        A module's files on the disk that may hold sound between two
        moments, oldest first, with one neighbour on each side (the
        exact start of a file is worked out from its neighbours).
        """

        # A file lies in the hour folder of its start, and holds a
        # minute at most.
        first_hour = datetime.fromtimestamp(start - 120, LOCAL_TIME_ZONE)
        first_hour = first_hour.replace(minute=0, second=0, microsecond=0)
        last_moment = datetime.fromtimestamp(end + 120, LOCAL_TIME_ZONE)

        files: list[StoredFile] = []
        hour = first_hour

        while hour <= last_moment:
            files.extend(self._hour_files(archive_root, module_id, hour))
            hour += timedelta(hours=1)

        files.sort(key=lambda stored: stored.started)

        inside = [
            index
            for index, stored in enumerate(files)
            if stored.started < end + 1 and stored.modified > start - 1
        ]

        if not inside:
            return []

        return files[max(0, inside[0] - 1):inside[-1] + 2]

    def day_on_disk(
        self,
        archive_root: Path,
        module_id: str,
        day: str,
    ) -> dict:
        """
        What the disk holds of one module for one day (YYYY-MM-DD):
        the unbroken stretches, from the files' names and last writes.
        """

        midnight = datetime.strptime(day, "%Y-%m-%d").replace(
            tzinfo=LOCAL_TIME_ZONE
        )
        files: list[StoredFile] = []

        for hour_number in range(24):
            files.extend(
                self._hour_files(
                    archive_root,
                    module_id,
                    midnight + timedelta(hours=hour_number),
                )
            )

        files.sort(key=lambda stored: stored.started)
        stretches: list[dict] = []

        for stored in files:
            ended = max(stored.modified, stored.started)

            if (
                stretches
                and stored.started - stretches[-1]["end"]
                <= SAME_STRETCH_SECONDS
            ):
                stretches[-1]["end"] = max(stretches[-1]["end"], ended)
            else:
                stretches.append({"start": stored.started, "end": ended})

        return {
            "day": day,
            "files": len(files),
            "mb": round(sum(stored.size for stored in files) / MEGABYTE, 1),
            "stretches": [
                {
                    "start": round(stretch["start"], 1),
                    "end": round(stretch["end"], 1),
                }
                for stretch in stretches
            ],
        }

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    @staticmethod
    def disk_path(archive_root: Path, stored: StoredFile) -> Path:
        """Where a file from RAM lies on the disk."""

        began = datetime.fromtimestamp(stored.started, LOCAL_TIME_ZONE)

        return (
            archive_root
            / SOUND_DIRECTORY_NAME
            / stored.module_id
            / f"{began:%Y/%m/%d/%H}"
            / stored.path.name
        )

    @staticmethod
    def _same_on_disk(destination: Path, size: int) -> bool:
        try:
            return destination.stat().st_size == size
        except OSError:
            return False

    @staticmethod
    def _module_directories(archive_root: Path) -> list[Path]:
        try:
            return sorted(
                entry
                for entry in (archive_root / SOUND_DIRECTORY_NAME).iterdir()
                if entry.is_dir()
                and MODULE_ID_PATTERN.fullmatch(entry.name) is not None
            )
        except OSError:
            return []

    @staticmethod
    def _hour_files(
        archive_root: Path,
        module_id: str,
        hour: datetime,
    ) -> list[StoredFile]:
        if MODULE_ID_PATTERN.fullmatch(module_id) is None:
            return []

        directory = (
            archive_root
            / SOUND_DIRECTORY_NAME
            / module_id
            / f"{hour:%Y/%m/%d/%H}"
        )
        found = []

        for path in directory.glob(f"*{SEGMENT_EXTENSION}"):
            stored = stored_file(path, module_id)

            if stored is not None and stored.size > 0:
                found.append(stored)

        return found

    def _load_known_days(self) -> dict:
        try:
            stored = json.loads(
                (self._directory / KNOWN_DAYS_FILE_NAME).read_text(
                    encoding="utf-8"
                )
            )

            return {
                "read_at": str(stored["read_at"]),
                "modules": {
                    str(module_id): [str(day) for day in days]
                    for module_id, days in stored["modules"].items()
                },
            }
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return {"read_at": None, "modules": {}}
