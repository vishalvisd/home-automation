"""
How a room microphone module talks to the Pi.

The module calls the Pi on one TCP port and sends its sound without
end. Since firmware mic-module-3 the Pi may answer on that same
connection: with the setting, and from mic-module-4 on with a command
(7 Dec 2026). It still never calls a module. Everything travels in
frames:

    2 bytes   0xA5 0x5A, the same in every frame
    1 byte    kind: 1 hello, 2 sound, 3 health, 4 small sound,
              5 smallest sound, 6 outputs; from the Pi: 16 setting,
              17 command, 18 output
    2 bytes   length of what follows, low byte first
    n bytes   the content

hello   Sent once, first. Text lines "key=value": name (the module's
        hardware name), version, build, rate (always 16000), mics, and
        from mic-module-3 on "sizes" (the sound sizes it can send). A
        module that names its sizes also reads the setting frame. From
        mic-module-4 on "can" (what else it does when asked: restart,
        and from mic-module-5 on power).

sound   4 bytes: a counter, low byte first. Then the samples: signed
        16-bit, low byte first, mono, 16000 a second. The counter goes
        up by one for every block of samples the module takes from its
        microphone, also for a block it could not send. So a jump in
        the counter tells the Pi exactly how much sound was lost.

small sound    The same 16 ms of sound at a quarter of the size, for a
        weak Wi-Fi link. 4 bytes counter as above, 2 bytes and 1 byte:
        where the coder stands at the start of this frame (its last
        value, signed, low byte first; its step number, 0 to 88). Then
        128 bytes: 256 samples of 4 bits (IMA ADPCM, the first sample
        of a byte in its upper half). Every frame carries where the
        coder stands, so a lost frame does not spoil the next one.
        The module makes the sound 4 times louder before coding it and
        the Pi makes it 4 times quieter again, because the sound is
        very quiet and the coder is coarse at the bottom.

smallest sound An eighth of the size: the same as small, but the module
        first halves the sample rate to 8000. 64 bytes: 128 samples.
        The Pi doubles the rate again. Voices stay clear; it sounds
        like a telephone call.

health  Sent every few seconds. Text lines "key=value": uptime (s),
        wifi_signal (dBm), free_memory (bytes), mic_peak (0 to 32767),
        mics, trial (yes or no), and from mic-module-3 on: send (the
        size in use), send_mode (what it was told), queue (how full its
        waiting queue is, in percent). From mic-module-4 on: restarts
        (how often in a row it started itself again without it helping).
        From mic-module-5 on: power (full or low, the sending power in
        use) and power_mode (what it was told).

setting From the Pi to the module, after its hello and whenever the
        owner changes it. Text lines "key=value": send = auto, full,
        small or smallest. With auto the module picks the size itself.
        For a module that named power in "can" also: power = auto, full
        or low, its sending power. With auto the module sends at low
        power while its signal is very strong, as right beside its
        access point. Told low, it obeys only while the signal is
        strong enough; after a restart it always begins at full.

command From the Pi to the module, when the owner presses Restart in
        the page. Text lines "key=value": do = restart. The module
        starts again as after a power cut and calls again a few seconds
        later. Only sent to a module that named restart in "can".

outputs From a module that switches things (the appliance,
        firmware/appliance; it names "outputs" in "can" and their
        number as "outputs" in the hello). Sent after the hello and
        whenever an output or a wall switch changes. Text lines
        "key=value": outputs and switches, each one character per
        output, 1 for on and 0 for off, the first output first
        ("0110").

output  From the Pi to such a module, since 25 Dec 2026: set one
        output. Text lines "key=value": out = the output's number,
        from 1; set = on or off. It is how a voice command and the
        buttons of the page reach the module. The module's own wall
        switches work without it.

The firmware and tests/fake_mic_module.py speak this; MicReceiverService
listens to it. Change all three together. firmware/appliance speaks the
same and adds the two output frames.
"""

import struct
from collections.abc import Callable

try:
    # The standard library's sound helpers, which left Python with
    # 3.13; the audioop-lts package brings them back, as fast as before.
    import audioop
except ImportError:  # pragma: no cover - the plain Python way below
    audioop = None


MAGIC = b"\xa5\x5a"

FRAME_HELLO = 1
FRAME_AUDIO = 2
FRAME_STATUS = 3
FRAME_AUDIO_SMALL = 4
FRAME_AUDIO_SMALLEST = 5
FRAME_OUTPUTS = 6
FRAME_SETTINGS = 16
FRAME_COMMAND = 17
FRAME_OUTPUT = 18

# The most outputs one module may name.
MAX_OUTPUTS = 8

AUDIO_KINDS = (FRAME_AUDIO, FRAME_AUDIO_SMALL, FRAME_AUDIO_SMALLEST)

# The sizes a module can send its sound in, and what it can be told.
SOUND_SIZES = ("full", "small", "smallest")
SEND_CHOICES = ("auto", *SOUND_SIZES)

# What a module can be told about its sending power.
POWER_CHOICES = ("auto", "full", "low")

# How much louder the module makes the sound before coding it small.
SMALL_GAIN = 4

# In front of the samples of a small frame: counter, last value, step.
SMALL_HEADER = struct.Struct("<IhB")

HEADER_BYTES = 5
MAX_PAYLOAD_BYTES = 2048

SAMPLE_RATE = 16000
BYTES_PER_SAMPLE = 2

# What the firmware sends in one sound frame: 16 ms.
SAMPLES_PER_AUDIO_FRAME = 256

SEQUENCE_MODULO = 2**32


class ProtocolError(Exception):
    """The other side sent something that is not this protocol."""


def encode_frame(kind: int, payload: bytes) -> bytes:
    if len(payload) > MAX_PAYLOAD_BYTES:
        raise ValueError("frame content too long")

    return MAGIC + struct.pack("<BH", kind, len(payload)) + payload


def encode_text(kind: int, fields: dict[str, object]) -> bytes:
    lines = [f"{key}={value}" for key, value in fields.items()]

    return encode_frame(kind, "\n".join(lines).encode("utf-8"))


def decode_text(payload: bytes) -> dict[str, str]:
    fields: dict[str, str] = {}

    for line in payload.decode("utf-8", errors="replace").splitlines():
        key, separator, value = line.partition("=")

        if separator and key.strip():
            fields[key.strip()] = value.strip()

    return fields


def encode_audio(sequence: int, pcm: bytes) -> bytes:
    return encode_frame(
        FRAME_AUDIO,
        struct.pack("<I", sequence % SEQUENCE_MODULO) + pcm,
    )


def decode_audio(payload: bytes) -> tuple[int, bytes]:
    if len(payload) < 4 + BYTES_PER_SAMPLE:
        raise ProtocolError("sound frame too short")

    pcm = payload[4:]

    if len(pcm) % BYTES_PER_SAMPLE:
        raise ProtocolError("sound frame holds half a sample")

    return struct.unpack("<I", payload[:4])[0], pcm


def read_frame(read_exactly: Callable[[int], bytes]) -> tuple[int, bytes]:
    """
    Read one frame. read_exactly(n) must return exactly n bytes or
    raise when the connection ends.
    """

    header = read_exactly(HEADER_BYTES)

    if header[:2] != MAGIC:
        raise ProtocolError("not a microphone module")

    kind, length = struct.unpack("<BH", header[2:])

    if length > MAX_PAYLOAD_BYTES:
        raise ProtocolError("frame content too long")

    return kind, read_exactly(length) if length else b""


def encode_settings(send: str, power: str | None = None) -> bytes:
    """The frame that tells a module which sound size to send and,
    for a module that understands it, at which sending power."""

    if send not in SEND_CHOICES:
        raise ValueError(f"not a sound size: {send}")

    fields = {"send": send}

    if power is not None:
        if power not in POWER_CHOICES:
            raise ValueError(f"not a sending power: {power}")

        fields["power"] = power

    return encode_text(FRAME_SETTINGS, fields)


def encode_command(do: str) -> bytes:
    """The frame that asks a module to do something: restart."""

    if do != "restart":
        raise ValueError(f"not a command: {do}")

    return encode_text(FRAME_COMMAND, {"do": do})


def encode_output(number: int, on: bool) -> bytes:
    """The frame that sets one output of a module that switches
    things. The outputs are numbered from 1."""

    if not 1 <= number <= MAX_OUTPUTS:
        raise ValueError(f"not an output: {number}")

    return encode_text(
        FRAME_OUTPUT,
        {"out": number, "set": "on" if on else "off"},
    )


def decode_on_off(text: str, count: int) -> list[bool] | None:
    """ "0110" as a module sends it: one character per output. None
    when it is not that."""

    if len(text) != count or set(text) - {"0", "1"}:
        return None

    return [character == "1" for character in text]


# ----------------------------------------------------------------------
# The small sound sizes (IMA ADPCM, 4 bits a sample)
# ----------------------------------------------------------------------

_STEP_CHANGE = (-1, -1, -1, -1, 2, 4, 6, 8, -1, -1, -1, -1, 2, 4, 6, 8)

_STEPS = (
    7, 8, 9, 10, 11, 12, 13, 14, 16, 17, 19, 21, 23, 25, 28, 31, 34, 37,
    41, 45, 50, 55, 60, 66, 73, 80, 88, 97, 107, 118, 130, 143, 157, 173,
    190, 209, 230, 253, 279, 307, 337, 371, 408, 449, 494, 544, 598, 658,
    724, 796, 876, 963, 1060, 1166, 1282, 1411, 1552, 1707, 1878, 2066,
    2272, 2499, 2749, 3024, 3327, 3660, 4026, 4428, 4871, 5358, 5894,
    6484, 7132, 7845, 8630, 9493, 10442, 11487, 12635, 13899, 15289,
    16818, 18500, 20350, 22385, 24623, 27086, 29794, 32767,
)


def _plain_from_small(data: bytes, value: int, index: int) -> bytes:
    """4-bit samples to 16-bit ones, in plain Python (the slow way)."""

    samples = bytearray()
    step = _STEPS[index]

    for byte in data:
        for code in (byte >> 4, byte & 0x0F):
            index = min(88, max(0, index + _STEP_CHANGE[code]))

            change = step >> 3
            if code & 4:
                change += step
            if code & 2:
                change += step >> 1
            if code & 1:
                change += step >> 2

            value = value - change if code & 8 else value + change
            value = min(32767, max(-32768, value))
            step = _STEPS[index]

            samples += struct.pack("<h", value)

    return bytes(samples)


def _plain_quieter(pcm: bytes, times: int) -> bytes:
    count = len(pcm) // 2
    values = struct.unpack(f"<{count}h", pcm)

    return struct.pack(f"<{count}h", *(value // times for value in values))


def _plain_doubled(pcm: bytes, before: int) -> bytes:
    count = len(pcm) // 2
    values = struct.unpack(f"<{count}h", pcm)
    doubled = []

    for value in values:
        # Halved one by one, as the fast way does it.
        doubled.append(before // 2 + value // 2)
        doubled.append(value)
        before = value

    return struct.pack(f"<{2 * count}h", *doubled)


class SoundDecoder:
    """
    Turns the sound frames of one connection, whichever size, into the
    plain sound the rest of the Pi works with: 256 samples of 16 bits
    for every frame.
    """

    def __init__(self, fast: bool = True) -> None:
        self._fast = fast and audioop is not None
        # The last sample of the frame before, for doubling the rate.
        self._before = 0

    def decode(self, kind: int, payload: bytes) -> tuple[int, bytes]:
        """The frame's counter and its sound."""

        if kind == FRAME_AUDIO:
            return decode_audio(payload)

        samples = SAMPLES_PER_AUDIO_FRAME

        if kind == FRAME_AUDIO_SMALLEST:
            samples //= 2
        elif kind != FRAME_AUDIO_SMALL:
            raise ProtocolError("not a sound frame")

        if len(payload) != SMALL_HEADER.size + samples // 2:
            raise ProtocolError("small sound frame of the wrong length")

        sequence, value, index = SMALL_HEADER.unpack_from(payload)

        if index > 88:
            raise ProtocolError("small sound frame with an impossible step")

        data = payload[SMALL_HEADER.size:]

        if self._fast:
            pcm, _state = audioop.adpcm2lin(data, 2, (value, index))
            pcm = audioop.mul(pcm, 2, 1 / SMALL_GAIN)
        else:
            pcm = _plain_quieter(
                _plain_from_small(data, value, index), SMALL_GAIN
            )

        if kind == FRAME_AUDIO_SMALLEST:
            pcm = self._doubled(pcm)

        return sequence, pcm

    def _doubled(self, pcm: bytes) -> bytes:
        """8000 samples a second to 16000: between every two samples
        goes their middle."""

        before = self._before
        self._before = struct.unpack_from("<h", pcm, len(pcm) - 2)[0]

        if not self._fast:
            return _plain_doubled(pcm, before)

        # The frame moved one sample back, so each sample meets the one
        # before it; the middles and the samples then take turns.
        earlier = struct.pack("<h", before) + pcm[:-2]
        middles = audioop.add(
            audioop.mul(pcm, 2, 0.5), audioop.mul(earlier, 2, 0.5), 2
        )

        return audioop.add(
            audioop.tostereo(middles, 2, 1, 0),
            audioop.tostereo(pcm, 2, 0, 1),
            2,
        )


class SoundCoder:
    """
    What a module does before sending a small frame, for the stand-in
    module and the checks. The firmware has the same in C
    (firmware/mic_module/sound_sizes.h).
    """

    def __init__(self) -> None:
        self._state: tuple[int, int] = (0, 0)
        self._rate_state = None

    def encode(self, kind: int, sequence: int, pcm: bytes) -> bytes:
        if kind == FRAME_AUDIO:
            return encode_audio(sequence, pcm)

        if audioop is None:
            raise RuntimeError("the audioop-lts package is needed for this")

        loud = audioop.mul(pcm, 2, SMALL_GAIN)

        if kind == FRAME_AUDIO_SMALLEST:
            loud, self._rate_state = audioop.ratecv(
                loud, 2, 1, SAMPLE_RATE, SAMPLE_RATE // 2, self._rate_state
            )
            wanted = SAMPLES_PER_AUDIO_FRAME  # bytes: half the samples
            loud = loud[:wanted].ljust(wanted, b"\0")

        value, index = self._state
        data, self._state = audioop.lin2adpcm(loud, 2, self._state)

        return encode_frame(
            kind,
            SMALL_HEADER.pack(sequence % SEQUENCE_MODULO, value, index) + data,
        )
