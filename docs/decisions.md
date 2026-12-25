# Decisions

The living list of what the owner has decided and why. A new session (any
AI assistant or a person) reads this before proposing anything. Do not
reopen a decision here unless the owner brings it up. When a new decision
is made, add it here with the date, in plain words.

## How we work

- **Everything comes from the repository.** Code goes Mac -> GitHub -> Pi
  (`bash scripts/update_pi.sh`). Nothing is changed on the Pi by hand.
- **The rebuild rule.** If the Pi's system USB drive dies, a new drive must
  be brought to the same state quickly from this repository alone. So any
  step that has to be done on the Pi outside `update_pi.sh` is either a
  script in `scripts/` or is written down in `SETUP_PI.md` under "Steps
  outside the update script". A manual step that is not written there is a
  bug. The same goes for settings made outside the Pi (camera web pages,
  router bindings): they are written in `docs/hardware-and-network.md`.
- **Ask before changing code logic or Pi settings.** Summarise, agree,
  then implement. The owner makes design and logic decisions. Documentation
  files (this one, `CLAUDE.md`, `README.md`, `SETUP_PI.md`, `docs/`) may be
  updated without asking.
- **Commands on the Pi are run by the owner.** Give him the exact command
  and wait for the output. SSH from the Mac (`ssh pi`) exists for reading.
- **One step at a time** for hands-on work. Plain language. Numbers in
  tables. Honest feedback, including when an earlier choice was wrong.
- **Secrets never in chat or in git.** Camera passwords and Backblaze keys
  are typed by the owner into the Pi UI and live only under `runtime/`.
- Commit messages: one short lowercase line. No `Co-Authored-By`. The owner
  pushes to GitHub himself.

## Words

- **Disk copy**: the full-quality recording on the USB disk. It is the
  primary recording.
- **Cloud copy**: the small sub-stream recording in Backblaze. It is the
  backup against theft, sabotage or disk failure.
- Never call the disk copy "archive" in UI text or prose. The word remains
  only in code and settings names (`archive_*`, `ArchiveService`).

## Recording

| Decision | Reason |
|---|---|
| Disk copy = main stream, cloud copy = sub stream with audio, live view = main stream with a Main/Sub switch | Full quality at home, small uploads |
| Video is never re-encoded on the Pi (`-c:v copy`) | CPU and heat; no fan |
| Clips are recorded to RAM (`/dev/shm`), never to the system drive | Wear on the USB pen drive |
| No buffering through the system drive either | Same reason; RAM batches instead |
| The USB disk rests (parked) between batches and never spins all day | The owner wants the disk to last |
| No day limit on the disk; delete the oldest day when free space is under `archive_min_free_gb` | "Fill the disk" is simplest |
| **No recording may be dropped while RAM has room** (22 Nov 2026) | Stated by the owner when the fourth camera was added. No size limit drops a waiting clip; only a nearly full RAM disk does (`archive_buffer_reserve_mb`), oldest clip of all cameras first |
| The disk rests as long as RAM allows; batches run on the timer, early batches are only a safety net (22 Nov 2026) | 4 GB of RAM is there to be used |
| Clips waiting in RAM are lost on a sudden power cut or crash; accepted (22 Nov 2026) | The UPS covers short cuts; the cloud copy remains |
| Every camera: main stream to the disk, sub stream to the cloud, whatever the camera's bitrates are | Bitrates are tuned on the camera's own page, any time |
| The day's cloud copy of all cameras together must stay under 10 GB | One free account per day |
| An open RTSP stream on the LAN (cam4 has no stream login) is not a concern (22 Nov 2026) | Owner's call |
| Cloud upload is tried once, then the clip is deleted, no retry queue | RAM is finite and the system drive must not be written to. The disk copy is the primary recording and holds everything; the cloud is the backup. Accepted with it: an internet outage leaves a gap in the cloud copy for that time. Failed uploads are counted per camera in the UI |
| No speed-up or time-lapse on the Pi | CPU; done in the downloader on the Mac |
| The shared camera power relay is never restarted automatically | One failing camera must not cut the others |

### Disk rest study (started 23 Nov 2026, temporary)

The owner wants to see for a few days when the disk is woken, how long it
runs and when it is parked. "Log disk activity" in the Disk copy tab writes
this to `runtime/disk_activity.csv` on the system drive (accepted for the
length of the study). `GET /api/cameras/archive/activity` gives the lines
and a summary per day. When the analysis is done the switch is turned off;
the code stays, the file can be deleted. If the sleep check finds the disk
awake by itself, it is only written down, not parked again: what to do
about it is the owner's decision once there is data.

## Cloud accounts (Backblaze B2)

| Decision | Reason |
|---|---|
| Several free accounts, one account per calendar day (Asia/Kolkata) | Each account has 10 GB free |
| A past day's account never changes; the downloader searches every account | Clips must stay findable |
| No automatic switch when an account refuses uploads | It would confuse the downloader. Manual way: untick the account in the UI |
| Bucket lifecycle stays 3 days till hide + 1 till delete | Add accounts rather than shorten it |
| No $0 spending cap; a small bill is accepted | Caps caused silent loss on 20 and 21 Nov 2026 |
| Object layout `camN/YYYY/MM/DD/HH/cam_N_YYYY_MM_DD_HH_MM_SS.<ext>` is fixed | Another project downloads these objects |

### Interrupting on purpose (23 Nov 2026)

Video calls sometimes break up. The owner used to press Stop Recording
during a call and then forget to start it again, so there are now four
buttons, and three of them end by themselves.

| Button | What it does | When to use it |
|---|---|---|
| Stop Recording | Stops every recorder until Start Recording | Maintenance; the only one that does not end by itself |
| Stop recording for N min | The same, and recording starts again by itself | When everything must be quiet for a while |
| Pause uploads, upload the clips afterwards | Only the uploads wait; clips are kept in RAM and uploaded at the end | A call, when the cloud copy should stay complete |
| Pause uploads, skip the clips | Only the uploads stop; the cloud clips of that time are deleted | A call, when a burst of uploads afterwards is not wanted |

| Decision | Reason |
|---|---|
| The two pauses never stop a recorder | Only the uploads share the internet line with a call. The disk copy, the primary recording, must go on |
| In the pause that uploads afterwards, the waiting clips have a size limit (200 MB by default) and give way before the disk copy runs short of RAM | The same RAM holds the clips waiting for the disk; the disk copy comes first |
| The pause that skips the clips leaves a gap in the cloud copy; accepted | The disk copy has that time in full quality |
| The lengths are set in the UI: one for both pauses, one for the timed stop (20 minutes each by default) | The owner's choice per situation |
| A backend restart ends a pause or a timed stop | A forgotten interruption must never outlive a restart |

## Router

| Decision | Reason |
|---|---|
| The main router is power-cycled once a night, at the moment the day's Backblaze account changes (just after midnight), through the `router_power` relay (23 Nov 2026) | For the router's own health. Midnight is the safest time: streets still active, no office calls (the owner works 2 PM to 10 PM, sometimes 11 PM), thefts have happened around 1 AM |
| About two minutes without recording on all cameras during that restart is accepted (23 Nov 2026) | Every camera reaches the Pi through the router's own ports |
| The real gap of the nightly restart is about 4 minutes 40 seconds per camera, and that is accepted too (26 Nov 2026) | Measured on the first real restart. The clip being written when the power goes is deleted when the recorder starts again, which adds about 2 minutes 45 seconds from before the router went off. Finishing the clips just before the power cut would save them; the owner chose to leave it as it is |
| No separate network switch on the roof (23 Nov 2026) | Considered and declined by the owner; the nightly gap is acceptable to him |
| Power off 30 seconds, then hold uploads at least 1 minute (owner's figures); after that wait until the internet answers, 5 minutes at most (23 Nov 2026) | A fibre router can need more than a minute; an upload that fails is deleted, not retried |
| The restart runs only in the hour after midnight; if the Pi was off at midnight that night is skipped (23 Nov 2026) | The internet must never be cut during the day or the owner's office hours |
| Uploads in progress finish first and the others wait in RAM, so no cloud clip is lost beyond the recording gap | |
| The Main Router card has a "Restart router" button: the Pi cuts the power and brings it back by itself after the nightly restart's off time, 30 seconds (25 Nov 2026) | Relay ON for the router is a kill switch: with the router off, no phone or computer can reach the Pi to switch it back, though the Pi keeps running |
| That button only switches the relay; uploads are not held (25 Nov 2026) | Owner's choice, the simple way. Accepted with it: cloud clips that finish while the router is starting fail and are deleted |
| The plain Relay ON and Relay OFF buttons for the router stay, in a red box, and Relay ON asks first (25 Nov 2026) | The danger must be evident, and a slip of the finger must not cut the router |

## Downloader

- Offers Cloud or Pi disk as the source; no automatic preference.
- No local archive feature (cloud download costs; never wanted).

### Camera downloader in the Pi page (built 29 Nov 2026)

The owner wants to download camera recordings from the Pi's own page,
from any computer anywhere, without starting the Mac app. It is the
Recordings tab. Background is in `docs/pi-downloader-context.md`.

| Decision | Reason |
|---|---|
| A download from the Pi page is limited: 60 minutes of video in every 15 minutes, and one download at a time (owner, 29 Nov 2026: "like 1 hour video per 15 minute") | Long downloads from outside are limited by the internet line and by Tailscale's own speed limits, and they keep the disk awake. A day of cam4 is about 22 GB. The downloads of one copy are counted together, so four cameras can be fetched for 15 minutes each. Both figures are settings in the CCTV tab |
| The limit is raised to 6 hours of video in every 15 minutes (owner, 29 Nov 2026, the same evening) | He watched the banner's readings while downloading and the Pi stayed healthy, so one hour was too little. The tab offers lengths up to 6 hours. Accepted with it: six hours of cam4 is about 5.6 GB, the disk stays awake for the whole download, and nobody else can download until it is done |
| The limit is counted separately for the disk copy and for the cloud copy (owner, 29 Nov 2026, after the first downloads on the Pi) | His choice. The cloud copy is about an eighth of the size, so its own 60 minutes add little to the line, and it never touches the disk. Accepted with it: up to 120 minutes of video in 15 minutes over both copies |
| The Mac app stays for anything longer and for time-lapse, used on the home network as today (29 Nov 2026) | It replaces the earlier wish to retire the Mac app |
| The join runs on the Pi, by merging the clips' indexes, without ffmpeg (29 Nov 2026) | The Pi reads every byte from the disk and sends it whichever side joins, so joining in the browser would not spare the Pi. This way gives a normal MP4 in any browser, at the home address too, with the file size known before the download starts |
| No passphrase on the recordings, for now (owner, 29 Nov 2026) | His choice. The addresses that list and serve disk clips were open before as well |
| The tab is called "Recordings" (owner, 29 Nov 2026) | |
| The cloud copy is a source in the same tab, read through the Pi (29 Nov 2026) | The owner asked for it in the same go. A browser cannot read the buckets without the keys. The cloud copy is small (43 to 125 MB an hour per camera), so passing it through the home line is acceptable |
| The file from the cloud copy has `_cloud` in its name | So the small copy is not mistaken for the full one. Added by the assistant |
| The limit is remembered in memory only; a download that breaks off still counts | Like the pauses: simple, and a restart clears it |

Tried on the Mac on 29 Nov 2026 with real clips fetched from the Pi's
disk: 4 clips of cam1, 5 of cam3 (with a recorder restart in between)
and 3 of cam4. Each joined file holds exactly the same pictures and
sound, with the same times, as ffmpeg's join of the same clips; Apple's
own reader opens them and copies every picture; a clip cut short is
left out and named. Reading the indexes of one hour (20 clips) took
0.05 seconds on the Mac. The owner played the three files in QuickTime
and VLC the same day: they play fine.

The whole of it (addresses, limit, both sources, the tab) was then
written and checked on the Mac with made-up clips, a pretend disk and a
pretend Backblaze (`tests/check_recordings.py`), and the tab was tried
in a browser against that stand-in.

On the Pi, 29 Nov 2026: the owner downloaded 15 minutes of cam4 from
the disk copy (280 MB) and the same from the cloud copy (10 MB, so the
reading back from real Backblaze works). Both are normal MP4 files of
18 minutes: every clip that overlaps is taken whole. Opening the cloud
file with VLC through "Open With" brought up macOS's "could not verify"
message. The file is a normal MP4; the likely cause is the browser's
download mark together with VLC, not confirmed (see `README.md`,
"Recordings tab").

A file over 4 GB was tried on the Mac when the limit was raised: a
4.5 GB join of a real cam4 file, read back by ffmpeg, holds every
picture and sound piece of the source. It was not written to disk (the
Mac had 7 GB free), so QuickTime has not opened such a file yet.

Not tried yet: a download from outside the home, a file over 4 GB in
QuickTime, and a stretch in which a camera's settings changed.

Known and left as it is for now:

- The newest disk-copy clips, up to about half an hour, are still
  waiting in RAM and are not offered from the disk copy. The cloud copy
  has them. (The Mac app has the same gap.)
- A download that breaks off cannot be continued; it is started again.
- Playing a single clip in the page is not built.
- In the Android app a download does nothing: the app is a plain window
  onto the page and has no way to save a file. The phone's browser
  works.

## Access and testing

| Decision | Reason |
|---|---|
| No login on the Pi page or the downloader | The Pi is reachable only from the home network; port 8000 is not forwarded and nothing is exposed to the internet. The people on that network (family and a tenant) are trusted. A login would add effort and daily inconvenience for no practical gain. Accepted with it: any device on the home network can use the page, including the addresses that edit and run automation scripts and the one that exports the Backblaze accounts to the downloader. Revisit if remote access is ever added or the network gets untrusted users; a passphrase design is kept for that day in `docs/two-tier-storage-plan.md` (Part 1) |
| No automated test suite yet | The design is still changing quickly and a suite would be rewritten with every change. Each change is checked on the real hardware before it is trusted, and the system checks itself while running: every finished clip is probed and discarded loudly if unplayable, per-camera counters and lights show failures, and the update script checks that the service answers. A suite will be added when the design settles |
| A check script written for a change (for example with a simulated disk or relay) is kept in `tests/` | It costs nothing extra once written, and it is the start of the suite |

## Remote access (being explored since 25 Nov 2026)

The owner wants to open the Pi page from anywhere in the world, switch
things from there and watch live view. Nothing is built yet. Decided so
far:

| Decision | Reason |
|---|---|
| It must work on any device in any browser, with nothing to install or set up on that device | The owner's requirement |
| No private-network app on the phones (Tailscale, WireGuard and the like) | With such an app on his phone, his office app and some bank apps complain |
| The way in is Tailscale Funnel, running on the Pi alone (25 Nov 2026) | The Pi keeps a connection open to Tailscale's relay and a browser anywhere reaches the page through it. Free, no domain, nothing on the phone, no router change, and the HTTPS lock is opened on the Pi, not at the relay. Set up with `scripts/install_tailscale.sh` |
| Two things are public: the page with its API, and go2rtc's video connection `/api/ws`. The rest of go2rtc's port stays inside the home network (25 Nov 2026) | go2rtc's own page hands out the stream addresses with the camera logins |
| The Pi's name on Tailscale is `visd-ha` (25 Nov 2026) | The name is listed in a public register of certificates, so it says nothing private. The full address is `visd-ha.tail64b203.ts.net` |
| Tailscale may not change the Pi's name lookups (`--accept-dns=false`) | Recording and uploads must not depend on anything set in Tailscale |
| Tailscale on the Pi alone is acceptable (25 Nov 2026) | Only the app on a phone causes the trouble above |
| No extra spend at all: no paid domain, no rented server (25 Nov 2026) | The owner's condition. A free domain would be acceptable if a dependable one exists |
| No port forwarding, nothing opened inbound on the ZTE router | He wants no way from the internet into the home network. The line has no fixed public address either |
| No login while this is being built; login and other protection are added later | Owner's call. He does not mind much if someone reaches the Pi page. What he does mind is anyone reaching the Mac or other devices on the home network |

### Passphrase on the automation scripts (26 Nov 2026)

| Decision | Reason |
|---|---|
| The Automations tab asks for a passphrase; nothing else on the page does | The scripts can run anything on the Pi, and the page is now reachable from the internet. The owner wants this one small protection for now |
| The backend checks it on every address that shows, edits or runs a script, not only the page | A screen alone would stop nobody who calls the address directly |
| The first visit to the tab sets the passphrase; after that it is asked for every time the page is loaded | Owner's design. Until one is set, the script addresses refuse everyone |
| Only a salted hash is kept, in `runtime/automation_passphrase.json` | No passphrase in git, in chat or in plain text on the Pi |
| Forgotten: delete that file on the Pi and the tab asks for a new one. There is no "change passphrase" on the page | Owner's design: changing it needs a login to the Pi. Replaced on 6 Dec 2026: this passphrase became the admin password, its file is `runtime/admin_passphrase.json`, and it can be changed in the page |
| A wrong passphrase is answered after one second, one at a time | Guessing over the internet is held to about one try a second |
| Scripts started by the Pi itself (the schedule) are not affected | The check sits on the web addresses only |

Still open: the sub stream as the default from outside, keeping script editing and the
Backblaze export away from outside visitors, and the login.

The "No login" row under Access and testing describes the Pi before the
install script has been run. Once it has, the page is reachable from the
internet without a login, by the owner's choice above.

## The Pi's readings in the banner (29 Nov 2026)

The owner wanted to know what a download from the Recordings tab costs
the Pi, and from that came a standing display: the Pi's own state in
the banner at the top of the page, visible on every tab.

| Decision | Reason |
|---|---|
| The readings are in the top banner, on every tab | Owner's idea, instead of a measuring script used once |
| They are read on demand only: when an open page asks, never by themselves | The owner's condition: nothing more may run around the clock on the Pi. With no page open it costs nothing |
| Thirteen readings: processor, temperature, free memory, network up and down, USB disk awake or parked; and RAM disk fill, low voltage or heat warning, cameras recording, processor by program, USB disk read and write speed, uploads waiting and failed, running since, free space on the system pen drive | The first five and the eight proposed after them; the owner took all |
| Small figures with icons, no big labels. "Terrace Control" is small; the description, the large icon and the "check backend" button are gone | Owner's direction, to make room |
| An open page asks every 3 seconds, and not while it is in the background | Often enough to watch a download, and a forgotten tab costs nothing |
| The address `GET /api/system/status` has no passphrase | Like the rest of the page. It tells nothing of what the cameras see |

Checked on the Mac with a pretend `/proc` and `/sys`
(`tests/check_system_status.py`), and the banner was looked at in a
browser against a stand-in. Not known until it runs on the Pi: whether
this Pi's system offers the low-voltage reading (it is left out if
not), and what one answer costs there (0.4 ms on the Mac).

## Public IP tab (29 Nov 2026)

The owner wants to see how often the internet provider changes the
home's public address.

| Decision | Reason |
|---|---|
| A tab "Public IP" shows the present address and the 20 before it, each with the time it was noticed | Owner's design |
| The Pi looks once an hour, and at backend start. A changed address is a new entry; the same address does nothing | Owner's design. Accepted with it: a change shows up to an hour late, and one that comes and goes within the hour is missed |
| The address is asked from a small outside service, with a second one as fallback | The router knows only an inner address, as the provider seems to share one address between customers |
| IPv4 is what is watched. The IPv6 address is noted beside each IPv4 change and not watched by itself | Owner's choice |
| The list is a small file on the RAM disk, never on the system drive. Lost when the Pi restarts or loses power | Owner's choice. On the RAM disk rather than in the backend's memory, so that an update does not empty it |
| No passphrase on the tab | Owner's choice, told that anyone who opens the page from outside can read the addresses |
| "Look every" in the tab sets how often the Pi looks: 10 seconds to 6 hours, one hour by default, used at once (owner, 29 Nov 2026) | Owner's request. This one setting is kept with the other settings on the system drive (`runtime/public_ip.json`), written only when it is changed, so a Pi restart does not put it back to one hour. The list itself stays in RAM |
| A "Check now" button in the tab, at most one look a minute | Added by the assistant, so the tab can be tried without waiting an hour |

Checked on the Mac with pretend services (`tests/check_public_ip.py`),
and the real services answered from the Mac with an IPv4 and an IPv6
address. Not yet seen on the Pi.

## Colours of the page (29 Nov 2026)

| Decision | Reason |
|---|---|
| The page uses two colours only: light ivory `#faf3eb` and coffee brown `#6F4E37`. Text stays blackish | Owner's choice |
| Green, amber and red stay where they signal a state: recording, online, Relay ON, warnings, errors, the router kill-switch box | Asked and confirmed by the owner. Without them a warning would look like everything else |
| Borders, inner panels and quiet chips are light tints of the brown, not a third colour | To keep to the two colours |
| The video area in Live View stays black | It is the picture's own backdrop |

The credit line "Designed and developed by Vishal Daga. All rights
reserved." (owner, 29 Nov 2026) is at the foot of the page under every
tab, in the page's own font, small, in blue, with his name in bold. It
is the one place where blue is used. A version pinned to the bottom of
the window in a script font was tried the same day and dropped by the
owner; scrolling to the end of a long tab to see the line is fine.

"Relay state is intentionally not persisted or inferred." is now part
of the Relay Controls tab, not of every tab's foot.

It changes the look only; no function is touched. The downloader on
the Mac and the Android app's own address screen keep their colours.

## Android app (23 Nov 2026)

The owner wants one tap on the phone to show the four cameras, without
opening Chrome and typing the Pi's address. The app is in `android/`.

| Decision | Reason |
|---|---|
| The app shows the same page the Pi serves and adds nothing of its own | A dead simple app; a change to the page needs no new APK |
| It opens on Live View, through `?tab=live` in the address | The page honours a tab named in the address; without it the page starts on the relays as before |
| The Pi's address is a setting in the app, `192.168.1.31:8000` by default | The owner wants to be able to change it. Accepted with it: the app is allowed plain HTTP with any address, because a rule for one address cannot follow a setting |
| Internet is the only permission | As few permissions as possible |
| It installs on Android 8 and newer | It must also run on older phones in the family |
| It tries the home address first, then the Pi's Tailscale address, then shows the address screen, where either address can be changed and is used from then on (25 Nov 2026) | The owner wants one app that works at home and away without choosing. Until 25 Nov it worked on the home Wi-Fi only |
| The Tailscale address is written in the app's source as the default (25 Nov 2026) | Owner's choice: no typing on any phone. It replaces the earlier choice to keep the address out of the repository |
| Built on the Mac with JDK 17 and the Android command-line tools, no Android Studio, no Gradle | One Java file with no libraries does not need them |
| The APK is not committed; it is built from source and copied to the phone | |
| The name shown for the Pi page and the app is `visd-HA` | The page title used to be "frontend" |
| Live View always starts with the sound off on every camera, in the app and in a browser; the speaker button on a video turns it on | Four cameras speaking at once when the app opens is not wanted. A browser usually silenced them by itself; the app did not |

## Room microphones (being designed since 28 Nov 2026)

ESP32 boards with an I2S microphone sit inside wall switch boards and
send their sound over Wi-Fi. Two are installed; the owner wants three or
four, possibly more. Nothing is built in this repository yet. A trial
firmware and a Mac test script exist outside it and proved the hardware;
they are a reference only, and the firmware and the Pi code are written
from scratch. Decided so far:

| Decision | Reason |
|---|---|
| The Pi records every module all the time and keeps the last 2 hours in RAM. Since 6 Dec 2026 the sound also goes to the USB disk (see "Sound on the USB disk" below) | The owner's design. Nothing is written to the system drive |
| The sub solution has its own RAM limit. With more modules than the limit allows, every module keeps less than 2 hours | The same RAM holds the camera clips waiting for the disk |
| Stored as Opus at 32 kbps, mono, 16 kHz (28 Nov 2026) | Measured on a recording from each module: about 12 MB an hour per module, so 2 hours of 4 modules is about 100 MB, against 922 MB raw and about 240 MB as FLAC. The owner compared raw and Opus at 16, 24, 32 and 48 kbps by ear without knowing which was which and found them all acceptable; 32 leaves a margin |
| The sound is stored as the module sends it. Loudness is applied when listening or downloading, as a setting (28 Nov 2026) | The amount can be changed at any time and a loud sound is never spoiled in the stored copy. Of three louder versions the owner preferred the one that levels the volume by itself |
| The page can play one chosen module live | The owner's design |
| Its own downloader, separate from the camera downloader, running on the Pi if the Pi can afford it | Sound only, so it should be light |
| No DHCP binding for a module. Each module calls the Pi at 192.168.1.31 and says its name (28 Nov 2026) | The main router holds 10 bindings and all are used. The Pi's binding is the one that always stays. A new module then needs nothing on the router, and no module has an open sound port on the home network |
| Sound lost during a network fault, Pi downtime or a power cut is accepted, but everything must come back by itself afterwards | Owner's call |
| Every microphone part of the page is behind a passphrase of its own, not the automation one | The page is reachable from the internet, and this is the sound of rooms |
| Voice commands are not part of this | The owner's design as described on 28 Nov 2026; the earlier trial had them as a goal |
| It runs inside the existing backend, not as a service of its own (28 Nov 2026) | One service, as the project is built. Accepted with it: every backend restart stops the sound recording for about a minute, as it does the cameras, and a microphone update costs the cameras that minute. The stored sound is kept as files in RAM, so a restart does not lose the 2 hours |

Encoding load, measured on the Pi on 28 Nov 2026: ffmpeg turned 600
seconds of test noise into Opus at 32 kbps in 10.5 seconds, using 12.6
seconds of processor time. That is about 2 % of one core for one
module, so about 8 % of one core for four. The Pi's ffmpeg has the Opus
encoder (libopus). Not measured: the memory of one ffmpeg per module.

| For live listening the page fetches the raw sound from the backend and plays it itself; not go2rtc, not a plain browser audio player (28 Nov 2026) | About half a second of delay and it sits behind the microphone passphrase. go2rtc's connection is public without a passphrase, so anyone with the address could listen. A plain audio player lags 2 to 10 seconds. Accepted with it: from outside the home it uses about 115 MB of data an hour |

| The downloader is part of the Pi page, in a Microphones tab behind the microphone passphrase (28 Nov 2026) | No separate app to start on the Mac |
| A download is one module, from a start time to an end time inside the stored 2 hours. The page first shows which times are stored and where the gaps are | One file per module |
| The file is MP3 by default, or the stored Opus file without conversion | MP3 plays on every phone and computer |
| "Level the volume" is a tick box on the download, on by default | The stored sound stays as the module sent it |
| The file name is the module's name and the start time in Asia/Kolkata | |
| Nothing is kept on the Pi beyond the 2 hours; a download is the only way to keep a recording | RAM only |

| A module sends its own hardware name, made from its MAC (like `esp32-mic-2f20`). One firmware for every module (28 Nov 2026) | No edit per module |
| The first time the Pi sees a module it is added to the list and recorded straight away, with no button to press | Simpler, and the owner installs every module himself. Accepted with it: any device on the home network that speaks the same way is taken for a module; it can use part of the RAM limit but cannot hear anything |
| The room name is typed in the page and kept on the Pi, not in the module | One firmware for all |
| Each module has a switch in the page; switched off, the Pi ignores it although it keeps calling | A module in a wall cannot be unplugged |
| The page shows each module's health: connected or not, last seen, Wi-Fi signal, firmware version, microphone level | A module can hang after a power cut and nobody sees it in a wall |
| The RAM limit is 120 MB by default, a setting in the page (28 Nov 2026) | Four modules for 2 hours need 100 to 115 MB |
| When the limit is reached the oldest minute goes first, across all modules | Every module keeps the same length of history |
| If the RAM disk runs short anyway, the microphone sound gives way before any camera clip is dropped | The disk copy comes first. Accepted with it: before dawn, when the waiting camera clips are largest, a disk batch may start a little earlier than before |

| The modules call port 3334 on the Pi, and only ever send; the Pi sends nothing back (28 Nov 2026) | One port, one direction. The port is not published through Tailscale Funnel, so it exists on the home network only |
| The module sends its own health with the sound (signal, uptime, microphone level, firmware) | The Pi needs no second connection to a module and no module address |
| Sound a module could not send is stored as silence of the same length, up to 30 seconds; a longer hole ends the file | The time inside a file stays right, and a hole is always seen as a hole |
| The Microphones settings have one main switch; off closes the port (28 Nov 2026) | Added by the assistant, not asked for by the owner: a way to stop the whole part from the page if it ever misbehaves beside the cameras |
| If the microphone part cannot start, the backend starts without it | The cameras must never wait for a microphone |

The cost of making an MP3 on the Pi is an estimate (a minute or two of
one core for the full 2 hours), not measured.

Build order, agreed 28 Nov 2026: (1) the Pi side that receives, stores
and cleans up, checked with a stand-in module; (2) the new firmware;
(3) the Microphones tab; (4) live listening; (5) the download;
(6) the second module, freeing the two router bindings the trial
modules hold. Step 1 is written and checked on the Mac
(`tests/check_mics.py`); it is not on the Pi yet. The firmware of
step 2 is written too (`firmware/mic_module`): it compiles, and the
frames it packs are read correctly by the Pi's code, but it has not
run on a module yet. Module 2 moves to the new firmware first;
module 1 keeps the trial firmware until live listening works in the
page.

What happened on 28 Nov 2026, in the evening: the owner flashed
module 1 first, before the Pi was updated. It came up as
`esp32-mic-9dd0`, reached the Pi as soon as the Pi was updated, and the
Pi stored its sound (one file a minute, no sound lost). So the firmware
and step 1 are proven on a real module. Measured then: the ffmpeg of
one module uses about 50 MB of memory on the Pi; a quiet room needs
about 8 MB an hour, less than the 12 MB measured on speech. The
Microphones tab, live listening and the download (steps 3 to 5) were
then written in one go and tried in a browser on the Mac against
stand-in modules; on the Pi and by ear they are still to be tried by
the owner. Module 2 is on the trial firmware until he has.

Later that evening the owner tried it on the Pi: the tab, live
listening and a download all work, and he is satisfied. He then flashed
module 2 (`esp32-mic-2f20`); it passed its trial, reached the Pi and
shows two microphones. Both modules now run `mic-module-1`. He calls
this the end of the first phase. The same evening he removed the two
router bindings of the modules (step 6, so the build order is
complete), and tried live listening from outside the home through the
internet address: it works. Module 2's Wi-Fi is weak (about -77 dBm)
but it has lost no sound; the owner is content with it as it is.

| Decision | Reason |
|---|---|
| The tab is labelled "Over" in the page, not "Microphones" (owner, 28 Nov 2026) | A name that says nothing, so that others who see the page do not learn that the home has this. The owner made the change himself in `frontend/src/App.jsx`. Do not rename it back. The code, the docs and the addresses keep the word microphone |

| Decision | Reason |
|---|---|
| The firmware lives in this repository, in `firmware/mic_module`, and a new module is flashed from a clone of it (28 Nov 2026) | Owner's requirement: one place for everything |
| The Wi-Fi name, Wi-Fi password and update password are in `secrets.h` beside the sketch, ignored by git; a template is committed | No password in git or in chat |
| The Wi-Fi, update-over-Wi-Fi and trial (rollback) code is taken over unchanged from the trial firmware; the log on port 23 stays | It is the only part proven by the rollback tests, and a module in a wall cannot be reached by hand |
| A module never waits for the Wi-Fi when sending: sound that cannot go out within about a quarter of a second is dropped and counted | A stalled connection must not freeze the module or block an update. The Pi stores silence of the same length |
| The trial still passes on 60 seconds of Wi-Fi alone, not on reaching the Pi | A firmware that cannot reach the Pi can still be replaced over Wi-Fi; one that is rolled back because the Pi was off would be wrong |

### Sound lost over Wi-Fi, and firmware `mic-module-2` (6 Dec 2026)

Measured on 6 Dec 2026: the two modules with a weak Wi-Fi signal were
losing 18 % and 70 % of their sound, because sending one small packet
per 16 ms overloads a weak link (figures in
`docs/hardware-and-network.md`). The note of 28 Nov that module 2 "has
lost no sound" did not hold over the following days.

| Decision | Reason |
|---|---|
| Firmware `mic-module-2` collects eleven blocks (0.18 s) and sends them together as full-size packets, about 23 a second instead of 62, and lets sound wait up to 2 seconds instead of a quarter of a second before a block is given up (6 Dec 2026) | The first, small step: only the sending part of the firmware changes. The sound itself, the way it is packed for the Pi, and the Wi-Fi, update and trial code are untouched, and the Pi needs no change. Accepted with it: live listening is up to 0.2 seconds later, and up to 2 seconds on a bad link |
| It goes on module 2 first, by an update over Wi-Fi, and is judged by that module's own count of lost sound | The worst module shows soonest whether it helps, and the trial brings the old firmware back if the new one cannot join the Wi-Fi |
| If that is not enough, the next step is to send the sound compressed | Fewer bytes on the air. It changes how the sound is packed, so firmware, Pi and stand-in change together, and the owner judges the sound by ear first |

`mic-module-2` compiles (esp32 package 2.0.6: program 59 % of the
space, 115 KB of fixed memory of which 65 KB is the 2-second queue).

The owner put it on module 2 over Wi-Fi the same afternoon. It passed
its trial. After three minutes at -73 dBm it had lost no sound (before:
about 70 %), it answered a ping in 24 ms on average while sending
(before: 450 to 500 ms), and 149 KB of memory were free. The owner
listened live: no break and no disturbance. Module 1, still on
`mic-module-1`, stopped losing sound at the same time and answered in
8 ms: module 2 had been keeping the shared Wi-Fi channel busy. Modules
1 and 3 got `mic-module-2` the same day.

That it was "enough" was said too soon, after three minutes. Module 2
ran about 18.5 hours clean and from about 10:02 on 7 Dec lost 60 to
90 % again (figures in `docs/hardware-and-network.md`). A pause did
not help: the link carries less than the sound at its full size, and a
longer queue cannot change that.

### Sound sizes, picked by the module or set in the page (7 Dec 2026)

| Decision | Reason |
|---|---|
| A module can send its sound in three sizes: full (as before), small (a quarter) and smallest (an eighth, like a telephone call). Firmware `mic-module-3` | A link too weak for the full size must get less to carry. The owner agreed without a listening test, because the size can be changed at any time |
| By default the module picks the size itself. When its waiting queue stays half full for a second it goes one size smaller, and again if needed. After 5 calm minutes it tries one size larger; a try that fails doubles the wait before the next, up to an hour | The owner's requirement: it must tune itself until the loss is gone or nothing is left to tune |
| Each module has a choice in the "Over" tab: Automatic, Full, Small, Smallest. The tab also shows the size in use | The owner's requirement: when he cannot hear well enough he sets it by hand |
| **The Pi now sends one thing to a module: that choice.** It goes over the connection the module itself opened. This changes the decision of 28 Nov that the Pi sends nothing back (owner, 7 Dec 2026) | Without it the page could not override the module. Still one port, the module still calls the Pi, and no module has or needs an address |
| The queue in the module is 96 KB: about 3 seconds at full, 11 at small, 20 at smallest | A slow stretch then costs delay and no sound. Accepted with it: live listening can be that much late on a bad link |
| The small sizes are coded 4 times louder by the module and made 4 times quieter again by the Pi. What is stored has the same loudness at every size | The sound of these microphones is very quiet and the coder is coarse at the bottom. The rule that loudness is not changed before storing still holds for what is stored |
| The Pi turns every size back into plain sound as it arrives, so storing, live listening, the disk copy and downloads are as before | One place changes, nothing behind it |
| Modules on older firmware keep working at the full size; the page says they cannot send smaller | Nothing has to be flashed at once |
| The Pi decodes with the `audioop-lts` package, with plain Python as a fallback | The standard library lost these helpers with Python 3.13. Decoding in plain Python would cost several percent of a core per module |

Checked on the Mac (`tests/check_mics.py`, 213 checks): the firmware's
coder gives bit for bit what the Pi expects; its filter for smallest
passes voice tones and removes what 8000 samples a second cannot hold;
the picking steps down, tries up, backs off and obeys a fixed size as
described; the Pi stores every size at the same loudness and tells a
module its size at once; an older module is left alone. The choice was
tried in a browser against a stand-in module. `mic-module-3` compiles
(program 59 % of the space). Not yet run on a real module: how the
sizes sound by ear, and whether small or smallest ends module 2's
loss.

If even smallest does not get through a link, only a better link
helps: a board with an outside antenna, or a nearer access point.

### Restarting a module (7 Dec 2026)

After `mic-module-3` was flashed, module 2 was clean at the full size
at once, as after the reflash the day before, while switching the main
microphone switch off and on had not helped. A reflash restarts the
module and it joins the Wi-Fi afresh; the main switch does not. So the
bad state sits in the Wi-Fi connection between the module and its
access point: after some disturbance it drops into a slow state and
does not leave it by itself, at the same signal. What exactly gets
stuck is not known.

| Decision | Reason |
|---|---|
| A module starts itself again when it picks its own size, is at smallest, and still falls behind for 2 minutes. Firmware `mic-module-4` | Owner's requirement: only after the smallest size has not fixed it. A restart is what cured the stuck connection twice |
| A restart that does not help doubles the wait before the next: 4, 8, 16, 32 minutes, then once an hour. Ten calm minutes forget the earlier ones | A link that is simply too weak must not restart the module without end |
| Never by itself when the size is fixed in the page, and never while a new firmware is on trial | A fixed size is the owner's own choice, and a start during the trial would count against the new firmware |
| Each module has a Restart button in the "Over" tab, which asks first | Owner's requirement, to do the same by hand |
| The Pi therefore sends a module a second thing, the restart, again over the connection the module opened | As for the sound size: the module still calls the Pi and has no address |
| A restart costs the sound of about 5 to 10 seconds (an estimate until measured), and whatever waited in the module's queue | The module starts, joins the Wi-Fi and calls the Pi again |

### Sending power (8 Dec 2026)

A fourth module, `esp32-mic-f368`, sits inside a router, at -13 to
-22 dBm. It hears the room well, with a steady buzz. The owner will not
open the router again to solder a filter on the microphone's power.

| Decision | Reason |
|---|---|
| A module can send at low power (8.5 dBm instead of 19.5). Firmware `mic-module-5` | The strong bursts of the module's own radio, a few centimetres from the microphone, are the likely source of the buzz, and lower power is the one cure that needs no soldering. Whether it removes the buzz is not known until it is heard |
| Each module has a "Sending power" choice in the tab: Automatic, Full, Low. The tab shows the power in use | Owner's choice of the page over a value fixed in the code: one firmware stays good for every module, and he can switch while listening |
| On Automatic a module sends low from -40 dBm up and full again below -55 dBm. Only the module in the router is that near | The modules at -70 dBm need all their power |
| Told Low, a module obeys only from -55 dBm up and goes back to full below -60 dBm. After a restart it always begins at full, and never changes during a firmware trial | A module must not be able to shut itself out |
| The choice travels in the message that already carries the sound size | The Pi still sends a module two things only: its settings and the restart |
| The signal is looked at every 5 seconds, with the status line | The radio measures it anyway; it costs nothing |

The count of restarts in a row is kept in the one piece of the
module's memory that survives a restart, not in its flash. Checked on
the Mac with made-up queues (`tests/check_mics.py`, 226 checks) and the
button was tried in a browser against a stand-in module. `mic-module-4`
compiles. Not yet run on a real module.

## Next round of changes (agreed 6 Dec 2026)

The owner's list of 6 Dec 2026. All of it is built (see below the
table), except the download that skips pictures, which the owner put
aside.

| Decision | Reason |
|---|---|
| A part inside the Microphones tab (labelled "Over") shows who has the page open, on which tab, and what they pressed, with a history | The owner wants to know what family members do on the page. No login is added for it |
| Each device is shown with what the Pi can know by itself (address, browser, a name from the router if it can be had). The owner can give a device a name when he wants; an unnamed device is still listed | Owner's choice |
| That history lives in RAM only, 3 to 4 days or what fits safely; lost at a Pi restart | Owner's choice |
| The microphone sound is also copied to the USB disk, in the same batch as the camera clips, "Run a batch now" included. The disk is never woken for sound alone | The owner wants a longer history than RAM can hold. It replaces the rule that the sound is never written to the USB disk |
| The sound on the disk is kept for the same days as the video | Owner's choice |
| Sound on the disk is readable by anyone who takes the disk; accepted | Told to the owner, his call |
| The Recordings tab shows a calendar per camera of the days the disk copy holds, from the list the last batch read (up to 30 minutes old), without waking the disk | So he sees what can be downloaded before choosing a time |
| The disk copy has no download limit any more and downloads may run side by side, with no cap. The cloud copy keeps its limit | Owner's choice. It replaces "6 hours in 15 minutes, one at a time" for the disk copy |
| A download longer than 1 hour asks for the admin password | Against misuse by others in the house |
| One admin password for the page: the Automations tab, every relay button, and every button that changes something (stop and start recording, removing a camera or a Backblaze account, and what comes later). Each such click asks for it, unless "admin mode" was switched on once with the password at the top of the page | Anyone in the house, a child included, can press the relay buttons today. It replaces "no login on the rest of the page" for actions; looking stays open |
| Two passwords only: the admin one, and the one of the "Over" tab, which stays separate | Owner's design |
| Both passwords can be changed in the page, by giving the present one and the new one | Owner's request. It replaces "there is no change passphrase on the page" |
| A download that skips pictures to make a small file is put aside | The owner will come back to it later |
| Admin mode is never remembered on the device: it is forgotten when the browser or the app is closed (owner, 6 Dec 2026) | Anyone holding his phone must not have admin power. It is kept in the page's memory only, so loading the page again forgets it too |
| The camera addresses in the CCTV settings and the Backblaze keys for the Mac downloader stay readable without the admin password (owner, 6 Dec 2026) | Asked and declined by the owner. Looking stays open |
| The disk is not wiped to make sound and video cover the same days (6 Dec 2026) | The owner's idea, dropped after it was explained: the disk deletes by whole day, oldest first, so a day's sound goes only together with that day's video, and in about 18 days both cover the same days by themselves |
| The owner's present Automations passphrase is the admin password; its file is renamed by the backend | Nothing new to set |
| A request made on the Pi itself passes without the admin password | The automation scripts switch relays by calling the Pi's own address. Added by the assistant, agreed by the owner the same day. A visitor through Tailscale also arrives from the Pi's own address and is told apart by a header Tailscale adds to every request (read in Tailscale's source on 6 Dec 2026). The other way would be a secret the scripts send, which needs the scripts on the Pi restored from their templates |
| "Check now" in the Public IP tab, the test of a Backblaze account and live view's resync ask for the admin password too | "Every button that changes something". Added by the assistant under the owner's rule |
| The password form offers "switch admin mode on" as a tick box | Added by the assistant, so one typing can serve the following clicks |

| The owner agreed on 6 Dec 2026 to the additions above marked "added by the assistant": requests from the Pi itself, the three extra buttons, the tick box; and to the Automations tab being shown only in admin mode | Confirmed by the owner after the admin password was built |
| The cloud copy's downloads also run side by side; only its count of minutes stays | "The cloud copy keeps its limit", as agreed. One download at a time is gone for both copies |
| A full day (24 hours) is the longest stretch in one file from the disk copy | Agreed with the owner: "any length up to a full day in one file" |
| The length over which the password is asked is a setting in the CCTV tab, 60 minutes by default | The owner's figure; a setting so that it is not fixed in the code |
| The list of days for the calendar is kept in RAM beside the waiting clips, not only in the backend's memory | So an update of the backend does not empty the calendar until the next batch. Added by the assistant |

### Hours from the calendar, 6 Dec 2026

After seeing the calendar on the Pi the owner asked for two things:
a click on a marked day shows that day's hours, and the "Show what
is stored" button goes. He accepts that every such click wakes the
disk. Built in the page only; the Pi's side is unchanged.

| Choice of the assistant, his to overrule | Why |
|---|---|
| The button stays for the cloud copy | There is no calendar for the cloud, so nothing else would show its hours |
| The button also stays for the disk copy while the list of days is empty (after a Pi restart, until the first batch) | Otherwise the hours could not be shown at all in that half hour |
| Opening the tab does not show today's hours by itself | That would wake the disk at every visit |
| A day typed in the Day field is looked at only if the list holds it | So the disk is not woken for a day it does not have |
| With hours on show, choosing another camera shows that camera's hours | Otherwise the hours vanish and the day must be clicked again |

Tried in a browser against the stand-in. Not seen on the Pi yet.

### Downloads and calendar, built 6 Dec 2026

Written and checked on the Mac (`tests/check_recordings.py`): the disk
copy has no limit and takes a full day in one file; the cloud copy
keeps its limit; three downloads ran side by side; a two-hour download
is refused without a ticket, a ticket needs the admin password, opens
only its own stretch and is good once; the days list is noted by a
batch, survives a backend restart and a damaged list counts as empty.
The tab was tried in a browser against a stand-in: the calendar, the
lengths up to 24 hours, and a two-hour download asking for the
password.

Not seen on the Pi yet. To be tried there by the owner: the calendar
after the first batch; a long download from the disk copy with the
password; two downloads at once, with an eye on the banner's readings;
a download of many hours (a file of 20 GB and more has never been
made; the largest tried is 4.5 GB).

Noticed in the browser trial: a download given up half way stayed
"being sent" in the tab until the stand-in was stopped. The request
went through the Mac's development server, which may hold the
connection open; whether the Pi itself shows the same is not known. It
no longer blocks anything, since downloads do not wait for each other.

### Sound on the USB disk, built 6 Dec 2026

How it works: the sound is recorded to RAM as before. Every batch the
cameras' disk copy runs ("Run a batch now" and the batch of a planned
shutdown included) also copies the finished minutes that are not on
the disk yet to `mics/<module>/YYYY/MM/DD/HH/`, with the same file
names. A batch is never started for the sound, so with no camera clip
waiting the disk sleeps on. The copy in RAM stays and is deleted by
the rules of RAM. When the disk runs short, the oldest day is deleted
for video and sound together. In the "Over" tab a download can be
taken "From the USB disk": a day from the list the last batch noted,
a start and an end time; "Show what the disk holds that day" lists
the stretches of sound. Only those two wake the disk.

Choices made by the assistant while building, told to the owner the
same day and still his to overrule:

| Choice | Reason |
|---|---|
| A minute that has not reached the disk yet is not deleted from RAM for its age. The RAM limit and giving way to the camera clips still delete it | Without it, a keep time close to the batch interval (30 minutes) loses the minutes that were too young at one batch and too old before the next. RAM use stays under the same limit as before |
| A switch in the tab's settings, "Also keep the sound on the USB disk", on by default | So it can be stopped without touching the cameras' disk copy |
| A download from the disk is chosen by day, start and end; one download holds a day at most | The page takes the whole file into the browser before saving it. A day is about 290 MB per module as Opus |
| A download from the disk also takes the newest minutes that are still only in RAM | So a stretch that ends "now" is whole |
| Looking at a day shows its stretches from the files' names and times, exact to about a second, without reading the sound | Reading every file of a day would take the disk much longer |
| The sound on the disk of a module taken off the list stays until its days are deleted. It can be downloaded only while the module is on the list | Deleting on the disk by the module list would wipe everything the day the list is damaged or emptied |
| A day that holds sound but no video counts as a day when space is freed | Otherwise it would never be deleted |
| The cameras' open status, calendar and activity log say nothing about the sound | The tab is called "Over" so that others do not learn what it is |

Written and checked on the Mac (`tests/check_mics.py`, with a folder
standing in for the disk and the real batch code): no batch for the
sound alone; a batch for a camera clip takes the sound along and parks
the disk; nothing is copied twice, also after a backend restart; a
failing sound copy does not fail the cameras' batch; the oldest day
goes for video and sound together; a download from the disk in Opus
and MP3, cut to the second; the passphrase on both new addresses. The
tab was tried in a browser against a stand-in.

Not seen on the Pi yet. To be tried there by the owner: after an
update and one batch, "On the USB disk" on a module's card shows
today; a download "From the USB disk" of a time older than RAM holds,
by ear; that the disk is heard to rest again a few minutes after it.
Not measured: how long a batch takes with the sound (about 30 small
files per module more), and how long the Pi needs to make a day of
MP3.

### Who uses the page, built 6 Dec 2026

How it works: a small piece in front of the backend notes every call
to the Pi's addresses. The page adds to each of its calls a name it
made up for its browser the first time, the tab that is open, and
whether it is on screen. From these the Pi keeps a list of devices and
a history: opened the page, went to a tab, pressed a button (done or
refused), left. The owner sees it inside the "Over" tab, under "Who
uses the page", and can give a device a name there.

Choices made by the assistant while building, told to the owner the
same day and still his to overrule:

| Choice | Reason |
|---|---|
| The page keeps a made-up name for its browser in that browser (localStorage) | Without it a phone is a new device every time its address changes: at home against outside, or a new address from the router. It is no password and opens nothing; admin mode is still never kept on a device |
| The Pi notes the calls itself, in front of the backend; the page only adds the three headers | A visitor cannot go round it, and a page that sends nothing is still listed by address and browser |
| No new address for "I am here". The banner's call every 3 seconds is the sign; silent for 150 seconds means left | Nothing new is open to anyone. A page in the background calls rarely and is shown as "in the background", not as left |
| A device is one browser. The app and Chrome on the same phone are two devices; at home they share a name through the phone's hardware address | That is what the Pi can know |
| "What they pressed" is every call that changes something, with done, refused or failed; also a wrong admin password, a wrong passphrase on the Over tab, listening live, and downloads | A button that changes nothing on the Pi (ticking a camera in Live View) is not seen |
| The Pi's own scripts and programs like the Mac downloader are listed too, apart from the page | So a relay switched by a script is not a riddle |
| The owner's own visits are listed like everybody's | No way to tell him apart without a login |
| The names given to devices are kept in `runtime/visitor_names.json`; the history is in RAM only, 4 days and 5000 lines at most | The owner asked for RAM only for the history; typing the names again after every Pi restart would be a nuisance |
| No name from the router | Asked the ZTE on 6 Dec 2026 from the Mac: for an address it answers with the address itself. Its list of device names is only on its admin page, behind its login. The hardware address is shown instead, read from the Pi's own table |

Written and checked on the Mac (`tests/check_visitors.py`, with a
pretend clock), and the tab was tried in a browser against a stand-in:
the tabs opened, a device named, the history, the phone layout.

Not seen on the Pi yet. To be tried there by the owner: that his
phone on Wi-Fi shows "at home" with a hardware address; that the same
phone on mobile data is the same device, marked "from outside", with
the address the visitor really has (this rests on Tailscale passing
the visitor's address on, which was not seen here); that the Android
app is listed; that an automation script appears as the Pi itself.

### Admin password, built 6 Dec 2026

Written and checked on the Mac (`tests/check_admin_password.py`: all 24
addresses that change something refuse without the password, the
microphone addresses keep their own, both passwords can be changed),
and the page was tried in a browser against a stand-in: set on the
first visit, a relay button asking, a wrong password, admin mode on
and off, the Automations tab, changing the password, the phone layout.

Not seen on the Pi yet. To be tried there by the owner: that his
Automations passphrase is accepted as the admin password; that a relay
button asks from outside the home, on mobile data (this proves that
Tailscale's requests are not taken for the Pi's own); that an
automation script still switches its relay; the Android app.

## Voice-controlled wall switches (being explored since 8 Dec 2026)

The owner wants to switch the lights and fans of a wall switch board by
voice ("switch on light one", "switch off the fan") and by hand as
before. He wants to build a business around home automation and tries
it in his own home first. Nothing is built. This reopens "Voice
commands are not part of this" under Room microphones, by the owner
himself. Decided so far:

| Decision | Reason |
|---|---|
| The wall switches stay and must keep working. Whichever came last, a flip of the switch or a voice command, wins (8 Dec 2026) | Owner's requirement |
| So a wall switch no longer carries the load. Its wire goes to the module, which reads the switch and switches the load itself | The way the commercial modules behind a wall switch work. Told to the owner, who took it as the aim |
| **A wall switch stays true to its position** (owner, 9 Dec 2026): moving it to on switches the lamp on, moving it to off switches the lamp off. Moving it to on never switches a lamp off, and moving it to off never switches a lamp on. A voice command sets the lamp whatever the switch's position | Owner's rule. It replaces the assistant's first proposal, in which any flip reversed the lamp, as with a staircase light; the owner rejected that. Accepted with it: after a voice command the switch and the lamp can disagree, and then the first flip changes nothing to see. A lamp switched off by voice with its switch on is switched on by hand by moving the switch to off and to on again |
| When the power comes back after a cut, the lamp follows the wall switch's position: switch on means lamp on (owner, 22 Dec 2026) | Owner's choice, as an ordinary lamp would. What a voice command had set before the cut is forgotten |
| A second kind of board is to be tried later: the old switch board replaced by push buttons, each with a light that shows the lamp's state, so the button and the lamp can never disagree (owner, 9 Dec 2026) | Owner's idea. On hold until the module for the existing switch boards works |
| No ordinary 5 V click relays (8 Dec 2026) | Owner: they click, they are large, and he does not trust their life. He accepts a limit on the load if the limit is known |
| The first part to try in their place is a triac driven through an opto-coupler | Silent and small. Told to the owner with it: about 1 W of heat per amp, it usually fails stuck on, and very small LED lamps may glow or flicker; a pair of MOSFETs is the cure to try if they do |
| The first step is one channel on a desk with a lamp, not in a wall (8 Dec 2026) | Agreed with the owner. He is a software engineer, not an electronics person, and this is mains voltage |
| The one-channel desk trial worked on the mains on 24 Dec 2026, with a 15 W LED bulb: dark when off, steady when on (`docs/switch-trial-circuit.md`) | Tried by the owner. He chose not to try a smaller lamp |
| Next is "the appliance" (owner, 24 Dec 2026): one board, the 9 x 15 cm one, carrying the ESP32, the microphone, the 5 V supply and four switched outputs, in a 3D-printed enclosure made after the board | Owner's design. It controls four devices at most |
| Two of the four outputs are for heavier loads: the larger triac (BTA16) with heatsink and the spike damper. Two are for lamps: the small triac (BT134), no damper. First use: the two fans, the LED tube light and the LED bulb of his room | Owner's design. Told to him with it: a damper lets a few milliamps pass when off, so a small LED lamp on a heavy output may glow |
| The appliance joins the Wi-Fi and takes firmware updates over Wi-Fi | Owner's requirement. To be taken over unchanged from the microphone firmware |
| The appliance reads the four wall switches, by the owner's switch rule (24 Dec 2026) | As planned from the start |
| The appliance is meant as a plug-and-play product that fits any switch board, sitting beside it, not a one-off for the owner's room (owner, 24 Dec 2026). It may state conditions for the switch board, such as a neutral wire. Per device three wires come from the switch board: the two of its wall switch, and the wire to the load; the loads' neutral does not pass through the appliance. The 5 V supply (PM01), the fuse and the varistor are inside the appliance, on its board; the installer connects live, neutral, four load wires and the switch wires, and fits nothing in the switch board. No separate 5 V input: a switch board without a neutral cannot use the appliance | Owner's design and his answer to the assistant's proposal of an optional 5 V input, which he turned down. The wall switch is taken off the mains and carries only the ESP32's 3.3 V |
| The ESP32 of the desk trial and a microphone board the owner has are reused in the appliance | Owner has them |
| Voice commands begin with a spoken phrase; the owner's first wish is "Hey visd" (24 Dec 2026), and he is open to a better way | Told to him: the ESP32 in use is too weak to recognise it by itself, the assistant proposes that the Pi listens, and a phrase that short may need lengthening. Not decided |
| The appliance board is built and switches a lamp from its wall switch on its own 5 V supply (25 Dec 2026, `docs/appliance-board.md`) | Built by the owner, one part at a time |
| The Pi does the listening (owner agreed, 25 Dec 2026): the appliance sends its microphone's sound to the Pi like a room microphone module, the Pi recognises the wake phrase and the command, and tells the appliance which output to set | The ESP32 in use is too weak to recognise speech by itself. The recognising is to be tried on the Mac first, with real recordings from the appliance's microphone |
| The Pi may send a module a third message: set an output (owner agreed, 25 Dec 2026). Until then it sent two things only, the settings and the restart | Needed for the line above. Built 25 Dec 2026 |
| The appliance has its own firmware, `firmware/appliance`, though most of it is the microphone firmware (owner, 25 Dec 2026). It was built in one go without first proving the Wi-Fi and microphone part on the appliance's board | Owner's choice: the microphone firmware is proven and the board is wired the same |
| The recogniser is Vosk with its small Indian-English model, running on the Pi; it is told only the wake phrase and the commands (25 Dec 2026) | Free, offline, has a build for the Pi. Tried on the Mac with computer voices only: "okay home" 18 of 18 commands and no false wake; "hello home" 17 of 18 with one false wake; "hey computer" 17 of 18; "hey vision" 12 of 18 |
| The wake phrase starts as "okay home" and is a setting in the tab; "Hey visd" cannot be used | "visd" is not a word the recogniser knows, so it scored 0 of 18. The owner had said he was open to a better way |
| A command is "switch on / turn on / switch off / turn off" and the output's spoken name; the names start as "light one", "light two", "fan one", "fan two" and are set per output in the tab | Assistant's choice inside the one-go build; the owner can change the names, not yet the verbs |
| The outputs can also be switched from the "Over" tab, behind its passphrase | The tab is where a module's controls are; it gives a way to try an output without speaking |
| After a restart that is no power cut the outputs stay as they were; after a power cut they follow the switches | The owner's rule of 22 Dec covers the power cut; keeping the state over a firmware update is the assistant's choice, so an update does not switch a room dark |
| The appliance's sound is recorded like any room microphone module's | It is a module to the Pi; nothing was added to leave it out |

| The enclosure is a base screwed to the wall and a flat cover screwed on, one wire opening on the right, the board on four corner blocks, holes in the cover over the microphone (owner, 25 Dec 2026, `docs/appliance-enclosure.md`). The owner's other tool draws the STL from the instruction there | Owner's design; the assistant set the sizes from his measurements and the printer's bed |

| The enclosure is printed and the appliance is installed on the wall and works (owner, late Dec 2026) | Told by the owner |
| Commands are to be spoken freely, "any way you want", with the wake phrase first (owner, 25 Dec 2026). The fixed sentences are too rigid | Owner's requirement after using it |
| First with a free cloud service; the home's internet is always there | Owner's choice. He asked for the free services to be researched from their own pages, not from memory |
| Hard requirement for later: a cheap way to run the AI model in the house, on cheap hardware | Owner. The assistant's estimate, not measured: the Pi 4 is too weak for it beside the cameras |
| The wake phrase stays with Vosk on the Pi; only the few seconds after it would go to a cloud service | Assistant's proposal: otherwise the room's sound leaves the house all day and no free limit holds |

### Free cloud services looked at (25 Dec 2026, from the providers' own pages)

The job: a few seconds of speech in (English, Hindi or mixed), one of
a list of commands out. About 100 commands a day at most.

- **Google, Gemini Decision 2 (Decisions API)**: one call, sound plus
  a list of 2 to 255 options in, the picked option with a confidence
  out. Free: 200 requests a minute, 10,000 a day. Preview. Its page
  does not name the spoken languages. On the free tier Google may use
  what is sent to improve its products and people may review it.
  India is served; no card is asked, some projects need a phone check.
  The assistant's pick for a trial.
- **Google, Gemini Transcribe 1**: sound to text; Hindi and mixed
  speech are listed. Free: 30 a minute, 300 a day. A second step must
  pick the command.
- **Google, Gemini Flash models**: take sound and an instruction;
  free, but the daily limits are shown only inside AI Studio.
- **Groq**: Whisper (sound to text), then a chat model picks: two
  calls. The free plan's limits could not be read from Groq's page;
  the table that shows is 10 a minute and 100 a day, and every clip
  counts as 10 seconds at least. Does not keep what is sent by
  default.
- **Cloudflare Workers AI**: Whisper, then a small chat model: two
  calls. Free: 10,000 "neurons" a day, about 640 commands.
- **OpenRouter**: one free model takes sound (NVIDIA Nemotron omni);
  50 requests a day, 1,000 after buying 10 dollars of credit once.
- **Azure Speech**: sound to text with Hindi, 5 hours a month free; a
  second step must pick the command. Google Cloud Speech: 60 minutes
  a month.
- Not free: Mistral (no free API any more), Sarvam (100 rupees of
  credit once, then 0.49 rupees a minute; made for mixed Hindi and
  English), Bhashini (trials only). GitHub Models was shut on
  30 Jul 2026. Wit.ai's pages could not be read.

### Gemini Decision 2 tried from the Mac (25 Dec 2026)

The owner chose it for a trial and made a free key (kept in
`runtime/gemini_api_key.txt` on the Mac, git ignores it).
`tests/try_cloud_voice.py` sends sound files with nine options (each
output on and off, and "other") and ignores a pick under 0.7 sure.
With the Mac's computer voices, freely phrased:

- Hindi 8 of 8, mixed Hindi and English 6 of 6, sentences that are no
  command 6 of 6 answered "other".
- English 5 of 8 with the Indian-English voice; the misses all hold
  the word "two", which that voice says unclearly (1 of 6 on "two"
  sentences, the two other English voices 5 of 6). "The second fan"
  is understood in every voice. One miss was a confident wrong pick
  (light one for light two).
- A call takes 0.5 to 1.4 seconds on a kept-open connection, usually
  0.7 to 1.0, measured from the home's internet. Not the 0.12 to 0.17
  Google's launch post names.
- Fuller option descriptions (the other ways to say a thing, Hindi
  words in Latin letters) raised mixed speech from 5 to 6 of 6.

Not tried yet: the owner's own voice through the appliance's
microphone, which is the test that counts.

### Freely spoken commands, built 25 Dec 2026

The owner stopped the trials and asked for it to be built and tried
live on the Pi. Not on the Pi yet, and not tried in a real room.

How it works:

- Vosk on the Pi hears the wake phrase, as before. From then the Pi
  follows the loudness of the module's sound: the request starts when
  it gets louder than the room and ends after 0.7 seconds of quiet
  (8 seconds at most; nobody speaking within 8 seconds ends the
  waiting).
- That stretch, with the wake phrase in front when it was said in one
  breath, is made louder and sent to Gemini Decision 2 as one small
  sound file. Nothing else leaves the house: no sound without the
  wake phrase, none of the plain microphone modules, nothing while no
  key is set or the switch in the tab is off.
- The service is asked two things about the sound: which output (each
  one, "all lights", "all fans", "everything", or "other") and what to
  do (on, off, or "other"). The Pi acts only when both answers are at
  least 0.6 sure.
- One of the fixed sentences is still understood by the Pi itself and
  is not sent.
- The key is typed in the "Over" tab, tried once with the service,
  and kept in `runtime/voice_cloud_key.json` (readable by the service
  user only). It is never shown again.

| Decision | Why |
|---|---|
| Build it now and try it live on the Pi (owner) | He did not want more trials on the Mac |
| The fixed sentences stay and are done by the Pi | They work without internet and take 1 second. Assistant's choice |
| Two questions (which, what) instead of one option per command | One question could not do "all fans"; one question per output switched the neighbour too. Assistant's choice, from the trials below |
| "All lights", "all fans" and "everything" are understood; a kind is a word two or more names share | Came for free with the two questions. Assistant's choice |
| Sure enough at 0.6 | 68 of 72 at 0.6 against 66 at 0.7, no more wrong ones. Assistant's choice |
| Quiet for 0.7 seconds ends a request | A guess from the Mac trial; may need changing after the live test |
| At most 20 requests a minute, and 6 seconds to wait for an answer | A fault must not use up the free limit or hang. Assistant's choice |
| On by default, but nothing is sent until a key is saved | So a new drive sends nothing by itself |
| The requests may be used by Google to improve its service (free tier) | Comes with the free tier the owner chose; said in the tab |

The hard requirement from above stands: later the requests are to be
understood in the house, on cheap hardware. The cloud is the first
step only.

Trials on the Mac before building, computer voices only:

- Two questions, 72 sound files (English in three voices, Hindi,
  mixed, groups, with and without the wake phrase in front, 15 that
  are no command): 68 right at 0.6. No-command 15 of 15, groups 12 of
  12. The misses are "light two" taken for light one and the unclear
  "two" of one voice. Usual answer 0.75 s, slowest 1.2 s, about 600
  tokens a request (the free limit is 50,000 a minute).
- The whole path (real Vosk, the Pi's code, the real service), sound
  fed at its real speed: 10 of 10, and 10 of 10 again with a quiet
  microphone and noise. An output switched 1.7 to 2.4 seconds after
  the last word; a fixed sentence takes 1.0 second.

What may need changing after the live test: the loudness limits that
find the start and end of a request (`voice_clip.py`), and the
outputs' names: names that differ in more than "one" and "two" are
understood better.

### A tab of its own, without a password (26 Dec 2026)

| Decision | Why |
|---|---|
| The appliance gets its own tab, "Smart Switches": outputs, wall switches, spoken names, voice settings, heard commands | Owner: the "Over" tab is for the room sound, not for switching |
| That tab has no password at all, neither the "Over" passphrase nor the admin one, for its buttons too | Owner: "anyone, even if he is not admin, can operate it". Accepted with it, said by the assistant once: anyone who has the page's internet address can switch the outputs, change the wake phrase and the names, and replace or remove the Gemini key |
| The tab gives no hint of the microphone's other use: no microphone icon, no live listening, no download, no word of recording | Owner |
| The "Over" tab stays as it is, the appliance and its outputs included | Owner |
| The tab's name "Smart Switches", its bulb icon, its place after Relay Controls, the address `/api/appliance` | Assistant's choices |
| What `/api/appliance` answers is put together field by field, and a module without outputs counts as unknown there | Assistant: so that nothing else about a module can leak through the open addresses |
| The Gemini key is never shown in that tab either, only "Key is set" | Agreed with the owner |

Open, not decided: fan speed; the enclosure's material; whether the
appliance's sound should be left out of the recording.

Tried by the owner on 25 Dec 2026: voice commands switch all four
outputs on the mains, also spoken from the far side of the room; the
four wall switches work. A 15 W LED bulb on a heavy output glows dimly
when off, as expected from the damper (`docs/appliance-board.md`).

Not known yet: how much of the Pi's processor and memory the
recogniser takes beside the cameras, and whether the outputs hold
through a restart on the real board. A fan and heat are not tried
either. Next after the fan: the enclosure's 3D model; the owner wires
the switch board himself.

## Decided against

- Buying the official Pi power supply (the 45 W charger copes).
- Appliance-state tracking for relays (relay ON/OFF means the coil).

## Deferred, not rejected

- 30-second clips (with upload limit 2000 KB/s and waiting-clip cap 20).
  If done, the downloader must infer clip length per day.
- Renaming `archive` identifiers to `disk_copy`.
- A heatsink or fan for the Pi.
