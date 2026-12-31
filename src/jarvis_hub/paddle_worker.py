"""Standalone optional PaddleOCR worker for environments where PaddleOCR lives in its own venv.

Reads one PNG from stdin and writes one JSON object to stdout. It is only invoked when the user
explicitly configures JARVIS_HUB_PADDLEOCR_PYTHON; it never downloads models or sends data.
"""
import contextlib
import json
import sys
import tempfile
from pathlib import Path


def _collect(result):
    lines, scores = [], []
    for page in result or []:
        try:
            texts = page["rec_texts"]
            confidences = page["rec_scores"]
        except Exception:
            # PaddleOCR 2.x style: [[box, (text, score)], ...] per page.
            for entry in page or []:
                try:
                    text = str(entry[1][0]).strip()
                    score = float(entry[1][1])
                except (IndexError, TypeError, ValueError):
                    continue
                if text:
                    lines.append(text)
                    scores.append(max(0.0, min(1.0, score)) * 100.0)
            continue
        for text, score in zip(texts or [], confidences or []):
            text = str(text).strip()
            if text:
                lines.append(text)
                try:
                    scores.append(max(0.0, min(1.0, float(score))) * 100.0)
                except (TypeError, ValueError):
                    pass
    return lines, (sum(scores) / len(scores) if scores else 0.0)


def main():
    data = sys.stdin.buffer.read()
    if not data:
        print(json.dumps({"lines": [], "score": 0.0}))
        return 0
    try:
        with contextlib.redirect_stdout(sys.stderr):
            # PaddleOCR 3.x on some CPU setups fails with oneDNN enabled; disabling it is local-only.
            from paddleocr import PaddleOCR
            with tempfile.TemporaryDirectory(prefix="jarvis-paddle-") as tmp:
                path = Path(tmp) / "screen.png"
                path.write_bytes(data)
                engine = PaddleOCR(lang="en", use_doc_orientation_classify=False,
                                   use_doc_unwarping=False, use_textline_orientation=False,
                                   enable_mkldnn=False)
                result = engine.predict(str(path))
        lines, score = _collect(result)
        print(json.dumps({"lines": lines[:500], "score": round(score, 3)}))
    except Exception as exc:
        # Report only the exception class; never echo OCR text, paths or credentials.
        print(json.dumps({"lines": [], "score": 0.0, "error": type(exc).__name__}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
