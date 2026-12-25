#!/usr/bin/env bash
# Install the local voice shared by JARVIS and DO.IT: Piper (CPU only) and one British English voice.
# Needs about 320 MB of disk. Nothing runs until JARVIS speaks; each utterance starts and ends its own process.
set -euo pipefail
DIR="${JARVIS_HUB_TTS_DIR:-$HOME/.cache/doit-tts}"
VOICE="en_GB-cori-medium"
BASE="https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_GB/cori/medium"
SHA="2e0a55e140de672aa19b182602b407607bd2e6c35fc6020c0b1516053c02e995"

mkdir -p "$DIR"
[ -x "$DIR/venv/bin/python" ] || python3 -m venv "$DIR/venv"
"$DIR/venv/bin/pip" install --quiet "piper-tts==1.9.2"
for f in "$VOICE.onnx" "$VOICE.onnx.json" MODEL_CARD; do
  [ -s "$DIR/$f" ] || curl -sSfL -o "$DIR/$f" "$BASE/$f"
done
echo "$SHA  $DIR/$VOICE.onnx" | sha256sum --check --quiet
echo "Hello. The local voice is ready." | "$DIR/venv/bin/python" -m piper -m "$DIR/$VOICE.onnx" -f "$DIR/check.wav"
rm -f "$DIR/check.wav"
echo "Local voice installed in $DIR ($VOICE, CC BY 4.0, see MODEL_CARD)."
