"""
Understanding a freely spoken request with a cloud service.

The Pi cuts the few seconds after the wake phrase out of a module's
sound (voice_clip.py) and sends them to Google's Gemini Decision 2
(Decisions API) with two questions: which of the module's outputs is
meant, and on or off. The service answers each with one of the options
given and how sure it is; it writes no text. Tried on 25 Dec 2026 with
English, Hindi and mixed sentences (docs/decisions.md).

Only that request leaves the house, never the room's sound as a whole.
The key of the service is kept in a file under runtime/ and is never
shown again once saved.
"""

import base64
import http.client
import json
import logging
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from threading import Lock
from typing import Protocol


LOGGER = logging.getLogger("home_automation")

HOST = "generativelanguage.googleapis.com"
PATH = "/v1beta/decisions"
MODEL = "gemini-decision-2"

# The service must answer within this time, or the request is given up.
ANSWER_WITHIN_SECONDS = 6.0

# A pick the service is less sure of than this is not acted on. Tried
# with 72 sentences: at 0.6 nothing was done on a sentence that was no
# command, and fewer commands were missed than at 0.7.
SURE_ENOUGH = 0.6

# Never more requests than this in a minute, whatever is spoken. The
# free tier of the service allows 200.
ASKS_A_MINUTE = 20

OTHER = "other"
EVERYTHING = "everything"

# How a number at the end of a name is also said.
COUNTED = {
    "one": "the first {thing}, {thing} number 1, pehla, pehli",
    "two": "the second {thing}, {thing} number 2, doosra, doosri",
    "three": "the third {thing}, {thing} number 3, teesra, teesri",
    "four": "the fourth {thing}, {thing} number 4, chautha, chauthi",
}

# Hindi words for the things most often switched, in Latin letters.
ALSO_SAID = {
    "light": "batti",
    "fan": "pankha",
    "bulb": "batti",
    "lamp": "batti",
}


class CloudError(Exception):
    """The service could not be asked or did not answer; the message
    says why, in words for the page."""


@dataclass
class CloudAnswer:
    # The outputs to set: (number from 1, on). Empty when the request
    # was no command, or the service was not sure enough.
    actions: list[tuple[int, bool]] = field(default_factory=list)
    # What was understood, in words for the page: "all fans off".
    understood: str = ""
    # How sure the service was, the less sure of its two answers.
    sure: float = 0.0
    # How long the service took to answer.
    seconds: float = 0.0


class CloudListener(Protocol):
    def ready(self) -> bool:
        """Whether the service can be asked (a key is there)."""

    def ask(self, wav: bytes, names: list[str]) -> CloudAnswer:
        """What the request in this sound means for a module whose
        outputs have these names. Raises CloudError."""


class CloudKeyService:
    """The key of the cloud service, in a file only its owner can
    read. It is given in the page and never shown again."""

    def __init__(self, key_file: Path) -> None:
        self._file = key_file
        self._lock = Lock()

    def get(self) -> str | None:
        try:
            content = json.loads(self._file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

        key = content.get("key") if isinstance(content, dict) else None

        return key if isinstance(key, str) and key else None

    def is_set(self) -> bool:
        return self.get() is not None

    def save(self, key: str) -> None:
        with self._lock:
            self._file.parent.mkdir(parents=True, exist_ok=True)
            temporary = self._file.with_suffix(".tmp")
            # Made readable by its owner only before the key is in it.
            descriptor = os.open(
                temporary,
                os.O_WRONLY | os.O_CREAT | os.O_TRUNC,
                0o600,
            )

            with os.fdopen(descriptor, "w", encoding="utf-8") as file:
                json.dump({"key": key}, file)

            os.replace(temporary, self._file)

    def remove(self) -> None:
        with self._lock:
            self._file.unlink(missing_ok=True)


def _key_of(name: str) -> str:
    return name.replace(" ", "_")


def kinds(names: list[str]) -> dict[str, list[int]]:
    """The kinds of thing a module has several of, with the numbers of
    their outputs: {"light": [1, 2], "fan": [3, 4]} for light one,
    light two, fan one, fan two."""

    found: dict[str, list[int]] = {}

    for number, name in enumerate(names, start=1):
        for word in dict.fromkeys(name.split()):
            if word not in COUNTED:
                found.setdefault(word, []).append(number)

    return {
        word: numbers
        for word, numbers in found.items()
        if len(numbers) > 1 and len(numbers) < len(names)
    }


def _also_called(name: str) -> str:
    """The other ways one output is spoken of."""

    thing, _, number = name.rpartition(" ")
    ways: list[str] = []

    if thing and number in COUNTED:
        ways.append(COUNTED[number].format(thing=thing))

    for word, hindi in ALSO_SAID.items():
        if word in name.split():
            ways.append(hindi)

    return "also called " + ", ".join(ways) if ways else f"the {name}"


def questions_for(names: list[str]) -> dict:
    """The two questions put to the service for a module with these
    outputs: which of them, and on or off."""

    said = ", ".join(names)
    about = (
        "The audio is one short sentence spoken to a home switch box, "
        "in English, in Hindi or in a mix of both. It may begin with "
        "the call words that woke the box; ignore them. The box "
        f"controls {said}. "
    )

    which: dict[str, str] = {}

    for name in names:
        which[_key_of(name)] = f"Only {name} ({_also_called(name)})."

    for word in kinds(names):
        hindi = ALSO_SAID.get(word)
        which[f"all_{word}"] = (
            f"All of the kind {word} together: both, every {word}, "
            f"the {word}s"
            + (f", dono {hindi}, sari {hindi}, sare {hindi}" if hindi else "")
            + "."
        )

    which[EVERYTHING] = (
        f"Everything the box controls ({said}): everything, all of "
        "it, sab kuch."
    )
    which[OTHER] = (
        "None of these: the speaker does not ask to switch any of "
        "them, talks about something else, or there is no speech."
    )

    return {
        "which": {
            "type": "choice",
            "instructions": (
                about + "Which of them does the speaker want switched?"
            ),
            "criteria": which,
        },
        "action": {
            "type": "choice",
            "instructions": (
                about + "Does the speaker want it switched on or off?"
            ),
            "criteria": {
                "on": (
                    "Switch ON: turn on, start, put on, light up; "
                    "chalu karo, jala do, chala do, on karo. Also "
                    "when they say it is too dark or too hot."
                ),
                "off": (
                    "Switch OFF: turn off, stop, put out, not needed "
                    "any more; band karo, bujha do, off karo."
                ),
                OTHER: (
                    "Neither: the speaker does not ask to switch "
                    "anything on or off."
                ),
            },
        },
    }


def read_answer(answers: dict, names: list[str]) -> CloudAnswer:
    """What the service's two answers mean for the outputs."""

    try:
        which = answers["which"]
        action = answers["action"]
        picked = str(which["choice"])
        what = str(action["choice"])
        sure = min(float(which["confidence"]), float(action["confidence"]))
    except (KeyError, TypeError, ValueError) as error:
        raise CloudError("The service's answer could not be read.") from error

    answer = CloudAnswer(sure=sure)

    if picked == OTHER or what not in ("on", "off") or sure < SURE_ENOUGH:
        return answer

    on = what == "on"
    groups = kinds(names)

    if picked == EVERYTHING:
        numbers = list(range(1, len(names) + 1))
        words = "everything"
    elif picked.startswith("all_") and picked[4:] in groups:
        numbers = groups[picked[4:]]
        words = f"all {picked[4:]}s"
    else:
        by_key = {_key_of(name): number for number, name in enumerate(names, 1)}

        if picked not in by_key:
            return answer

        numbers = [by_key[picked]]
        words = names[by_key[picked] - 1]

    answer.actions = [(number, on) for number in numbers]
    answer.understood = f"{words} {what}"

    return answer


class GeminiDecision:
    """The service itself, on one kept-open connection."""

    def __init__(self, keys: CloudKeyService) -> None:
        self._keys = keys
        self._lock = Lock()
        self._connection: http.client.HTTPSConnection | None = None
        self._asked_at: list[float] = []

    def ready(self) -> bool:
        return self._keys.is_set()

    def ask(self, wav: bytes, names: list[str]) -> CloudAnswer:
        key = self._keys.get()

        if key is None:
            raise CloudError("No key of the service is set.")

        with self._lock:
            now = time.monotonic()
            self._asked_at = [at for at in self._asked_at if now - at < 60]

            if len(self._asked_at) >= ASKS_A_MINUTE:
                raise CloudError(
                    "Too many requests in a minute; this one was not sent."
                )

            self._asked_at.append(now)
            answers, seconds = self._send(
                key,
                {
                    "model": MODEL,
                    "input": [
                        {
                            "type": "audio",
                            "data": base64.b64encode(wav).decode("ascii"),
                            "mime_type": "audio/wav",
                        }
                    ],
                    "questions": questions_for(names),
                },
            )

        answer = read_answer(answers, names)
        answer.seconds = seconds

        return answer

    def check(self, key: str) -> None:
        """Ask the service something small with this key, to see
        whether it is taken. Raises CloudError when it is not."""

        with self._lock:
            self._send(
                key,
                {
                    "model": MODEL,
                    "input": "Switch the light on.",
                    "questions": {
                        "action": {
                            "type": "choice",
                            "instructions": "On or off?",
                            "criteria": {"on": "", "off": ""},
                        }
                    },
                },
            )

    def _send(self, key: str, body: dict) -> tuple[dict, float]:
        """One call. A connection the other side has closed meanwhile
        is opened again, once."""

        payload = json.dumps(body).encode("utf-8")
        began = time.monotonic()

        for attempt in (1, 2):
            fresh = self._connection is None

            if fresh:
                self._connection = http.client.HTTPSConnection(
                    HOST,
                    timeout=ANSWER_WITHIN_SECONDS,
                )

            try:
                self._connection.request(
                    "POST",
                    PATH,
                    body=payload,
                    headers={
                        "x-goog-api-key": key,
                        "Content-Type": "application/json",
                    },
                )
                response = self._connection.getresponse()
                text = response.read().decode("utf-8", errors="replace")
            except (OSError, http.client.HTTPException) as error:
                self._forget_connection()

                if fresh or attempt == 2:
                    raise CloudError(
                        f"The service could not be reached: {error}"
                    ) from error

                continue

            break

        seconds = time.monotonic() - began

        if response.status != 200:
            self._forget_connection()

            raise CloudError(_refusal(response.status, text))

        try:
            return json.loads(text)["answers"], seconds
        except (ValueError, KeyError, TypeError) as error:
            raise CloudError(
                "The service's answer could not be read."
            ) from error

    def _forget_connection(self) -> None:
        connection = self._connection
        self._connection = None

        if connection is not None:
            try:
                connection.close()
            except OSError:
                pass


def _refusal(status: int, text: str) -> str:
    """Why the service said no, in words for the page. The key is
    never part of it."""

    try:
        message = str(json.loads(text)["error"]["message"])
    except (ValueError, KeyError, TypeError):
        message = ""

    if status in (401, 403) or "API key" in message:
        return "The service does not take this key." + (
            f" It says: {message[:200]}" if message else ""
        )

    if status == 429:
        return "The service's free limit is used up for now."

    return f"The service answered with an error ({status})." + (
        f" It says: {message[:200]}" if message else ""
    )
