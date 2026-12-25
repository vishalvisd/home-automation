import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from home_automation.api.routes import (
    admin,
    appliance,
    automations,
    cameras,
    health,
    mics,
    public_ip,
    recordings,
    relays,
    system,
    visitors,
    watering,
)
from home_automation.api.visitor_middleware import VisitorMiddleware
from home_automation.config.application import (
    ADMIN_PASSPHRASE_FILE,
    AUTOMATION_RUNTIME_DIRECTORY,
    AUTOMATION_TEMPLATE_DIRECTORY,
    CAMERA_PRESET_STATE_FILE,
    CAMERA_SETTINGS_FILE,
    CLOUD_ROTATION_STATE_FILE,
    DISK_ACTIVITY_LOG_FILE,
    RECORDING_STATS_FILE,
    FRONTEND_DIST_DIRECTORY,
    GO2RTC_CONFIG_FILE,
    GO2RTC_SERVICE_NAME,
    LIVE_VIEW_PORT,
    MIC_LISTEN_PORT,
    MIC_PASSPHRASE_FILE,
    MIC_SETTINGS_FILE,
    MIC_STORAGE_DIRECTORY,
    VOICE_CLOUD_KEY_FILE,
    VOICE_MODEL_DIRECTORY,
    OLD_AUTOMATION_PASSPHRASE_FILE,
    PUBLIC_IP_SETTINGS_FILE,
    PUBLIC_IP_STATE_FILE,
    VISITOR_NAMES_FILE,
    VISITOR_STATE_FILE,
    WATERING_SCHEDULE_STATE_FILE,
    WATERING_SETTINGS_FILE,
    BACKBLAZE_CREDENTIALS_FILE,
)
from home_automation.config.logging import configure_logging
from home_automation.config.relays import RELAYS_BY_KEY
from home_automation.services.archive_service import ArchiveService
from home_automation.services.visitor_service import VisitorService
from home_automation.services.clip_download_service import (
    ClipDownloadService,
)
from home_automation.services.cloud_clip_source import CloudClipSource
from home_automation.services.disk_activity_log import DiskActivityLog
from home_automation.services.automation_script_service import (
    AutomationScriptService,
)
from home_automation.services.camera_recorder_service import (
    CameraRecorderService,
)
from home_automation.services.camera_preset_service import (
    CameraPresetService,
)
from home_automation.services.camera_settings_service import (
    CameraSettingsService,
)
from home_automation.services.live_view_service import LiveViewService
from home_automation.services.mic_disk_copy import MicDiskCopy
from home_automation.services.mic_receiver_service import MicReceiverService
from home_automation.services.mic_settings_service import MicSettingsService
from home_automation.services.mic_store_service import MicStoreService
from home_automation.services.voice_cloud import (
    CloudKeyService,
    GeminiDecision,
)
from home_automation.services.voice_service import VoiceService, VoskMaker
from home_automation.services.passphrase_service import PassphraseService
from home_automation.services.public_ip_service import PublicIpService
from home_automation.services.recording_stats_service import (
    RecordingStatsService,
)
from home_automation.services.relay_manager import RelayManager
from home_automation.services.system_status_service import SystemStatusService
from home_automation.services.router_restart_service import (
    RouterRestartService,
)
from home_automation.services.watering_scheduler_service import (
    WateringSchedulerService,
)
from home_automation.services.watering_service import WateringService
from home_automation.services.watering_settings_service import (
    WateringSettingsService,
)
from home_automation.services.camera_upload_service import (
    CameraUploadService,
)

from home_automation.services.backblaze_credentials_service import (
    BackblazeCredentialsService,
)

from home_automation.services.backblaze_b2_storage_provider import (
    BackblazeB2StorageProvider,
)
from home_automation.services.cloud_rotation_service import (
    CloudRotationService,
)

LOGGER = logging.getLogger("home_automation")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """
    Create application services for the complete backend lifetime.
    """

    configure_logging()

    relay_manager = RelayManager()

    watering_settings_service = WateringSettingsService(
        WATERING_SETTINGS_FILE
    )

    watering_service = WateringService(
        relay_manager,
        watering_settings_service,
    )

    watering_scheduler_service = WateringSchedulerService(
        watering_settings_service,
        watering_service,
        WATERING_SCHEDULE_STATE_FILE,
    )

    automation_script_service = AutomationScriptService(
        AUTOMATION_TEMPLATE_DIRECTORY,
        AUTOMATION_RUNTIME_DIRECTORY,
    )

    _keep_old_automation_passphrase()

    admin_passphrase_service = PassphraseService(
        ADMIN_PASSPHRASE_FILE,
        label="Admin",
    )

    camera_settings_service = CameraSettingsService(
        CAMERA_SETTINGS_FILE
    )

    backblaze_credentials_service = (
        BackblazeCredentialsService(
            BACKBLAZE_CREDENTIALS_FILE
        )
    )

    # Old installs kept one key pair and the bucket name in cameras.json.
    # Fold them into a one-account list once.
    backblaze_credentials_service.migrate_single_key(
        _legacy_bucket_name(CAMERA_SETTINGS_FILE)
    )

    cloud_rotation_service = CloudRotationService(
        backblaze_credentials_service,
        CLOUD_ROTATION_STATE_FILE,
    )

    backblaze_b2_storage_provider = BackblazeB2StorageProvider(
        camera_settings_service,
        cloud_rotation_service,
    )

    recording_stats_service = RecordingStatsService(RECORDING_STATS_FILE)

    router_restart_service = RouterRestartService(
        camera_settings_service,
        relay_manager,
    )

    camera_upload_service = CameraUploadService(
        camera_settings_service,
        backblaze_b2_storage_provider,
        recording_stats_service,
        cloud_rotation_service,
        router_restart_service,
    )

    archive_service = ArchiveService(
        camera_settings_service,
        recording_stats_service,
        DiskActivityLog(DISK_ACTIVITY_LOG_FILE),
    )

    # Downloads from the Recordings tab: reads the disk copy and the
    # cloud copy, changes neither.
    clip_download_service = ClipDownloadService(
        camera_settings_service,
        archive_service,
        CloudClipSource(backblaze_credentials_service),
    )

    camera_recorder_service = CameraRecorderService(
        camera_settings_service,
        camera_upload_service,
        archive_service,
        recording_stats_service,
    )

    # The Pi's own readings for the banner. It only reads, and only
    # when a page asks.
    system_status_service = SystemStatusService(
        camera_settings_service,
        camera_recorder_service,
        camera_upload_service,
        archive_service,
    )

    camera_preset_service = CameraPresetService(
        camera_settings_service,
        CAMERA_PRESET_STATE_FILE,
    )

    live_view_service = LiveViewService(
        camera_settings_service,
        GO2RTC_CONFIG_FILE,
        GO2RTC_SERVICE_NAME,
        LIVE_VIEW_PORT,
    )

    app.state.relay_manager = relay_manager
    app.state.watering_settings_service = watering_settings_service
    app.state.watering_service = watering_service
    app.state.watering_scheduler_service = watering_scheduler_service
    app.state.automation_script_service = automation_script_service
    app.state.admin_passphrase_service = admin_passphrase_service
    app.state.camera_settings_service = camera_settings_service
    app.state.camera_recorder_service = camera_recorder_service
    app.state.camera_upload_service = camera_upload_service
    app.state.archive_service = archive_service
    app.state.clip_download_service = clip_download_service
    app.state.system_status_service = system_status_service
    app.state.camera_preset_service = camera_preset_service
    app.state.backblaze_credentials_service = backblaze_credentials_service
    app.state.cloud_rotation_service = cloud_rotation_service
    app.state.router_restart_service = router_restart_service
    app.state.live_view_service = live_view_service

    mic_receiver_service, mic_store_service = _start_microphones(
        app,
        camera_settings_service,
        archive_service,
    )

    public_ip_service = _start_public_ip(app)
    visitor_service = _start_visitors(app)

    watering_scheduler_service.start()
    camera_preset_service.start()
    archive_service.start()
    camera_recorder_service.start_if_enabled()

    # Keep go2rtc's camera list in step with ours. Harmless when go2rtc
    # is not installed: it only logs a warning.
    live_view_service.sync()

    try:
        yield

    finally:
        if visitor_service is not None:
            # So an update of the backend keeps the history (RAM disk).
            visitor_service.save()

        if public_ip_service is not None:
            public_ip_service.stop()

        voice_service = getattr(app.state, "voice_service", None)

        if voice_service is not None:
            voice_service.stop()

        _stop_microphones(mic_receiver_service, mic_store_service)
        camera_recorder_service.shutdown()
        camera_preset_service.stop()
        camera_upload_service.shutdown()
        # After the recorders, so the last clips are on the disk.
        archive_service.shutdown()
        recording_stats_service.shutdown()
        watering_scheduler_service.stop()
        watering_service.shutdown()
        relay_manager.close()


def _start_microphones(
    app: FastAPI,
    camera_settings_service: CameraSettingsService,
    archive_service: ArchiveService,
) -> tuple[MicReceiverService | None, MicStoreService | None]:
    """
    Start the room microphone part. If it cannot start, the rest of the
    backend runs without it: the cameras must never wait for a
    microphone.
    """

    app.state.mic_settings_service = None
    app.state.mic_passphrase_service = None
    app.state.mic_receiver_service = None
    app.state.mic_store_service = None
    app.state.mic_disk_copy = None
    app.state.voice_service = None

    try:
        mic_settings_service = MicSettingsService(MIC_SETTINGS_FILE)

        mic_passphrase_service = PassphraseService(
            MIC_PASSPHRASE_FILE,
            label="Microphone",
        )

        mic_receiver_service = MicReceiverService(
            mic_settings_service,
            MIC_STORAGE_DIRECTORY,
            MIC_LISTEN_PORT,
        )

        # The sound also goes to the USB disk, in the batches the disk
        # copy of the cameras runs anyway.
        mic_disk_copy = MicDiskCopy(
            mic_settings_service,
            MIC_STORAGE_DIRECTORY,
            mic_receiver_service.files_in_use,
            lambda: camera_settings_service.get().archive_enabled,
        )

        mic_store_service = MicStoreService(
            mic_settings_service,
            MIC_STORAGE_DIRECTORY,
            mic_receiver_service.files_in_use,
            # The sound gives way a little before the disk copy would
            # drop a camera clip.
            lambda: camera_settings_service.get().archive_buffer_reserve_mb,
            # Sound that has not reached the disk is not deleted for
            # its age.
            waits_for_disk=mic_disk_copy.waiting,
        )

        mic_receiver_service.start()
        mic_store_service.start()
    except Exception:
        LOGGER.exception(
            "The microphones could not be started; the rest of the "
            "backend runs without them"
        )
        return None, None

    app.state.mic_settings_service = mic_settings_service
    app.state.mic_passphrase_service = mic_passphrase_service
    app.state.mic_receiver_service = mic_receiver_service
    app.state.mic_store_service = mic_store_service
    app.state.mic_disk_copy = mic_disk_copy

    # Only now, so a microphone part that did not start is never asked.
    archive_service.set_sound_copy(mic_disk_copy)

    _start_voice(app, mic_settings_service, mic_receiver_service)

    return mic_receiver_service, mic_store_service


def _start_voice(
    app: FastAPI,
    mic_settings_service: MicSettingsService,
    mic_receiver_service: MicReceiverService,
) -> None:
    """
    Start listening for voice commands in the sound of the modules
    that switch things. If it cannot start, the microphones and the
    rest run without it. The speech model is loaded only when such a
    module sends sound.
    """

    # Freely spoken requests are understood by a cloud service, once
    # its key has been given in the page; without the key nothing is
    # ever sent.
    voice_cloud_keys = CloudKeyService(VOICE_CLOUD_KEY_FILE)
    voice_cloud = GeminiDecision(voice_cloud_keys)

    try:
        voice_service = VoiceService(
            mic_settings_service.get(),
            mic_receiver_service.set_output,
            VoskMaker(VOICE_MODEL_DIRECTORY),
            cloud=voice_cloud,
        )
        voice_service.start()
    except Exception:
        LOGGER.exception(
            "Voice commands could not be started; the rest of the "
            "backend runs without them"
        )
        return

    mic_receiver_service.set_settings_listener(voice_service.apply_settings)
    mic_receiver_service.set_sound_tap(voice_service.take_sound)
    app.state.voice_service = voice_service
    app.state.voice_cloud = voice_cloud
    app.state.voice_cloud_keys = voice_cloud_keys


def _start_public_ip(app: FastAPI) -> PublicIpService | None:
    """
    Start the watcher of the home's public address. If it cannot
    start, the backend runs without it.
    """

    app.state.public_ip_service = None

    try:
        service = PublicIpService(
            PUBLIC_IP_STATE_FILE,
            settings_file=PUBLIC_IP_SETTINGS_FILE,
        )
        service.start()
    except Exception:
        LOGGER.exception(
            "The public address watcher could not be started; the rest "
            "of the backend runs without it"
        )
        return None

    app.state.public_ip_service = service
    return service


def _start_visitors(app: FastAPI) -> VisitorService | None:
    """
    The list of who uses the page, shown inside the "Over" tab. It has
    no thread; if it cannot be made, the backend runs without it.
    """

    app.state.visitor_service = None

    try:
        service = VisitorService(
            VISITOR_STATE_FILE,
            VISITOR_NAMES_FILE,
            relay_names={
                key: relay.name for key, relay in RELAYS_BY_KEY.items()
            },
        )
    except Exception:
        LOGGER.exception(
            "The visitor list could not be started; the rest of the "
            "backend runs without it"
        )
        return None

    app.state.visitor_service = service

    return service


def _stop_microphones(
    mic_receiver_service: MicReceiverService | None,
    mic_store_service: MicStoreService | None,
) -> None:
    """Finish the files being written. Never holds up the shutdown."""

    try:
        if mic_receiver_service is not None:
            mic_receiver_service.stop()

        if mic_store_service is not None:
            mic_store_service.stop()
    except Exception:
        LOGGER.exception("Error while stopping the microphones")


def _keep_old_automation_passphrase() -> None:
    """
    The admin password was the passphrase of the automation scripts
    until 6 Dec 2026, in a file of another name. Rename it once, so
    the owner's password carries on.
    """

    try:
        if (
            OLD_AUTOMATION_PASSPHRASE_FILE.exists()
            and not ADMIN_PASSPHRASE_FILE.exists()
        ):
            OLD_AUTOMATION_PASSPHRASE_FILE.replace(ADMIN_PASSPHRASE_FILE)
            LOGGER.info(
                "The automation passphrase is now the admin password "
                "(file renamed to %s)",
                ADMIN_PASSPHRASE_FILE.name,
            )
    except OSError:
        LOGGER.exception("Could not rename the old passphrase file")


def _legacy_bucket_name(settings_file) -> str:
    """b2_bucket from a cameras.json written before account rotation."""

    try:
        import json

        raw = json.loads(settings_file.read_text(encoding="utf-8"))
        return str(raw.get("b2_bucket", "") or "")
    except Exception:
        return ""


def create_app() -> FastAPI:
    """Create and configure the FastAPI application."""

    application = FastAPI(
        title="Home Automation",
        lifespan=lifespan,
    )
    application.include_router(health.router)
    application.include_router(admin.router)
    application.include_router(relays.router)
    application.include_router(watering.router)
    application.include_router(automations.router)
    application.include_router(cameras.router)
    application.include_router(recordings.router)
    application.include_router(system.router)
    application.include_router(public_ip.router)
    application.include_router(mics.router)
    application.include_router(appliance.router)
    application.include_router(visitors.router)
    # Notes who calls the Pi and what they press (VisitorService).
    application.add_middleware(VisitorMiddleware)
    # Mount the compiled React application last so API routes and
    # FastAPI documentation routes continue to take precedence.
    if FRONTEND_DIST_DIRECTORY.is_dir():
        application.mount(
            "/",
            StaticFiles(
                directory=FRONTEND_DIST_DIRECTORY,
                html=True,
            ),
            name="frontend",
        )

    return application


app = create_app()