from typing import Literal

from pydantic import BaseModel, Field, model_validator


# "esp32_mjpeg": ESP32-CAM serving MJPEG over HTTP. Frames are pulled with
#                GStreamer and software-encoded to H.264 on the Pi.
# "rtsp":        Commercial IP camera serving H.264/H.265 over RTSP. ffmpeg
#                copies the video as-is; only audio is converted to AAC.
CameraSourceType = Literal["esp32_mjpeg", "rtsp"]


class CameraConfig(BaseModel):
    key: str
    name: str

    enabled: bool = True

    source_type: CameraSourceType = "esp32_mjpeg"

    # ESP32-CAM fields. Ignored for RTSP cameras.
    host: str = ""
    stream_path: str = "/stream"
    control_port: int = Field(default=8080, ge=1, le=65535)

    # RTSP field. Full URL, including username:password if the camera
    # needs them, for example rtsp://admin:@192.168.1.18:554/ch0_0.264
    # Ignored for ESP32-CAM cameras.
    stream_url: str = ""

    # RTSP field, optional. The camera's smaller sub stream. When set,
    # the cloud copy records this stream instead of stream_url, so the
    # upload is small. The archive on the disk and live view always use
    # stream_url (the main stream). Ignored for ESP32-CAM cameras.
    sub_stream_url: str = ""

    @model_validator(mode="before")
    @classmethod
    def accept_old_field_name(cls, data):
        # The field was called live_stream_url until 2026-11.
        if isinstance(data, dict) and "live_stream_url" in data:
            data = dict(data)
            legacy = data.pop("live_stream_url")
            data.setdefault("sub_stream_url", legacy)
        return data

    @model_validator(mode="after")
    def validate_source_fields(self) -> "CameraConfig":
        if self.source_type == "esp32_mjpeg":
            if not self.host.strip():
                raise ValueError(
                    f"{self.name}: an ESP32-CAM needs an IP address / host"
                )

        if self.source_type == "rtsp":
            if not self.stream_url.strip().lower().startswith("rtsp://"):
                raise ValueError(
                    f"{self.name}: the stream URL must start with rtsp://"
                )

            sub_url = self.sub_stream_url.strip()
            if sub_url and not sub_url.lower().startswith("rtsp://"):
                raise ValueError(
                    f"{self.name}: the sub stream URL must start with rtsp://"
                )

        return self


class CameraSettings(BaseModel):
    """Persistent configuration for the CCTV subsystem."""

    # Recording starts disabled until we test the new recorder.
    recording_enabled: bool = False

    segment_seconds: int = Field(default=180, ge=10)

    # ESP32-CAM only. RTSP cameras are stream-copied, so the camera
    # itself decides frame rate and bitrate.
    frame_rate: int = Field(default=15, ge=1)
    video_bitrate_kbps: int = Field(default=1000, ge=100)

    # RAM-backed temporary recording storage. Deliberate: it keeps
    # continuous CCTV writes off the SD card.
    recording_directory: str = (
        "/dev/shm/home-automation/cameras"
    )

    # Camera mode automation (ESP32-CAM only).
    day_mode_time: str = "06:00"
    night_mode_time: str = "18:00"

    # Health monitoring.
    health_check_seconds: int = Field(default=30, ge=5)
    restart_after_failures: int = Field(default=3, ge=1)

    # Recorder recovery
    recorder_restart_delay_seconds: int = Field(
        default=10,
        ge=1,
    )

    # RAM guard. Segments waiting for upload per camera. When a new
    # segment closes and this many are already waiting, the oldest
    # waiting segment is deleted without being uploaded.
    pending_upload_limit: int = Field(default=3, ge=1)

    # Archive of the main streams on a USB disk. Clips are buffered in
    # RAM and moved to the disk in batches so the disk can rest (parked)
    # between batches. The disk is mounted only during a batch; the
    # fstab entry installed by scripts/install_archive.sh lets the
    # service user mount it. There is no day limit: when free space
    # falls under archive_min_free_gb the oldest day is deleted.
    archive_enabled: bool = False
    archive_directory: str = "/mnt/cctv"
    archive_disk_device: str = "/dev/disk/by-label/cctv"
    archive_buffer_directory: str = "/dev/shm/home-automation/archive"
    archive_min_free_gb: int = Field(default=20, ge=1)
    archive_flush_minutes: int = Field(default=30, ge=1)

    # A batch starts early, before archive_flush_minutes, when the
    # waiting clips reach this size. It never causes a clip to be
    # dropped.
    archive_buffer_limit_mb: int = Field(default=800, ge=50)

    # Free space to keep in the RAM disk (/dev/shm) for the clips
    # still being recorded. A waiting clip is dropped only when the
    # RAM disk has less than this left, which needs the USB disk to be
    # away or failing for a long time. A batch also starts early when
    # less than twice this is left.
    archive_buffer_reserve_mb: int = Field(default=250, ge=50)

    # A study of how the USB disk rests. While on, every wake, batch
    # and park of the disk, and a sleep check between batches, is
    # written to runtime/disk_activity.csv. Switch it off when done.
    archive_activity_log_enabled: bool = False

    # Backblaze B2 upload. Accounts and buckets live in
    # runtime/backblaze_credentials.json; uploads rotate between the
    # enabled accounts, one account per calendar day.
    b2_upload_enabled: bool = False

    # Upload speed limit in kilobytes per second, shared by every
    # upload in progress. (The old b2_upload_rate_kbps applied per
    # upload, so three cameras used three times the number.)
    b2_upload_rate_kb_s: int = Field(
        default=750,
        ge=1,
    )

    # "Stop recording for N minutes": every recorder stops and starts
    # again by itself after this long.
    recording_stop_minutes: int = Field(default=20, ge=1, le=180)

    # Pausing cloud uploads for a while, for example during a video
    # call. Recording and the disk copy go on. In a "hold" pause the
    # cloud clips wait in RAM, at most upload_pause_buffer_mb of them,
    # and are uploaded when the pause ends. In a "skip" pause they are
    # deleted, so nothing is uploaded afterwards either.
    upload_pause_minutes: int = Field(default=20, ge=1, le=180)
    upload_pause_buffer_mb: int = Field(default=200, ge=20, le=1000)

    # Downloads from the Recordings tab of the page. The disk copy has
    # no limit (owner, 6 Dec 2026). The downloads of the cloud copy
    # together may ask for at most recordings_limit_minutes of video
    # within recordings_limit_window_minutes: the Pi fetches those
    # clips from Backblaze and passes them on, over the home internet
    # line in both directions.
    recordings_limit_minutes: int = Field(default=360, ge=1, le=1440)
    recordings_limit_window_minutes: int = Field(default=15, ge=1, le=1440)

    # A download longer than this asks for the admin password, from
    # either copy, against misuse by others in the house.
    recordings_password_over_minutes: int = Field(default=60, ge=1, le=1440)

    # Restart the main router once a night, for its own health, at the
    # moment the day's Backblaze account changes (the first clip after
    # midnight). The router's power is cut for router_restart_off_seconds
    # through the router_power relay, then uploads wait at least
    # router_restart_wait_seconds, and after that until the internet
    # answers. Nothing is recorded meanwhile, because every camera
    # reaches the Pi through the router.
    router_restart_enabled: bool = False
    router_restart_off_seconds: int = Field(default=30, ge=5, le=300)
    router_restart_wait_seconds: int = Field(default=60, ge=0, le=600)

    cameras: list[CameraConfig] = [
        CameraConfig(
            key="cam1",
            name="Camera 1",
            host="192.168.1.33",
        ),
        CameraConfig(
            key="cam2",
            name="Camera 2",
            host="192.168.1.36",
        ),
    ]
