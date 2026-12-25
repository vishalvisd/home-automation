import logging
import queue
import socket
import time
from datetime import datetime
from pathlib import Path
from threading import Event, Lock, RLock, Thread, current_thread
from zoneinfo import ZoneInfo

from collections.abc import Callable

from home_automation.config.mic_settings import (
    DEFAULT_OUTPUT_NAMES,
    MAX_MODULES,
    MODULE_ID_PATTERN,
    MicSettings,
)
from home_automation.services.mic_protocol import (
    AUDIO_KINDS,
    FRAME_HELLO,
    FRAME_OUTPUTS,
    FRAME_STATUS,
    MAX_OUTPUTS,
    SAMPLE_RATE,
    SEQUENCE_MODULO,
    ProtocolError,
    SoundDecoder,
    decode_on_off,
    decode_text,
    encode_command,
    encode_output,
    encode_settings,
    read_frame,
)
from home_automation.services.mic_recorder import (
    FFMPEG_BINARY,
    MicRecorder,
    MicRecorderError,
)
from home_automation.services.mic_settings_service import MicSettingsService


LOGGER = logging.getLogger("home_automation")

LOCAL_TIME_ZONE = ZoneInfo("Asia/Kolkata")

# A caller must say who it is within this time.
HELLO_TIMEOUT_SECONDS = 10

# A module sends sound 62 times a second. Nothing at all for this long
# means it has gone without saying so (power cut, router restart), and
# the connection is closed. The module calls again by itself.
SILENCE_TIMEOUT_SECONDS = 10

# Sound the module could not send is filled with silence, so the time
# inside a file stays right. A longer hole ends the file instead; the
# next sound starts a new one.
MAX_SILENCE_FILL_SECONDS = 30

# After ffmpeg failed, wait this long before starting it again.
RECORDER_RETRY_SECONDS = 5

# If the port cannot be opened (something else has it), try again.
LISTEN_RETRY_SECONDS = 30

# One more than the modules allowed, for a module that calls again
# before its old connection is noticed as dead.
MAX_CONNECTIONS = MAX_MODULES + 4

# Live listening: how many browsers may listen at once, to all modules
# together.
MAX_LIVE_LISTENERS = 3

# Sound waiting for one live listener. A listener that falls further
# behind than this (one second) loses the oldest sound, so live stays
# live.
LIVE_QUEUE_FRAMES = 64

# A listener that has taken nothing for this long has gone away.
LIVE_STALE_SECONDS = 10



def _now_iso() -> str:
    return datetime.now(LOCAL_TIME_ZONE).isoformat(timespec="seconds")


class LiveUnavailableError(Exception):
    """Live listening cannot be started for this module right now."""


class LiveListener:
    """One browser listening live to one module."""

    def __init__(self, module_id: str) -> None:
        self.module_id = module_id
        self.frames: queue.Queue[bytes] = queue.Queue(LIVE_QUEUE_FRAMES)
        self.closed = False
        self.last_taken = time.monotonic()

    def take(self) -> bytes:
        """
        The module's raw sound that has arrived since the last call
        (16-bit, 16000 a second, mono). Empty when there is none yet.
        Never waits.
        """

        self.last_taken = time.monotonic()
        taken = []

        while True:
            try:
                taken.append(self.frames.get_nowait())
            except queue.Empty:
                break

        return b"".join(taken)


class _Session:
    """One module's connection, from its call until it ends."""

    def __init__(self, connection: socket.socket, address: str) -> None:
        self.connection = connection
        self.address = address
        self.thread = current_thread()

        self.module_id: str | None = None
        self.hello: dict[str, str] = {}
        self.health: dict[str, str] = {}
        self.health_at: str | None = None

        self.connected_at = _now_iso()
        self.last_seen_at = self.connected_at

        self.expected_sequence: int | None = None
        self.frames_received = 0
        self.frames_lost = 0

        # Turns whichever sound size the module sends into plain sound.
        self.decoder = SoundDecoder()
        # The sound size last told to the module, and a lock so two
        # threads never write to the connection at once.
        self.told_send: tuple[str, str | None] | None = None
        self.send_lock = Lock()

        self.recorder: MicRecorder | None = None
        self.recorder_error: str | None = None
        self.recorder_retry_at = 0.0

        # Only for a module that switches things: how its outputs and
        # its wall switches stand, as it last said.
        self.output_states: list[bool] | None = None
        self.switch_states: list[bool] | None = None

        self.closed = Event()

    @property
    def can_be_told(self) -> bool:
        """A module that named its sound sizes in the hello (firmware
        mic-module-3 on) also reads what the Pi sends it."""

        return bool(self.hello.get("sizes"))

    @property
    def can_restart(self) -> bool:
        """From firmware mic-module-4 on a module restarts when asked."""

        return "restart" in self.hello.get("can", "").split(",")

    @property
    def can_set_power(self) -> bool:
        """From firmware mic-module-5 on a module can be told its
        sending power."""

        return "power" in self.hello.get("can", "").split(",")

    @property
    def output_count(self) -> int:
        """How many outputs the module switches (the appliance): it
        names "outputs" in "can" and their number in the hello. 0 for
        a plain microphone module."""

        if "outputs" not in self.hello.get("can", "").split(","):
            return 0

        try:
            count = int(self.hello.get("outputs", "0"))
        except ValueError:
            return 0

        return count if 1 <= count <= MAX_OUTPUTS else 0

    def close(self) -> None:
        """Safe from any thread: makes the session's own thread stop."""

        self.closed.set()

        try:
            self.connection.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

        try:
            self.connection.close()
        except OSError:
            pass


class MicReceiverService:
    """
    Takes the calls of the room microphone modules.

    Each module calls the Pi on one TCP port, says its name and then
    sends its sound without end (the frames are described in
    mic_protocol.py). The Pi never calls a module, so a module needs no
    fixed address. The one thing the Pi sends back, on that same
    connection, is the sound size the owner chose for the module. For
    every connected module this service:

    - adds it to the list in runtime/mics.json the first time it is
      seen, switched on;
    - hands its sound to a MicRecorder, which stores it on the RAM disk;
    - remembers what it says about its own health, for the page.

    A module that is switched off in the list stays connected, so its
    health is still seen, but its sound is thrown away.

    Whatever goes wrong here must never disturb the rest of the
    backend: every thread catches its own errors, and a port that
    cannot be opened is only reported.
    """

    def __init__(
        self,
        settings_service: MicSettingsService,
        storage_directory: Path,
        port: int,
        host: str = "0.0.0.0",
        segment_seconds: int = 60,
    ) -> None:
        self._settings_service = settings_service
        self._storage_directory = storage_directory
        self._port = port
        self._host = host
        self._segment_seconds = segment_seconds

        self._lock = RLock()
        self._stop_event = Event()
        self._thread: Thread | None = None

        # Read on every sound frame, so kept in memory. Replaced as a
        # whole whenever the settings change.
        self._settings: MicSettings = settings_service.get()

        self._listening = False
        self._last_error: str | None = None

        # Browsers listening live. Replaced as a whole on every change,
        # so the sound path can read it without a lock.
        self._listeners: tuple[LiveListener, ...] = ()

        # Who else gets the sound of the modules that switch things:
        # the listener for voice commands. Called with the module's
        # name and 16 ms of plain sound; it must never wait.
        self._sound_tap: Callable[[str, bytes], None] | None = None
        # Told whenever the settings change, from the page or because
        # a module was added or named its outputs.
        self._settings_listener: Callable[[MicSettings], None] | None = None

        # Connections that have said who they are, by module name.
        self._sessions: dict[str, _Session] = {}
        # Every open connection, also those that have not said it yet.
        self._connections: set[_Session] = set()

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    def start(self) -> None:
        with self._lock:
            if self._thread is not None:
                return

            self._stop_event.clear()
            self._thread = Thread(
                target=self._listen,
                name="mic-receiver",
                daemon=True,
            )
            self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()

        with self._lock:
            thread = self._thread
            self._thread = None

        if thread is not None:
            thread.join(timeout=10)

        self._close_all()

    def apply_settings(self, settings: MicSettings) -> None:
        """Take over settings that were just saved from the page."""

        with self._lock:
            self._settings = settings.model_copy(deep=True)
            known = {module.id for module in settings.modules}
            removed = [
                session
                for module_id, session in self._sessions.items()
                if module_id not in known
            ]

        # A module taken off the list is cut off, and its last file is
        # finished before this returns. If the module is still powered
        # it calls again and is added as a new one.
        for session in removed:
            session.close()

        for session in removed:
            if session.thread is not current_thread():
                session.thread.join(timeout=8)

        self._settings_changed()

        # A changed sound size goes to its module at once.
        with self._lock:
            connected = list(self._sessions.values())

        for session in connected:
            self._tell_send(session)

        # Nobody listens live to a module that is off or gone.
        for listener in self._listeners:
            module = settings.module(listener.module_id)

            if not settings.enabled or module is None or not module.enabled:
                self.close_live(listener)

    def restart_module(self, module_id: str) -> None:
        """
        Ask a module to start again, as after a power cut (the Restart
        button of the page). It joins the Wi-Fi afresh and calls again
        a few seconds later. Raises LiveUnavailableError with the
        reason when the module cannot be asked.
        """

        with self._lock:
            session = self._sessions.get(module_id)

        if session is None:
            raise LiveUnavailableError(
                "This module is not connected, so it cannot be asked."
            )

        if not session.can_restart:
            raise LiveUnavailableError(
                "This module's firmware cannot restart when asked."
            )

        with session.send_lock:
            try:
                session.connection.sendall(encode_command("restart"))
            except OSError as error:
                raise LiveUnavailableError(
                    f"The module could not be reached: {error}"
                ) from error

        LOGGER.info("Microphone module %s asked to restart", module_id)

    def set_settings_listener(
        self,
        listener: Callable[[MicSettings], None] | None,
    ) -> None:
        """Tell "listener" every change of the settings (the listener
        for voice commands needs the wake phrase and the names)."""

        self._settings_listener = listener

    def _settings_changed(self) -> None:
        listener = self._settings_listener

        if listener is None:
            return

        try:
            listener(self._settings)
        except Exception:
            LOGGER.exception("The settings could not be passed on")

    def set_sound_tap(
        self,
        tap: Callable[[str, bytes], None] | None,
    ) -> None:
        """Hand the sound of every module that switches things to
        "tap" as it arrives (the listener for voice commands)."""

        self._sound_tap = tap

    def set_output(self, module_id: str, number: int, on: bool) -> None:
        """
        Set one output of a module that switches things (a voice
        command, or a button of the page). Outputs are numbered from
        1. Raises LiveUnavailableError with the reason when the module
        cannot be asked.
        """

        with self._lock:
            session = self._sessions.get(module_id)

        if session is None:
            raise LiveUnavailableError(
                "This module is not connected, so it cannot be asked."
            )

        if not 1 <= number <= session.output_count:
            raise LiveUnavailableError(
                f"This module has no output {number}."
            )

        with session.send_lock:
            try:
                session.connection.sendall(encode_output(number, on))
            except OSError as error:
                raise LiveUnavailableError(
                    f"The module could not be reached: {error}"
                ) from error

        LOGGER.info(
            "Module %s asked: output %s %s",
            module_id,
            number,
            "on" if on else "off",
        )

    def open_live(self, module_id: str) -> LiveListener:
        """
        Start passing a module's sound on to one browser. The caller
        keeps calling listener.take() and must call close_live() at the
        end.
        """

        with self._lock:
            module = self._settings.module(module_id)

            if module is None:
                raise KeyError(module_id)

            if not self._settings.enabled:
                raise LiveUnavailableError(
                    "The microphones are switched off."
                )

            if not module.enabled:
                raise LiveUnavailableError("This module is switched off.")

            self._drop_stale_listeners()

            if len(self._listeners) >= MAX_LIVE_LISTENERS:
                raise LiveUnavailableError(
                    f"{MAX_LIVE_LISTENERS} listeners are already "
                    "listening live. Stop one first."
                )

            listener = LiveListener(module_id)
            self._listeners = (*self._listeners, listener)

        LOGGER.info("Live listening started: %s", module_id)

        return listener

    def close_live(self, listener: LiveListener) -> None:
        listener.closed = True

        with self._lock:
            if listener not in self._listeners:
                return

            self._listeners = tuple(
                other for other in self._listeners if other is not listener
            )

        LOGGER.info("Live listening ended: %s", listener.module_id)

    def files_in_use(self) -> set[Path]:
        """The files being written right now; never to be deleted."""

        with self._lock:
            sessions = list(self._sessions.values())

        in_use: set[Path] = set()

        for session in sessions:
            recorder = session.recorder

            if recorder is not None:
                current = recorder.current_file

                if current is not None:
                    in_use.add(current)

        return in_use

    def status(self) -> dict:
        self._drop_stale_listeners()

        with self._lock:
            settings = self._settings
            sessions = dict(self._sessions)
            listening = self._listening
            last_error = self._last_error

        modules = []

        for module in settings.modules:
            session = sessions.get(module.id)
            entry: dict[str, object] = {
                "id": module.id,
                "name": module.name,
                "enabled": module.enabled,
                "first_seen_at": module.first_seen_at,
                "connected": session is not None,
                # The sound size asked for; what the module really
                # uses is in its health ("send").
                "send": module.send,
                "can_be_told": session is not None and session.can_be_told,
                "can_restart": session is not None and session.can_restart,
                # The sending power asked for; what the module really
                # uses is in its health ("power").
                "power": module.power,
                "can_set_power": (
                    session is not None and session.can_set_power
                ),
                # For a module that switches things: what its outputs
                # are called in a voice command. Empty for a plain
                # microphone module.
                "output_names": list(module.output_names),
            }

            if session is not None:
                recorder = session.recorder

                entry.update(
                    {
                        "address": session.address,
                        "connected_at": session.connected_at,
                        "last_seen_at": session.last_seen_at,
                        "firmware_version": session.hello.get("version"),
                        "firmware_build": session.hello.get("build"),
                        "health": dict(session.health),
                        "health_at": session.health_at,
                        "frames_received": session.frames_received,
                        "frames_lost": session.frames_lost,
                        "recording": (
                            recorder is not None and recorder.running
                        ),
                        "recorder_error": session.recorder_error,
                        "outputs": session.output_count,
                        "output_states": session.output_states,
                        "switch_states": session.switch_states,
                    }
                )

            modules.append(entry)

        return {
            "enabled": settings.enabled,
            "port": self._port,
            "live_listeners": [
                listener.module_id for listener in self._listeners
            ],
            "listening": listening,
            "last_error": last_error,
            "ffmpeg_found": FFMPEG_BINARY is not None,
            "modules": modules,
        }

    # ------------------------------------------------------------------
    # Listening
    # ------------------------------------------------------------------

    def _listen(self) -> None:
        """Runs until stop(). An error here only costs a short wait."""

        while not self._stop_event.is_set():
            try:
                self._listen_until_stopped()
            except Exception:
                LOGGER.exception(
                    "Microphone receiver failed; starting it again in "
                    "%s seconds",
                    LISTEN_RETRY_SECONDS,
                )
                self._set_listening(
                    False,
                    "The receiver failed and is starting again; "
                    "see the log.",
                )
                self._stop_event.wait(LISTEN_RETRY_SECONDS)

    def _listen_until_stopped(self) -> None:
        """
        Keep the port open while the settings say "enabled", closed
        while they say off.
        """

        server: socket.socket | None = None
        retry_at = 0.0

        try:
            while not self._stop_event.is_set():
                wanted = self._settings.enabled

                if not wanted and server is not None:
                    server.close()
                    server = None
                    self._set_listening(False, None)
                    self._close_all()
                    LOGGER.info("Microphones switched off: port closed")

                if wanted and server is None and time.monotonic() >= retry_at:
                    try:
                        server = self._open_port()
                        self._set_listening(True, None)
                        LOGGER.info(
                            "Waiting for microphone modules on port %s",
                            self._port,
                        )
                    except OSError as error:
                        retry_at = time.monotonic() + LISTEN_RETRY_SECONDS
                        self._set_listening(
                            False,
                            f"Cannot open port {self._port}: {error}",
                        )
                        LOGGER.error(
                            "Microphones: cannot open port %s (%s); "
                            "trying again in %s seconds",
                            self._port,
                            error,
                            LISTEN_RETRY_SECONDS,
                        )

                if server is None:
                    self._stop_event.wait(1)
                    continue

                try:
                    connection, address = server.accept()
                except TimeoutError:
                    continue
                except OSError as error:
                    LOGGER.error("Microphones: accept failed: %s", error)
                    self._stop_event.wait(1)
                    continue

                Thread(
                    target=self._serve,
                    args=(connection, address[0]),
                    name=f"mic-module-{address[0]}",
                    daemon=True,
                ).start()
        finally:
            if server is not None:
                server.close()

            self._set_listening(False, self._last_error)

    def _open_port(self) -> socket.socket:
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)

        try:
            server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            server.bind((self._host, self._port))
            server.listen(MAX_CONNECTIONS)
            # So the loop can look at the stop request once a second.
            server.settimeout(1)
        except OSError:
            server.close()
            raise

        return server

    def _set_listening(self, listening: bool, error: str | None) -> None:
        with self._lock:
            self._listening = listening
            self._last_error = error

    def _close_all(self) -> None:
        with self._lock:
            connections = list(self._connections)

        for session in connections:
            session.close()

        for session in connections:
            if session.thread is not current_thread():
                session.thread.join(timeout=8)

    # ------------------------------------------------------------------
    # One connection
    # ------------------------------------------------------------------

    def _serve(self, connection: socket.socket, address: str) -> None:
        session = _Session(connection, address)

        with self._lock:
            too_many = len(self._connections) >= MAX_CONNECTIONS

            if not too_many:
                self._connections.add(session)

        if too_many:
            session.close()
            return

        reason = "connection closed"

        try:
            self._greet(session)
            self._receive(session)
        except ProtocolError as error:
            reason = str(error)
        except TimeoutError:
            reason = f"silent for {SILENCE_TIMEOUT_SECONDS} seconds"
        except (ConnectionError, OSError) as error:
            reason = str(error) or "connection closed"
        except Exception:
            reason = "error, see the log"
            LOGGER.exception("Microphone connection failed: %s", address)
        finally:
            self._end(session, reason)

    def _greet(self, session: _Session) -> None:
        """Wait for the hello, then make room for this module."""

        session.connection.settimeout(HELLO_TIMEOUT_SECONDS)

        kind, payload = read_frame(self._reader(session))

        if kind != FRAME_HELLO:
            raise ProtocolError("the first frame was not a hello")

        hello = decode_text(payload)
        module_id = hello.get("name", "")

        if MODULE_ID_PATTERN.fullmatch(module_id) is None:
            raise ProtocolError("the hello carries no usable name")

        if hello.get("rate") != str(SAMPLE_RATE):
            raise ProtocolError(
                f"the module sends {hello.get('rate')} samples a second; "
                f"only {SAMPLE_RATE} is understood"
            )

        module, is_new = self._settings_service.register_module(module_id)

        if module is None:
            raise ProtocolError(
                f"the list is full ({MAX_MODULES} modules); "
                f"{module_id} was not added"
            )

        if is_new:
            with self._lock:
                self._settings = self._settings_service.get()

            LOGGER.info("New microphone module added: %s", module_id)
            self._settings_changed()

        # The same module calling again replaces its old connection.
        # Wait for the old one to finish its file first, so two
        # recorders never write into the same folder at once.
        with self._lock:
            previous = self._sessions.get(module_id)

        if previous is not None:
            previous.close()
            previous.thread.join(timeout=8)

        session.module_id = module_id
        session.hello = hello

        with self._lock:
            self._sessions[module_id] = session

        LOGGER.info(
            "Microphone module connected: %s (%s, firmware %s)",
            module_id,
            session.address,
            hello.get("version", "unknown"),
        )

        self._name_outputs(session)
        self._tell_send(session)

    def _name_outputs(self, session: _Session) -> None:
        """A module that switches things gets a spoken name for each
        output the first time it says how many it has."""

        count = session.output_count

        if count == 0:
            return

        settings = self._settings_service.get()
        module = settings.module(session.module_id or "")

        if module is None or len(module.output_names) == count:
            return

        names = list(module.output_names[:count])

        for name in DEFAULT_OUTPUT_NAMES:
            if len(names) >= count:
                break

            if name not in names:
                names.append(name)

        module.output_names = names
        self._settings_service.save(settings)

        with self._lock:
            self._settings = settings.model_copy(deep=True)

        self._settings_changed()

        LOGGER.info(
            "Module %s switches %s outputs: %s",
            session.module_id,
            count,
            ", ".join(names),
        )

    def _tell_send(self, session: _Session) -> None:
        """
        Tell a module the sound size, and the sending power if it
        understands that, which the owner chose for it, if it listens
        and has not been told this already. It goes over the
        connection the module itself opened.
        """

        if not session.can_be_told or session.closed.is_set():
            return

        module = self._settings.module(session.module_id or "")

        if module is None:
            return

        power = module.power if session.can_set_power else None
        wanted = (module.send, power)

        with session.send_lock:
            if session.told_send == wanted:
                return

            try:
                session.connection.sendall(
                    encode_settings(module.send, power)
                )
            except OSError:
                # The connection is ending; the module is told again
                # when it calls next.
                return

            session.told_send = wanted

        LOGGER.info(
            "Microphone module %s told: sound size %s%s",
            session.module_id,
            module.send,
            "" if power is None else f", sending power {power}",
        )

    def _receive(self, session: _Session) -> None:
        session.connection.settimeout(SILENCE_TIMEOUT_SECONDS)
        read_exactly = self._reader(session)

        while not session.closed.is_set() and not self._stop_event.is_set():
            kind, payload = read_frame(read_exactly)
            session.last_seen_at = _now_iso()

            if kind in AUDIO_KINDS:
                sequence, pcm = session.decoder.decode(kind, payload)
                self._handle_audio(session, sequence, pcm)
            elif kind == FRAME_STATUS:
                session.health = decode_text(payload)
                session.health_at = session.last_seen_at
            elif kind == FRAME_OUTPUTS and session.output_count:
                said = decode_text(payload)
                count = session.output_count
                session.output_states = decode_on_off(
                    said.get("outputs", ""), count
                )
                session.switch_states = decode_on_off(
                    said.get("switches", ""), count
                )
            # Any other kind is from a newer firmware: skipped.

    def _end(self, session: _Session, reason: str) -> None:
        self._stop_recorder(session)
        session.close()

        with self._lock:
            self._connections.discard(session)

            was_current = (
                session.module_id is not None
                and self._sessions.get(session.module_id) is session
            )

            if was_current:
                del self._sessions[session.module_id]

        if session.module_id is not None:
            LOGGER.info(
                "Microphone module disconnected: %s (%s)",
                session.module_id,
                reason,
            )
        elif reason != "connection closed":
            LOGGER.warning(
                "Microphone port: caller %s refused (%s)",
                session.address,
                reason,
            )

    @staticmethod
    def _reader(session: _Session):
        connection = session.connection

        def read_exactly(count: int) -> bytes:
            chunks = bytearray()

            while len(chunks) < count:
                chunk = connection.recv(count - len(chunks))

                if not chunk:
                    raise ConnectionError("connection closed")

                chunks += chunk

            return bytes(chunks)

        return read_exactly

    # ------------------------------------------------------------------
    # Sound
    # ------------------------------------------------------------------

    def _handle_audio(
        self,
        session: _Session,
        sequence: int,
        pcm: bytes,
    ) -> None:
        lost = self._frames_lost_before(session, sequence)

        session.frames_received += 1
        session.frames_lost += lost

        module = self._settings.module(session.module_id or "")

        if module is None or not module.enabled:
            self._stop_recorder(session)
            self._end_live(session.module_id)
            return

        # Live listeners get the sound as it comes, without the silence
        # that fills a hole in the stored copy.
        if self._listeners:
            self._publish(session.module_id, pcm)

        # So does the listener for voice commands, for a module that
        # switches things.
        tap = self._sound_tap

        if tap is not None and session.output_count:
            try:
                tap(session.module_id or "", pcm)
            except Exception:
                LOGGER.exception("The voice listener failed on a frame")
                self._sound_tap = None

        if lost:
            samples_per_frame = len(pcm) // 2
            max_fill = MAX_SILENCE_FILL_SECONDS * SAMPLE_RATE

            if lost * samples_per_frame <= max_fill:
                pcm = bytes(lost * len(pcm)) + pcm
            else:
                # Too long a hole to fill: end the file here. The
                # recorder started below names its file by the time now.
                self._stop_recorder(session)

        self._record(session, pcm)

    def _publish(self, module_id: str | None, pcm: bytes) -> None:
        now = time.monotonic()

        for listener in self._listeners:
            if listener.module_id != module_id or listener.closed:
                continue

            if now - listener.last_taken > LIVE_STALE_SECONDS:
                self.close_live(listener)
                continue

            try:
                listener.frames.put_nowait(pcm)
            except queue.Full:
                # The browser is behind: the oldest sound makes room.
                try:
                    listener.frames.get_nowait()
                    listener.frames.put_nowait(pcm)
                except (queue.Empty, queue.Full):
                    pass

    def _end_live(self, module_id: str | None) -> None:
        """A module that is switched off is not listened to either."""

        for listener in self._listeners:
            if listener.module_id == module_id:
                self.close_live(listener)

    def _drop_stale_listeners(self) -> None:
        now = time.monotonic()

        for listener in self._listeners:
            if now - listener.last_taken > LIVE_STALE_SECONDS:
                self.close_live(listener)

    @staticmethod
    def _frames_lost_before(session: _Session, sequence: int) -> int:
        expected = session.expected_sequence
        session.expected_sequence = (sequence + 1) % SEQUENCE_MODULO

        if expected is None:
            return 0

        lost = (sequence - expected) % SEQUENCE_MODULO

        # A counter that went backwards means the module started again;
        # nothing can be said about what was lost.
        if lost > SEQUENCE_MODULO // 2:
            return 0

        return lost

    def _record(self, session: _Session, pcm: bytes) -> None:
        recorder = session.recorder

        if recorder is None:
            if time.monotonic() < session.recorder_retry_at:
                return

            recorder = MicRecorder(
                session.module_id or "unknown",
                self._storage_directory / (session.module_id or "unknown"),
                self._settings.opus_bitrate_kbps,
                self._segment_seconds,
            )

            try:
                recorder.start()
            except MicRecorderError as error:
                self._recorder_failed(session, str(error))
                return

            session.recorder = recorder
            session.recorder_error = None

        try:
            recorder.write(pcm)
        except MicRecorderError as error:
            self._stop_recorder(session)
            self._recorder_failed(session, str(error))

    def _recorder_failed(self, session: _Session, detail: str) -> None:
        session.recorder_retry_at = time.monotonic() + RECORDER_RETRY_SECONDS

        # Said once, not 62 times a second.
        if session.recorder_error != detail:
            LOGGER.error(
                "Microphone sound of %s is not being stored: %s",
                session.module_id,
                detail,
            )

        session.recorder_error = detail

    @staticmethod
    def _stop_recorder(session: _Session) -> None:
        recorder = session.recorder

        if recorder is None:
            return

        # The recorder stays known until ffmpeg has finished its last
        # file, so that file counts as "in use" up to the end.
        try:
            recorder.stop()
        except Exception:
            LOGGER.exception(
                "Error while stopping the microphone recorder: %s",
                session.module_id,
            )
        finally:
            session.recorder = None
