# Voice

| Part | Implementation | Verified with |
| --- | --- | --- |
| Speech recognition | whisper.cpp `base.en`, on this computer (`/v1/voice/transcribe`) | real engine on a real recording; Chromium with that recording as the microphone |
| Fallback recogniser | browser Web Speech API, after one-time consent (audio may leave the machine) | Chromium with a stand-in recogniser |
| Speech output | browser speech synthesis (local voices), Voice on/off, "stop speaking", Escape | browser test |
| Voice activity detection | energy-based end of speech in the browser; silent clips are never sent to whisper | unit and browser tests |
| Wake word "Jarvis" | optional, **off by default**, local engine only, only while the page is visible | not tested with a person speaking |

Setup (one engine shared with DO.IT, no sudo; this is what was used on the owner's laptop):

```bash
D=~/.cache/doit-asr; mkdir -p $D && cd $D
python3 -m pip install --quiet --target toolchain cmake && export PYTHONPATH=$D/toolchain
git clone --depth 1 --branch v1.9.6 https://github.com/ggml-org/whisper.cpp whisper.cpp
toolchain/bin/cmake -S whisper.cpp -B whisper.cpp/build -DCMAKE_BUILD_TYPE=Release -DWHISPER_BUILD_TESTS=OFF
toolchain/bin/cmake --build whisper.cpp/build -j"$(nproc)" --target whisper-cli
curl -fL -o ggml-base.en.bin https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-base.en.bin
```

DO.IT finds the same build in `~/.cache/doit-asr`. Ecosystem also accepts
`JARVIS_HUB_ASR_DIR`.

The System tab shows whether the local engine is installed, lets you choose the
microphone and turns the wake word on or off. Recording never starts while JARVIS is
speaking. Only one recording and one recogniser run at a time, and each transcript is
run once through the normal intent, approval and execution path.

A physical microphone with a person speaking has not been tested in an automated run.
