# amx reference

Formats and states behind `amx` and its skills. Change files only through
`amx`; this page is for reading them. Print it with `amx reference`.

## Paths

Under `~/.local/state/amx/`:

- `sessions.md`: the registry.
- `snapshots/<id>.txt`: pane captures from shutdown or wrap.
- `resume/<id>.md`: resume_state from shutdown.
- `checkpoints/<id>.md`: rolling resume_state refreshed automatically on
  spawn, identify, rebuild and hooks (or on demand via `amx checkpoint [id]`);
  `amx checkpoint --adopt [id]` turns a crashed/dead entry's checkpoint into
  its `resume_state` for `amx rebuild`.
- `briefs/<name>.md`: spawn briefs.
- `.last-writer`: pane id of the last `amx reg` writer.
- `session-log.jsonl`: one line per agent session start and end (from the
  hooks) and per removed entry (from `amx wrap` and `amx reg rm`, with the
  entry's fields). Removed records carry the `amx wrap --notes` reason in
  their top-level `notes`, separate from the entry's accumulated `fields.notes`.
  The record of everything that ran.
- `hook-errors.log`: anything that went wrong inside `amx hook`.

## Registry

```markdown
# Sessions

manager: amx:1.0 harness=claude

## eng-1234-payment-bug
harness: claude
ticket: ENG-1234
tmux_session: eng-1234-payment-bug
cwd: ~/code/repo/_wt/eng-1234
worktree: ~/code/repo/_wt/eng-1234
branch: fix/eng-1234
model: opus
effort: high
started: 2026-04-29 14:00
last_touched: 2026-04-29 16:20
resumed_session_id: 7f1c9e02-4b6a-4d51-9f83-2ac0be7d5511
worker: c40b8d17-9e22-4a76-bb31-6e5f0d92a418 harness=pi cwd=~/code/repo/_wt/eng-1240 label=api
notes: ~/code/journal/2026-04-29-eng-1234.md
```

Header lines (before the first `## `):

- `manager: <tmux address> harness=<h>`: one per running manager. The
  harness describes its runtime, not which workers it may manage.

Entry fields (all optional; unknown fields and prose are kept):

- `harness`: the primary/default harness: `claude`, `pi`, `codex`, `agy` or
  `command`. Absent means `claude` for legacy records; new spawns use the
  manager's own harness. It does not restrict other panes.
- `command`: the shell command for a generic session. Restarted as written
  by `/bin/sh`; no agent session ID or conversation-resume semantics.
- `auto`: `true` on an entry the session hooks created. It goes away on
  `amx track`, pause, shutdown or attachment of another managed pane.
  An auto entry is removed when its primary exits only if no other panes
  or worker records remain.
- `tmux_session`: the tmux session, normally equal to the entry id.
  Present iff the session is alive.
- `cwd`, `worktree`, `branch`, `ticket`.
- `model`, `effort`: the spawn choice. For pi, `effort` is the thinking
  level. Agent spawns (including `--into`) refuse without both;
  `default` leaves that one to the harness's configured default and is
  not recorded. The refusal lists the harness's choices.
- `agent_args`: JSON array of explicit extra CLI arguments for the primary
  agent, passed with repeatable `spawn --agent-arg=ARG` and merged with any
  machine-local defaults from `~/.config/amx/agent-args.<harness>` (one line
  of shell-split flags each, `#` comments ignored; opt out per spawn with
  `--no-default-agent-args`, or override the config directory with
  `AMX_CONFIG_DIR`). For example, `--agent-arg=--session-control` opts into
  pi's separately installed messaging extension, and `--server` in
  `agent-args.agy` attaches every spawned `agy` pane to a machine's shared
  local CLI server. `spawn --mcp NAME` (Claude, repeatable) adds
  `--mcp-config=~/.claude/mcp/NAME.json` here, for an MCP server that isn't
  loaded by default, such as chrome-devtools. Like the rest of `agent_args`,
  resolved defaults are reapplied on resume without duplication. Commands and
  arguments are stored as plaintext; do not put credentials in them.
- `started`, `last_touched`, `shutdown`, `paused`: timestamps. Always set
  from the clock (`k=now` / `k=today`), never typed.
- `resumed_session_id`: the primary agent's session id, never truncated.
  The primary starts in the first window's pane 0; managed panes retain
  their roles across renumbering and rebuilds. Assigned at spawn for
  Claude/pi; discovered from hooks or native identity for agy and Codex. Absent for generic commands and while
  an agent's native identity is unknown.
- `worker`: repeatable, one per agent pane beyond the primary:
  `<session-id> harness=<h> cwd=<path> [label=<name>] [model=<m>]
  [effort=<e>] [agent_args=<JSON>]`. Values use shell quoting when needed.
  Identity is `(harness, session-id)`; the same native ID in another
  harness is distinct. Legacy lines without `harness` inherit the entry's
  harness and are upgraded when refreshed, not by a bulk migration.
  Labels are unique within the entry. No window or pane position; those
  renumber. Command panes have no worker ID; their commands and labels
  live in pane metadata and resume_state.
  `amx reg worker add <entry> <sid> harness=<h> ...` upserts that identity.
  `amx reg worker drop <entry> <sid> --harness <h>` removes only that
  harness's worker; omitting the harness is rejected if ambiguous.
  Unresolved panes and labelled recovery shells can retain last-known
  records. These preserve recovery data, not proof of a current ID:
  consult `amx panes` or `amx resolve` before resuming or messaging.
- `snapshot`, `resume_state`: paths written at shutdown or wrap.
- `resume_target`: expected resume date, free-form.
- `reopen`: a tag set by `amx shutdown <id> --tag <tag>`, so a set shut
  down together (before a reboot, say) comes back with
  `amx rebuild --tag <tag>` without older shut-down entries. Rebuild
  clears it; an entry that fails keeps it, so rerunning retries just those.
- `wrap_requested`: only on entries from before workers wrapped
  themselves; the wrap is unfinished.
- `notes`: text, or a path to a notes file.

## States

Derived from which fields are present:

| State | Fields |
|---|---|
| active | `tmux_session` |
| paused | `tmux_session` + `paused` (tmux option `@amx_paused` set too) |
| shutdown | no `tmux_session`; `shutdown` + `resume_state`; agent IDs recorded when known |
| wrap requested (old) | no `tmux_session`; `wrap_requested: true` |

Any state can also carry `auto`. `amx ls` prints the state per entry
(`-a` includes auto ones). Its columns are id, primary harness, state,
busy, ticket, cwd and member harnesses. Busy is the session-level
agent state; `+working` means some pane is mid-turn behind a
higher-ranked state such as `needs_input`. `--harness` matches any recorded
member, including pane metadata and saved resume_state when available.
A wrapped entry is gone from the registry and
kept in the session log; `amx log --removed [id]` shows how it went and
the wrap notes recorded at removal.

## Who writes what

- A primary session-start hook can create an auto entry; a secondary
  event alone never invents its parent's harness. Hooks record each
  agent's session id as it starts, and remove auto entries (and worker lines) as agents
  exit. They never touch a shared session: one tmux auto-named (a bare
  number) or one a manager runs in.
- The primary worker owns the container's lifecycle. Secondary workers
  share its entry; finishing one does not finish the container. Pause,
  shutdown and wrap affect the whole entry, regardless of harness.
  Shutdown/wrap from a secondary pane require `--whole-session`, only
  after the user explicitly agrees to affect the entire container.
  Both refuse while any other agent pane in the session is `working` or
  `needs_input`, naming each one; `--force` overrides, after looking at
  the panes. Hook-fed panes (Claude, agy, and pi with its status integration)
  have a busy state; Codex panes are not checked.
  A manager targeting another session is not subject to that caller guard.
- The manager owns the header, spawn and cold resume.
- `spawn`, including `--into` panes, refuses when free memory is under
  `AMX_MIN_FREE_GB` (default 6). That's the free percentage `memory_pressure`
  reports on macOS, or `MemAvailable` on Linux. `--force` skips the check.
- Coordination skills add and drop `worker:` lines on the entry of the
  session they run in (`amx spawn --into`, `amx reg worker drop`).

## Pane identity and routing

`amx resolve <entry-or-worker-name-or-%pane-id> --json` returns `name`,
`pane_id`, `tmux_session`, `address`, `entry`, `entry_harness`, `harness`,
`session_id`, `cwd`, `primary`, `label`, `model`, `effort`, `agent_args`
(an array), `dead`, `harness_conflict` and `state` (the pane's
agent-status state, or null). It does not send input; `amx msg` does.

The primary's name is the entry id; a labelled worker's is
`<entry>-<label>`. Unlabelled or unregistered panes use their explicit
`%pane-id`. Concatenated names can collide across entries; resolution
rejects ambiguity and lists pane IDs rather than choosing a target.
These are amx addresses, not promises about native messaging aliases.

`amx whoami --json` exposes the same pane-local identity, retaining
`pane` and `session` as aliases for `pane_id` and `tmux_session`.
`harness` describes this pane; `entry_harness` is the primary/default.
Command/shell panes report `harness=command`, not a chat capability.
Socket availability, drafts and readiness must be checked at delivery.

Managed panes carry `@amx_harness`, `@amx_session_id`, `@amx_label`,
`@amx_primary`, `@amx_model`, `@amx_effort`, `@amx_agent_args`,
`@amx_command` and `@amx_launch_cwd`. Names are derived from the current
registry, so a renamed entry does not leave a stale cached amx address.

## Messaging

Same-harness sessions use their native tools: `SendMessage` between
Claude Code sessions, `send_to_session` between pi sessions running the
session-control extension. `amx msg` is for everything else. It needs
no manager and no registry entry on either side.

```
amx msg TARGET (TEXT | --file F) [--via auto|socket|pane] [--steer]
        [--wait SECS] [--from SENDER] [--force]
```

TARGET is anything `amx resolve` accepts. The route:

- pi target whose `~/.pi/session-control/<session_id>.sock` answers:
  the socket (`follow_up`; `--steer` interrupts the current turn).
- Any other chat agent (Claude, Codex, agy, pi without a socket): typed into
  the pane. A bracketed paste, Escape if the pane shows vim INSERT mode,
  then Enter.
- `--via socket` or `--via pane` forces a route; a forced route that
  can't work is refused, never swapped.

Typed messages start with `[from <name> (<harness>, <%pane>); reply: amx
msg <name> "..."]` (or `[from <sender>; reply: amx msg <sender> "..."]` when
called from outside tmux with `--from <sender>`, e.g. `host:session`). Over
the socket from pi, a `<sender_info>` tag lets pi reply natively.

Success prints `delivered via=<socket|pane> target=<name> pane=<%id>
verified=<yes|no>` and exits 0. `verified=no` means the box didn't read
empty afterwards (always, for Codex); look at the pane. A refusal prints
`refused <reason>: <detail>` to stderr and exits 1; nothing was sent.
Other errors exit 2.

| reason | meaning | what to do |
| --- | --- | --- |
| `native` | same harness, native tool reaches it | use the named tool; `--via pane` if it holds the message |
| `busy` | the target is working | retry later or `--wait SECS`; `--force` only if the pane shows it idle (an interrupt leaves `working` stale) |
| `needs-input` | a permission prompt or question is up | tell the user; never forced |
| `draft` | unsent text in the target's box | ask the user; never forced |
| `box-unknown` | no box on screen, the pane is in tmux copy mode, or no reader (Codex) | look at the pane; `--force` only when there's no reader and nobody is typing there |
| `state-unknown` | no busy state (no status integration) | look at the pane; `--force` if it's idle |
| `no-socket` | `--via socket` without a live socket | drop `--via`, or start pi with `--session-control` |
| `command` | not a chat agent | use tmux-interaction deliberately |
| `dead`, `unresolved`, `ambiguous`, `self` | no usable target | check the name; use a `%pane` ID |

Never `--force` into a pane the user may be typing in. Senders to one pane
take turns: checks and typing run under a per-pane lock in the state dir.

## resume_state

```markdown
# Resume state: eng-1234

shutdown: 2026-05-22 18:00
harness: claude

## window 1: eng-1234
layout: 5fe4,200x50,0,0,0

### pane 0
cwd: /home/me/code/repo/_wt/eng-1234
command: claude --effort high --resume 7f1c9e02-…
harness: claude
session_id: 7f1c9e02-…

### pane 1
cwd: /home/me/code/repo
command: yarn dev | tee dev.log
harness: command
shell: zsh
```

- One `## window <n>: <name>` block per window, in order, with `layout:`.
- One `### pane <n>` block per pane: `cwd:`, `primary:` (`true`/`false`),
  `command:` (empty for an idle shell), and on agent panes `harness:`,
  `session_id:`, `label:` plus recorded `model:`, `effort:` and `agent_args:`.
  Legacy files without `primary:` use the first pane of the first window.
  Managed command panes retain their launch cwd even if the process
  changes directory. `shell:` marks a command typed into a shell rather
  than launched by amx.
- Old files use `claude_session_id:`; it reads as `session_id:` with
  harness `claude`.
- Any other `## ` section is prose for the reader.
- `amx rebuild` builds agent panes' commands from `session_id`, `harness`
  and per-pane model/effort/extra arguments, and replays other panes' `command:`
  as written (`--defer-commands` leaves non-`autorun` managed command panes
  typed at a shell prompt instead of executing them, for unattended boot
  restores). `amx shutdown --keep-auto` preserves `auto: true` across
  shutdown/rebuild cycles such as VM auto-stop. Native resume restores models
  for Claude, pi and Codex; agy `--resume` falls back to `settings.json`, so
  amx replays both model and effort for agy panes (and effort and explicit
  extra arguments for Claude/Codex, including secondary agents).
  A declared agent command without `session_id` is rejected, not silently
  treated as a generic restart. Leave its command empty for a shell if
  the native ID cannot be recovered; fresh agent starts are explicit.
  Its label and role survive as a shell, not as a chat target.
- Without a resume_state, the one-pane fallback is allowed only when no
  workers are recorded. If workers exist, recover their per-pane state
  first; rebuild refuses to discard their recovery pointers.

## Harness capabilities

| Harness | Launch identity | Cold resume |
| --- | --- | --- |
| `claude` | Native `--session-id` | Native `--resume` |
| `pi` | Native `--session-id` | Exact saved project session; missing transcript is an error |
| `codex` | Native terminal title, resolved to a full ID | Native `codex resume <id>` |
| `agy` | `SessionStart` hook (`conversationId`) or `--resume`/`--conversation` argv | Native `agy [--model <m>] [--effort <e>] --resume <id>` |
| `command` | None | Restart the recorded shell command |

Core management requires Python 3 and tmux, not agent hooks, skills or
extensions. Optional hooks add auto-registration and session-switch
tracking; optional status integrations add busy state and notifications.
CLI-specific flags, identity and resume behavior live in the built-in
harness adapter functions. Other CLIs can use `command` without an adapter:

```bash
amx spawn --id server --cwd /path/to/project --command 'make dev'
amx spawn --into task --label logs --command 'tail -f app.log'
amx spawn --harness codex --id review --cwd /path/to/project --model default --effort high
```

A session can contain any mix of supported agents and generic commands.
Use `--into <session> --harness <h> --label <label>` for an agent split;
add `--window <name>` for a new window in that same session. Without an
explicit harness, `--into` uses the entry's default. A requested split
must belong to the requested session. Never replace a requested pane or
window with a separate session or unmanaged launch without agreement.

Generic panes' labels and exact commands survive shutdown.
Commands run with the launch environment; amx does not snapshot secrets
or arbitrary environment variables. Restarting a command may repeat its
side effects. Review the recorded command before rebuilding.

For a shell running a command, shutdown records the line as typed, which
the zsh preexec hook in `zsh/.zshrc` keeps in the pane option
`@amx_shell_cmd`. Without it (another shell, or one started before the
hook) it falls back to the child's argv, which loses the rest of a
pipeline and is rewritten by exec wrappers (`mix` shows as `beam.smp`).
Rebuild brings such a pane back as a shell with the command typed at the
prompt and runs it only if it matches a regex in `~/.config/amx/autorun`
(one per line, `#` comments). Without that file only viewers rerun: vim,
less, more, man, tail, top, htop.

A secondary command pane whose command exits during rebuild is left as a
shell with the command typed, and rebuild warns rather than failing.
A failing agent pane, or a command session's primary command, still
aborts the rebuild and kills the half-built session.

### Codex identity

amx sets Codex's native `tui.terminal_title=["session-id"]` for its own
launches and resumes. This changes the pane title, not saved Codex config.
A full UUID is accepted directly. A truncated native UUID prefix must
resolve to exactly one full ID in Codex's local thread index or rollout
metadata for the same cwd (or match a recorded full resume ID). amx never
chooses the newest session or copies an ID out of conversation text.

An empty thread may not be persisted yet. Startup still reports the
command as running, but prints `session_id=unknown`. Once Codex has saved
the thread, `amx identify <id>` records its native ID; shutdown also
records it automatically. Unknown IDs block normal shutdown. A native ID
is not proof of saved conversation history: an empty renamed thread can
have an index entry but no history to resume. If a CLI
version, remote server or storage override prevents native discovery,
bind the full ID explicitly with
`amx identify <entry> --pane <pane-id> --session-id <full-native-id>`.
This updates the pane-bound identity and registry together, including for
additional workers. Do not infer it from another session in the same directory.

Discovery reads `CODEX_HOME` (default `~/.codex`), `CODEX_SQLITE_HOME` when
set, local `state_*.sqlite` thread indexes and JSONL rollout metadata.
`amx transcripts codex <cwd>` searches local JSONL rollouts; other native
storage formats may require Codex's own session browser. Native IDs and
stored transcripts are separate capabilities.

### Antigravity CLI (`agy`) identity

`agy` assigns its own UUID conversation ID; there is no `--session-id` or
`--name` flag. With a brief (`-i`), `SessionStart` fires immediately and
`amx hook --harness agy` records `conversationId` before startup observation
finishes. When `agy` attaches to a shared local server (`--server` /
`sharedServer: "attach"`, such as an `agy remote-control` daemon running under
`systemd` outside `tmux`), hooks and `run_command` execute in the daemon's
environment without `$TMUX` or `$TMUX_PANE`: `amx hook` binds initial
`SessionStart` to a unique pending `@amx_harness=agy` pane in the matching
`cwd` (ignoring unmanaged app-only conversations), and subsequent `amx` and
`agent-status` calls resolve the pane by exact UUID from
`ANTIGRAVITY_CONVERSATION_ID` / `conversationId` against `@amx_session_id`.
On a blank launch, `agy` creates the conversation lazily on the first prompt,
so startup prints `session_id=unknown` until then (and a workspace trust
dialog also holds hooks back until confirmed). `--resume` does not fire
`SessionStart`; `amx` reads the ID from pane metadata or
`--resume`/`--conversation`/`-r` argv, and replays both `--model` and
`--effort` on resume because `agy --resume` otherwise falls back to
`settings.json`.

Subagent hooks are ignored when `ANTIGRAVITY_ROOT_CONVERSATION_ID` differs
from `conversationId` or `conversation_summaries.db` marks the conversation
as non-top-level. `amx hook --harness agy` always prints `{}` on stdout.
`agy` has no `SessionEnd` hook, so auto-registered entries are tidied with
`amx reconcile` or `amx reg rm`.

`amx transcripts agy <cwd>` queries
`$ANTIGRAVITY_APP_DATA_DIR/conversation_summaries.db` (default
`~/.gemini/antigravity-cli`) read-only for top-level conversations whose
`workspace_uris` match `cwd`, returning existing
`brain/<id>/.system_generated/logs/transcript.jsonl` files.

`amx watch --once` prints the first non-ignored `changed writer=...` line
and exits 0, so a manager without a streaming monitor tool can run it as a
background command and re-arm on each wakeup.

## Startup observation

`amx spawn` runs the command under tmux with `remain-on-exit`. A generic
command runs directly; an agent runs under a small `sh` that outlives it.
It observes the same live pane process for two seconds before reporting
`startup=running (readiness not verified)`, then marks the pane
`@amx_started`. This is not proof that login, model loading or agent
initialization has finished. An exit before the mark leaves the pane dead
with its status; `amx reconcile` reports retained exited panes.

An agent that exits after the mark (`/exit`, a crash) turns its pane into
the user's login shell, printing a non-zero status and
`resume: <command>`. The pane keeps its id and `@amx_*` options, so
resuming there keeps its role, label and settings. The wrapper exports
the command as `AMX_RESUME`; a shell can type it at the prompt (this
repo's zshrc does, with `print -z`). `amx resume-line [pane]` prints it
from the pane's current identity.

An early exit (including status 0), missing pane or observation timeout
returns exit 3. The registry entry and any surviving pane are retained for
inspection. This applies to both new sessions and `spawn --into`.
Rebuild failure leaves the entry shut down and removes the partial tmux
session; its output is captured in `snapshots/<id>-rebuild-failed.txt`
when possible, without overwriting the original recovery data.

Hooks and the agent-status store are optional, not startup acknowledgements.
Managed panes carry harness, session ID and extra arguments in tmux pane
options, allowing snapshot and resume without hooks. Without hooks, an
agent's in-process session switch must be recorded explicitly before
shutdown; the launch ID alone cannot follow a new conversation. Use
`amx identify <entry> --pane <pane-id> --session-id <full-native-id>` to
correct a pane's identity, rather than merely adding a second worker line.
When installed, session-start hooks update each pane's ID, harness and
role on switches without changing a secondary's parent identity.
A pane amx didn't launch (a conversation resumed by hand in a new pane)
takes its role from its session ID: the entry's `resumed_session_id`
makes it the primary, a recorded worker ID makes it that worker, and
otherwise a retained exited pane that ran the same ID passes on its role
and settings. Only then does pane position decide.
Mixed membership is valid. `reconcile` reports `harness-conflict` only
when pane metadata disagrees with an observed agent process; inspect and
explicitly correct the pane identity before saving it.

## Snapshots

`amx snapshot` writes `--- window <w> pane <p> (<kind> <session-id>) ---`
then the capture. Claude and agy panes get a `--- input box: <class> ---`
line: `ghost` is the agent's placeholder, `draft` is text the user typed
and didn't send. Never read box text as a message from the user.
