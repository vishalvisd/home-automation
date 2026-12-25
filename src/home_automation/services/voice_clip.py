"""
Cutting one freely spoken request out of a module's sound.

The recogniser on the Pi knows the wake phrase and a few fixed
sentences. For anything else it is of no help: it ends a long sentence
in the middle and says nothing at all for Hindi. So where a request
begins and ends is judged here, from how loud the sound is against the
room's own quiet.

Nothing here keeps sound for long: SoundMemory holds the last seconds
of one module in memory, so that the request can be cut out once its
end is known.
"""

import audioop
import io
import wave
from collections import deque

from home_automation.services.mic_protocol import SAMPLE_RATE


BYTES_PER_SECOND = SAMPLE_RATE * 2

# The sound kept per module, to cut a request from.
MEMORY_SECONDS = 14.0

# The room's quiet is judged from the loudness of the last seconds.
QUIET_WINDOW_PIECES = 60
# The quietest fifth of them is taken as the room's quiet.
QUIET_SHARE = 0.2

# A piece counts as speech when it is this many times louder than the
# room's quiet. Low on purpose: taking noise for speech only makes the
# request a little longer, taking speech for quiet would cut it short.
LOUD_TIMES = 1.8
# With no noise at all (never so on a real microphone) anything above
# this counts.
LOUD_AT_LEAST = 2.0

# After the wake phrase the request may begin this much later.
WAIT_FOR_SPEECH_SECONDS = 8.0
# The request has ended when it stayed quiet for this long.
QUIET_END_SECONDS = 0.7
# A request is never longer than this.
LONGEST_SECONDS = 8.0
# Less speech than this is a knock or a cough, not a request.
SHORTEST_SPEECH_SECONDS = 0.3

# Spoken in one breath with the wake phrase, the request is sent with
# the wake phrase in front (the service is told to ignore it), so that
# no first word is cut. This much is taken back for it.
WAKE_PHRASE_SECONDS = 1.2
# Otherwise this much before the first speech is kept.
LEAD_SECONDS = 0.4
# And this much after the last.
TAIL_SECONDS = 0.3
# Speech within this time of the wake phrase is "in one breath".
ONE_BREATH_SECONDS = 1.0

# The request is made louder for the service, up to this peak and by
# this factor at most: a module's sound is quiet.
PEAK_WANTED = 20000
GAIN_AT_MOST = 30.0


def _bytes(seconds: float) -> int:
    # Whole samples only.
    return int(seconds * SAMPLE_RATE) * 2


class SoundMemory:
    """The last seconds of one module's sound, with how loud each
    piece was. Positions count the bytes since listening began."""

    def __init__(self) -> None:
        self._sound = bytearray()
        # Position of the first byte still kept.
        self._first = 0
        self._loudness: deque[float] = deque(maxlen=QUIET_WINDOW_PIECES)
        self.last_loudness = 0.0
        self.last_piece_bytes = 0

    @property
    def position(self) -> int:
        """Just after the newest sound."""

        return self._first + len(self._sound)

    def add(self, pcm: bytes) -> None:
        self._sound += pcm
        too_much = len(self._sound) - _bytes(MEMORY_SECONDS)

        if too_much > 0:
            del self._sound[:too_much]
            self._first += too_much

        self.last_loudness = float(audioop.rms(pcm, 2)) if pcm else 0.0
        self.last_piece_bytes = len(pcm)
        self._loudness.append(self.last_loudness)

    def quiet_level(self) -> float:
        """How loud the room is when nobody speaks: the quietest fifth
        of the last seconds."""

        if not self._loudness:
            return 0.0

        ordered = sorted(self._loudness)

        return ordered[int(len(ordered) * QUIET_SHARE)]

    def cut(self, start: int, end: int) -> bytes:
        """The sound between two positions, as far as it is still
        kept."""

        start = max(start, self._first)
        end = min(end, self.position)

        if end <= start:
            return b""

        return bytes(self._sound[start - self._first:end - self._first])


class FreeSpeech:
    """
    Follows one request from the moment the wake phrase was heard:
    waits for the speech to begin, then for it to end.

    step() is called after every piece of sound added to the memory.
    It answers None while the request is still going on, GONE when
    nobody spoke in time, and otherwise the two positions the request
    lies between.
    """

    GONE = "gone"

    def __init__(self, memory: SoundMemory) -> None:
        self._heard_at = memory.position
        quiet = memory.quiet_level()
        self.loud_above = max(quiet * LOUD_TIMES, LOUD_AT_LEAST)
        self._first_speech: int | None = None
        self._last_speech_end = 0
        self._speech_bytes = 0

    def step(
        self,
        memory: SoundMemory,
        words_heard: bool = False,
    ) -> None | str | tuple[int, int]:
        """`words_heard`: the recogniser just made out more words,
        which counts as speech even when it was not loud."""

        now = memory.position
        piece_start = now - memory.last_piece_bytes
        speech = memory.last_loudness > self.loud_above or words_heard

        if speech:
            if self._first_speech is None:
                self._first_speech = piece_start

            self._last_speech_end = now
            self._speech_bytes += memory.last_piece_bytes

        if self._first_speech is None:
            if now - self._heard_at > _bytes(WAIT_FOR_SPEECH_SECONDS):
                return self.GONE

            return None

        ended = now - self._last_speech_end >= _bytes(QUIET_END_SECONDS)
        too_long = now - self._first_speech >= _bytes(LONGEST_SECONDS)

        if not ended and not too_long:
            return None

        if self._speech_bytes < _bytes(SHORTEST_SPEECH_SECONDS):
            # A knock or a cough: go on waiting for the request.
            self._first_speech = None
            self._speech_bytes = 0

            if now - self._heard_at > _bytes(WAIT_FOR_SPEECH_SECONDS):
                return self.GONE

            return None

        if self._first_speech - self._heard_at < _bytes(ONE_BREATH_SECONDS):
            start = self._heard_at - _bytes(WAKE_PHRASE_SECONDS)
        else:
            start = self._first_speech - _bytes(LEAD_SECONDS)

        end = min(now, self._last_speech_end + _bytes(TAIL_SECONDS))

        return start, end

    @property
    def speech_seconds(self) -> float:
        return self._speech_bytes / BYTES_PER_SECOND


def louder(pcm: bytes) -> bytes:
    """The sound brought up to a good loudness for the service. What
    is stored of a module's sound is never changed by this."""

    peak = audioop.max(pcm, 2) if pcm else 0

    if peak <= 0:
        return pcm

    gain = min(GAIN_AT_MOST, PEAK_WANTED / peak)

    if gain <= 1.0:
        return pcm

    return audioop.mul(pcm, 2, gain)


def as_wav(pcm: bytes) -> bytes:
    """The sound as a WAV file: 16 bit, one channel."""

    target = io.BytesIO()

    with wave.open(target, "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(SAMPLE_RATE)
        file.writeframes(pcm)

    return target.getvalue()
