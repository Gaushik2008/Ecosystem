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
6. **Report.** The final panel shows every step's state, attempts, notes and output.

Steps in the same directory run one at a time, because the workspace lock allows one
agent per directory. Workflow state is stored in the execution database. If the
dashboard stops mid-step, that step is marked *interrupted* and the workflow pauses; it is
never re-run automatically. Progress appears in the activity log, the animated core and
DO.IT's EMO.

API: `POST /v1/hq/workflows {"goal"}`, `GET /v1/hq/workflows[/{id}]`,
`POST /v1/hq/workflows/{id}/approve {"digest"}`, `…/pause|resume|cancel`,
`POST /v1/hq/workflows/{id}/steps/{step}/approve {"digest"}`, `…/steps/{step}/retry`.
