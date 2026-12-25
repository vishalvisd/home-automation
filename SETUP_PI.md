# Fresh Raspberry Pi Setup

This document is intentionally short.

## Prerequisites

- Raspberry Pi OS Lite 64-bit installed
- Network connected
- Secure Shell (SSH) enabled
- GitHub access configured

## Install

Clone the repository:

```bash
mkdir -p ~/workspace
cd ~/workspace
git clone git@github.com:vishalvisd/home-automation.git
cd home-automation
```

## Run the complete setup:

```
bash scripts/setup_pi.sh
```


### Check status if something is wrong
```
sudo systemctl status home-automation
```

### Recent logs:
```
sudo journalctl -u home-automation -n 100 --no-pager
```

### For normal updates

After pushing changes from the Mac:

```bash
cd ~/workspace/home-automation
bash scripts/update_pi.sh
```

The update script pulls the latest code, synchronizes Python dependencies,
restarts Home Automation, and verifies that it started successfully.

## Steps outside the update script

Everything on the Pi comes from this repository, so a new system drive
can be rebuilt from scratch. These steps are not part of `update_pi.sh`;
run the ones that apply, in this order, after the install above.

### Service unit changed

When `scripts/install_service.sh` changes, apply it to an existing Pi:

```bash
bash scripts/install_service.sh
```

### Live view (go2rtc)

```bash
bash scripts/install_go2rtc.sh
```

### Reaching the page from the internet (Tailscale Funnel)

Optional. It makes the Pi's page reachable from anywhere at
`https://visd-ha.<tailnet>.ts.net`, with no login, through Tailscale's
relay. Tailscale runs on the Pi only; nothing is opened on the router.
How it works and what is public is written at the top of the script.

```bash
bash scripts/install_tailscale.sh
```

The script stops twice to wait for the owner:

1. It prints a sign-in link. Open it in any browser and sign in with
   the owner's existing Tailscale account.
2. The first time Funnel is used on an account, it prints a second link
   to allow Funnel and HTTPS certificates. Open it and approve.

Then, once, on Tailscale's site (`login.tailscale.com`, Machines): open
the menu at the right of `visd-ha` and choose "Disable key expiry".
Without it the Pi is signed out after 180 days and the address stops
working.

`sudo tailscale funnel status` on the Pi shows the address and the two
rules. The address is `https://visd-ha.tail64b203.ts.net`. The Android
app has it as its default away address; if it ever changes, see "Where
the Pi's address is written down" in `docs/hardware-and-network.md`.

To close the page to the internet again (Tailscale stays installed):

```bash
bash scripts/install_tailscale.sh off
```

On a rebuilt Pi, delete the old `visd-ha` machine on Tailscale's site
before running the script, or the new one is named `visd-ha-1` and the
address changes.

### Archive disk

Format the USB disk once, with the label `cctv`. This erases it. Find
the device first and make sure it is the disk, not the boot drive:

```bash
lsblk -o NAME,SIZE,TYPE,FSTYPE,LABEL,MOUNTPOINT,TRAN,MODEL
```

Then, with `/dev/sdX` replaced by the disk:

```bash
sudo wipefs -a /dev/sdX
printf 'label: gpt\n,,L\n' | sudo sfdisk /dev/sdX
sudo mkfs.ext4 -L cctv -m 0 /dev/sdX1
```

Then the fstab entry, sudoers rule and persistent journal:

```bash
bash scripts/install_archive.sh
```

Finally switch the archive on in the CCTV tab and press Stop Recording,
then Start Recording.

### Runtime files

`runtime/` is not in git. On a new drive, re-enter in the UI: the camera
list with its stream URLs, the Backblaze accounts, the watering settings,
the room names of the microphone modules.
Keep a private copy of `runtime/cameras.json`,
`runtime/backblaze_credentials.json` and `runtime/watering.json` somewhere
safe to make that quick.

### Admin password

Every button of the page that changes something (relays, recording,
settings, the Automations tab) asks for the admin password. It is set
on the first visit to the page; only a salted hash is stored, in
`runtime/admin_passphrase.json`. On a new drive the page simply asks
for a new one. It can be changed in the page ("Change admin password"
at the top) by giving the present one.

Until 6 Dec 2026 the same password guarded only the Automations tab
and its file was `runtime/automation_passphrase.json`. The backend
renames that file by itself at its first start after the update, so
the password carries on.

If the password is forgotten, delete the file on the Pi and load the
page again. No restart is needed:

```bash
rm ~/workspace/home-automation/runtime/admin_passphrase.json
```

### Room microphones

Nothing to install: the sound is stored with ffmpeg, which
`scripts/setup_pi.sh` already installs. The Pi listens for the modules
on port 3334 (home network only).

`runtime/mics.json` holds the module list with the room names, and the
limits. On a new drive it starts empty: every module that is powered
calls the Pi and is added by itself within seconds; only the room names
have to be typed again in the page.

The sound is also copied to the USB disk, into `/mnt/cctv/mics`, by the
batches of the cameras' disk copy. Nothing has to be set up for it
beyond `scripts/install_archive.sh`: the folder is made by the first
batch. A new system drive finds the sound already on the disk again
after its first batch.

#### Voice commands

A module that switches things (the appliance, `firmware/appliance`)
is also listened to for voice commands. The recogniser comes with the
Python dependencies; its speech model (about 55 MB) does not fit in
git and is fetched once, into `runtime/voice-model`:

```bash
bash scripts/install_voice.sh
```

Without the model everything else runs as before and the page says
that the recogniser is missing. The spoken names of the outputs and
the wake phrase are in `runtime/mics.json`; on a new drive the names
start as "light one", "light two", "fan one", "fan two" and the wake
phrase as "okay home".

Freely spoken requests need a key of Google's Gemini service, which
is free: sign in at `aistudio.google.com`, choose "Get API key" and
make one. Type it into the page, on the Microphones tab under "Free
speech", and save. It is kept in `runtime/voice_cloud_key.json`, so
on a new drive it has to be typed again; until then only the fixed
sentences work and nothing is sent anywhere.

The same part of the page lists who uses the page. Nothing to install.
`runtime/visitor_names.json` holds the names given to devices there; on
a new drive they have to be typed again as the devices show up. The
list itself is in RAM and starts empty after every Pi restart.

The Microphones part of the page asks for a passphrase of its own, set
on the first visit; only a salted hash is stored, in
`runtime/mic_passphrase.json`. If it is forgotten, delete the file on
the Pi and open that part of the page again. No restart is needed:

```bash
rm ~/workspace/home-automation/runtime/mic_passphrase.json
```

### Settings outside the Pi

Camera addresses, stream settings made on each camera's own web page and
the router's DHCP bindings are listed in `docs/hardware-and-network.md`.
A new Pi drive does not change them, but a replaced camera or router does.

### SSH from the development Mac

The Mac holds a key in `~/.ssh/id_ed25519_pi` and a `Host pi` entry in
`~/.ssh/config`. On a new Pi, append the Mac's public key to
`~/.ssh/authorized_keys`:

```bash
mkdir -p ~/.ssh && chmod 700 ~/.ssh && echo '<public key>' >> ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys
```

