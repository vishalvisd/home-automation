"""
Check of the list of who uses the page (VisitorService, the piece in
front of the backend that feeds it, and its two addresses).

Run on the development machine:

    uv run python tests/check_visitors.py

Nothing on the Pi is touched. A pretend clock stands in for the time,
so "left after 150 seconds" does not have to be waited for.

The checks: a page that calls is listed with its tab; another tab, a
button that changes something (done or refused) and leaving each give
a line of the history, looking at a status gives none; every changing
call gets a line, known or not; a page in the background is not taken
for one that left; a download the browser fetches by itself is counted
to the same device; a program and the Pi's own scripts are told apart
from the page; a device can be named, and the name also holds for its
hardware address; the history survives a backend restart, a damaged
file only loses it, and it is cut at its limits; nothing in here can
fail a call; both addresses are behind the passphrase of the "Over"
tab; an answer sent piece by piece passes untouched.
"""

import json
import logging
import shutil
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import quote

import uvicorn
from fastapi import FastAPI
from fastapi.responses import StreamingResponse

from home_automation.api.routes import mics, visitors
from home_automation.api.visitor_middleware import VisitorMiddleware
from home_automation.services import passphrase_service as passphrase_module
from home_automation.services import visitor_service as module
from home_automation.services.passphrase_service import PassphraseService
from home_automation.services.visitor_service import (
    VisitorService,
    describe_browser,
    read_mac,
)


logging.getLogger("home_automation").setLevel(logging.CRITICAL)

API_PORT = 8014

PHONE = (
    "Mozilla/5.0 (Linux; Android 14; K) AppleWebKit/537.36 (KHTML, like "
    "Gecko) Chrome/131.0.0.0 Mobile Safari/537.36"
)
APP = (
    "Mozilla/5.0 (Linux; Android 13; SM-A546E Build/TP1A.220624.014; wv) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/131.0.0.0 "
    "Mobile Safari/537.36"
)
MAC_SAFARI = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/18.0 Safari/605.1.15"
)
IPHONE = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 "
    "Safari/604.1"
)

failures = 0


def check(name: str, condition: bool, detail: str = "") -> None:
    global failures

    if condition:
        print(f"ok    {name}")
    else:
        failures += 1
        print(f"FAIL  {name}  {detail}")


class Clock:
    def __init__(self) -> None:
        self.now = 1_800_000_000.0

    def __call__(self) -> float:
        return self.now

    def pass_seconds(self, seconds: float) -> None:
        self.now += seconds


def texts(service: VisitorService, key: str | None = None) -> list[str]:
    """The history, oldest first, as its lines."""

    events = reversed(service.view(limit=5000)["events"])

    return [event["text"] for event in events if key in (None, event["device"])]


def device(service: VisitorService, key: str) -> dict:
    for entry in service.view()["devices"]:
        if entry["key"] == key:
            return entry

    return {}


# ----------------------------------------------------------------------
# The service by itself
# ----------------------------------------------------------------------

def check_service(folder: Path) -> None:
    clock = Clock()
    macs = {"192.168.1.40": "aa:bb:cc:00:00:01"}
    state_file = folder / "ram" / "visitors.json"
    names_file = folder / "runtime" / "visitor_names.json"

    def new_service() -> VisitorService:
        return VisitorService(
            state_file,
            names_file,
            relay_names={"pump": "Pump control"},
            clock=clock,
            mac_of=lambda address: macs.get(address),
        )

    service = new_service()

    def page(
        device_id: str = "phone0000001",
        tab: str | None = "relays",
        method: str = "GET",
        path: str = "/api/system/status",
        status: int = 200,
        address: str = "192.168.1.40",
        user_agent: str = PHONE,
        shown: bool | None = True,
        outside: bool = False,
        on_pi: bool = False,
        query: str = "",
        target: VisitorService | None = None,
    ) -> None:
        (target or service).note(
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

    phone = "id:phone0000001"

    check("nobody yet", service.view()["devices"] == [] and service.view()["events"] == [])

    # --- a page that is open --------------------------------------------
    page()
    seen = device(service, phone)
    check("a page that calls is listed", bool(seen), str(service.view()["devices"]))
    check("...as on the page now, with its tab", seen.get("state") == "here" and seen.get("tab_name") == "Relay Controls", str(seen))
    check("...with its browser in a few words", seen.get("browser") == "Chrome on Android", str(seen.get("browser")))
    check("...its address, at home", seen.get("address") == "192.168.1.40" and seen.get("outside") is False)
    check("...and its hardware address, from the Pi's own table", seen.get("mac") == "aa:bb:cc:00:00:01", str(seen.get("mac")))
    check("the history says it opened the page", texts(service) == ["Opened the page, on Relay Controls"], str(texts(service)))

    for _ in range(5):
        clock.pass_seconds(3)
        page()

    check("looking at a status adds no line", len(texts(service)) == 1, str(texts(service)))

    clock.pass_seconds(3)
    page(tab="live")
    check("another tab adds a line", texts(service)[-1] == "Went to Live View" and device(service, phone)["tab"] == "live", str(texts(service)))

    page(tab="no such tab")
    check("a tab the page does not have is ignored", device(service, phone)["tab"] == "live" and len(texts(service)) == 2)

    # --- pressing buttons -------------------------------------------------
    page(tab="relays")
    page(method="POST", path="/api/relays/pump/on", status=200)
    last = service.view()["events"][0]
    check("a button that changes something adds a line, in words", last["text"] == "Relay ON: Pump control: done" and last["ok"] is True, str(last))

    page(method="POST", path="/api/relays/pump/off", status=401)
    last = service.view()["events"][0]
    check("...also when it was refused", last["text"] == "Relay OFF: Pump control: refused: wrong or no password" and last["ok"] is False, str(last))

    page(method="POST", path="/api/admin/passphrase/check", status=401)
    check("a wrong admin password is told as such", texts(service)[-1].startswith("Gave a wrong admin password"), texts(service)[-1])

    page(method="POST", path="/api/mics/passphrase/check", status=401)
    check("...and a wrong passphrase on the Over tab", texts(service)[-1].startswith("Gave a wrong passphrase on the Over tab"), texts(service)[-1])

    page(method="POST", path="/api/cameras/recording/stop", status=200)
    check("stopping the recording is told", texts(service)[-1] == "Stop recording: done", texts(service)[-1])

    page(method="POST", path="/api/automations/water_plants/run", status=500)
    check("a script that was run and failed is told", texts(service)[-1] == "Ran the automation script water_plants: failed (500)", texts(service)[-1])

    page(method="DELETE", path="/api/something/new", status=200)
    check("a changing call nobody gave words to still gets a line", texts(service)[-1] == "DELETE /api/something/new: done", texts(service)[-1])

    page(method="GET", path="/api/mics/modules/esp32-mic-hall/live", status=200)
    check("listening live is told", texts(service)[-1] == "Listened live to the module esp32-mic-hall: done", texts(service)[-1])

    # --- a download the browser fetches by itself --------------------------
    before = len(service.view()["devices"])
    page(
        device_id=None,
        tab=None,
        shown=None,
        path="/api/cameras/recordings/download",
        query="source=disk&camera=cam1&start=2026-12-06T10:00&minutes=30&ticket=abc",
    )
    check(
        "a download without the page's name is counted to the same device",
        len(service.view()["devices"]) == before
        and texts(service, phone)[-1] == "Downloaded a recording: cam1, disk copy, from 2026-12-06T10:00, 30 min: done",
        texts(service)[-1],
    )
    check("...and its ticket is not written into the history", "abc" not in json.dumps(service.view()))

    # --- background, quiet, left -------------------------------------------
    page(shown=False)
    check("a page in the background is shown as that", device(service, phone)["state"] == "background", device(service, phone)["state"])

    clock.pass_seconds(60)
    check("silent for a minute is not yet leaving", device(service, phone)["state"] == "quiet" and "Left" not in " ".join(texts(service)), device(service, phone)["state"])

    page(shown=True)
    visit_started = device(service, phone)["visit_started"]
    clock.pass_seconds(module.LEFT_AFTER_SECONDS + 5)
    view = service.view()
    left = view["events"][0]
    check("silent for longer: it has left", device(service, phone)["state"] == "away" and left["kind"] == "left", str(left))
    check("...timed at its last call, with how long it stayed", left["at"] == device(service, phone)["last_seen"] and left["text"].startswith("Left, after "), str(left))
    check("...and it is noticed without anybody calling", visit_started is not None and device(service, phone)["visit_started"] is None)

    page(tab="live")
    check("coming back is a new visit", texts(service)[-1] == "Opened the page, on Live View", texts(service)[-1])

    # --- other callers ------------------------------------------------------
    page(device_id=None, tab=None, shown=None, address="192.168.1.21", user_agent="python-httpx/0.28", path="/api/cameras/archive/days")
    program = next(entry for entry in service.view()["devices"] if entry["address"] == "192.168.1.21")
    check("a program is listed apart from the page", program["is_page"] is False and program["browser"] == "program: python-httpx/0.28" and program["key"].startswith("anon:"), str(program))

    page(device_id=None, tab=None, shown=None, address="127.0.0.1", user_agent="python-requests/2.32", on_pi=True, method="POST", path="/api/relays/pump/on")
    pi = device(service, "pi")
    check("the Pi's own scripts are listed as the Pi", pi.get("state") == "pi" and pi.get("browser") == "the Pi itself (scripts)", str(pi))
    check("...what they switch is told, but not as a visit", texts(service, "pi") == ["Relay ON: Pump control: done"], str(texts(service, "pi")))

    page(device_id="outside00001", address="49.36.1.2", user_agent=IPHONE, outside=True, tab="live")
    away = device(service, "id:outside00001")
    check("a visitor from outside is marked, and has no hardware address", away["outside"] is True and away["mac"] is None and service.view()["events"][0]["outside"] is True, str(away))

    page(device_id="x" * 60, address="192.168.1.50", user_agent=MAC_SAFARI)
    page(device_id="DROP TABLE", address="192.168.1.51", user_agent=MAC_SAFARI)
    keys = [entry["key"] for entry in service.view()["devices"]]
    check("a made-up name of the wrong shape is not taken over", not any("x" * 60 in key or "DROP" in key for key in keys), str(keys))

    # --- names ----------------------------------------------------------------
    named = service.set_name(phone, "  Papa's   phone ")
    check("a device can be named, tidied", named["name"] == "Papa's phone", str(named))
    check("...the name is on its lines of the history too", all(event["name"] == "Papa's phone" for event in service.view()["events"] if event["device"] == phone))
    check("...and kept in runtime/, the only thing written there", json.loads(names_file.read_text())[phone] == "Papa's phone" and sorted(path.name for path in names_file.parent.iterdir()) == ["visitor_names.json"])

    page(device_id="app000000001", user_agent=APP, tab="live")
    app_device = device(service, "id:app000000001")
    check("another browser on the same phone is a device of its own", app_device["browser"] == "app (web view) on Android (SM-A546E)", str(app_device["browser"]))
    check("...and carries the name at home, by its hardware address", app_device["name"] == "Papa's phone", str(app_device["name"]))

    try:
        service.set_name("id:nobody000000", "x")
        unknown_refused = False
    except KeyError:
        unknown_refused = True

    check("a device that is not listed cannot be named", unknown_refused)

    service.set_name(phone, "")
    check("an empty name takes it away", device(service, phone)["name"] is None and device(service, "id:app000000001")["name"] is None)
    service.set_name(phone, "Papa's phone")

    # --- kept in RAM across a backend restart -----------------------------------
    lines = texts(service)
    service.save()
    again = new_service()
    check("the history survives a backend restart, from the RAM disk", texts(again) == lines, f"{len(texts(again))} of {len(lines)}")
    check("...and the devices with their names", device(again, phone)["name"] == "Papa's phone" and device(again, phone)["mac"] == "aa:bb:cc:00:00:01")

    state_file.unlink()
    after_pi_restart = new_service()
    check("after a Pi restart the history is empty", after_pi_restart.view()["events"] == [] and after_pi_restart.view()["devices"] == [])
    page(target=after_pi_restart)
    check("...but a device that comes back has its name", device(after_pi_restart, phone)["name"] == "Papa's phone")

    state_file.write_text("{ not json", encoding="utf-8")
    check("a damaged list only loses the history", new_service().view()["events"] == [])
    state_file.unlink()

    # --- the limits -------------------------------------------------------------
    old_lines = len(texts(service))
    clock.pass_seconds(module.KEEP_DAYS * 86400 + 60)
    page(device_id="later0000001", address="192.168.1.60", user_agent=MAC_SAFARI)
    view = service.view()
    check(
        "after four days the old lines and devices are gone",
        old_lines > 10 and texts(service) == ["Opened the page, on Relay Controls"] and [entry["key"] for entry in view["devices"]] == ["id:later0000001"],
        str(texts(service)),
    )

    real_limit = module.MAX_EVENTS
    module.MAX_EVENTS = 20

    try:
        for index in range(50):
            page(device_id="later0000001", address="192.168.1.60", user_agent=MAC_SAFARI, method="POST", path=f"/api/thing/{index}")

        kept = texts(service)
        check("the history is cut at its limit, the oldest lines first", len(kept) == 20 and kept[-1] == "POST /api/thing/49: done", str(len(kept)))
    finally:
        module.MAX_EVENTS = real_limit

    # --- it never fails a call -----------------------------------------------------
    def broken(_address: str) -> str:
        raise RuntimeError("no table")

    fragile = VisitorService(folder / "ram" / "fragile.json", folder / "runtime2" / "names.json", clock=clock, mac_of=broken)

    try:
        page(target=fragile)
        fragile.note(address=None, user_agent=None, device_id=7, tab=[], shown="x", outside=False, on_pi=False, method=None, path=None, query=None, status="x")
        survived = True
    except Exception as error:
        survived = False
        print(error)

    check("a fault in the noting never reaches the call", survived and len(fragile.view()["devices"]) == 1)

    # --- small helpers ----------------------------------------------------------------
    table = folder / "arp"
    table.write_text(
        "IP address       HW type     Flags       HW address            Mask     Device\n"
        "192.168.1.40     0x1         0x2         AA:BB:CC:00:00:01     *        eth0\n"
        "192.168.1.41     0x1         0x0         00:00:00:00:00:00     *        eth0\n",
        encoding="utf-8",
    )
    real_table = module.ARP_TABLE
    module.ARP_TABLE = table

    try:
        check(
            "the hardware address is read from the Pi's table of neighbours",
            read_mac("192.168.1.40") == "aa:bb:cc:00:00:01" and read_mac("192.168.1.41") is None and read_mac("192.168.1.99") is None,
        )
        module.ARP_TABLE = folder / "no such table"
        check("...and is simply unknown where there is no table", read_mac("192.168.1.40") is None)
    finally:
        module.ARP_TABLE = real_table

    words = {
        PHONE: "Chrome on Android",
        APP: "app (web view) on Android (SM-A546E)",
        MAC_SAFARI: "Safari on Mac",
        IPHONE: "Safari on iPhone",
        "curl/8.7.1": "program: curl/8.7.1",
        "": "unknown program",
    }
    got = {user_agent: describe_browser(user_agent) for user_agent in words}
    check("browsers are described in a few words", got == words, str(got))


# ----------------------------------------------------------------------
# Through the backend
# ----------------------------------------------------------------------

def call(
    method: str,
    path: str,
    passphrase: str | None = None,
    body: dict | None = None,
    headers: dict | None = None,
) -> tuple[int, object]:
    headers = dict(headers or {})

    if passphrase is not None:
        headers["X-Mics-Passphrase"] = quote(passphrase, safe="")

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
        with urllib.request.urlopen(request, timeout=10) as response:
            content = response.read()
    except urllib.error.HTTPError as error:
        return error.code, None

    try:
        return 200, json.loads(content)
    except ValueError:
        return 200, content


def build_app(folder: Path) -> FastAPI:
    app = FastAPI()
    app.state.mic_passphrase_service = PassphraseService(
        folder / "mic_passphrase.json",
        label="Microphone",
    )
    app.state.visitor_service = VisitorService(
        folder / "api_ram" / "visitors.json",
        folder / "api_runtime" / "visitor_names.json",
        relay_names={"pump": "Pump control"},
    )

    # Stand-ins for the backend's own addresses.
    @app.get("/api/system/status")
    def status() -> dict:
        return {"ok": True}

    @app.post("/api/relays/{key}/on")
    def relay_on(key: str) -> dict:
        return {"key": key}

    @app.get("/api/pieces")
    def pieces() -> StreamingResponse:
        def chunks():
            for index in range(200):
                yield f"piece {index}\n".encode("utf-8")

        return StreamingResponse(chunks(), media_type="text/plain")

    @app.get("/index.html")
    def page_file() -> dict:
        return {"page": True}

    app.include_router(mics.router)
    app.include_router(visitors.router)
    app.add_middleware(VisitorMiddleware)

    return app


def check_api(folder: Path) -> None:
    passphrase_module.WRONG_PASSPHRASE_DELAY_SECONDS = 0.05

    app = build_app(folder)
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=API_PORT, log_level="error")
    )
    threading.Thread(target=server.run, daemon=True).start()

    while not server.started:
        time.sleep(0.05)

    good = "sirf malik ke liye 7"
    # What Tailscale adds; without it a call from this machine to
    # itself counts as "from the Pi itself".
    visitor = {"X-Forwarded-Host": "visd-ha.example.ts.net"}
    page = {**visitor, "User-Agent": PHONE, "X-Page-Id": "phone0000001", "X-Page-Tab": "relays", "X-Page-Shown": "1"}

    try:
        code, _ = call("POST", "/api/mics/passphrase", body={"passphrase": good}, headers=visitor)
        check("the passphrase of the Over tab is set", code == 200, str(code))

        code, _ = call("GET", "/api/mics/visitors", headers=visitor)
        check("the list needs the passphrase of the Over tab", code == 401, str(code))

        code, _ = call("GET", "/api/mics/visitors", passphrase="wrong", headers=visitor)
        check("...the right one", code == 401, str(code))

        code, _ = call("PUT", "/api/mics/visitors/id:phone0000001", body={"name": "x"}, headers=visitor)
        check("naming a device needs it too", code == 401, str(code))

        call("GET", "/api/system/status", headers=page)
        call("POST", "/api/relays/pump/on", headers=page)
        call("GET", "/index.html", headers=page)

        code, content = call("GET", "/api/pieces", headers=page)
        check(
            "an answer sent piece by piece passes untouched",
            code == 200 and content == "".join(f"piece {index}\n" for index in range(200)).encode("utf-8"),
            str(code),
        )

        code, view = call("GET", "/api/mics/visitors", passphrase=good, headers=page)
        phone = next((entry for entry in (view or {}).get("devices", []) if entry["key"] == "id:phone0000001"), {})
        lines = [event["text"] for event in (view or {}).get("events", []) if event["device"] == "id:phone0000001"]
        check("with the passphrase the list is shown", code == 200 and bool(phone), str(code))
        check(
            "the calls of a page were noted by the piece in front of the backend",
            phone.get("state") == "here" and phone.get("tab_name") == "Relay Controls" and phone.get("outside") is True,
            str(phone),
        )
        check(
            "...its button with the outcome, its opening of the Over tab not as a line",
            lines == ["Relay ON: Pump control: done", "Opened the page, on Relay Controls"],
            str(lines),
        )

        strangers = [event["text"] for event in view["events"] if event["device"] != "id:phone0000001"]
        check(
            "the refused tries on the Over tab's list are no lines (they are not buttons)",
            all("visitors" not in text for text in strangers),
            str(strangers),
        )

        code, named = call("PUT", "/api/mics/visitors/id:phone0000001", passphrase=good, body={"name": "Mummy"}, headers=page)
        check("a device is named through its address", code == 200 and named["name"] == "Mummy", f"{code} {named}")

        code, _ = call("PUT", "/api/mics/visitors/id:nobody000000", passphrase=good, body={"name": "x"}, headers=page)
        check("an unknown device is refused", code == 404, str(code))

        code, _ = call("PUT", "/api/mics/visitors/id:phone0000001", passphrase=good, body={"name": "x" * 41}, headers=page)
        check("a name that is too long is refused", code == 422, str(code))

        call("GET", "/api/system/status", headers={"User-Agent": "curl/8.7.1"})
        _, view = call("GET", "/api/mics/visitors", passphrase=good, headers=page)
        check("a call made on the machine itself is listed as the Pi", any(entry["key"] == "pi" for entry in view["devices"]))

        app.state.visitor_service = None
        code, _ = call("GET", "/api/system/status", headers=page)
        code_list, _ = call("GET", "/api/mics/visitors", passphrase=good, headers=page)
        check("without the list the backend answers as before, and says the list is missing", code == 200 and code_list == 503, f"{code} {code_list}")
    finally:
        server.should_exit = True


if __name__ == "__main__":
    folder = Path(tempfile.mkdtemp(prefix="visitors_check_"))

    try:
        check_service(folder)
        check_api(folder)
    finally:
        shutil.rmtree(folder, ignore_errors=True)

    print()

    if failures:
        print(f"{failures} check(s) FAILED")
        sys.exit(1)

    print("all checks passed")
