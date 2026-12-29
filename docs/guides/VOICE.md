# Voice

| Part | Implementation | Verified with |
| --- | --- | --- |
| Speech recognition | whisper.cpp `base.en`, on this computer (`/v1/voice/transcribe`) | real engine on a real recording; Chromium with that recording as the microphone |
| Fallback recogniser | browser Web Speech API, after one-time consent (audio may leave the machine) | Chromium with a stand-in recogniser |
| Speech output | `voice_tts.py`: Kokoro 82M `af_heart` (default, local), Piper Cori (local fallback), browser voice, Amelia (ElevenLabs, optional). See below | real Piper audio played in Chromium; ElevenLabs against a local stand-in only |
| Voice activity detection | energy-based end of speech in the browser; silent clips are never sent to whisper | unit and browser tests |
| Wake word "Jarvis" | **on by default** for the Command Centre unless explicitly disabled, local engine only, only while the page is visible | not tested with a person speaking |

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

The default voice is **Kokoro — Heart (`af_heart`)**: the Kokoro 82M v1.0 model running on this
computer's CPU. No API key, no subscription, no character quota, no network once installed.
JARVIS, DO.IT and EMO all speak through it. Install it once:

```bash
scripts/setup_kokoro.sh     # about 0.8 GB in ~/.cache/jarvis-kokoro, needs internet this one time
jarvis-hub dashboard        # as usual: the voice loads in the background when the dashboard starts
```

Order of voices: the one you chose (Kokoro unless you change it), then Kokoro, then the fallback
you chose (Piper Cori by default), then the browser voice. The paid cloud voice is used only when
you select it yourself and allow cloud speech; nothing ever switches to it automatically.

How Kokoro runs here:

- **Runtime:** `kokoro-onnx` 0.6.1 on ONNX Runtime 1.23.2 (CPU), with the full-precision ONNX export
  of Kokoro-82M v1.0 and `misaki` 0.9.4 for text-to-phonemes, the same step the official pipeline
  uses. The `af_heart` voice data was compared byte for byte with `voices/af_heart.pt` in
  `hexgrad/Kokoro-82M` (revision `f3ff357`): identical. No blending, no pitch change. Speed uses
  the model's own speed input.
- **One model for everyone:** one worker process (`kokoro_worker.py`) holds the model. It talks to
  the dashboard over a pipe, opens no network port, and ends when the dashboard does. It is
  started when the dashboard starts (if speech is on), stopped after 10 minutes without speech
  (`JARVIS_HUB_KOKORO_IDLE` seconds, 0 keeps it) and started again on the next request. It uses 4
  CPU threads (`JARVIS_HUB_KOKORO_THREADS`).
- **Other Kokoro voices:** System → Voice → Kokoro voice lists the American and British English
  voices in the pack. `af_heart` stays the default.
- **What it is not:** Kokoro has no emotion controls. Expression comes from the voice and the
  punctuation of the text. Whether it sounds like the official demo to you is a listening check
  (see the hardware checklist); it has not been claimed here.
- **Licences:** Kokoro-82M weights and voices Apache-2.0, kokoro-onnx MIT, misaki Apache-2.0,
  ONNX Runtime MIT.

Before text reaches a local voice, a few things a voice would misread are reworded: ISO dates
("2026-12-26" → "December 26, 2026"), unambiguous 24-hour times ("17:30" → "5:30 PM"), units
after numbers (GB, MB, ms, min, %), "e.g.", "i.e.", version numbers and the names JARVIS, DO.IT,
JSON and SQL. Facts are not changed. Numbers, currency and ordinary abbreviations are read by
the phoneme step itself.

The System tab always names the voice actually in use:

| Label | Voice | Needs | Leaves this computer |
| --- | --- | --- | --- |
| Kokoro — Heart (af_heart) | Kokoro 82M v1.0, American English | `scripts/setup_kokoro.sh` (about 0.8 GB of disk) | Nothing |
| Exact Amelia | ElevenLabs voice-library voice | A paid ElevenLabs plan, your API key and the voice ID (System tab or environment), a passed connection test, and "Allow cloud speech" ticked | The text of each spoken reply, up to your daily limit. Never microphone audio |
| Piper Cori (lightweight offline fallback) | Piper `en_GB-cori-medium` (British English, female) | `scripts/setup_local_tts.sh` (about 320 MB of disk) | Nothing |
| Browser voice (final fallback) | The browser's own speech synthesis | Nothing | Nothing with local system voices |
| Unavailable | — | Shown when the chosen voice cannot run and the fallback is "None" | — |

**Amelia is optional.** It is no longer the default and is never selected automatically. What is and is not established about it: the reference recording
(`voice_preview_amelia - enthusiastic and expressive.mp3`) has no provider metadata
(LAME-encoded MP3, 128 kbps, 44.1 kHz mono, no tags). Its file name follows ElevenLabs'
preview naming, and ElevenLabs' voice library lists "Amelia - Enthusiastic and
Expressive" (young British English female). That is a match by name, not proof. The exact
voice has **not** been run here: no ElevenLabs key is configured, and ElevenLabs does not
allow voice-library voices through the API on the free plan. The local voice is a
different person's voice and is never labelled Amelia. No voice was cloned from the
recording, and the recording is not played back as a reply.

Speech is **on by default** on a new installation, with Kokoro if it is installed, else Piper,
else the browser voice. A mute you saved earlier is kept. Cloud speech stays off until you turn it on. The Command Centre wake word defaults on unless explicitly disabled; browser microphone permission and the local recognition engine are required. Nothing is spoken on page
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
wake word are stored per browser. An existing wake-word opt-out is preserved; enable it in System → Voice if previously disabled. `Voice on/off`, "mute", "unmute", "stop speaking" and
Escape work as before; Escape and "stop speaking" stop every client; a reply that starts afterwards is not cut off.

One speaker at a time: every utterance names its owner (a Command Centre window, or
`doit`). When a different owner starts, the hub publishes a `voice.speaking` event and
the others stop. The Command Centre does not record while it speaks, and the wake word
pauses for 15 seconds after another app starts speaking.

Faster speech: a reply is spoken sentence by sentence. On the assistant page the first
complete sentence is spoken while the model is still writing the rest; while one piece
plays, the next is already being generated. Code blocks, Markdown marks, table rows and
raw links and file paths are not read out, and an unfinished sentence waits until it is complete.
The first piece is a single sentence so speech starts sooner, and a long reply is read for about
eight pieces, then "The rest is on your screen": the full text is always in the dashboard. Escape,
"stop speaking", mute, a newer reply or another speaker empties the queue at once, and the
server skips speech nobody is waiting for. This is sentence-level incremental speech, not true
audio streaming: each piece is generated whole and then played.

Phrase cache: fixed interface phrases ("Good morning", "Welcome back", "Task completed",
"Working on it" and the like) are kept from their first use, and any other phrase of at most 80
characters once it has been asked for three times in one run. Text with digits, "@" or "/" is
never kept. Each entry is tied to the provider, model, voice and speed, so changing the voice or
speed never plays old audio. Audio is kept in `voice_cache/` in the JARVIS data folder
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
| Label says "Piper Cori" or "Browser voice" | Kokoro is not installed or failed to start: run `scripts/setup_kokoro.sh`; the System tab shows the reason |
| Amelia selected but another voice speaks | Key or voice ID missing, cloud speech not allowed, or ElevenLabs refused; the System tab shows which |
| First words are slow after a long quiet spell | Kokoro was unloaded after 10 idle minutes and is loading again; set `JARVIS_HUB_KOKORO_IDLE=0` to keep it loaded (about 0.7 GB of memory) |
| Speech has gaps while a model is generating | Kokoro and Ollama share 4 cores; speech is slower than real time while all cores are busy |
| DO.IT is silent | The hub is muted. DO.IT uses its own voice only when the hub is not running |
| "Sound is blocked until you click" in the log | Browsers allow sound only after you have clicked or typed on the page once |
| Test connection fails | The message says why: key refused, plan does not cover the voice, limit reached, or no network |

Not verified: how the voices sound to a person, loudspeaker output, and the exact Amelia
voice. Tests check that real audio is generated, decoded and played, not its quality.

## Advanced local conversation (2026-12-30)

All of this stays on this computer; nothing here adds a cloud call, a paid API or a new model.

| Area | Implementation | Verified with |
| --- | --- | --- |
| Voice lifecycle | `jarvis_voice.py` states: `IDLE`, `LISTENING`, `THINKING`, `SPEAKING`, plus `USER_SPEAKING`, `PROCESSING`, `WAITING`, `INTERRUPTED`, `DO_NOT_DISTURB`, `ERROR_RECOVERY`. Transitions reject stale tokens after an interrupt, error or do-not-disturb. | unit tests (`tests/test_voice_advanced.py`) |
| Adaptive turn detection | `voice_local.EndpointDetector` and the browser recorder's opt-in adaptive mode stretch the silence wait from the base value toward a cap when measured room noise is high, while steady noise cannot hold the microphone open or be learned as speech. | unit tests; benchmarked below |
| Streaming speech and interruption | Replies are split into sentence pieces; the next piece is synthesized while the current one plays. Stopping aborts the in-flight request (renderer `AbortSignal` → preload → Electron main `AbortController` → destroyed hub HTTP request), discards stale audio and never falls back to a robot voice. | node tests; Electron unit tests |
| Metrics without text | `GET /v1/voice/status` includes aggregate synthesis counts and latency (requests, completed, failed, cancelled, cache hits, per-provider counts, avg/p95/max ms). Spoken text, prompts and owners are never stored. | unit tests; inspect `/v1/voice/status` |
| Emotion cues | `emotion.py` maps a fixed English word list to label/intensity/arousal/valence plus a safe response-style instruction. It is not a diagnosis, never returns the input text and is injected into chat only as a short label. | unit tests |
| Personality | `GET/POST /v1/personality` stores `name`, `tone`, `verbosity`, `humor`, `empathy`, `traits`, `proactivity` in the hub database; `dashboard_chat.py` includes the saved profile in its local chat system prompt. | unit + HTTP tests |
| Proactive suggestions | `GET/POST /v1/hq/proactive` and `GET /v1/hq/proactive/history` control opt-in quiet-hours-aware suggestions; default proactivity is `quiet`, with a per-hour cap and deduplication. | unit + HTTP tests |

Measured on the target laptop (`python3 scripts/bench_voice.py` and
`python3 scripts/bench_voice_advanced.py`, 5 runs, temporary state directory):

| Measurement | Result |
| --- | --- |
| Kokoro first request including model load | 4.22 s |
| Kokoro short / medium / long utterance median | 1.05 s / 3.59 s / 7.94 s |
| Kokoro 3-sentence reply as one whole clip | 4.88 s median before first audio |
| Same reply streamed: first sentence | 0.78 s median before first audio (6.3× sooner, 4.1 s saved) |
| Kokoro worker memory loaded | ~710–720 MB RSS |
| Kokoro CPU per audio second | ~1.7–1.85 s (4 threads) |
| Cached fixed phrase | ~1.1 ms median |
| Local whisper.cpp `base.en` ASR on a 1.4 s clip | ~1.1 s median (RTF ~0.77) |
| Adaptive endpoint wait (base 700 ms, cap 1500 ms) | ~1.12 s quiet room, ~1.64 s noisy room |
| Dashboard request latency idle vs while speaking | 2.2 ms vs 2.8 ms median |

Limits: Kokoro synthesis is not true audio streaming; latency is improved by
sentence-level pipelining. Cancellation stops late audio being returned or played,
but a Kokoro subprocess already mid-inference may finish in the background. CPU
and memory figures vary with other workloads; physical loudspeaker/microphone
echo cancellation still depends on the device and browser.

## Encrypted storage policy and recovery

By default the hub keeps its private state at `~/.jarvis-hub` (or
`JARVIS_HUB_HOME`) with owner-only permissions, without requiring encryption.
Set `JARVIS_HUB_REQUIRE_ENCRYPTED_STORAGE=1` to require a real mounted encrypted
filesystem (for example `gocryptfs`; a directory name or marker file is not
enough):

```bash
jarvis-hub storage-check          # read-only policy/report; exit 2 when blocked
jarvis-hub storage-check --json
jarvis-hub storage-check --plan   # non-destructive, manual recovery plan
```

When encryption is required and the state directory is not on a supported
encrypted mount, database, memory and JSON state access fail closed before
opening or creating files; existing plaintext files are not modified or replaced.
The recovery plan walks through creating/unlocking an encrypted mount, copying
the legacy data read-only while JARVIS is stopped, verifying it, keeping the old
directory as a backup, and switching `JARVIS_HUB_HOME` to the encrypted mount.
Nothing is migrated or deleted automatically.
