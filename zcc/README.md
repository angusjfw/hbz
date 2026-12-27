# zcc

Type part of a command, or say what you want, and press Ctrl-G. A suggestion appears as ghost text
in your zsh prompt.

![demo](demo.svg)

It knows what you have been doing: recent commands and their errors, the files around you, your
history, and what the agent in the next tmux pane just said. When that isn't enough it looks things
up, so "run this app" reads the project to find out how.

## Setup

Needs zsh, Rust to build, and one of the [models](#models) below. By default that is Claude Haiku
through the `claude` program and its login. tmux is optional.

```sh
make zcc    # in the hbz folder: builds it and installs ~/.local/bin/zcc
```

Then add this to the end of `~/.zshrc`, after any plugins:

```sh
command -v zcc >/dev/null && eval "$(zcc init zsh)"
```

## Keys

| Key | While it is on |
|---|---|
| Ctrl-G | Turn it on or off. It is off again for each new line. |
| Ctrl-B | Toggle deep mode (`✧`, uses `models.deep`); works even when off. |
| Tab | Take the suggestion. It replaces the line and doesn't run it. |
| Up, Down | Go through the other suggestions. Up past the last one asks for more (using `models.deep` when `deep_on_more` is on). |
| Enter | Run what you typed, never the ghost text. |

Keep typing while it is on and it asks again after each pause. When it is off, or has nothing to
suggest, Tab, Up and Down do what they always did.

## Models

Settings go in `~/.config/zcc/config.toml`. Models are written `provider/model`, one for each job:

```toml
[models]
suggest = "claude/claude-haiku-5-5"
lookup = "claude/claude-haiku-5-5"   # answers after looking something up
deep = "claude/claude-haiku-5-5"     # deep mode, `more`, and background refine
notes = "claude/claude-haiku-5-5"    # writes notes, in the background
```

| Provider | Uses |
|---|---|
| `claude` | the `claude` program and its login; a suggestion takes 2 to 3 seconds |
| `anthropic` | the Claude API, with `ANTHROPIC_API_KEY` or a login from `ant auth login` |
| `ollama` | Ollama on this machine |
| `openai` | OpenAI chat completions, with `OPENAI_API_KEY` |

Add others, or change these, by name:

```toml
[providers.cloud]                  # then "cloud/<model>"
kind = "ollama"
url = "https://ollama.com"
key_env = "OLLAMA_API_KEY"         # the variable that holds the key, not the key

[providers.compat]                 # any OpenAI-compatible endpoint (e.g. Ollama /v1, DeepSeek)
kind = "openai"
url = "http://127.0.0.1:11434/v1"
reasoning_effort = "none"

[providers.mine]                   # any program: prompt on stdin, reply on stdout
kind = "command"
argv = ["my-model", "--quiet"]
```

`claude` and `anthropic` providers also take `effort` (default `"low"`). `ollama` takes `think`
(default `false`), and `openai` takes an optional `reasoning_effort`.

## Settings

The defaults:

```toml
toggle_key = "^G"         # in bindkey notation
deep_key = "^B"           # toggle deep mode; empty disables
deep_on_more = true       # escalate to models.deep on Up past the last suggestion
deep_background = false   # also run models.deep in the background and append new suggestions
delay_ms = 400            # how long a pause counts as asking
suggestions = 3           # the most to show at once
timeout_ms = 15000
ghost_style = "fg=8"      # zsh highlight styles
note_style = "fg=6"

[context]                 # what it may use
directories = "ask"       # ask, allow or deny
other_panes = "ask"
global_history = "ask"
own_history = true        # lines it was used for
current_pane = true       # text on screen, and recent commands
git = true
notes = true
lookups = true            # let the model look things up

[record]                  # what it may keep
history = true
notes = true
log = true
cost = true               # daily totals, for `zcc cost`
```

Open a new shell after changing the keys, styles or delay.

## Notes

If you run something other than what it suggested, and do so again, it writes itself a note, such as
"use fd, not find". Add your own for what it can't see:

```sh
zcc notes                                             # list them, with where each came from
zcc notes add "use pnpm in JavaScript projects"
zcc notes add --here "staging is on port 5433"        # this repository only
zcc notes edit 3 "..."
zcc notes rm 3
```

## Cost

`zcc cost` shows the requests, tokens and cost for today, the last 7 and 30 days, and since it began.
`--json` has every day and model.

- The cost comes from `claude`, at API prices. On a subscription you aren't charged it, but it does
  count towards your limits. The other providers don't report one, so they show tokens only.
- A request you stop by typing more is counted, but what it used isn't known.
- These are totals, with nothing about the lines, so turning recording off doesn't affect them.
  `cost = false` does. The evals aren't included.

## Privacy

What you type and the context go to the model you chose, and nowhere else. When you turn it on, that
includes the text in the current pane and the last few commands, without asking; `current_pane = false`
stops it.

- **It asks first** before it reads a directory, your other panes or your full history. Answer for
  one line, always, or never. A directory covers everything below it and, in git, every worktree.
  `zcc permissions` lists your answers, and `set` and `forget` change them.
- **Secrets are removed** from everything it sends or stores: known kinds of token, passwords in
  commands and URLs, and the values of variables such as `*_TOKEN`. This works by pattern, so it can
  miss an unusual one. `.env` and key files are never read.
- **History is searched, not sent.** Only the matching lines go.
- **It records only lines you used it for**: a history, corrections and a debug log, in
  `~/.local/state/zcc`. The log has what was looked up, not what it said. Turn it off before you run
  a line and that line isn't recorded. Nor is one that starts with a space.

```sh
zcc recording off              # nothing from this directory; add --session for this shell instead
zcc log                        # what was asked, suggested and run
zcc history clear              # delete the history and the log
```

## How it works

`zcc init zsh` prints [shell/init.zsh](shell/init.zsh), which draws the ghost text and borrows Tab, Up
and Down while it is on. Each request runs `zcc suggest`, and typing more stops it. There is no
daemon.

The context is gathered once for each line and resent unchanged, with what was typed, suggested and
looked up since. The model replies with commands, a sentence, or things to look up: a file, a
directory, history, a pane or a manual page. Lookups only read, and each one checks permission.

## Tests and evals

```sh
make zcc-test    # no model: real zsh and tmux, with a scripted model and a local server
make zcc-eval    # real models: how often they get to the right command
```

The tests need tmux, fzf, zsh-vi-mode, pure and zsh-history-substring-search. `tests/try.py` opens a
shell to try the keys in, with canned replies.

The evals run each case in [evals/cases](evals/cases) on the models in your config. Where it is safe,
they run the suggested command in a sandbox (`sandbox-exec` on macOS, `bwrap` on Linux) and check the result. Run them after changing the
prompt, the context or a model, not on every commit. `evals/run.py --help` has the options, such as
trying another model or turning off one kind of context.
