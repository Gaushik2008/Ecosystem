# Live screen sharing (Side Peek)
 
1. Enable screen access in EMO Settings → Screen.
2. Open Side Peek and choose **Start live screen**. Choose a screen or window in the sharing picker; confirm the named source. On PipeWire the desktop may show its own picker first.
3. Ask a question in Side Peek. Each question uses the current frame, with no new screenshot portal request. Select the actual app window for best results and avoid covering the content with Side Peek.
4. Stop sharing, close Side Peek, clear the context, or revoke permission to end it. Manual Analyse screen and Pick region still work.

The renderer holds a video-only stream in memory and samples a 64×36 thumbnail every 600 ms to indicate substantial visual change. It does not run OCR, upload frames or invoke a model in the background. At question time it captures a bounded PNG after briefly hiding both assistant windows. The hub accepts frames only with its existing local session token, screen permission and a live lease (30 seconds, renewed every four seconds). Exact repeated PNGs reuse the current context for up to two minutes; changed frames replace it. The existing local OCR/vision router handles the question. There is no cloud route or action capability.

Screen sharing stops if the OS revokes the stream, Side Peek closes, or the hub stops accepting heartbeats. The hub drops content on lease expiry. Source selection and streaming depend on Electron and the desktop's capture backend. Manual capture remains the fallback.

Limitations: change detection is approximate and does not automatically generate answers. Only Side Peek typed questions use this stream; EMO voice questions continue using manual capture. The OS picker, full-screen compositor timing, actual model performance and physical hardware require a live desktop acceptance test. No latency promises are made.
