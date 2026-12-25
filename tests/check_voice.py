"""
Check of the voice commands and of the modules that switch things (the
appliance, firmware/appliance): the two output frames, what
MicReceiverService does with such a module, VoiceService, and the
addresses of the page.

Run on the development machine:

    uv run python tests/check_voice.py

Nothing on the Pi is touched. A stand-in module (tests/fake_mic_module.py
with outputs) calls a receiver started here, and a pretend recogniser
stands in for the speech recogniser: a frame of sound that begins with
the number n is "heard" as the n-th sentence of a list. So what is
checked is everything around the recogniser, not how well speech is
recognised; that was tried by hand with the real one (docs/decisions.md).
It needs ffmpeg, because the receiver stores the sound it gets.

The checks: the two frames are coded as the firmware reads them; a
module that names outputs gets a spoken name for each and is shown with
its outputs and wall switches; the page's button and a voice command
reach the module as "set an output"; a command needs the wake phrase,
together or within a few seconds before; talk that is no command does
nothing; a plain microphone module is neither listened to nor
switchable; a changed name is heard at once; names and wake phrases
the recogniser does not know are refused; with voice switched off, or
without the recogniser, nothing is heard and the microphones go on;
every new address is behind the passphrase of the "Over" tab; the
"Smart Switches" tab shows and does the same without any password,
for the modules that switch things only, and nothing it answers or
refuses tells of the rest of a module.
"""

import json
import logging
import shutil
import struct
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

from fake_mic_module import FakeModule

from home_automation.api.routes import appliance as appliance_routes
from home_automation.api.routes import mics
from home_automation.services import mic_protocol
from home_automation.services import passphrase_service as passphrase_module
from home_automation.services.mic_receiver_service import (
    LiveUnavailableError,
    MicReceiverService,
)
from home_automation.services.mic_settings_service import MicSettingsService
from home_automation.services.passphrase_service import PassphraseService
from home_automation.services.voice_service import (
    VoiceService,
    VoiceUnavailableError,
    command_phrases,
    spoken_words,
)


logging.getLogger("home_automation").setLevel(logging.CRITICAL)

MIC_PORT = 3394
API_PORT = 8394
PASSPHRASE = "a passphrase for the check"

# What the pretend recogniser "hears": a frame that begins with the
# number n counts as sentence n.
SENTENCES = [
    "",
    "okay home switch on light one",        # 1
    "switch on light two",                  # 2  no wake phrase
    "okay home",                            # 3  the wake phrase alone
    "turn off fan one",                     # 4
    "[unk] okay home turn on fan two [unk]",  # 5
    "[unk] [unk] light [unk]",              # 6  talk
    "okay home switch on lamp",             # 7  a renamed output
    "okay home switch off light one",       # 8
    # 9: said without a pause, the recogniser gives it in one go
    "okay home switch on light two [unk] okay home turn off fan two okay home",
]

KNOWN_WORDS = {
    "okay", "home", "hello", "switch", "turn", "on", "off", "light",
    "fan", "one", "two", "three", "four", "socket", "lamp", "kitchen",
}

FAILED: list[str] = []


def check(what: str, passed: bool, detail: str = "") -> None:
    print(("  ok    " if passed else "  FAIL  ") + what + (f"  [{detail}]" if detail and not passed else ""))

    if not passed:
        FAILED.append(what)


class PretendRecogniser:
    def __init__(self, phrases: list[str]) -> None:
        self.phrases = phrases

    def accept(self, pcm: bytes) -> str | None:
        # The first sample of each 16 ms piece says which sentence.
        for offset in range(0, len(pcm), 512):
            number = struct.unpack_from("<h", pcm, offset)[0]

            if 0 < number < len(SENTENCES):
                return SENTENCES[number]

        return None


class PretendMaker:
    def __init__(self) -> None:
        self.available = True
        self.made: list[list[str]] = []

    def make(self, phrases: list[str]):
        if not self.available:
            raise VoiceUnavailableError("The speech model is missing.")

        self.made.append(phrases)

        return PretendRecogniser(phrases)

    def unknown_words(self, words: list[str]) -> list[str]:
        if not self.available:
            raise VoiceUnavailableError("The speech model is missing.")

        return [word for word in words if word not in KNOWN_WORDS]


class Answer:
    def __init__(self, status_code: int, text: str) -> None:
        self.status_code = status_code
        self.text = text

    def json(self):
        return json.loads(self.text)


class Client:
    """Calls the backend started here, the way the page does."""

    def __init__(self, app: FastAPI) -> None:
        self.server = uvicorn.Server(
            uvicorn.Config(
                app, host="127.0.0.1", port=API_PORT, log_level="error"
            )
        )
        threading.Thread(target=self.server.run, daemon=True).start()
        wait_for(lambda: self.server.started, 10)

    def close(self) -> None:
        self.server.should_exit = True

    def _call(self, method: str, path: str, body=None, headers=None) -> Answer:
        request = urllib.request.Request(
            f"http://127.0.0.1:{API_PORT}{path}",
            data=None if body is None else json.dumps(body).encode(),
            method=method,
            headers={"Content-Type": "application/json", **(headers or {})},
        )

        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                return Answer(response.status, response.read().decode())
        except urllib.error.HTTPError as error:
            return Answer(error.code, error.read().decode())

    def get(self, path: str, headers=None) -> Answer:
        return self._call("GET", path, None, headers)

    def post(self, path: str, json=None, headers=None) -> Answer:
        return self._call("POST", path, json, headers)

    def put(self, path: str, json=None, headers=None) -> Answer:
        return self._call("PUT", path, json, headers)


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def wait_for(condition, seconds: float = 5.0) -> bool:
    end = time.monotonic() + seconds

    while time.monotonic() < end:
        if condition():
            return True

        time.sleep(0.02)

    return condition()


def say(module: FakeModule, sentence: int) -> None:
    """Send a second of silence in which one piece carries a sentence."""

    quiet = bytes(512)
    marked = struct.pack("<h", sentence) + bytes(510)

    for index in range(40):
        module.send_audio(marked if index == 20 else quiet)
        time.sleep(0.002)

    module.take_settings()


def settle(module: FakeModule, voice: VoiceService) -> None:
    """Wait until everything said so far has been listened to and
    answered."""

    wait_for(lambda: voice._frames.empty(), 5)
    time.sleep(0.15)
    module.take_settings()


def main() -> None:
    if shutil.which("ffmpeg") is None:
        raise SystemExit("ffmpeg is needed for this check.")

    work = Path(tempfile.mkdtemp(prefix="check_voice_"))
    # The real hashing takes a second a time on purpose; not here.
    passphrase_module.PBKDF2_ITERATIONS = 1000

    try:
        run(work)
    finally:
        shutil.rmtree(work, ignore_errors=True)

    print()

    if FAILED:
        print(f"{len(FAILED)} check(s) failed:")

        for what in FAILED:
            print("  " + what)

        sys.exit(1)

    print("All checks passed.")


def run(work: Path) -> None:
    print("The two frames")

    frame = mic_protocol.encode_output(2, True)
    check(
        "\"set an output\" is coded as the firmware reads it",
        frame[:3] == mic_protocol.MAGIC + bytes([18])
        and frame[5:] == b"out=2\nset=on",
    )
    check(
        "an output the protocol does not have is refused",
        _raises(lambda: mic_protocol.encode_output(0, True))
        and _raises(lambda: mic_protocol.encode_output(9, False)),
    )
    check(
        "\"0110\" is read as off, on, on, off, and nonsense as nothing",
        mic_protocol.decode_on_off("0110", 4) == [False, True, True, False]
        and mic_protocol.decode_on_off("011", 4) is None
        and mic_protocol.decode_on_off("01x0", 4) is None,
    )

    settings_service = MicSettingsService(work / "mics.json")
    receiver = MicReceiverService(
        settings_service,
        work / "sound",
        MIC_PORT,
        host="127.0.0.1",
    )
    maker = PretendMaker()
    clock = Clock()
    voice = VoiceService(
        settings_service.get(),
        receiver.set_output,
        maker,
        clock=clock,
    )
    receiver.set_settings_listener(voice.apply_settings)
    receiver.set_sound_tap(voice.take_sound)
    receiver.start()
    voice.start()

    check(
        "the receiver listens",
        wait_for(lambda: receiver.status()["listening"]),
    )

    appliance = FakeModule(
        "127.0.0.1", MIC_PORT, name="esp32-switch-test", outputs=4
    )
    plain = FakeModule("127.0.0.1", MIC_PORT, name="esp32-mic-plain")

    clients: list[Client] = []

    try:
        appliance.connect()
        plain.connect()

        def entry(module_id: str) -> dict:
            for module in receiver.status()["modules"]:
                if module["id"] == module_id:
                    return module

            return {}

        print("A module that switches things")

        check(
            "it gets a spoken name for each output",
            wait_for(
                lambda: entry("esp32-switch-test").get("output_names")
                == ["light one", "light two", "fan one", "fan two"]
            ),
            str(entry("esp32-switch-test").get("output_names")),
        )
        check(
            "the names are kept in the settings file",
            settings_service.get().module("esp32-switch-test").output_names
            == ["light one", "light two", "fan one", "fan two"],
        )
        check(
            "it is shown with four outputs, all off",
            wait_for(
                lambda: entry("esp32-switch-test").get("outputs") == 4
                and entry("esp32-switch-test").get("output_states")
                == [False] * 4
            ),
        )
        check(
            "a plain microphone module has no outputs and no names",
            wait_for(lambda: entry("esp32-mic-plain").get("connected"))
            and entry("esp32-mic-plain").get("outputs") == 0
            and entry("esp32-mic-plain").get("output_names") == [],
        )

        receiver.set_output("esp32-switch-test", 3, True)
        check(
            "the page's button reaches the module",
            wait_for(
                lambda: (appliance.take_settings() or True)
                and appliance.switched == [(3, True)]
            ),
            str(appliance.switched),
        )
        check(
            "and the module's answer is shown",
            wait_for(
                lambda: entry("esp32-switch-test").get("output_states")
                == [False, False, True, False]
            ),
        )

        appliance.move_switch(1, True)
        check(
            "a moved wall switch is shown with its output",
            wait_for(
                lambda: entry("esp32-switch-test").get("switch_states")
                == [True, False, False, False]
                and entry("esp32-switch-test").get("output_states")
                == [True, False, True, False]
            ),
        )
        check(
            "an output the module does not have is refused",
            _raises(
                lambda: receiver.set_output("esp32-switch-test", 5, True),
                LiveUnavailableError,
            ),
        )
        check(
            "a plain microphone module cannot be switched",
            _raises(
                lambda: receiver.set_output("esp32-mic-plain", 1, True),
                LiveUnavailableError,
            ),
        )
        check(
            "nor a module that is not connected",
            _raises(
                lambda: receiver.set_output("esp32-switch-gone", 1, True),
                LiveUnavailableError,
            ),
        )

        print("Voice commands")

        appliance.switched.clear()
        say(appliance, 1)
        settle(appliance, voice)
        check(
            "\"okay home switch on light one\" switches output 1 on",
            appliance.switched == [(1, True)],
            str(appliance.switched),
        )
        check(
            "the recogniser was given the wake phrase and every command",
            bool(maker.made)
            and "okay home" in maker.made[-1]
            and "okay home turn off fan two" in maker.made[-1]
            and "switch on light one" in maker.made[-1],
        )

        appliance.switched.clear()
        say(appliance, 2)
        settle(appliance, voice)
        check(
            "a command without the wake phrase does nothing",
            appliance.switched == [],
            str(appliance.switched),
        )

        say(appliance, 3)
        settle(appliance, voice)
        say(appliance, 4)
        settle(appliance, voice)
        check(
            "the wake phrase alone, then the command, switches",
            appliance.switched == [(3, False)],
            str(appliance.switched),
        )

        appliance.switched.clear()
        say(appliance, 4)
        settle(appliance, voice)
        check(
            "the wake phrase counts for one command only",
            appliance.switched == [],
        )

        say(appliance, 3)
        settle(appliance, voice)
        clock.now += 30
        say(appliance, 4)
        settle(appliance, voice)
        check(
            "a command long after the wake phrase does nothing",
            appliance.switched == [],
        )

        say(appliance, 5)
        settle(appliance, voice)
        check(
            "a command inside other talk is heard",
            appliance.switched == [(4, True)],
            str(appliance.switched),
        )

        appliance.switched.clear()
        say(appliance, 6)
        settle(appliance, voice)
        check("talk that is no command does nothing", appliance.switched == [])

        say(plain, 1)
        settle(plain, voice)
        check(
            "a plain microphone module is not listened to",
            voice.status()["listening_to"] == ["esp32-switch-test"]
            and plain.asked == [],
        )

        appliance.switched.clear()
        say(appliance, 9)
        settle(appliance, voice)
        say(appliance, 4)
        settle(appliance, voice)
        check(
            "two commands in one breath are both done, and a wake phrase at the end counts",
            appliance.switched == [(2, True), (4, False), (3, False)],
            str(appliance.switched),
        )

        heard = voice.status()["heard"]
        check(
            "the heard commands are remembered, newest first",
            len(heard) == 6
            and heard[0]["heard"] == "turn off fan one"
            and heard[0]["output"] == 3
            and heard[0]["result"] == "done"
            and heard[-1]["heard"] == "switch on light one",
            str(heard),
        )

        print("The page")

        passphrases = PassphraseService(
            work / "mic_passphrase.json", label="Microphone"
        )
        passphrases.set_first(PASSPHRASE)

        app = FastAPI()
        app.include_router(mics.router)
        app.include_router(appliance_routes.router)
        app.state.mic_settings_service = settings_service
        app.state.mic_passphrase_service = passphrases
        app.state.mic_receiver_service = receiver
        app.state.voice_service = voice
        client = Client(app)
        clients.append(client)
        key = {"X-Mics-Passphrase": quote(PASSPHRASE)}

        check(
            "every new address asks for the passphrase of the tab",
            client.get("/api/mics/voice").status_code == 401
            and client.post(
                "/api/mics/modules/esp32-switch-test/outputs/1",
                json={"on": True},
            ).status_code == 401
            and client.put(
                "/api/mics/modules/esp32-switch-test",
                json={"output_names": ["a", "b", "c", "d"]},
            ).status_code == 401,
        )

        appliance.switched.clear()
        answer = client.post(
            "/api/mics/modules/esp32-switch-test/outputs/2",
            json={"on": True},
            headers=key,
        )
        check(
            "the button's address switches the output",
            answer.status_code == 200
            and wait_for(
                lambda: (appliance.take_settings() or True)
                and appliance.switched == [(2, True)]
            ),
            f"{answer.status_code} {appliance.switched}",
        )
        check(
            "an output that is not there, and an unknown module, are refused",
            client.post(
                "/api/mics/modules/esp32-switch-test/outputs/9",
                json={"on": True},
                headers=key,
            ).status_code == 409
            and client.post(
                "/api/mics/modules/esp32-nobody/outputs/1",
                json={"on": True},
                headers=key,
            ).status_code == 404,
        )

        answer = client.put(
            "/api/mics/modules/esp32-switch-test",
            json={
                "name": "Bedroom",
                "enabled": True,
                "output_names": ["Lamp", "light two", "fan one", "fan  two"],
            },
            headers=key,
        )
        check(
            "an output can be renamed, tidied to small letters",
            answer.status_code == 200
            and settings_service.get().module("esp32-switch-test").output_names
            == ["lamp", "light two", "fan one", "fan two"],
            answer.text[:200],
        )

        appliance.switched.clear()
        say(appliance, 7)
        settle(appliance, voice)
        say(appliance, 8)
        settle(appliance, voice)
        check(
            "the new name is heard at once and the old one no more",
            appliance.switched == [(1, True)],
            str(appliance.switched),
        )

        check(
            "a name the recogniser does not know is refused",
            client.put(
                "/api/mics/modules/esp32-switch-test",
                json={
                    "name": "Bedroom",
                    "enabled": True,
                    "output_names": ["tubelight", "light two", "fan one", "fan two"],
                },
                headers=key,
            ).status_code == 422
            and settings_service.get().module("esp32-switch-test").output_names[0]
            == "lamp",
        )
        check(
            "so are too few names, the same name twice, and a name with digits",
            all(
                client.put(
                    "/api/mics/modules/esp32-switch-test",
                    json={"name": "", "enabled": True, "output_names": names},
                    headers=key,
                ).status_code == 422
                for names in (
                    ["lamp", "fan one"],
                    ["lamp", "lamp", "fan one", "fan two"],
                    ["light 1", "light two", "fan one", "fan two"],
                )
            ),
        )

        general = {
            "enabled": True,
            "keep_minutes": 120,
            "ram_limit_mb": 120,
            "opus_bitrate_kbps": 32,
        }
        app.state.mic_store_service = _NoStore()

        check(
            "a wake phrase the recogniser does not know is refused",
            client.put(
                "/api/mics/settings",
                json={**general, "wake_phrase": "hey visd"},
                headers=key,
            ).status_code == 422
            and settings_service.get().wake_phrase == "okay home",
        )
        answer = client.put(
            "/api/mics/settings",
            json={**general, "wake_phrase": "Hello  Home"},
            headers=key,
        )
        check(
            "a wake phrase of plain words is taken",
            answer.status_code == 200
            and settings_service.get().wake_phrase == "hello home",
            answer.text[:200],
        )
        check(
            "saving the other settings leaves the voice settings alone",
            client.put(
                "/api/mics/settings", json=general, headers=key
            ).status_code == 200
            and settings_service.get().wake_phrase == "hello home"
            and settings_service.get().voice_enabled is True,
        )

        appliance.switched.clear()
        say(appliance, 8)
        settle(appliance, voice)
        check(
            "the old wake phrase is no longer heard",
            appliance.switched == [],
            str(appliance.switched),
        )

        answer = client.get("/api/mics/voice", headers=key).json()
        check(
            "the page is told the state and the heard commands",
            answer["enabled"] is True
            and answer["available"] is True
            and answer["wake_phrase"] == "hello home"
            and len(answer["heard"]) >= 4,
            str(answer)[:200],
        )

        print("The Smart Switches tab")

        # Words that would tell of the rest of a module.
        hidden = (
            "mic", "sound", "record", "listen", "stored", "passphrase",
            "keep_minutes", "opus", "ram_limit",
        )

        def tells(text: str) -> list[str]:
            return [word for word in hidden if word in text.lower()]

        answer = client.get("/api/appliance")
        told = answer.json()
        check(
            "the tab is open, and shows the module that switches things only",
            answer.status_code == 200
            and [board["id"] for board in told["boards"]]
            == ["esp32-switch-test"],
            answer.text[:200],
        )
        board = told["boards"][0]
        check(
            "with its outputs, their names and states, and the wall switches",
            board["name"] == "Bedroom"
            and board["connected"] is True
            and board["output_names"]
            == ["lamp", "light two", "fan one", "fan two"]
            and len(board["output_states"]) == 4
            and len(board["switch_states"]) == 4,
            str(board),
        )
        check(
            "and the voice settings and the heard commands",
            told["settings"]
            == {
                "voice_enabled": True,
                "wake_phrase": "hello home",
                "voice_cloud_enabled": True,
            }
            and told["voice"]["available"] is True
            and len(told["voice"]["heard"]) >= 4,
            str(told["settings"]),
        )
        check(
            "nothing in it tells of the rest: no other module, no such word",
            "esp32-mic-plain" not in answer.text and not tells(answer.text),
            str(tells(answer.text)),
        )

        appliance.switched.clear()
        answer = client.post(
            "/api/appliance/esp32-switch-test/outputs/3", json={"on": True}
        )
        check(
            "its button switches the output, without any password",
            answer.status_code == 200
            and wait_for(
                lambda: (appliance.take_settings() or True)
                and appliance.switched == [(3, True)]
            ),
            f"{answer.status_code} {appliance.switched}",
        )
        check(
            "an output that is not there is refused",
            client.post(
                "/api/appliance/esp32-switch-test/outputs/9", json={"on": True}
            ).status_code == 409,
        )

        strangers = [
            client.post(
                "/api/appliance/esp32-mic-plain/outputs/1", json={"on": True}
            ),
            client.post(
                "/api/appliance/esp32-nobody/outputs/1", json={"on": True}
            ),
            client.put(
                "/api/appliance/esp32-mic-plain/names", json={"output_names": []}
            ),
            client.put(
                "/api/appliance/esp32-nobody/names", json={"output_names": []}
            ),
        ]
        check(
            "a module that switches nothing counts as unknown, like one "
            "that does not exist",
            all(answer.status_code == 404 for answer in strangers)
            and strangers[0].text.replace("esp32-mic-plain", "esp32-nobody")
            == strangers[1].text,
            str([answer.status_code for answer in strangers]),
        )

        answer = client.put(
            "/api/appliance/esp32-switch-test/names",
            json={
                "output_names": ["Kitchen Lamp", "light two", "fan one", "fan  two"]
            },
        )
        kept = settings_service.get().module("esp32-switch-test")
        check(
            "the names can be changed there, and the rest of the module stays",
            answer.status_code == 200
            and kept.output_names
            == ["kitchen lamp", "light two", "fan one", "fan two"]
            and kept.name == "Bedroom"
            and kept.enabled is True
            and answer.json()["boards"][0]["output_names"][0] == "kitchen lamp",
            answer.text[:200],
        )

        refusals = [
            client.put(
                "/api/appliance/esp32-switch-test/names",
                json={"output_names": names},
            )
            for names in (
                ["tubelight", "light two", "fan one", "fan two"],
                ["lamp", "fan one"],
                ["lamp", "lamp", "fan one", "fan two"],
                ["light 1", "light two", "fan one", "fan two"],
            )
        ] + [
            client.put("/api/appliance/voice", json={"wake_phrase": phrase})
            for phrase in ("hey visd", "home 2", "")
        ]
        check(
            "names and a wake phrase that cannot be are refused, and "
            "nothing is changed",
            all(answer.status_code == 422 for answer in refusals)
            and settings_service.get().module("esp32-switch-test").output_names[0]
            == "kitchen lamp"
            and settings_service.get().wake_phrase == "hello home",
            str([answer.status_code for answer in refusals]),
        )
        check(
            "the refusals tell nothing of the rest either",
            # A refusal repeats the name it was asked about.
            not any(
                tells(answer.text.replace("esp32-mic-plain", ""))
                for answer in refusals + strangers
            ),
            str([answer.text for answer in refusals if tells(answer.text)]),
        )

        answer = client.put(
            "/api/appliance/voice", json={"wake_phrase": "Okay  Home"}
        )
        check(
            "the wake phrase can be changed there",
            answer.status_code == 200
            and settings_service.get().wake_phrase == "okay home"
            and answer.json()["settings"]["wake_phrase"] == "okay home",
            answer.text[:200],
        )
        answer = client.put(
            "/api/appliance/voice", json={"voice_cloud_enabled": False}
        )
        now = settings_service.get()
        check(
            "one voice setting is saved without touching the others",
            answer.status_code == 200
            and now.voice_cloud_enabled is False
            and now.voice_enabled is True
            and now.wake_phrase == "okay home"
            and now.keep_minutes == 120
            and now.enabled is True,
            answer.text[:200],
        )
        check(
            "without the cloud part the key's address says so, in plain words",
            client.put(
                "/api/appliance/voice/key", json={"key": "x"}
            ).status_code == 503,
        )

        # As it was before this part, for the checks that follow.
        client.put(
            "/api/appliance/voice",
            json={"wake_phrase": "hello home", "voice_cloud_enabled": True},
        )
        client.put(
            "/api/appliance/esp32-switch-test/names",
            json={"output_names": ["lamp", "light two", "fan one", "fan two"]},
        )
        check(
            "the Over tab still shows and saves the same things",
            client.get("/api/mics/voice", headers=key).json()["wake_phrase"]
            == "hello home"
            and settings_service.get().module("esp32-switch-test").output_names[0]
            == "lamp",
        )

        print("Switched off, or without the recogniser")

        client.put(
            "/api/mics/settings",
            json={**general, "wake_phrase": "okay home", "voice_enabled": False},
            headers=key,
        )
        appliance.switched.clear()
        say(appliance, 8)
        settle(appliance, voice)
        check(
            "with voice switched off nothing is heard",
            appliance.switched == []
            and voice.status()["listening_to"] == [],
        )
        receiver.set_output("esp32-switch-test", 4, False)
        check(
            "but the page's button still switches",
            wait_for(
                lambda: (appliance.take_settings() or True)
                and appliance.switched == [(4, False)]
            ),
        )

        maker.available = False
        client.put(
            "/api/mics/settings",
            json={**general, "voice_enabled": True},
            headers=key,
        )
        appliance.switched.clear()
        say(appliance, 8)
        settle(appliance, voice)
        state = voice.status()
        check(
            "without the recogniser nothing is heard, and the reason is told",
            appliance.switched == []
            and state["available"] is False
            and "missing" in (state["unavailable_reason"] or ""),
            str(state)[:200],
        )
        check(
            "and the microphones go on as before",
            entry("esp32-switch-test").get("connected") is True
            and entry("esp32-switch-test").get("recording") is True,
        )
        check(
            "names are then saved without asking the recogniser",
            client.put(
                "/api/mics/modules/esp32-switch-test",
                json={
                    "name": "Bedroom",
                    "enabled": True,
                    "output_names": ["tubelight", "light two", "fan one", "fan two"],
                },
                headers=key,
            ).status_code == 200,
        )

        print("The words")

        check(
            "every command has both ways to say it",
            command_phrases(["lamp"])
            == {
                "switch on lamp": (1, True),
                "turn on lamp": (1, True),
                "switch off lamp": (1, False),
                "turn off lamp": (1, False),
            },
        )
        check(
            "the words to be known are those of the phrase and the commands",
            spoken_words("okay home", ["fan one"])
            == ["fan", "home", "off", "okay", "on", "one", "switch", "turn"],
        )
    finally:
        for client in clients:
            client.close()

        appliance.close()
        plain.close()
        voice.stop()
        receiver.stop()


class _NoStore:
    def clean(self) -> None:
        pass


def _raises(action, kind: type[Exception] = Exception) -> bool:
    try:
        action()
    except kind:
        return True

    return False


if __name__ == "__main__":
    main()
