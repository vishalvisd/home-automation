import json
import logging
import queue
import re
import time
from collections import deque
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from threading import Event, RLock, Thread
from typing import Protocol
from zoneinfo import ZoneInfo

from home_automation.config.mic_settings import MicSettings
from home_automation.services.mic_protocol import SAMPLE_RATE
from home_automation.services.voice_clip import (
    BYTES_PER_SECOND,
    FreeSpeech,
    SoundMemory,
    as_wav,
    louder,
)
from home_automation.services.voice_cloud import (
    CloudError,
    CloudListener,
)


LOGGER = logging.getLogger("home_automation")

LOCAL_TIME_ZONE = ZoneInfo("Asia/Kolkata")

# Sound waiting to be listened to: about three seconds of all modules
# together. When the Pi is behind, the oldest sound is dropped, so a
# command is never acted on long after it was spoken.
QUEUE_FRAMES = 190

# The recogniser is given the sound in pieces of about a tenth of a
# second (a module sends 16 ms at a time).
FEED_BYTES = 3200

# After the wake phrase alone, a command spoken within this time counts.
ARMED_SECONDS = 8.0

# How many heard commands are remembered for the page, in memory only.
HEARD_KEPT = 20

# Freely spoken requests waiting for the cloud service. More than this
# and the newest is not sent: an answer that comes late is worth
# nothing.
ASKS_WAITING = 2

# The words a command is made of, besides the output's name.
ON_WORDS = ("switch on", "turn on")
OFF_WORDS = ("switch off", "turn off")


class VoiceUnavailableError(Exception):
    """The recogniser cannot be used; the message says why."""


class Recogniser(Protocol):
    """Listens to one module's sound for a fixed set of phrases."""

    def accept(self, pcm: bytes) -> str | None:
        """Take some sound (16-bit, 16000 a second, mono). When a
        spoken stretch has just ended, the words that were recognised
        in it; otherwise None."""

    def partial(self) -> str:
        """The words made out so far in the stretch being spoken. A
        recogniser may leave this out; freely spoken requests are then
        only caught after the wake phrase alone."""


class RecogniserMaker(Protocol):
    def make(self, phrases: list[str]) -> Recogniser:
        """A recogniser that knows only these phrases. Raises
        VoiceUnavailableError when it cannot be made."""

    def unknown_words(self, words: list[str]) -> list[str]:
        """Those of the words the recogniser does not know. Raises
        VoiceUnavailableError when that cannot be told."""


class _VoskRecogniser:
    def __init__(self, vosk, model, phrases: list[str]) -> None:
        self._recogniser = vosk.KaldiRecognizer(
            model,
            SAMPLE_RATE,
            # "[unk]" stands for everything that is none of the
            # phrases, so ordinary talk is not forced into a command.
            json.dumps([*phrases, "[unk]"]),
        )

    def accept(self, pcm: bytes) -> str | None:
        if not self._recogniser.AcceptWaveform(pcm):
            return None

        return json.loads(self._recogniser.Result()).get("text", "")

    def partial(self) -> str:
        return json.loads(self._recogniser.PartialResult()).get(
            "partial", ""
        )


class VoskMaker:
    """
    The real recogniser: Vosk with a small English model, all on the
    Pi, nothing sent anywhere. The package is installed only on the Pi
    and the model is fetched by scripts/install_voice.sh; without
    either, voice commands are simply not available.
    """

    def __init__(self, model_directory: Path) -> None:
        self._model_directory = model_directory
        self._vosk = None
        self._model = None

    def _load(self):
        if self._model is not None:
            return self._vosk, self._model

        try:
            import vosk
        except ImportError as error:
            raise VoiceUnavailableError(
                "The speech recogniser (vosk) is not installed."
            ) from error

        if not (self._model_directory / "am").is_dir():
            raise VoiceUnavailableError(
                "The speech model is missing. Run "
                "scripts/install_voice.sh on the Pi."
            )

        vosk.SetLogLevel(-1)

        try:
            model = vosk.Model(str(self._model_directory))
        except Exception as error:
            raise VoiceUnavailableError(
                f"The speech model could not be loaded: {error}"
            ) from error

        self._vosk = vosk
        self._model = model

        return vosk, model

    def make(self, phrases: list[str]) -> Recogniser:
        vosk, model = self._load()

        return _VoskRecogniser(vosk, model, phrases)

    def unknown_words(self, words: list[str]) -> list[str]:
        _vosk, model = self._load()

        return [
            word
            for word in words
            if model.vosk_model_find_word(word) < 0
        ]


def command_phrases(names: list[str]) -> dict[str, tuple[int, bool]]:
    """Every way to say a command, with the output's number (from 1)
    and whether it means on: "switch on light one", "turn off fan
    one"."""

    phrases: dict[str, tuple[int, bool]] = {}

    for number, name in enumerate(names, start=1):
        for words in ON_WORDS:
            phrases[f"{words} {name}"] = (number, True)

        for words in OFF_WORDS:
            phrases[f"{words} {name}"] = (number, False)

    return phrases


def spoken_words(wake_phrase: str, names: list[str]) -> list[str]:
    """Every single word the recogniser must know for these."""

    words: set[str] = set(wake_phrase.split())

    for phrase in command_phrases(names):
        words.update(phrase.split())

    return sorted(words)


class _Ear:
    """What is kept for one module while it is listened to."""

    def __init__(
        self,
        recogniser: Recogniser,
        made_for: tuple,
        wake_phrase: str,
        commands: dict[str, tuple[int, bool]],
    ) -> None:
        self.recogniser = recogniser
        self.made_for = made_for
        self.wake_phrase = wake_phrase
        # Longest first, so "fan one" is not taken for "fan".
        self.commands = sorted(
            commands.items(),
            key=lambda item: len(item[0]),
            reverse=True,
        )
        self.waiting = bytearray()
        self.armed_until = 0.0

        # For freely spoken requests (the cloud service): the last
        # seconds of sound, the request being followed, and what the
        # recogniser made out since its wake phrase.
        self.memory = SoundMemory()
        self.free: FreeSpeech | None = None
        self.wake_taken = False
        self.since_wake: list[str] = []
        self.partial_length = 0

    def has_wake(self, text: str) -> bool:
        return (
            re.search(
                rf"(?<!\S){re.escape(self.wake_phrase)}(?!\S)", text
            )
            is not None
        )

    def command_in(self, text: str) -> tuple[str, int, bool] | None:
        padded = f" {text} "

        for phrase, (number, on) in self.commands:
            if f" {phrase} " in padded:
                return phrase, number, on

        return None


class VoiceService:
    """
    Listens for voice commands in the sound of the modules that switch
    things (the appliance), and sets their outputs.

    A command is the wake phrase and then "switch on" or "switch off"
    (or "turn on", "turn off") and an output's name: "okay home, switch
    on light one". The wake phrase alone also counts, with the command
    following within a few seconds. A command sets an output of the
    module that heard it.

    The recognising runs on the Pi, in one thread, on the sound the
    MicReceiverService passes on. The recogniser knows only the wake
    phrase and the commands, so it does not write down what is said in
    the room; only heard commands are remembered, a few, in memory.

    With a cloud service (voice_cloud.py) a request may also be spoken
    freely, in any words, after the wake phrase. The Pi still hears
    the wake phrase by itself; it then cuts out the request that
    follows (voice_clip.py) and sends only that to the service, from a
    second thread, so that waiting for the answer never holds the
    listening up. One of the fixed sentences is still acted on at
    once, on the Pi, and is not sent.

    It must never disturb the rest: without the recogniser or its
    model it does nothing and says why, and when the Pi is behind it
    drops sound instead of holding anything up. Without the service,
    its key or the internet the fixed sentences still work.
    """

    def __init__(
        self,
        settings: MicSettings,
        set_output: Callable[[str, int, bool], None],
        maker: RecogniserMaker,
        clock: Callable[[], float] = time.monotonic,
        cloud: CloudListener | None = None,
    ) -> None:
        self._settings = settings.model_copy(deep=True)
        self._set_output = set_output
        self._maker = maker
        self._clock = clock
        self._cloud = cloud

        self._lock = RLock()
        self._stop_event = Event()
        self._thread: Thread | None = None
        self._frames: queue.Queue[tuple[str, bytes]] = queue.Queue(
            QUEUE_FRAMES
        )

        self._ears: dict[str, _Ear] = {}
        self._unavailable: str | None = None
        self._retry_at = 0.0
        self._dropped_frames = 0
        self._heard: deque[dict] = deque(maxlen=HEARD_KEPT)

        # Freely spoken requests on their way to the cloud service:
        # (module, its output names, the sound as a WAV file, seconds).
        self._asks: queue.Queue[tuple[str, list[str], bytes, float]] = (
            queue.Queue(ASKS_WAITING)
        )
        self._cloud_thread: Thread | None = None
        self._cloud_asked = 0
        self._cloud_error: str | None = None

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    def start(self) -> None:
        with self._lock:
            if self._thread is not None:
                return

            self._stop_event.clear()
            self._thread = Thread(
                target=self._run,
                name="voice-listener",
                daemon=True,
            )
            self._thread.start()

            if self._cloud is not None:
                self._cloud_thread = Thread(
                    target=self._run_cloud,
                    name="voice-cloud",
                    daemon=True,
                )
                self._cloud_thread.start()

    def stop(self) -> None:
        self._stop_event.set()

        with self._lock:
            threads = [self._thread, self._cloud_thread]
            self._thread = None
            self._cloud_thread = None

        for thread in threads:
            if thread is not None:
                thread.join(timeout=5)

    def apply_settings(self, settings: MicSettings) -> None:
        """Take over settings that were just saved from the page. A
        changed wake phrase or name is used from the next sound on."""

        with self._lock:
            self._settings = settings.model_copy(deep=True)
            # A recogniser that could not be made is tried again.
            self._retry_at = 0.0

    def take_sound(self, module_id: str, pcm: bytes) -> None:
        """Called by the receiver for every 16 ms of a module that
        switches things. Never waits."""

        if not self._settings.voice_enabled or self._thread is None:
            return

        try:
            self._frames.put_nowait((module_id, pcm))
        except queue.Full:
            # The Pi is behind: the oldest sound makes room.
            try:
                self._frames.get_nowait()
                self._frames.put_nowait((module_id, pcm))
            except (queue.Empty, queue.Full):
                pass

            self._dropped_frames += 1

    def unknown_words(self, wake_phrase: str, names: list[str]) -> list[str]:
        """The words in these the recogniser does not know, so the
        page can refuse them. Empty when that cannot be told."""

        try:
            return self._maker.unknown_words(spoken_words(wake_phrase, names))
        except VoiceUnavailableError:
            return []

    def status(self) -> dict:
        with self._lock:
            settings = self._settings

            return {
                "enabled": settings.voice_enabled,
                "wake_phrase": settings.wake_phrase,
                "available": self._unavailable is None,
                "unavailable_reason": self._unavailable,
                "listening_to": (
                    sorted(self._ears) if settings.voice_enabled else []
                ),
                "dropped_frames": self._dropped_frames,
                "heard": list(self._heard),
                # Freely spoken requests, understood by the cloud
                # service.
                "cloud": {
                    "enabled": settings.voice_cloud_enabled,
                    "key_set": self._cloud_ready(),
                    "asked": self._cloud_asked,
                    "last_error": self._cloud_error,
                },
            }

    def _cloud_ready(self) -> bool:
        if self._cloud is None:
            return False

        try:
            return bool(self._cloud.ready())
        except Exception:
            return False

    # ------------------------------------------------------------------
    # The listening thread
    # ------------------------------------------------------------------

    def _run(self) -> None:
        while not self._stop_event.is_set():
            try:
                module_id, pcm = self._frames.get(timeout=0.5)
            except queue.Empty:
                continue

            try:
                self._listen(module_id, pcm)
            except Exception:
                LOGGER.exception(
                    "Voice commands: listening to %s failed", module_id
                )
                self._ears.pop(module_id, None)

    def _listen(self, module_id: str, pcm: bytes) -> None:
        ear = self._ear_for(module_id)

        if ear is None:
            return

        ear.waiting += pcm

        if len(ear.waiting) < FEED_BYTES:
            return

        sound = bytes(ear.waiting)
        ear.waiting.clear()

        ear.memory.add(sound)
        text = ear.recogniser.accept(sound)

        if text:
            self._understand(module_id, ear, text)

        self._follow_free_speech(module_id, ear, text)

    def _follow_free_speech(
        self,
        module_id: str,
        ear: _Ear,
        ended: str | None,
    ) -> None:
        """Catch a freely spoken request after the wake phrase and
        hand it to the cloud service. `ended`: the words of a stretch
        that has just ended, None while one goes on."""

        with self._lock:
            wanted = self._settings.voice_cloud_enabled

        if not wanted or not self._cloud_ready():
            ear.free = None
            ear.wake_taken = False
            return

        if ended is None:
            partial = self._partial_of(ear)
            heard = partial
        else:
            partial = ""
            heard = ended

        # The recogniser making out more words counts as speech.
        more_words = len(partial) > ear.partial_length
        ear.partial_length = len(partial)

        if ear.free is None:
            if ear.has_wake(heard) and not ear.wake_taken:
                ear.free = FreeSpeech(ear.memory)
                ear.since_wake = [heard]
                ear.wake_taken = True

            if ended is not None:
                # The stretch is over: the next wake phrase is a new one.
                ear.wake_taken = False

            return

        if ended is not None:
            ear.since_wake.append(ended)
            ear.wake_taken = False

        found = ear.free.step(ear.memory, more_words)

        if found is None:
            return

        speech = ear.free
        ear.free = None

        if found == FreeSpeech.GONE:
            return

        said = " ".join([*ear.since_wake, partial])

        if ear.command_in(said) is not None:
            # One of the fixed sentences: acted on here, on the Pi,
            # and not sent anywhere.
            return

        start, end = found
        sound = ear.memory.cut(start, end)

        if not sound:
            return

        LOGGER.info(
            "Voice commands: a freely spoken request at %s, %.1f s "
            "(speech %.1f s, louder than %.0f counted as speech)",
            module_id,
            len(sound) / BYTES_PER_SECOND,
            speech.speech_seconds,
            speech.loud_above,
        )

        with self._lock:
            module = self._settings.module(module_id)

        if module is None:
            return

        try:
            self._asks.put_nowait(
                (
                    module_id,
                    list(module.output_names),
                    as_wav(louder(sound)),
                    len(sound) / BYTES_PER_SECOND,
                )
            )
        except queue.Full:
            self._note(
                module_id,
                "(spoken freely)",
                "not sent: the service is still busy with the last ones",
                by="cloud",
            )

    @staticmethod
    def _partial_of(ear: _Ear) -> str:
        partial = getattr(ear.recogniser, "partial", None)

        return partial() if partial is not None else ""

    # ------------------------------------------------------------------
    # The thread that asks the cloud service
    # ------------------------------------------------------------------

    def _run_cloud(self) -> None:
        while not self._stop_event.is_set():
            try:
                module_id, names, wav, seconds = self._asks.get(timeout=0.5)
            except queue.Empty:
                continue

            try:
                self._ask_cloud(module_id, names, wav, seconds)
            except Exception:
                LOGGER.exception(
                    "Voice commands: asking the cloud service failed"
                )

    def _ask_cloud(
        self,
        module_id: str,
        names: list[str],
        wav: bytes,
        seconds: float,
    ) -> None:
        details = {"by": "cloud", "sound_seconds": round(seconds, 1)}

        try:
            answer = self._cloud.ask(wav, names)
        except CloudError as error:
            with self._lock:
                self._cloud_error = str(error)

            LOGGER.warning("Voice commands: the cloud service: %s", error)
            self._note(
                module_id,
                "(spoken freely)",
                f"not understood: {error}",
                **details,
            )
            return

        with self._lock:
            self._cloud_asked += 1
            self._cloud_error = None

        details["sure"] = round(answer.sure, 2)
        details["answer_seconds"] = round(answer.seconds, 2)

        if not answer.actions:
            LOGGER.info(
                "Voice commands: the request at %s was no command "
                "(sure %.2f, answered in %.2f s)",
                module_id,
                answer.sure,
                answer.seconds,
            )
            self._note(module_id, "(spoken freely)", "no command", **details)
            return

        problems: list[str] = []

        for number, on in answer.actions:
            try:
                self._set_output(module_id, number, on)
            except Exception as error:
                problems.append(str(error))

        did = "done" if not problems else f"not done: {problems[0]}"

        LOGGER.info(
            "Voice command at %s, spoken freely: \"%s\" (%s, sure "
            "%.2f, answered in %.2f s)",
            module_id,
            answer.understood,
            did,
            answer.sure,
            answer.seconds,
        )
        self._note(module_id, answer.understood, did, **details)

    def _note(self, module_id: str, heard: str, result: str, **more) -> None:
        """Remember a heard command for the page, in memory only."""

        with self._lock:
            self._heard.appendleft(
                {
                    "at": datetime.now(LOCAL_TIME_ZONE).isoformat(
                        timespec="seconds"
                    ),
                    "module": module_id,
                    "heard": heard,
                    "result": result,
                    **more,
                }
            )

    def _ear_for(self, module_id: str) -> _Ear | None:
        """The recogniser for this module, made anew when the wake
        phrase or the names have changed."""

        with self._lock:
            settings = self._settings

        module = settings.module(module_id)

        if (
            not settings.voice_enabled
            or module is None
            or not module.output_names
        ):
            self._ears.pop(module_id, None)
            return None

        made_for = (settings.wake_phrase, tuple(module.output_names))
        ear = self._ears.get(module_id)

        if ear is not None and ear.made_for == made_for:
            return ear

        if self._clock() < self._retry_at:
            return None

        wake_phrase = settings.wake_phrase
        commands = command_phrases(list(module.output_names))
        phrases = [
            wake_phrase,
            *(f"{wake_phrase} {phrase}" for phrase in commands),
            *commands,
        ]

        try:
            recogniser = self._maker.make(phrases)
        except VoiceUnavailableError as error:
            self._set_unavailable(str(error))
            self._ears.pop(module_id, None)
            return None

        self._set_unavailable(None)
        ear = _Ear(recogniser, made_for, wake_phrase, commands)
        self._ears[module_id] = ear

        LOGGER.info(
            "Voice commands: listening to %s for \"%s\" and %s",
            module_id,
            wake_phrase,
            ", ".join(module.output_names),
        )

        return ear

    def _set_unavailable(self, reason: str | None) -> None:
        with self._lock:
            if reason is not None and reason != self._unavailable:
                LOGGER.warning("Voice commands are not available: %s", reason)

            self._unavailable = reason
            # Looked for again once a minute, not 62 times a second.
            self._retry_at = self._clock() + 60 if reason else 0.0

    def _understand(self, module_id: str, ear: _Ear, text: str) -> None:
        """Act on what was heard in one go. It may hold several
        commands, each after its own wake phrase."""

        now = self._clock()
        # Whole words only: split at every wake phrase.
        before, *after_each_wake = re.split(
            rf"(?<!\S){re.escape(ear.wake_phrase)}(?!\S)",
            text,
        )

        if now < ear.armed_until:
            command = ear.command_in(before)

            if command is not None:
                ear.armed_until = 0.0
                self._do(module_id, command)

        for part in after_each_wake:
            command = ear.command_in(part)

            if command is None:
                # The wake phrase alone: the command may follow.
                ear.armed_until = now + ARMED_SECONDS
            else:
                ear.armed_until = 0.0
                self._do(module_id, command)

    def _do(self, module_id: str, command: tuple[str, int, bool]) -> None:
        phrase, number, on = command

        try:
            self._set_output(module_id, number, on)
            did = "done"
        except Exception as error:
            did = f"not done: {error}"

        LOGGER.info(
            "Voice command at %s: \"%s\" (%s)", module_id, phrase, did
        )

        self._note(module_id, phrase, did, output=number, on=on)
