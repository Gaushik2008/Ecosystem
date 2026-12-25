# Manual hardware checklist

These checks need a person at the laptop. None of them has been run; automated tests
cover the logic only. Tick each line yourself and note the date.

Start both apps first:

```bash
JARVIS_HUB_ALLOW_RUN=1 jarvis-hub dashboard      # Command Centre is at /hq
cd ../DesktopAssistant && npm start               # DO.IT and EMO
```

| # | Check | Steps | Pass when |
| --- | --- | --- | --- |
| 1 | Physical microphone | Command Centre → System tab → choose your microphone. Speak a short command with the microphone button | The transcript matches what you said and the command runs once |
| 2 | Push-to-talk | Hold or click the microphone control, say "add task buy milk today", release | Recording starts and stops with the control; one task is added; nothing records afterwards |
| 3 | Wake word (Command Centre) | System tab → turn the wake word on. With the page visible say "Jarvis, what is on today" | It reacts only after "Jarvis"; ordinary talk nearby is ignored; nothing happens when the tab is hidden |
| 4 | Wake word (DO.IT) | Turn on always-listening (ear button). Say the wake name, then "open the calculator" | EMO reacts only after the wake name; saying "do it" in a normal sentence does nothing |
| 5 | Spoken mute | While replies are spoken, say "mute" (DO.IT) or turn Voice off (Command Centre) | Later replies are silent; "unmute" or Voice on restores them |
| 6 | Speech interruption | Ask for a long answer; while it is speaking say "stop" (DO.IT) or press Escape / say "stop speaking" (Command Centre) | Speech stops within about a second and the microphone does not hear the assistant's own voice |
| 7 | EMO overlay dragging | Drag EMO with the mouse to each screen edge and a second monitor if you have one | It follows the pointer and stays where you drop it |
| 8 | EMO overlay resizing | DO.IT settings → pet size: smallest, largest, then default | EMO resizes without clipping, and clicks still pass through the transparent area around it |

Also worth one look: the DO.IT settings → **Privacy & approvals** panel (it was checked by
an automated run in the real app, but no screenshot could be taken on this compositor).

Not part of this list: Nebius (optional, no credits used) and Docker checks (permissions
were not changed).
