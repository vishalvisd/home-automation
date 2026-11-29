"""
Watches the home's public internet address, so the owner can see how
often the provider changes it.

Once an hour (the owner can set anything from 10 seconds to 6 hours in
the Public IP tab) the Pi asks a small service on the internet "what is
my address?" (IPv4). If the answer differs from the last one noted, a new
entry is written with the time it was noticed, and the IPv6 address of
that moment is asked for and noted beside it. If it is the same,
nothing happens. IPv6 is not watched by itself.

The router cannot be asked instead: the provider seems to share one
address between customers, so the router knows only an inner one.

The list (the present address and the 20 before it) is a small file on
the RAM disk. Nothing is written to the system drive. It survives a
backend restart and is lost when the Pi restarts or loses power, which
the owner accepts.

A change is noticed up to one such wait late, and one that comes and
goes within it is missed.

This part must never stop the backend: every failure is noted and the
next check comes after the usual wait.
"""

import ipaddress
import json
import logging
import urllib.request
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from threading import Event, Lock, Thread
from time import monotonic

from home_automation.services.clip_naming import LOCAL_TIME_ZONE


LOGGER = logging.getLogger("home_automation")

# Small public services that answer with the caller's address as plain
# text. The first that gives a proper address is used. These names are
# fixed here on purpose; each answers on one kind of address only.
IPV4_SERVICES = (
    "https://api.ipify.org",
    "https://ipv4.icanhazip.com",
)
IPV6_SERVICES = (
    "https://api6.ipify.org",
    "https://ipv6.icanhazip.com",
)

# How often to look: one hour unless the owner sets another time in
# the tab, between these two.
CHECK_SECONDS = 60 * 60
MIN_CHECK_SECONDS = 10
MAX_CHECK_SECONDS = 6 * 60 * 60
REQUEST_TIMEOUT_SECONDS = 10

# The present address and the 20 before it.
KEEP_ENTRIES = 21

# "Check now" in the page is answered from the last check when that
# was less than this long ago, so the button cannot be used to make
# the Pi call out without end.
CHECK_NOW_GAP_SECONDS = 60


def ask(url: str) -> str:
    """What a service answers, as text."""

    request = urllib.request.Request(
        url,
        headers={"User-Agent": "curl/8"},
    )

    with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
        return response.read(200).decode("ascii", errors="replace").strip()


class PublicIpService:
    def __init__(
        self,
        state_file: Path,
        ask: Callable[[str], str] = ask,
        check_seconds: float = CHECK_SECONDS,
        clock: Callable[[], float] = monotonic,
        settings_file: Path | None = None,
    ) -> None:
        self._state_file = state_file
        self._settings_file = settings_file
        self._ask = ask
        self._clock = clock

        # The time set in the tab, if one was saved; else the default.
        self._check_seconds = self._load_check_seconds(check_seconds)

        self._lock = Lock()
        self._check_lock = Lock()
        self._stop = Event()
        self._wake = Event()
        self._thread: Thread | None = None

        self._entries: list[dict] = self._load()
        self._last_checked_at: str | None = None
        self._last_check_clock: float | None = None
        self._last_error: str | None = None

    # ------------------------------------------------------------------

    def start(self) -> None:
        self._thread = Thread(
            target=self._loop,
            name="public-ip",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def _loop(self) -> None:
        # The first check comes at once, then one after every wait.
        while not self._stop.is_set():
            try:
                self.check()
            except Exception:
                LOGGER.exception("Public address check failed")

            # Wait from the last check, whoever made it. A new time set
            # in the tab wakes this and counts from the same moment.
            while not self._stop.is_set():
                with self._lock:
                    since = self._clock() - (self._last_check_clock or self._clock())
                    remaining = self._check_seconds - since

                if remaining <= 0:
                    break

                self._wake.wait(timeout=remaining)
                self._wake.clear()

    def set_check_seconds(self, seconds: int) -> dict:
        """How often to look, from the tab. Used at once and kept."""

        if not MIN_CHECK_SECONDS <= seconds <= MAX_CHECK_SECONDS:
            raise ValueError(
                f"Between {MIN_CHECK_SECONDS} seconds and "
                f"{MAX_CHECK_SECONDS // 3600} hours."
            )

        with self._lock:
            self._check_seconds = seconds

        if self._settings_file is not None:
            try:
                self._settings_file.parent.mkdir(parents=True, exist_ok=True)
                temporary = self._settings_file.with_suffix(".tmp")
                temporary.write_text(
                    json.dumps({"check_seconds": seconds}, indent=2) + "\n",
                    encoding="utf-8",
                )
                temporary.replace(self._settings_file)
            except OSError as error:
                LOGGER.warning(
                    "Public address setting could not be written: %s", error
                )

        LOGGER.info("Public address is now looked for every %s seconds", seconds)
        self._wake.set()

        return self.status()

    def _load_check_seconds(self, default: float) -> float:
        if self._settings_file is None:
            return default

        try:
            raw = json.loads(self._settings_file.read_text(encoding="utf-8"))
            seconds = int(raw["check_seconds"])

            if MIN_CHECK_SECONDS <= seconds <= MAX_CHECK_SECONDS:
                return seconds

        except FileNotFoundError:
            pass
        except Exception as error:
            LOGGER.warning(
                "Public address setting unreadable; using the default: %s", error
            )

        return default

    # ------------------------------------------------------------------

    def status(self) -> dict:
        with self._lock:
            entries = [dict(entry) for entry in self._entries]

            return {
                "current": entries[0] if entries else None,
                "past": entries[1:],
                "last_checked_at": self._last_checked_at,
                "last_error": self._last_error,
                "check_seconds": self._check_seconds,
                "check_seconds_min": MIN_CHECK_SECONDS,
                "check_seconds_max": MAX_CHECK_SECONDS,
                "kept": KEEP_ENTRIES - 1,
            }

    def check_now(self) -> dict:
        """For the button in the page. A check made a moment ago is not
        made again."""

        with self._lock:
            recent = (
                self._last_check_clock is not None
                and self._clock() - self._last_check_clock < CHECK_NOW_GAP_SECONDS
            )

        if not recent:
            self.check()

        return self.status()

    def check(self) -> None:
        """Ask for the address and note it if it changed."""

        with self._check_lock:
            ipv4, problem = self._address(IPV4_SERVICES, 4)
            now = datetime.now(LOCAL_TIME_ZONE).isoformat(timespec="seconds")

            with self._lock:
                self._last_checked_at = now
                self._last_check_clock = self._clock()
                self._last_error = problem
                known = self._entries[0]["ipv4"] if self._entries else None

            if ipv4 is None:
                LOGGER.warning("Public address could not be found: %s", problem)
                return

            if ipv4 == known:
                return

            # Only now, at a change, the IPv6 address is asked for.
            ipv6, _problem = self._address(IPV6_SERVICES, 6)

            with self._lock:
                self._entries.insert(
                    0,
                    {"ipv4": ipv4, "ipv6": ipv6, "detected_at": now},
                )
                del self._entries[KEEP_ENTRIES:]
                self._save()

            if known is None:
                LOGGER.info("Public address noted: %s", ipv4)
            else:
                LOGGER.info("Public address changed: %s -> %s", known, ipv4)

    def _address(
        self,
        services: tuple[str, ...],
        version: int,
    ) -> tuple[str | None, str | None]:
        """The address the first working service gives, or why none did."""

        problems = []

        for url in services:
            try:
                answer = self._ask(url)
                address = ipaddress.ip_address(answer)

                if address.version != version:
                    raise ValueError(f"not an IPv{version} address")

                return str(address), None

            except Exception as error:
                host = url.split("//", 1)[-1]
                problems.append(f"{host}: {str(error)[:80]}")

        return None, "; ".join(problems)

    # ------------------------------------------------------------------
    # The file on the RAM disk
    # ------------------------------------------------------------------

    def _load(self) -> list[dict]:
        try:
            raw = json.loads(self._state_file.read_text(encoding="utf-8"))
            entries = []

            for entry in raw["entries"][:KEEP_ENTRIES]:
                ipaddress.ip_address(entry["ipv4"])
                entries.append({
                    "ipv4": str(entry["ipv4"]),
                    "ipv6": entry.get("ipv6") or None,
                    "detected_at": str(entry["detected_at"]),
                })

            return entries

        except FileNotFoundError:
            return []
        except Exception as error:
            LOGGER.warning(
                "Public address list unreadable; starting afresh: %s", error
            )
            return []

    def _save(self) -> None:
        try:
            self._state_file.parent.mkdir(parents=True, exist_ok=True)
            temporary = self._state_file.with_suffix(".tmp")
            temporary.write_text(
                json.dumps({"entries": self._entries}, indent=2) + "\n",
                encoding="utf-8",
            )
            temporary.replace(self._state_file)
        except OSError as error:
            # The list stays in memory; only a restart would lose it.
            LOGGER.warning("Public address list could not be written: %s", error)
