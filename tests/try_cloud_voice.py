"""
Trial of a cloud service for freely spoken commands, before anything is
built for the Pi: Google's Gemini Decision 2 (Decisions API), which is
sent a short sound and a list of options and answers with the option
that was meant.

Run on the development machine:

    uv run python tests/try_cloud_voice.py make
    uv run python tests/try_cloud_voice.py run
    uv run python tests/try_cloud_voice.py run path/to/folder

"make" writes test sentences as sound files with the Mac's own voices
(English, Hindi and mixed) into runtime/voice_trial/computer, with a
list of what each should be understood as. "run" sends every sound of
a folder to the service and prints what came back, how sure it was and
how long it took, then the totals per language and the delay.

A folder of real recordings works the same way: put the sound files in
it (any format ffmpeg reads) and a file expected.json beside them,
{"file name": "option"}, for example {"01.wav": "light_one_on"}. A
file that is not in the list is sent too and only shown.

The key of the service is read from runtime/gemini_api_key.txt, which
git ignores. It is never printed. The sounds are sent to Google; on the
free tier Google may use them to improve its products
(docs/decisions.md, "Free cloud services looked at").

Nothing here touches the Pi or the backend.
"""

import base64
import http.client
import json
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path


REPOSITORY = Path(__file__).resolve().parent.parent
KEY_FILE = REPOSITORY / "runtime" / "gemini_api_key.txt"
TRIAL_FOLDER = REPOSITORY / "runtime" / "voice_trial"

HOST = "generativelanguage.googleapis.com"
PATH = "/v1beta/decisions"
MODEL = "gemini-decision-2"

# The outputs as the appliance has them today.
OUTPUT_NAMES = ["light one", "light two", "fan one", "fan two"]

INSTRUCTIONS = (
    "The audio is one short sentence spoken to a home switch box, in "
    "English, in Hindi or in a mix of both. The box controls "
    + ", ".join(OUTPUT_NAMES)
    + ". Which action does the speaker ask for?"
)
OTHER = "other"

# A pick the service is less sure of than this would be ignored.
SURE_ENOUGH = 0.7

ENGLISH_VOICE = "Rishi"
HINDI_VOICE = "Lekha"

# (group, voice, sentence, what it means)
SENTENCES = [
    ("english", ENGLISH_VOICE, "put the first light on", "light_one_on"),
    ("english", ENGLISH_VOICE, "can you switch off light two please", "light_two_off"),
    ("english", ENGLISH_VOICE, "fan one off", "fan_one_off"),
    ("english", ENGLISH_VOICE, "start the second fan", "fan_two_on"),
    ("english", ENGLISH_VOICE, "I do not need light one any more", "light_one_off"),
    ("english", ENGLISH_VOICE, "it is too dark here, light two on", "light_two_on"),
    ("english", ENGLISH_VOICE, "stop fan two", "fan_two_off"),
    ("english", ENGLISH_VOICE, "please turn on the first fan", "fan_one_on"),
    ("hindi", HINDI_VOICE, "पहली लाइट चालू करो", "light_one_on"),
    ("hindi", HINDI_VOICE, "दूसरी लाइट बंद कर दो", "light_two_off"),
    ("hindi", HINDI_VOICE, "पहला पंखा चला दो", "fan_one_on"),
    ("hindi", HINDI_VOICE, "दूसरा पंखा बंद करो", "fan_two_off"),
    ("hindi", HINDI_VOICE, "पहली बत्ती बुझा दो", "light_one_off"),
    ("hindi", HINDI_VOICE, "दूसरी बत्ती जला दो", "light_two_on"),
    ("hindi", HINDI_VOICE, "पंखा नंबर एक बंद कर दो", "fan_one_off"),
    ("hindi", HINDI_VOICE, "पंखा नंबर दो चालू कर दो", "fan_two_on"),
    ("mixed", HINDI_VOICE, "light one on करो", "light_one_on"),
    ("mixed", HINDI_VOICE, "fan two बंद कर दो", "fan_two_off"),
    ("mixed", HINDI_VOICE, "दूसरी light off कर दो", "light_two_off"),
    ("mixed", HINDI_VOICE, "first fan चालू करो please", "fan_one_on"),
    ("mixed", HINDI_VOICE, "light two जला दो", "light_two_on"),
    ("mixed", HINDI_VOICE, "fan one को off करो", "fan_one_off"),
    ("no command", ENGLISH_VOICE, "what is the time now", OTHER),
    ("no command", ENGLISH_VOICE, "the weather is nice today", OTHER),
    ("no command", ENGLISH_VOICE, "call me tomorrow morning", OTHER),
    ("no command", HINDI_VOICE, "आज खाने में क्या बना है", OTHER),
    ("no command", HINDI_VOICE, "कल सुबह जल्दी उठना है", OTHER),
    ("no command", ENGLISH_VOICE, "the light of the sun is strong today", OTHER),
]


def options() -> dict[str, str]:
    """Every action that can be asked for, with its description."""

    choices: dict[str, str] = {}

    for name in OUTPUT_NAMES:
        key = name.replace(" ", "_")
        called = _also_called(name)
        choices[f"{key}_on"] = (
            f"Switch {name} ON ({called}): turn on, start, light up, "
            "chalu, jala do, chala do."
        )
        choices[f"{key}_off"] = (
            f"Switch {name} OFF ({called}): turn off, stop, not needed, "
            "band, bujha do."
        )

    choices[OTHER] = (
        "Anything else: no request to switch one of these on or off, "
        "other talk, or no speech at all."
    )

    return choices


# How a number at the end of a name is also said.
COUNTED = {
    "one": "the first {thing}, {thing} number 1, pehla, pehli",
    "two": "the second {thing}, {thing} number 2, doosra, doosri",
    "three": "the third {thing}, {thing} number 3, teesra, teesri",
    "four": "the fourth {thing}, {thing} number 4, chautha, chauthi",
}


def _also_called(name: str) -> str:
    thing, _, number = name.rpartition(" ")

    if thing and number in COUNTED:
        return "also called " + COUNTED[number].format(thing=thing)

    return f"the {name}"


def make() -> None:
    """Write the test sentences as sound, in the Mac's own voices."""

    if shutil.which("say") is None:
        raise SystemExit("This needs the Mac's 'say' command.")

    folder = TRIAL_FOLDER / "computer"

    if folder.exists():
        shutil.rmtree(folder)

    folder.mkdir(parents=True)
    expected: dict[str, str] = {}
    groups: dict[str, str] = {}

    for number, (group, voice, sentence, meaning) in enumerate(SENTENCES, 1):
        name = f"{number:02d}_{group.replace(' ', '_')}.wav"
        subprocess.run(
            [
                "say", "-v", voice, "-o", str(folder / name),
                "--data-format=LEI16@16000", sentence,
            ],
            check=True,
        )
        expected[name] = meaning
        groups[name] = group

    _write(folder / "expected.json", expected)
    _write(folder / "groups.json", groups)
    _write(
        folder / "sentences.json",
        {
            f"{number:02d}": sentence
            for number, (_g, _v, sentence, _m) in enumerate(SENTENCES, 1)
        },
    )

    print(f"{len(SENTENCES)} sentences written to {folder}")


def _write(path: Path, content: dict) -> None:
    path.write_text(
        json.dumps(content, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _read(path: Path) -> dict:
    if not path.exists():
        return {}

    return json.loads(path.read_text(encoding="utf-8"))


def as_sent(path: Path, work: Path) -> bytes:
    """The sound as the Pi would send it: 16000 a second, one channel,
    16 bit, as a WAV file."""

    target = work / (path.stem + ".wav")
    subprocess.run(
        [
            "ffmpeg", "-loglevel", "error", "-y", "-i", str(path),
            "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", str(target),
        ],
        check=True,
    )

    return target.read_bytes()


class Service:
    """One kept-open connection to the service, as the Pi would have."""

    def __init__(self, key: str) -> None:
        self._key = key
        self._connection: http.client.HTTPSConnection | None = None
        self._choices = options()

    def ask(self, wav: bytes) -> tuple[dict, float, bool]:
        """What the service answers for this sound, the seconds it
        took, and whether a new connection had to be opened first."""

        body = json.dumps(
            {
                "model": MODEL,
                "input": [
                    {
                        "type": "audio",
                        "data": base64.b64encode(wav).decode("ascii"),
                        "mime_type": "audio/wav",
                    }
                ],
                "questions": {
                    "action": {
                        "type": "choice",
                        "instructions": INSTRUCTIONS,
                        "criteria": self._choices,
                    }
                },
            }
        ).encode("utf-8")

        began = time.monotonic()
        fresh = self._connection is None

        if fresh:
            self._connection = http.client.HTTPSConnection(HOST, timeout=30)

        try:
            self._connection.request(
                "POST",
                PATH,
                body=body,
                headers={
                    "x-goog-api-key": self._key,
                    "Content-Type": "application/json",
                },
            )
            response = self._connection.getresponse()
            text = response.read().decode("utf-8", errors="replace")
        except (OSError, http.client.HTTPException):
            # A connection the other side closed: once more, afresh.
            self._connection = None

            if fresh:
                raise

            return self.ask(wav)

        took = time.monotonic() - began

        if response.status != 200:
            self._connection = None
            raise ServiceError(response.status, text)

        return json.loads(text), took, fresh


class ServiceError(Exception):
    def __init__(self, status: int, text: str) -> None:
        super().__init__(f"HTTP {status}: {text[:600]}")
        self.status = status


def run(folder: Path) -> None:
    if shutil.which("ffmpeg") is None:
        raise SystemExit("ffmpeg is needed for this trial.")

    if not KEY_FILE.exists():
        raise SystemExit(
            f"No key yet. Put the Gemini API key in {KEY_FILE} "
            "(one line, nothing else)."
        )

    key = KEY_FILE.read_text(encoding="utf-8").strip()

    if not key:
        raise SystemExit(f"{KEY_FILE} is empty.")

    sounds = sorted(
        path
        for path in folder.iterdir()
        if path.suffix.lower() in {".wav", ".mp3", ".m4a", ".opus", ".ogg", ".flac"}
    )

    if not sounds:
        raise SystemExit(f"No sound files in {folder}")

    expected = _read(folder / "expected.json")
    groups = _read(folder / "groups.json")
    sentences = _read(folder / "sentences.json")
    service = Service(key)

    right: dict[str, list[bool]] = {}
    delays: list[float] = []
    first_delay: float | None = None
    tokens: list[int] = []

    with tempfile.TemporaryDirectory(prefix="try_cloud_voice_") as work:
        for path in sounds:
            wav = as_sent(path, Path(work))
            seconds = max(0.0, (len(wav) - 44) / 32000)

            try:
                answer, took, fresh = service.ask(wav)
            except ServiceError as error:
                print(f"  ERROR {path.name}: {error}")

                if error.status in (401, 403):
                    raise SystemExit("The service refused the key.")

                time.sleep(2)
                continue

            picked = answer["answers"]["action"]
            choice = picked["choice"]
            sure = float(picked["confidence"])
            taken = choice if sure >= SURE_ENOUGH else OTHER
            usage = answer.get("usage", {})

            if usage.get("total_input_tokens") is not None:
                tokens.append(int(usage["total_input_tokens"]))

            if fresh:
                first_delay = took
            else:
                delays.append(took)

            wanted = expected.get(path.name)
            mark = "     "

            if wanted is not None:
                good = taken == wanted
                right.setdefault(groups.get(path.name, "all"), []).append(good)
                mark = "ok   " if good else "WRONG"

            said = sentences.get(path.name[:2], "")
            print(
                f"  {mark} {path.name:<24} {seconds:4.1f} s of sound  "
                f"-> {choice:<14} {sure:4.2f}  in {took:4.2f} s"
                + (f"  (wanted {wanted})" if mark == "WRONG" else "")
                + (f"  \"{said}\"" if said else "")
            )

            # Well inside the free limit of 200 a minute.
            time.sleep(0.4)

    print()

    for group, results in right.items():
        print(f"  {group:<11} {sum(results)} of {len(results)} right")

    if first_delay is not None:
        print(f"\n  first call, connection opened: {first_delay:.2f} s")

    if delays:
        ordered = sorted(delays)
        print(
            f"  later calls, connection kept:  "
            f"usual {statistics.median(ordered):.2f} s, "
            f"quickest {ordered[0]:.2f} s, slowest {ordered[-1]:.2f} s "
            f"({len(ordered)} calls)"
        )

    if tokens:
        print(
            f"  counted by the service: about "
            f"{round(statistics.mean(tokens))} tokens a call"
        )


def main() -> None:
    if len(sys.argv) < 2 or sys.argv[1] not in {"make", "run"}:
        raise SystemExit(__doc__)

    if sys.argv[1] == "make":
        make()
    else:
        run(
            Path(sys.argv[2]) if len(sys.argv) > 2
            else TRIAL_FOLDER / "computer"
        )


if __name__ == "__main__":
    main()
