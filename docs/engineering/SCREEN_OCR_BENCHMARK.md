# Local screen OCR benchmark

Run from the repository with Tesseract, Pillow and the DejaVu fonts installed:

```sh
PYTHONPATH=src python scripts/benchmark_screen_ocr.py
```

This generates 14 synthetic screenshots in RAM (Java, DSA, networking,
statistics, physics, terminal errors, aptitude, logic, general science,
mixed panels, a table, a dense page, short error and numerical text).
It checks selected expected text markers after whitespace normalization;
it does not assess factual answer correctness or guarantee symbol accuracy.

Compared against f28d15d on a development container with Tesseract 5.5.0:

| Metric | Before | After |
|---|---:|---:|
| Expected text markers present | 57/59 | 58/59 |
| Total OCR time, 14 screens | 8.560 s | 6.860 s |
| Dense page OCR | 2.645 s | 1.961 s |
| Java code OCR | 0.597 s | 0.419 s |

This is a single run per configuration, not a hardware performance guarantee.
The Java method name was correctly read after changing the filter to bilinear,
and broad gaps between side-by-side panels are now preserved. OCR still
misreads exact mathematical operators/exponents, even at high confidence.
Short numerical text with low confidence correctly remains on the image path.

For exact code or equations, type "verify visually" in Side Peek within two
minutes of the approved capture. This sends the image and OCR text only to
local Ollama; it does not capture again. A text capture retains its original
PNG in RAM for at most two minutes and at most 16 MiB for this purpose; a new
capture, clear or revoke discards it earlier. The visual path can be slower
than OCR, and the model can still make mistakes. Text-only answers use OCR
and warn the model about uncertainty. Image-only captures do not pre-warm
the vision model, avoiding an unnecessary background image inference.

A real authenticated loopback HTTP test runs Tesseract on a generated
mixed-panel screenshot, checks the OCR text in the Ollama request, and
tests visual verification and follow-ups with a deterministic fake Ollama
HTTP server. Actual Qwen inference, physical screen capture, browser UI and
microphone are not tested by this benchmark.
