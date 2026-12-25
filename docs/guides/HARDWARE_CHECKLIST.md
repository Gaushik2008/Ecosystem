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
| 5 | Spoken mute | While replies are spoken, say "mute" (DO.IT) or turn Voice off (Command Centre) | Later replies are silent in both apps; "unmute" or Voice on restores them |
| 6 | Speech interruption | Ask for a long answer; while it is speaking say "stop" (DO.IT) or press Escape / say "stop speaking" (Command Centre) | Speech stops within about a second and the microphone does not hear the assistant's own voice |
| 7 | EMO overlay dragging | Drag EMO with the mouse to each screen edge and a second monitor if you have one | It follows the pointer and stays where you drop it |
| 8 | EMO overlay resizing | DO.IT settings → pet size: smallest, largest, then default | EMO resizes without clipping, and clicks still pass through the transparent area around it |
| 9 | Dashboard matches the design | Open JARVIS (`/`) beside `jarvis (11).html` at full screen | Same layout, colours, fonts and animations; the extra System tab and the Voice and Talk buttons are the only additions |
| 10 | Every control works | Click through each tab, the planner's List/Week/Month and Board views, drag a card, edit, delete, undo, the stopwatch | Nothing is dead; changes are still there after a reload |
| 11 | Existing data preserved | Compare your projects, hackathons and internships with what you had before | Nothing missing or duplicated |
| 12 | A new spoken reply | System tab → Preview voice, then type "what is due this week?" on the Command Centre and ask a question on `/assistant` | You hear a newly generated sentence in the voice the System tab names |
| 13 | Voice compared with the reference | Play `voice_preview_amelia - enthusiastic and expressive.mp3`, then Preview voice | Your judgement: clear, natural, comfortable speed. The local voice is not Amelia; only the ElevenLabs voice can be |
| 14 | JARVIS and DO.IT never overlap | Start a long reply in the Command Centre, then make DO.IT speak (and the reverse) | The first one stops as the second starts |
| 15 | EMO follows real states | Run an agent task from the Command Centre | EMO shows working, then success or failure |
| 16 | Responsive during speech | While a long reply is spoken, switch tabs and add a task | No stutter or frozen controls |
| 17 | Restart keeps settings | Quit and restart the dashboard and DO.IT | Voice settings, tasks and the stopwatch are as you left them |

Also worth one look: the DO.IT settings → **Privacy & approvals** panel (it was checked by
an automated run in the real app, but no screenshot could be taken on this compositor).

Not part of this list: Nebius (optional, no credits used) and Docker checks (permissions
were not changed).
