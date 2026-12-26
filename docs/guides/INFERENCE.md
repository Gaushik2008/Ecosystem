# One inference at a time

JARVIS runs at most one AI inference at once. Everything that starts inference takes the
same slot first (`jarvis_hub/inference.py`):

| Request | Where it takes the slot |
| --- | --- |
| Local chat reply (assistant page, chat API) | `dashboard_sessions`, before the model is called |
| Agent task (dashboard, Command Centre, CLI `run`, MCP `platform_run`) | `dispatch`, before the agent program is launched |
| Workflow step (Command Centre and CLI workflows) | Same as an agent task: each step is one |
| Background task (supervisor worker) | `worker`, before the agent program is launched |
| Voice request | It becomes a chat or an agent task, so one of the rows above |

**Queueing.** A request that finds the slot taken waits. Inside one process, waiters are
served in arrival order, so none is starved. Separate JARVIS processes (dashboard, CLI,
background worker) exclude each other with a file lock in `JARVIS_HUB_HOME`; between
processes the order is not strictly arrival order.

**What you see while waiting.**

- Chat: the turn shows "Waiting for the model: an agent task is using it."
- Workflow step and Command Centre task: the same kind of line on the step or task panel.
- `GET /v1/inference` returns `{"limit": 1, "active": {...}, "waiting": [...]}` with the
  kind, label, seconds and reason of each entry. It contains no prompts or paths.

**Leaving the queue.** Stop on a chat turn and Cancel on a task or workflow work while
queued. A queued chat gives up after 120 s with a clear message. A queued task waits
inside its own timeout and then fails as timed out; nothing is launched. The slot is
released after errors, timeouts and cancellation. If the holding process exits or
crashes, the operating system drops its lock.

**What is not blocked.** Planning, approvals, memory, the tracker, status pages, browser
and file tools, and speech recognition do not take the slot. A launch into a workspace
that is already in use still fails at once with "workspace busy", as before.

**Changed behaviour.** Parallel workflow policies (`max_workers` above 1) are still
accepted and still order steps by dependency, but agent programs now start one at a time.

**Limits.**

- An agent started by JARVIS that calls back into JARVIS (through the hub's MCP tools)
  is treated as part of the same operation and does not wait for itself.
- The slot covers requests that go through Ecosystem. DO.IT's own conversations that it
  sends straight to its model do not take the slot; tasks it sends to Ecosystem do.
- A second chat request while one is active is still refused ("A model request is
  already active") instead of queued.
- Nebius requests are hosted, optional and outside the slot.

## DO.IT's own local chat

DO.IT can answer private questions with its own local model, outside the dashboard. It now
takes the same slot first: `POST /v1/inference/lease` `{label?, wait?}` holds the slot for an
outside client until `DELETE /v1/inference/lease/{id}`. If the slot stays busy for `wait`
seconds (60 by default) DO.IT says JARVIS is busy instead of starting a second inference.
A lease ends by itself 180 seconds after it was taken or last renewed, or when the dashboard
stops, so a crashed client cannot block others. DO.IT renews its lease every minute while a
reply is being generated (`POST /v1/inference/lease/{id}/renew`), so a long reply keeps the
slot until it ends or is cancelled. With the dashboard not
running there is nothing to coordinate with and DO.IT works as before.
