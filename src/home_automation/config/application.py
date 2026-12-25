from pathlib import Path


# Repository root containing frontend/, src/, and scripts/.
PROJECT_ROOT = Path(__file__).resolve().parents[3]

FRONTEND_DIST_DIRECTORY = PROJECT_ROOT / "frontend" / "dist"

RUNTIME_DIRECTORY = PROJECT_ROOT / "runtime"

WATERING_SETTINGS_FILE = (
    RUNTIME_DIRECTORY / "watering.json"
)

WATERING_SCHEDULE_STATE_FILE = (
    RUNTIME_DIRECTORY / "watering_schedule_state.json"
)

AUTOMATION_TEMPLATE_DIRECTORY = (
    PROJECT_ROOT / "automation_templates"
)

AUTOMATION_RUNTIME_DIRECTORY = (
    RUNTIME_DIRECTORY / "automations"
)

# Salted hash of the admin password: it guards every button that
# changes something and the automation scripts. Delete this file on
# the Pi to set a new one.
ADMIN_PASSPHRASE_FILE = RUNTIME_DIRECTORY / "admin_passphrase.json"
# Until 6 Dec 2026 the same password guarded only the automation
# scripts and lived in this file. It is renamed once at start, so the
# owner's password carries on.
OLD_AUTOMATION_PASSPHRASE_FILE = (
    RUNTIME_DIRECTORY / "automation_passphrase.json"
)

CAMERA_SETTINGS_FILE = RUNTIME_DIRECTORY / "cameras.json"
CAMERA_PRESET_STATE_FILE = (
    RUNTIME_DIRECTORY / "camera_preset_state.json"
)
BACKBLAZE_CREDENTIALS_FILE = (
    RUNTIME_DIRECTORY / "backblaze_credentials.json"
)
CLOUD_ROTATION_STATE_FILE = (
    RUNTIME_DIRECTORY / "cloud_rotation_state.json"
)
# Hourly clip counters per camera and copy, saved at most once an hour.
RECORDING_STATS_FILE = RUNTIME_DIRECTORY / "recording_stats.json"
# When the USB disk was woken and parked, while the study is switched on.
DISK_ACTIVITY_LOG_FILE = RUNTIME_DIRECTORY / "disk_activity.csv"
# Live view in the browser is served by go2rtc, a separate systemd
# service on the Pi (scripts/install_go2rtc.sh). The backend writes its
# config file from the camera list and restarts it when that changes.
GO2RTC_CONFIG_FILE = RUNTIME_DIRECTORY / "go2rtc.yaml"
GO2RTC_SERVICE_NAME = "go2rtc"
LIVE_VIEW_PORT = 1984

# Room microphones. The module list and the limits, edited from the UI.
MIC_SETTINGS_FILE = RUNTIME_DIRECTORY / "mics.json"
# Salted hash of the passphrase that guards everything about the
# microphones. Delete this file on the Pi to set a new passphrase.
MIC_PASSPHRASE_FILE = RUNTIME_DIRECTORY / "mic_passphrase.json"
# The stored sound: RAM only, like the camera clips, one folder per
# module. It must be on the same RAM disk as the camera clips, because
# the sound gives way when that disk runs short.
MIC_STORAGE_DIRECTORY = Path("/dev/shm/home-automation/mics")
# The port every module calls. The firmware has the Pi's address and
# this number built in; change both together.
MIC_LISTEN_PORT = 3334
# The speech model for voice commands, fetched by
# scripts/install_voice.sh. Without it voice commands are not available
# and everything else works.
VOICE_MODEL_DIRECTORY = RUNTIME_DIRECTORY / "voice-model"

# The key of the cloud service that understands freely spoken requests
# (voice_cloud.py). Given in the page, readable by its owner only,
# never shown again.
VOICE_CLOUD_KEY_FILE = RUNTIME_DIRECTORY / "voice_cloud_key.json"

# The home's public internet address: the present one and the last
# changes. RAM only, by the owner's choice: it survives a backend
# restart and is lost when the Pi restarts or loses power.
PUBLIC_IP_STATE_FILE = Path("/dev/shm/home-automation/public_ip.json")
# Who uses the page: the devices seen and what they pressed. RAM only,
# by the owner's choice; lost when the Pi restarts.
VISITOR_STATE_FILE = Path("/dev/shm/home-automation/visitors.json")
# The names the owner gives to devices. Written only when he saves one.
VISITOR_NAMES_FILE = RUNTIME_DIRECTORY / "visitor_names.json"

# How often it is looked for, set in the Public IP tab. Kept with the
# other settings so a Pi restart does not put it back; written only
# when the owner changes it.
PUBLIC_IP_SETTINGS_FILE = RUNTIME_DIRECTORY / "public_ip.json"
