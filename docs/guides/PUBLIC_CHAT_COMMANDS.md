# Public web search and explicit NVIDIA chat

Ordinary chat and screen analysis stay local. These commands work in the Command Centre and the EMO composer/voice input:

- `Search the web for Python release notes` — performs a single public search using DuckDuckGo's HTML endpoint. Returns up to three HTTPS result titles and URLs, not a verified summary. The search endpoint may rate-limit or block requests. No model is needed.
- `Ask NVIDIA explain binary search in three sentences` — sends only the explicit public question to NVIDIA NIM if cloud permission, the NVIDIA provider and a valid configured model/key are present. The key must be in the hub process environment (`NVIDIA_API_KEY`), not merely saved in EMO. Provider quota or charges may apply.

Both commands reject empty or long input and known sensitive/personal patterns. The classifier is heuristic, not a guarantee of anonymization: never put private or identifying text in an explicit public command. Neither command sends conversation history, saved memory, or screen captures. No automatic retry is performed after a failed NVIDIA request. Results are excluded from future chat context and automatic memory extraction. Stop suppresses the answer; an in-flight external HTTP request cannot be recalled.

Ordinary short local chat has a 384-token generation budget; explicit detailed/code requests keep the previous 2048-token budget. Screen-specific callers retain their explicit limits.

The NOCA runtime is not installed by these changes. No credentials are created or copied.
