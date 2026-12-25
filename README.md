Raspberry Pi Home Automation

Home automation and CCTV system running on a Raspberry Pi 4. The project combines direct relay control, scheduled solar-panel cleaning and plant watering, editable Python automation scripts, and resilient CCTV recording/upload to Backblaze B2.

This README is intentionally detailed. It is the main architecture/reference document for future development and for giving a new developer or LLM enough context to work on the repository without rediscovering the hardware and design decisions.

Current status

As of 2026-11-13, the following are implemented and working:

FastAPI backend on Raspberry Pi.

React/Vite/Tailwind frontend served by FastAPI.

Raw control of the physical relay channels.

Scheduled and manual solar-panel cleaning / plant watering.

Editable standalone Python automation scripts.

CCTV recording from ESP32-CAM MJPEG streams (GStreamer) and from commercial RTSP cameras (ffmpeg, stream copy), side by side.

Independent camera-stream reconnect handling for unstable home networking.

Configurable wall-clock CCTV segment duration.

Automatic per-camera Day/Night preset control with configurable times and persistent applied-preset state.

H.264/MPEG-TS recording to RAM-backed temporary storage.

Backblaze B2 upload through the native b2sdk Python SDK.

Rate-limited uploads.

One-shot upload semantics: upload once, then delete the local segment whether upload succeeds or fails. A per-camera cap on waiting segments stops RAM filling up when uploads fall behind.

systemd auto-start/restart for the FastAPI/Uvicorn process.

Safe Raspberry Pi setup and update scripts.

Tabbed frontend navigation for Relay Controls, CCTV Cameras, Panel Cleaning and Plant Watering, and Automations.

Any deliberately deferred items are documented in Known pending work.

Design principles

Several decisions in this project are deliberate and should not be casually replaced with more abstract frameworks.

Relay commands are raw relay-coil commands. ON means energise the relay coil; OFF means release it. The backend does not infer or persist appliance state.

Electrical contact semantics remain explicit. Some appliances use normally closed contacts and therefore remain powered while their relay is OFF.

Python owns application scheduling and workflows. systemd is used only to keep the web/backend process alive at boot; it is not the watering/automation scheduler.

Automation playbooks remain simple standalone Python scripts. Do not introduce a workflow engine or state-machine framework without a strong reason.

The React production build is made on macOS, not on the Raspberry Pi. frontend/dist is committed and deployed with Git.

CCTV must tolerate an unreliable home network. A temporary camera-stream failure must not kill the long-lived recorder.

Missing camera frames are skipped, not fabricated. Do not duplicate/freeze frames to hide outages.

Failed CCTV uploads are not retried. Each completed segment is attempted once and then deleted from RAM. Nothing is ever kept locally.

Video from commercial RTSP cameras is never re-encoded on the Pi. ffmpeg copies the camera's own H.264/H.265 stream; only the audio is converted to AAC.

Do not power-cycle the shared camera power line automatically because one camera fails. A shared restart would interrupt a healthy camera.

High-level architecture

Browser
  |
  | HTTP
  v
FastAPI / Uvicorn on Raspberry Pi
  |
  +-- React production frontend (frontend/dist)
  |
  +-- Relay API --------------------> gpiozero ----> 12 V relay board
  |
  +-- Watering service -------------> relay commands
  |      +-- Python scheduler
  |
  +-- Automation script service ----> standalone runtime Python scripts
  |
  +-- Camera subsystem
         |
         +-- CameraPresetService ----> ESP32 control API :8080/day or /night
         |      +-- 30-minute check loop
         |      +-- runtime/camera_preset_state.json
         |
         +-- CameraRecorderService (supervisor, picks a recorder per camera)
         |      |
         |      +-- source_type = esp32_mjpeg
         |      |      ESP32-CAM MJPEG stream
         |      |        -> reconnectable CameraStreamSource (JPEG frames)
         |      |        -> CameraRecorder (x264 encode)
         |      |        -> H.264 / MPEG-TS .ts segments
         |      |
         |      +-- source_type = rtsp
         |             commercial IP camera RTSP stream
         |               -> RtspFfmpegRecorder (ffmpeg child process)
         |               -> video copied as-is, audio to AAC
         |               -> MP4 segments
         |                           |
         |                           v
         |                    /dev/shm/... (RAM)
         |                           |
         |                           v
         +-------------------- CameraUploadService
                                     |
                                     v
                              CameraStorageProvider
                                     |
                                     v
                              Backblaze B2

Technology stack

Raspberry Pi

Raspberry Pi 4 Model B.

Raspberry Pi OS Lite 64-bit.

Debian 13 / trixie.

Python 3.13.x.

uv for Python dependency/environment management.

FastAPI.

Uvicorn.

gpiozero for General-Purpose Input/Output (GPIO).

GStreamer 1.x for ESP32-CAM capture/encoding/segmenting.

ffmpeg for RTSP camera recording (stream copy, no re-encoding).

PyGObject (gi) for Python GStreamer bindings.

b2sdk for Backblaze B2.

Frontend

React.

JavaScript.

Vite.

Tailwind CSS.

The Raspberry Pi does not run a Node.js production server. FastAPI serves the compiled static frontend from frontend/dist.

Repository layout

The important repository areas are:

home-automation/
├── automation_templates/       # Factory/default standalone automation scripts
├── firmware/                   # Arduino sketches for the modules that talk to the Pi (room microphones, the appliance)
├── frontend/
│   ├── src/                    # React source
│   └── dist/                   # Production build; committed and deployed to Pi
├── runtime/                    # Runtime settings/state/secrets; gitignored
├── scripts/
│   ├── setup_pi.sh             # Fresh Pi setup
│   ├── update_pi.sh            # Normal safe deployment/update
│   ├── install_service.sh      # Writes the systemd unit (called by setup, rerun when it changes)
│   ├── install_go2rtc.sh       # One-time go2rtc install for live view
│   ├── install_tailscale.sh    # Optional: reach the page from the internet (Tailscale Funnel)
│   ├── install_archive.sh      # One-time USB disk (disk copy) setup
│   ├── find_camera.py          # Desk tool: find a camera on the LAN, get its RTSP URL
│   └── test_relays.py          # Sequential relay hardware test
├── src/home_automation/
│   ├── api/
│   │   ├── app.py
│   │   ├── dependencies.py
│   │   └── routes/
│   ├── config/
│   └── services/
├── README.md                   # This architecture/reference document
└── SETUP_PI.md                 # Intentionally short human setup instructions

runtime/ must remain outside version control because it contains machine-specific settings, schedule state, editable runtime scripts, and Backblaze credentials.

Backend architecture

Application lifecycle

home_automation.api.app:app creates all long-lived services during the FastAPI lifespan.

Startup creates:

RelayManager

WateringSettingsService

WateringService

WateringSchedulerService

AutomationScriptService

CameraSettingsService

CameraPresetService

BackblazeCredentialsService

BackblazeB2StorageProvider

CameraUploadService

CameraRecorderService

The watering scheduler and camera preset service start automatically. The camera preset service waits 30 seconds after backend startup before its first control request, then checks every 30 minutes. CCTV recording starts automatically only when persisted camera settings have recording_enabled=true.

Shutdown order is deliberate:

stop camera recorders;

stop the camera preset service;

wait for camera uploader workers;

stop watering scheduler;

safely stop watering service;

release GPIO resources.

Runtime files

Runtime configuration is stored beneath runtime/.

runtime/
├── watering.json
├── watering_schedule_state.json
├── cameras.json
├── camera_preset_state.json
├── backblaze_credentials.json
├── cloud_rotation_state.json
├── go2rtc.yaml
├── recording_stats.json     hourly clip counters per camera and copy, written hourly
├── mics.json                room microphone modules, room names and limits
├── mic_passphrase.json      salted hash of the microphone passphrase
├── admin_passphrase.json    salted hash of the admin password
├── visitor_names.json       the names the owner gave to devices ("Who uses the page")
└── automations/
    ├── restart_router.py
    ├── restart_cameras.py
    └── restart_router_and_cameras.py

The services create missing runtime files/directories as needed and use atomic temporary-file replacement where appropriate.

Backblaze credentials are stored with Unix mode 0600 and the credentials API never returns the secret values.

Relay hardware

Relay board behavior

The relay board is a 12 V, 8-channel active-low board:

GPIO LOW  -> relay coil energised -> relay ON
GPIO HIGH -> relay coil released  -> relay OFF

The Raspberry Pi enclosure has separate 12 V DC and 5 V DC power inputs. The relay board itself is 12 V powered.

The software meaning of relay ON and OFF always refers to the relay coil, not the powered appliance.

Fixed mapping

Channel

Device key

Device

T-Cobbler / physical pin

BCM GPIO

Default relay state

Electrical behavior

IN1

ro_power

Reverse osmosis purifier

Row 2 left / pin 3

GPIO 2

OFF

Normally closed contact; relay OFF supplies RO power

IN2

router_power

Main router

Row 3 left / pin 5

GPIO 3

OFF

Normally closed contact; relay OFF supplies router power

IN3

camera_power

Shared camera power line

Row 16 right / pin 32

GPIO 12

ON

Normally open contact; relay ON supplies camera power

IN4

plant_valve

Plant solenoid valve

Row 17 left / pin 33

GPIO 13

OFF

Normally closed solenoid; relay ON opens valve

IN5

main_valve

Main valve

Row 19 left / pin 37

GPIO 26

OFF

Current installation behaves as ON=open, OFF=closed

IN6

pump

Pump control

Row 20 right / pin 40

GPIO 21

OFF

Relay ON activates pump control circuit

IN7

—

Pump second relay contact

physically tied to IN6 signal

GPIO 21

follows IN6

No separate software channel

IN8

valve_power

Valve system master power

Row 18 right / pin 36

GPIO 16

OFF

Relay ON supplies valve-control power

Important pump note

The pump is approximately 1 kW. The intended safe design is that the Raspberry Pi-controlled relay operates a properly motor-rated contactor, with the contactor switching pump power. Do not assume a small relay-board contact is an appropriate long-term motor switch.

Main-valve timing

The current main valve can operate like a solenoid, but the software intentionally retains configurable open and close delays so the system can later use a motorised valve without redesigning the workflow.

Raw relay API

The relay endpoints are intentionally simple:

POST /api/relays/{relay_key}/on
POST /api/relays/{relay_key}/off
POST /api/relays/router_power/restart

No relay state is persisted or inferred.

The router is the one relay that must not simply be switched on. Relay ON
cuts the router's power, and with the router off nothing on the home
network can reach the Pi to switch the relay off again: the router stays
dark until someone goes to the Pi. So the router has a third address,
"restart": the Pi switches the relay on, waits router_restart_off_seconds
(30 by default, the same time the nightly restart uses) and switches it
off again by itself, on its own thread. It starts two seconds after the
request so the answer still gets back, refuses a second request while
one is running (409), and releases the relay if the backend shuts down.
It does nothing else: uploads are not held, so cloud clips that finish
while the router is starting fail and are deleted.

On the Relay Controls tab the Main Router card has a "Restart router"
button for this. The plain Relay ON and Relay OFF buttons of that card
sit in a red box that says they are a kill switch, and Relay ON asks
before it acts. The Automations tab also has a "Restart Router" script,
which does the same from a script on the Pi with its own off time.

This is especially important for the router and RO purifier because their normally closed wiring means:

relay OFF != appliance OFF

For example, the router normally has power while router_power relay is OFF.

Watering and solar-panel cleaning

Purpose

A single Python service performs the complete panel-cleaning and plant-watering sequence. It can be triggered manually or by the built-in Python scheduler.

Configurable settings

Settings are stored in runtime/watering.json and include:

schedule enabled/disabled;

run time;

frequency in days;

timezone;

main-valve open delay;

main-valve close delay;

plant-valve open delay;

plant-valve close delay;

solar-panel sprinkler duration;

plant watering duration;

wait after pump stop;

final water-settling delay.

Default timezone is Asia/Kolkata.

Watering sequence

The current sequence is:

1. valve_power ON
2. main_valve ON
3. wait main_valve_open_delay_seconds
4. pump ON
5. wait panel_sprinkler_seconds
6. plant_valve ON
7. wait plant_valve_open_delay_seconds
8. wait plant_watering_seconds
9. pump OFF
10. wait wait_after_pump_stop_seconds
11. plant_valve OFF
12. wait plant_valve_close_delay_seconds
13. wait water_settling_seconds
14. main_valve OFF
15. wait main_valve_close_delay_seconds
16. valve_power OFF

A manual stop requests safe termination. Cleanup always ensures:

pump OFF
valve_power ON while valves are being closed
plant_valve OFF + close delay
main_valve OFF + close delay
valve_power OFF

Cleanup close delays deliberately complete even after a stop request so a motorised valve is not left partway through travel.

Scheduler

WateringSchedulerService is a Python thread inside the FastAPI process. It is not a cron/systemd timer.

The scheduler checks the configured local time, frequency, and persisted last scheduled run date. Its state is stored in:

runtime/watering_schedule_state.json

Manual watering remains allowed even when scheduled watering is disabled.

Watering API

GET  /api/watering/settings
PUT  /api/watering/settings
GET  /api/watering/status
POST /api/watering/start
POST /api/watering/stop

Standalone automation scripts

Automation scripts are intentionally plain Python files rather than workflow definitions.

Configured automations currently include:

restart_router

restart_cameras

restart_router_and_cameras

Factory/default scripts live under:

automation_templates/

Editable runtime copies live under:

runtime/automations/

The frontend/API can:

list scripts;

view source;

edit/save runtime source;

restore a script from its repository template;

execute a script;

display the most recent exit code/output.

The runtime script model is deliberate: scripts must remain directly runnable Python programs that can also be scheduled externally or by future simple Python scheduling logic.

Automation API

GET  /api/automations
GET  /api/automations/{key}
PUT  /api/automations/{key}
POST /api/automations/{key}/restore
POST /api/automations/{key}/run

Every one of these asks for the admin password, the two that only show
a script included.

Admin password

Looking at the page is open to anyone who can reach it. Every button
that changes something asks for the admin password (owner, 6 Dec
2026): relays, watering, recording and uploads, "Run a batch now",
every Save, the Backblaze accounts, live view's resync, the Public IP
tab's "Check now" and setting, and the whole Automations tab. The
"Over" tab keeps a password of its own, so there are two in all.

The backend checks it: api/guards.py holds the guard (AdminRequired),
and it is on every POST, PUT and DELETE outside /api/mics and on every
/api/automations address. The page sends the password in the
X-Admin-Passphrase header (adminFetch in
frontend/src/services/adminApi.js).

Admin mode. A click asks for the password in a small form
(AdminGate.jsx). "Admin mode is off" at the top of the page, or the
tick box in that form, switches admin mode on: the page then keeps the
password in its memory and the buttons stop asking. It is never stored
on the device; closing the browser or the app, or loading the page
again, forgets it. The Automations tab shows the scripts only while
admin mode is on.

Set, change, forgotten. The first visit to the page sets the password
(until then the guarded buttons do nothing). "Change admin password"
asks for the present one and the new one. Only a salted hash is kept,
in runtime/admin_passphrase.json; forgotten means deleting that file
on the Pi. A wrong password is answered after one second.

From the Pi itself. A request made on the Pi to 127.0.0.1 passes
without a password: the automation scripts switch relays that way, and
scripts/install_go2rtc.sh asks for a live view sync. Tailscale Funnel
also reaches the backend from the Pi's own address; its requests are
told apart by the X-Forwarded-Host header that Tailscale adds to every
request it passes on, so a visitor from outside is always asked. The
development server on the Mac marks its requests the same way
(xfwd in frontend/vite.config.js).

Not affected: the watering schedule and the nightly router restart,
which run inside the backend.

GET  /api/admin/passphrase          open: whether a password is set
POST /api/admin/passphrase          set it the first time
POST /api/admin/passphrase/check
POST /api/admin/passphrase/change   {"current": "...", "new": "..."}

tests/check_admin_password.py checks all of it on the Mac. It reads
the backend's own list of addresses, so a new address that changes
something and has no guard makes it fail. With --serve 8011 it is a
stand-in backend for looking at the page.

CCTV subsystem

Camera types

Every camera in runtime/cameras.json has a source_type:

esp32_mjpeg   ESP32-CAM serving MJPEG over HTTP. Uses host, stream_path and
              control_port. Frames are pulled by GStreamer and software-encoded
              to H.264 on the Pi. Output is MPEG-TS (.ts). Day/night presets apply.

rtsp          Commercial IP camera serving H.264/H.265 over RTSP. Uses stream_url,
              the full RTSP URL of the main stream including the camera login
              if it needs one, and optionally sub_stream_url, the camera's
              smaller second stream. ffmpeg copies the video untouched and
              converts audio to AAC. Output is MP4 (.mp4).

              With the archive enabled an RTSP camera has two recorders:
              "cloud" records sub_stream_url (or stream_url when empty) with
              24 kbps mono audio and uploads each clip to Backblaze;
              "archive" (the disk copy, the primary recording) records stream_url
              with 32 kbps audio and keeps each clip on the USB disk. Live view always shows stream_url.

Both types run side by side. Cameras can be added and removed from the UI.
The first commercial camera is a Trueview T18296S (H.265 2304x1296 @ 15 fps,
G.711 audio). Its main stream records at roughly 20 MB per 3 minutes; its sub
stream (800x448) at roughly 5 MB. Which one is used is simply the URL in config.

Cameras

As of 2026-11-15 all three cameras are RTSP:

Key

Camera

IP

Streams

cam1

Trueview T18296S (Wi-Fi)

192.168.1.33 (router DHCP binding)

main /ch0_0.264 2304x1296 H.265 + G.711, sub /ch0_1.264 800x448

cam2

Tekzor TZ-1W-IP-NG5SL (wired, 2nd-floor access point)

192.168.1.36 (router DHCP binding)

main /live/0/MAIN 2304x1296 H.265 + G.711, sub /live/0/SUB 800x448

cam3

Hikvision DS-2CD202RF-I (wired, outdoor pole)

192.168.1.64 (static in the camera)

main /Streaming/Channels/101 1080p H.264, sub /Streaming/Channels/102, no audio hardware

The two ESP32-CAM cameras below are retired but the code path stays
supported. The installation started with them:

Key

Host

Stream

Control server

cam1

192.168.1.33

http://192.168.1.33/stream

port 8080

cam2

192.168.1.36

http://192.168.1.36/stream

port 8080

The ESP32 firmware currently produces MJPEG at approximately VGA resolution (640x480). The camera control firmware also has restart/day/night capabilities.

The home network is known to be unstable. The recorder architecture therefore assumes that either camera can disconnect at any time.

Camera settings

Persistent CCTV settings are stored in:

runtime/cameras.json

Important settings include:

recording enabled;

per-camera source type (esp32_mjpeg or rtsp) and its fields;

waiting-segment cap per camera (pending_upload_limit);

configurable segment duration (segment_seconds);

target frame rate;

H.264 bitrate;

RAM recording directory;

recorder restart delay;

per-camera host/path/control port/enabled flag;

Backblaze upload enabled;

Backblaze upload speed limit, shared by all uploads.

Current defaults include:

segment_seconds        = 180
frame_rate             = 15      (ESP32-CAM only)
video_bitrate_kbps     = 1000    (ESP32-CAM only)
recording_directory    = /dev/shm/home-automation/cameras
pending_upload_limit   = 3
b2_upload_rate_kb_s    = 750     (kilobytes per second, one shared budget)

The segment duration remains configurable from the UI. 180 seconds matches the old CCTV implementation's three-minute segment length.

Automatic Day / Night presets

Each camera exposes a small control API on its configured control_port (currently port 8080):

http://<camera-host>:8080/day
http://<camera-host>:8080/night

CameraPresetService applies these presets automatically. It does not query the camera for its current preset because the camera network is unreliable. Instead it stores the last preset that was successfully applied in:

runtime/camera_preset_state.json

The service behavior is deliberately simple:

backend starts
   -> wait 30 seconds so camera streams can settle
   -> determine desired preset from Asia/Kolkata time
   -> compare desired preset with local applied-preset state
   -> if already matching: do nothing
   -> if different/unknown: call /day or /night
       -> success: update local state file
       -> timeout/refused/network failure: leave state unchanged
   -> wait 30 minutes and check again

The default schedule is:

day_mode_time   = 06:00
night_mode_time = 18:00

Both times are stored with the other camera settings in runtime/cameras.json and are configurable from the UI. The UI does not provide a manual Day/Night toggle. It only shows the last successfully applied preset for each camera and allows the Day/Night schedule times to be changed.

A failed preset request is expected to be harmless. The service logs the failure and simply retries on the next 30-minute check. A camera control failure must not stop recording or trigger a shared camera-power restart.

Preset status is exposed through:

GET /api/cameras/preset/status

The response includes the configured Day/Night times, timezone, check interval, desired preset, and the locally recorded applied preset for each camera.

RTSP cameras: RtspFfmpegRecorder

For an rtsp camera the supervisor starts RtspFfmpegRecorder instead of the
GStreamer recorder. It:

1. runs ffprobe once to learn the video and audio codec;
2. starts ffmpeg as a child process with -c:v copy (plus -tag:v hvc1 for
   H.265 so Apple players accept it), audio to AAC 32 kbps unless it is
   already AAC, and the segment muxer cutting MP4 files every segment_seconds;
3. reads ffmpeg's log to learn when each file is finished and hands it to
   CameraUploadService, the same as the ESP32 path;
4. exits if the camera stops sending for 15 seconds (socket timeout), and a
   watchdog kills ffmpeg if no new segment starts for far too long. The
   supervisor then restarts it after recorder_restart_delay_seconds.

Leftover files from a crashed ffmpeg are deleted at the next start because an
unfinished MP4 does not play. Camera passwords in the RTSP URL are masked in
logs and in the status API.

Why the ESP32 camera architecture is split in two

The original direct GStreamer pipeline connected the HTTP source directly to the encoder. When an ESP32 stream disconnected, souphttpsrc could attempt HTTP Range/resume behavior that the ESP32 streaming server did not support, causing the entire recorder pipeline to fail.

The new design deliberately separates network acquisition from video recording.

1. CameraStreamSource

Each camera gets its own reconnectable source:

souphttpsrc
  -> multipartdemux
  -> image/jpeg
  -> appsink

Important behavior:

retries=0: GStreamer does not perform HTTP Range/retry recovery itself.

Python owns reconnects.

The source retries after a short delay.

appsink max-buffers=1 drop=true prevents stale frames building up.

Stream failures update stream_connected, stream_reconnect_count, and last_stream_error.

A camera disconnect does not stop the long-lived recording pipeline.

2. CameraRecorder

Received JPEG buffers are pushed into a separate recording pipeline through appsrc:

appsrc
  -> queue
  -> videorate (drop-only)
  -> jpegdec
  -> videoconvert
  -> x264enc
  -> h264parse
  -> splitmuxsink / mpegtsmux

The output format remains MPEG Transport Stream (.ts) with H.264 video.

videorate is configured to drop excess frames only. It must not generate duplicate frames to hide camera/network outages.

Camera timestamps and missing frames

Network outages must not create huge timestamp jumps inside a recorded clip.

For that reason, the recorder assigns compact media timestamps itself:

frame 1 -> media time 0
frame 2 -> next frame interval
...
network outage -> no frames, media time does not advance
next real frame -> next media interval

This means:

unavailable camera frames simply do not exist in the output;

no frozen or synthetic frames are inserted;

the resulting video contains the usable frames that were actually received.

Wall-clock segment windows

Segment duration is based on wall-clock time, not on the amount of successfully received video.

This is important on an unstable network. A camera should not need 20-30 real-world minutes to accumulate three minutes of received frames before producing a file.

For a configured 180-second segment window:

00:00 - 00:30  frames received
00:30 - 01:20  camera unavailable
01:20 - 01:45  frames received
01:45 - 02:40  camera unavailable
02:40 - 03:00  frames received
--------------------------------
03:00           finalize/upload the usable video received in this window

The Python recorder monitor owns the wall-clock boundary and explicitly asks splitmuxsink to split. Automatic splitmuxsink media-time segmentation is disabled so compact media timestamps and wall-clock segmentation remain independent.

If an entire window receives no frames, no empty video should be uploaded. When frames resume, recording continues normally.

A split may occur slightly after the exact wall-clock boundary because MPEG/H.264 splitting is aligned to a usable video keyframe/group-of-pictures boundary.

Recorder-level recovery

CameraRecorderService owns the desired recording state separately from the instantaneous GStreamer recorder state.

If the recording pipeline itself dies, the service waits for the configured recorder_restart_delay_seconds, starts a new recorder, and only treats the recovery as successful after it remains alive for a confirmation period.

This is separate from ordinary camera HTTP disconnect/reconnect events. Normal stream reconnects should not increment recorder recovery counts or restart the recorder.

Temporary recording storage

Segments are written under:

/dev/shm/home-automation/cameras/<camera-key>/

systemd-logind must not clean /dev/shm: with its default RemoveIPC=yes it
deletes a user's files there when that user's last login ends, which wiped
the whole recording tree whenever an SSH session to the Pi closed.
scripts/install_service.sh sets RemoveIPC=no and enables linger for the
service user. The archive service also recreates its buffer folder on
demand, so a wipe costs at most the clips that were waiting.

/dev/shm is RAM-backed temporary storage on Linux, avoiding normal continuous CCTV writes to the Raspberry Pi SD card.

Do not treat this directory as persistent storage.

Backblaze B2 upload

Cloud upload is intentionally separated behind a generic interface:

CameraUploadService
      |
      v
CameraStorageProvider protocol
      |
      v
BackblazeB2StorageProvider

This allows another storage provider to be added later without rewriting the recorder.

The project uses the native Backblaze b2sdk, not Boto3/S3-compatible upload code.

Upload behavior

For every completed non-empty segment:

segment closes
   -> if upload is disabled: delete the segment immediately
   -> if pending_upload_limit segments are already waiting:
        delete the oldest waiting one without uploading
   -> submit upload
   -> attempt upload exactly once
   -> success: log success
   -> failure: log exception
   -> always delete local segment
   -> move on

There is intentionally no retry queue and no local backup. Segments live in
RAM, so nothing may accumulate.

Upload rate limit

All uploads in progress share one budget of b2_upload_rate_kb_s kilobytes
per second (a token bucket in SharedUploadRateLimiter). Three cameras
uploading at the same time therefore use the configured number in total,
not three times it. This keeps CCTV uploads from taking all upstream
bandwidth.

Accounts and day rotation

Several Backblaze accounts are kept, each with its own bucket, so that
most of the stored footage stays inside each account's free allowance.
They are stored as a list at:

runtime/backblaze_credentials.json      (mode 0600)

{"accounts": [{"name": "eu", "key_id": "...", "application_key": "...",
               "bucket": "visd-cctv-eu", "enabled": true}, ...]}

Every calendar day in Asia/Kolkata goes to one account. CloudRotationService
keeps a small map of date -> account name in runtime/cloud_rotation_state.json.
A clip is routed by the date in its own object path (its close time), so a
clip that closes before midnight and uploads after it still goes to its own
day's account. A new date takes the next enabled account in the list after
the account of the latest known date, wrapping round. Adding an account adds
a stop on the cycle; disabling or removing one is skipped; past days never
move. Each bucket carries a lifecycle rule (currently 3+1 days) so an
account holds about one day of clips when its turn comes round again.

Interrupting on purpose. Four buttons sit below the camera list:

Stop Recording                stops every recorder until Start Recording.
Stop recording for N min      the same, but recording starts again by
                              itself after recording_stop_minutes
                              (POST /api/cameras/recording/stop-for-a-while).
                              Start Recording ends the wait early; Stop
                              Recording cancels the automatic start.
Pause uploads, upload the     POST /api/cameras/uploads/pause?mode=hold
clips afterwards
Pause uploads, skip the       POST /api/cameras/uploads/pause?mode=skip
clips

Both pauses last upload_pause_minutes, end by themselves, and can be ended
early with "Resume uploads now" (POST /api/cameras/uploads/resume). They
never touch a recorder: the disk copy goes on and the sub-stream clips keep
closing. Pressing a pause button again starts the time afresh in the kind
just pressed.

In a "hold" pause the cloud clips wait in RAM instead of being limited by
pending_upload_limit, and upload oldest first when the pause ends. While
they wait, and until the backlog is gone (30 minutes at most), two limits
apply, the oldest clip of all cameras going first: at most
upload_pause_buffer_mb in total, and never so much that the RAM disk has
less than twice archive_buffer_reserve_mb free, so the cloud clips give way
before the disk copy runs short.

In a "skip" pause the cloud clips are deleted as they close, so nothing
waits and nothing is uploaded when it ends: no burst on the internet line,
and a gap in the cloud copy that the disk copy covers. Going from "hold" to
"skip" deletes the clips that were waiting.

All three timers live in memory. A backend restart ends a pause and a
timed stop (recording then follows recording_enabled as usual); a shutdown
during a "hold" pause keeps only pending_upload_limit clips per camera. The
recording status carries "upload_pause" and "stopped_until".
tests/check_upload_pause.py and tests/check_timed_stop.py check all of this
without a camera or the internet.

Nightly router restart (router_restart_enabled, off by default). The main
router is power-cycled once a night for its own health, at the moment the
account changes: when the first clip of a new day is about to upload,
CameraUploadService lets the uploads in progress finish (up to 60 seconds),
holds the rest, and calls RouterRestartService. That turns the router_power
relay ON for router_restart_off_seconds (the router hangs on the normally
closed contact, so ON cuts its power), turns it OFF, waits
router_restart_wait_seconds, then keeps waiting until api.backblazeb2.com
answers on port 443, five minutes at most. Then uploads resume and the new
account is chosen. Rules: only in the hour after midnight (if the Pi was
off at midnight the account changes later without a restart), once per
day, never on a fresh installation, and not when an account is unticked
during the day. The relay is always released, also on shutdown. Every
camera reaches the Pi through the router's own ports, so about two minutes
are not recorded on any camera each night, and every recorder shows one
recovery. GET /api/cameras/backblaze/rotation carries the last restart
under "router_restart".

The old single-key file ({"key_id", "application_key"}) plus the b2_bucket
setting are migrated into a one-account list on the first start after the
upgrade.

GET /api/cameras/backblaze/accounts returns the list without application
keys. PUT saves it; a row with an empty application key keeps the key
already stored under that name. POST .../accounts/test authorises one
account and looks up its bucket without uploading, so a wrong key is
caught before that account's day comes. GET /api/cameras/backblaze/rotation
shows today's account and the recent map.

The downloader currently knows one account only; browsing days that went
to other accounts is the next change.

B2 object naming

The downstream system depends on the existing object layout, so preserve it:

cam1/YYYY/MM/DD/HH/cam_1_YYYY_MM_DD_HH_MM_SS.ts     (ESP32-CAM)
cam3/YYYY/MM/DD/HH/cam_3_YYYY_MM_DD_HH_MM_SS.mp4    (RTSP camera)

The extension follows the camera type. The object timestamp uses Asia/Kolkata.

Example:

cam2/2026/08/16/20/cam_2_2026_08_16_20_23_41.ts

Do not casually change this naming scheme because the downloader app in downloader/ (and previously a separate project) reads these objects and joins them into videos.

Disk copy on the USB disk (the primary recording)

Full-quality clips of every RTSP camera's main stream are kept on a USB
disk attached to the Pi (ArchiveService; the word "archive" survives only
in code and settings names). The cloud copy is the backup for when the
Pi or the disk is destroyed. The disk is a laptop drive, so it
is not left spinning: clips are buffered in RAM
(archive_buffer_directory, under /dev/shm) and moved to the disk in
batches, every archive_flush_minutes. A batch starts early when the
waiting clips reach archive_buffer_limit_mb, or when the RAM disk has less
than twice archive_buffer_reserve_mb free. One batch is:

mount the disk (this spins it up)
  -> copy every waiting clip, oldest first, to <archive_directory>/camN/YYYY/MM/DD/,
     same file names as the cloud copy, fsync, verify size, delete from RAM
  -> copy the room microphones' finished minutes to <archive_directory>/mics/
     (see "Room microphones"; never a reason for a batch by itself)
  -> while free space < archive_min_free_gb: delete the oldest day
     (all cameras, and the microphones' sound of that day) in one go
  -> read the disk's SMART counters for the UI
  -> sync, unmount, park the disk (hdparm -y)

There is no day limit; the disk fills and the oldest day goes. If the disk
is unplugged or will not mount, clips keep waiting in RAM. No size limit
drops them: a waiting clip is dropped only when the RAM disk itself has
less than archive_buffer_reserve_mb free, so the recorders can keep
writing. The oldest clip of all cameras goes first. With a working disk
this never happens. On a clean shutdown a final batch runs so waiting
clips are not lost. A sudden power loss does lose the clips waiting in
RAM (up to one batch interval of the disk copy); the cloud copy of that
time remains.

Disk activity log (a study, off by default). To see how much rest the
disk really gets, switch on "Log disk activity" in the Disk copy tab
(setting archive_activity_log_enabled). While it is on, every wake
(with its reason: timer, size, low_ram, shutdown, manual, browse), every
batch (clips, MB, the disk's own Start_Stop_Count and Load_Cycle_Count)
and every park (with how long the disk was awake) is appended to
runtime/disk_activity.csv, a few hundred small lines a day. Every five
minutes between batches the disk is also asked whether it is asleep
(smartctl -n standby, which does not wake it) and the answer is written
when it changes, so a disk that wakes by itself shows up.
GET /api/cameras/archive/activity returns the lines and a summary per
day. Switch the setting off when the study is over; the file can then
be deleted.

One-time Pi setup: scripts/install_archive.sh. It rewrites the /etc/fstab
line for /mnt/cctv with "noauto,user" (not mounted at boot, the service
user may mount it), adds a sudoers rule for exactly the park and SMART
commands on /dev/disk/by-label/cctv, installs hdparm and smartmontools,
and makes the system journal persistent (200 MB cap). The disk itself is
formatted ext4 with the label "cctv" by hand.

This enclosure (Toshiba MQ01UBD100) parks with hdparm -y, not with the
SCSI stop command, and SMART needs "-d sat,16". The disk's state is shown in
the CCTV tab: parked or awake, waiting clips, last batch, free space,
oldest day, SMART counters.

GET  /api/cameras/archive         status
POST /api/cameras/archive/flush   run one batch now
GET  /api/cameras/archive/cameras, /days?camera=, /clips?camera=&day=, /file?key=
                                  browse and fetch clips on the disk (for the
                                  downloader). Browsing wakes the disk; it is
                                  parked again 3 minutes after the last request,
                                  and a batch never parks it while browsing.

Recordings tab: downloads in the page

The Recordings tab downloads a stretch of one camera as one video file,
from any browser that can open the page, at home or through the
internet address. From the disk copy it can be any stretch up to a
full day; the downloader on the Mac (downloader/) stays for time-lapse.

The source is chosen in the tab: the disk copy (full quality, read from
the USB disk) or the cloud copy (small, fetched back from Backblaze by
the Pi and passed on; every account is asked, as a day may lie in any
of them). Nothing is kept on the Pi.

The join (clip_join.py). An MP4 clip is a small index followed by the
pictures and sound. The Pi reads only the index at the front of each
clip (25 to 70 KB), writes one index for the whole stretch, and then
sends the clips' pictures and sound exactly as they are stored. There
is no ffmpeg and nothing is converted, so a download costs the Pi
reading and sending, no more. The result is a normal MP4, and its size
is known before the first byte is sent, so the browser shows real
progress. Tried on 29 Nov 2026 on real clips of cam1, cam3 and cam4:
the same pictures, sound and times as ffmpeg's own join, and the owner
played the files in QuickTime and VLC. A joined file over 4 GB (six
hours of cam4 is about 5.6 GB) needs wider offsets in the index; that
was tried the same day with a 4.5 GB join read back by ffmpeg, every
picture and sound piece the same as the source. Not tried in QuickTime.

Which clips. A clip's name carries the moment it was finished, so it
covers the segment_seconds before that. Every clip that overlaps the
stretch is taken whole: the file may start up to one clip earlier and
end up to one clip later than asked. Time nothing was recorded in is
left out. A clip cut short (no index) is left out and logged. The old
.ts clips of the ESP32 cameras are put one after the other; .ts and
.mp4 together are refused. All times are Asia/Kolkata, wherever the
browser is.

The limits (ClipDownloadService), as the owner set them on 6 Dec 2026.
The disk copy has none: the tab offers lengths from 5 minutes to 24
hours (a full day in one file), and any number of downloads run side
by side. The cloud copy keeps its limit: its downloads together may
ask for at most recordings_limit_minutes of video (360, six hours)
within recordings_limit_window_minutes (15), and the tab offers its
lengths up to that. What was downloaded from the cloud copy is
remembered in memory only; a backend restart starts the count again,
and a download that breaks off still counts. Accepted with it: a day
of cam4 is about 22 GB, the disk stays awake for as long as a download
runs, and several downloads at once share the disk and the line.

The admin password for long downloads. A download longer than
recordings_password_over_minutes (60), from either copy, asks for the
admin password. The browser fetches the file by itself and cannot send
the password with it, so the page first asks for a ticket
(POST /api/cameras/recordings/ticket, behind the admin guard) and
hands the ticket in with the download. A ticket is good once, for the
stretch it was given for, for one minute. The three figures are
settings in the CCTV tab.

The calendar. With the disk copy chosen the tab shows a month per
camera with the days the disk holds marked. Picking a marked day
shows its hours at once, which wakes the disk; so does choosing such
a day in the Day field, or another camera while hours are on show. A
day the list does not hold is not asked for. The "Show what is
stored" button is there only where there is no calendar: for the
cloud copy, and for the disk copy while the list is empty.
The list is the one the last batch noted (ArchiveService.known_days,
kept in /dev/shm/home-automation/archive/disk_days.json beside the
waiting clips), so showing the calendar itself never wakes the disk.
It is as old as the last batch, survives a backend restart, and is
empty after a Pi restart until the first batch.

The disk is kept awake while a download reads from it (stay_awake in
ArchiveService) and is parked a few minutes afterwards as after any
browsing.

Not in it: the newest disk-copy clips, up to about half an hour, are
still waiting in RAM and are not offered from the disk copy (the cloud
copy has them). A download cannot be continued after it breaks off.
Playing a single clip in the page is not built yet. In the Android app
a download does nothing, because the app is a plain window onto the
page; use the phone's browser.

On a Mac, a file downloaded by a browser carries the browser's download
mark, which nothing on the Pi can change. On 29 Nov 2026 macOS 15 said
of a cloud download that it "could not verify" the file. The file was a
normal MP4, the same in kind as the disk download that opened without a
question; the one difference found was that it had been opened with
VLC through "Open With". So the likely cause is VLC and the download
mark together, not the file. Not confirmed.

Looking and downloads up to an hour need no password, by the owner's
choice.

GET  /api/cameras/recordings/status    cameras, which sources can be read,
                                       the limit of each, the days on the
                                       disk, the running downloads
POST /api/cameras/recordings/ticket    {"source", "camera", "start",
                                       "minutes"}: a ticket for one long
                                       download; asks for the admin password
GET  /api/cameras/recordings/clips?source=&camera=&day=
                                       the clips of a day (the disk copy
                                       wakes the disk)
GET  /api/cameras/recordings/check?source=&camera=&start=&minutes=
                                       what a download would hold and
                                       whether it may start now
GET  /api/cameras/recordings/download?source=&camera=&start=&minutes=
                                       the joined file; a long one also
                                       needs &ticket=

source is disk or cloud; start is like 2026-11-28T14:00.

tests/check_recordings.py checks all of this on the Mac with clips made
by ffmpeg, a pretend disk and a pretend Backblaze, in about half a
minute. With --serve it is a stand-in backend for trying the tab in a
browser.

Live view in the browser (go2rtc)

Browsers cannot play RTSP. The Live View tab uses go2rtc, a separate
systemd service on the Pi, which takes each camera's RTSP stream and
serves it over WebRTC (MSE as fallback) without re-encoding. It connects
to a camera only while someone is watching, so recording is unaffected.

Install it once on the Pi:

bash scripts/install_go2rtc.sh

The script downloads a pinned go2rtc release, installs the go2rtc
service running as the same user as the backend, and adds a sudoers
rule allowing exactly "systemctl restart go2rtc" without a password.

The backend owns go2rtc's config file, runtime/go2rtc.yaml. It rewrites
it from runtime/cameras.json on every camera settings save and on
backend start, and restarts go2rtc when the file changed. Each RTSP
camera becomes a go2rtc stream named by its key (cam1, cam2, ...). The
main stream (stream_url) is served as "camN" and, when the camera has a
sub_stream_url, the sub stream as "camN_sub". The Live View tab has a
Main / Sub switch so both can be compared. ESP32-CAM cameras are not
served.

The browser player is go2rtc's video-rtc.js web component, vendored in
frontend/src/vendor (MIT) so it loads from the Pi's own page. It
connects to ws://<pi>:1984/api/ws?src=camN. H.265 plays in Safari and
in Chrome on Mac; for other devices set the camera's sub stream to
H.264. go2rtc listens on port 1984 on all interfaces with no login.

When Live View opens, the page scrolls by itself so the first camera is
at the top of the screen, past the heading and the controls. No other
tab scrolls.

Every camera starts with the sound off whenever Live View opens. The
speaker button on a video turns its sound on; that lasts until the tab,
the Main / Sub switch or the ticked cameras change.

The banner: the Pi's own readings

The dark banner at the top of the page shows the Pi's state on every
tab, in small figures with icons; each one explains itself when the
mouse rests on it:

processor use of all four cores, temperature, free memory, how full the
RAM disk is (where the clips wait; when it is full, clips are dropped),
network speed up and down, the USB disk (parked or awake, and its read
and write speed while awake), cameras recording (like 4/4; a camera
counts when both its recorders are connected), cloud uploads waiting
and failed, low voltage or slowing down from heat (now or at any time
since the Pi started), free space on the system pen drive, and how long
the Pi and the backend have been running. A second line gives the
processor use by program (backend, recorders, Tailscale, live view,
other) as a share of one core.

It is read on demand (SystemStatusService). An open page asks every 3
seconds, and only while it is the tab in front; the backend then reads
counters the Pi keeps anyway under /proc and /sys and answers. Nothing
runs when no page asks: no thread, no timer, nothing written. Speeds
and processor use are worked out between two answers. A reading this Pi
cannot give is left out and the others still come. Looking for the
programs' processes is done once in 30 seconds; in between only those
few are read.

GET /api/system/status   all the readings, as JSON. It can be asked by
                         anything, not only the page.

tests/check_system_status.py checks it on the Mac with a pretend /proc
and /sys; with --serve it is a stand-in backend whose figures move, for
looking at the banner in a browser.

Public IP tab: the home's public address

The Public IP tab shows the address the internet provider gives the
home now, and the 20 before it with the time each was noticed and how
long it was held, so the owner can see how often it changes.

A thread in the backend (PublicIpService) asks a small service on the
internet for the Pi's IPv4 address at backend start and then once an
hour. "Look every" in the tab sets another time, from 10 seconds to 6
hours; it is used at once and kept in runtime/public_ip.json, which is
written only when it is changed. If the answer differs from the last one noted, a new entry is
written and the IPv6 address of that moment is asked for and noted
beside it. If it is the same, nothing happens. IPv6 is not watched by
itself. The router cannot be asked instead: the provider seems to share
one address between customers, so the router knows only an inner one.

The services, fixed in public_ip_service.py: api.ipify.org, then
ipv4.icanhazip.com for IPv4; api6.ipify.org, then ipv6.icanhazip.com
for IPv6. An answer that is not a proper address of the right kind is
refused. If none answers, nothing is noted and the tab shows why.

The list is one small file on the RAM disk,
/dev/shm/home-automation/public_ip.json; nothing is written to the
system drive. It survives a backend restart and is lost when the Pi
restarts or loses power. A change is noticed up to one such wait late,
and one that comes and goes within it is missed. At 10 seconds the Pi
asks the outside service 8,640 times a day; such a service may start to
refuse a caller that asks this often, and the tab then shows why.

GET  /api/public-ip         the present address, the 20 before it, the
                            last check
POST /api/public-ip/check   look now; a check made less than a minute
                            ago is not made again
PUT  /api/public-ip/settings   {"check_seconds": 3600}: how often to
                            look, 10 to 21600

Looking needs no password, by the owner's choice; "Check now" and the
setting ask for the admin password. tests/check_public_ip.py checks
it on the Mac with pretend services.

Opening the page on a chosen tab, and the Android app

The page starts on Relay Controls. An address that ends in "?tab=" and a
tab key starts it on that tab instead: http://<pi>:8000/?tab=live opens
Live View. The keys are relays, switches, cameras, live, recordings,
watering, mics, automations and publicip;
any other value is ignored.

The android/ folder holds a small Android app, visd-HA, that shows this
same page opened on Live View, so the phone needs no browser and no typed
address. It is built on the Mac and copied to the phone as an APK; the Pi
never uses that folder. See android/README.md.

Camera API

GET  /api/cameras/settings
PUT  /api/cameras/settings
GET  /api/cameras/preset/status
GET  /api/cameras/recording/status
POST /api/cameras/recording/start
POST /api/cameras/recording/stop
GET  /api/cameras/backblaze/accounts
PUT  /api/cameras/backblaze/accounts
POST /api/cameras/backblaze/accounts/test
GET  /api/cameras/backblaze/rotation
GET  /api/cameras/archive
POST /api/cameras/archive/flush
GET  /api/cameras/archive/cameras
GET  /api/cameras/archive/days
GET  /api/cameras/archive/clips
GET  /api/cameras/archive/file
GET  /api/cameras/recordings/status
GET  /api/cameras/recordings/clips
GET  /api/cameras/recordings/check
POST /api/cameras/recordings/ticket
GET  /api/cameras/recordings/download
GET  /api/cameras/live
POST /api/cameras/live/sync

Changing camera settings is persistent, but recording-pipeline changes take effect the next time recording is started.

Room microphones

Small ESP32 modules with a microphone sit inside wall switch boards.
The Pi keeps the last two hours of every module's sound in RAM and
copies it to the USB disk with every batch of the cameras' disk copy,
where it is kept as long as the video. The page plays a module live and
offers the stored sound as a download.
The module firmware is in firmware/mic_module (see firmware/README.md).
Everything is on the Microphones tab of the page. Decisions are in
docs/decisions.md, "Room microphones".

Voice commands

One module, the appliance (firmware/appliance, docs/appliance-board.md),
also switches four outputs and reads four wall switches. The Pi listens
in its sound for a wake phrase and a command ("okay home switch on
light one") and tells the module which output to set. The recogniser
(Vosk) runs on the Pi; its model is fetched once with
scripts/install_voice.sh. The outputs' buttons, their spoken names and
the wake phrase are on the Microphones tab. Decisions are in
docs/decisions.md, "Voice-controlled wall switches".

A request may also be spoken freely after the wake phrase ("okay home,
put the first light on", in English, Hindi or both). The Pi cuts those
few seconds out of the sound (voice_clip.py) and asks a cloud service,
Google's Gemini Decision 2, which output is meant and what to do
(voice_cloud.py). Nothing is sent without the wake phrase, without a
key, or with the switch in the tab off; the fixed sentences never
leave the house. The key is typed on the Microphones tab and kept in
runtime/voice_cloud_key.json.

POST /api/mics/modules/{id}/outputs/{number}
GET  /api/mics/voice
PUT  /api/mics/voice/key

The same outputs and voice settings are also on a tab of their own,
"Smart Switches" (SmartSwitchesPanel.jsx), which asks for no password
at all, by the owner's decision: anyone who has the page may switch
and save there. That tab and its addresses show the switching only,
nothing else about a module.

GET  /api/appliance
POST /api/appliance/{id}/outputs/{number}
PUT  /api/appliance/{id}/names
PUT  /api/appliance/voice
PUT  /api/appliance/voice/key

ESP32 module --(calls the Pi, TCP port 3334)--> MicReceiverService
                                                   |
                                                   +-- adds a new module to runtime/mics.json
                                                   +-- keeps its health for the page
                                                   +-- MicRecorder (one ffmpeg per module)
                                                          raw sound -> Opus 32 kbps
                                                          one file a minute, on the minute
                                                                |
                                                                v
                                          /dev/shm/home-automation/mics/<module>/
                                                 ^                    |
                MicStoreService: age, size, give way                  | MicDiskCopy, inside a batch
                                                                      v of the cameras' disk copy
                                          <USB disk>/mics/<module>/YYYY/MM/DD/HH/

The module calls the Pi; the Pi never calls a module. So a module needs
no fixed address and no router binding, and a new one appears in the
list by itself the first time it is powered. The Pi's own address
(192.168.1.31) and the port are built into the firmware.

What a module sends (mic_protocol.py): frames of a 2-byte mark, a kind,
a length and the content. First a hello with its hardware name (like
esp32-mic-2f20, made from its MAC), firmware version and sample rate.
Then sound, 16000 samples a second, 16-bit, mono, 256 samples a frame,
each frame with a counter that also counts the frames the module could
not send. And every few seconds its health: uptime, Wi-Fi signal, free
memory, microphone level. The Pi answers nothing.

Receiving (MicReceiverService). One thread listens, one thread serves
each module. A caller that does not start with a proper hello is hung
up on. A module that sends nothing for 10 seconds is hung up on too; it
calls again by itself. The same module calling again replaces its old
connection. A module switched off in the list stays connected, so its
health is still seen, but its sound is thrown away. The main switch
(enabled) closes the port.

Storing (MicRecorder). The raw sound is written to an ffmpeg child,
which makes Opus at opus_bitrate_kbps and starts a new file on every
full minute, named by its start in Asia/Kolkata (20261128_190000.opus).
One recorder lives as long as one unbroken run of sound. A jump in the
module's counter is filled with silence of the same length, up to 30
seconds, so the time inside a file stays right; a longer hole ends the
file. So a hole in the sound is always a hole between files. The sound
is stored as the module sends it, which is quiet; loudness is added when
listening or downloading.

Cleaning up (MicStoreService), in this order:

1. age: a file whose sound ended more than keep_minutes ago is deleted.
   While the sound also goes to the USB disk, a file that has not
   reached the disk yet is left for the next batch; rules 2 and 3 still
   delete it;
2. size: over ram_limit_mb, the oldest minute goes first, whichever
   module it is from, so every module keeps the same length of history;
3. giving way: every 5 seconds the free space of the RAM disk is
   looked at. Under archive_buffer_reserve_mb + 50 MB the oldest
   minutes are deleted until it is above that again. The disk copy
   drops a camera clip under archive_buffer_reserve_mb, so the
   microphone sound gives way first.

A file being written is never deleted.

Nothing is written to the system drive and nothing is uploaded. A power
cut, a Pi restart or a backend restart loses the sound of that time (a
backend restart about a minute; the files already in RAM stay; a power
cut or Pi restart also the minutes that had not reached the USB disk).
Sizes: about 12 MB an hour per module, so two hours of four modules are
about 100 MB against the default limit of 120 MB.

On the USB disk (MicDiskCopy). When the cameras' disk copy runs a batch
(ArchiveService, also "Run a batch now" and the batch of a planned
shutdown), it lets MicDiskCopy copy every finished minute that is not
on the disk yet to

<archive_directory>/mics/<module>/YYYY/MM/DD/HH/<same name>.opus

after the camera clips, with the time of the file's last write kept.
MicDiskCopy has no thread and no timer: a batch is never started for
the sound, so with no camera clip waiting the disk sleeps on. What was
copied is remembered in memory; after a backend restart the batch
finds the files on the disk and does not copy them again. The file in
RAM stays and is deleted by the rules above. When the disk has less
than archive_min_free_gb free, the oldest day is deleted for the
cameras and the microphones together, so the sound is kept as long as
the video. About 290 MB a day per module. The sound of a module taken
off the list stays on the disk until its days are deleted. The copy
does nothing while the cameras' disk copy is switched off. The sound on
the disk is not protected: anyone who takes the disk can play it.

Which days the disk holds per module is noted at every batch and kept
in RAM (/dev/shm/home-automation/mics/disk_days.json), so the page can
list them without waking the disk. The cameras' own status, calendar
and activity log, which anyone can read, say nothing about the sound.

Settings are in runtime/mics.json: enabled, keep_minutes (120),
ram_limit_mb (120), opus_bitrate_kbps (32), disk_copy_enabled (true)
and the module list (id, room name, enabled, first seen).

Passphrase. Every /api/mics address is behind a passphrase of its own
(PassphraseService, the same code as the admin password, with its own
file runtime/mic_passphrase.json and its own header X-Mics-Passphrase).
The first visit sets it; "Change the passphrase of this tab" at the
foot of the tab changes it; forgotten means deleting that file on the
Pi. The admin password opens nothing here.

The microphones must never disturb the cameras: if this part cannot
start, the backend starts without it and its addresses answer 503; a
damaged runtime/mics.json is put aside and the defaults are used; a
port that cannot be opened is reported and tried again.

Live listening. GET /api/mics/modules/{id}/live answers with the
module's raw sound as it arrives, without end (16-bit, 16000 a second,
mono). The page (micLivePlayer.js) plays it through the browser's audio,
about half a second behind, and makes it louder there: a loudness
slider and "Level the volume". Nothing is changed in what is stored.
At most three browsers listen at once. Listening ends when the browser
goes, and when the module is switched off or removed. It does not go
through go2rtc, whose connection is public and has no passphrase.

Download. GET /api/mics/modules/{id}/download?start=&end=&format=&level=
joins the stored files between two moments (seconds since 1970) into
one file with ffmpeg (mic_download.py) and sends it as it is made. MP3
(48 kbps) is the default; "level" makes it four times louder and evens
the volume out (volume=12dB,dynaudnorm, the version the owner preferred
by ear). Opus is the stored sound itself, joined and not converted. A
hole in the stored sound is left out, so the file is then shorter than
the time asked for. One download at a time; it runs at low priority.

A download reads RAM and never touches the disk, unless source=disk is
given: then the disk is woken, the files of that time are read from
mics/<module>/ together with the newest minutes that are still only in
RAM, the disk is kept awake while the file is made and parked a few
minutes later. One download from the disk holds 24 hours at most. GET
/api/mics/modules/{id}/disk?day=YYYY-MM-DD wakes the disk too and
answers with the stretches of sound it holds of that day, from the
files' names and times (exact to about a second).

What is stored. The status carries, per module, the unbroken stretches
of sound (start and end), read from the files themselves, so the page
shows what can be downloaded and where the holes are.

The Microphones tab (MicPanel.jsx) asks for the passphrase, then shows
one card per module: connected or not, Wi-Fi signal, microphone level,
firmware, running time, sound lost on the way, what is stored in RAM
and which days are on the USB disk; the room name, the on/off switch,
Remove, Listen live and Download. Download offers "From RAM" (the last
hours, with the stretches listed) and "From the USB disk" (a day, a
start and an end time; "Show what the disk holds that day"). Below are
the settings. Clock times are shown and typed in Asia/Kolkata.

tests/check_mics.py checks all of this on the Mac with stand-in modules
(tests/fake_mic_module.py), in about a minute. The stand-in can also be
pointed at the Pi:

uv run python tests/fake_mic_module.py --host 192.168.1.31

Who uses the page

Inside the Microphones tab, behind its passphrase, the owner sees which
devices have the page open, on which tab, and what they pressed. There
is no login, so a visitor is a device, not a person.

every call to /api/... --> VisitorMiddleware (in front of the backend, changes nothing)
                               |  address, browser, X-Page-Id, X-Page-Tab, X-Page-Shown,
                               |  method, address called, answer code
                               v
                           VisitorService (memory; no thread, no timer)
                               |-- devices: first seen, last seen, tab, at home or outside
                               |-- history: came, went to a tab, pressed (done / refused), left
                               v
                           /dev/shm/home-automation/visitors.json   (RAM disk only)
                           runtime/visitor_names.json               (names given by the owner)

The page adds three headers to each of its calls (pageCalls.js, put in
place once in main.jsx): X-Page-Id is a name the page made up for its
browser the first time and keeps in that browser's localStorage;
X-Page-Tab is the open tab; X-Page-Shown is 1 while the page is on
screen. The made-up name is no secret and opens nothing. A call
without it (a download the browser fetches by itself) is counted to
the device that just called from the same address with the same
browser; any other caller is listed by address and browser ("program:
python-httpx"). Calls made on the Pi itself are listed as "the Pi
itself (scripts)". A visitor through Tailscale Funnel is marked "from
outside", told apart as the admin guard does.

There is no address for "I am here": the banner asks for the Pi's
readings every 3 seconds while the page is on screen, and that is the
sign. A call within 20 seconds means on the page now; silent for 150
seconds means left, noticed at anybody's next call or when the list is
looked at. A page in the background is shown as such.

A line of the history is written when a device comes, goes to another
tab, leaves, and for every call that changes something (POST, PUT,
DELETE), in words where VisitorService knows them ("Relay ON: Pump
control: done", "Stop recording: refused: wrong or no password") and
with the bare address otherwise. A wrong admin password, a wrong
passphrase on the Microphones tab, listening live and downloads get a
line too. Looking at a status gets none.

For a device at home the hardware address is read from the Pi's own
table of neighbours (/proc/net/arp). A name the owner gives is kept
for the browser and for that hardware address, so another browser on
the same phone carries it at home. The router gives no names (see
docs/decisions.md).

Kept: 4 days and 5000 lines at most, on the RAM disk, written at most
every 30 seconds and at shutdown; a backend restart keeps it, a Pi
restart loses it. The names stay. If the part cannot start the backend
runs without it.

tests/check_visitors.py checks it on the Mac with a pretend clock.

GET    /api/mics/visitors          devices, who is on the page now, the newest lines (limit=)
PUT    /api/mics/visitors/{key}    {"name": "..."}; an empty name takes it away

Sound sizes. A weak Wi-Fi link cannot carry a module's sound at its
full size (32 KB a second): the module's queue fills and sound is lost.
From firmware mic-module-3 a module can send smaller: "small" is a
quarter (4 bits a sample, IMA ADPCM) and "smallest" an eighth (the same
at 8000 samples a second, which sounds like a telephone call). By
default the module picks the size itself: smaller when its queue stays
half full, larger again after a calm stretch, with a longer wait after
every try that fails. In the tab each module has a choice (Automatic,
Full, Small, Smallest) and shows the size in use. The Pi tells the
module that choice over the connection the module opened; it is the
only thing the Pi sends to a module. The Pi turns every size back into
plain sound as it arrives (SoundDecoder in mic_protocol.py, with the
audioop-lts package), so storing, live listening and downloads do not
know the difference. The choice is saved with PUT
/api/mics/modules/{id} ("send": auto, full, small or smallest).

Restart. A module's Wi-Fi connection can drop into a slow state it does
not leave by itself; joining the Wi-Fi afresh has cured it. From
firmware mic-module-4 a module therefore starts itself again when it
picks its own size, is at smallest and still falls behind for 2
minutes; a restart that did not help doubles the wait before the next,
up to an hour. Each module also has a Restart button in the tab: POST
/api/mics/modules/{id}/restart sends the module the command over its
own connection (409 when it is not connected or its firmware is
older). A restart costs about 5 to 10 seconds of sound.

Sending power. A module right beside its access point does not need
its full sending power, and the strong bursts of its own radio can be
heard as a buzz in its microphone. From firmware mic-module-5 each
module has a "Sending power" choice in the tab: Automatic (low from
-40 dBm up, full again below -55), Full or Low (obeyed only from
-55 dBm up). After a restart a module always begins at full. The
choice is saved with PUT /api/mics/modules/{id} ("power": auto, full
or low) and travels to the module with its sound size.

Microphone API

GET    /api/mics/passphrase           open: whether a passphrase is set
POST   /api/mics/passphrase           set it the first time
POST   /api/mics/passphrase/check
POST   /api/mics/passphrase/change    {"current": "...", "new": "..."}
GET    /api/mics/status               modules, health, what is stored
GET    /api/mics/settings
PUT    /api/mics/settings             enabled, keep_minutes, ram_limit_mb, opus_bitrate_kbps, disk_copy_enabled
PUT    /api/mics/modules/{id}         room name, on or off
DELETE /api/mics/modules/{id}         forget a module and delete its sound
GET    /api/mics/modules/{id}/live    the sound as it arrives, without end
GET    /api/mics/modules/{id}/disk    what the USB disk holds of one day (wakes the disk)
GET    /api/mics/modules/{id}/download  a stretch of stored sound as one file (source=ram or disk)

Frontend

The React UI uses tabbed navigation so the major control areas are not rendered as one long vertical page. The tab order is intentionally:

Relay Controls

Smart Switches

CCTV Cameras

Panel Cleaning and Plant Watering

Automations

Tab labels use non-wrapping text. On a narrow screen the tab row scrolls horizontally rather than breaking long labels such as Panel Cleaning and Plant Watering. The underlying panels remain mounted while hidden so their existing state, polling, and unsaved UI state are not discarded when switching tabs.

Camera card status

Each camera card shows two blocks, "Disk copy" (primary) and "Cloud copy"
(backup), each with a traffic light, plain-language timings (clip started
N minutes ago, last clip closed, last stored/uploaded, counters since
service start) and a strip of 24 boxes for the last 24 hours, one per
hour, coloured by how many clips reached that storage in that hour
(RecordingStatsService; green >= 90 % of the expected count, yellow
>= 50 %, red below, grey before the counters existed). All of it comes
from memory; the only disk write is the hourly stats file.

The React UI provides:

backend health indication;

raw relay ON/OFF controls;

watering status, schedule, timing settings, start and safe-stop controls;

editable automation script panel;

CCTV settings and recording status;

per-camera configuration/status;

automatic Day/Night schedule configuration and locally recorded applied-preset status;

Backblaze account list, rotation status and upload settings;

recording start/stop controls.

The relay UI must continue to communicate relay-coil commands. It must not display an inferred appliance ON/OFF state.

Frontend development rule

Do not build the production frontend on the Raspberry Pi.

The normal workflow is on macOS:

cd frontend
nvm use
npm install        # or npm ci when appropriate
npm run dev        # local development

For a production frontend change:

cd frontend
nvm use
npm ci
npm run build

Then commit the generated:

frontend/dist/

and deploy it through Git to the Raspberry Pi.

FastAPI serves frontend/dist directly. No Node.js process is required on the Pi.

API summary

System

GET  /api/system/status
GET  /api/public-ip
POST /api/public-ip/check
PUT  /api/public-ip/settings

Admin password

GET  /api/admin/passphrase
POST /api/admin/passphrase
POST /api/admin/passphrase/check
POST /api/admin/passphrase/change

Health

GET /health

Returns:

{"status":"healthy"}

Relays

POST /api/relays/{relay_key}/on
POST /api/relays/{relay_key}/off
POST /api/relays/router_power/restart

Watering

GET  /api/watering/settings
PUT  /api/watering/settings
GET  /api/watering/status
POST /api/watering/start
POST /api/watering/stop

Automations

GET  /api/automations
GET  /api/automations/{key}
PUT  /api/automations/{key}
POST /api/automations/{key}/restore
POST /api/automations/{key}/run

Cameras

GET  /api/cameras/settings
PUT  /api/cameras/settings
GET  /api/cameras/preset/status
GET  /api/cameras/recording/status
POST /api/cameras/recording/start
POST /api/cameras/recording/stop
GET  /api/cameras/backblaze/accounts
PUT  /api/cameras/backblaze/accounts
POST /api/cameras/backblaze/accounts/test
GET  /api/cameras/backblaze/rotation
GET  /api/cameras/archive
POST /api/cameras/archive/flush
GET  /api/cameras/archive/cameras
GET  /api/cameras/archive/days
GET  /api/cameras/archive/clips
GET  /api/cameras/archive/file
GET  /api/cameras/recordings/status
GET  /api/cameras/recordings/clips
GET  /api/cameras/recordings/check
POST /api/cameras/recordings/ticket
GET  /api/cameras/recordings/download
GET  /api/cameras/live
POST /api/cameras/live/sync

Room microphones

GET    /api/mics/passphrase
POST   /api/mics/passphrase
POST   /api/mics/passphrase/check
POST   /api/mics/passphrase/change
GET    /api/mics/status
GET    /api/mics/settings
PUT    /api/mics/settings
PUT    /api/mics/modules/{id}
DELETE /api/mics/modules/{id}
GET    /api/mics/modules/{id}/live
GET    /api/mics/modules/{id}/disk
GET    /api/mics/modules/{id}/download
GET    /api/mics/visitors
PUT    /api/mics/visitors/{key}

Raspberry Pi process management

The backend runs as one systemd service:

home-automation.service

systemd is used only for process lifecycle:

boot -> start Uvicorn
unexpected exit -> restart Uvicorn

Application scheduling remains inside Python.

Useful commands:

sudo systemctl status home-automation
sudo systemctl restart home-automation
sudo journalctl -u home-automation -f
sudo journalctl -u home-automation -n 100 --no-pager

The Uvicorn command installed by scripts/setup_pi.sh is conceptually:

.venv/bin/uvicorn home_automation.api.app:app \
    --host 0.0.0.0 \
    --port 8000

The service uses Restart=always and a short restart delay.

Fresh Raspberry Pi setup

For a new Raspberry Pi, first clone the repository:

mkdir -p ~/workspace
cd ~/workspace
git clone git@github.com:vishalvisd/home-automation.git
cd home-automation

Then run:

bash scripts/setup_pi.sh

Do not run the script itself with sudo; it invokes sudo only for the operations that require it.

The setup script installs the required operating-system packages (GStreamer and ffmpeg), installs uv if missing, creates/synchronizes the Python environment, verifies required GStreamer elements, installs the systemd unit, enables it at boot, and starts the service.

SETUP_PI.md is intentionally kept short; this README is the detailed architecture reference.

Normal Raspberry Pi deployment/update

After code has been committed and pushed from the development machine, use:

cd ~/workspace/home-automation
bash scripts/update_pi.sh

The update script is designed to prevent partial deployments. It performs the equivalent of:

sudo credential check
git pull --ff-only
uv sync --frozen
restart home-automation service
verify systemd service is active
verify http://127.0.0.1:8000/health
report revision / show logs on failure

This step is important whenever Python dependencies change. A Git pull alone is not sufficient because the Pi's .venv may otherwise be missing a newly committed dependency.

Logging and diagnostics

Application logs are routed through the Uvicorn logging handlers and are available via systemd journal.

Live logs:

sudo journalctl -u home-automation -f

Recent logs:

sudo journalctl -u home-automation -n 100 --no-pager

Expected useful CCTV messages include:

Camera recorder started: Camera 1
Camera stream connected: Camera 1
Camera stream disconnected [Camera 2]: ...
Camera stream reconnected: Camera 2
Camera segment window elapsed [Camera 2]: ... frame(s) received
Camera segment created [Camera 2]: ...
Camera upload started [Camera 2]: ...
Camera upload successful [Camera 2]: ...
Camera segment deleted [Camera 2]: ...

A stream disconnect/reconnect is normal on the current network. A repeated recorder failure is a different condition and should be investigated separately.

High-frequency polling endpoints such as camera/watering status are intentionally suppressed from normal access logging so useful operational events remain visible.

Development notes for future changes

Do not introduce appliance-state tracking

The system intentionally does not know whether the router, RO unit, cameras, valves, or pump are physically powered/open/running. It only knows which relay command was issued.

This prevents incorrect state assumptions after reboot, manual electrical intervention, network failure, or normally closed wiring.

Do not hide normally closed semantics

For the router and RO purifier:

relay OFF -> device receives power
relay ON  -> device power is disconnected

For the camera line:

relay OFF -> camera line has no power
relay ON  -> camera line receives power

These differences are hardware facts, not bugs to normalize away in the backend.

Do not build the frontend on the Pi

Production frontend builds belong on the Mac development machine. Commit frontend/dist.

Keep application schedules in Python

Avoid adding cron jobs or systemd timers for watering or other application workflows unless there is a specific architectural reason.

Preserve camera-provider abstraction

New cloud providers should implement the CameraStorageProvider contract. Do not embed provider-specific upload logic back into CameraRecorder.

Preserve single-attempt camera uploads

Do not add a retry queue unless the project requirement is explicitly changed. Current requirement is:

attempt once -> log -> delete -> continue

Do not auto-restart shared camera power for one failed camera

The ESP32 cameras share the camera power relay. The stream/recorder software is expected to reconnect independently. Automatically cycling the shared line because Camera 2 is unhealthy would unnecessarily interrupt Camera 1.

Known pending work

The core Day/Night preset automation and UI schedule configuration are implemented. The remaining camera item below is intentionally not treated as an active feature.

Legacy/planned camera health settings

The settings model currently also contains:

health_check_seconds
restart_after_failures

The current resilient design already handles HTTP stream reconnects in CameraStreamSource and recorder-pipeline recovery in CameraRecorderService. These two settings should not be assumed to drive a separate camera-power health-recovery feature unless that feature is deliberately implemented later.

Quick orientation for a new developer or LLM

If making a change, first identify which layer owns it:

Physical relay behavior
    -> config/relays.py + RelayManager

Watering sequence
    -> WateringService

Watering schedule
    -> WateringSchedulerService

Editable scripts
    -> AutomationScriptService + automation_templates/

ESP32-CAM HTTP reliability
    -> CameraStreamSource

ESP32-CAM encoding / segment creation
    -> CameraRecorder

RTSP camera recording (ffmpeg)
    -> RtspFfmpegRecorder

Recorder process recovery
    -> CameraRecorderService

Cloud upload lifecycle
    -> CameraUploadService

Backblaze API details
    -> BackblazeB2StorageProvider

Persistent camera settings
    -> CameraSettingsService / runtime/cameras.json

Camera Day/Night preset scheduling and state
    -> CameraPresetService / runtime/camera_preset_state.json

Room microphone modules calling in, their health
    -> MicReceiverService + mic_protocol.py

Storing a module's sound (ffmpeg, Opus)
    -> MicRecorder

Age, size and give-way rules for the stored sound
    -> MicStoreService

Microphone settings and module list
    -> MicSettingsService / runtime/mics.json

Admin password and microphone passphrase
    -> PassphraseService, api/guards.py

Who uses the page, and what they pressed
    -> VisitorMiddleware / VisitorService

Frontend controls and tab navigation
    -> frontend/src

When modifying CCTV code, preserve the separation between the unreliable HTTP stream and the long-lived recording pipeline. This separation is what allows the system to keep useful video despite intermittent camera/network failures.

When modifying hardware behavior, always check the relay contact wiring before interpreting ON/OFF as appliance power.

Closing state of this iteration

The core goals of this iteration are complete:

relay control
watering + scheduler
editable automations
systemd backend lifecycle
safe update workflow
ESP32-CAM capture
unstable-stream reconnects
wall-clock CCTV segments
RAM-backed recording
Backblaze B2 upload
provider abstraction
single-attempt upload/delete policy
automatic Day/Night camera presets
tabbed frontend navigation

The current iteration has no deliberately deferred Day/Night UI/control work.