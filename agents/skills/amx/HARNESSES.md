# Harnesses

What differs between agent harnesses and generic commands for the manager. `amx` handles the
mechanical differences (launch and resume lines, transcript locations,
pane detection); this page covers what you need to decide or know.

A managed session can mix Claude, pi, Codex, agy and generic command panes.
The entry's harness is its primary/default; each agent worker records its
own harness. A manager can manage and spawn any supported harness. Use the worker's section
for models, launch and resume; use the manager's section for watch,
task-list and subagent capabilities. Honor an explicit worker harness
choice. A new session runs the manager's own harness (`amx whoami`'s
`harness=`) unless the user names another; for `--into`, default to the
entry's harness. That default is not a preference to weigh against
history: existing entries, prior lanes and the model aliases another CLI
offers do not make it that CLI's turn. Model choice never changes the
harness; if the ranking is unclear, pass `--model default` and say so.
Keep the requested container and pane/window placement; ask before
changing either.

## Claude Code

Read this when Claude is the chosen harness, not as a reason to choose it.

- Models: use the installed Claude CLI's model choices, not the
  manager's own model list. Check `claude --help` for supported aliases
  when running from another harness.
  - Mostly invoking a skill, mechanical → smallest.
  - Clear-scope work → mid-size.
  - Real engineering, design, cross-system work, debugging, non-trivial
    review, and the default when unsure → strongest.
- Effort (`--effort`): `low` for mechanical or small, `medium` for
  moderate, `high` up to `xhigh`/`max` for large, ambiguous or hard.
  Effort follows size even on a strong model; a small task at low effort
  doesn't overthink. Blank or thin signal: strongest model, `medium`.
- Resume keeps the model but not effort; `amx` replays the recorded
  effort for each pane, including secondary workers.
- Watch: `Monitor` on `amx watch --ignore-pane <your pane>`.
- Session hooks: SessionStart and SessionEnd in Claude settings run
  `amx hook --harness claude`.
- Task list: yes.
- Subagents with a model choice: yes.
- Worker skill command: `/amx-worker <mode>`.
- Messaging: `SendMessage` between Claude sessions. From other
  harnesses, `amx msg` types into the pane after checking its input box.
- Busy in a capture: a spinner line with `(<elapsed> · ↓ <n> tokens)`.
  Idle: a past-tense line (`✻ Baked for 4s`) above the input box.
  Blocked: a dialog with numbered options and no input box.
- Folder trust: a spawn into a path Claude has not seen (a fresh
  worktree) stops on the "Do you trust this folder?" dialog before the
  session hooks run. The amx wrapper lists the session as `starting`
  before launch, so `amx ls` shows `starting` and agent-deck lists it
  until the first hook reports (or drops it if the agent exits first).
  A spawn into a new worktree that stays `starting` is most likely on
  this dialog: capture the pane to check. The user answers the dialog
  (the manager cannot send keys to it).

## pi

- Models: spawn with `--model default` and let pi start on the default
  from `~/.pi/agent/settings.json` (`defaultModel`), regardless of the
  manager's harness. Use `--model <id>` only when the user named that
  model. Don't rank models against the task yourself: picking a "stronger"
  model by name is how sessions end up slow and expensive, and the default
  is already the workhorse.
- Effort is pi's thinking level (`off`, `minimal`, `low`, `medium`,
  `high`, `xhigh`, `max`), passed as `--effort` to `amx`. Same sizing as
  Claude.
- Resume restores both model and thinking level.
- pi's process shows only `pi` in `ps`, so a pane's session id can't be
  read from the process. Keep worker lines complete; `amx reconcile`
  flags gaps.
- Messaging is optional. If the session-control extension is installed,
  `amx spawn --agent-arg=--session-control` opts in. Only then can its
  `--name` (the entry id, or `<id>-<label>` for an additional pane) be used
  as a global socket alias. Without it, inspect or interact via tmux.
  Extra arguments are recorded for resume. `amx msg` uses the socket
  whenever it answers, found by native session ID rather than `--name`,
  so a pi started with `--session-control` outside amx works too;
  otherwise it types into the pane.
- Session hooks: the `amx` extension runs `amx hook --harness pi` on
  session start and on quit, for the interactive session only.
- Watch: use `amx_watch` (`start`, `stop`) if the optional extension is
  loaded. Otherwise reconcile on each manager turn; don't claim idle
  notifications are active.
- Task list: none. `amx ls` is the view.
- Subagents: only if a subagent extension is loaded; otherwise do grunt
  work inline.
- Worker skill command: `/skill:amx-worker <mode>`.
- Busy in a capture: `⠧ Working` in the input box's top border. Idle:
  plain border. No placeholder text in the input box.

## Codex

- Models: use Codex's defaults unless the user chooses a model. Check
  the installed CLI/model picker, not the manager's model list.
- `--effort` maps to native `model_reasoning_effort`. Use values supported
  by the selected model; don't copy another harness's levels blindly.
- Codex chooses its own native ID. amx requests its native session-ID
  terminal title and resolves truncated prefixes against local native
  metadata. An empty thread may not have a persisted ID yet; an unknown
  ID is not a failed process launch, but blocks normal shutdown/resume.
  `amx identify <entry>` records it once available. Never choose a recent
  thread solely because its cwd matches.
- Resume uses `codex resume <full-id>`; no custom hook or skill is required.
- No amx hook or messaging setup is assumed. Native controls and tmux
  interaction remain available. `amx msg` types into Codex panes, but
  needs `--force`: amx has no busy state or input-box reader for Codex. Don't infer busy/idle from another
  harness's spinner conventions.
- As a manager, use the capabilities actually exposed in the session.
  Without idle notifications, reconcile on each turn.

## Antigravity CLI (`agy`)

- Models: tier-based, like Claude:
  - Mechanical, small, clear scope → `gemini-helium`.
  - Engineering, design, cross-system work, debugging, non-trivial review,
    and the default when unsure → `gemini-4-neon`.
  - `default` uses `model` from `~/.gemini/antigravity-cli/settings.json`.
- Effort (`--effort`): `low` for small/mechanical, `medium` for moderate,
  `high` up to `xhigh`/`max` for large, ambiguous or hard. Blank or thin
  signal: `gemini-4-neon`, `medium`.
- Resume does not restore model or effort (`agy --resume` falls back to
  `settings.json`); `amx` replays both `--model` and `--effort` on resume,
  including for secondary workers.
- Identity: `agy` assigns its own UUID (no `--session-id` or `--name`).
  Brief launches (`-i`) fire `SessionStart` immediately; blank launches
  create the conversation lazily on the first user prompt, so
  `session_id=unknown` until then. `--resume` does not fire `SessionStart`.
- Session hooks: `SessionStart` in `~/.gemini/config/hooks.json` runs
  `amx hook --harness agy`. There is no `SessionEnd` hook (auto-registered
  entries stay until `amx reconcile` / `amx reg rm`) and no `Notification`
  hook (`agent-deck` surfaces waiting prompts as `needs_input` from
  `agy`'s pane title).
- Shared server & Remote Control: on a machine running a shared `agy`
  server (`agy server` or `agy remote-control` daemon), pass `--server`
  (typically configured once per host in `~/.config/amx/agent-args.agy`,
  or `sharedServer: "attach"`) so every tmux pane attaches to that single
  server and Remote Control device rather than spawning separate embedded
  servers (`--remote-control` creates a separate server and random device
  name per process). `amx` and `agent-status` resolve daemon-executed
  hooks and commands to their tmux panes via `ANTIGRAVITY_CONVERSATION_ID`
  / `conversationId`; app-only conversations without a tmux pane are left
  unmanaged.
- Workspace trust: a spawn into an untrusted directory stops on the
  "Do you trust the contents of this project?" dialog before hooks run.
  The amx wrapper lists the session as `starting`; capture the pane to
  check, and let the user confirm it.
- Watch: run `amx watch --once --ignore-pane <your pane>` in a background
  `run_command`; it exits 0 on the first change and wakes you automatically.
  Reconcile, report, and re-arm.
- Task list: yes, via `update_steps` for live progress.
- Subagents with a model choice: yes (`invoke_subagent` with `Model`).
- Worker skill command: `/amx-worker <mode>`.
- Messaging: no cross-pane native tool. `amx msg` checks busy state and
  reads the `agy` input box (`empty`, `ghost`, `draft`, `no-box`) before
  typing into the pane.
- Busy in a capture: a braille spinner (`⣾ Generating...`,
  `⣻ Running command...`). Idle: `>` input box bordered by `─` rules with
  `? for shortcuts` below. Placeholder text (`Auto mode: ...`) is rendered
  muted, not dim; `capture-pane -p` strips the color.

## Generic commands

- Use `amx spawn --id <id> --cwd <dir> --command '<shell command>'`.
  No model, effort, brief or agent ID is assumed. An unsupported agent
  CLI can run this way too, without conversation-resume support.
- Add non-agent panes to any session with
  `amx spawn --into <session> --label <label> --command '<shell command>'`.
- Pause is a registry flag, not OS process suspension. Shutdown snapshots
  and stops the session. Rebuild restarts the recorded command, including
  its side effects; it does not restore application state.
- Generic commands are opaque: hooks from a CLI inside a command wrapper
  do not turn it into a registered chat agent. Do not type natural-language
  messages into arbitrary command, shell or REPL panes.
- Other agent CLIs can gain identity/resume capabilities through a small
  harness adapter. Running them as commands requires no adapter or plugin.
- Hooks, auto-registration and agent busy state are optional capabilities,
  not requirements for core lifecycle operations.
