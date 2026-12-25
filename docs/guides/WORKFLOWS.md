# Multi-step workflows

Ask the Command Centre for a goal that chains several actions, or start with `plan`:

```
plan write regression tests for the parser and document the API
analyse my project, fix the bugs, run the tests and prepare a commit
```

1. **Plan.** The existing planner turns the goal into up to five steps with dependencies.
   Each step gets the first ready agent from its ranked list. The plan shows each step's
   exact scope: agent, directory, task text, timeout and the command that will run.
   Nothing runs yet.
2. **Approve the plan.** This authorises only the read/review steps, at exactly those
   scopes.
3. **Approve write steps.** Each step marked *writes files* stops for its own approval when it
   is ready. A plan approval never covers them.
4. **Run and verify.** Each step creates a normal task approval and checks it matches the
   approved scope (a changed command or directory fails the step instead of running it).
   It runs through the standard dispatcher. A step counts as done only if the task
   succeeded with exit code 0 and returned output.
5. **Control.** Pause, Resume and Cancel act on the workflow; Retry re-runs a failed or
   interrupted step (write steps ask again). A failed step blocks the steps that depend
   on it.
6. **Independent check.** When every step reports success, a separate assessor re-reads
   each step's task record and decides whether its completion criterion is supported by
   that evidence. The workflow succeeds only if every step is *satisfied*. A step whose
   evidence is missing or contradicts the result is marked failed with the reason and
   can be retried. No model is involved.
7. **Report.** The final panel shows every step's state, attempts, notes and output, and
   the assessor's verdict.

**Laptop limits.** One agent step runs at a time, in one workflow at a time; a second
approved workflow waits its turn. A step does not start while less than 1 GB of memory
is available or the system is overloaded (one-minute load above twice the CPU count).
Its agent also waits for the shared inference slot, for example while a chat reply is
being generated (see [One inference at a time](INFERENCE.md)). The waiting step shows
the reason and continues by itself when the condition clears. Workflow state is stored in the execution database. If the
dashboard stops mid-step, that step is marked *interrupted* and the workflow pauses; it is
never re-run automatically. Progress appears in the activity log, the animated core and
DO.IT's EMO.

API: `POST /v1/hq/workflows {"goal"}`, `GET /v1/hq/workflows[/{id}]`,
`POST /v1/hq/workflows/{id}/approve {"digest"}`, `…/pause|resume|cancel`,
`POST /v1/hq/workflows/{id}/steps/{step}/approve {"digest"}`, `…/steps/{step}/retry`,
`GET /v1/hq/workflows/{id}/trace` (ordered events and the assessment).
