#!/usr/bin/env bash
#
# Fetch the speech model for the voice commands onto the Raspberry Pi.
#
# The backend listens for voice commands in the sound of the modules
# that switch things (the appliance, firmware/appliance). The
# recogniser itself (Vosk) comes with the Python dependencies through
# scripts/update_pi.sh. Its speech model, about 55 MB of English as
# spoken in India, is too big for git and is fetched here into
# runtime/voice-model. Nothing is sent anywhere when listening: the
# model runs on the Pi.
#
# Run once, as the normal user (not with sudo):
#   bash scripts/install_voice.sh
#
# Safe to run again: it fetches the model anew and swaps it in.

set -euo pipefail


MODEL_NAME="vosk-model-small-en-in-0.4"
MODEL_URL="https://alphacephei.com/vosk/models/${MODEL_NAME}.zip"

SERVICE_NAME="home-automation"
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RUNTIME_DIR="${PROJECT_DIR}/runtime"
MODEL_DIR="${RUNTIME_DIR}/voice-model"


if [[ "${EUID}" -eq 0 ]]; then
    echo "Do not run this script with sudo."
    echo
    echo "Run:"
    echo "  bash scripts/install_voice.sh"
    exit 1
fi


echo
echo "=========================================="
echo " Speech model for the voice commands"
echo "=========================================="
echo

sudo -v


echo "[1/3] Downloading ${MODEL_NAME} (about 40 MB)..."

WORK_DIR="$(mktemp -d)"
trap 'rm -rf "${WORK_DIR}"' EXIT

curl --fail --location --show-error --output "${WORK_DIR}/model.zip" "${MODEL_URL}"


echo
echo "[2/3] Unpacking into ${MODEL_DIR}..."

python3 -m zipfile -e "${WORK_DIR}/model.zip" "${WORK_DIR}/unpacked"

if [[ ! -f "${WORK_DIR}/unpacked/${MODEL_NAME}/am/final.mdl" ]]; then
    echo "ERROR: the download does not look like the speech model."
    exit 1
fi

mkdir -p "${RUNTIME_DIR}"
rm -rf "${MODEL_DIR}.new"
# Onto the same drive first, so the swap itself is one quick move.
cp -r "${WORK_DIR}/unpacked/${MODEL_NAME}" "${MODEL_DIR}.new"
rm -rf "${MODEL_DIR}"
mv "${MODEL_DIR}.new" "${MODEL_DIR}"


echo
echo "[3/3] Restarting Home Automation..."

sudo systemctl restart "${SERVICE_NAME}"


echo
echo "Done. Voice commands are listened for as soon as a module that"
echo "switches things sends its sound. The Over tab shows whether the"
echo "recogniser is ready."
echo
