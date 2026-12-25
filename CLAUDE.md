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
- There is no login, by decision: looking at the page is open. Since
  6 Dec 2026 every button that changes something asks for the admin
  password (see "Admin password" below). Since 25 Nov 2026 the owner
  also wants the page reachable from the internet, through Tailscale
  Funnel on the Pi only (see "Remote access" below). Do not add a
  login, and do not expose anything more than that section lists,
  without the owner asking.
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
  oldest day is deleted in one go, with the room microphones' sound of
  that day (see "Room microphone rules").
- No size limit may drop a waiting clip. A clip is dropped only when the
  RAM disk is nearly full (`archive_buffer_reserve_mb`), oldest clip of
  all cameras first. `archive_buffer_limit_mb` only starts a batch early.
- Setup is `scripts/install_archive.sh` (fstab `noauto,user`, sudoers
  for park and SMART, persistent journal).

## Recordings tab rules that are deliberate

- The Recordings tab downloads a stretch of one camera as one file,
  from the disk copy or the cloud copy (`ClipDownloadService`,
  addresses under `/api/cameras/recordings`). The Mac downloader
  stays for time-lapse.
- The join is `clip_join.py`: it merges the clips' MP4 indexes and
  sends the pictures and sound as stored. No ffmpeg, nothing
  converted, nothing written on the Pi. Do not replace it with an
  ffmpeg join or a join in the browser without the owner asking; both
  were weighed on 29 Nov 2026.
- The limits are the owner's (6 Dec 2026). The disk copy has none:
  any stretch up to a full day in one file, any number of downloads
  side by side. The cloud copy keeps `recordings_limit_minutes` of
  video within `recordings_limit_window_minutes`, counted in memory
  only. Do not bring a limit or a cap back for the disk copy.
- A download longer than `recordings_password_over_minutes` (60), from
  either copy, asks for the admin password. The browser fetches the
  file by itself, so the page first gets a ticket from
  `POST /api/cameras/recordings/ticket` (behind the admin guard) and
  hands it in with the download: good once, for that stretch, for a
  minute. Never put the password itself in an address.
- The calendar in the tab shows, per camera, the days the disk copy
  holds. It comes from the list the last batch noted
  (`ArchiveService.known_days`, kept in RAM beside the waiting clips),
  so it never wakes the disk and is as old as the last batch.
- A click on a marked day shows its hours and wakes the disk, by the
  owner's choice (6 Dec 2026). Opening the tab or choosing the disk
  copy must not wake it. "Show what is stored" stays only where
  there is no calendar: the cloud copy, and the disk copy before
  the first batch.
- A download from the disk copy keeps the disk awake only while it
  runs (`ArchiveService.stay_awake`). Never leave the disk spinning
  for the tab's sake.
- The cloud copy is read through the Pi from every Backblaze account
  (`CloudClipSource`), and is passed on without being stored.
- Looking, and downloads up to that length, need no password, by the
  owner's choice (29 Nov 2026). Do not lecture him about it.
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
- Looking needs no password, by the owner's choice (29 Nov 2026).
  "Check now" and the setting ask for the admin password, like every
  button.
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
- The one exception is the credit line at the foot of the page
  (`App.jsx`): blue, in the page's own font, the owner's name in bold.
  That is the owner's wish; do not recolour, pin or remove it.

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
- The automation scripts are behind the admin password on every
  `/api/automations` address, the ones that only show a script
  included (see "Admin password" below).
- Looking at the rest of the page is open, by the owner's choice. Do
  not lecture him about it. His own limit is that nobody may reach the
  Mac or other devices on the home network.
- The Funnel address is `visd-ha.tail64b203.ts.net`. It is the Android
  app's default away address.
- Only the owner can test from outside, on mobile data.

## Admin password that is deliberate

- Two passwords only, by the owner's design (6 Dec 2026): the admin
  one, and the one of the "Over" tab, which stays separate. Do not add
  a third.
- Looking is open. Every address that changes something asks for the
  admin password: `dependencies=[AdminRequired]` from
  `api/guards.py` on every POST, PUT and DELETE outside `/api/mics`,
  and on every `/api/automations` address. Put the same guard on every
  new address that changes something;
  `tests/check_admin_password.py` reads the backend's own list of
  addresses and fails if one is left open.
- The one exception, by the owner's decision of 26 Dec 2026: the
  "Smart Switches" tab (`/api/appliance`) asks for no password at all,
  for its buttons too. See "Appliance and voice command rules". Do not
  take this as a pattern for other tabs.
- The page asks at every such click, unless "admin mode" was switched
  on with the password at the top of the page (`AdminGate.jsx`,
  `adminApi.js`; every changing call goes through `adminFetch`). Admin
  mode lives in the page's memory only. Never store the password on
  the device (no localStorage, sessionStorage or cookie): the owner
  wants it forgotten when the browser or the app is closed.
- A request made on the Pi itself, to `127.0.0.1`, passes without a
  password: the automation scripts switch relays that way. Tailscale
  Funnel also reaches the backend from the Pi's own address, and is
  told apart by the `X-Forwarded-Host` header Tailscale adds
  (`from_the_pi_itself` in `api/guards.py`). Do not loosen that check.
- Only a salted hash is kept, in `runtime/admin_passphrase.json`
  (`PassphraseService`). The first visit sets it; both passwords can be
  changed in the page by giving the present one; forgotten means
  deleting the file on the Pi.
- The scheduled watering and the nightly router restart run inside the
  backend and are not affected.

## Room microphone rules that are deliberate

- ESP32 modules in wall switch boards call the Pi on port 3334 and send
  their sound without end (`MicReceiverService`, frames in
  `mic_protocol.py`). The Pi never calls a module: no module has a
  fixed address or a router binding, and none may be given one.
- The sound is recorded to RAM (`/dev/shm/home-automation/mics`), the
  last `keep_minutes` per module, as one Opus file a minute written by
  one ffmpeg per module (`MicRecorder`). Never write it to the system
  drive, and never upload it. The one thing that leaves the house is
  a spoken request to the appliance, the few seconds after its wake
  phrase (see "Appliance and voice command rules").
- Since 6 Dec 2026 the finished minutes are also copied to the USB
  disk, under `mics/<module>/YYYY/MM/DD/HH/` (`MicDiskCopy`, switch
  `disk_copy_enabled` in the tab). The copy only rides along with a
  batch the cameras' disk copy runs anyway, "Run a batch now" and the
  shutdown batch included. Never wake the disk for the sound alone: no
  thread, no timer, no early batch for it.
- On the disk the sound lives as long as the video: the oldest day is
  deleted for the cameras and the microphones together
  (`ArchiveService._free_space`). Do not give the sound a day or size
  limit of its own. The disk copy of a module taken off the list is
  not deleted; never delete on the disk by the module list.
- The sound on the disk is not protected: anyone who takes the disk
  can play it. The owner accepts this (6 Dec 2026).
- `MicStoreService` deletes by age, then by `ram_limit_mb` (oldest
  minute of all modules first), and gives way when the RAM disk runs
  short, before the disk copy would drop a camera clip. The camera
  clips come first. A minute that has not reached the disk yet is not
  deleted for its age; the other two rules still delete it, so a disk
  that stays away cannot fill the RAM.
- What anyone can read about the disk copy (`ArchiveService.status`,
  `known_days`, the `/api/cameras/archive` addresses, the activity
  log) must not mention the sound. What the disk holds of it is told
  only behind the microphone passphrase.
- The stored sound is as the module sent it. Loudness is applied when
  listening or downloading, never before storing.
- A module sends its sound in one of three sizes, full, small or
  smallest (`firmware/mic_module/sound_sizes.h`, frames in
  `mic_protocol.py`), because a weak Wi-Fi link cannot carry the full
  size. By default the module picks the size itself from how full its
  waiting queue is. The owner can fix it per module in the tab
  (`send` in `runtime/mics.json`).
- The Pi sends a module three things only, all over the connection
  the module opened: its settings (`_tell_send` in
  `MicReceiverService`: the sound size, and the sending power), when
  the owner presses Restart in the tab, the restart
  (`restart_module`), and, since 25 Dec 2026, "set an output" to a
  module that switches things (`set_output`, see "Appliance and voice
  command rules"). Do not add other messages to a module, and do not
  make the Pi call one.
- A module right beside its access point sends at low power, because
  its own radio bursts buzz in the microphone (`PowerJudge` in
  `sound_sizes.h`, `power` in `runtime/mics.json`, a choice per module
  in the tab). Low only with a strong signal, full again when the
  signal weakens, always full after a restart and during a firmware
  trial. Do not let a module lower its power on a weak link.
- A module starts itself again only when it picks its own size, is at
  smallest and still falls behind for 2 minutes, with a wait that
  doubles after every restart that did not help (`RestartJudge` in
  `sound_sizes.h`). Never with a size fixed in the page, never during
  a firmware trial. Do not make it restart sooner or for other
  reasons without the owner asking.
- The Pi turns every size back into plain sound on arrival
  (`SoundDecoder`), so everything behind it is the same for all sizes.
  The small sizes travel 4 times louder and are made quieter again;
  what is stored must have the same loudness at every size.
- `firmware/mic_module/sound_sizes.h` has no Arduino in it on purpose:
  `tests/check_mics.py` compiles it on the Mac
  (`tests/mic_firmware_check.cpp`) and checks its coding bit for bit
  against the Pi's and its picking against made-up queues. Change the
  coding or the picking only together with those checks.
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
- A download reads RAM unless the page asks for the disk
  (`source=disk`); only that, and "Show what the disk holds that day",
  wake the disk, and it is parked again a few minutes later
  (`ArchiveService.disk_root`, `stay_awake`). One download from the
  disk holds a day at most.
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

## Appliance and voice command rules that are deliberate

- The appliance (`firmware/appliance`, board in
  `docs/appliance-board.md`) is a room microphone module that also
  switches four outputs and reads four wall switches. To the Pi it is
  a module like the others: it calls port 3334, its sound is recorded
  like theirs, and every rule of the section above holds for it.
- It is its own sketch, by the owner's wish (25 Dec 2026), though most
  of it is the microphone firmware. `sound_sizes.h` in its folder must
  stay the same file as in `firmware/mic_module`. Its passwords are in
  its own git-ignored `secrets.h`; the same rules as for the
  microphone module's.
- The owner's switch rule lives in the firmware and needs neither the
  Pi nor the Wi-Fi: a wall switch moved to on switches its output on,
  moved to off switches it off, never the other way; a command sets
  the output whatever the switch's position; after a power cut every
  output follows its switch. A restart without a power cut (firmware
  update, the Restart button, the module restarting itself) keeps the
  outputs as they were.
- The Pi does the listening (`VoiceService`), in the sound of the
  modules that have outputs only. The recogniser is Vosk, on the Pi;
  its model is fetched by `scripts/install_voice.sh` into
  `runtime/voice-model`. It is told the wake phrase and the commands
  and nothing else, so it cannot write down what is said in the room.
  Do not make it listen to the plain microphone modules, and do not
  store what it hears: the last 20 commands are kept in memory for
  the tab, nothing more.
- A command is "switch on", "turn on", "switch off" or "turn off" and
  the output's spoken name, after the wake phrase (in one breath, or
  within 8 seconds of it). The wake phrase (`wake_phrase`, "okay home"
  at first) and the names (`output_names` per module) are the owner's
  settings in the tab, in `runtime/mics.json`. Words the recogniser
  does not know are refused when saving ("visd" is one). These fixed
  sentences are understood by the Pi itself and never leave the house.
- Since 25 Dec 2026 a request may also be spoken freely after the
  wake phrase, in English, Hindi or both. The Pi cannot understand
  that itself, so it sends the request to a cloud service, Google's
  Gemini Decision 2 (`voice_cloud.py`). What is sent is the few
  seconds after the wake phrase only, cut out by loudness
  (`voice_clip.py`): never sound without the wake phrase, never a
  plain microphone module's, nothing without a key or with "Understand
  any wording" switched off in the tab (`voice_cloud_enabled`). Do not
  widen what is sent, and do not send the wake phrase's detection to a
  service: the room's sound would leave the house all day.
- The service is asked two things, which output and what to do, and
  the Pi acts only when both answers are sure enough (`SURE_ENOUGH`).
  A wrong switch is worse than a request not acted on: do not lower
  that without the owner asking.
- The service's key is typed in the tab (`PUT /api/mics/voice/key`),
  tried once, and kept in `runtime/voice_cloud_key.json` (mode 0600).
  No address may send it back. Never print it, never ask for it in
  chat, never commit it; the same goes for
  `runtime/gemini_api_key.txt` on the Mac, which only
  `tests/try_cloud_voice.py` reads.
- The cloud service is a first step. The owner's hard requirement is
  to understand the requests in the house later, on cheap hardware.
  Keep the cloud part behind `CloudListener` so another listener can
  take its place.
- A module tells the Pi its outputs and switches (frame 6) and the Pi
  tells it "set an output" (frame 18); `mic_protocol.py`,
  `appliance.ino` and `tests/fake_mic_module.py` change together.
- The outputs' buttons and the voice settings are in two places, by
  the owner's decision of 26 Dec 2026. In the "Over" tab as before,
  behind its passphrase like every `/api/mics` address. And in a tab
  of their own, "Smart Switches" (`SmartSwitchesPanel.jsx`,
  `api/routes/appliance.py`, addresses under `/api/appliance`), which
  has no password at all: anyone who has the page may switch an
  output, change the names and the wake phrase, and give or remove
  the cloud service's key. The owner accepts that. Do not put a
  password on that tab, and do not move these things elsewhere,
  without the owner asking.
- The Smart Switches tab must give no hint that a board hears more
  than commands. No microphone icon, no live listening, no download,
  no word of sound, recording or storing, in the page or in what
  `/api/appliance` answers or refuses. A module without outputs
  counts as unknown there, so the plain microphone modules never
  show. Every answer of that file is put together field by field for
  this reason: never pass on `MicSettings`, the receiver's status or
  the voice status whole. `tests/check_voice.py` looks for telling
  words in the answers; keep that check when adding to the tab.
- Both tabs save through the same code (`appliance.py` calls the
  functions of `routes/mics.py`), so a rule for a name or the wake
  phrase holds in both.
- Voice must never stop the backend or the microphones: without the
  package or the model the rest runs as before and the tab says what
  is missing. The same for the cloud service: it is asked from a
  thread of its own, and without internet or with a refused key the
  fixed sentences go on working.
- `tests/check_voice.py` checks it on the Mac with a stand-in module
  and a pretend recogniser, `tests/check_voice_cloud.py` the freely
  spoken part with made-up sound and a pretend service; neither sends
  anything. How well speech is recognised cannot be checked from
  here: the owner tries it by speaking.

## Visitors list that is deliberate

- Inside the "Over" tab, behind its passphrase, the owner sees who has
  the page open, on which tab, and what they pressed (6 Dec 2026). No
  login is added for it: a "visitor" is a device.
- `VisitorMiddleware` sits in front of the whole backend and tells
  `VisitorService` about every call to `/api/...`: the address, the
  browser's own description, and three headers the page adds to each of
  its calls (`frontend/src/services/pageCalls.js`): `X-Page-Id` (a name
  the page made up for its browser, kept in that browser's
  localStorage), `X-Page-Tab`, `X-Page-Shown`. The names say nothing on
  purpose. The made-up name is no secret and opens nothing; the rule
  that the admin password is never kept on a device stands.
- No address was added for "I am here": the banner's call every 3
  seconds is the sign. Do not add an open address for it.
- Every call that changes something gets a line of the history, with
  whether it was done or refused; give a new address its words in
  `VisitorService._known_action` (without them the line shows the bare
  address). Looking at a status gets no line.
- The history lives on the RAM disk only
  (`/dev/shm/home-automation/visitors.json`, 4 days, 5000 lines at
  most). Never write it to the system drive. Only the names the owner
  gives to devices are kept, in `runtime/visitor_names.json`, written
  when he saves one.
- No thread and no timer: "left" is noticed at the next call of
  anybody, or when the list is looked at.
- It must never fail or slow a call: the middleware swallows its own
  errors, and without the service the backend answers as before.
- Both addresses are under `/api/mics/visitors`, behind the microphone
  passphrase. Nothing outside that tab may show or hint at the list.
- `tests/check_visitors.py` checks it on the Mac with a pretend clock.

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
              room microphones, voice commands, who uses the page)
frontend/src/ React UI (tabs: relays, smart switches, cameras, live view,
              recordings, watering, microphones, automations, public IP)
scripts/      Pi setup and update scripts, go2rtc install, LAN camera finder
automation_templates/  default standalone automation scripts
downloader/   local Mac/Windows app for the uploaded clips (own venv and UI)
android/      Android app that shows the Pi's page on Live View (own build)
firmware/     Arduino sketches for the modules that talk to the Pi
```
