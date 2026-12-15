# Workers on agent-deck

Every agent pane gets its own status, key and switch target on
agent-deck, shown under the tmux session it lives in. Today the session
is the only unit: workers spawned with `amx spawn --into` (or a Claude
started by hand in a split) fold into their session's aggregate state,
and the switcher can only take you to the session, not to the pane
that wants you.

## Model

The tree is containment only: session, then its agent panes. That is
what tmux reports and what amx acts on (switching, pause, shutdown and
rebuild are per session), so it never claims more than is true.

- Panes are equals. The primary keeps its amx role (it owns the
  session's lifecycle) but on the deck it is just the top row.
- No aggregation. A session row is a header with no state or LED of
  its own; each pane has its own. A session with one agent pane
  renders as a single row, as now.
- Who spawned whom is a label, not a parent. `amx spawn` records
  `spawned_by=<name>` on the worker, a fact about an event rather than
  a claim of ongoing ownership, and the switcher shows it dimly
  (`api-review ← api`). Managers can be swapped or run side by side,
  anyone messages anyone, and a spawner can exit before its children,
  so nesting by spawner would assert structure nothing enforces.
- Managers get a badge, from the registry's `manager:` header, not a
  root position.
- Command panes (servers, log tails) stay off the deck.

## Bug to fix first

`agent-status` decides which tracked agents are still alive from
`pane_current_command`, matched against `claude|node|pi|<version>`.
amx runs agents under `/bin/sh`, so tmux reports `bash` for every amx
pane. On each hook, `apply_event` drops every other tracked agent whose
pane doesn't look like one, so in a session with two amx agents each
event wipes the sibling's state. The `SessionEnd` "others still
running" check has the same blind spot. agent-deck already solved this
(7c90036): look for an agent among the pane process's direct children.
Port that check to the CLI, in its own commit.

## Store

One file per tmux session stays. The per-agent map gains what a row
needs:

```json
{"tmux_session": "eng-1234", "slot": 1, "label": "eng-1234",
 "state": "needs_input",
 "claudes": {
   "<sid>": {"state": "working", "pane_id": "%3",
             "name": "eng-1234", "slot": 1},
   "<sid>": {"state": "needs_input", "pane_id": "%7",
             "name": "eng-1234-api", "slot": 9,
             "spawned_by": "eng-1234"}}}
```

- The top-level `state` and `slot` are kept for old readers (a stale
  daemon mid-rollout, `amx ls`'s busy column) and mean what they do
  now. The new daemon reads the per-pane fields.
- `name` is a pane's stable identity across rebuilds, where pane ids
  change. It comes from a neutral pane option, `@agent_name`, that amx
  sets in `start_pane` before launching. Unset (a hand-started pane),
  the session's first agent pane takes the session name, so a plain
  single-agent session keeps its key exactly as today, and any other
  pane is named by its pane id. agent-status still reads nothing of
  amx's.
- `spawned_by` likewise comes from a pane option, `@agent_spawned_by`.
- Slots belong to names. The primary's name is the entry id, which is
  the session name, so existing slot memory carries over and current
  keys don't shuffle.
- `start`/`unstart` work per pane: a worker launched into a session
  that already has an entry is listed as `starting`, and taken back if
  it exits before a hook.
- `demote` takes a pane: `done` clears when that pane is the active
  pane of a focused client, not merely when its session is focused.
- Codex panes report no hooks. amx lists them (only it knows they're
  agents) and they show with no state, grey, still switchable.

### Slots when the board fills

33 keys. Every agent pane gets one while they last. When none are
free, a session's first pane still gets a key ahead of later workers;
those become switcher-only rows, reachable by arrows. A worker never
pushes a session's first pane off the board.

## Switching to a pane

A pane target is `switch-client` to the session, then `select-window`
and `select-pane`. `input::switch` confirms the client's session
today; for a pane it also confirms the client's active pane. Whether
`switch-client -t %id` alone does all three on tmux 3.8 gets tested
before it's relied on. `agent-deck switch <session|%pane>` takes
either.

## Switcher

Sessions in tmux creation order, each a header (manager badge where it
applies) with its panes beneath in window then pane order. Each pane
row has its own dot, label (the worker label, not the full name),
`spawned_by` hint and key. Toasts name the pane.

## amx

- `start_pane` sets `@agent_name` (the entry id for the primary,
  `<entry>-<label>` for a worker) and, on `spawn --into`,
  `@agent_spawned_by` from the caller's `amx whoami` name. The
  registry's worker line records `spawned_by` too, so rebuild restores
  it.
- `shutdown` parks every member name, not just the session; `wrap` and
  `reg worker drop` clear the worker's name.
- `amx ls` prints workers as indented rows under their entry with
  their own state, so the terminal reads like the deck.

## Testing

`agent-status` honours `AGENT_STATUS_DIR` (amx already passes
`AMX_AGENT_STATUS_DIR` through) and the Rust `config::state_dir()` the
same, so tests never touch the live store. Edits to `agent-status`
reach every running session's hooks at once, so each change is checked
against a scratch store and a scratch tmux session with two agent
panes before it lands. Restarting the daemon repaints the board live;
that happens once, at the end.
