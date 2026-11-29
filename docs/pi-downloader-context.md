# Camera downloader in the Pi page: context for a new session

Written 28 Nov 2026 at the end of a long session that built the room
microphones. The owner wants the next piece of work, the camera
downloader inside the Pi's own page, started in a fresh session. This
document carries what that session needs. Nothing of the feature is
designed or built yet.

**Read first, in this order:** `CLAUDE.md`, `docs/decisions.md`,
`docs/hardware-and-network.md`, `downloader/README.md`, then this file.
Then discuss with the owner before proposing a build. He decides.

Where this document says "not tried", nobody has run it. Do not present
it to the owner as known.

---

## 1. What the owner wants (his words, 28 Nov 2026)

- "I want the full functional downloader UI on the Pi."
- The aim is to **stop needing the Mac app**: "I should be able to
  download from any computer from anywhere if I need."
- Mostly from a **computer browser**. "Phone can be implemented as
  limited."
- "**Download any length** should be possible through the Pi UI."
- Time-lapse: "I rarely use, it can be in the Mac for now."
- The Pi must not be loaded by it. His idea: "we can have the
  downloader processing at the user browser so Pi is not loaded", and
  "why can't the browser download all the clips of however long
  duration to the computer storage and do the processing by running
  code".
- He does **not** want the work split so that the page does only the
  easy part and the Mac app keeps the rest. The previous session
  proposed that and he rejected it: "engineers, you and me, can make
  the impossible possible."

So the target is: everything the Mac downloader does except time-lapse,
in the Pi page, for any length of time, without loading the Pi.
Time-lapse may follow later.

## 2. What exists today

### 2.1 The Mac downloader (`downloader/`)

A separate local app: FastAPI + b2sdk backend, React UI, started with
`uv run visdcam-downloader`. Paths below are under
`downloader/src/visdcam_downloader/`.

| Feature | How it works | Where |
|---|---|---|
| Browse | Source Cloud or Pi disk, then camera, day, hour. Shows clip count and size | `frontend/src/components/BrowsePanel.jsx` |
| Preview a clip | The backend downloads it to a cache (1 GB cap); `.ts` is turned into MP4 | `api/routes/preview.py` |
| Download a window | Start time and a length of 10 minutes to 24 hours. All clips that overlap are fetched (4 at a time) and joined into one file | `services/workflows.py`, `services/joiner.py` |
| Join | MP4 clips: ffmpeg concat demuxer with `-c copy -movflags +faststart`. Nothing is re-encoded. `.ts` clips: glued byte by byte. A clip ffprobe cannot read is skipped. Mixed `.ts` and `.mp4` is refused. A gap between clips is not marked: the time is just missing | `services/joiner.py` |
| Time-lapse | Of a file in the library. `setpts=PTS/speed,fps=N`, every frame decoded, encoded with a hardware encoder (VideoToolbox on the Mac), no audio. This is the only heavy part | `services/timelapse.py`, `services/ffmpeg_tools.py` |
| Jobs | One at a time, in a queue | `services/job_service.py` |

The two sources:

- **Pi disk** (`services/archive_client.py`): the full-quality main
  streams on the Pi's USB disk. It calls the Pi:
  `GET /api/cameras/archive/cameras`, `/days?camera=`,
  `/clips?camera=&day=YYYY-MM-DD` (gives `[{key, size}]`) and
  `/file?key=`. These exist in
  `src/home_automation/api/routes/cameras.py` and are served by
  `ArchiveService`. `/file` is a FastAPI `FileResponse`, so a browser
  can play and seek a clip from it directly.
- **Cloud** (`services/b2_client.py`): the small sub streams in
  Backblaze B2. It asks the Pi for the accounts **with their keys**
  (`GET /api/cameras/backblaze/accounts/export`), then talks to B2
  itself, looking in every account for a day.

### 2.2 Clip facts

- Object and file layout:
  `camN/YYYY/MM/DD/HH/cam_N_YYYY_MM_DD_HH_MM_SS.mp4` (or `.ts` for the
  retired ESP32-CAMs). **The time in the name is the clip's END**, in
  Asia/Kolkata. Clips are 180 seconds (`segment_seconds`).
- RTSP camera clips are MP4 written with `+faststart` (the index is at
  the front), video copied from the camera (H.265 for cam1, cam2, cam4;
  H.264 for cam3), audio AAC.
- Sizes of the disk copy, about: cam1 350 MB an hour, cam2 160 to
  700, cam3 600, cam4 935. The cloud copy: 43 to 125 MB an hour per
  camera.

### 2.3 The Pi side that matters here

- One backend service, FastAPI, static React page from `frontend/dist`
  (built on the Mac and committed). Pi 4, no fan, about 60 C idle, 3.8
  GB RAM of which the RAM disk may take 1.9 GB.
- The USB disk is parked between batches. **Browsing wakes it**, and it
  is parked again 3 minutes after the last request
  (`BROWSE_IDLE_SECONDS` in `archive_service.py`). The owner wants the
  disk to rest; a long download keeps it awake for its length.
- Decisions that bear on this (`docs/decisions.md`): "No speed-up or
  time-lapse on the Pi" (CPU); "Video is never re-encoded on the Pi";
  the downloader "offers Cloud or Pi disk as the source; no automatic
  preference"; no local archive of cloud clips.
- The page is reachable from the internet through Tailscale Funnel
  (`https://visd-ha.tail64b203.ts.net`), **with no login**. At home it
  is opened as `http://192.168.1.31:8000`. Only `/` (page and API) and
  go2rtc's `/api/ws` are public.
- A passphrase guard exists and is reusable: `PassphraseService`
  (`services/passphrase_service.py`), used by the automation scripts
  and by the microphones, each with its own file and header. See
  `api/routes/mics.py` and `frontend/src/services/micApi.js` for the
  pattern, and `tests/check_mics.py` for how it is checked.
- A precedent for "join stored files and send them as one download
  without a temp file": `services/mic_download.py` (ffmpeg concat list
  on stdin, output on stdout, streamed by the route, one at a time, at
  low priority).

## 3. What the previous session worked out (thinking, not decisions)

### 3.1 Where the load really is

Joining is copying; nothing is converted. Time-lapse is the only heavy
work. So "do not load the Pi" is mainly about time-lapse, which the
owner has set aside for now. A join costs the Pi disk reading and
network sending. How much that is on this Pi is **not measured**.

### 3.2 The owner's idea is sound: a browser can write to the computer's disk

The previous session answered too quickly that a browser must hold the
joined file in memory. That is true only for the simple way (collect a
blob, then save). There are ways around it:

| Way | What it gives | Limits (from knowledge, not tried) |
|---|---|---|
| File System Access API (`showSaveFilePicker`) | The page writes straight into a file on the computer, piece by piece. No memory limit | Chrome and Edge on a computer. Not Firefox, not Safari, not phones |
| A service worker that feeds a normal download | The browser saves a stream as an ordinary download, of any size | Works in more browsers; more moving parts |
| Origin private file system (OPFS) | Scratch space on the computer's disk for the page | Then still has to be handed to the user as a file |

**The catch that matters most: all of these, and WebCodecs for a later
time-lapse, need a "secure context".** The Funnel address is https, so
they work there. The home address `http://192.168.1.31:8000` is plain
http, so there they do **not** exist. Opening the Funnel address at
home sends every byte out through Tailscale's relay and back, which is
slow for gigabytes. This has to be solved or accepted before choosing
the browser route. Ideas, none tried: https on the home network for the
Pi; a per-browser setting; or using the browser route only away from
home.

### 3.3 Joining MP4 in a browser is real code

MP4 clips cannot be glued byte by byte. Someone has to rewrite the
index. On the Mac ffmpeg does it. In a browser the choices are:

- **ffmpeg built for browsers (ffmpeg.wasm)** with `-c copy`. Simple to
  call, but it keeps its output in memory, which brings back the size
  limit (about 1 GB, an hour of one camera). Whether it can write to
  disk-backed storage instead is not tried.
- **A small remuxer in JavaScript** (for example with mp4box.js, or
  written for this): read each clip's index, write the sound and
  picture data straight through to the output file, and write one
  index. Writing the output as fragmented MP4 (one fragment per clip)
  avoids a huge index at the end. This has no size limit when combined
  with 3.2. It is the route that fits the owner's idea. Not tried; the
  clips of one camera should share their codec settings, but a camera
  setting changed in the middle of a window would need handling.

### 3.4 The other route: the Pi joins by copying and streams the result

`ffmpeg -f concat ... -c copy` on the Pi, output sent as it is made (as
the microphone download does). Any length, any browser, http or https,
phones too, nothing to write in JavaScript. It needs an output that can
be written to a pipe (fragmented MP4, or another container); how such
a file plays in QuickTime and VLC is not tried. Cost on the Pi: not
measured; expected small. The owner's stated wish is processing in the
browser, so this is for him to weigh, not a default.

### 3.5 The cloud source

A browser cannot read the B2 buckets without keys. Choices: the Pi
fetches from B2 and passes the clips on (every byte crosses the home
line; the cloud copy is small, 43 to 125 MB an hour per camera); or
the Pi hands the browser a short-lived B2 download authorisation and
the browser fetches from B2 itself (needs CORS on each bucket; not
tried). Listing must look in every account for a day
(`CloudRotationService`).

Note: the cloud copy is the backup for when the Pi or its disk is
gone. Then the Pi page is gone too. If the Mac app is retired, think
about how the cloud copy is reached on that day.

### 3.6 Playing a clip in the page

H.265 plays in Chrome on a Mac and in Safari, not everywhere. cam3 is
H.264. The cloud sub streams differ per camera (see the camera table).

### 3.7 Time-lapse later

Possible in a browser only through WebCodecs (the device's own video
chip), in a secure context, where H.265 decoding is supported. A lot of
code. Set aside by the owner for now.

## 4. Already open today, and it matters for this feature

- The addresses that list and serve disk clips
  (`/api/cameras/archive/...`) have **no passphrase**. Through the
  Funnel address anyone who has it can list and fetch recordings.
- `/api/cameras/backblaze/accounts/export` returns the Backblaze keys,
  also without a passphrase. `docs/decisions.md` lists keeping it away
  from outside visitors as still open.

A recordings part in the page makes both easy to find. The previous
session told the owner and suggested a passphrase (the Mac app would
then have to send it too, as long as it exists). **He has not answered
this yet.** Ask him; do not lecture.

## 4a. What happened on 29 Nov 2026

The next session read this file and told the owner that joining in the
browser would not spare the Pi: the Pi reads and sends every byte in
both routes, and the join itself is only a new index. It proposed a
third route, which he chose to try: the Pi reads the small index at the
front of each clip, writes one index for the whole window and then
sends the clips' pictures and sound as they are. No ffmpeg, a normal
MP4 (not fragmented), size known in advance, any browser, http or
https.

The trial passed on the Mac and the owner played its files in QuickTime
and VLC. The same day he decided to limit a download from the Pi page
(60 minutes of video in every 15 minutes), to keep the Mac app for
anything longer, to have no passphrase for now, and to call the tab
"Recordings". It was then built with both sources: the join is
`src/home_automation/services/clip_join.py`, the rest is described in
`README.md` ("Recordings tab") and `docs/decisions.md` ("Camera
downloader in the Pi page"), which also lists what is not tried on the
Pi yet.

So the questions below are answered, except 7 (the phone: its browser
downloads like a computer's; the Android app cannot save a file). This
file is kept as background only. One fact found on the way: ffmpeg
writes each clip's own bitrate figure into the stream description, so
two clips of the same stream never have byte-equal descriptions; the
trial compares them without those figures.

## 5. Questions for the owner (not decided)

1. Where does the join run: in the browser (his idea, see 3.2 and
   3.3), on the Pi by copying (3.4), or the browser where it can and
   the Pi otherwise?
2. If in the browser: how is the page opened securely at home (3.2)?
3. A passphrase for recordings, and for the Backblaze export (4)?
4. The cloud source in the page: through the Pi, or straight from B2?
5. What file comes out, and must it play in QuickTime as today's does?
6. What happens to the Mac app: kept for time-lapse only, or retired?
7. What "limited" means on a phone.

## 6. Worth measuring before choosing

- The Pi's processor and temperature while it joins one hour of a main
  stream by copying and sends it. One test, as was done for Opus
  (`docs/decisions.md`, room microphones).
- How fast a large download is through the Funnel address.
- Whether a fragmented MP4 joined from real clips plays in QuickTime,
  VLC and the browsers the owner uses.
- In his Chrome on the Mac: `showSaveFilePicker` on the Funnel address,
  writing a few gigabytes.

## 7. How to work with the owner (in addition to CLAUDE.md)

Learned in the previous session, some of it the hard way:

- **Say how long before starting anything long, and say what you are
  doing.** He stopped a 24-minute silent stretch and asked for a time
  estimate first. Give the estimate, keep to it, and report when it is
  over.
- **He checks from the page.** A backend without its UI is not
  something he can check. Build the part he can see together with the
  part behind it, or tell him clearly beforehand that a step has no UI.
- **Do not chase small details at his cost.** One run of a check script
  can take 1.5 minutes; several runs to fix a one-second display detail
  was a poor use of his time. Say what is imperfect and move on.
- **He moves faster than the plan.** He flashed a module before the Pi
  was ready and it worked out. Give the order and the one real reason,
  once.
- **Do not give up on a hard request early.** When he asks for
  something difficult, work out how it could be done and what stands
  in the way, with the facts, before proposing a smaller version.
- He decides the design. Options with a pick, short plain replies, one
  thing at a time, brutal honesty about what is not tried.
- Commit only when he asks; one short lowercase line; he pushes and
  updates the Pi himself. Every Pi update costs each camera about a
  minute.
- He may rename things in the page so that others do not learn what
  they are (the microphones tab is "Over"). Keep such names.
