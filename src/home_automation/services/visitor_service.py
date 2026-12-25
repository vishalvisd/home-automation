import hashlib
import json
import logging
import re
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from threading import RLock
from urllib.parse import parse_qs
from zoneinfo import ZoneInfo


LOGGER = logging.getLogger("home_automation")

LOCAL_TIME_ZONE = ZoneInfo("Asia/Kolkata")

# The name the page gives its browser, sent with every call.
DEVICE_ID_PATTERN = re.compile(r"^[a-z0-9]{8,40}$")

# The page's tabs, as the page names them in its calls.
TAB_NAMES = {
    "relays": "Relay Controls",
    "cameras": "CCTV Cameras",
    "live": "Live View",
    "recordings": "Recordings",
    "watering": "Panel Cleaning and Plant Watering",
    "mics": "Over",
    "switches": "Smart Switches",
    "automations": "Automations",
    "publicip": "Public IP",
}

# A page on screen calls the Pi every 3 seconds (the banner). A call
# this recently means: on the page now.
HERE_SECONDS = 20

# Silent this long means: has left. A page in the background of a
# browser may call only once a minute, and that is not leaving.
LEFT_AFTER_SECONDS = 150

# What is kept, in RAM only.
KEEP_DAYS = 4
MAX_EVENTS = 5000

# The list is written to the RAM disk at most this often, and only
# when something was added.
SAVE_EVERY_SECONDS = 30

# A call without the page's name (a download the browser fetches by
# itself) is taken as the device that called from the same address with
# the same browser within this time.
SAME_DEVICE_SECONDS = 600

MAX_NAME_LENGTH = 40

ARP_TABLE = Path("/proc/net/arp")


def read_mac(address: str) -> str | None:
    """
    The hardware address of a device on the home network, from the
    Pi's own table of neighbours. None when it is not there (a visitor
    from outside, or this is not the Pi).
    """

    try:
        lines = ARP_TABLE.read_text(encoding="utf-8").splitlines()[1:]
    except OSError:
        return None

    for line in lines:
        parts = line.split()

        if (
            len(parts) >= 4
            and parts[0] == address
            and parts[3] != "00:00:00:00:00:00"
        ):
            return parts[3].lower()

    return None


def describe_browser(user_agent: str) -> str:
    """A browser's own description, shortened to "Chrome on Android"."""

    if not user_agent:
        return "unknown program"

    if "Mozilla/" not in user_agent:
        # A program, not a browser: its own name is short enough.
        return "program: " + user_agent[:40]

    if "Android" in user_agent:
        system = "Android"
        model = re.search(
            r"Android [^;)]*; ([^;)]+?)(?: Build/[^;)]*)?[;)]",
            user_agent,
        )

        # Newer browsers say "K" instead of the phone's model.
        if model and model.group(1).strip() not in ("K", "wv"):
            system = f"Android ({model.group(1).strip()})"
    elif "iPhone" in user_agent:
        system = "iPhone"
    elif "iPad" in user_agent:
        system = "iPad"
    elif "Windows" in user_agent:
        system = "Windows"
    elif "Macintosh" in user_agent:
        system = "Mac"
    elif "CrOS" in user_agent:
        system = "Chromebook"
    elif "Linux" in user_agent:
        system = "Linux"
    else:
        system = "unknown system"

    if "; wv)" in user_agent:
        # An Android web view: the home's own app is one.
        browser = "app (web view)"
    elif "Edg/" in user_agent or "EdgA/" in user_agent:
        browser = "Edge"
    elif "OPR/" in user_agent:
        browser = "Opera"
    elif "SamsungBrowser/" in user_agent:
        browser = "Samsung Internet"
    elif "Firefox/" in user_agent or "FxiOS/" in user_agent:
        browser = "Firefox"
    elif "Chrome/" in user_agent or "CriOS/" in user_agent:
        browser = "Chrome"
    elif "Safari/" in user_agent:
        browser = "Safari"
    else:
        browser = "browser"

    return f"{browser} on {system}"


def _outcome(status: int) -> str:
    if status < 400:
        return "done"

    if status == 401:
        return "refused: wrong or no password"

    if status == 403:
        return "refused"

    return f"failed ({status})"


class VisitorService:
    """
    Who uses the page: which devices have it open, on which tab, and
    what they pressed.

    There is no login, so a "visitor" is a device. Every call to the
    Pi's addresses is noted here by a small piece in front of the
    backend (VisitorMiddleware): the address it came from, the
    browser's own description, and two things the page adds to each
    call: a name the page made up for its browser the first time (kept
    by that browser) and the tab that is open.

    From these it keeps, in memory:

    - a list of devices, with when each was first and last seen;
    - a history: came, changed tab, pressed a button (every call that
      changes something, with whether it was done or refused), left.

    Nothing runs by itself: no thread and no timer. "Left" is noticed
    at the next call of anybody, or when the list is looked at.

    The history lives on the RAM disk only (KEEP_DAYS days, MAX_EVENTS
    lines at most) and is lost when the Pi restarts. Only the names the
    owner gives to devices are kept in runtime/, written when he saves
    one.

    It must never fail a call to the Pi: note() swallows its own errors.
    """

    def __init__(
        self,
        state_file: Path,
        names_file: Path,
        relay_names: dict[str, str] | None = None,
        clock: Callable[[], float] = time.time,
        mac_of: Callable[[str], str | None] = read_mac,
    ) -> None:
        self._state_file = state_file
        self._names_file = names_file
        self._relay_names = relay_names or {}
        self._clock = clock
        self._mac_of = mac_of

        self._lock = RLock()
        self._devices: dict[str, dict] = {}
        self._events: list[dict] = []
        self._names: dict[str, str] = {}
        self._dirty = False
        self._last_save = 0.0
        self._last_sweep = 0.0

        self._load()

    # ------------------------------------------------------------------
    # Called for every request
    # ------------------------------------------------------------------

    def note(
        self,
        *,
        address: str,
        user_agent: str,
        device_id: str | None,
        tab: str | None,
        shown: bool | None,
        outside: bool,
        on_pi: bool,
        method: str,
        path: str,
        query: str,
        status: int,
    ) -> None:
        try:
            self._note(
                address=address,
                user_agent=user_agent,
                device_id=device_id,
                tab=tab,
                shown=shown,
                outside=outside,
                on_pi=on_pi,
                method=method,
                path=path,
                query=query,
                status=status,
            )
        except Exception:
            LOGGER.exception("Noting a visitor failed")

    def _note(
        self,
        *,
        address: str,
        user_agent: str,
        device_id: str | None,
        tab: str | None,
        shown: bool | None,
        outside: bool,
        on_pi: bool,
        method: str,
        path: str,
        query: str,
        status: int,
    ) -> None:
        now = self._clock()

        if tab not in TAB_NAMES:
            tab = None

        with self._lock:
            self._sweep(now)

            device = self._device_for(
                now, address, user_agent, device_id, outside, on_pi
            )

            # A program on the Pi itself (an automation script) does
            # not come and go; only what it does is noted.
            if not on_pi:
                if device["visit_started"] is None:
                    device["visit_started"] = now
                    device["tab"] = tab or device["tab"]

                    self._add_event(
                        now,
                        device,
                        "came",
                        (
                            f"Opened the page, on {TAB_NAMES[tab]}"
                            if tab
                            else "Started calling the Pi"
                        ),
                    )
                elif tab and tab != device["tab"]:
                    device["tab"] = tab
                    self._add_event(
                        now, device, "tab", f"Went to {TAB_NAMES[tab]}"
                    )

            if shown is not None:
                device["shown"] = shown

            device["last_seen"] = now

            action = self._describe(method, path, query, status)

            if action is not None:
                text, ok = action
                self._add_event(now, device, "action", text, ok=ok)

            self._save_if_due(now)

    # ------------------------------------------------------------------
    # For the page (behind the passphrase of the "Over" tab)
    # ------------------------------------------------------------------

    def view(self, limit: int = 200) -> dict:
        """The devices and the newest lines of the history."""

        now = self._clock()

        with self._lock:
            self._sweep(now, force=True)

            devices = [
                self._device_view(device, now)
                for device in self._devices.values()
            ]
            devices.sort(key=lambda entry: entry["last_seen"], reverse=True)

            # Newest first; lines of the same moment in the order
            # they were added.
            events = [
                event
                for _index, event in sorted(
                    enumerate(self._events),
                    key=lambda numbered: (numbered[1]["at"], numbered[0]),
                    reverse=True,
                )
            ]

            return {
                "now": self._iso(now),
                "keep_days": KEEP_DAYS,
                "max_events": MAX_EVENTS,
                "events_kept": len(events),
                "oldest_event_at": (
                    self._iso(events[-1]["at"]) if events else None
                ),
                "devices": devices,
                "events": [
                    {
                        "at": self._iso(event["at"]),
                        "device": event["device"],
                        "name": self._label(event["device"]),
                        "kind": event["kind"],
                        "text": event["text"],
                        "ok": event.get("ok"),
                        "address": event.get("address"),
                        "outside": event.get("outside", False),
                    }
                    for event in events[:max(1, limit)]
                ],
            }

    def set_name(self, key: str, name: str) -> dict:
        """
        Give a device a name, or take it away with an empty one. The
        name is also kept for the device's hardware address, so another
        browser on the same phone carries it at home.
        """

        name = " ".join(name.split())[:MAX_NAME_LENGTH]

        with self._lock:
            device = self._devices.get(key)

            if device is None:
                raise KeyError(key)

            keys = [key]

            if device.get("mac"):
                keys.append("mac:" + device["mac"])

            for one in keys:
                if name:
                    self._names[one] = name
                else:
                    self._names.pop(one, None)

            self._save_names()

            return self._device_view(device, self._clock())

    def save(self) -> None:
        """Write the list to the RAM disk now (at shutdown)."""

        with self._lock:
            self._save(self._clock())

    # ------------------------------------------------------------------
    # Devices
    # ------------------------------------------------------------------

    def _device_for(
        self,
        now: float,
        address: str,
        user_agent: str,
        device_id: str | None,
        outside: bool,
        on_pi: bool,
    ) -> dict:
        if on_pi:
            key = "pi"
        elif device_id and DEVICE_ID_PATTERN.fullmatch(device_id):
            key = "id:" + device_id
        else:
            # A call without the page's name: the device that was just
            # here from the same address with the same browser, if any.
            for device in self._devices.values():
                if (
                    device["key"].startswith("id:")
                    and device["address"] == address
                    and device["user_agent"] == user_agent
                    and now - device["last_seen"] <= SAME_DEVICE_SECONDS
                ):
                    return device

            digest = hashlib.sha256(
                f"{address}|{user_agent}".encode("utf-8")
            ).hexdigest()[:12]
            key = "anon:" + digest

        device = self._devices.get(key)

        if device is None:
            device = {
                "key": key,
                "first_seen": now,
                "last_seen": now,
                "visit_started": None,
                "address": address,
                "outside": outside,
                "on_pi": on_pi,
                "user_agent": user_agent[:300],
                "mac": None,
                "tab": None,
                "shown": None,
            }
            self._devices[key] = device
            self._dirty = True
            self._find_mac(device)

        elif device["address"] != address or device["outside"] != outside:
            device["address"] = address
            device["outside"] = outside
            self._find_mac(device)

        if user_agent and device["user_agent"] != user_agent[:300]:
            device["user_agent"] = user_agent[:300]

        return device

    def _find_mac(self, device: dict) -> None:
        """Only at home: a visitor from outside has no hardware address here."""

        if device["outside"] or device["on_pi"]:
            return

        try:
            mac = self._mac_of(device["address"])
        except Exception:
            mac = None

        # Keep the last one known: away from home the device is the same.
        if mac:
            device["mac"] = mac

    def _label(self, key: str) -> str | None:
        """The owner's name for a device, by itself or by its hardware address."""

        name = self._names.get(key)

        if name:
            return name

        device = self._devices.get(key)

        if device is not None and device.get("mac"):
            return self._names.get("mac:" + device["mac"])

        return None

    def _device_view(self, device: dict, now: float) -> dict:
        silent = now - device["last_seen"]

        if device["on_pi"]:
            state = "pi"
        elif device["visit_started"] is None:
            state = "away"
        elif silent <= HERE_SECONDS:
            state = "here" if device["shown"] is not False else "background"
        else:
            # Still within the time before "left": a page in the
            # background, or one that has just been closed.
            state = "quiet"

        return {
            "key": device["key"],
            "name": self._label(device["key"]),
            "browser": (
                "the Pi itself (scripts)"
                if device["on_pi"]
                else describe_browser(device["user_agent"])
            ),
            "user_agent": device["user_agent"],
            "address": device["address"],
            "outside": device["outside"],
            "on_pi": device["on_pi"],
            "mac": device["mac"],
            "is_page": device["key"].startswith("id:"),
            "state": state,
            "tab": device["tab"],
            "tab_name": TAB_NAMES.get(device["tab"]),
            "first_seen": self._iso(device["first_seen"]),
            "last_seen": self._iso(device["last_seen"]),
            "visit_started": (
                self._iso(device["visit_started"])
                if device["visit_started"] is not None
                else None
            ),
        }

    # ------------------------------------------------------------------
    # History
    # ------------------------------------------------------------------

    def _add_event(
        self,
        at: float,
        device: dict,
        kind: str,
        text: str,
        ok: bool | None = None,
    ) -> None:
        self._events.append(
            {
                "at": at,
                "device": device["key"],
                "kind": kind,
                "text": text,
                "ok": ok,
                "address": device["address"],
                "outside": device["outside"],
            }
        )
        self._dirty = True

        if len(self._events) > MAX_EVENTS:
            del self._events[:len(self._events) - MAX_EVENTS]

    def _sweep(self, now: float, force: bool = False) -> None:
        """Notice who has left, and drop what is too old."""

        if not force and now - self._last_sweep < 5:
            return

        self._last_sweep = now

        for device in self._devices.values():
            if (
                device["visit_started"] is not None
                and now - device["last_seen"] > LEFT_AFTER_SECONDS
            ):
                stayed = device["last_seen"] - device["visit_started"]
                device["visit_started"] = None

                self._add_event(
                    device["last_seen"],
                    device,
                    "left",
                    f"Left, after {self._span(stayed)}",
                )

        cutoff = now - KEEP_DAYS * 86400

        if self._events and self._events[0]["at"] < cutoff:
            self._events = [
                event for event in self._events if event["at"] >= cutoff
            ]
            self._dirty = True

        for key in [
            key
            for key, device in self._devices.items()
            if device["last_seen"] < cutoff
        ]:
            del self._devices[key]
            self._dirty = True

    def _describe(
        self,
        method: str,
        path: str,
        query: str,
        status: int,
    ) -> tuple[str, bool] | None:
        """
        A call as a line of the history, or None for one that is not
        worth a line (looking at a status). Every call that changes
        something gets one, known or not.
        """

        method = method.upper()
        text = self._known_action(method, path, query, status)

        if text is None:
            if method not in ("POST", "PUT", "DELETE", "PATCH"):
                return None

            if not path.startswith("/api/"):
                return None

            text = f"{method} {path}"

        if text == "":
            return None

        return f"{text}: {_outcome(status)}", status < 400

    def _known_action(
        self,
        method: str,
        path: str,
        query: str,
        status: int,
    ) -> str | None:
        """The words for a call; "" for one that is deliberately left out."""

        fixed = {
            ("POST", "/api/relays/router_power/restart"): "Restart router",
            ("POST", "/api/watering/start"): "Started a watering or cleaning run",
            ("POST", "/api/watering/stop"): "Stopped the watering or cleaning run",
            ("PUT", "/api/watering/settings"): "Saved the watering settings",
            ("PUT", "/api/cameras/settings"): "Saved the CCTV settings",
            ("POST", "/api/cameras/archive/flush"): "Run a batch now (disk copy)",
            ("PUT", "/api/cameras/backblaze/accounts"): "Saved the Backblaze accounts",
            ("POST", "/api/cameras/backblaze/accounts/test"): "Tested a Backblaze account",
            ("GET", "/api/cameras/backblaze/accounts/export"): "Read the Backblaze keys (the Mac downloader does)",
            ("POST", "/api/cameras/live/sync"): "Resync go2rtc (live view)",
            ("POST", "/api/cameras/recording/start"): "Start recording",
            ("POST", "/api/cameras/recording/stop"): "Stop recording",
            ("POST", "/api/cameras/recording/stop-for-a-while"): "Stop recording for a while",
            ("POST", "/api/cameras/uploads/pause"): "Pause uploads",
            ("POST", "/api/cameras/uploads/resume"): "Resume uploads",
            ("POST", "/api/cameras/recordings/ticket"): "Asked for a long download of a recording",
            ("POST", "/api/public-ip/check"): "Public IP: check now",
            ("PUT", "/api/public-ip/settings"): "Saved the Public IP setting",
            ("POST", "/api/admin/passphrase"): "Set the admin password",
            ("POST", "/api/admin/passphrase/change"): "Changed the admin password",
            ("POST", "/api/mics/passphrase"): "Set the passphrase of the Over tab",
            ("POST", "/api/mics/passphrase/change"): "Changed the passphrase of the Over tab",
            ("PUT", "/api/mics/settings"): "Saved the settings of the Over tab",
        }

        if (method, path) in fixed:
            return fixed[(method, path)]

        # The two checks say more with their own words than with "done".
        if (method, path) == ("POST", "/api/admin/passphrase/check"):
            return (
                "Gave the admin password"
                if status < 400
                else "Gave a wrong admin password"
            )

        if (method, path) == ("POST", "/api/mics/passphrase/check"):
            return (
                "Opened the Over tab with its passphrase"
                if status < 400
                else "Gave a wrong passphrase on the Over tab"
            )

        if method == "PUT" and path == "/api/mics/voice/key":
            return "Changed the key of the voice service (Over tab)"

        if method == "PUT" and path == "/api/appliance/voice/key":
            return "Changed the key of the voice service (Smart Switches tab)"

        if method == "PUT" and path == "/api/appliance/voice":
            return "Saved the voice settings (Smart Switches tab)"

        board = re.fullmatch(
            r"/api/appliance/([^/]+)/(outputs/(\d+)|names)", path
        )

        if method == "POST" and board and board.group(3):
            return (
                f"Switched output {board.group(3)} of the board "
                f"{board.group(1)} (Smart Switches tab)"
            )

        if method == "PUT" and board and board.group(2) == "names":
            return (
                f"Saved the output names of the board {board.group(1)} "
                "(Smart Switches tab)"
            )

        switched = re.fullmatch(
            r"/api/mics/modules/([^/]+)/outputs/(\d+)", path
        )

        if method == "POST" and switched:
            return (
                f"Switched output {switched.group(2)} of the module "
                f"{switched.group(1)} (Over tab)"
            )

        restarted = re.fullmatch(r"/api/mics/modules/([^/]+)/restart", path)

        if method == "POST" and restarted:
            return f"Restarted the module {restarted.group(1)} (Over tab)"

        relay = re.fullmatch(r"/api/relays/([^/]+)/(on|off)", path)

        if method == "POST" and relay:
            name = self._relay_names.get(relay.group(1), relay.group(1))

            return f"Relay {relay.group(2).upper()}: {name}"

        script = re.fullmatch(r"/api/automations/([^/]+)(/run|/restore)?", path)

        if script and method in ("POST", "PUT"):
            verb = {
                None: "Saved",
                "/run": "Ran",
                "/restore": "Restored",
            }[script.group(2)]

            return f"{verb} the automation script {script.group(1)}"

        if (method, path) == ("GET", "/api/cameras/recordings/download"):
            asked = parse_qs(query)

            def one(name: str) -> str:
                return (asked.get(name) or ["?"])[0][:30]

            return (
                f"Downloaded a recording: {one('camera')}, "
                f"{one('source')} copy, from {one('start')}, "
                f"{one('minutes')} min"
            )

        module = re.fullmatch(
            r"/api/mics/modules/([^/]+)(/live|/download)?", path
        )

        if module:
            what = {
                ("PUT", None): "Changed the module",
                ("DELETE", None): "Removed the module",
                ("GET", "/live"): "Listened live to the module",
                ("GET", "/download"): "Downloaded sound of the module",
            }.get((method, module.group(2)))

            if what:
                return f"{what} {module.group(1)}"

        if method == "PUT" and path.startswith("/api/mics/visitors/"):
            return "Named a device"

        return None

    # ------------------------------------------------------------------
    # Keeping it
    # ------------------------------------------------------------------

    def _save_if_due(self, now: float) -> None:
        since = now - self._last_save

        # Something was added; or, every few minutes while anybody
        # calls, so "last seen" is not far behind after a backend that
        # stopped without warning.
        if (self._dirty and since >= SAVE_EVERY_SECONDS) or since >= 300:
            self._save(now)

    def _save(self, now: float) -> None:
        self._last_save = now
        self._dirty = False

        try:
            self._state_file.parent.mkdir(parents=True, exist_ok=True)
            temporary = self._state_file.with_suffix(".tmp")
            temporary.write_text(
                json.dumps(
                    {
                        "devices": list(self._devices.values()),
                        "events": self._events,
                    }
                ),
                encoding="utf-8",
            )
            temporary.replace(self._state_file)
        except OSError as error:
            LOGGER.warning("Could not keep the visitor list: %s", error)

    def _load(self) -> None:
        try:
            stored = json.loads(self._state_file.read_text(encoding="utf-8"))

            devices = {}

            for device in stored["devices"]:
                devices[str(device["key"])] = {
                    "key": str(device["key"]),
                    "first_seen": float(device["first_seen"]),
                    "last_seen": float(device["last_seen"]),
                    "visit_started": (
                        float(device["visit_started"])
                        if device.get("visit_started") is not None
                        else None
                    ),
                    "address": str(device["address"]),
                    "outside": bool(device.get("outside")),
                    "on_pi": bool(device.get("on_pi")),
                    "user_agent": str(device.get("user_agent") or ""),
                    "mac": device.get("mac") or None,
                    "tab": (
                        device.get("tab")
                        if device.get("tab") in TAB_NAMES
                        else None
                    ),
                    "shown": device.get("shown"),
                }

            events = [
                {
                    "at": float(event["at"]),
                    "device": str(event["device"]),
                    "kind": str(event["kind"]),
                    "text": str(event["text"]),
                    "ok": event.get("ok"),
                    "address": event.get("address"),
                    "outside": bool(event.get("outside")),
                }
                for event in stored["events"]
            ]

            self._devices = devices
            self._events = events[-MAX_EVENTS:]
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            # A damaged list is only a lost history.
            LOGGER.warning("The visitor list could not be read; starting empty")
            self._devices = {}
            self._events = []

        try:
            names = json.loads(self._names_file.read_text(encoding="utf-8"))
            self._names = {
                str(key): str(name)[:MAX_NAME_LENGTH]
                for key, name in names.items()
                if str(name).strip()
            }
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError, AttributeError):
            LOGGER.warning("The device names could not be read")
            self._names = {}

    def _save_names(self) -> None:
        self._names_file.parent.mkdir(parents=True, exist_ok=True)
        temporary = self._names_file.with_suffix(".tmp")
        temporary.write_text(
            json.dumps(self._names, indent=2, sort_keys=True),
            encoding="utf-8",
        )
        temporary.replace(self._names_file)

    # ------------------------------------------------------------------
    # Small helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _iso(timestamp: float) -> str:
        return datetime.fromtimestamp(
            timestamp,
            LOCAL_TIME_ZONE,
        ).isoformat(timespec="seconds")

    @staticmethod
    def _span(seconds: float) -> str:
        whole = max(0, round(seconds))

        if whole < 60:
            return f"{whole} s"

        if whole < 3600:
            return f"{whole // 60} min"

        return f"{whole // 3600} h {whole % 3600 // 60} min"
