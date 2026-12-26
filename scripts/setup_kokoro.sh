#!/usr/bin/env bash
# Install JARVIS's default voice: Kokoro 82M v1.0 with the af_heart voice, CPU only, for JARVIS, DO.IT and EMO.
# Safe to run again: valid files and an existing environment are reused. Needs internet this one time and
# about 0.8 GB of disk; afterwards speech works offline. Nothing is stored in Git.
# Licences: Kokoro-82M weights and voices Apache-2.0 (hexgrad), kokoro-onnx MIT, misaki Apache-2.0, ONNX Runtime MIT.
set -euo pipefail
DIR="${JARVIS_HUB_KOKORO_DIR:-$HOME/.cache/jarvis-kokoro}"
BASE="https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0"
# Full-precision ONNX export of Kokoro-82M v1.0, and the voice pack. The af_heart voice in this pack was
# compared byte for byte with voices/af_heart.pt of hexgrad/Kokoro-82M (revision f3ff357): identical.
MODEL="kokoro-v1.0.onnx";  MODEL_SHA="7d5df8ecf7d4b1878015a32686053fd0eebe2bc377234608764cc0ef3636a6c5"
VOICES="voices-v1.0.bin";  VOICES_SHA="bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d"
SPACY_MODEL="https://github.com/explosion/spacy-models/releases/download/en_core_web_sm-3.8.0/en_core_web_sm-3.8.0-py3-none-any.whl#sha256=1932429db727d4bff3deed6b34cfc05df17794f4a52eeb26cf8928f7c1a0fb85"

case "$(uname -s)-$(uname -m)" in
  Linux-x86_64|Linux-aarch64|Darwin-arm64|Darwin-x86_64) ;;
  *) echo "Unsupported system: $(uname -s) $(uname -m). Kokoro needs Linux or macOS on x86_64 or arm64." >&2; exit 1 ;;
esac
command -v python3 >/dev/null || { echo "python3 is required." >&2; exit 1; }
python3 -c 'import sys; sys.exit(0 if (3, 10) <= sys.version_info[:2] <= (3, 12) else 1)' \
  || { echo "Python 3.10 to 3.12 is required (found $(python3 -V 2>&1))." >&2; exit 1; }
command -v curl >/dev/null || { echo "curl is required." >&2; exit 1; }

mkdir -p "$DIR"; chmod 700 "$DIR"
ok() { [ -s "$DIR/$1" ] && echo "$2  $DIR/$1" | sha256sum --check --quiet 2>/dev/null; }
if ! { ok "$MODEL" "$MODEL_SHA" && ok "$VOICES" "$VOICES_SHA" && [ -x "$DIR/venv/bin/python" ]; }; then
  free_mb=$(df -Pm "$DIR" | awk 'NR==2 {print $4}')
  [ "$free_mb" -ge 1500 ] || { echo "Not enough disk space in $DIR: $free_mb MB free, 1500 MB needed." >&2; exit 1; }
fi
if [ -r /proc/meminfo ]; then
  mem_mb=$(awk '/MemTotal/ {print int($2/1024)}' /proc/meminfo)
  [ "$mem_mb" -ge 3000 ] || echo "Warning: $mem_mb MB of memory. Kokoro uses about 1 GB while it speaks."
fi

[ -x "$DIR/venv/bin/python" ] || python3 -m venv "$DIR/venv"
"$DIR/venv/bin/pip" install --quiet --disable-pip-version-check \
  "kokoro-onnx==0.6.1" "onnxruntime==1.23.2" "numpy==2.2.6" "misaki==0.9.4" "num2words==0.5.14" \
  "spacy==3.8.21" "phonemizer-fork==3.3.2" "espeakng-loader==0.2.4" "en_core_web_sm @ $SPACY_MODEL"

fetch() {  # name sha256: reuse a valid file, otherwise download to a temporary name and check before keeping it
  if ok "$1" "$2"; then return; fi
  curl -SfL --retry 3 --progress-bar -o "$DIR/$1.part" "$BASE/$1"
  echo "$2  $DIR/$1.part" | sha256sum --check --quiet || { rm -f "$DIR/$1.part"; echo "Checksum mismatch for $1." >&2; exit 1; }
  mv "$DIR/$1.part" "$DIR/$1"
}
fetch "$MODEL" "$MODEL_SHA"
fetch "$VOICES" "$VOICES_SHA"

# Smoke test with the worker JARVIS itself uses, with the network libraries told to stay offline.
WORKER="$(cd "$(dirname "$0")/.." && pwd)/src/jarvis_hub/kokoro_worker.py"
[ -f "$WORKER" ] || WORKER="$(python3 -c 'import jarvis_hub, pathlib; print(pathlib.Path(jarvis_hub.__file__).with_name("kokoro_worker.py"))')"
printf '%s\n' '{"text": "Hello. Kokoro Heart is ready.", "voice": "af_heart", "speed": 1.0}' \
  | HF_HUB_OFFLINE=1 "$DIR/venv/bin/python" "$WORKER" "$DIR/$MODEL" "$DIR/$VOICES" 4 2>/dev/null \
  | "$DIR/venv/bin/python" -c '
import json, sys
ready = json.loads(sys.stdin.buffer.readline()); head = json.loads(sys.stdin.buffer.readline())
audio = sys.stdin.buffer.read(head.get("bytes", 0))
assert ready.get("ready") and head.get("ok") and audio[:4] == b"RIFF" and len(audio) > 20000, "synthesis failed"
print("Smoke test passed: %.1f s of speech, text-to-phoneme step: %s." % ((len(audio) - 44) / 48000, ready["g2p"]))'

echo "Kokoro 82M v1.0 with af_heart is installed in $DIR ($(du -sh "$DIR" | cut -f1)). Start JARVIS as usual: jarvis-hub dashboard"
