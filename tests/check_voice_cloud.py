"""
Check of the freely spoken voice commands: cutting a request out of a
module's sound (voice_clip.py), what is asked of the cloud service and
how its answer is read (voice_cloud.py), what VoiceService does with
both, and the address that takes the service's key.

Run on the development machine:

    uv run python tests/check_voice_cloud.py

Nothing on the Pi is touched and nothing is sent anywhere: a pretend
recogniser, a pretend cloud service and a pretend connection stand in.
The sound is made up too: loud stretches for speech, a faint steady
noise for the room. So what is checked is everything around the
service, not how well it understands speech; that was tried with the
real one (docs/decisions.md, tests/try_cloud_voice.py).

The checks: a request in one breath with the wake phrase is sent with
the wake phrase in front, one after a pause without it; nothing is
sent without the wake phrase, after the wake phrase alone, for a
knock, with the setting off or without a key; one of the fixed
sentences is acted on by the Pi and not sent; a request that goes on
too long is sent at its limit; the answer sets one output, a kind or
everything, or nothing; a service that fails changes nothing and says
why; the questions name every output and kind; an unsure answer does
nothing; the key is kept readable by its owner only, is tried before
it is saved, is never sent back, and its address is behind the
passphrase of the "Over" tab.
"""

import array
import base64
import io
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
import wave
from pathlib import Path
from urllib.parse import quote

import uvicorn
from fastapi import FastAPI

from home_automation.api.routes import appliance, mics
from home_automation.config.mic_settings import MicModuleConfig, MicSettings
from home_automation.services import passphrase_service as passphrase_module
from home_automation.services import voice_cloud
from home_automation.services.mic_settings_service import MicSettingsService
from home_automation.services.passphrase_service import PassphraseService
from home_automation.services.voice_clip import (
    FreeSpeech,
    SoundMemory,
    as_wav,
    louder,
)
from home_automation.services.voice_cloud import (
    CloudAnswer,
    CloudError,
    CloudKeyService,
    GeminiDecision,
    kinds,
    questions_for,
    read_answer,
)
from home_automation.services.voice_service import VoiceService


logging.getLogger("home_automation").setLevel(logging.CRITICAL)

API_PORT = 8396
PASSPHRASE = "a passphrase for the check"
MODULE = "esp32-switch-test"
NAMES = ["light one", "light two", "fan one", "fan two"]

# A module sends 16 ms at a time: 256 samples.
FRAME_SAMPLES = 256
FRAMES_A_SECOND = 62.5

WAKE = "okay home"
FIXED = "okay home switch on light one"

FAILED: list[str] = []


def check(what: str, passed: bool, detail: str = "") -> None:
    print(
        ("  ok    " if passed else "  FAIL  ")
        + what
        + (f"  [{detail}]" if detail and not passed else "")
    )

    if not passed:
        FAILED.append(what)


def wait_for(condition, seconds: float = 5.0) -> bool:
    end = time.monotonic() + seconds

    while time.monotonic() < end:
        if condition():
            return True

        time.sleep(0.02)

    return condition()


# ----------------------------------------------------------------------
# Made-up sound
# ----------------------------------------------------------------------

# The first sample of a frame may carry a note for the pretend
# recogniser, as a number no sound here ever has.
SAY_SO_FAR = 31000       # "so far I made out: the wake phrase"
SAY_FIXED_SO_FAR = 31001  # "so far I made out: a fixed sentence"
END_OF_STRETCH = 31002   # "the stretch has ended": the words so far


def frames(seconds: float, loud: bool, note: int | None = None) -> list[bytes]:
    """Sound of this length: loud like speech, or the room's faint
    noise. The note, if any, sits in the last frame."""

    height = 3000 if loud else 20
    count = round(seconds * FRAMES_A_SECOND)
    plain = array.array(
        "h", [height if index % 2 else -height for index in range(FRAME_SAMPLES)]
    )
    result = [plain.tobytes()] * count

    if note is not None:
        marked = array.array("h", plain)
        marked[0] = note
        result[-1] = marked.tobytes()

    return result


def speech(seconds: float, note: int | None = None) -> list[bytes]:
    return frames(seconds, True, note)


def quiet(seconds: float, note: int | None = None) -> list[bytes]:
    return frames(seconds, False, note)


def wake_phrase() -> list[bytes]:
    """The wake phrase being spoken; at its end the recogniser has
    made it out."""

    return speech(0.8, SAY_SO_FAR)


class PretendRecogniser:
    """Like the real one in what matters here: what it has made out so
    far can be asked at any time, and a stretch ends by itself after a
    second of quiet."""

    def __init__(self) -> None:
        self._so_far = ""
        self._quiet_frames = 0

    def accept(self, pcm: bytes) -> str | None:
        samples = array.array("h", pcm)

        for index in range(0, len(samples), FRAME_SAMPLES):
            note = samples[index]
            is_quiet = abs(samples[index + 1]) < 100
            self._quiet_frames = self._quiet_frames + 1 if is_quiet else 0

            if note == SAY_SO_FAR:
                self._so_far = WAKE
            elif note == SAY_FIXED_SO_FAR:
                self._so_far = FIXED
            elif note == END_OF_STRETCH or (
                self._so_far and self._quiet_frames >= FRAMES_A_SECOND
            ):
                ended, self._so_far = self._so_far, ""
                return ended

        return None

    def partial(self) -> str:
        return self._so_far


class PretendMaker:
    def make(self, phrases: list[str]):
        return PretendRecogniser()

    def unknown_words(self, words: list[str]) -> list[str]:
        return []


class PretendCloud:
    """Stands in for the service: remembers what it was asked and
    answers what the check tells it to."""

    def __init__(self, keys: CloudKeyService | None = None) -> None:
        self.keys = keys
        self.has_key = True
        self.asked: list[tuple[float, list[str]]] = []
        self.answer = CloudAnswer(
            actions=[(2, True)], understood="light two on", sure=0.95, seconds=0.8
        )
        self.fails: str | None = None
        self.checked: list[str] = []

    def ready(self) -> bool:
        return self.keys.is_set() if self.keys is not None else self.has_key

    def ask(self, wav: bytes, names: list[str]) -> CloudAnswer:
        with wave.open(io.BytesIO(wav)) as file:
            seconds = file.getnframes() / file.getframerate()

        self.asked.append((seconds, names))

        if self.fails:
            raise CloudError(self.fails)

        return self.answer

    def check(self, key: str) -> None:
        self.checked.append(key)

        if key.startswith("bad"):
            raise CloudError("The service does not take this key.")


class Room:
    """A VoiceService with one module that switches things, the pretend
    recogniser and the pretend service."""

    def __init__(self, cloud: PretendCloud | None, cloud_on: bool = True) -> None:
        self.cloud = cloud
        self.switched: list[tuple[int, bool]] = []
        self.settings = MicSettings(
            voice_cloud_enabled=cloud_on,
            modules=[MicModuleConfig(id=MODULE, output_names=NAMES)],
        )
        self.voice = VoiceService(
            self.settings,
            lambda module, number, on: self.switched.append((number, on)),
            PretendMaker(),
            cloud=cloud,
        )
        self.voice.start()

    def hear(self, *parts: list[bytes]) -> None:
        """Pass the sound on as a module would, and wait until all of
        it has been listened to and any request answered."""

        count = 0

        for part in parts:
            for frame in part:
                self.voice.take_sound(MODULE, frame)
                count += 1

                if count % 100 == 0:
                    wait_for(lambda: self.voice._frames.empty(), 5)

        wait_for(lambda: self.voice._frames.empty(), 5)
        time.sleep(0.1)
        wait_for(lambda: self.voice._asks.empty(), 5)
        time.sleep(0.1)

    def heard(self) -> list[dict]:
        return self.voice.status()["heard"]

    def close(self) -> None:
        self.voice.stop()


def near(value: float, wanted: float, by: float = 0.35) -> bool:
    return abs(value - wanted) <= by


# ----------------------------------------------------------------------
# A pretend connection to the service
# ----------------------------------------------------------------------

class PretendConnection:
    """Stands in for the HTTPS connection: remembers what was sent and
    answers what the check tells it to."""

    sent: list[dict] = []
    opened = 0
    answers: list = []

    def __init__(self, host: str, timeout: float = 0) -> None:
        type(self).opened += 1
        self.host = host

    def request(self, method, path, body=None, headers=None) -> None:
        planned = type(self).answers.pop(0) if type(self).answers else (200, None)

        if planned == "broken":
            raise ConnectionResetError("closed by the other side")

        type(self).sent.append(
            {
                "host": self.host,
                "method": method,
                "path": path,
                "body": json.loads(body),
                "headers": dict(headers or {}),
            }
        )
        self._planned = planned

    def getresponse(self):
        status, text = self._planned

        if text is None:
            text = json.dumps(
                {
                    "answers": {
                        "which": {"choice": "all_fan", "confidence": 0.97},
                        "action": {"choice": "off", "confidence": 0.99},
                    },
                    "usage": {"total_input_tokens": 600},
                }
            )

        return _Response(status, text)

    def close(self) -> None:
        pass


class _Response:
    def __init__(self, status: int, text: str) -> None:
        self.status = status
        self._text = text

    def read(self) -> bytes:
        return self._text.encode("utf-8")


# ----------------------------------------------------------------------
# The checks
# ----------------------------------------------------------------------

def check_cutting() -> None:
    print("Cutting a request out of the sound")

    memory = SoundMemory()

    for frame in quiet(2.0) + speech(0.5):
        memory.add(frame)

    check(
        "the room's quiet is judged from its quietest moments",
        near(memory.quiet_level(), 20, 2),
        str(memory.quiet_level()),
    )

    follow = FreeSpeech(memory)
    found = None

    for frame in speech(1.0) + quiet(1.0):
        memory.add(frame)
        found = found or follow.step(memory)

    check(
        "speech and then quiet is one request",
        isinstance(found, tuple)
        and near((found[1] - found[0]) / 32000, 1.2 + 1.0 + 0.3),
        str(found),
    )

    memory = SoundMemory()

    for frame in quiet(1.0):
        memory.add(frame)

    follow = FreeSpeech(memory)
    found = None

    for frame in quiet(9.0):
        memory.add(frame)
        found = found or follow.step(memory)

    check("nobody speaking in time ends the waiting", found == FreeSpeech.GONE)

    faint = array.array("h", [40, -40] * 2000).tobytes()
    made = array.array("h", louder(faint))
    check(
        "a faint request is made louder, but only so far",
        max(made) == 1200
        and max(array.array("h", louder(array.array("h", [9000, -9000] * 50).tobytes()))) == 20000
        and louder(b"") == b"",
        str(max(made)),
    )

    with wave.open(io.BytesIO(as_wav(faint))) as file:
        check(
            "it is sent as a WAV file of 16000 a second, one channel",
            file.getframerate() == 16000
            and file.getnchannels() == 1
            and file.getsampwidth() == 2
            and file.getnframes() == 4000,
        )


def check_listening() -> None:
    print("What is sent to the service, and what not")

    cloud = PretendCloud()
    room = Room(cloud)

    try:
        room.hear(quiet(1.5), wake_phrase(), speech(1.5), quiet(1.5))
        check(
            "a request in one breath with the wake phrase is sent once",
            len(cloud.asked) == 1 and cloud.asked[0][1] == NAMES,
            str(cloud.asked),
        )
        check(
            "with the wake phrase in front, and no more than the request",
            bool(cloud.asked) and near(cloud.asked[0][0], 1.2 + 1.5 + 0.3),
            str(cloud.asked),
        )
        check(
            "the answer sets the output",
            room.switched == [(2, True)],
            str(room.switched),
        )
        line = room.heard()[0] if room.heard() else {}
        check(
            "and the page is told what was understood, how sure and how fast",
            line.get("heard") == "light two on"
            and line.get("by") == "cloud"
            and line.get("result") == "done"
            and line.get("sure") == 0.95
            and line.get("answer_seconds") == 0.8
            and near(line.get("sound_seconds", 0), 3.0),
            str(line),
        )

        cloud.asked.clear()
        room.switched.clear()
        room.hear(wake_phrase(), quiet(3.0), speech(1.2), quiet(1.5))
        check(
            "a request after a pause is sent without the pause",
            len(cloud.asked) == 1 and near(cloud.asked[0][0], 0.4 + 1.2 + 0.3),
            str(cloud.asked),
        )

        cloud.asked.clear()
        room.hear(speech(2.0), quiet(1.5))
        check(
            "without the wake phrase nothing is sent",
            cloud.asked == [],
            str(cloud.asked),
        )

        room.hear(wake_phrase(), quiet(10.0))
        check("nor after the wake phrase alone", cloud.asked == [])

        room.hear(speech(2.0), quiet(1.5))
        check("and the wake phrase does not count for ever", cloud.asked == [])

        room.hear(wake_phrase(), quiet(2.0), speech(0.1), quiet(2.0))
        check("a knock is not a request", cloud.asked == [])
        room.hear(speech(1.0), quiet(1.5))
        check(
            "but the request that follows it in time still is",
            len(cloud.asked) == 1 and near(cloud.asked[0][0], 0.4 + 1.0 + 0.3),
            str(cloud.asked),
        )

        cloud.asked.clear()
        room.switched.clear()
        room.hear(wake_phrase(), speech(11.0), quiet(1.5))
        check(
            "a request that goes on and on is sent at its limit",
            len(cloud.asked) == 1 and near(cloud.asked[0][0], 1.2 + 8.0, 0.5),
            str(cloud.asked),
        )

        cloud.asked.clear()
        room.switched.clear()
        room.hear(
            quiet(1.0),
            speech(0.8, SAY_SO_FAR),
            speech(1.0, SAY_FIXED_SO_FAR),
            quiet(1.0, END_OF_STRETCH),
            quiet(1.0),
        )
        check(
            "a fixed sentence is acted on by the Pi and not sent",
            cloud.asked == [] and room.switched == [(1, True)],
            f"{cloud.asked} {room.switched}",
        )
        check(
            "and the page shows it as heard on the Pi",
            room.heard()[0].get("heard") == "switch on light one"
            and "by" not in room.heard()[0],
            str(room.heard()[0]),
        )
    finally:
        room.close()

    print("What the answer does")

    cloud = PretendCloud()
    room = Room(cloud)

    try:
        cloud.answer = CloudAnswer(
            actions=[(1, False), (2, False), (3, False), (4, False)],
            understood="everything off",
            sure=0.9,
            seconds=0.7,
        )
        room.hear(quiet(1.0), wake_phrase(), speech(1.0), quiet(1.5))
        check(
            "\"everything off\" sets every output",
            room.switched == [(1, False), (2, False), (3, False), (4, False)],
            str(room.switched),
        )

        room.switched.clear()
        cloud.answer = CloudAnswer(sure=0.99, seconds=0.7)
        room.hear(wake_phrase(), speech(1.0), quiet(1.5))
        check(
            "a request that is no command sets nothing and is shown so",
            room.switched == []
            and room.heard()[0].get("result") == "no command",
            str(room.heard()[0]),
        )

        cloud.fails = "The service could not be reached: no internet"
        room.hear(wake_phrase(), speech(1.0), quiet(1.5))
        state = room.voice.status()
        check(
            "a service that fails sets nothing, and the reason is told",
            room.switched == []
            and "could not be reached" in room.heard()[0].get("result", "")
            and "could not be reached" in (state["cloud"]["last_error"] or ""),
            str(room.heard()[0]),
        )

        cloud.fails = None
        cloud.answer = CloudAnswer(
            actions=[(3, True)], understood="fan one on", sure=0.9, seconds=0.7
        )
        room.hear(wake_phrase(), speech(1.0), quiet(1.5))
        check(
            "the next request goes through again and the error is gone",
            room.switched == [(3, True)]
            and room.voice.status()["cloud"]["last_error"] is None,
        )

        check(
            "the heard requests are counted, and the fixed sentences go on",
            room.voice.status()["cloud"]["asked"] == 3
            and room.voice.status()["available"] is True,
            str(room.voice.status()["cloud"]),
        )
    finally:
        room.close()

    print("Switched off, or without a key")

    cloud = PretendCloud()
    room = Room(cloud, cloud_on=False)

    try:
        room.hear(quiet(1.0), wake_phrase(), speech(1.5), quiet(1.5))
        check(
            "with free speech switched off nothing is sent",
            cloud.asked == [] and room.voice.status()["cloud"]["enabled"] is False,
        )

        switched_on = room.settings.model_copy(deep=True)
        switched_on.voice_cloud_enabled = True
        room.voice.apply_settings(switched_on)
        room.hear(wake_phrase(), speech(1.5), quiet(1.5))
        check("switched on in the page, the next one is sent", len(cloud.asked) == 1)

        cloud.asked.clear()
        cloud.has_key = False
        room.hear(wake_phrase(), speech(1.5), quiet(1.5))
        check(
            "without a key nothing is sent",
            cloud.asked == []
            and room.voice.status()["cloud"]["key_set"] is False,
        )

        room.hear(
            speech(0.8, SAY_SO_FAR),
            speech(1.0, SAY_FIXED_SO_FAR),
            quiet(1.0, END_OF_STRETCH),
            quiet(0.5),
        )
        check(
            "the fixed sentences work all the same",
            room.switched[-1:] == [(1, True)],
            str(room.switched),
        )
    finally:
        room.close()

    room = Room(None)

    try:
        room.hear(quiet(1.0), wake_phrase(), speech(1.5), quiet(1.5))
        check(
            "without the service at all the listening goes on as before",
            room.voice.status()["cloud"]["key_set"] is False
            and room.voice.status()["available"] is True,
        )
    finally:
        room.close()


def check_questions() -> None:
    print("What the service is asked, and how its answer is read")

    asked = questions_for(NAMES)
    which = asked["which"]["criteria"]
    check(
        "every output, every kind, everything and \"other\" are options",
        sorted(which)
        == sorted(
            [
                "light_one", "light_two", "fan_one", "fan_two",
                "all_light", "all_fan", "everything", "other",
            ]
        )
        and sorted(asked["action"]["criteria"]) == ["off", "on", "other"],
        str(sorted(which)),
    )
    check(
        "an output is described by its name and the other ways to say it",
        "light two" in which["light_two"]
        and "the second light" in which["light_two"]
        and "batti" in which["light_two"]
        and "the first fan" in which["fan_one"],
        which["light_two"],
    )
    check(
        "the kinds come from the names",
        kinds(NAMES) == {"light": [1, 2], "fan": [3, 4]}
        and kinds(["tube light", "night bulb", "ceiling fan", "table fan"])
        == {"fan": [3, 4]}
        and kinds(["light one", "light two"]) == {},
    )

    def reading(which_choice, which_sure, action_choice, action_sure):
        return read_answer(
            {
                "which": {"choice": which_choice, "confidence": which_sure},
                "action": {"choice": action_choice, "confidence": action_sure},
            },
            NAMES,
        )

    one = reading("light_two", 0.97, "on", 0.99)
    check(
        "one output",
        one.actions == [(2, True)]
        and one.understood == "light two on"
        and one.sure == 0.97,
        str(one),
    )
    kind = reading("all_fan", 0.9, "off", 0.95)
    check(
        "a kind",
        kind.actions == [(3, False), (4, False)]
        and kind.understood == "all fans off",
        str(kind),
    )
    check(
        "everything",
        reading("everything", 0.9, "on", 0.9).actions
        == [(1, True), (2, True), (3, True), (4, True)],
    )
    check(
        "\"other\" in either answer does nothing",
        reading("other", 0.99, "off", 0.99).actions == []
        and reading("fan_one", 0.99, "other", 0.99).actions == [],
    )
    check(
        "an answer the service is not sure of does nothing",
        reading("fan_one", 0.55, "on", 0.99).actions == []
        and reading("fan_one", 0.99, "on", 0.55).actions == []
        and reading("fan_one", 0.61, "on", 0.61).actions == [(3, True)],
    )
    check(
        "an option that was never offered does nothing",
        reading("socket_nine", 0.99, "on", 0.99).actions == []
        and reading("all_socket", 0.99, "on", 0.99).actions == [],
    )

    try:
        read_answer({"which": {}}, NAMES)
        unreadable = False
    except CloudError:
        unreadable = True

    check("an answer that cannot be read is an error, not a command", unreadable)


def check_service(work: Path) -> None:
    print("The key, and the call itself")

    key_file = work / "runtime" / "voice_cloud_key.json"
    keys = CloudKeyService(key_file)
    check("at first there is no key", keys.get() is None and not keys.is_set())

    keys.save("a-made-up-key-123")
    check(
        "a saved key is kept readable by its owner only",
        keys.get() == "a-made-up-key-123"
        and stat.S_IMODE(key_file.stat().st_mode) == 0o600,
        oct(stat.S_IMODE(key_file.stat().st_mode)),
    )
    keys.remove()
    check("and can be taken away", keys.get() is None and not key_file.exists())

    key_file.write_text("not json", encoding="utf-8")
    check("a damaged key file counts as no key", keys.get() is None)
    keys.save("a-made-up-key-123")

    real = voice_cloud.http.client.HTTPSConnection
    voice_cloud.http.client.HTTPSConnection = PretendConnection

    try:
        service = GeminiDecision(keys)
        wav = as_wav(b"\x01\x00" * 16000)
        answer = service.ask(wav, NAMES)
        sent = PretendConnection.sent[-1]
        check(
            "the request goes to the Decisions address with the key in a header",
            sent["host"] == "generativelanguage.googleapis.com"
            and sent["path"] == "/v1beta/decisions"
            and sent["method"] == "POST"
            and sent["headers"].get("x-goog-api-key") == "a-made-up-key-123"
            and "a-made-up-key-123" not in json.dumps(sent["body"]),
        )
        check(
            "it carries the sound and the two questions",
            sent["body"]["model"] == "gemini-decision-2"
            and sent["body"]["input"][0]["type"] == "audio"
            and sent["body"]["input"][0]["mime_type"] == "audio/wav"
            and base64.b64decode(sent["body"]["input"][0]["data"]) == wav
            and sorted(sent["body"]["questions"]) == ["action", "which"],
        )
        check(
            "the answer is read",
            answer.actions == [(3, False), (4, False)]
            and answer.understood == "all fans off",
            str(answer),
        )

        service.ask(wav, NAMES)
        check("the connection is kept open for the next request", PretendConnection.opened == 1)

        PretendConnection.answers = ["broken"]
        service.ask(wav, NAMES)
        check(
            "a connection the other side closed is opened again, once",
            PretendConnection.opened == 2,
            str(PretendConnection.opened),
        )

        def refused(status: int, text: str) -> str:
            PretendConnection.answers = [(status, text)]

            try:
                service.ask(wav, NAMES)
            except CloudError as error:
                return str(error)

            return ""

        said = refused(
            400, json.dumps({"error": {"message": "API key not valid."}})
        )
        check(
            "a key the service does not take is said so, without the key",
            "does not take this key" in said and "a-made-up-key" not in said,
            said,
        )
        check(
            "a used-up free limit is said so",
            "free limit" in refused(429, "{}"),
        )
        check(
            "any other refusal is passed on",
            "error (500)" in refused(500, "not json"),
        )

        PretendConnection.answers = [(200, "not json")]

        try:
            service.ask(wav, NAMES)
            unreadable = False
        except CloudError:
            unreadable = True

        check("an answer that is no answer is an error", unreadable)

        before = len(PretendConnection.sent)
        stopped = ""

        for _ in range(40):
            try:
                service.ask(wav, NAMES)
            except CloudError as error:
                stopped = str(error)
                break

        check(
            "never more than 20 requests in a minute",
            "Too many" in stopped
            and len(PretendConnection.sent) - before <= voice_cloud.ASKS_A_MINUTE,
            f"{stopped} {len(PretendConnection.sent) - before}",
        )

        PretendConnection.answers = [
            (400, json.dumps({"error": {"message": "API key not valid."}}))
        ]

        try:
            GeminiDecision(keys).check("bad-key")
            taken = True
        except CloudError:
            taken = False

        tried = PretendConnection.sent[-1]
        check(
            "a new key is tried with a small question, without any sound",
            not taken
            and tried["headers"].get("x-goog-api-key") == "bad-key"
            and isinstance(tried["body"]["input"], str),
        )

        keys.remove()

        try:
            service.ask(wav, NAMES)
            asked_without = True
        except CloudError:
            asked_without = False

        check(
            "without a key the service is not asked",
            not asked_without and not service.ready(),
        )
    finally:
        voice_cloud.http.client.HTTPSConnection = real


class Answer:
    def __init__(self, status_code: int, text: str) -> None:
        self.status_code = status_code
        self.text = text

    def json(self):
        return json.loads(self.text)


def call(method: str, path: str, body=None, headers=None) -> Answer:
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


class _Quiet:
    """Stands in for the services the settings address also tells."""

    def apply_settings(self, settings) -> None:
        self.applied = settings

    def clean(self) -> None:
        pass

    def status(self) -> dict:
        return {"modules": []}


def check_page(work: Path) -> None:
    print("The page")

    passphrase_module.PBKDF2_ITERATIONS = 1000
    settings_service = MicSettingsService(work / "mics.json")
    passphrases = PassphraseService(work / "mic_passphrase.json", label="Microphone")
    passphrases.set_first(PASSPHRASE)
    keys = CloudKeyService(work / "runtime" / "voice_cloud_key.json")
    keys.remove()
    cloud = PretendCloud(keys)
    voice = VoiceService(
        settings_service.get(), lambda *_: None, PretendMaker(), cloud=cloud
    )
    receiver = _Quiet()

    app = FastAPI()
    app.include_router(mics.router)
    app.include_router(appliance.router)
    app.state.mic_settings_service = settings_service
    app.state.mic_passphrase_service = passphrases
    app.state.mic_receiver_service = receiver
    app.state.mic_store_service = _Quiet()
    app.state.voice_service = voice
    app.state.voice_cloud = cloud
    app.state.voice_cloud_keys = keys

    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=API_PORT, log_level="error")
    )
    threading.Thread(target=server.run, daemon=True).start()
    wait_for(lambda: server.started, 10)
    key = {"X-Mics-Passphrase": quote(PASSPHRASE)}

    try:
        check(
            "the key's address asks for the passphrase of the tab",
            call("PUT", "/api/mics/voice/key", {"key": "x"}).status_code == 401
            and cloud.checked == [],
        )

        answer = call("PUT", "/api/mics/voice/key", {"key": "bad-one"}, key)
        check(
            "a key the service does not take is refused and not saved",
            answer.status_code == 422
            and "does not take" in answer.text
            and not keys.is_set(),
            answer.text[:200],
        )

        answer = call(
            "PUT", "/api/mics/voice/key", {"key": "  a-good-key-456 "}, key
        )
        check(
            "a key the service takes is saved",
            answer.status_code == 200
            and keys.get() == "a-good-key-456"
            and answer.json()["cloud"]["key_set"] is True,
            answer.text[:200],
        )
        check(
            "the key is never sent back to the page",
            "a-good-key-456" not in answer.text
            and "a-good-key-456" not in call("GET", "/api/mics/voice", None, key).text
            and "a-good-key-456" not in call("GET", "/api/mics/settings", None, key).text,
        )

        general = {
            "enabled": True,
            "keep_minutes": 120,
            "ram_limit_mb": 120,
            "opus_bitrate_kbps": 32,
        }
        answer = call(
            "PUT",
            "/api/mics/settings",
            {**general, "voice_cloud_enabled": False},
            key,
        )
        check(
            "free speech can be switched off in the page",
            answer.status_code == 200
            and settings_service.get().voice_cloud_enabled is False
            and settings_service.get().voice_enabled is True,
            answer.text[:200],
        )
        check(
            "saving the other settings leaves it as it is",
            call("PUT", "/api/mics/settings", general, key).status_code == 200
            and settings_service.get().voice_cloud_enabled is False,
        )

        answer = call("PUT", "/api/mics/voice/key", {"key": ""}, key)
        check(
            "an empty key takes the key away",
            answer.status_code == 200
            and not keys.is_set()
            and answer.json()["cloud"]["key_set"] is False,
        )

        # The Smart Switches tab gives the key without any password.
        answer = call("PUT", "/api/appliance/voice/key", {"key": "bad-two"})
        check(
            "in the Smart Switches tab a refused key is not saved either",
            answer.status_code == 422 and not keys.is_set(),
            answer.text[:200],
        )
        answer = call("PUT", "/api/appliance/voice/key", {"key": "a-good-key-789"})
        check(
            "a good key is saved there without a password",
            answer.status_code == 200
            and keys.get() == "a-good-key-789"
            and answer.json()["voice"]["cloud"]["key_set"] is True,
            answer.text[:200],
        )
        check(
            "and that tab never sends the key back either",
            "a-good-key-789" not in answer.text
            and "a-good-key-789" not in call("GET", "/api/appliance").text,
        )
        answer = call("PUT", "/api/appliance/voice/key", {"key": ""})
        check(
            "an empty key takes it away there too",
            answer.status_code == 200 and not keys.is_set(),
        )
    finally:
        server.should_exit = True


def main() -> None:
    work = Path(tempfile.mkdtemp(prefix="check_voice_cloud_"))

    try:
        check_cutting()
        check_listening()
        check_questions()
        check_service(work)
        check_page(work)
    finally:
        shutil.rmtree(work, ignore_errors=True)

    print()

    if FAILED:
        print(f"{len(FAILED)} check(s) failed:")

        for what in FAILED:
            print("  " + what)

        sys.exit(1)

    print("All checks passed.")


if __name__ == "__main__":
    main()
