"""
The addresses of the "Smart Switches" tab: the outputs of the modules
that switch things, and the voice commands.

Open on purpose, by the owner's decision of 26 Dec 2026: no password
at all, neither for looking nor for the buttons. Anyone who has the
page may switch an output, change the names and the wake phrase, and
give or remove the key of the cloud service.

What these addresses say is kept to the switching. A module that
switches things is also a room module with more to it, and none of
that may show here: no other module, and no word of the rest in any
answer or refusal. So every answer is put together here, field by
field, and a module without outputs counts as unknown.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field

from home_automation.api.routes import mics
from home_automation.config.mic_settings import (
    SPOKEN_PATTERN,
    MicModuleConfig,
    MicSettings,
    tidy_spoken,
)
from home_automation.services.mic_receiver_service import MicReceiverService
from home_automation.services.mic_settings_service import MicSettingsService
from home_automation.services.mic_store_service import MicStoreService
from home_automation.services.voice_service import VoiceService


router = APIRouter(
    prefix="/api/appliance",
    tags=["appliance"],
)

NOT_STARTED = "This part of the backend did not start."
VOICE_NOT_STARTED = "Voice commands did not start. See the backend log."

# What the tab is told about one heard command, and nothing else.
HEARD_FIELDS = (
    "at",
    "module",
    "heard",
    "result",
    "output",
    "on",
    "by",
    "sure",
    "answer_seconds",
)


def _service(request: Request, name: str):
    service = getattr(request.app.state, name, None)

    if service is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=NOT_STARTED,
        )

    return service


def _settings_service(request: Request) -> MicSettingsService:
    return _service(request, "mic_settings_service")


def _receiver(request: Request) -> MicReceiverService:
    return _service(request, "mic_receiver_service")


def _store(request: Request) -> MicStoreService:
    return _service(request, "mic_store_service")


SettingsDependency = Annotated[MicSettingsService, Depends(_settings_service)]
ReceiverDependency = Annotated[MicReceiverService, Depends(_receiver)]
StoreDependency = Annotated[MicStoreService, Depends(_store)]


class NamesBody(BaseModel):
    output_names: list[str] = Field(max_length=8)


class VoiceBody(BaseModel):
    # Left out, a setting stays as it is.
    voice_enabled: bool | None = None
    wake_phrase: str | None = Field(default=None, max_length=60)
    voice_cloud_enabled: bool | None = None


def _board(settings: MicSettings, module_id: str) -> MicModuleConfig:
    """The module, when it is one that switches things."""

    module = settings.module(module_id)

    if module is None or not module.output_names:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Unknown switch board: {module_id}",
        )

    return module


def _heard_view(line: dict) -> dict:
    told = {key: line[key] for key in HEARD_FIELDS if key in line}

    if "sound_seconds" in line:
        # How long the request was that went to the cloud service.
        told["sent_seconds"] = line["sound_seconds"]

    return told


def _voice_view(voice: VoiceService | None) -> dict:
    if voice is None:
        return {
            "available": False,
            "unavailable_reason": VOICE_NOT_STARTED,
            "heard": [],
            "cloud": None,
        }

    told = voice.status()
    cloud = told.get("cloud") or {}

    return {
        "available": told["available"],
        "unavailable_reason": told["unavailable_reason"],
        "heard": [_heard_view(line) for line in told["heard"]],
        "cloud": {
            "key_set": bool(cloud.get("key_set")),
            "last_error": cloud.get("last_error"),
        },
    }


def _view(
    settings: MicSettings,
    receiver: MicReceiverService,
    voice: VoiceService | None,
) -> dict:
    """Everything the tab shows."""

    health = {
        module["id"]: module for module in receiver.status()["modules"]
    }
    boards = []

    for module in settings.modules:
        if not module.output_names:
            continue

        now = health.get(module.id, {})
        boards.append(
            {
                "id": module.id,
                "name": module.name,
                "connected": bool(now.get("connected")),
                "output_names": list(module.output_names),
                "output_states": now.get("output_states"),
                "switch_states": now.get("switch_states"),
            }
        )

    return {
        "boards": boards,
        "settings": {
            "voice_enabled": settings.voice_enabled,
            "wake_phrase": settings.wake_phrase,
            "voice_cloud_enabled": settings.voice_cloud_enabled,
        },
        "voice": _voice_view(voice),
    }


def _spoken(text: str, what: str) -> str:
    """A spoken name as it is kept, or a refusal in the tab's words."""

    tidy = tidy_spoken(text)

    if SPOKEN_PATTERN.fullmatch(tidy) is None:
        raise HTTPException(
            status_code=422,
            detail=(
                f"{what} is one to four plain English words, without "
                f"digits: \"{text.strip()}\""
            ),
        )

    return tidy


@router.get("")
def appliance_state(
    service: SettingsDependency,
    receiver: ReceiverDependency,
    voice: mics.VoiceDependency,
) -> dict:
    """The switch boards with their outputs, and the voice commands."""

    return _view(service.get(), receiver, voice)


@router.post("/{module_id}/outputs/{number}")
def set_output(
    module_id: str,
    number: int,
    body: mics.OutputBody,
    service: SettingsDependency,
    receiver: ReceiverDependency,
) -> dict:
    """Switch one output on or off, as a voice command would."""

    _board(service.get(), module_id)

    return mics.set_output(module_id, number, body, service, receiver)


@router.put("/{module_id}/names")
def save_names(
    module_id: str,
    body: NamesBody,
    service: SettingsDependency,
    receiver: ReceiverDependency,
    voice: mics.VoiceDependency,
) -> dict:
    """The spoken names of a board's outputs, the first output first."""

    module = _board(service.get(), module_id)

    if len(body.output_names) != len(module.output_names):
        raise HTTPException(
            status_code=422,
            detail=(
                f"This board has {len(module.output_names)} outputs; "
                "give a name for each."
            ),
        )

    names = [_spoken(name, "An output's name") for name in body.output_names]

    if len(names) != len(set(names)):
        raise HTTPException(
            status_code=422,
            detail="Two outputs have the same name.",
        )

    # The rest of the module stays as it is.
    mics.save_module(
        module_id,
        mics.ModuleUpdate(
            name=module.name,
            enabled=module.enabled,
            output_names=names,
        ),
        service,
        receiver,
        voice,
    )

    return _view(service.get(), receiver, voice)


@router.put("/voice")
def save_voice(
    body: VoiceBody,
    service: SettingsDependency,
    receiver: ReceiverDependency,
    store: StoreDependency,
    voice: mics.VoiceDependency,
) -> dict:
    """Voice commands on or off, the wake phrase, and whether freely
    spoken requests are understood."""

    current = service.get()
    wake_phrase = (
        None
        if body.wake_phrase is None
        else _spoken(body.wake_phrase, "The wake phrase")
    )

    # Saved with the other general settings, which stay as they are.
    mics.save_settings(
        mics.GeneralSettingsUpdate(
            enabled=current.enabled,
            keep_minutes=current.keep_minutes,
            ram_limit_mb=current.ram_limit_mb,
            opus_bitrate_kbps=current.opus_bitrate_kbps,
            disk_copy_enabled=current.disk_copy_enabled,
            voice_enabled=body.voice_enabled,
            wake_phrase=wake_phrase,
            voice_cloud_enabled=body.voice_cloud_enabled,
        ),
        service,
        receiver,
        store,
        voice,
    )

    return _view(service.get(), receiver, voice)


@router.put("/voice/key")
def save_voice_key(
    body: mics.CloudKeyBody,
    service: SettingsDependency,
    receiver: ReceiverDependency,
    voice: mics.VoiceDependency,
    cloud_and_keys: mics.VoiceCloudDependency,
) -> dict:
    """Give the key of the cloud service that understands freely
    spoken requests, or take it away with an empty one. It is tried
    with the service first, and never sent back."""

    mics.save_voice_key(body, voice, cloud_and_keys)

    return _view(service.get(), receiver, voice)
