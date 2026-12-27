## hbz
Multiplatform, AI-enabled, keyboard-driven dev setup.

##### 🔧 Setup
Makefile symlinks config into place.

`make install` (Mac), `make arch`, `make wsl`, `make rpi`, `make debian`, or
`make common` for just the shared config.

`./install.sh` sets up a fresh machine in one command, with no questions: it installs
what `make` needs, then runs the target for the platform, or the targets you name. It's
for cloud dev boxes and containers, whose tools clone a dotfiles repo and run
`install.sh`.

Platform targets run common setup plus extras;
differences handled with conditional sourcing in shared files.

##### 📦 Common
`zsh/`, `vim/`, `tmux/`, `git/`, `vscode/` — shared across platforms.

`agents/`, `claude/`, `pi/`, `agy/` — AI tool config, symlinked to `~/.claude/`, `~/.pi/agent/`, and `~/.gemini/`. Skills in `agents/skills/` are shared across all three.

`zcc/` — command suggestions in zsh from an LLM, as ghost text.

##### 🍏 Mac
`ghostty/` terminal config. `brew/` for packages.

##### 🪟 WSL
`WindowsTerminal/` settings, auto-detected Windows username.

##### 🐧 Arch
`sway/`, `konsole/`, `mako/`, `wallpapers/`.
`arch/` — install notes. `pacman/` for package lists.

##### 🍓 Raspberry Pi
`rpi` — apt packages plus shell/editor/agent config for a headless Pi.
`apt/` for the package list.

##### 📡 Debian and Ubuntu
`debian` — the same package list plus the common setup, for a headless dev box.

##### ⌨️ Keyboard
`keyboard/` — ZSA Voyager layout (QMK source + firmware from Oryx).

##### 🌸 Themes
Acme-inspired light colour scheme. See `theme/palette`.
