import re
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator


# The name a module sends for itself, made from its hardware address,
# like "esp32-mic-2f20". It is also the name of the module's folder, so
# only these characters are allowed.
MODULE_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{2,31}$")

# More than this is not a home any more; it also keeps a stray device on
# the home network from filling the list.
MAX_MODULES = 16

# What a spoken name or the wake phrase may be: one to four plain
# English words in small letters.
SPOKEN_PATTERN = re.compile(r"^[a-z]+( [a-z]+){0,3}$")

# The names a new module's outputs get, to be changed in the page.
DEFAULT_OUTPUT_NAMES = (
    "light one",
    "light two",
    "fan one",
    "fan two",
    "socket one",
    "socket two",
    "socket three",
    "socket four",
)


def tidy_spoken(value: str) -> str:
    """Small letters, single spaces: how a spoken name is kept."""

    return " ".join(value.lower().split())


class MicModuleConfig(BaseModel):
    """One room microphone module."""

    # The hardware name the module sends. Never typed by hand.
    id: str

    # The room name typed in the page ("Hall"). Empty until it is given.
    name: str = Field(default="", max_length=40)

    # Switched off, the Pi neither stores nor plays this module's sound,
    # although the module keeps calling.
    enabled: bool = True

    # When the Pi first saw this module (Asia/Kolkata).
    first_seen_at: str = ""

    # The size the module sends its sound in. "auto": the module picks
    # it by itself, smaller when its Wi-Fi link falls behind and larger
    # again when the link is good. The others fix it. Told to the module
    # when it connects and when this changes; only modules from
    # firmware mic-module-3 on listen.
    send: Literal["auto", "full", "small", "smallest"] = "auto"

    # How strongly the module's radio sends. "auto": low while its
    # signal is very strong, as right beside its access point, where
    # the strong bursts can be heard as a buzz in the microphone; full
    # otherwise. "low" is obeyed only while the signal is strong
    # enough. Told with the sound size; only modules from firmware
    # mic-module-5 on listen.
    power: Literal["auto", "full", "low"] = "auto"

    # Only for a module that switches things (the appliance): the name
    # each of its outputs is called by in a voice command, the first
    # output first ("light one"). Empty until the module first says
    # how many outputs it has.
    output_names: list[str] = Field(default_factory=list, max_length=8)

    @field_validator("output_names")
    @classmethod
    def tidy_output_names(cls, value: list[str]) -> list[str]:
        names = [tidy_spoken(name) for name in value]

        for name in names:
            if SPOKEN_PATTERN.fullmatch(name) is None:
                raise ValueError(
                    "an output's name is one to four plain words: "
                    f"{name!r}"
                )

        if len(names) != len(set(names)):
            raise ValueError("two outputs have the same name")

        return names

    @field_validator("id")
    @classmethod
    def validate_id(cls, value: str) -> str:
        if MODULE_ID_PATTERN.fullmatch(value) is None:
            raise ValueError(
                "a module name is 3 to 32 characters: small letters, "
                "digits and '-'"
            )

        return value

    @field_validator("name")
    @classmethod
    def tidy_name(cls, value: str) -> str:
        return value.strip()


class MicSettings(BaseModel):
    """Persistent configuration for the room microphones."""

    # Off closes the port the modules call, so nothing is received.
    enabled: bool = True

    # How much sound is kept, per module.
    keep_minutes: int = Field(default=120, ge=1, le=24 * 60)

    # All modules together may use this much of the RAM disk. When it is
    # reached the oldest minute goes first, whichever module it is from,
    # so every module keeps the same length of history.
    ram_limit_mb: int = Field(default=120, ge=5, le=1000)

    # Also copy every finished minute to the USB disk, in the batches
    # the disk copy of the cameras runs anyway. On the disk the sound is
    # kept as long as the video. Does nothing while the disk copy of the
    # cameras is switched off.
    disk_copy_enabled: bool = True

    # Opus bitrate of the stored sound. A change applies the next time a
    # module connects.
    opus_bitrate_kbps: int = Field(default=32, ge=8, le=96)

    # Voice commands, for modules that switch things. Off, the Pi does
    # not listen for them at all; the wall switches and the buttons of
    # the page still work.
    voice_enabled: bool = True

    # Also understand requests spoken freely, in any words, after the
    # wake phrase: the few seconds of the request are sent to a cloud
    # service (voice_cloud.py). Only with a key of the service, which
    # is given in the page. Off, nothing ever leaves the house and
    # only the fixed sentences work.
    voice_cloud_enabled: bool = True

    # What a voice command starts with. Plain English words only: the
    # recogniser knows no made-up words.
    wake_phrase: str = "okay home"

    @field_validator("wake_phrase")
    @classmethod
    def tidy_wake_phrase(cls, value: str) -> str:
        phrase = tidy_spoken(value)

        if SPOKEN_PATTERN.fullmatch(phrase) is None:
            raise ValueError(
                "the wake phrase is one to four plain words"
            )

        return phrase

    modules: list[MicModuleConfig] = Field(
        default_factory=list,
        max_length=MAX_MODULES,
    )

    @model_validator(mode="after")
    def unique_modules(self) -> "MicSettings":
        ids = [module.id for module in self.modules]

        if len(ids) != len(set(ids)):
            raise ValueError("the same module is listed twice")

        return self

    def module(self, module_id: str) -> MicModuleConfig | None:
        for module in self.modules:
            if module.id == module_id:
                return module

        return None
