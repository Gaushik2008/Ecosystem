# Demo Script (6–8 minutes)

## Before the session

- Do not put keys on screen. If you will demo Nebius live, export the key
  in a private terminal first and run `jarvis-hub nebius connect --approve`.
- Start Ollama (`ollama serve` if not already running) and confirm
  `jarvis-hub local status`.
- Optional: start the dashboard with `jarvis-hub dashboard`.

## 1. Position (30 s)

Ecosystem is a local-first orchestration layer with an optional, consent-gated
Nebius Token Factory path. DO.IT is the desktop pet companion that shares the
same memory and dashboard API.

## 2. Local path, real model (90 s)

```bash
jarvis-hub profile
jarvis-hub local status
```

Show 8 cores / 15,777 MB RAM / `qwen3.5:4b` recommended / no cloud needed.
Open the dashboard, use **Local chat**, ask a short question. Show that the
answer streams and `jarvis-hub costs` records local tokens.

## 3. Memory and privacy (60 s)

Ask the dashboard to remember a preference (with memory extraction enabled),
then recall it in a later local chat. Show the Memory view: search, page,
delete. Explain: recursive recall turns exclude their prompts from later
context; cloud turns never include memory.

## 4. Nebius path (90 s, only if a key is configured)

```bash
jarvis-hub nebius status
jarvis-hub nebius models --approve
jarvis-hub nebius ask "List three risks of an in-memory queue." --approve --stream
jarvis-hub costs --json
```

In the dashboard, choose **Nebius reasoning, streamed (paid)**, tick consent,
send one prompt, then return to local chat. Explain: per-request consent,
one bounded request, no retry, budget file + separate usage file, no memory
or history sent.

If no key is available, show `nebius status` (disabled by default) and run
the fixture tests instead:

```bash
python3 -m pytest -q tests/test_nebius.py tests/test_nebius_extended.py
```

Say clearly: "The integration is fixture-verified; live inference is pending
a real key."

## 5. Orchestration and approvals (60 s)

```bash
jarvis-hub evaluate
jarvis-hub delegate "Fix the failing login test in the web app"
```

Show 2,080/2,080 offline checks and the review-first routing decision.
Explain approval binding, foreground/background tasks, protected paths.

## 6. DO.IT EMO pet (90 s)

Launch DO.IT (AppImage or `npm start`). Show the EMO robot idle, change
`pet-mood`, trigger listening/thinking/speaking/happy/error states through
the app, and open the Ecosystem memory panel. Mention 173 Node tests and
`scripts/verify-linux-package.cjs` PASS.

## 7. Close (30 s)

Summarize: verified locally (tests, wheel, packages, live local model),
fixture-verified (Nebius protocol), blocked (live Nebius key, physical
voice, fresh visual screenshots).
