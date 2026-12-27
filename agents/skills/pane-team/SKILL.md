---
name: pane-team
description: >-
  Work alongside other agents running in visible tmux panes: spawn a worker
  into a pane, brief it, and message it (and let it message you or other
  workers). Use for multi-part or long-running work the user wants to watch and
  steer, or when asked to coordinate, spawn a worker, run tasks in parallel,
  split work across panes, or get another agent's eyes on something. For a
  short self-contained lookup or task, use a subagent instead. Not needed just
  to message another session: use your harness's native tool (SendMessage,
  send_to_session) for the same CLI, or `amx msg <name> "..."` for a different
  one.
---

# pane-team

Workers are full agent sessions in panes of the user's tmux server, visible
and steerable by the user. A pane is the unit; a window just holds panes.
A worker normally runs your own agent CLI; a different one (`claude`,
`pi`, `codex`, `agy`) only when the user asks for it. Mixed teams are fine then.

pane-team is part of amx. It builds on tmux interaction, each harness's
native messaging and pi's session-control extension. A manager session is
common but never required.

## Pick a shape

These are starting points, not roles. Mix them and change as the work moves.

- **Fan-out**: workers take independent parts; you integrate and check.
- **Pair**: one worker builds, another reviews; they talk to each other directly.
- **Watch**: the user drives a worker pane; you follow along and advise.
- **Relay**: each worker's output feeds the next.

Anyone may message anyone. Say who a worker should report to in its brief.

## Spawn a worker

Every worker gets a short unique name (e.g. `api-tests`). It is how everyone
addresses that worker. Write the brief to a file.

**Inside a managed session** (`amx whoami` prints a non-empty `entry=`), spawn
through `amx` so the worker is registered and comes back when the session is
shut down and resumed:

```bash
amx spawn --into "$session" --split "$TMUX_PANE" --label "$name" --cwd "$cwd" \
  --brief-file "$brief_file" --model <model> --effort <effort> [--harness <h>] [--window <name>]
```

It splits beside your own pane (or opens a window with `--window`). Keep
`--split "$TMUX_PANE"` on every split: without it, amx splits beside the
session's active pane, which is whatever window the user last looked at.
That matters most when a worker spawns its own helper, such as a reviewer.
Put the same flag in any spawn command you write into a worker's brief. It
prints `pane=`, `name=` and `session_id=`. The printed name
(`<entry>-<label>`) is the worker's address; keep the `session_id` for
Finish. `--model` and `--effort` are required: size them to the worker's
task, not your own (amx's refusal lists the choices; `default` takes the
harness's configured default). `--harness` defaults to the entry's; don't
pass another unless the user asks. For pi socket messaging, first verify its session-control extension
is available, then add `--agent-arg=--session-control`. Without it, `amx
msg` types into its pane; plain pi needs no extension to be managed.

A pane or window the user asked for goes into the current tmux session
(`--into`, `--window`). Never turn it into a new session.

**Otherwise**, start it yourself:

```bash
tmux split-window -d -P -F '#{pane_id}' -c "$cwd" \
  "<agent> --name $name -- \"\$(cat $brief_file)\""
```

where `<agent>` is your own CLI, not a pick from a menu: run `amx whoami`
and use its `harness=` (`pi` in a pi session, `agy` in an Antigravity CLI
session). Use another harness only when the user names one. For `agy`,
omit `--name` and pass the brief with `-i "$(cat $brief_file)"`. Add
`--session-control` before the `--` on pi
only when its optional messaging extension is available and needed: pi
treats the token after an extension flag as that flag's value, so a brief
placed straight after `--session-control` is swallowed and never sent.

- Split beside your own pane, or use `new-window -d` when the window is full.
  Check the layout first (`tmux list-panes -F '#{pane_id} #{pane_current_command}'`).
- Pick `--model` and effort for the worker's task; without them the CLI
  uses its configured default, not your model.
- Tell the user the name and pane id.

## Brief

Include: the user's own words for the goal with the spawn request itself
removed ("open a worker to purge X" becomes "purge X"; the worker is the
result of that request, so repeating it makes the worker spawn another),
what done looks like, where the
work happens (cwd, branch), who to report to (your own name) and how (your
native tool if the worker runs your CLI, else `amx msg <your name>`), and
anything the worker must not touch.

"What done looks like" is the outcome, not how to check it. Don't tell a
worker which tests, linters or builds to run unless the user asked for
them; the worker follows the repo's own rules, and CI runs the full suites.

## Talk

- Message workers by name with your harness's cross-session messaging tool
  (Claude Code: `SendMessage`, with `ListAgents` to see names; pi:
  `send_to_session`, with `list_sessions`). Prefer it over typing into panes.
- Ask workers to message you when they finish or get stuck. Don't wait on a
  turn ending: a turn can end long before the task does.
- Claude Code holds messages to a session in a different permission mode for
  the user's approval, so start workers in the mode you run in.
- When the worker runs a different CLI, or no native tool reaches it, use
  `amx msg <name> "..."` (`--file` for long messages). It picks pi's socket
  or types into the pane safely, and never needs a manager. If it prints
  `refused <reason>`, nothing was sent; `amx reference` says what to do.
  Read a worker's output with `tmux capture-pane -p`.

## Keep track

For work longer than a few exchanges, keep a short status file (who is doing
what, what's done, what's blocked) where the workspace keeps working notes, or
in the repo's gitignored `docs/plans/`. Don't commit it, and delete it at the end.
Messages scroll away; the file is what you and the user come back to.

## Finish

When a worker is done and the user has seen its result, close its pane
(`tmux kill-pane -t <id>`), or leave it open if the user may want to look.
In a managed session, unregister it first with
`amx reg worker drop <entry> <session_id>`; a worker left open stays
registered.
