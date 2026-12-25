"""
A stand-in for a room microphone module.

It calls the backend the way the ESP32 firmware does (the frames are
described in src/home_automation/services/mic_protocol.py) and sends a
steady tone, or a WAV file again and again. Use it to try the
microphone part of the backend without a module, on the Mac or against
the Pi:

    uv run python tests/fake_mic_module.py --host 192.168.1.31

    uv run python tests/fake_mic_module.py --host 192.168.1.31 \
        --name esp32-mic-test --wav some_16khz_mono.wav --seconds 120

Against the Pi it shows up in the module list under its name
(esp32-mic-test unless another is given) and stays there until it is
removed in the page.

Like firmware mic-module-3 it can send its sound smaller (--size small
or smallest) and obeys the size chosen for it in the page. Left on
"auto" it stays at the size it was started with: it has no weak Wi-Fi
link to tune itself by.

With --outputs 4 it stands in for the appliance (firmware/appliance):
it says it switches four outputs, obeys the Pi's "set an output" and
tells how its outputs stand.

tests/check_mics.py and tests/check_voice.py use the FakeModule class
from this file.
"""

import argparse
import array
import math
import socket
import sys
import time
import wave
from pathlib import Path

from home_automation.services.mic_protocol import (
    FRAME_AUDIO,
    FRAME_AUDIO_SMALL,
    FRAME_AUDIO_SMALLEST,
    FRAME_COMMAND,
    FRAME_HELLO,
    FRAME_OUTPUT,
    FRAME_OUTPUTS,
    FRAME_SETTINGS,
    FRAME_STATUS,
    HEADER_BYTES,
    MAGIC,
    SAMPLE_RATE,
    SAMPLES_PER_AUDIO_FRAME,
    SOUND_SIZES,
    SoundCoder,
    decode_text,
    encode_text,
)


FRAME_SECONDS = SAMPLES_PER_AUDIO_FRAME / SAMPLE_RATE
STATUS_EVERY_SECONDS = 5

KIND_OF_SIZE = {
    "full": FRAME_AUDIO,
    "small": FRAME_AUDIO_SMALL,
    "smallest": FRAME_AUDIO_SMALLEST,
}


def tone_frames(frequency: float = 440.0, level: int = 3000):
    """An endless tone, one sound frame at a time."""

    position = 0

    while True:
        samples = array.array(
            "h",
            (
                int(
                    level
                    * math.sin(
                        2 * math.pi * frequency * (position + i) / SAMPLE_RATE
                    )
                )
                for i in range(SAMPLES_PER_AUDIO_FRAME)
            ),
        )

        if sys.byteorder == "big":
            samples.byteswap()

        position += SAMPLES_PER_AUDIO_FRAME

        yield samples.tobytes()


def wav_frames(path: Path):
    """A WAV file (16 kHz, 16-bit, mono), repeated without end."""

    with wave.open(str(path), "rb") as source:
        if (
            source.getframerate() != SAMPLE_RATE
            or source.getnchannels() != 1
            or source.getsampwidth() != 2
        ):
            raise SystemExit(f"{path} must be 16 kHz, 16-bit, mono.")

        data = source.readframes(source.getnframes())

    step = SAMPLES_PER_AUDIO_FRAME * 2
    frames = [
        data[start:start + step]
        for start in range(0, len(data) - step + 1, step)
    ]

    if not frames:
        raise SystemExit(f"{path} is shorter than one sound frame.")

    while True:
        yield from frames


class FakeModule:
    def __init__(
        self,
        host: str,
        port: int,
        name: str = "esp32-mic-test",
        version: str = "fake-1",
        mics: int = 1,
        size: str = "full",
        listens: bool = True,
        signal: int = -61,
        outputs: int = 0,
    ) -> None:
        self.host = host
        self.port = port
        self.name = name
        self.version = version
        self.mics = mics

        # The sound size in use, and what the Pi said ("auto" until it
        # says something). A module that does not listen is like the
        # firmware before mic-module-3: it names no sizes and reads
        # nothing.
        self.size = size
        self.mode = "auto"
        self.listens = listens
        self.told: list[str] = []
        # Like firmware mic-module-4: restarts when the Pi asks. What it
        # was asked to do is only noted here.
        self.restarts = listens
        self.asked: list[str] = []
        # Like firmware mic-module-5: the sending power, by the signal
        # or as told. "signal" is what this stand-in says it hears.
        self.sets_power = listens
        self.signal = signal
        self.power_mode = "auto"
        self.told_power: list[str | None] = []
        # Like the appliance: outputs it switches when the Pi asks, and
        # the wall switches beside them. 0 for a plain microphone module.
        self.output_on = [False] * outputs
        self.switch_on = [False] * outputs
        # Every "set an output" the Pi sent: (number, on).
        self.switched: list[tuple[int, bool]] = []
        self._coder = SoundCoder()
        self._received = b""

        self.sequence = 0
        self._socket: socket.socket | None = None
        self._started = time.monotonic()

    def connect(self, hello: bool = True) -> None:
        self._socket = socket.create_connection(
            (self.host, self.port),
            timeout=5,
        )

        if hello:
            self.send_hello()

            if self.output_on:
                self.send_outputs()

    def send_hello(self, **overrides: object) -> None:
        fields: dict[str, object] = {
            "name": self.name,
            "version": self.version,
            "build": f"{self.version} stand-in",
            "rate": SAMPLE_RATE,
            "mics": self.mics,
        }

        if self.listens:
            fields["sizes"] = ",".join(SOUND_SIZES)

        can = [
            what
            for what, able in (
                ("restart", self.restarts),
                ("power", self.sets_power),
                ("outputs", bool(self.output_on)),
            )
            if able
        ]

        if can:
            fields["can"] = ",".join(can)

        if self.output_on:
            fields["outputs"] = len(self.output_on)

        fields.update(overrides)

        self.send_raw(encode_text(FRAME_HELLO, fields))

    def send_status(self, mic_peak: int = 3000) -> None:
        self.send_raw(
            encode_text(
                FRAME_STATUS,
                {
                    "uptime": int(time.monotonic() - self._started),
                    "wifi_signal": self.signal,
                    "free_memory": 215000,
                    "mic_peak": mic_peak,
                    "mics": self.mics,
                    "trial": "no",
                    **(
                        {"send": self.size, "send_mode": self.mode, "queue": 0}
                        if self.listens
                        else {}
                    ),
                    **(
                        {"power": self.power, "power_mode": self.power_mode}
                        if self.sets_power
                        else {}
                    ),
                },
            )
        )

    def send_outputs(self) -> None:
        """How the outputs and the wall switches stand, as the
        appliance says it after every change."""

        def on_off(values: list[bool]) -> str:
            return "".join("1" if value else "0" for value in values)

        self.send_raw(
            encode_text(
                FRAME_OUTPUTS,
                {
                    "outputs": on_off(self.output_on),
                    "switches": on_off(self.switch_on),
                },
            )
        )

    def move_switch(self, number: int, on: bool) -> None:
        """A wall switch is moved: its output takes that position."""

        self.switch_on[number - 1] = on
        self.output_on[number - 1] = on
        self.send_outputs()

    def send_audio(self, pcm: bytes) -> None:
        self.take_settings()
        self.send_raw(
            self._coder.encode(KIND_OF_SIZE[self.size], self.sequence, pcm)
        )
        self.sequence += 1

    @property
    def power(self) -> str:
        """Low only with a strong signal, as the firmware decides it."""

        if self.power_mode == "auto":
            return "low" if self.signal >= -40 else "full"

        if self.power_mode == "low":
            return "low" if self.signal >= -55 else "full"

        return "full"

    def take_settings(self) -> None:
        """Read what the Pi has sent, without waiting, and obey it."""

        if self._socket is None or not self.listens:
            return

        self._socket.setblocking(False)

        try:
            while True:
                piece = self._socket.recv(4096)

                if not piece:
                    break

                self._received += piece
        except (BlockingIOError, OSError):
            pass
        finally:
            self._socket.setblocking(True)
            self._socket.settimeout(5)

        while len(self._received) >= HEADER_BYTES:
            if self._received[:2] != MAGIC:
                self._received = b""
                return

            kind = self._received[2]
            length = int.from_bytes(self._received[3:5], "little")

            if len(self._received) < HEADER_BYTES + length:
                return

            payload = self._received[HEADER_BYTES:HEADER_BYTES + length]
            self._received = self._received[HEADER_BYTES + length:]

            if kind == FRAME_COMMAND:
                self.asked.append(decode_text(payload).get("do", ""))

            if kind == FRAME_OUTPUT and self.output_on:
                fields = decode_text(payload)

                try:
                    number = int(fields.get("out", "0"))
                except ValueError:
                    number = 0

                if (
                    1 <= number <= len(self.output_on)
                    and fields.get("set") in ("on", "off")
                ):
                    on = fields["set"] == "on"
                    self.output_on[number - 1] = on
                    self.switched.append((number, on))
                    self.send_outputs()

            if kind == FRAME_SETTINGS:
                fields = decode_text(payload)
                send = fields.get("send", "")
                self.told.append(send)
                self.mode = send
                self.told_power.append(fields.get("power"))

                if self.sets_power and fields.get("power"):
                    self.power_mode = fields["power"]

                if send in SOUND_SIZES:
                    self.size = send

    def skip(self, frames: int) -> None:
        """
        Sound the module took from its microphone but could not send.
        The time passes all the same, as it does on a real module.
        """

        self.sequence += frames
        time.sleep(frames * FRAME_SECONDS)

    def send_raw(self, data: bytes) -> None:
        if self._socket is None:
            raise OSError("not connected")

        self._socket.sendall(data)

    def stream(self, frames, seconds: float) -> None:
        """Send sound at the speed of a real microphone."""

        start = time.monotonic()
        sent = 0
        next_status = 0.0

        while True:
            elapsed = time.monotonic() - start

            if elapsed >= seconds:
                return

            if elapsed >= next_status:
                self.send_status()
                next_status += STATUS_EVERY_SECONDS

            self.send_audio(next(frames))
            sent += 1

            time.sleep(
                max(0.0, start + sent * FRAME_SECONDS - time.monotonic())
            )

    def is_closed_by_other_side(self, wait_seconds: float = 3.0) -> bool:
        """True when the backend has hung up on us."""

        assert self._socket is not None, "not connected"
        self._socket.settimeout(wait_seconds)

        # What the Pi may have sent before hanging up is read past.
        try:
            while True:
                if self._socket.recv(4096) == b"":
                    return True
        except TimeoutError:
            return False
        except OSError:
            return True

    def close(self) -> None:
        if self._socket is not None:
            try:
                self._socket.close()
            except OSError:
                pass

            self._socket = None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=3334)
    parser.add_argument("--name", default="esp32-mic-test")
    parser.add_argument("--wav", type=Path, help="16 kHz mono WAV to send")
    parser.add_argument(
        "--size",
        choices=SOUND_SIZES,
        default="full",
        help="the sound size to send, unless the page fixes another",
    )
    parser.add_argument(
        "--signal",
        type=int,
        default=-61,
        help="the Wi-Fi signal it says it hears, in dBm",
    )
    parser.add_argument(
        "--seconds",
        type=float,
        default=0,
        help="how long to send; 0 means until Ctrl+C",
    )
    parser.add_argument(
        "--outputs",
        type=int,
        default=0,
        help="stand in for the appliance: how many outputs it switches",
    )
    arguments = parser.parse_args()

    frames = wav_frames(arguments.wav) if arguments.wav else tone_frames()
    module = FakeModule(
        arguments.host,
        arguments.port,
        arguments.name,
        size=arguments.size,
        signal=arguments.signal,
        outputs=arguments.outputs,
    )

    try:
        module.connect()
    except OSError as error:
        raise SystemExit(
            f"Could not connect to {arguments.host}:{arguments.port} "
            f"({error})."
        )

    print(
        f"Connected to {arguments.host}:{arguments.port} as "
        f"{arguments.name}. Sending sound; Ctrl+C stops."
    )

    try:
        module.stream(frames, arguments.seconds or float("inf"))
    except KeyboardInterrupt:
        pass
    except OSError as error:
        print(f"The backend closed the connection ({error}).")
    finally:
        module.close()
        print(f"Sent {module.sequence * FRAME_SECONDS:.0f} s of sound.")


if __name__ == "__main__":
    main()
