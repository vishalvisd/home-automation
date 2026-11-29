# CLAUDE.md

Guidance for AI coding assistants working in this repository. The detailed
architecture reference is `README.md`; read it first.

## Read these first, in this order

1. `docs/decisions.md`: what the owner has decided. Do not reopen these.
2. `docs/hardware-and-network.md`: the devices, addresses, camera streams
   and measured sizes as they are now.
3. `README.md` for the architecture, `SETUP_PI.md` for building a Pi.

Keep them current. When a decision is made, a device changes or a manual
step is added, update the matching file in the same piece of work. These
documentation files may be edited without asking the owner first.

## The rebuild rule

If the Pi's system USB drive fails, a new drive must reach the same state
quickly from this repository alone. So:

- Code reaches the Pi only through git (`bash scripts/update_pi.sh`).
- Anything else needed on the Pi is a script in `scripts/`, or a step
  written in `SETUP_PI.md` under "Steps outside the update script".
- Never give the owner a one-off command that changes the Pi without also
  recording it there. A manual step that is not written down is a bug.
- Settings made outside the Pi (camera web pages, router DHCP bindings)
  go in `docs/hardware-and-network.md`.

## What this is

A Raspberry Pi 4 home-automation and CCTV backend (FastAPI + Python 3.13,
managed with `uv`) with a React/Vite frontend served as static files from
`frontend/dist`. One systemd service, `home-automation`, runs the backend.
All application scheduling lives in Python threads, not cron or systemd timers.

## How to work here

- Read the relevant code before proposing anything. Summarise, agree the
  plan with the owner, then implement. The owner makes design and logic
  decisions; do not make project-logic calls unilaterally.
- Small steps, one concept at a time. Plain language in code comments,
  commit messages and explanations.
- Give honest feedback. If an existing choice is a bad idea for a new
  requirement, say so plainly instead of working around it quietly.
- Flag hard-coded values (IP addresses, bucket names, hosts) rather than
  silently changing them.
- Commands that run on the Pi are given to the owner to run; wait for the
  output. One step at a time for hands-on work.
- There is no automated test suite yet, by decision. When a change needs
  a check script (a simulated disk, relay or camera), keep it in `tests/`
  and commit it with the change.
- There is no login, by decision. Since 25 Nov 2026 the owner also wants
  the page reachable from the internet, through Tailscale Funnel on the
  Pi only (see "Remote access" below). Do not add a login, and do not
  expose anything more than that section lists, without the owner
  asking.
- Never ask for or repeat a camera password or Backblaze key in chat.

## Workflow

- Development happens on a Mac. Code is pushed to GitHub, then pulled on the
  Pi with `bash scripts/update_pi.sh` (git pull, `uv sync --frozen`, service
  restart, health check).
- The frontend production build is made on the Mac and committed:
  `cd frontend && nvm use && npm ci && npm run build`. Never build it on
  the Pi. Commit `frontend/dist` with any frontend change.
- Commit messages: one short lowercase line, written like a human.
- No `Co-Authored-By` lines in commits.

## Secrets and runtime state

- Everything machine-specific lives under `runtime/` on the Pi, which is
  gitignored: camera settings (`cameras.json`), Backblaze credentials
  (`backblaze_credentials.json`, mode 0600), schedule state, editable
  automation scripts.
- Never commit credentials, bucket names tied to an account, or camera
  passwords. RTSP URLs may contain a camera login and are stored only in
  `runtime/cameras.json`.
- Defaults in `src/home_automation/config/*.py` are only used the first
  time a runtime file is created. After that the JSON file is the source
  of truth and is edited from the UI.

## CCTV rules that are deliberate

- Recording goes to RAM (`/dev/shm`) on purpose, to spare the SD card.
  `scripts/install_service.sh` sets logind `RemoveIPC=no` and linger for
  the service user; without that, a logout wipes /dev/shm.
- Each finished segment is uploaded to Backblaze B2 once, then deleted,
  whether or not the upload succeeded. There is no retry queue and no
  local backup. If uploads fall behind, the oldest waiting segment is
  dropped (`pending_upload_limit`).
- Two camera types must keep working side by side:
  - `esp32_mjpeg`: ESP32-CAM MJPEG over HTTP, GStreamer capture, x264
    software encode, MPEG-TS `.ts` segments. Day/night presets apply.
  - `rtsp`: commercial IP cameras, ffmpeg with `-c:v copy` (never
    re-encode video on the Pi), audio converted to AAC, MP4 segments.
- The two "Pause uploads" buttons act only on the cloud uploads for a
  set time; they must never stop a recorder. One keeps the clips in RAM
  and uploads them afterwards (limited by `upload_pause_buffer_mb`,
  giving way before the disk copy runs short of RAM); the other deletes
  them so nothing uploads afterwards.
- "Stop recording for N min" stops every recorder and starts them again
  by itself. Pauses and the timed stop live in memory only, so a backend
  restart always ends them.
- Uploads rotate between several Backblaze accounts, one account per
  calendar day (`CloudRotationService`, state in
  `runtime/cloud_rotation_state.json`). A past day's account never
  changes. The downloader must look in every account for a day.
- Keep the B2 object layout `camN/YYYY/MM/DD/HH/cam_N_YYYY_MM_DD_HH_MM_SS.<ext>`.
  Another project downloads these objects.
- Do not auto-restart the shared camera power relay because one camera
  fails.

## Nightly router restart that is deliberate

- With `router_restart_enabled`, the main router is power-cycled once a
  night through the `router_power` relay, at the moment the day's
  Backblaze account changes (`RouterRestartService`, called from
  `CameraUploadService`). It is for the router's health only.
- It costs about two minutes of recording on every camera, because every
  camera reaches the Pi through the router. The owner accepts this.
- It runs only in the hour after midnight. Do not add other automatic
  triggers.
- Relay ON for `router_power` is a kill switch: with the router off,
  nothing on the home network can reach the Pi to switch it back. The
  safe way is `POST /api/relays/router_power/restart` (the "Restart
  router" button), where the Pi restores the power by itself. It only
  switches the relay and does not hold uploads, by the owner's choice.
  Never ask the owner to switch that relay on from the page or from
  another device, and never do it yourself: a preview on the Mac sends
  its relay commands to the real Pi.

## Disk copy rules that are deliberate

- Call it the disk copy (the primary recording); the cloud is the backup.
  "archive" survives only in code and settings names.
- Main streams go to a USB laptop disk through `ArchiveService`: clips
  wait in RAM, move to the disk in batches, and the disk is parked
  (`hdparm -y`) between batches. Never leave it spinning; never write
  the archive to the boot pen drive.
- No day limit. When free space falls under `archive_min_free_gb` the
  oldest day is deleted in one go.
- No size limit may drop a waiting clip. A clip is dropped only when the
  RAM disk is nearly full (`archive_buffer_reserve_mb`), oldest clip of
  all cameras first. `archive_buffer_limit_mb` only starts a batch early.
- Setup is `scripts/install_archive.sh` (fstab `noauto,user`, sudoers
  for park and SMART, persistent journal).

## Recordings tab rules that are deliberate

- The Recordings tab downloads a stretch of one camera as one file,
  from the disk copy or the cloud copy (`ClipDownloadService`,
  addresses under `/api/cameras/recordings`). It is for short
  stretches; the Mac downloader stays for anything longer.
- The join is `clip_join.py`: it merges the clips' MP4 indexes and
  sends the pictures and sound as stored. No ffmpeg, nothing
  converted, nothing written on the Pi. Do not replace it with an
  ffmpeg join or a join in the browser without the owner asking; both
  were weighed on 29 Nov 2026.
- The limit is the owner's: `recordings_limit_minutes` of video within
  `recordings_limit_window_minutes`, counted separately for the disk
  copy and for the cloud copy, one download at a time. It lives in
  memory only.
- A download from the disk copy keeps the disk awake only while it
  runs (`ArchiveService.stay_awake`). Never leave the disk spinning
  for the tab's sake.
- The cloud copy is read through the Pi from every Backblaze account
  (`CloudClipSource`), and is passed on without being stored.
- No passphrase on these addresses, by the owner's choice (29 Nov
  2026). Do not add one, and do not lecture him about it.
- `tests/check_recordings.py` checks all of it on the Mac with made-up
  clips, a pretend disk and a pretend Backblaze; it needs ffmpeg.

## Banner readings that are deliberate

- The banner at the top of the page shows the Pi's own readings
  (`SystemStatusService`, `GET /api/system/status`, `SystemBanner.jsx`).
- On demand only, by the owner's condition: the Pi reads its counters
  when a page asks and at no other time. Never add a thread, a timer
  or a log file for it, and never write the readings anywhere.
- Every reading stands alone: one that cannot be had is left out and
  must never fail the address or the banner.
- Keep the banner small: icons and small figures, by the owner's
  choice. New readings go in the same style.
- `tests/check_system_status.py` checks it on the Mac with a pretend
  `/proc` and `/sys`.

## Public IP watcher that is deliberate

- `PublicIpService` asks an outside service for the home's IPv4
  address once an hour and notes a change, with the IPv6 address of
  that moment beside it. IPv6 is not watched by itself. The Public IP
  tab shows the present address and the 20 before it.
- The list lives on the RAM disk only
  (`/dev/shm/home-automation/public_ip.json`). Never write it to the
  system drive; losing it at a Pi restart is accepted.
- How often it looks is the owner's setting in the tab, 10 seconds to
  6 hours, one hour by default (`runtime/public_ip.json`). Do not add
  other triggers besides the tab's "Check now" button.
- It must never stop the backend: if it cannot start, the backend
  runs without it.
- No passphrase, by the owner's choice (29 Nov 2026).
- `tests/check_public_ip.py` checks it on the Mac with pretend
  services.

## Colours of the page that are deliberate

- The page uses two colours, by the owner's choice (29 Nov 2026):
  light ivory `#faf3eb` for surfaces and coffee brown `#6F4E37` for
  the banner, the selected tab, main buttons and icon squares. They
  are `ivory` and `coffee` in `frontend/src/index.css`; borders and
  quiet areas are light tints of the brown (`bg-coffee/5`,
  `border-coffee/15`).
- Text stays blackish (`text-slate-...`); on brown it is ivory or white.
- Green, amber and red are used only where they signal a state
  (recording, a warning, an error, the router kill switch, Relay ON).
  Do not bring in other colours.
- The one exception is the credit line pinned to the bottom of the
  window (`.credit` in `frontend/src/index.css`): blue, a script font,
  no background, always on screen. That is the owner's wish; do not
  restyle it to match the page, move it into the page, or remove it.

## Live view

- Browser live view is served by go2rtc, a separate systemd service on
  the Pi installed once with `scripts/install_go2rtc.sh`. The backend
  writes `runtime/go2rtc.yaml` from the camera list and restarts go2rtc
  through a sudoers rule. Do not re-encode video for live view.
- The player is go2rtc's `video-rtc.js`, vendored under
  `frontend/src/vendor`. Update it from a pinned go2rtc tag, never edit
  it by hand.
- The player opens a WebSocket from the browser to go2rtc: on port 1984
  at home, and on the page's own address when the page is `https`
  (`frontend/src/services/liveUrl.js`, checked by
  `tests/check_live_url.mjs`).
  The Claude desktop app's built-in browser can open the Pi page on port
  8000 but refuses that WebSocket, so live view can only be confirmed in
  the owner's own browser. Ask him to look.

## Remote access

- The page is reachable from the internet through Tailscale Funnel,
  which runs on the Pi only (`scripts/install_tailscale.sh`, steps in
  `SETUP_PI.md`). The Pi dials out to Tailscale's relay; nothing is
  opened on the router. The owner rules out port forwarding, a paid
  domain or server, and any Tailscale or VPN app on a phone.
- Public, on port 443 of the Funnel address: `/` (the page and API on
  port 8000) and `/api/ws` (go2rtc's video connection). Never publish
  the rest of go2rtc's port 1984: its own page hands out the stream
  addresses with the camera logins.
- The automation scripts are behind a passphrase, checked by the
  backend on every `/api/automations` address
  (`AutomationPassphraseService`, hash in
  `runtime/automation_passphrase.json`, check script
  `tests/check_automation_passphrase.py`). Set on the first visit;
  forgotten means deleting that file on the Pi. Keep every new
  automation address behind the same guard.
- No login on the rest of the page for now, by the owner's choice; he
  plans one later. Do not lecture him about it. His own limit is that
  nobody may reach the Mac or other devices on the home network.
- The Funnel address is `visd-ha.tail64b203.ts.net`. It is the Android
  app's default away address.
- Only the owner can test from outside, on mobile data.

## Room microphone rules that are deliberate

- ESP32 modules in wall switch boards call the Pi on port 3334 and send
  their sound without end (`MicReceiverService`, frames in
  `mic_protocol.py`). The Pi never calls a module: no module has a
  fixed address or a router binding, and none may be given one.
- The sound is kept in RAM only (`/dev/shm/home-automation/mics`), the
  last `keep_minutes` per module, as one Opus file a minute written by
  one ffmpeg per module (`MicRecorder`). Never write it to the system
  drive or the USB disk, and never upload it.
- `MicStoreService` deletes by age, then by `ram_limit_mb` (oldest
  minute of all modules first), and gives way when the RAM disk runs
  short, before the disk copy would drop a camera clip. The camera
  clips come first.
- The stored sound is as the module sent it. Loudness is applied when
  listening or downloading, never before storing.
- Every `/api/mics` address is behind the microphone passphrase
  (`PassphraseService`, hash in `runtime/mic_passphrase.json`), which
  is not the automation one. Keep every new microphone address behind
  the same guard. Never route the sound through go2rtc: its connection
  is public and has no passphrase.
- The microphone part must never stop the backend: if it cannot start
  the backend runs without it, and a damaged `runtime/mics.json` is put
  aside.
- The tab is labelled "Over" on purpose (the owner's choice), so
  others who see the page do not learn what it is. Never rename it to
  something telling. In these docs "the Microphones tab" means that tab.
- Live listening is the raw sound passed on by the backend and played
  by the page (`micLivePlayer.js`); the download is made by ffmpeg from
  the stored files (`mic_download.py`). Sound cannot be heard from
  here: ask the owner to listen.
- `tests/check_mics.py` checks all of it on the Mac with stand-in
  modules (`tests/fake_mic_module.py`); it needs ffmpeg. The firmware,
  the stand-in and the receiver speak the same protocol: change them
  together.
- The module firmware is `firmware/mic_module/mic_module.ino`, built
  and uploaded by the owner from Arduino IDE (`firmware/README.md`). It
  can be compiled, not uploaded, with the command-line tool inside
  Arduino IDE; delete the build folder afterwards.
- Its Wi-Fi, update and trial (rollback) code is taken over unchanged
  from the trial firmware and is the only part proven on hardware. Do
  not change it without the owner asking; a bad build can leave a
  module dead inside a wall.
- The Wi-Fi and update passwords live only in
  `firmware/mic_module/secrets.h`, which git ignores. Never print them,
  never ask for them, never commit them. Mask those lines when reading
  the file.

## Relay rules that are deliberate

- Relay ON/OFF means the relay coil, not the appliance. Some appliances
  are wired through normally closed contacts, so relay OFF can mean
  powered. Do not add appliance-state tracking.

## Downloader (`downloader/`)

A separate local app, not run on the Pi: Python FastAPI + b2sdk backend and a
React UI, started with `uv run visdcam-downloader` from `downloader/`. It
browses, downloads, joins and time-lapses the clips the Pi uploads. It
stays for long stretches and time-lapse; short stretches can also be
downloaded from the Pi page's Recordings tab. It
gets the Backblaze account list from the Pi and searches every account.
It has its own `pyproject.toml`, `.venv`, `frontend/` and gitignored
`runtime/`. See `downloader/README.md`. Clip names carry the clip END time.

## Android app (`android/`)

A separate small app, not run on the Pi: one Java file that shows the
Pi's own page in a web view, opened on Live View with `?tab=live`. It
tries the home address first, then the Tailscale Funnel address, then
shows its address screen. It is
built on the Mac with `bash android/build.sh` (JDK 17 and the Android
command-line tools, no Gradle) and copied to the phone as an APK, which
is not committed. Keep it a plain window onto the page: internet is its
only permission, and features belong in the page, not in the app. The
signing key lives in the gitignored `android/runtime/`. See
`android/README.md`. It cannot be run on the Mac; the owner tries it on
his phone.

## Layout

```
src/home_automation/
  api/        FastAPI app, routes, dependency helpers
  config/     pydantic settings models and static hardware config
  services/   long-lived services (relays, watering, cameras, upload,
              room microphones)
frontend/src/ React UI (tabs: relays, cameras, live view, recordings,
              watering, microphones, automations, public IP)
scripts/      Pi setup and update scripts, go2rtc install, LAN camera finder
automation_templates/  default standalone automation scripts
downloader/   local Mac/Windows app for the uploaded clips (own venv and UI)
android/      Android app that shows the Pi's page on Live View (own build)
firmware/     Arduino sketches for the modules that talk to the Pi
```
