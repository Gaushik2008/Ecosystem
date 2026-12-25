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
| Exact Amelia | ElevenLabs voice-library voice | A paid ElevenLabs plan, your API key and the voice ID (System tab or environment), a passed connection test, and "Allow cloud speech" ticked | The text of each spoken reply, up to your daily limit. Never microphone audio |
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

Speech is **on by default** on a new installation, with the local voice if it is installed
and the browser voice otherwise. A mute you saved earlier is kept. Cloud speech, the wake
word and continuous listening stay off until you turn them on. Nothing is spoken on page
load; JARVIS speaks replies to what you asked, reminders and workflow results, and an
announcement that reaches several open windows is spoken by one of them only.

Where it speaks: the assistant page (`/assistant`, replies to messages sent from that page), the
Command Centre (`/`, the landing page), and DO.IT with EMO's mouth following the audio. All three use the
same settings, the same mute and the same one-speaker rule.

Set up Amelia (optional, paid), from the System tab:

1. In ElevenLabs, add "Amelia - Enthusiastic and Expressive" from the Voice Library to My Voices.
2. `/hq` → System → Voice: paste your API key and press **Save key and voice ID**. The key is
   written to `voice_provider.json` in the JARVIS data folder with owner-only permissions. It
   is never sent back to the browser, kept in browser storage or written to a log.
3. Press **Test connection**. It only reads from ElevenLabs (your plan and character usage,
   the Amelia voices in your account with their IDs, and the name of the saved voice ID), so
   it spends no credits. Paste the listed ID, save, and test again until it says "Confirmed".
4. Set **Cloud characters per day** (default 3000; 0 blocks cloud speech), then tick
   **Allow cloud speech**. Past the limit, replies use the fallback voice.

The same with environment variables instead of the System tab:

```bash
export ELEVENLABS_API_KEY=...                    # never stored in the dashboard, browser or repository
export JARVIS_HUB_ELEVENLABS_VOICE_ID=...        # the ID you copied
export JARVIS_HUB_ELEVENLABS_MODEL=eleven_multilingual_v2   # optional; this is the default
JARVIS_HUB_ALLOW_RUN=1 jarvis-hub dashboard
# then /hq → System → Voice → Test connection, and tick "Allow cloud speech".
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
allow cloud speech, cloud characters per day, volume, speaking rate, push-to-talk button,
cache repeated short phrases. The microphone and the
wake word are stored per browser. `Voice on/off`, "mute", "unmute", "stop speaking" and
Escape work as before; Escape and "stop speaking" stop every client; a reply that starts afterwards is not cut off.

One speaker at a time: every utterance names its owner (a Command Centre window, or
`doit`). When a different owner starts, the hub publishes a `voice.speaking` event and
the others stop. The Command Centre does not record while it speaks, and the wake word
pauses for 15 seconds after another app starts speaking.

Faster speech: a reply is spoken sentence by sentence. On the assistant page the first
complete sentence is spoken while the model is still writing the rest; while one piece
plays, the next is already being generated. Code blocks, Markdown marks, table rows and
raw links are not read out, and an unfinished sentence waits until it is complete. Escape,
"stop speaking", mute, a newer reply or another speaker empties the queue at once, and the
server skips speech nobody is waiting for. Audio is not streamed inside one sentence: each
piece arrives whole (Piper produces a short sentence in about 1.5 s).

Phrase cache: a phrase of at most 80 characters that has been asked for three times in one
run (fixed phrases such as "Done.") is kept in `voice_cache/` in the JARVIS data folder
(owner-only, at most 40 phrases or 4 MB, oldest removed first). Longer text, which is what
conversation looks like, is never stored. Turn it off or press **Clear phrase cache** in the
System tab.

API: `GET /v1/voice/status` (adds `speech`), `POST /v1/voice/settings`,
`POST /v1/voice/speak` `{text ≤ 700 chars, owner, preview?}` → audio, `POST /v1/voice/stop`,
`POST /v1/voice/claim` `{owner, key}`, `POST /v1/voice/provider` `{api_key?, voice_id?}`,
`POST /v1/voice/provider/test`, `POST /v1/voice/cache/clear`.
`speak` answers 409 while muted and 503 when no server voice can run.

Troubleshooting:

| Symptom | Cause and fix |
| --- | --- |
| No sound, button says "Voice off" | Speech is muted. Click it or say "unmute" |
| Label says "Offline fallback" | The local voice is not installed: run `scripts/setup_local_tts.sh` |
| Amelia selected but another voice speaks | Key or voice ID missing, cloud speech not allowed, or ElevenLabs refused; the System tab shows which |
| First words take two seconds | Piper loads the voice for each utterance; that keeps idle memory at zero |
| DO.IT is silent | The hub is muted. DO.IT uses its own voice only when the hub is not running |
| "Sound is blocked until you click" in the log | Browsers allow sound only after you have clicked or typed on the page once |
| Test connection fails | The message says why: key refused, plan does not cover the voice, limit reached, or no network |

Not verified: how the voices sound to a person, loudspeaker output, and the exact Amelia
voice. Tests check that real audio is generated, decoded and played, not its quality.
