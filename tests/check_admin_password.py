"""
Check of the admin password: the one password that guards every
address that changes something, and the automation scripts.

Run on the development machine:

    uv run python tests/check_admin_password.py

It starts a small web server on this machine with every address of the
real backend, the real password services and the real script service
in a temporary folder, and stand-ins for everything else (relays,
cameras, watering). Nothing on the Pi is touched, no relay is switched
and no script is run.

The checks: before a password is set every guarded address is refused;
the first visitor sets it and a second attempt is refused; afterwards
EVERY address that is not a plain "look" (every POST, PUT and DELETE
of the backend, found from the backend's own list, so a new address is
checked without anyone adding it here) answers only to the right
password; the microphone addresses keep their own password and the
admin one does not open them; a request made on the Pi itself passes
without a password, and one passed on by Tailscale does not; both
passwords can be changed by giving the present one; the file holds no
password in plain text and is private.

To look at the page against this stand-in on the Mac:

    uv run python tests/check_admin_password.py --serve 8011
"""

import json
import logging
import shutil
import stat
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

from home_automation.api import app as app_module
from home_automation.api.routes import (
    appliance,
    admin,
    automations,
    cameras,
    health,
    mics,
    public_ip,
    recordings,
    relays,
    system,
    visitors,
    watering,
)
from home_automation.config.application import AUTOMATION_TEMPLATE_DIRECTORY
from home_automation.services import passphrase_service as module
from home_automation.services.automation_script_service import (
    AutomationScriptService,
)
from home_automation.services.passphrase_service import PassphraseService


logging.getLogger("home_automation").setLevel(logging.CRITICAL)

failures = 0

# The addresses that change something and are open on purpose.
OPEN_ON_PURPOSE = {
    # Setting a password the first time; refused once one is set.
    ("POST", "/api/admin/passphrase"),
    ("POST", "/api/mics/passphrase"),
    # Changing one: the present password is asked for in the body.
    ("POST", "/api/admin/passphrase/change"),
    ("POST", "/api/mics/passphrase/change"),
    # The Smart Switches tab: no password at all, by the owner's
    # decision of 26 Dec 2026. Anyone may switch and save there.
    ("POST", "/api/appliance/x/outputs/x"),
    ("PUT", "/api/appliance/x/names"),
    ("PUT", "/api/appliance/voice"),
    ("PUT", "/api/appliance/voice/key"),
}

SMART_SWITCHES = sorted(
    address for address in OPEN_ON_PURPOSE
    if address[1].startswith("/api/appliance")
)

# What Tailscale adds to every request it passes on from outside. The
# checks send it to be treated as a visitor: without it a request from
# this machine to itself counts as "from the Pi itself".
VISITOR = {"X-Forwarded-Host": "visd-ha.example.ts.net"}


def check(name: str, condition: bool, detail: str = "") -> None:
    global failures

    if condition:
        print(f"ok    {name}")
    else:
        failures += 1
        print(f"FAIL  {name}  {detail}")


class StandIn:
    """Stands for any service: remembers what was asked of it."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def __getattr__(self, name: str):
        def method(*_arguments, **_named):
            self.calls.append(name)
            return {}

        return method


def build_app(folder: Path, page_only: bool = False) -> FastAPI:
    app = FastAPI()

    for name in (
        "relay_manager",
        "router_restart_service",
        "watering_service",
        "watering_settings_service",
        "watering_scheduler_service",
        "camera_settings_service",
        "camera_recorder_service",
        "camera_upload_service",
        "camera_preset_service",
        "backblaze_credentials_service",
        "cloud_rotation_service",
        "live_view_service",
        "archive_service",
        "clip_download_service",
        "system_status_service",
        "public_ip_service",
        "mic_settings_service",
        "mic_receiver_service",
        "mic_store_service",
        "mic_disk_copy",
        "visitor_service",
    ):
        setattr(app.state, name, StandIn())

    app.state.automation_script_service = AutomationScriptService(
        AUTOMATION_TEMPLATE_DIRECTORY,
        folder / "automations",
    )
    app.state.admin_passphrase_service = PassphraseService(
        folder / "admin_passphrase.json",
        label="Admin",
    )
    app.state.mic_passphrase_service = PassphraseService(
        folder / "mic_passphrase.json",
        label="Microphone",
    )

    app.include_router(admin.router)
    app.include_router(relays.router)
    app.include_router(automations.router)

    # For looking at the page, the tabs whose stand-ins would answer
    # nonsense are left out; they show "not found" instead.
    if not page_only:
        app.include_router(health.router)
        app.include_router(watering.router)
        app.include_router(cameras.router)
        app.include_router(recordings.router)
        app.include_router(system.router)
        app.include_router(public_ip.router)
        app.include_router(mics.router)
        app.include_router(appliance.router)
        app.include_router(visitors.router)

    return app


def start(app: FastAPI, port: int) -> uvicorn.Server:
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    )
    threading.Thread(target=server.run, daemon=True).start()

    while not server.started:
        time.sleep(0.05)

    return server


PORT = 8012


def call(
    method: str,
    path: str,
    admin: str | None = None,
    mic: str | None = None,
    body: dict | None = None,
    extra: dict | None = VISITOR,
) -> tuple[int, dict | list | None]:
    headers = dict(extra or {})

    if admin is not None:
        headers["X-Admin-Passphrase"] = quote(admin, safe="")

    if mic is not None:
        headers["X-Mics-Passphrase"] = quote(mic, safe="")

    data = None

    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"

    request = urllib.request.Request(
        f"http://127.0.0.1:{PORT}{path}",
        data=data,
        headers=headers,
        method=method,
    )

    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            try:
                return response.status, json.loads(response.read() or b"null")
            except ValueError:
                return response.status, None
    except urllib.error.HTTPError as error:
        try:
            return error.code, json.loads(error.read() or b"null")
        except ValueError:
            return error.code, None


def every_address(app: FastAPI) -> list[tuple[str, str]]:
    """Every (method, path) the backend offers, from its own list."""

    found = []

    for path, methods in app.openapi()["paths"].items():
        for method in methods:
            # A name in braces stands for any value; "x" will do.
            filled = path

            while "{" in filled:
                start_at = filled.index("{")
                filled = filled[:start_at] + "x" + filled[filled.index("}") + 1:]

            found.append((method.upper(), filled))

    return sorted(found)


def run_checks() -> None:
    # The real wait after a wrong password is one second; the checks
    # give many wrong ones.
    module.WRONG_PASSPHRASE_DELAY_SECONDS = 0.02

    folder = Path(tempfile.mkdtemp(prefix="admin_password_check_"))

    try:
        app = build_app(folder)
        server = start(app, PORT)
        admin_file = folder / "admin_passphrase.json"
        relay_manager = app.state.relay_manager

        good = "tulsi ke patte 42"
        mic_good = "another one for the rooms"
        base = "/api/admin/passphrase"

        addresses = every_address(app)
        changing = [
            (method, path)
            for method, path in addresses
            if method != "GET" and (method, path) not in OPEN_ON_PURPOSE
        ]
        admin_guarded = [
            (method, path)
            for method, path in changing
            if not path.startswith("/api/mics")
        ] + [
            (method, path)
            for method, path in addresses
            if method == "GET" and path.startswith("/api/automations")
        ]
        mic_guarded = [
            (method, path)
            for method, path in addresses
            if path.startswith("/api/mics")
            and (method, path) not in OPEN_ON_PURPOSE
            and path != "/api/mics/passphrase"
        ]

        check(
            "the backend's own list of addresses was read",
            len(admin_guarded) >= 20 and len(mic_guarded) >= 5,
            f"{len(admin_guarded)} admin, {len(mic_guarded)} microphone",
        )

        # --- nothing set yet -------------------------------------------
        code, body = call("GET", base)
        check("not set at first", code == 200 and body == {"set": False})

        refused = [
            (method, path)
            for method, path in admin_guarded
            if call(method, path, admin="anything")[0] != 403
        ]
        check(
            f"before a password is set, all {len(admin_guarded)} guarded "
            "addresses are refused",
            not refused,
            str(refused),
        )

        code, _ = call("POST", base, body={"passphrase": "abc"})
        check("a password under 4 characters is refused", code == 422, str(code))

        # --- first visitor sets it -------------------------------------
        code, body = call("POST", base, body={"passphrase": good})
        check("first visitor sets it", code == 200 and body == {"set": True}, str(code))

        code, _ = call("POST", base, body={"passphrase": "another one"})
        check("setting it a second time is refused", code == 409, str(code))

        code, body = call("GET", base)
        check("now reported as set", body == {"set": True})

        # --- the file ---------------------------------------------------
        text = admin_file.read_text(encoding="utf-8")
        check("the file does not hold the password", good not in text)
        mode = stat.S_IMODE(admin_file.stat().st_mode)
        check("the file is private (0600)", mode == 0o600, oct(mode))

        # --- every address that changes something ----------------------
        for method, path in admin_guarded:
            code, _ = call(method, path)
            check(f"no password: {method} {path}", code == 401, str(code))

            code, _ = call(method, path, admin="wrong one")
            check(f"wrong password: {method} {path}", code == 401, str(code))

        # --- the one tab without a password ----------------------------
        # A body no address takes, so nothing is saved or switched.
        not_saved = {"wake_phrase": "w" * 100}
        asked = [
            (method, path)
            for method, path in SMART_SWITCHES
            if (method, path) not in addresses
            or call(method, path, body=not_saved)[0] in (401, 403)
        ]
        check(
            f"the {len(SMART_SWITCHES)} buttons of the Smart Switches tab "
            "ask for no password",
            not asked,
            str(asked),
        )

        check(
            "none of the refused requests reached a relay",
            relay_manager.calls == [],
            str(relay_manager.calls),
        )

        # --- the right password ----------------------------------------
        code, body = call("POST", "/api/relays/pump/on", admin=good)
        check(
            "a relay button with the right password",
            code == 200 and relay_manager.calls == ["turn_on"],
            f"{code} {relay_manager.calls}",
        )

        code, scripts = call("GET", "/api/automations", admin=good)
        check(
            "the script list with the right password",
            code == 200 and isinstance(scripts, list) and len(scripts) > 0,
            str(code),
        )

        code, _ = call("POST", f"{base}/check", admin=good)
        check("the check address accepts the right one", code == 200, str(code))

        code, _ = call("POST", f"{base}/check", admin=good + " ")
        check("a near miss is refused", code == 401, str(code))

        # --- from the Pi itself, and through Tailscale -----------------
        relay_manager.calls.clear()

        code, _ = call("POST", "/api/relays/pump/off", extra=None)
        check(
            "a request made on the Pi itself needs no password "
            "(the automation scripts)",
            code == 200 and relay_manager.calls == ["turn_off"],
            f"{code} {relay_manager.calls}",
        )

        for name in (
            "X-Forwarded-Host",
            "X-Forwarded-For",
            "X-Forwarded-Proto",
            "Forwarded",
            "Tailscale-Funnel-Request",
        ):
            code, _ = call(
                "POST", "/api/relays/pump/off", extra={name: "something"}
            )
            check(f"passed on with {name}: asked for the password", code == 401, str(code))

        code, _ = call("POST", f"{base}/check", extra=None)
        check(
            "the check address never calls an empty password right",
            code == 400,
            str(code),
        )

        # --- the microphones keep their own password -------------------
        code, _ = call("POST", "/api/mics/passphrase", body={"passphrase": mic_good})
        check("the microphone password is set", code == 200, str(code))

        opened = [
            (method, path)
            for method, path in mic_guarded
            if call(method, path, admin=good, mic=good, extra=None)[0] != 401
        ]
        check(
            f"the admin password opens none of the {len(mic_guarded)} "
            "microphone addresses, from the Pi itself either",
            not opened,
            str(opened),
        )

        code, _ = call("POST", "/api/relays/pump/on", admin=mic_good, mic=mic_good)
        check("the microphone password switches no relay", code == 401, str(code))

        # --- changing the admin password --------------------------------
        change = f"{base}/change"
        new = "मेरा घर 2026 %&+"

        code, _ = call("POST", change, body={"current": "wrong one", "new": new})
        check("change with a wrong present password is refused", code == 401, str(code))

        code, _ = call("POST", change, body={"current": good, "new": "abc"})
        check("change to a password under 4 characters is refused", code == 422, str(code))

        code, _ = call("POST", f"{base}/check", admin=good)
        check("the refused changes changed nothing", code == 200, str(code))

        code, _ = call("POST", change, body={"current": good, "new": new})
        check("changed, to one with any characters", code == 200, str(code))

        code, _ = call("POST", f"{base}/check", admin=new)
        check("the new password is accepted", code == 200, str(code))

        code, _ = call("POST", f"{base}/check", admin=good)
        check("the old one is refused", code == 401, str(code))

        text = admin_file.read_text(encoding="utf-8")
        check("the file still holds no password", new not in text and good not in text)
        mode = stat.S_IMODE(admin_file.stat().st_mode)
        check("and is still private (0600)", mode == 0o600, oct(mode))

        # --- changing the microphone password ---------------------------
        change = "/api/mics/passphrase/change"

        code, _ = call("POST", change, body={"current": new, "new": "rooms 2"})
        check("the admin password cannot change the microphone one", code == 401, str(code))

        code, _ = call("POST", change, body={"current": mic_good, "new": "rooms 2"})
        check("the microphone password is changed", code == 200, str(code))

        code, _ = call("POST", "/api/mics/passphrase/check", mic="rooms 2")
        check("its new one is accepted", code == 200, str(code))

        code, _ = call("POST", "/api/mics/passphrase/check", mic=mic_good)
        check("its old one is refused", code == 401, str(code))

        code, _ = call("POST", f"{base}/check", admin=new)
        check("the admin password is untouched by that", code == 200, str(code))

        # --- forgotten: delete the file on the Pi ----------------------
        admin_file.unlink()

        code, body = call("GET", base)
        check("file deleted: reported as not set", body == {"set": False})

        code, _ = call("POST", "/api/relays/pump/on", admin=new)
        check("the old password no longer opens anything", code == 403, str(code))

        code, _ = call("POST", base, body={"passphrase": good})
        check("a new one can be set", code == 200, str(code))

        # --- a damaged file is "not set", never "open" -----------------
        admin_file.write_text("{not json", encoding="utf-8")
        code, _ = call("POST", "/api/relays/pump/on", admin=good)
        check("a damaged file opens nothing", code == 403, str(code))

        server.should_exit = True

        # --- the owner's old automation passphrase carries on -----------
        old_file = folder / "automation_passphrase.json"
        new_file = folder / "renamed" / "admin_passphrase.json"
        new_file.parent.mkdir()
        old_file.write_text("old one", encoding="utf-8")

        app_module.OLD_AUTOMATION_PASSPHRASE_FILE = old_file
        app_module.ADMIN_PASSPHRASE_FILE = new_file
        app_module._keep_old_automation_passphrase()

        check(
            "the old automation passphrase file becomes the admin one",
            not old_file.exists()
            and new_file.read_text(encoding="utf-8") == "old one",
        )

        old_file.write_text("left over", encoding="utf-8")
        app_module._keep_old_automation_passphrase()

        check(
            "an admin password already there is never overwritten",
            new_file.read_text(encoding="utf-8") == "old one",
        )
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def serve(port: int) -> None:
    folder = Path(tempfile.mkdtemp(prefix="admin_password_demo_"))
    app = build_app(folder, page_only=True)

    print(f"Stand-in backend on http://127.0.0.1:{port}")
    print(f"Password file: {folder / 'admin_passphrase.json'}")

    try:
        uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")
    finally:
        shutil.rmtree(folder, ignore_errors=True)


if __name__ == "__main__":
    if "--serve" in sys.argv:
        serve(int(sys.argv[sys.argv.index("--serve") + 1]))
        sys.exit(0)

    run_checks()

    if failures:
        print(f"\n{failures} check(s) failed")
        sys.exit(1)

    print("\nall checks passed")
