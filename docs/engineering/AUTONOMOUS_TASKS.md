# JARVIS task mode

Open EMO → Side Peek → **Task mode**, or say/type **Jarvis, run task: [goal]**.
The command opens the task editor; you must explicitly press Start task. Start live screen first
for a visually grounded task. File, terminal and managed-browser tasks can also run without
screen sharing. Only local Ollama is used for planning. A requested browser navigation may
contact the approved website; screen frames and model prompts are not forwarded to model providers.

## Execution

The local planner proposes one strict, allowlisted JSON tool call at a time. Side Peek shows
the reason, exact arguments, validated scope, and risk. Click Approve action or Deny & stop.
The existing broker binds approval to the exact operation and consumes it once. The runner
polls the actual tool result, records bounded observations, and automatically proposes a next
step. Nonzero terminal exits count as failures. It can propose recovery but blocks repeated
identical mutations and stops at 16 operations, 24 planning attempts, or 15 minutes.
A completion claim requires a successful non-mutating verification operation after changes;
the model's final interpretation is not an independent guarantee of correctness.

When live sharing is active the runner supplies a fresh screen frame before planning and before
approval. The existing OCR and vision routing is reused. Scoped desktop input is blocked if
the frame changed before approval. Global coordinate clicks, keyboard shortcuts, passwords,
and arbitrary focused-window typing are excluded from this planner. Managed Chrome can use
DOM selectors to click, type and scroll. Native desktop actions use named AT-SPI controls
in a particular window with a process ID and element path, verified before and during execution.
Not all applications expose accessible elements. The engine fails closed when it cannot
identify the target. Manual tools are not expanded to bypass these restrictions.

Stop task, Escape, close Side Peek, revoke live permission, or emergency-stop to cancel outstanding
work. Cancellation is not rollback of actions already executed. A live sharing lease expires
when heartbeats stop. The task loop and its results are held in RAM; the existing tool broker
keeps its private audit log. No general auto-approval is introduced.

## Acceptance checks

Use a scratch folder, not production code or irreplaceable files. Run a task to create a sample
file and read it back. Approve each step. Try a failed harmless command and confirm it replans
or stops rather than asserts success. For a managed browser task, open a practice page, inspect
it, and approve a DOM click/scroll. On GNOME, share a test window with accessible named controls,
inspect targets, and approve a click or text change. Change the displayed screen during approval
to confirm it refuses stale input. Stop partway through and confirm no new approvals appear.

Automated tests exercise real loopback HTTP, scratch file changes, command exit handling,
the broker and cancellation, and mock browser/AT-SPI/LLM boundaries. Physical GNOME,
Chrome, voice and local model accuracy still require a hardware test.
