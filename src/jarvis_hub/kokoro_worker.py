"""Kokoro speech worker: one loaded model, shared by every JARVIS client.

Started by voice_tts with the interpreter of the Kokoro install (scripts/setup_kokoro.sh), not the
dashboard's own, so it imports nothing from jarvis_hub:

    python kokoro_worker.py <model.onnx> <voices.bin> <threads>

It talks only over its own stdin and stdout (no network port): one JSON object per line in,
``{"text", "voice", "speed"}``; out, one JSON line ``{"ok": true, "bytes": N}`` followed by N bytes
of 24 kHz mono WAV, or ``{"ok": false, "error": "..."}``. The first line out is ``{"ready": true,
"g2p": ...}``. It ends when stdin closes, so it cannot outlive the dashboard. The text is never logged."""
import io
import json
import os
import sys
import wave


def main() -> int:
    model, voices, threads = sys.argv[1], sys.argv[2], int(sys.argv[3])
    out = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)  # libraries that print go to stderr, never into the protocol
    import numpy as np
    import onnxruntime as rt
    from kokoro_onnx import Kokoro

    options = rt.SessionOptions()
    options.intra_op_num_threads, options.inter_op_num_threads = threads, 1
    # Without the arena memory stays near 650 MB however long the text; with it, it grew to 1.1 GB. Same audio.
    options.enable_cpu_mem_arena = options.enable_mem_pattern = False
    # Waiting threads sleep instead of spinning: same speed here, about a third less CPU, which Ollama can use.
    options.add_session_config_entry("session.intra_op.allow_spinning", "0")
    kokoro = Kokoro.from_session(rt.InferenceSession(model, options, providers=["CPUExecutionProvider"]), voices)
    g2p = {}
    try:  # the same text-to-phoneme step as the official Kokoro pipeline; espeak only for unknown words
        from misaki import en, espeak
        for british in (False, True):
            g2p[british] = en.G2P(trf=False, british=british, fallback=espeak.EspeakFallback(british=british))
    except Exception:  # noqa: BLE001 - without misaki, kokoro-onnx's own espeak phonemes still speak
        g2p = {}

    def say(text: str, voice: str, speed: float) -> bytes:
        british = voice.startswith("b")
        if g2p:
            samples, rate = kokoro.create(g2p[british](text)[0], voice=voice, speed=speed, is_phonemes=True)
        else:
            samples, rate = kokoro.create(text, voice=voice, speed=speed, lang="en-gb" if british else "en-us")
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(rate)
            wav.writeframes((np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes())
        return buf.getvalue()

    say("Ready.", "af_heart", 1.0)  # the first run is the slow one: pay for it before anyone is waiting
    out.write(json.dumps({"ready": True, "g2p": "misaki" if g2p else "espeak"}).encode() + b"\n")
    out.flush()
    for line in sys.stdin.buffer:
        try:
            req = json.loads(line)
            audio = say(str(req["text"]), str(req["voice"]), float(req["speed"]))
            out.write(json.dumps({"ok": True, "bytes": len(audio)}).encode() + b"\n" + audio)
        except Exception as exc:  # noqa: BLE001 - one bad request must not end the worker
            out.write(json.dumps({"ok": False, "error": type(exc).__name__}).encode() + b"\n")
        out.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
