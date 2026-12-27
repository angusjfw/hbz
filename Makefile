DIR=$(shell pwd)
N_PREFIX ?= $(HOME)/.n
WT_VERSION ?= 0.80.0

.PHONY: install mac arch wsl common zsh vim nvim tmux ghostty ai claude agy browser worktrunk npm pi brew brew-check git vscode macos-defaults z dircolors sway konsole mako wallpapers session-leds agent-deck agent-deck-windows agent-deck-daemon apt node rpi debian firmware zcc zcc-test zcc-eval help

install: mac ## Default target: full macOS install

help: ## List the documented targets
	@grep -hE '^[a-zA-Z0-9_-]+:.*## ' $(MAKEFILE_LIST) | sort | awk 'BEGIN{FS=":.*## "}{printf "  %-14s %s\n", $$1, $$2}'

mac: brew common ghostty macos-defaults agent-deck ## Full macOS setup (brew + common + ghostty + defaults)

arch: pkg common z dircolors sway mako konsole wallpapers ## Full Arch/sway setup

wsl: common ## WSL setup (common + Windows Terminal settings)
	@# Windows Terminal can't follow a WSL symlink here and rewrites the file
	@# on save, so copy the source config into place instead.
	install -m 644 ${DIR}/WindowsTerminal/settings.json \
	  /mnt/c/Users/$$(cmd.exe /c echo %USERNAME% 2>/dev/null | tr -d '\r')/AppData/Local/Packages/Microsoft.WindowsTerminal_8wekyb3d8bbwe/LocalState/settings.json

common: zsh vim nvim tmux ai worktrunk git vscode session-leds ## Cross-platform configs (shell, editor, tmux, ai, git)

brew: ## Install Homebrew bundle (+ work overlay if present)
	brew bundle --file=${DIR}/brew/Brewfile
	@test -f ${DIR}/brew/Brewfile.work && brew bundle --file=${DIR}/brew/Brewfile.work || true

brew-check: ## Diff installed packages against the Brewfile
	@echo "Installed but not in Brewfile:"
	@brew bundle cleanup --file=${DIR}/brew/Brewfile 2>/dev/null | grep -v "^Would\|^Run\|^$$" || echo "  (none)"
	@echo "\nIn Brewfile but not installed:"
	@brew bundle check --file=${DIR}/brew/Brewfile --verbose 2>/dev/null | grep "^→" | sed 's/→ /  /' || echo "  (none)"

pkg: ## Install Arch packages from pacman/pkglist.txt
	sudo pacman -Syu
	sudo pacman -S --needed - < pacman/pkglist.txt

zsh: ## Symlink zsh config + fetch history-substring-search
	ln -sf ${DIR}/zsh/.zshrc ~/.zshrc
	ln -sf ${DIR}/zsh/.zprofile ~/.zprofile
	curl -fLo ~/.zsh-history-substring-search.zsh \
	  https://raw.githubusercontent.com/zsh-users/zsh-history-substring-search/master/zsh-history-substring-search.zsh

vim: ## Symlink vim config + colorscheme, fetch vim-plug
	mkdir -p ~/.vim/colors
	ln -sf ${DIR}/vim/.vimrc ~/.vimrc
	ln -sf ${DIR}/vim/acme-hbz.vim ~/.vim/colors/acme-hbz.vim
	curl -fLo ~/.vim/autoload/plug.vim --create-dirs \
	  https://raw.githubusercontent.com/junegunn/vim-plug/master/plug.vim

nvim: ## Symlink nvim config (shares .vimrc) + fetch vim-plug
	mkdir -p ~/.config/nvim/colors
	ln -sf ${DIR}/vim/.vimrc ~/.config/nvim/init.vim
	ln -sf ${DIR}/vim/acme-hbz.vim ~/.config/nvim/colors/acme-hbz.vim
	curl -fLo ~/.local/share/nvim/site/autoload/plug.vim --create-dirs \
	  https://raw.githubusercontent.com/junegunn/vim-plug/master/plug.vim

z: ## Fetch the z.sh directory jumper
	mkdir -p ~/lib
	curl -fLo ~/lib/z.sh https://raw.githubusercontent.com/rupa/z/master/z.sh

git: ## Wire git/.gitconfig into the global include path
	git config --global include.path ${DIR}/git/.gitconfig

session-leds: ## Symlink the agent session status CLI into ~/.local/bin
	mkdir -p ~/.local/bin
	ln -sf ${DIR}/keyboard/session-leds/bin/agent-status ~/.local/bin/agent-status

agent-deck: ## Build + install the direct-HID session LED daemon (needs rust)
	cd ${DIR}/keyboard/session-leds/agent-deck && cargo build --release
	mkdir -p ~/.local/bin
	install -m 755 ${DIR}/keyboard/session-leds/agent-deck/target/release/agent-deck \
	  ~/.local/bin/agent-deck

agent-deck-windows: ## Cross-build + install the daemon as a native Windows binary (from WSL)
	cd ${DIR}/keyboard/session-leds/agent-deck && cargo build --release --target x86_64-pc-windows-gnu
	mkdir -p /mnt/c/Users/$$(cmd.exe /c echo %USERNAME% 2>/dev/null | tr -d '\r')/.local/bin
	@# the logon task that starts the daemon, registered here so a new machine
	@# needs no manual step (an existing task is kept as it is)
	@powershell.exe -NoProfile -ExecutionPolicy Bypass -File \
	  "$$(wslpath -w ${DIR}/keyboard/session-leds/windows/install-task.ps1)"
	@# Windows locks a running exe, so the logon task has to let go of the old
	@# one before install can replace it, and pick up the new one afterwards.
	@powershell.exe -NoProfile -Command \
	  "if (Get-ScheduledTask agent-deck -ErrorAction SilentlyContinue) { \
	     Stop-ScheduledTask agent-deck; \
	     while (Get-Process agent-deck -ErrorAction SilentlyContinue) { Start-Sleep -Milliseconds 200 } }"
	install -m 755 ${DIR}/keyboard/session-leds/agent-deck/target/x86_64-pc-windows-gnu/release/agent-deck.exe \
	  /mnt/c/Users/$$(cmd.exe /c echo %USERNAME% 2>/dev/null | tr -d '\r')/.local/bin/agent-deck.exe
	@powershell.exe -NoProfile -Command \
	  "if (Get-ScheduledTask agent-deck -ErrorAction SilentlyContinue) { Start-ScheduledTask agent-deck }"

agent-deck-daemon: agent-deck ## Install + start launchd agent for agent-deck (macOS)
	@# clear the retired agent-leds unit, on a machine that still carries it
	launchctl bootout gui/$$(id -u)/io.hbz.agent-leds 2>/dev/null || true
	rm -f ~/Library/LaunchAgents/io.hbz.agent-leds.plist ~/.local/bin/agent-leds
	sed "s|__HOME__|$$HOME|g" ${DIR}/keyboard/session-leds/launchd/io.hbz.agent-deck.plist \
	  > ~/Library/LaunchAgents/io.hbz.agent-deck.plist
	launchctl bootout gui/$$(id -u)/io.hbz.agent-deck 2>/dev/null || true
	@# bootout returns before the job is gone, so bootstrap has to wait it out
	@for i in 1 2 3 4 5 6 7 8 9 10; do \
	  launchctl bootstrap gui/$$(id -u) ~/Library/LaunchAgents/io.hbz.agent-deck.plist \
	    2>/dev/null && exit 0; \
	  sleep 0.5; \
	done; echo "could not bootstrap io.hbz.agent-deck" >&2; exit 1

zcc: ## Build + install the shell command assistant (needs rust)
	cd ${DIR}/zcc && cargo build --release
	mkdir -p ~/.local/bin
	install -m 755 ${DIR}/zcc/target/release/zcc ~/.local/bin/zcc

zcc-test: ## Test zcc, without a model
	cd ${DIR}/zcc && cargo test --quiet && cargo build --quiet && tests/run.py

zcc-eval: ## Run zcc's evals on the models in its config (costs tokens)
	cd ${DIR}/zcc && cargo build --release --quiet && evals/run.py

QMK_FORK ?= ~/dev/zsa-qmk

firmware: ## Build Voyager firmware from keyboard/voyager/src (needs qmk CLI + ZSA fork at QMK_FORK)
	ln -sfn ${DIR}/keyboard/voyager/src $(QMK_FORK)/keyboards/zsa/voyager/keymaps/hbz
ifeq ($(shell uname),Darwin)
	cd $(QMK_FORK) && PATH="$$(brew --prefix)/opt/arm-none-eabi-gcc@8/bin:$$(brew --prefix)/opt/arm-none-eabi-binutils/bin:$$PATH" \
	  qmk compile -kb zsa/voyager -km hbz
else
	cd $(QMK_FORK) && qmk compile -kb zsa/voyager -km hbz
endif
	cp $(QMK_FORK)/zsa_voyager_hbz.bin ${DIR}/keyboard/voyager/firmware/

vscode: ## Symlink VS Code settings (macOS or Linux path)
ifeq ($(shell uname),Darwin)
	mkdir -p ~/Library/Application\ Support/Code/User
	ln -sf ${DIR}/vscode/settings.json ~/Library/Application\ Support/Code/User/settings.json
else
	mkdir -p ~/.config/Code/User
	ln -sf ${DIR}/vscode/settings.json ~/.config/Code/User/settings.json
endif

tmux: ## Symlink tmux config, fetch tpm + resurrect/continuum plugins
	ln -sf ${DIR}/tmux/.tmux.conf ~/.tmux.conf
	@# tpm clones the rest itself, but resurrect and continuum are the
	@# crash-safety substrate claude-manager reads, so fetch them here
	@# and let `prefix+I` handle anything added to the conf later.
	mkdir -p ~/.tmux/plugins
	for p in tpm tmux-resurrect tmux-continuum; do \
	  [ -d ~/.tmux/plugins/$$p ] \
	    || git clone -q --depth 1 https://github.com/tmux-plugins/$$p ~/.tmux/plugins/$$p; \
	done
	@# custom save-command strategy — see the script for why the
	@# bundled `ps` one mis-saves Claude panes
	ln -sf ${DIR}/tmux/resurrect/save_command_strategies/pane-tty.sh \
	  ~/.tmux/plugins/tmux-resurrect/save_command_strategies/pane-tty.sh

ghostty: ## Symlink Ghostty config + acme-hbz theme
	mkdir -p ~/.config/ghostty/themes
	ln -sf ${DIR}/ghostty/config ~/.config/ghostty/config
	ln -sf ${DIR}/ghostty/acme-hbz ~/.config/ghostty/themes/acme-hbz

# Drop links in $(1) into this repo whose target is gone (renamed or removed here).
define prune-links
	for l in $(1)/*; do if [ -L "$$l" ] && [ ! -e "$$l" ]; then case "$$(readlink "$$l")" in ${DIR}/*) rm "$$l";; esac; fi; done
endef

# Shared agent skills, for Claude Code, pi, and agy alike: each subdir under agents/skills/
# becomes <dir>/<name>, and links to skills since removed here are dropped. amx goes
# on PATH for its skills, pane-team and the session hooks, and moves any state left
# from its claude-manager days.
define link-skills
	mkdir -p $(1) ~/.local/bin
	for d in ${DIR}/agents/skills/*/; do ln -sfn "$${d%/}" $(1)/; done
	$(call prune-links,$(1))
	@# install per-skill npm deps when present
	for d in ${DIR}/agents/skills/*; do \
	  if [ -f "$$d/scripts/package.json" ]; then \
	    (cd "$$d/scripts" && npm ci 2>/dev/null || npm install); \
	  fi; \
	done
	ln -sf ${DIR}/amx/amx ~/.local/bin/amx
	rm -f ~/.local/bin/cm
	~/.local/bin/amx migrate
endef

ai: claude pi agy browser ## Set up coding agents: Claude Code, pi, and Antigravity CLI

agy: ## Symlink Antigravity CLI config (instructions, settings, hooks, themes, skills)
	mkdir -p ~/.gemini/config/skills ~/.gemini/antigravity-cli/hooks ~/.gemini/antigravity-cli/themes
	ln -sf ${DIR}/agents/AGENTS.md ~/.gemini/config/AGENTS.md
	@# settings — live file is gitignored (agy and local edits write to it); three-way merge
	@# the committed baseline into it, so baseline changes land and local changes survive
	@${DIR}/scripts/merge-settings.py ${DIR}/agy/settings.json.example ${DIR}/agy/settings.json --target ~/.gemini/antigravity-cli/settings.json
	ln -sf ${DIR}/agy/settings.json ~/.gemini/antigravity-cli/settings.json
	ln -sf ${DIR}/agy/keybindings.json ~/.gemini/antigravity-cli/keybindings.json
	@# hooks + themes
	ln -sf ${DIR}/agy/hooks.json ~/.gemini/config/hooks.json
	for f in ${DIR}/agy/hooks/*; do ln -sf "$$f" ~/.gemini/antigravity-cli/hooks/; done
	$(call prune-links,~/.gemini/antigravity-cli/hooks)
	for f in ${DIR}/agy/themes/*; do ln -sf "$$f" ~/.gemini/antigravity-cli/themes/; done
	$(call prune-links,~/.gemini/antigravity-cli/themes)
	$(call link-skills,~/.gemini/config/skills)

claude: ## Symlink Claude Code config (instructions, settings, hooks, skills)
	@# instructions
	mkdir -p ~/.claude/hooks ~/.claude/skills
	ln -sf ${DIR}/agents/AGENTS.md ~/.claude/CLAUDE.md
	@# settings — live file is gitignored (Claude Code and local edits write to it); three-way merge
	@# the committed baseline into it, so baseline changes land and local changes survive
	@${DIR}/scripts/merge-settings.py ${DIR}/claude/settings.json.example ${DIR}/claude/settings.json --target ~/.claude/settings.json
	ln -sf ${DIR}/claude/settings.json ~/.claude/settings.json
	@# hooks
	for f in ${DIR}/claude/hooks/*; do ln -sf "$$f" ~/.claude/hooks/; done
	$(call link-skills,~/.claude/skills)
	@# external skills + tools
	curl -fsSL https://raw.githubusercontent.com/raine/git-surgeon/main/scripts/install.sh | bash
	git-surgeon install-skill --claude

browser: ## Browser MCPs: shared Playwright server under launchd, chrome-devtools opt-in for Claude (amx spawn --mcp); on macOS, start the stray agent-browser reaper
	${DIR}/browser/install-mcp.py
	mkdir -p ~/.local/bin ~/.local/state
	ln -sf ${DIR}/browser/reap-agent-browsers ~/.local/bin/reap-agent-browsers
	ln -sf ${DIR}/browser/chrome-devtools-mcp ~/.local/bin/chrome-devtools-mcp
	@if [ "$$(uname)" = Darwin ]; then \
	  sed "s|__HOME__|$$HOME|g" ${DIR}/browser/io.hbz.browser-reaper.plist \
	    > ~/Library/LaunchAgents/io.hbz.browser-reaper.plist; \
	  launchctl bootout gui/$$(id -u)/io.hbz.browser-reaper 2>/dev/null || true; \
	  for i in 1 2 3 4 5 6 7 8 9 10; do \
	    launchctl bootstrap gui/$$(id -u) ~/Library/LaunchAgents/io.hbz.browser-reaper.plist \
	      2>/dev/null && exit 0; \
	    sleep 0.5; \
	  done; echo "could not bootstrap io.hbz.browser-reaper" >&2; exit 1; \
	fi

npm: ## Put npm globals in ~/.npm-global, outside asdf's Node installs, so asdf doesn't shim them
	mkdir -p ~/.npm-global
	PATH="$(N_PREFIX)/bin:$$PATH" npm config set prefix ~/.npm-global

pi: npm ## Install pi coding agent + symlink its config (instructions, settings, models, extensions, agents)
	PATH="$(N_PREFIX)/bin:$$PATH" npm ls -g @earendil-works/pi-coding-agent >/dev/null 2>&1 \
	  || PATH="$(N_PREFIX)/bin:$$PATH" npm install -g @earendil-works/pi-coding-agent
	@# wrapper runs pi on the system Node, not whichever one the current project pins
	mkdir -p ~/.local/bin
	ln -sf ${DIR}/pi/bin/pi ~/.local/bin/pi
	mkdir -p ~/.pi/agent/extensions
	ln -sf ${DIR}/agents/AGENTS.md ~/.pi/agent/AGENTS.md
	@# settings — live file is gitignored (pi and local edits write to it); three-way merge
	@# the committed baseline into it, so baseline changes land and local changes survive
	@${DIR}/scripts/merge-settings.py ${DIR}/pi/settings.json.example ${DIR}/pi/settings.json --target ~/.pi/agent/settings.json
	ln -sf ${DIR}/pi/settings.json ~/.pi/agent/settings.json
	ln -sf ${DIR}/pi/models.json ~/.pi/agent/models.json
	@# extensions: single files, or directories with an index.ts
	for f in ${DIR}/pi/extensions/*; do ln -sfn "$$f" ~/.pi/agent/extensions/; done
	$(call prune-links,~/.pi/agent/extensions)
	$(call link-skills,~/.pi/agent/skills)
	@# subagent definitions for the subagent extension
	mkdir -p ~/.pi/agent/agents
	for f in ${DIR}/pi/agents/*.md; do ln -sf "$$f" ~/.pi/agent/agents/; done
	mkdir -p ~/.pi/agent/extensions/pi-automode
	ln -sf ${DIR}/pi/automode.json ~/.pi/agent/extensions/pi-automode/config.json

worktrunk: ## Symlink worktrunk config; install the wt binary if missing (macOS gets it from brew)
	mkdir -p ~/.config/worktrunk
	ln -sf ${DIR}/worktrunk/config.toml ~/.config/worktrunk/config.toml
	@# the Mac gets wt from brew; on Linux fetch the upstream static musl release
	@command -v wt >/dev/null 2>&1 || { \
	  tmp=$$(mktemp -d); \
	  curl -fsSL "https://github.com/max-sixty/worktrunk/releases/download/v$(WT_VERSION)/worktrunk-$$(uname -m)-unknown-linux-musl.tar.xz" \
	    | tar -xJ -C "$$tmp"; \
	  mkdir -p ~/.local/bin; \
	  install -m 755 "$$tmp"/worktrunk-*/wt ~/.local/bin/wt; \
	  install -m 755 "$$tmp"/worktrunk-*/git-wt ~/.local/bin/git-wt; \
	  rm -rf "$$tmp"; \
	}

macos-defaults: ## Apply macOS accent/highlight colour defaults
	defaults write NSGlobalDomain AppleAccentColor -int -1
	defaults write NSGlobalDomain AppleHighlightColor -string "1.000000 0.937255 0.690196 Yellow"

# --- Debian targets (Ubuntu, Raspberry Pi OS) ---

apt: ## Install Debian packages from apt/pkglist.txt
	sudo apt-get update
	grep -vE '^\s*(#|$$)' apt/pkglist.txt | xargs -r sudo apt-get install -y

node: ## Install Node LTS via n (N_PREFIX=~/.n) + pure-prompt
	mkdir -p ~/.local/bin "$(N_PREFIX)"
	@# n is a single script, so no node is needed to bootstrap it
	curl -fsSL -o ~/.local/bin/n https://raw.githubusercontent.com/tj/n/master/bin/n
	chmod +x ~/.local/bin/n
	N_PREFIX="$(N_PREFIX)" ~/.local/bin/n install lts
	@# the prompt ~/.zshrc expects (brew's `pure` on the Mac)
	PATH="$(N_PREFIX)/bin:$$PATH" npm install -g --prefix ~/.npm-global pure-prompt
	@# npm skips the package's postinstall, which makes the names zsh looks for
	ln -sf pure.zsh ~/.npm-global/lib/node_modules/pure-prompt/prompt_pure_setup
	ln -sf async.zsh ~/.npm-global/lib/node_modules/pure-prompt/async

rpi: apt node zsh vim nvim tmux z git worktrunk pi ## Raspberry Pi coding setup (shell, editor, tmux, node, pi)
	sudo chsh -s "$$(command -v zsh)" "$$(whoami)"

debian: apt node common z ## Headless Debian/Ubuntu dev box (shell, editor, tmux, node, coding agents)
	sudo chsh -s "$$(command -v zsh)" "$$(whoami)"

# --- Arch targets ---

dircolors: ## Symlink dircolors config (Arch)
	mkdir -p ~/.config/dircolors
	ln -sf ${DIR}/dircolors/config ~/.config/dircolors/config

sway: ## Symlink sway config + start script (Arch)
	mkdir -p ~/.config/sway
	ln -sf ${DIR}/sway/config ~/.config/sway/config
	ln -sf ${DIR}/sway/start-sway ~/start-sway

mako: ## Symlink mako notification config (Arch)
	mkdir -p ~/.config/mako
	ln -sf ${DIR}/mako/config ~/.config/mako/config

konsole: ## Symlink Konsole config + acme-hbz colorscheme (Arch)
	mkdir -p ~/.local/share/konsole
	ln -sf ${DIR}/konsole/konsolerc ~/.config/konsolerc
	ln -sf ${DIR}/konsole/DarkPastels.colorscheme \
	  ~/.local/share/konsole/DarkPastels.colorscheme
	ln -sf ${DIR}/konsole/AcmeHbz.colorscheme \
	  ~/.local/share/konsole/AcmeHbz.colorscheme
	ln -sf ${DIR}/konsole/hbz.profile ~/.local/share/konsole/hbz.profile

wallpapers: ## Symlink wallpapers (Arch)
	mkdir -p ~/.config/wallpapers
	ln -sf ${DIR}/wallpapers/darkgrey.png ~/.config/wallpapers/darkgrey.png
	ln -sf ${DIR}/wallpapers/white.png ~/.config/wallpapers/white.png
