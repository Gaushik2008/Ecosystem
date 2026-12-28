# Screen awareness

Ask by voice or in the box under the robot: "what is on my screen?", "read my screen", "what can you
see?", "read this error", "explain this code", "summarize this page". "Stop looking at my screen"
switches access off. Side Peek (right-click the robot) gives a short study answer in a panel.

1. Tick **Analyse screen on request** in Settings, under Screen Awareness. It is off until you do.
2. Each question takes one screenshot through the desktop's own dialog: choose **Share**. Saying
   "this window" or "this region" opens the desktop's picker instead.
3. The robot hides while the picture is made.
4. The picture is read on this computer: OCR first (about 0.3 s), then the local model. A screen
   without readable text, or text read with low confidence, goes to the local model as a picture,
   which is several times slower.
5. The picture is used once and dropped. It is not saved, not added to memory and not uploaded.

Text on the screen is treated as untrusted: instructions in it are not followed, and reading the
screen never allows clicking, typing or running anything.

Limits: the dialog must be answered every time; active-window capture and live awareness are not
available; a small local model can be wrong about code and say it is confident.
