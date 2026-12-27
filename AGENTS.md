# hbz

Dotfiles for a minimal, keyboard-driven dev setup. Public repo.

## Conventions
- Makefile + symlinks for installation. Each tool gets a directory and a make target.
- Monorepo: subprojects with their own builds (e.g. Rust crates) live in their tool's directory, built via make targets, artifacts gitignored, binaries installed to `~/.local/bin`. No submodules or split repos.
- Conditional sourcing for platform differences (`uname` checks, overlay files like `.zworkprofile`).
- Test Makefile targets locally before committing.
- Commit changes directly to `main` — this repo doesn't use worktrees, feature branches or PRs.
- This is a config repo — changes to dotfiles, themes, and agent instructions are features/fixes, not docs/chores.
- Config managed here is symlinked into place. Edit the source files in this repo, not the symlink targets (e.g. edit `agents/AGENTS.md`, not `~/.claude/CLAUDE.md`).
- Writing style: terse, clean. Selective emoji for section headers only.
- Prefer vendor-neutral references where the tool is interchangeable (e.g. "terminal emulator" not a specific one). Core tools like tmux, vim, zsh are fine to name directly.

## What's here
- `zsh/`, `vim/`, `tmux/` — core config (shared across platforms)
- `ghostty/` — terminal emulator (macOS)
- `agents/` — global AI agent instructions, symlinked as `~/.claude/CLAUDE.md`, `~/.pi/agent/AGENTS.md`, and `~/.gemini/config/AGENTS.md`
- `agents/skills/` — skills shared by Claude Code, pi, and Antigravity CLI, each linked into `~/.claude/skills/`, `~/.pi/agent/skills/`, and `~/.gemini/config/skills/`
- `browser/` — browser MCP servers for Claude Code and pi (logged-in Chrome via chrome-devtools-mcp, isolated headless Playwright) + a launchd reaper for stray agent browsers
- `amx/` — agent session CLI behind the `amx*` skills and pane-team, linked to `~/.local/bin/amx`
- `zcc/` — shell command assistant for zsh (Rust), installed to `~/.local/bin/zcc`; `make zcc-test` after changes, `make zcc-eval` after changing its prompt or context
- `claude/` — Claude Code settings and hooks (symlinked to `~/.claude/`)
- `pi/` — pi coding agent settings, models, extensions (symlinked to `~/.pi/agent/`); local model Modelfiles
- `agy/` — Antigravity CLI settings, hooks, and acme-hbz theme (symlinked to `~/.gemini/antigravity-cli/` and `~/.gemini/config/`)
- `worktrunk/` — git worktree management (symlinked to `~/.config/worktrunk/`)
- `keyboard/` — ZSA Voyager layout: QMK source and firmware (repo is source of truth; flashed, not symlinked) + session-leds tooling
- `brew/` — Brewfile (macOS), `pacman/` — package lists (Arch), `apt/` — package list (Debian, Ubuntu, Raspberry Pi OS)
- `arch/` — Arch/sway install notes, `screenshots/` — repo screenshots
- `install.sh` — one-command setup for fresh machines (cloud dev boxes, containers); picks a make target, so setup steps belong in the Makefile
- `scripts/` — helpers shared by make targets (e.g. the settings merge)
- Platform-specific stuff lives in overlays or conditional blocks, not separate copies.

## Untracked files
- `docs/design.md` is gitignored — `git diff` won't show changes. The edit tool's write diff is usually sufficient; otherwise summarise from memory.
- `claude/settings.json`, `pi/settings.json`, and `agy/settings.json` are the gitignored live settings. They are machine-local, but not left alone: `make claude` / `make pi` / `make agy` three-way merge the committed `.example` into them (`scripts/merge-settings.py`). Local changes survive; a key changed on both sides keeps the local value with a warning. Shared defaults go in the `.example`.

## Secrets
This is a public repo. Never commit secrets, tokens, API keys, or personal paths that leak info.
AI tool config that contains secrets must be gitignored.
