"""
Check of the public address watcher (PublicIpService and the
/api/public-ip addresses), with pretend address services.

Run on the development machine:

    uv run python tests/check_public_ip.py

It needs no internet. It prints what it checked and ends with "ALL OK",
or stops at the first check that fails.

To see the Public IP tab in a browser on this machine:

    uv run python tests/check_public_ip.py --serve 8011

and point the frontend's development server at it
(VITE_BACKEND_TARGET=http://127.0.0.1:8011).
"""

import json
import shutil
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

import uvicorn
from fastapi import FastAPI

from home_automation.api.routes import admin, health, public_ip
from home_automation.services import public_ip_service
from home_automation.services.clip_naming import LOCAL_TIME_ZONE
from home_automation.services.passphrase_service import PassphraseService
from home_automation.services.public_ip_service import (
    IPV4_SERVICES,
    IPV6_SERVICES,
    KEEP_ENTRIES,
    PublicIpService,
)


API_PORT = 8767
BASE = f"http://127.0.0.1:{API_PORT}/api/public-ip"


def check(what: str, condition: bool, detail: str = "") -> None:
    print(("ok    " if condition else "FAILED ") + what + (f"  [{detail}]" if detail else ""))

    if not condition:
        sys.exit(1)


class PretendInternet:
    """Answers like the address services, and counts the questions."""

    def __init__(self) -> None:
        # 203.0.113.x and 2001:db8:: are addresses set aside for examples.
        self.ipv4 = "203.0.113.10"
        self.ipv6 = "2001:db8::10"
        self.answers: dict[str, object] = {}
        self.asked: list[str] = []

    def ask(self, url: str) -> str:
        self.asked.append(url)

        if url in self.answers:
            answer = self.answers[url]

            if isinstance(answer, Exception):
                raise answer

            return answer

        return self.ipv4 if url in IPV4_SERVICES else self.ipv6


def run_checks() -> None:
    folder = Path(tempfile.mkdtemp(prefix="public_ip_check_"))
    state_file = folder / "ram" / "public_ip.json"

    try:
        internet = PretendInternet()
        clock = [1000.0]
        service = PublicIpService(state_file, ask=internet.ask, clock=lambda: clock[0])

        check("nothing is known before the first check",
              service.status()["current"] is None and service.status()["past"] == [])

        service.check()
        status = service.status()
        check("the first check notes the address, with the IPv6 address beside it",
              status["current"]["ipv4"] == "203.0.113.10"
              and status["current"]["ipv6"] == "2001:db8::10"
              and status["current"]["detected_at"] and status["past"] == [])
        check("the list is written to its file",
              json.loads(state_file.read_text())["entries"][0]["ipv4"] == "203.0.113.10")

        written = state_file.stat().st_mtime_ns
        internet.asked.clear()
        internet.ipv6 = "2001:db8::99"
        service.check()
        check("the same address again: nothing is noted, nothing written, IPv6 not asked for",
              len(service.status()["past"]) == 0
              and state_file.stat().st_mtime_ns == written
              and internet.asked == [IPV4_SERVICES[0]]
              and service.status()["current"]["ipv6"] == "2001:db8::10")

        internet.ipv4 = "203.0.113.20"
        service.check()
        status = service.status()
        check("a changed address is a new entry, with the IPv6 address of that moment",
              status["current"]["ipv4"] == "203.0.113.20"
              and status["current"]["ipv6"] == "2001:db8::99"
              and [entry["ipv4"] for entry in status["past"]] == ["203.0.113.10"])

        # --- services that fail -------------------------------------------
        internet.ipv4 = "203.0.113.30"
        internet.answers[IPV4_SERVICES[0]] = OSError("timed out")
        internet.answers[IPV6_SERVICES[0]] = OSError("no route")
        internet.answers[IPV6_SERVICES[1]] = OSError("no route")
        service.check()
        status = service.status()
        check("the first service fails: the second is used",
              status["current"]["ipv4"] == "203.0.113.30" and status["last_error"] is None)
        check("no IPv6 address to be had: the change is noted without one",
              status["current"]["ipv6"] is None)

        internet.ipv4 = "203.0.113.40"
        internet.answers[IPV4_SERVICES[1]] = "<html>Sign in to the Wi-Fi</html>"
        service.check()
        status = service.status()
        check("no service gives a proper address: nothing is noted, the reason is kept",
              status["current"]["ipv4"] == "203.0.113.30" and status["last_error"]
              and status["last_checked_at"], status["last_error"])

        internet.answers[IPV4_SERVICES[0]] = "2001:db8::5"
        internet.answers[IPV4_SERVICES[1]] = "10.0.0.300"
        service.check()
        check("an IPv6 address where IPv4 is asked, and a number that is no address, are refused",
              service.status()["current"]["ipv4"] == "203.0.113.30")

        internet.answers.clear()
        service.check()
        check("when the services answer again the change is noted and the error is gone",
              service.status()["current"]["ipv4"] == "203.0.113.40"
              and service.status()["last_error"] is None)

        # --- only the last 20 are kept --------------------------------------
        for number in range(50, 80):
            internet.ipv4 = f"203.0.113.{number}"
            service.check()

        status = service.status()
        check("the present address and the 20 before it are kept, the oldest go",
              len(status["past"]) == 20 == KEEP_ENTRIES - 1
              and status["current"]["ipv4"] == "203.0.113.79"
              and status["past"][-1]["ipv4"] == "203.0.113.59"
              and len(json.loads(state_file.read_text())["entries"]) == 21)

        # --- a backend restart ---------------------------------------------
        again = PublicIpService(state_file, ask=internet.ask)
        check("after a backend restart the list is read back",
              again.status()["current"]["ipv4"] == "203.0.113.79"
              and len(again.status()["past"]) == 20)
        again.check()
        check("and the same address is not noted a second time",
              len(again.status()["past"]) == 20
              and again.status()["current"]["detected_at"] == status["current"]["detected_at"])

        state_file.write_text("{ this is not a list")
        damaged = PublicIpService(state_file, ask=internet.ask)
        check("a damaged file: it starts afresh", damaged.status()["current"] is None)

        blocked = PublicIpService(folder / "file-not-folder" / "x.json", ask=internet.ask)
        (folder / "file-not-folder").write_text("in the way")
        blocked.check()
        check("the file cannot be written: the list is kept in memory, nothing breaks",
              blocked.status()["current"]["ipv4"] == "203.0.113.79")

        # --- the hourly thread -----------------------------------------------
        internet.asked.clear()
        ticking = PublicIpService(folder / "tick.json", ask=internet.ask, check_seconds=0.2)
        ticking.start()
        time.sleep(0.75)
        ticking.stop()
        asked = len([url for url in internet.asked if url in IPV4_SERVICES])
        check("it checks at the start and then again and again by itself",
              3 <= asked <= 5, f"{asked} checks in 0.75 s at one every 0.2 s")
        time.sleep(0.4)
        check("and stops when told",
              len([url for url in internet.asked if url in IPV4_SERVICES]) <= asked + 1)

        # --- how often: the setting ----------------------------------------
        settings_file = folder / "runtime" / "public_ip.json"
        paced = PublicIpService(
            folder / "paced.json", ask=internet.ask, settings_file=settings_file
        )
        check("without a setting it looks once an hour",
              paced.status()["check_seconds"] == 3600
              and paced.status()["check_seconds_min"] == 10
              and paced.status()["check_seconds_max"] == 6 * 3600)

        paced.set_check_seconds(45)
        check("a new time is used and written to its file",
              paced.status()["check_seconds"] == 45
              and json.loads(settings_file.read_text()) == {"check_seconds": 45})
        check("after a restart the time set is still there",
              PublicIpService(folder / "paced.json", ask=internet.ask,
                              settings_file=settings_file).status()["check_seconds"] == 45)

        for wrong in (9, 0, -5, 6 * 3600 + 1):
            try:
                paced.set_check_seconds(wrong)
                refused = False
            except ValueError:
                refused = True
            check(f"{wrong} seconds is refused", refused and paced.status()["check_seconds"] == 45)

        paced.set_check_seconds(10)
        paced.set_check_seconds(6 * 3600)
        check("10 seconds and 6 hours are both allowed",
              paced.status()["check_seconds"] == 6 * 3600)

        settings_file.write_text('{"check_seconds": 3}')
        check("a setting outside the limits in the file is not used",
              PublicIpService(folder / "paced.json", ask=internet.ask,
                              settings_file=settings_file).status()["check_seconds"] == 3600)

        # A running watcher takes a new time at once. (The lower limit
        # is put aside for this, so the check need not wait 10 seconds.)
        internet.asked.clear()
        slow = PublicIpService(folder / "slow.json", ask=internet.ask, check_seconds=3600)
        slow.start()
        time.sleep(0.3)
        once = len([url for url in internet.asked if url in IPV4_SERVICES])
        lowest = public_ip_service.MIN_CHECK_SECONDS
        public_ip_service.MIN_CHECK_SECONDS = 0.1
        slow.set_check_seconds(0.2)
        public_ip_service.MIN_CHECK_SECONDS = lowest
        time.sleep(0.7)
        slow.stop()
        often = len([url for url in internet.asked if url in IPV4_SERVICES])
        check("a time changed while it runs is taken at once, without a restart",
              once == 1 and often >= 3, f"{once} check before, {often} after")

        # --- the addresses ---------------------------------------------------
        app = FastAPI()
        app.state.public_ip_service = service
        # "Check now" and the setting ask for the admin password; the
        # calls below come from this machine itself and pass without.
        app.state.admin_passphrase_service = PassphraseService(
            folder / "admin_passphrase.json", label="Admin"
        )
        app.include_router(public_ip.router)
        server = uvicorn.Server(
            uvicorn.Config(app, host="127.0.0.1", port=API_PORT, log_level="error")
        )
        threading.Thread(target=server.run, daemon=True).start()

        while not server.started:
            time.sleep(0.05)

        with urllib.request.urlopen(BASE, timeout=10) as response:
            shown = json.loads(response.read())

        check("GET /api/public-ip gives the present address and the list",
              shown["current"]["ipv4"] == "203.0.113.79" and len(shown["past"]) == 20
              and shown["check_seconds"] == 3600 and shown["kept"] == 20)

        internet.ipv4 = "203.0.113.200"
        internet.asked.clear()
        request = urllib.request.Request(BASE + "/check", method="POST")

        with urllib.request.urlopen(request, timeout=10) as response:
            shown = json.loads(response.read())

        check("POST /api/public-ip/check right after a check does not call out again",
              shown["current"]["ipv4"] == "203.0.113.79" and internet.asked == [])

        clock[0] += 61

        with urllib.request.urlopen(request, timeout=10) as response:
            shown = json.loads(response.read())

        check("a minute later it checks at once",
              shown["current"]["ipv4"] == "203.0.113.200")

        def put(seconds):
            request = urllib.request.Request(
                BASE + "/settings",
                data=json.dumps({"check_seconds": seconds}).encode(),
                headers={"Content-Type": "application/json"},
                method="PUT",
            )
            try:
                with urllib.request.urlopen(request, timeout=10) as response:
                    return response.status, json.loads(response.read())
            except urllib.error.HTTPError as error:
                return error.code, json.loads(error.read())

        code, shown = put(300)
        check("PUT /api/public-ip/settings sets the time",
              code == 200 and shown["check_seconds"] == 300)
        code, shown = put(5)
        check("and refuses a time outside the limits", code == 422, str(shown["detail"]))

        server.should_exit = True
        print("\nALL OK")

    finally:
        shutil.rmtree(folder, ignore_errors=True)


def serve(port: int) -> None:
    """A stand-in backend with a made-up history, for the browser."""

    folder = Path(tempfile.mkdtemp(prefix="public_ip_demo_"))
    internet = PretendInternet()
    internet.ipv4 = "203.0.113.77"
    internet.ipv6 = "2001:db8:1234:5678:9abc:def0:1234:5678"

    now = datetime.now(LOCAL_TIME_ZONE).replace(microsecond=0)
    entries = []

    for number in range(1, 13):
        at = now - timedelta(hours=number * 11 + number % 3, minutes=number * 7)
        entries.append({
            "ipv4": f"203.0.113.{77 - number}",
            "ipv6": None if number == 4 else f"2001:db8:1234:{number:x}::1",
            "detected_at": at.isoformat(timespec="seconds"),
        })

    (folder / "public_ip.json").write_text(json.dumps({"entries": entries}))

    service = PublicIpService(folder / "public_ip.json", ask=internet.ask)
    service.start()

    app = FastAPI()
    app.state.public_ip_service = service
    app.state.admin_passphrase_service = PassphraseService(
        folder / "admin_passphrase.json", label="Admin"
    )
    app.include_router(health.router)
    app.include_router(admin.router)
    app.include_router(public_ip.router)

    print(f"Stand-in backend on http://127.0.0.1:{port}")

    try:
        uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")
    finally:
        service.stop()
        shutil.rmtree(folder, ignore_errors=True)


if __name__ == "__main__":
    if "--serve" in sys.argv:
        serve(int(sys.argv[sys.argv.index("--serve") + 1]))
    else:
        run_checks()
