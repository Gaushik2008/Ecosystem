# Voice

| Part | Implementation | Verified with |
| --- | --- | --- |
| Speech recognition | whisper.cpp `base.en`, on this computer (`/v1/voice/transcribe`) | real engine on a real recording; Chromium with that recording as the microphone |
| Fallback recogniser | browser Web Speech API, after one-time consent (audio may leave the machine) | Chromium with a stand-in recogniser |
| Speech output | `voice_tts.py`: Amelia (ElevenLabs, optional), local Piper voice, browser voice. See below | real Piper audio played in Chromium; ElevenLabs against a local stand-in only |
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

## Speech output

The preferred voice is **Amelia – Enthusiastic and Expressive**. JARVIS and DO.IT stay the
assistants' names; Amelia is only the voice. The System tab always names the voice
actually in use:

| Label | Voice | Needs | Leaves this computer |
| --- | --- | --- | --- |
| Exact Amelia | ElevenLabs voice-library voice | A paid ElevenLabs plan, `ELEVENLABS_API_KEY`, `JARVIS_HUB_ELEVENLABS_VOICE_ID`, and "Allow cloud speech" ticked | The text of each spoken reply. Never microphone audio |
| Local alternative | Piper `en_GB-cori-medium` (British English, female) | `scripts/setup_local_tts.sh` (about 320 MB of disk) | Nothing |
| Offline fallback | The browser's own speech synthesis | Nothing | Nothing with local system voices |
| Unavailable | — | Shown when the chosen voice cannot run and the fallback is "None" | — |

**What is and is not established about Amelia.** The reference recording
(`voice_preview_amelia - enthusiastic and expressive.mp3`) has no provider metadata
(LAME-encoded MP3, 128 kbps, 44.1 kHz mono, no tags). Its file name follows ElevenLabs'
preview naming, and ElevenLabs' voice library lists "Amelia - Enthusiastic and
Expressive" (young British English female). That is a match by name, not proof. The exact
voice has **not** been run here: no ElevenLabs key is configured, and ElevenLabs does not
allow voice-library voices through the API on the free plan. The local voice is a
different person's voice and is never labelled Amelia. No voice was cloned from the
recording, and the recording is not played back as a reply.

Set up Amelia (optional, paid):

```bash
# 1. In ElevenLabs: add "Amelia - Enthusiastic and Expressive" from the Voice Library to My Voices,
#    then copy its voice ID. (A third-party site lists fwBvoY941Q2wcOnBTlbP; unconfirmed.)
export ELEVENLABS_API_KEY=...                    # never stored in the dashboard, browser or repository
export JARVIS_HUB_ELEVENLABS_VOICE_ID=...        # the ID you copied
export JARVIS_HUB_ELEVENLABS_MODEL=eleven_multilingual_v2   # optional; this is the default
JARVIS_HUB_ALLOW_RUN=1 jarvis-hub dashboard
# 2. /hq → System → Voice → tick "Allow cloud speech" (it asks first: each reply uses credits).
```

The label reads "Exact Amelia" only after ElevenLabs itself reports that voice's name as
starting with "Amelia"; until then it reads "Cloud voice (not yet confirmed as Amelia)".
Reading the name costs no credits. Check your plan's prices and limits at
<https://elevenlabs.io/pricing/api>. If ElevenLabs refuses or cannot be reached, that
reply is spoken by the fallback voice and the System tab shows the reason.

Set up the local voice (free, offline, CPU only):

```bash
scripts/setup_local_tts.sh        # Piper 1.9.2 (GPL-3.0, run as a separate program) + the Cori voice (CC BY 4.0)
```

It installs into `~/.cache/doit-tts` (or `JARVIS_HUB_TTS_DIR`). Each utterance starts one
Piper process that exits when it is done: about 220 MB for about two seconds, nothing
while idle. Only one utterance is synthesised at a time.

Settings (System tab; stored in the execution database, so they survive restarts and are
shared with DO.IT): speak replies (mute), speak automatically, voice, fallback voice,
allow cloud speech, volume, speaking rate, push-to-talk button. The microphone and the
wake word are stored per browser. `Voice on/off`, "mute", "unmute", "stop speaking" and
Escape work as before; Escape and "stop speaking" stop every client; a reply that starts afterwards is not cut off.

One speaker at a time: every utterance names its owner (a Command Centre window, or
`doit`). When a different owner starts, the hub publishes a `voice.speaking` event and
the others stop. The Command Centre does not record while it speaks, and the wake word
pauses for 15 seconds after another app starts speaking.

API: `GET /v1/voice/status` (adds `speech`), `POST /v1/voice/settings`,
`POST /v1/voice/speak` `{text ≤ 700 chars, owner, preview?}` → audio, `POST /v1/voice/stop`.
`speak` answers 409 while muted and 503 when no server voice can run.

Troubleshooting:

| Symptom | Cause and fix |
| --- | --- |
| No sound, button says "Voice off" | Speech is muted. Click it or say "unmute" |
| Label says "Offline fallback" | The local voice is not installed: run `scripts/setup_local_tts.sh` |
| Amelia selected but another voice speaks | Key or voice ID missing, cloud speech not allowed, or ElevenLabs refused; the System tab shows which |
| First words take two seconds | Piper loads the voice for each utterance; that keeps idle memory at zero |
| DO.IT is silent | The hub is muted. DO.IT uses its own voice only when the hub is not running |

Not verified: how the voices sound to a person, loudspeaker output, and the exact Amelia
voice. Tests check that real audio is generated, decoded and played, not its quality.
